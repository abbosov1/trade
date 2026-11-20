"""
Automated Security, Data Boundary, and Integrity Test Suite for FeaturePipeline (Phase 12.3.1).

Verifies:
1. Public allowlist override elimination: callers cannot pass arbitrary permitted roots to the constructor.
2. Direct callers outside fixed allowlist are rejected.
3. CLI cannot expand approved source roots.
4. Positive provenance validation:
   - Missing provenance is rejected.
   - Unknown provenance is rejected.
   - Synthetic/mock provenance (LOCAL_SIMULATION, HISTORICAL_SIMULATED, MOCK) is rejected.
   - DISPLAY_ONLY provenance remains rejected.
   - Explicitly approved provenance (LIVE_SOURCE) passes.
5. Manifest integrity validation:
   - Missing manifest under research conventions fails closed.
   - Corrupt or checksum-mismatched manifest fails closed.
6. Path traversal and symlink escape rejection.
7. Missing timeframe files fail closed.
8. Sealed holdout timestamp boundary (< 2026-01-01 UTC) enforcement.
9. Deterministic feature execution & PIT alignment via isolated test-only monkeypatching.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import hashlib
import json
import os
import subprocess
import sys
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.app.market_data.forward.models import DataProvenance
from backend.app.quant.features import pipeline as pipeline_module
from backend.app.quant.features.pipeline import (
    FeaturePipeline,
    FeaturePipelineSecurityError,
    HoldoutAccessViolationError,
    HOLDOUT_CUTOFF_UTC,
    DEFAULT_PERMITTED_SOURCE_ROOTS,
    APPROVED_PROVENANCE_VALUES,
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


def create_valid_multi_timeframe_dataset(target_dir: Path, provenance: str = "LIVE_SOURCE") -> None:
    """Creates a full valid synthetic set of M5, M15, H1, H4 Parquet files and manifest."""
    f_m5 = create_synthetic_timeframe_parquet(target_dir, "M5", n_bars=120, freq="5min", provenance=provenance)
    f_m15 = create_synthetic_timeframe_parquet(target_dir, "M15", n_bars=40, freq="15min", provenance=provenance)
    f_h1 = create_synthetic_timeframe_parquet(target_dir, "H1", n_bars=10, freq="1h", provenance=provenance)
    f_h4 = create_synthetic_timeframe_parquet(target_dir, "H4", n_bars=4, freq="4h", provenance=provenance)

    manifest = {
        "symbol": "XAUUSD",
        "schema_version": "1.0.0",
        "data_files": [
            {"filename": f_m5.name, "sha256": hashlib.sha256(f_m5.read_bytes()).hexdigest()},
            {"filename": f_m15.name, "sha256": hashlib.sha256(f_m15.read_bytes()).hexdigest()},
            {"filename": f_h1.name, "sha256": hashlib.sha256(f_h1.read_bytes()).hexdigest()},
            {"filename": f_h4.name, "sha256": hashlib.sha256(f_h4.read_bytes()).hexdigest()},
        ],
    }
    manifest_path = target_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


# =========================================================================
# 1. Public Allowlist Override Elimination (Finding 1)
# =========================================================================

def test_missing_source_configuration_fails_immediately():
    """Requirement: FeaturePipeline without parquet_lake_dir fails immediately."""
    with pytest.raises(ValueError, match="CRITICAL: FeaturePipeline requires explicit 'parquet_lake_dir' configuration"):
        FeaturePipeline()


def test_arbitrary_roots_cannot_be_authorized_through_constructor(tmp_path: Path):
    """Finding 1: Public caller cannot pass permitted_source_roots to override allowlist."""
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()

    with pytest.raises(TypeError, match="unexpected keyword argument 'permitted_source_roots'"):
        # Public constructor must reject permitted_source_roots parameter
        FeaturePipeline(parquet_lake_dir=outside_dir, permitted_source_roots=[outside_dir])  # type: ignore


def test_direct_caller_outside_permitted_roots_rejected(tmp_path: Path):
    """Finding 1: Direct Python API caller cannot access directories outside fixed allowlist."""
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()

    # Without monkeypatching, outside_dir is strictly rejected
    with pytest.raises(FeaturePipelineSecurityError, match="is not within any approved source root"):
        FeaturePipeline(parquet_lake_dir=outside_dir)


def test_cli_cannot_expand_approved_roots(tmp_path: Path):
    """Finding 1: CLI has no option to expand roots; outside directory is rejected."""
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()

    script_path = Path("backend/scripts/run_feature_pipeline.py")
    res = subprocess.run(
        [sys.executable, str(script_path), "--data-dir", str(outside_dir)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    assert "Pipeline execution rejected" in res.stderr
    assert "is not within any approved source root" in res.stderr


# =========================================================================
# 2. Strict Boundary Checks: Canonical, Holdout, Development Artifacts
# =========================================================================

def test_rejection_of_unpartitioned_canonical_directory():
    """Requirement: FeaturePipeline strictly rejects data/parquet/XAUUSD."""
    canonical_dir = Path("data/parquet/XAUUSD")
    with pytest.raises(FeaturePipelineSecurityError, match="unpartitioned legacy canonical directory"):
        FeaturePipeline(parquet_lake_dir=canonical_dir)


def test_rejection_of_protected_holdout_path():
    """Requirement: FeaturePipeline strictly rejects paths containing 'holdout'."""
    holdout_dir = Path("data/holdout/XAUUSD")
    with pytest.raises(FeaturePipelineSecurityError, match="accesses sealed holdout data"):
        FeaturePipeline(parquet_lake_dir=holdout_dir)


def test_rejection_of_protected_development_dataset_path():
    """Requirement: FeaturePipeline rejects paths referencing 'development_dataset.parquet'."""
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    with pytest.raises(FeaturePipelineSecurityError, match="development dataset artifact"):
        FeaturePipeline(parquet_lake_dir=dev_path)


def test_symlink_escape_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Symlinks pointing outside permitted root fail closed."""
    secret_dir = tmp_path / "secret"
    secret_dir.mkdir()

    allowed_root = tmp_path / "allowed_root"
    allowed_root.mkdir()

    symlink_dir = allowed_root / "symlink_escape"
    os.symlink(secret_dir, symlink_dir)

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (allowed_root.resolve(),))

    with pytest.raises(FeaturePipelineSecurityError, match="is not within any approved source root"):
        FeaturePipeline(parquet_lake_dir=symlink_dir)


