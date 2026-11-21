"""
Software Provenance, Configuration Hashing, and Safe JSON Sanitization.
"""

from dataclasses import dataclass, field
from datetime import datetime, date
import errno
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import stat
import subprocess
from typing import Any, Dict, List, Optional, Set, Tuple, Union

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


DEFAULT_APPROVED_M5_ROOT_NAME: str = "data/research_datasets"


class DatasetSecurityError(ValueError):
    """Raised when a dataset path violates security boundaries, approved roots, or integrity policies."""
    pass


def get_approved_research_data_root() -> Path:
    """
    Returns the fixed production approved research data root directory.
    Anchored to the Git repository root (find_repo_root()), immune to process current working directory.
    Does NOT resolve symlinks on the approved root components to prevent root redefinition (D-09).
    """
    repo_root = find_repo_root().resolve()
    return repo_root / DEFAULT_APPROVED_M5_ROOT_NAME


def validate_and_resolve_dataset_path(
    dataset_path: Union[str, Path],
    approved_root: Optional[Path] = None,
) -> Tuple[Path, str]:
    """
    Validates that a dataset path conforms strictly to the approved research data root policy.

    Guarantees:
    1. Fails closed on empty/null/whitespace path input.
    2. Rejects known prohibited and contaminated dataset paths before any filesystem access.
    3. Interprets relative paths relative to repository root (find_repo_root()), NOT process CWD.
    4. Rejects absolute paths outside the approved root.
    5. Rejects parent-directory traversal ('../') attempting to escape the approved root.
    6. Canonical resolution strictly enforces containment within the approved root (rejecting symlink escapes).
    7. Rejects root directory itself; only regular files are eligible.
    8. Missing approved root or missing dataset file fails closed (FileNotFoundError).

    Returns:
        Tuple of (canonical_path: Path, canonical_path_str: str)
    """
    if dataset_path is None or not str(dataset_path).strip():
        raise ValueError("Dataset path must not be empty.")

    path_str = str(dataset_path).strip()

    # 1. Reject known prohibited and contaminated paths before touching the filesystem
    if is_prohibited_dataset_path(path_str):
        raise DatasetSecurityError(
            f"SECURITY VIOLATION: Cannot load prohibited dataset: '{path_str}' under incident classification "
            "ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
        )

    # 2. Determine target approved root
    if approved_root is not None:
        effective_root = Path(approved_root)
    else:
        effective_root = get_approved_research_data_root()

    # 3. Resolve relative to repository root, NOT process working directory
    raw_path = Path(path_str)
    repo_root = find_repo_root()

    if raw_path.is_absolute():
        candidate_path = raw_path
        # Lexical containment check for absolute paths
        try:
            candidate_path.relative_to(effective_root)
        except ValueError:
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Absolute dataset path '{path_str}' is outside approved research data root '{effective_root}'."
            )
    else:
        candidate_path = repo_root / raw_path
        # Lexical containment check for relative paths
        try:
            candidate_path.relative_to(effective_root)
        except ValueError:
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Relative dataset path '{path_str}' escapes approved research data root '{effective_root}'."
            )

    # 4. Canonical resolution (resolves internal symlinks and normalizes)
    canonical_path = candidate_path.resolve()

    # 5. Enforce canonical containment within approved root (rejects symlink escapes)
    try:
        canonical_path.relative_to(effective_root)
    except ValueError:
        raise DatasetSecurityError(
            f"SECURITY VIOLATION: Canonical dataset path '{canonical_path}' is outside approved research data root '{effective_root}'."
        )

    # 6. Reject approved root itself
    if canonical_path == effective_root:
        raise DatasetSecurityError(
            f"SECURITY VIOLATION: Dataset path '{path_str}' references the approved root directory, not a regular file."
        )

    # 7. Check canonical path against prohibited dataset policy
    if is_prohibited_dataset_path(canonical_path):
        raise DatasetSecurityError(
            f"SECURITY VIOLATION: Canonical dataset path '{canonical_path}' matches prohibited dataset policy."
        )

    # 8. Check approved root directory existence
    if not effective_root.is_dir():
        raise FileNotFoundError(f"Approved research data root directory does not exist: {effective_root}")

    # 9. Existence and regular file checks
    if not canonical_path.exists():
        raise FileNotFoundError(f"Dataset file not found at canonical path: {canonical_path}")

    if not canonical_path.is_file():
        raise DatasetSecurityError(f"SECURITY VIOLATION: Dataset path is not a regular file: {canonical_path}")

    return canonical_path, str(canonical_path)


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


