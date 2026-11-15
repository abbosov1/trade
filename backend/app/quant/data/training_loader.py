"""
Institutional Training Data Loader for XAU/USD Gold.

Enforces strict partition isolation and anti-leakage guards:
1. Loads only explicitly specified development datasets (2022-2025).
2. Explicitly rejects and blocks any access to the sealed holdout directory (`data/holdout/`).
3. Rejects wildcard or multi-file directory scans that could capture holdout files.
4. Validates that no timestamp >= 2026-01-01 00:00:00 UTC exists in the loaded training partition.
"""

from pathlib import Path
from typing import Optional, List
import pandas as pd
import pyarrow.parquet as pq


class HoldoutAccessViolationError(PermissionError):
    """Raised when any training loader attempts to read from the sealed holdout directory."""
    pass


class HoldoutTimestampLeakageError(ValueError):
    """Raised when a dataset intended for training contains timestamps in the holdout period."""
    pass


DEFAULT_DEV_LABELED_PATH = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
HOLDOUT_DIR = Path("data/holdout")
HOLDOUT_CUTOFF_UTC = "2026-01-01 00:00:00+00:00"


def load_development_labeled_dataset(
    file_path: Optional[Path] = None,
    allow_warmup: bool = False,
    require_entry_available: bool = True
) -> pd.DataFrame:
    """
    Load the development-only labeled dataset for ML training and walk-forward validation.
    
    Guards:
    - Verifies file_path is NOT within data/holdout/
    - Rejects directories (no wildcard loading)
    - Validates all timestamps < 2026-01-01 UTC
    
    Args:
        file_path: Explicit path to development parquet file. Defaults to DEFAULT_DEV_LABELED_PATH.
        allow_warmup: If False, filters out is_warmup == 1 rows.
        require_entry_available: If True, filters out label_status == 'ENTRY_UNAVAILABLE' rows.
        
    Returns:
        pd.DataFrame containing sanitized development records.
    """
    target_path = Path(file_path or DEFAULT_DEV_LABELED_PATH).resolve()
    holdout_root = HOLDOUT_DIR.resolve()

    # Guard 1: Direct holdout directory access prevention
    if holdout_root in target_path.parents or target_path == holdout_root:
        raise HoldoutAccessViolationError(
            f"SECURITY GUARD VIOLATION: Attempted to load training data from sealed holdout path: {target_path}"
        )

    # Guard 2: Directory / wildcard prevention
    if target_path.is_dir():
        raise ValueError(
            f"Directory loading is prohibited to prevent accidental inclusion of unpartitioned files: {target_path}. "
            f"Provide an explicit parquet file path."
        )

    if not target_path.exists():
        raise FileNotFoundError(f"Development labeled dataset not found: {target_path}")

    df = pd.read_parquet(target_path)

    # Guard 3: Timestamp leakage check
    if "timestamp" in df.columns:
        ts_series = pd.to_datetime(df["timestamp"])
        leakage = ts_series >= HOLDOUT_CUTOFF_UTC
        leak_count = leakage.sum()
        if leak_count > 0:
            max_ts = ts_series.max()
            raise HoldoutTimestampLeakageError(
                f"HOLDOUT LEAKAGE DETECTED: Dataset contains {leak_count} observations with timestamps >= {HOLDOUT_CUTOFF_UTC} "
                f"(max timestamp: {max_ts}). Training datasets must strictly cover 2022-2025."
            )

    # Filter warmup
    if not allow_warmup and "is_warmup" in df.columns:
        df = df[df["is_warmup"] == 0]

    # Filter entry unavailable
    if require_entry_available and "label_status" in df.columns:
        df = df[df["label_status"] != "ENTRY_UNAVAILABLE"]

    return df