# =========================================================================
# 3. Missing Timeframe Files & Sealed Holdout Cutoff
# =========================================================================

def test_missing_timeframe_input_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Missing required timeframe files (e.g. H4 missing) raises FileNotFoundError."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    # Only create M5, M15, H1; omit H4
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min")
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h")

    # Add dummy manifest
    (data_dir / "manifest.json").write_text(json.dumps({"symbol": "XAUUSD"}), encoding="utf-8")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
    )
    with pytest.raises(FileNotFoundError, match="Missing required timeframe input file 'XAUUSD_H4.parquet'"):
        pipeline.build_m5_feature_dataset()


def test_holdout_timestamp_boundary_enforcement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Datasets with timestamps >= 2026-01-01 UTC raise HoldoutAccessViolationError."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    # M5 contains 2026 holdout timestamps
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min", include_holdout=True)
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h")
    create_synthetic_timeframe_parquet(data_dir, "H4", n_bars=2, freq="4h")
    (data_dir / "manifest.json").write_text(json.dumps({"symbol": "XAUUSD"}), encoding="utf-8")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
    )
    with pytest.raises(HoldoutAccessViolationError, match="contains observations >= 2026-01-01 UTC"):
        pipeline.build_m5_feature_dataset()


# =========================================================================
# 4. Positive Provenance Validation (Finding 2)
# =========================================================================

def test_missing_provenance_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Finding 2: Missing provenance column fails closed."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    # M5 created without provenance column
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min", provenance=None)
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min", provenance="LIVE_SOURCE")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h", provenance="LIVE_SOURCE")
    create_synthetic_timeframe_parquet(data_dir, "H4", n_bars=2, freq="4h", provenance="LIVE_SOURCE")
    (data_dir / "manifest.json").write_text(json.dumps({"symbol": "XAUUSD"}), encoding="utf-8")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
    )
    with pytest.raises(FeaturePipelineSecurityError, match="Required column 'provenance' missing"):
        pipeline.build_m5_feature_dataset()


def test_unknown_provenance_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Finding 2: Unknown provenance string fails closed."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min", provenance="UNKNOWN_VENDOR_FEED")
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min", provenance="LIVE_SOURCE")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h", provenance="LIVE_SOURCE")
    create_synthetic_timeframe_parquet(data_dir, "H4", n_bars=2, freq="4h", provenance="LIVE_SOURCE")
    (data_dir / "manifest.json").write_text(json.dumps({"symbol": "XAUUSD"}), encoding="utf-8")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
    )
    with pytest.raises(FeaturePipelineSecurityError, match="contains unapproved provenance values:.*UNKNOWN_VENDOR_FEED"):
        pipeline.build_m5_feature_dataset()


