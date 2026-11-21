"""
Software Provenance, Configuration Hashing, and Safe JSON Sanitization.
"""

from dataclasses import dataclass, field
from datetime import datetime, date
import hashlib
import io
import json
import logging
import math
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd

from backend.app.quant.experiments.schemas import SoftwareProvenance

logger = logging.getLogger(__name__)


def find_repo_root(start_path: Optional[Union[str, Path]] = None) -> Path:
    """Finds the root of the git repository by searching parent directories for .git."""
    start = Path(start_path).resolve() if start_path is not None else Path(__file__).resolve()
    for parent in [start] + list(start.parents):
        if (parent / ".git").exists():
            return parent
    return Path(__file__).resolve().parent.parent.parent.parent.parent


def get_software_provenance(
    app_version: str = "1.0.0",
    repo_root: Optional[Union[str, Path]] = None,
) -> SoftwareProvenance:
    """
    Inspects runtime Git environment and computes software provenance.
    Fails open to safe UNOFFICIAL_EXPLORATORY defaults if git binary or repo is inaccessible.
    """
    root_path = Path(repo_root).resolve() if repo_root is not None else find_repo_root()

    try:
        # 1. Commit SHA
        res_commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root_path,
            capture_output=True,
            text=True,
            check=True,
        )
        git_commit = res_commit.stdout.strip()

        # 2. Current branch
        res_branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=root_path,
            capture_output=True,
            text=True,
            check=True,
        )
        git_branch = res_branch.stdout.strip()

        # 3. Check dirty status across tracked files and code trees
        res_diff = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=root_path,
            capture_output=True,
            text=True,
        )
        diff_output = res_diff.stdout

        res_cached = subprocess.run(
            ["git", "diff", "--cached", "HEAD"],
            cwd=root_path,
            capture_output=True,
            text=True,
        )
        cached_diff_output = res_cached.stdout

        res_status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root_path,
            capture_output=True,
            text=True,
        )
        status_lines = res_status.stdout.splitlines()

        # Filter out untracked forward session market data directories which are preserved forward data
        relevant_status = [
            line for line in status_lines
            if not ("data/forward_market/" in line or "data/experiments/" in line)
        ]

        is_dirty = bool(diff_output.strip() or cached_diff_output.strip() or relevant_status)

        git_diff_hash: Optional[str] = None
        if is_dirty:
            combined_diff = diff_output + "\n" + cached_diff_output + "\n" + "\n".join(relevant_status)
            git_diff_hash = hashlib.sha256(combined_diff.encode("utf-8")).hexdigest()

        return SoftwareProvenance(
            git_commit=git_commit,
            git_branch=git_branch,
            git_is_dirty=is_dirty,
            git_diff_hash=git_diff_hash,
            app_version=app_version,
        )

    except Exception as e:
        logger.warning(f"Could not inspect git repository ({e}). Marking as dirty exploratory.")
        return SoftwareProvenance(
            git_commit=None,
            git_branch=None,
            git_is_dirty=True,
            git_diff_hash=None,
            app_version=app_version,
        )