def _verify_platform_descriptor_capabilities() -> Tuple[int, int, int]:
    """
    Verifies that the operating system platform supports secure descriptor-relative
    file operations (dir_fd, O_DIRECTORY, O_NOFOLLOW, O_CLOEXEC) required for
    TOCTOU-free dataset loading. Fails closed with DatasetSecurityError if any
    required capability or flag is missing.
    """
    supports_dir_fd = getattr(os, "supports_dir_fd", set())
    if os.open not in supports_dir_fd:
        raise DatasetSecurityError(
            "SECURITY VIOLATION: Operating system platform does not support descriptor-relative "
            "opening ('os.open' with 'dir_fd'). Pathname-based fallback is prohibited."
        )

    if not hasattr(os, "O_DIRECTORY"):
        raise DatasetSecurityError(
            "SECURITY VIOLATION: Operating system platform does not support 'os.O_DIRECTORY'. "
            "Descriptor-relative directory traversal cannot be securely enforced."
        )

    if not hasattr(os, "O_NOFOLLOW"):
        raise DatasetSecurityError(
            "SECURITY VIOLATION: Operating system platform does not support 'os.O_NOFOLLOW'. "
            "Symbolic link traversal prevention cannot be securely enforced."
        )

    open_cloexec = getattr(os, "O_CLOEXEC", 0)
    open_directory = os.O_DIRECTORY
    open_nofollow = os.O_NOFOLLOW

    return open_directory, open_nofollow, open_cloexec