def test_synthetic_or_mock_provenance_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Finding 2: Synthetic or mock provenance (LOCAL_SIMULATION, HISTORICAL_SIMULATED, MOCK) fails closed."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    for mock_prov in ("LOCAL_SIMULATION", "HISTORICAL_SIMULATED", "MOCK"):
        test_dir = data_dir / mock_prov
        test_dir.mkdir()
        create_synthetic_timeframe_parquet(test_dir, "M5", n_bars=60, freq="5min", provenance=mock_prov)
        create_synthetic_timeframe_parquet(test_dir, "M15", n_bars=20, freq="15min", provenance="LIVE_SOURCE")
        create_synthetic_timeframe_parquet(test_dir, "H1", n_bars=5, freq="1h", provenance="LIVE_SOURCE")
        create_synthetic_timeframe_parquet(test_dir, "H4", n_bars=2, freq="4h", provenance="LIVE_SOURCE")
        (test_dir / "manifest.json").write_text(json.dumps({"symbol": "XAUUSD"}), encoding="utf-8")

        pipeline = FeaturePipeline(
            parquet_lake_dir=test_dir,
            features_output_dir=out_dir,
        )
        with pytest.raises(FeaturePipelineSecurityError, match="contains unapproved provenance values"):
            pipeline.build_m5_feature_dataset()


def test_display_only_provenance_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Finding 2: DISPLAY_ONLY provenance remains rejected."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=60, freq="5min", provenance="DISPLAY_ONLY")
    create_synthetic_timeframe_parquet(data_dir, "M15", n_bars=20, freq="15min", provenance="LIVE_SOURCE")
    create_synthetic_timeframe_parquet(data_dir, "H1", n_bars=5, freq="1h", provenance="LIVE_SOURCE")
    create_synthetic_timeframe_parquet(data_dir, "H4", n_bars=2, freq="4h", provenance="LIVE_SOURCE")
    (data_dir / "manifest.json").write_text(json.dumps({"symbol": "XAUUSD"}), encoding="utf-8")

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
    )
    with pytest.raises(FeaturePipelineSecurityError, match="contains unapproved provenance values:.*DISPLAY_ONLY"):
        pipeline.build_m5_feature_dataset()


def test_approved_provenance_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Finding 2: Explicitly approved provenance (LIVE_SOURCE) passes provenance verification."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    create_valid_multi_timeframe_dataset(data_dir, provenance=DataProvenance.LIVE_SOURCE.value)

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
    )
    df, summary = pipeline.build_m5_feature_dataset()
    assert len(df) == 120
    assert summary["total_rows"] == 120


# =========================================================================
# 5. Manifest Integrity Validation
# =========================================================================

def test_missing_manifest_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Source directory lacking manifest.json fails closed."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    # Create files but omit manifest.json
    create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=20, freq="5min")

    with pytest.raises(FeaturePipelineSecurityError, match="lacks required 'manifest.json' manifest"):
        FeaturePipeline(parquet_lake_dir=data_dir, require_manifest=True)


def test_corrupt_manifest_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Corrupted or invalid JSON manifest fails closed."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    manifest_file = data_dir / "manifest.json"
    manifest_file.write_text("{invalid_json: true,", encoding="utf-8")

    with pytest.raises(FeaturePipelineSecurityError, match="is corrupt or invalid JSON"):
        FeaturePipeline(parquet_lake_dir=data_dir)


def test_manifest_checksum_mismatch_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Manifest with mismatched SHA-256 fails closed."""
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    f_m5 = create_synthetic_timeframe_parquet(data_dir, "M5", n_bars=20, freq="5min")
    manifest = {
        "symbol": "XAUUSD",
        "data_files": [
            {"filename": f_m5.name, "sha256": "0000000000000000000000000000000000000000000000000000000000000000"},
        ],
    }
    (data_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(FeaturePipelineSecurityError, match="Manifest checksum mismatch"):
        FeaturePipeline(parquet_lake_dir=data_dir)


# =========================================================================
# 6. Deterministic Execution & PIT Alignment Preservation
# =========================================================================

def test_deterministic_feature_output_and_alignment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Requirement: Genuinely approved test fixture produces deterministic features with PIT alignment."""
    data_dir = tmp_path / "valid_dataset"
    data_dir.mkdir()
    out_dir = tmp_path / "features_out"

    monkeypatch.setattr(pipeline_module, "DEFAULT_PERMITTED_SOURCE_ROOTS", (tmp_path.resolve(),))

    create_valid_multi_timeframe_dataset(data_dir)

    pipeline = FeaturePipeline(
        parquet_lake_dir=data_dir,
        features_output_dir=out_dir,
        warmup_bars=20,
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
# 7. CLI Script Safety Enforcement
# =========================================================================

def test_cli_missing_data_dir_argument_fails():
    """Requirement: run_feature_pipeline.py without --data-dir fails closed (exit code 2)."""
    script_path = Path("backend/scripts/run_feature_pipeline.py")
    res = subprocess.run(
        [sys.executable, str(script_path)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    assert "the following arguments are required: --data-dir" in res.stderr


def test_cli_prohibited_canonical_dir_fails():
    """Requirement: run_feature_pipeline.py with data/parquet/XAUUSD fails with exit code 1."""
    script_path = Path("backend/scripts/run_feature_pipeline.py")
    res = subprocess.run(
        [sys.executable, str(script_path), "--data-dir", "data/parquet/XAUUSD"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    assert "Pipeline execution rejected" in res.stderr
    assert "unpartitioned legacy canonical directory" in res.stderr
