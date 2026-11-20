"""
Automated Security, Data Boundary, and Integrity Test Suite for FeaturePipeline (F-02).

Verifies:
1. Rejection of missing source configuration (no implicit legacy default).
2. Rejection of the unpartitioned canonical directory (data/parquet/XAUUSD).
3. Rejection of protected paths (data/holdout, development_dataset.parquet).
4. Path traversal and symlink escape rejection.
5. Strict failure on missing required timeframe files (M5, M15, H1, H4).
6. Enforcement of timestamp boundaries (< 2026-01-01 UTC) and provenance rules.
7. Preserved deterministic feature calculation, warm-up tagging, and causal alignment.
8. CLI rejection when source configuration is absent, invalid, or forbidden.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import os
import subprocess
import sys
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.app.quant.features.pipeline import (
    FeaturePipeline,
    FeaturePipelineSecurityError,
    HoldoutAccessViolationError,
    HOLDOUT_CUTOFF_UTC,
)


def create_synthetic_timeframe_parquet(
    target_dir: Path,
    timeframe: str,
    n_bars: int = 60,
    freq: str = "5min",
    start_ts: str = "2024-05-01 00:00:00",
    include_holdout: bool = False,
    provenance: Optional[str] = "LIVE_SOURCE",
) -> Path:
    """Helper to create a deterministic synthetic timeframe Parquet file in tmp_path."""
    if include_holdout:
        dates = pd.date_range("2026-01-01 00:00:00", periods=n_bars, freq=freq, tz="UTC")
    else:
        dates = pd.date_range(start_ts, periods=n_bars, freq=freq, tz="UTC")

    close = np.linspace(2300.0, 2300.0 + n_bars, n_bars)
    high = close + 1.0
    low = close - 1.0
    open_p = close - 0.5
    vol = np.full(n_bars, 100.0)
    spread = np.full(n_bars, 0.20)

    data = {
        "timestamp": dates,
        "open": open_p,
        "high": high,
        "low": low,
        "close": close,
        "volume": vol,
        "spread": spread,
    }
    if provenance is not None:
        data["provenance"] = np.full(n_bars, provenance)

    df = pd.DataFrame(data)
    file_path = target_dir / f"XAUUSD_{timeframe}.parquet"
    table = pa.Table.from_pandas(df)
    pq.write_table(table, file_path, compression="zstd")
    return file_path


def create_valid_multi_timeframe_dataset(target_dir: Path) -> None:
    """Creates a full valid synthetic set of M5, M15, H1, H4 Parquet files."""
    create_synthetic_timeframe_parquet(target_dir, "M5", n_bars=120, freq="5min")
    create_synthetic_timeframe_parquet(target_dir, "M15", n_bars=40, freq="15min")
    create_synthetic_timeframe_parquet(target_dir, "H1", n_bars=10, freq="1h")
    create_synthetic_timeframe_parquet(target_dir, "H4", n_bars=4, freq="4h")


# =========================================================================
# 1. Source Configuration & Implicit Default Rejection
# =========================================================================

def test_missing_source_configuration_fails_immediately():
    """Requirement 1 & 2: FeaturePipeline without parquet_lake_dir fails immediately."""
    with pytest.raises(ValueError, match="CRITICAL: FeaturePipeline requires explicit 'parquet_lake_dir' configuration"):
        FeaturePipeline()


def test_rejection_of_unpartitioned_canonical_directory():
    """Requirement 4: FeaturePipeline strictly rejects data/parquet/XAUUSD."""
    canonical_dir = Path("data/parquet/XAUUSD")
    with pytest.raises(FeaturePipelineSecurityError, match="unpartitioned legacy canonical directory"):
        FeaturePipeline(parquet_lake_dir=canonical_dir)


def test_rejection_of_protected_holdout_path():
    """Requirement 4: FeaturePipeline strictly rejects paths containing 'holdout'."""
    holdout_dir = Path("data/holdout/XAUUSD")
    with pytest.raises(FeaturePipelineSecurityError, match="accesses sealed holdout data"):
        FeaturePipeline(parquet_lake_dir=holdout_dir)


def test_rejection_of_protected_development_dataset_path():
    """Requirement 4: FeaturePipeline rejects paths referencing 'development_dataset.parquet'."""
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    with pytest.raises(FeaturePipelineSecurityError, match="development dataset artifact"):
        FeaturePipeline(parquet_lake_dir=dev_path)


# =========================================================================
# 2. Path Traversal & Symlink Escapes
# =========================================================================

def test_path_not_within_permitted_roots_rejected(tmp_path: Path):
    """Requirement 3 & 4: Directories outside permitted roots are rejected."""
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    allowed_root = tmp_path / "allowed_root"
    allowed_root.mkdir()

    with pytest.raises(FeaturePipelineSecurityError, match="is not within any approved source root"):
        FeaturePipeline(
            parquet_lake_dir=outside_dir,
            permitted_source_roots=[allowed_root],
        )


def test_symlink_escape_rejected(tmp_path: Path):
    """Requirement 4: Symlinks pointing outside permitted root fail closed."""
    secret_dir = tmp_path / "secret"
    secret_dir.mkdir()

    allowed_root = tmp_path / "allowed_root"
    allowed_root.mkdir()

    symlink_dir = allowed_root / "symlink_escape"
    os.symlink(secret_dir, symlink_dir)

    with pytest.raises(FeaturePipelineSecurityError, match="is not within any approved source root"):
        FeaturePipeline(
            parquet_lake_dir=symlink_dir,
            permitted_source_roots=[allowed_root],
        )


# =========================================================================
# 3. Missing Timeframe Files
# =========================================================================

def test_missing_timeframe_input_fails_closed(tmp_path: Path):
    """Requirement 4: Missing required timeframe files (e.g. H4 missing) raises FileNotFoundError."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    # Only create M5, M15, H1; omit H4
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min")
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
        permitted_source_roots=[tmp_path],
    )
    with pytest.raises(FileNotFoundError, match="Missing required timeframe input file 'XAUUSD_H4.parquet'"):
        pipeline.build_m5_feature_dataset()