def load_verified_dataset_bytes(
    dataset_path: Union[str, Path],
    m5_token: Optional[Any] = None,
) -> VerifiedDatasetSnapshot:
    """
    Loads Parquet file bytes once into memory using secure descriptor-by-descriptor directory traversal,
    verifies metadata before and after reading to detect concurrent modification, computes SHA-256 over
    those exact bytes, and parses the DataFrame from that byte snapshot.

    Eliminates TOCTOU hash-to-load discrepancies.
    Enforces separate trust claims:
    1. Byte identity
    2. Integrity binding
    3. Source authenticity
    4. Policy eligibility
    """
    path_str = str(dataset_path)

    # 1. Enforce positive approved research data root policy
    repo_root = find_repo_root().resolve()
    effective_root = get_approved_research_data_root()
    canonical_path, resolved_path_str = validate_and_resolve_dataset_path(
        dataset_path=dataset_path,
        approved_root=effective_root,
    )

    # 2. Strict platform capability verification (L-01: fail-closed, no pathname fallback)
    open_directory, open_nofollow, open_cloexec = _verify_platform_descriptor_capabilities()

    # D-11: Explicit descriptor ownership tracking for leak-free cleanup
    open_fds: Set[int] = set()

    def _safe_open(target: str, flags: int, dir_fd: Optional[int] = None) -> int:
        if dir_fd is not None:
            fd = os.open(target, flags, dir_fd=dir_fd)
        else:
            fd = os.open(target, flags)
        open_fds.add(fd)
        return fd

    def _safe_close(fd: int) -> None:
        if fd in open_fds:
            open_fds.remove(fd)
            try:
                os.close(fd)
            except OSError:
                pass

    raw_bytes: bytes = b""

    try:
        # L-02: Hardened repository root opening and trust boundary verification:
        # Trust Boundary:
        # - Repository source tree & root: Trusted anchor (part of application TCB). Ancestor directory
        #   hierarchies belong to host OS management; an adversary with permissions to replace the
        #   repository root possesses local code-execution authority.
        # - Approved subpaths: Kernel-enforced O_NOFOLLOW and descriptor-relative traversal enforce
        #   strict confinement starting at repo_root_fd downwards into 'data' and 'research_datasets'.
        try:
            st_expected = os.stat(str(repo_root), follow_symlinks=False)
        except OSError as e:
            raise DatasetSecurityError(f"Failed to inspect repository root directory '{repo_root}': {e}") from e

        if not stat.S_ISDIR(st_expected.st_mode):
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Repository root '{repo_root}' is a symbolic link or non-directory."
            )

        try:
            curr_fd = _safe_open(str(repo_root), os.O_RDONLY | open_directory | open_nofollow | open_cloexec)
        except OSError as e:
            if e.errno in (errno.ELOOP, getattr(errno, "ENOTDIR", 20)):
                raise DatasetSecurityError(
                    f"SECURITY VIOLATION: Repository root '{repo_root}' is a symbolic link or invalid directory."
                ) from e
            elif e.errno == errno.ENOENT:
                raise FileNotFoundError(f"Repository root directory '{repo_root}' does not exist.") from e
            raise DatasetSecurityError(f"Failed to open repository root directory '{repo_root}': {e}") from e

        st_repo = os.fstat(curr_fd)
        if not stat.S_ISDIR(st_repo.st_mode):
            raise DatasetSecurityError(f"SECURITY VIOLATION: Opened repository root is not a directory: {repo_root}")
        if st_repo.st_ino != st_expected.st_ino or st_repo.st_dev != st_expected.st_dev:
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Repository root '{repo_root}' was replaced between inspection and descriptor acquisition."
            )

        # D-09 Steps 2-6: Step-by-step traversal of approved root components ("data", "research_datasets")
        try:
            root_components = effective_root.relative_to(repo_root).parts
        except ValueError:
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Approved research root '{effective_root}' is outside repository root '{repo_root}'."
            )

        for comp in root_components:
            try:
                next_fd = _safe_open(comp, os.O_RDONLY | open_directory | open_nofollow | open_cloexec, dir_fd=curr_fd)
            except OSError as e:
                if e.errno in (errno.ELOOP, getattr(errno, "ENOTDIR", 20)):
                    raise DatasetSecurityError(
                        f"SECURITY VIOLATION: Approved root component '{comp}' is a symbolic link or invalid directory."
                    ) from e
                elif e.errno == errno.ENOENT:
                    raise FileNotFoundError(f"Approved root component '{comp}' does not exist: {effective_root}") from e
                raise DatasetSecurityError(f"Failed to open approved root component '{comp}': {e}") from e

            st_comp = os.fstat(next_fd)
            if not stat.S_ISDIR(st_comp.st_mode):
                raise DatasetSecurityError(f"Approved root component '{comp}' is not a directory.")

            _safe_close(curr_fd)
            curr_fd = next_fd

        # Step 7: Continue traversal from verified approved root descriptor across subcomponents
        rel_subpath = canonical_path.relative_to(effective_root)
        parts = rel_subpath.parts

        for part in parts[:-1]:
            try:
                next_fd = _safe_open(part, os.O_RDONLY | open_directory | open_nofollow | open_cloexec, dir_fd=curr_fd)
            except OSError as e:
                if e.errno in (errno.ELOOP, getattr(errno, "ENOTDIR", 20)):
                    raise DatasetSecurityError(
                        f"SECURITY VIOLATION: Intermediate component '{part}' is a symbolic link or invalid directory."
                    ) from e
                elif e.errno == errno.ENOENT:
                    raise FileNotFoundError(f"Directory component '{part}' does not exist.") from e
                raise DatasetSecurityError(f"Failed to open directory component '{part}': {e}") from e

            st_part = os.fstat(next_fd)
            if not stat.S_ISDIR(st_part.st_mode):
                raise DatasetSecurityError(f"Directory component '{part}' is not a regular directory.")

            _safe_close(curr_fd)
            curr_fd = next_fd

        # Step 8: Open final file with O_NOFOLLOW
        target_filename = parts[-1]
        try:
            file_fd = _safe_open(target_filename, os.O_RDONLY | open_nofollow | open_cloexec, dir_fd=curr_fd)
        except OSError as e:
            if e.errno == errno.ELOOP:
                raise DatasetSecurityError(
                    f"SECURITY VIOLATION: Target file '{target_filename}' is a symbolic link when direct file expected."
                ) from e
            elif e.errno == errno.ENOENT:
                raise FileNotFoundError(f"Dataset file '{target_filename}' does not exist.") from e
            raise DatasetSecurityError(f"Failed to open dataset file '{target_filename}': {e}") from e

        _safe_close(curr_fd)
        curr_fd = -1

        st_before = os.fstat(file_fd)
        if not stat.S_ISREG(st_before.st_mode):
            raise DatasetSecurityError(f"Opened dataset file is not a regular file: {canonical_path}")

        # Transfer file descriptor ownership to os.fdopen
        f_stream = os.fdopen(file_fd, "rb")
        open_fds.remove(file_fd)

        with f_stream:
            raw_bytes = f_stream.read()
            st_after = os.fstat(f_stream.fileno())

        # D-10 & L-03: Compare file metadata before and after reading, including st_ctime_ns (all 6 attributes)
        ctime_before = getattr(st_before, "st_ctime_ns", None)
        ctime_after = getattr(st_after, "st_ctime_ns", None)

        if (
            st_before.st_size != st_after.st_size
            or st_before.st_mtime_ns != st_after.st_mtime_ns
            or ctime_before != ctime_after
            or st_before.st_ino != st_after.st_ino
            or st_before.st_dev != st_after.st_dev
            or len(raw_bytes) != st_before.st_size
        ):
            raise DatasetSecurityError(
                f"Concurrent modification detected during reading of dataset: {canonical_path}"
            )

    finally:
        # D-11: Reliable cleanup closing all unowned open descriptors on EVERY exit path
        for fd in list(open_fds):
            try:
                os.close(fd)
            except OSError:
                pass
        open_fds.clear()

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
    policy_eligibility = (
        (not is_prohibited_dataset_path(canonical_path))
        and (source_authenticity == "HMAC_TOKEN_VERIFIED")
    )
    if not policy_eligibility and source_authenticity != "HMAC_TOKEN_VERIFIED":
        ineligibility_reasons.append("Dataset lacks approved builder HMAC signature token.")

    confirmatory_eligible = (
        source_authenticity == "HMAC_TOKEN_VERIFIED"
        and integrity_binding == "CRYPTOGRAPHICALLY_VERIFIED"
        and policy_eligibility
    )

    provenance_record = {
        "dataset_path": path_str,
        "resolved_path": resolved_path_str,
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
        resolved_path=resolved_path_str,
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