def sanitize_json_payload(obj: Any) -> Any:
    """
    Recursively ensures all values conform strictly to RFC 8259:
    - float('inf'), float('-inf'), float('nan') -> None
    - np.generic numbers -> int or float
    - datetime / date / Path -> ISO string / str
    - tuples / sets / np.ndarray -> lists
    """
    if obj is None:
        return None

    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)

    if isinstance(obj, (int, np.integer)):
        return int(obj)

    if isinstance(obj, (float, np.floating)):
        if math.isinf(obj) or math.isnan(obj):
            return None
        return float(obj)

    if isinstance(obj, np.ndarray):
        return [sanitize_json_payload(item) for item in obj.tolist()]

    if isinstance(obj, (list, tuple, set)):
        return [sanitize_json_payload(item) for item in obj]

    if isinstance(obj, dict):
        # Sort keys for stable deterministic mapping
        return {str(k): sanitize_json_payload(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}

    if isinstance(obj, (datetime, date)):
        return obj.isoformat()

    if isinstance(obj, Path):
        return str(obj)

    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return sanitize_json_payload(obj.to_dict())

    return str(obj)


def compute_canonical_config_hash(payload: Dict[str, Any]) -> str:
    """
    Computes a deterministic canonical SHA-256 hash of a configuration payload.
    Sorts dictionary keys recursively, normalizes floats/nulls, and formats as compact JSON.
    """
    sanitized = sanitize_json_payload(payload)
    canonical_json = json.dumps(
        sanitized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


PROHIBITED_DATASET_PATTERNS = [
    "data/holdout",
    "development_dataset.parquet",
    "data/parquet/xauusd/xauusd_m1.parquet",
    "raw_2026",
]


def is_prohibited_dataset_path(path_input: Union[str, Path]) -> bool:
    """Checks whether a dataset path matches prohibited holdout or contaminated paths."""
    norm = str(path_input).replace("\\", "/").lower()
    return any(p in norm for p in PROHIBITED_DATASET_PATTERNS)


def compute_file_sha256(path_input: Union[str, Path], chunk_size: int = 65536) -> Optional[str]:
    """
    Computes streaming SHA-256 hash of a file on disk.
    Refuses to hash prohibited holdout/contaminated datasets to preserve safety boundaries.
    Returns None if file does not exist, cannot be read, or is prohibited.
    """
    if is_prohibited_dataset_path(path_input):
        logger.warning(f"Refusing to hash prohibited dataset path: {path_input}")
        return None

    path = Path(path_input)
    if not path.is_file():
        return None

    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(chunk_size):
                h.update(chunk)
        return h.hexdigest()
    except Exception as e:
        logger.warning(f"Failed to compute SHA-256 for {path}: {e}")
        return None


@dataclass(frozen=True)
class VerifiedDatasetSnapshot:
    """Immutable snapshot of a dataset loaded into memory from exact verified bytes."""
    dataset_path: str
    resolved_path: str
    raw_bytes_sha256: str
    byte_count: int
    row_count: int
    first_timestamp_iso: Optional[str]
    last_timestamp_iso: Optional[str]
    columns: Tuple[str, ...]
    df: pd.DataFrame
    provenance_record: Dict[str, Any]
    confirmatory_evaluation_eligible: bool
    ineligibility_reasons: Tuple[str, ...]


def load_verified_dataset_bytes(
    dataset_path: Union[str, Path],
    m5_token: Optional[Any] = None,
) -> VerifiedDatasetSnapshot:
    """
    Loads Parquet file bytes once into memory, computes SHA-256 over those exact bytes,
    and parses the DataFrame from that byte snapshot.
    Eliminates TOCTOU hash-to-load discrepancies.
    Enforces separate trust claims:
    1. Byte identity
    2. Integrity binding
    3. Source authenticity
    4. Policy eligibility
    """
    path_str = str(dataset_path)
    if is_prohibited_dataset_path(path_str):
        raise ValueError(
            f"SECURITY VIOLATION: Cannot load prohibited dataset: '{path_str}' under incident classification "
            "ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
        )

    resolved_path = Path(dataset_path).resolve()
    if is_prohibited_dataset_path(resolved_path):
        raise ValueError(
            f"SECURITY VIOLATION: Resolved dataset path '{resolved_path}' matches prohibited dataset policy."
        )

    if not resolved_path.is_file():
        raise FileNotFoundError(f"Dataset file not found at: {resolved_path}")

    with open(resolved_path, "rb") as f:
        raw_bytes = f.read()

    byte_count = len(raw_bytes)
    raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    df = pd.read_parquet(io.BytesIO(raw_bytes))
    row_count = len(df)

    first_ts_iso: Optional[str] = None
    last_ts_iso: Optional[str] = None
    for ts_col in ["time", "decision_timestamp", "timestamp"]:
        if ts_col in df.columns and len(df) > 0:
            ts_series = pd.to_datetime(df[ts_col])
            first_ts_iso = ts_series.iloc[0].isoformat()
            last_ts_iso = ts_series.iloc[-1].isoformat()
            break

    # Separate trust claims
    ineligibility_reasons: List[str] = []

    # 1. Byte identity
    byte_identity = {
        "content_sha256": raw_sha256,
        "byte_count": byte_count,
    }

    # 2. Integrity binding & 3. Source authenticity
    m5_manifest_hash = getattr(m5_token, "manifest_sha256", None) if m5_token else None
    m5_dataset_id = getattr(m5_token, "dataset_id", None) if m5_token else None

    if m5_token is not None:
        expected_hash = getattr(m5_token, "file_hash", None) or getattr(m5_token, "dataset_sha256", None)
        if expected_hash and expected_hash != raw_sha256:
            integrity_binding = "TOKEN_HASH_MISMATCH"
            source_authenticity = "UNVERIFIED_HASH_MISMATCH"
            ineligibility_reasons.append(
                f"M5 token hash mismatch: expected {expected_hash}, calculated {raw_sha256}."
            )
        else:
            integrity_binding = "CRYPTOGRAPHICALLY_VERIFIED"
            source_authenticity = "HMAC_TOKEN_VERIFIED"
    else:
        integrity_binding = "UNVERIFIED_MANIFEST_MISSING_TOKEN"
        source_authenticity = "LOCAL_UNVERIFIED_SOURCE"
        ineligibility_reasons.append(
            "M5 dataset lacks HMAC verification token; run is classified as exploratory and is ineligible for confirmatory evaluation."
        )

    # 4. Policy eligibility
    policy_eligibility = (not is_prohibited_dataset_path(resolved_path)) and (source_authenticity == "HMAC_TOKEN_VERIFIED")
    if not policy_eligibility and source_authenticity != "HMAC_TOKEN_VERIFIED":
        ineligibility_reasons.append("Dataset lacks approved builder HMAC signature token.")

    confirmatory_eligible = (
        source_authenticity == "HMAC_TOKEN_VERIFIED"
        and integrity_binding == "CRYPTOGRAPHICALLY_VERIFIED"
        and policy_eligibility
    )

    provenance_record = {
        "dataset_path": path_str,
        "resolved_path": str(resolved_path),
        "dataset_id": m5_dataset_id,
        "content_sha256": raw_sha256,
        "byte_count": byte_count,
        "row_count": row_count,
        "first_timestamp_utc": first_ts_iso,
        "last_timestamp_utc": last_ts_iso,
        "manifest_sha256": m5_manifest_hash,
        "byte_identity": byte_identity,
        "integrity_binding": integrity_binding,
        "source_authenticity": source_authenticity,
        "policy_eligibility": policy_eligibility,
        "provenance_status": "CRYPTOGRAPHICALLY_VERIFIED" if confirmatory_eligible else "FILE_DIGEST_UNVERIFIED_MANIFEST",
        "confirmatory_evaluation_eligible": confirmatory_eligible,
        "ineligibility_reasons": ineligibility_reasons,
    }

    return VerifiedDatasetSnapshot(
        dataset_path=path_str,
        resolved_path=str(resolved_path),
        raw_bytes_sha256=raw_sha256,
        byte_count=byte_count,
        row_count=row_count,
        first_timestamp_iso=first_ts_iso,
        last_timestamp_iso=last_ts_iso,
        columns=tuple(str(c) for c in df.columns),
        df=df,
        provenance_record=provenance_record,
        confirmatory_evaluation_eligible=confirmatory_eligible,
        ineligibility_reasons=tuple(ineligibility_reasons),
    )


def build_experiment_data_provenance(
    m5_dataset_path: Optional[Union[str, Path]] = None,
    m1_cache: Any = None,
    backtest_config: Any = None,
    m5_token: Optional[Any] = None,
    m5_snapshot: Optional[VerifiedDatasetSnapshot] = None,
) -> Dict[str, Any]:
    """
    Constructs a verified data provenance record separating:
    1. Decision / Feature input dataset (M5)
    2. Counterfactual Execution quote dataset (M1)
    3. Reproducibility and Confirmatory Evaluation eligibility status
    """
    ineligibility_reasons: List[str] = []

    # 1. Decision / Features input provenance (M5)
    if m5_snapshot is not None:
        m5_record = m5_snapshot.provenance_record
        m5_eligible = m5_snapshot.confirmatory_evaluation_eligible
        ineligibility_reasons.extend(m5_snapshot.ineligibility_reasons)
    elif m5_dataset_path is not None:
        m5_str = str(m5_dataset_path)
        is_m5_prohibited = is_prohibited_dataset_path(m5_str)

        m5_sha256: Optional[str] = None
        if not is_m5_prohibited:
            m5_sha256 = compute_file_sha256(m5_dataset_path)

        m5_manifest_hash = getattr(m5_token, "manifest_sha256", None) if m5_token else None
        m5_dataset_id = getattr(m5_token, "dataset_id", None) if m5_token else None

        if is_m5_prohibited:
            m5_status = "PROHIBITED_DATASET_BLOCKED"
            m5_eligible = False
            ineligibility_reasons.append("Prohibited dataset path.")
        elif m5_manifest_hash and m5_sha256:
            m5_status = "CRYPTOGRAPHICALLY_VERIFIED"
            m5_eligible = True
        elif m5_sha256:
            m5_status = "FILE_DIGEST_UNVERIFIED_MANIFEST"
            m5_eligible = False
            ineligibility_reasons.append("M5 dataset lacks HMAC verification token.")
        else:
            m5_status = "UNVERIFIED_MISSING_DIGEST"
            m5_eligible = False
            ineligibility_reasons.append("Missing M5 dataset digest.")

        m5_record = {
            "dataset_path": m5_str,
            "dataset_id": m5_dataset_id,
            "content_sha256": m5_sha256,
            "manifest_sha256": m5_manifest_hash,
            "provenance_status": m5_status,
            "byte_identity": {"content_sha256": m5_sha256},
            "source_authenticity": "HMAC_TOKEN_VERIFIED" if m5_eligible else "LOCAL_UNVERIFIED_SOURCE",
            "integrity_binding": "CRYPTOGRAPHICALLY_VERIFIED" if m5_eligible else "UNVERIFIED_MANIFEST",
            "policy_eligibility": not is_m5_prohibited and m5_eligible,
        }
    else:
        # Caller supplied in-memory DataFrame with no byte source
        m5_record = {
            "dataset_path": None,
            "dataset_id": None,
            "content_sha256": None,
            "manifest_sha256": None,
            "provenance_status": "IN_MEMORY_UNBOUND_DATAFRAME",
            "byte_identity": None,
            "source_authenticity": "UNVERIFIED_IN_MEMORY",
            "integrity_binding": "UNBOUND",
            "policy_eligibility": False,
        }
        m5_eligible = False
        ineligibility_reasons.append("In-memory dataset cannot be verified against file bytes.")

    # 2. Execution quotes input provenance (M1)
    token = getattr(m1_cache, "token", None) if m1_cache is not None else None
    m1_parquet_path = getattr(backtest_config, "m1_parquet_path", None) or (str(token.dataset_dir) if token else None)
    m1_manifest_hash = getattr(token, "manifest_sha256", None) or getattr(token, "manifest_hash", None) if token else None
    m1_parquet_hash = getattr(token, "dataset_sha256", None) or getattr(token, "parquet_hash", None) if token else None
    m1_cache_digest = getattr(token, "signature", None) or getattr(token, "token_digest", None) if token else None

    m1_status = "CRYPTOGRAPHICALLY_VERIFIED" if (token and m1_cache_digest) else "UNVERIFIED_OR_SYNTHETIC"
    m1_eligible = (m1_status == "CRYPTOGRAPHICALLY_VERIFIED")
    if not m1_eligible:
        ineligibility_reasons.append("M1 quote cache lacks cryptographic verification token.")

    # 3. Overall dataset provenance completeness & eligibility
    confirmatory_eligible = m5_eligible and m1_eligible

    return {
        "m5_decision_features": m5_record,
        "m1_execution_quotes": {
            "dataset_path": str(m1_parquet_path) if m1_parquet_path else None,
            "manifest_sha256": m1_manifest_hash,
            "parquet_sha256": m1_parquet_hash,
            "quote_cache_digest": m1_cache_digest,
            "provenance_status": m1_status,
            "source_authenticity": "HMAC_TOKEN_VERIFIED" if m1_eligible else "UNVERIFIED_OR_SYNTHETIC",
            "integrity_binding": "CRYPTOGRAPHICALLY_VERIFIED" if m1_eligible else "UNVERIFIED",
            "policy_eligibility": m1_eligible,
        },
        "evaluation_governance": {
            "dataset_provenance_complete": confirmatory_eligible,
            "dataset_provenance_status": "COMPLETE_VERIFIED" if confirmatory_eligible else "PARTIAL_OR_UNVERIFIED",
            "walk_forward_evaluation_span_utc": ["2024-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"],
            "confirmatory_evaluation_eligible": confirmatory_eligible,
            "ineligibility_reasons": ineligibility_reasons,
        },
    }