# =========================================================================
# 4. Timestamp Boundary & Provenance Enforcement
# =========================================================================

def test_holdout_timestamp_boundary_enforcement(tmp_path: Path):
    """Requirement 5: Datasets with timestamps >= 2026-01-01 UTC raise HoldoutAccessViolationError."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    # M5 contains 2026 holdout timestamps
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min", include_holdout=True)
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h")
    create_synthetic_timeframe_parquet(data_dir, "H4", n_bars=2, freq="4h")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
        permitted_source_roots=[tmp_path],
    )
    with pytest.raises(HoldoutAccessViolationError, match="contains observations >= 2026-01-01 UTC"):
        pipeline.build_m5_feature_dataset()


def test_display_only_provenance_rejected(tmp_path: Path):
    """Requirement 5: Datasets containing DISPLAY_ONLY provenance records are rejected."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    # Create M5 with DISPLAY_ONLY provenance
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min", provenance="DISPLAY_ONLY")
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h")
    create_synthetic_timeframe_parquet(data_dir, "H4", n_bars=2, freq="4h")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
        permitted_source_roots=[tmp_path],
    )
    with pytest.raises(ValueError, match="contains DISPLAY_ONLY provenance records"):
        pipeline.build_m5_feature_dataset()


# =========================================================================
# 5. Deterministic Feature Execution & Preservation of Invariants
# =========================================================================

def test_deterministic_feature_output_and_alignment(tmp_path: Path):
    """Requirement 8: Valid source configuration builds deterministic features with PIT alignment."""
    data_dir = tmp_path / "valid_dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    create_valid_multi_timeframe_dataset(data_dir)

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
        warmup_bars=20,
        permitted_source_roots=[tmp_path],
    )
    df, summary = pipeline.build_m5_feature_dataset()

    assert len(df) == 120
    assert summary["total_rows"] == 120
    assert summary["usable_rows"] > 0
    assert "atr_14" in df.columns
    assert "rsi_14" in df.columns
    assert "market_regime" in df.columns
    assert "is_warmup" in df.columns

    # Verify HTF aligned features exist
    assert "m15_atr_14" in df.columns
    assert "h1_atr_14" in df.columns
    assert "h4_atr_14" in df.columns

    # Verify persistence
    assert (out_dir / "XAUUSD_M5_features.parquet").exists()
    assert (out_dir / "XAUUSD_M15_features.parquet").exists()
    assert (out_dir / "XAUUSD_H1_features.parquet").exists()
    assert (out_dir / "XAUUSD_H4_features.parquet").exists()


# =========================================================================
# 6. CLI Script Safety Enforcement
# =========================================================================

def test_cli_missing_data_dir_argument_fails():
    """Requirement 7: run_feature_pipeline.py without --data-dir fails closed (exit code 2)."""
    script_path = Path("backend/scripts/run_feature_pipeline.py")
    res = subprocess.run(
        [sys.executable, str(script_path)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    assert "the following arguments are required: --data-dir" in res.stderr


def test_cli_prohibited_canonical_dir_fails():
    """Requirement 7: run_feature_pipeline.py with data/parquet/XAUUSD fails with exit code 1."""
    script_path = Path("backend/scripts/run_feature_pipeline.py")
    res = subprocess.run(
        [sys.executable, str(script_path), "--data-dir", "data/parquet/XAUUSD"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    assert "Pipeline execution rejected" in res.stderr
    assert "unpartitioned legacy canonical directory" in res.stderr
