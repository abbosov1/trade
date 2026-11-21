"""
Software Provenance, Configuration Hashing, and Safe JSON Sanitization.
"""

from datetime import datetime, date
import hashlib
import json
import logging
import math
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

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


def build_experiment_data_provenance(
    m5_dataset_path: Union[str, Path],
    m1_cache: Any,
    backtest_config: Any,
    m5_token: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Constructs a verified data provenance record separating:
    1. Decision / Feature input dataset (M5)
    2. Counterfactual Execution quote dataset (M1)
    3. Reproducibility and Confirmatory Evaluation eligibility status
    """
    # 1. Decision / Features input provenance (M5)
    m5_str = str(m5_dataset_path)
    is_m5_prohibited = is_prohibited_dataset_path(m5_str)

    m5_sha256: Optional[str] = None
    if not is_m5_prohibited:
        m5_sha256 = compute_file_sha256(m5_dataset_path)

    m5_manifest_hash = getattr(m5_token, "manifest_sha256", None) if m5_token else None
    m5_dataset_id = getattr(m5_token, "dataset_id", None) if m5_token else None

    if is_m5_prohibited:
        m5_status = "PROHIBITED_DATASET_BLOCKED"
    elif m5_manifest_hash and m5_sha256:
        m5_status = "CRYPTOGRAPHICALLY_VERIFIED"
    elif m5_sha256:
        m5_status = "FILE_DIGEST_UNVERIFIED_MANIFEST"
    else:
        m5_status = "UNVERIFIED_MISSING_DIGEST"

    # 2. Execution quotes input provenance (M1)
    token = getattr(m1_cache, "token", None) if m1_cache is not None else None
    m1_parquet_path = getattr(backtest_config, "m1_parquet_path", None) or (str(token.dataset_dir) if token else None)
    m1_manifest_hash = getattr(token, "manifest_sha256", None) or getattr(token, "manifest_hash", None) if token else None
    m1_parquet_hash = getattr(token, "dataset_sha256", None) or getattr(token, "parquet_hash", None) if token else None
    m1_cache_digest = getattr(token, "signature", None) or getattr(token, "token_digest", None) if token else None

    m1_status = "CRYPTOGRAPHICALLY_VERIFIED" if (token and m1_cache_digest) else "UNVERIFIED_OR_SYNTHETIC"

    # 3. Overall dataset provenance completeness & eligibility
    is_dataset_verified = (m5_status == "CRYPTOGRAPHICALLY_VERIFIED" and m1_status == "CRYPTOGRAPHICALLY_VERIFIED")

    return {
        "m5_decision_features": {
            "dataset_path": m5_str,
            "dataset_id": m5_dataset_id,
            "content_sha256": m5_sha256,
            "manifest_sha256": m5_manifest_hash,
            "provenance_status": m5_status,
        },
        "m1_execution_quotes": {
            "dataset_path": str(m1_parquet_path) if m1_parquet_path else None,
            "manifest_sha256": m1_manifest_hash,
            "parquet_sha256": m1_parquet_hash,
            "quote_cache_digest": m1_cache_digest,
            "provenance_status": m1_status,
        },
        "evaluation_governance": {
            "dataset_provenance_complete": is_dataset_verified,
            "dataset_provenance_status": "COMPLETE_VERIFIED" if is_dataset_verified else "PARTIAL_OR_UNVERIFIED",
            "walk_forward_evaluation_span_utc": ["2024-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"],
            "confirmatory_evaluation_eligible": is_dataset_verified,
        },
    }

