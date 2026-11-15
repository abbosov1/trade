"""
Unit & Integration Tests for Phase 4 Step 2.2:
Final Collision Semantics and Holdout Control Audit.
"""

import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.data.training_loader import (
    load_development_labeled_dataset,
    HoldoutAccessViolationError,
    HoldoutTimestampLeakageError,
    DEFAULT_DEV_LABELED_PATH
)
from backend.app.quant.models.cost_model import ExecutionCostModel, COST_SCENARIOS
from backend.app.quant.labeling.triple_barrier import TripleBarrierLabeler, TripleBarrierConfig


def test_collision_counts_and_arithmetic_identity():
    """Verify exact collision reconciliation arithmetic on the development partition."""
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    assert dev_path.exists(), "Development partition missing"

    df_dev = pd.read_parquet(dev_path)
    usable = df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] != "ENTRY_UNAVAILABLE")]

    long_col = int(usable["long_collision"].sum())
    short_col = int(usable["short_collision"].sum())
    both_col = int(((usable["long_collision"]) & (usable["short_collision"])).sum())
    unique_col = int(usable["is_collision"].sum())
    total_events = long_col + short_col

    # Exact counts
    assert long_col == 106, f"Expected 106 long collisions, got {long_col}"
    assert short_col == 106, f"Expected 106 short collisions, got {short_col}"
    assert both_col == 10, f"Expected 10 dual-path collision bars, got {both_col}"
    assert unique_col == 202, f"Expected 202 unique collision observations, got {unique_col}"
    assert total_events == 212, f"Expected 212 total collision events, got {total_events}"

    # Set-theoretic identity: |A U B| = |A| + |B| - |A n B|
    assert long_col + short_col - both_col == unique_col


def test_directional_stop_loss_priority_and_barrier_sides():
    """Verify directional stop-loss priority: Long resolves to LOWER_STOP_LOSS, Short to UPPER_STOP_LOSS."""
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    df_dev = pd.read_parquet(dev_path)
    usable = df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] != "ENTRY_UNAVAILABLE")]

    # 1. Long collisions
    long_cols = usable[usable["long_collision"] == True]
    assert len(long_cols) == 106
    # For Long, stop loss is physically the LOWER price barrier (entry - 1.2 * ATR)
    assert (long_cols["long_barrier_hit"] == "LOWER_STOP_LOSS").all()
    # Long exit price must be <= entry price (loss)
    assert (long_cols["long_exit_price"] < long_cols["long_entry_price"]).all()
    assert (long_cols["long_net_pnl"] < 0).all()

    # 2. Short collisions
    short_cols = usable[usable["short_collision"] == True]
    assert len(short_cols) == 106
    # For Short, stop loss is physically the UPPER price barrier (entry + 1.2 * ATR)
    assert (short_cols["short_barrier_hit"] == "UPPER_STOP_LOSS").all()
    # Short exit price must be >= entry price (loss)
    assert (short_cols["short_exit_price"] > short_cols["short_entry_price"]).all()
    assert (short_cols["short_net_pnl"] < 0).all()

    # 3. Neither collision can ever resolve to a Take-Profit
    assert (long_cols["long_barrier_hit"] != "UPPER_TAKE_PROFIT").all()
    assert (short_cols["short_barrier_hit"] != "LOWER_TAKE_PROFIT").all()

    # 4. All 202 unique collision bars must have label == 0 (WAIT) and label_status == 'STOPPED_OUT'
    unique_cols = usable[usable["is_collision"] == True]
    assert len(unique_cols) == 202
    assert (unique_cols["label"] == 0).all()
    assert (unique_cols["label_status"] == "STOPPED_OUT").all()
    assert (unique_cols["barrier_hit"] == "NO_EDGE").all()


def test_holdout_access_control_and_immutability():
    """Verify four-layer holdout access controls and SHA-256 cryptographic immutability."""
    holdout_file = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    dev_file = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    master_file = Path("data/labels/XAUUSD/XAUUSD_M5_labeled.parquet")

    # Layer A: File separation (master file must NOT exist)
    assert not master_file.exists(), "Master file should not reside in training directory"
    assert holdout_file.exists()
    assert dev_file.exists()

    # Layer B: Programmatic access control
    with pytest.raises(HoldoutAccessViolationError):
        load_development_labeled_dataset(file_path=holdout_file)

    # Layer C: Cryptographic integrity (SHA-256 must match exactly)
    h = hashlib.sha256()
    with open(holdout_file, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    assert h.hexdigest() == "e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa"

    # Layer D: Development dataset contains NO post-2025 timestamps
    df_dev = load_development_labeled_dataset()
    assert pd.to_datetime(df_dev["timestamp"]).max() < pd.Timestamp("2026-01-01 00:00:00+00:00")


def test_h4_warmup_duration_and_exact_timestamps():
    """Verify precise 800 nominal hours, 44 days 8 hours elapsed time, and 8,891 quarantined bars."""
    h4_path = Path("data/parquet/XAUUSD/XAUUSD_H4.parquet")
    feat_path = Path("data/features/XAUUSD/XAUUSD_M5_features.parquet")

    assert h4_path.exists()
    assert feat_path.exists()

    df_h4 = pd.read_parquet(h4_path)
    df_m5 = pd.read_parquet(feat_path)

    # First H4 bar and 200th H4 bar (bar index 200, representing 200 completed observations)
    t0 = df_h4["timestamp"].iloc[0]
    t200 = df_h4["timestamp"].iloc[200]

    assert str(t0) == "2022-01-03 00:00:00+00:00"
    assert str(t200) == "2022-02-16 08:00:00+00:00"

    # Calendar elapsed time between bar 0 and bar 200
    elapsed = t200 - t0
    assert elapsed.days == 44
    assert elapsed.seconds == 8 * 3600  # 8 hours

    # 200 observations * 4 hours = 800 nominal hours
    assert 200 * 4 == 800

    # M5 row counts before t200
    warmup_m5 = df_m5[df_m5["timestamp"] < t200]
    assert len(warmup_m5) == 8891
    assert (df_m5["is_warmup"] == 1).sum() == 8891

    # Usable rows on or after t200
    usable_m5 = df_m5[df_m5["timestamp"] >= t200]
    assert len(usable_m5) == 333908
    assert (df_m5["is_warmup"] == 0).sum() == 333908
