"""
Unit & Integration Tests for Phase 4 Step 2.1:
Dataset Reconciliation, Holdout Isolation, and Execution-Cost Audit.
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
    HOLDOUT_DIR,
    DEFAULT_DEV_LABELED_PATH
)
from backend.app.quant.models.cost_model import ExecutionCostModel, COST_SCENARIOS
from backend.app.quant.labeling.triple_barrier import TripleBarrierLabeler, TripleBarrierConfig


def test_row_count_reconciliation_and_1072_discrepancy():
    """Verify exact partition arithmetic and reconcile the 1,072 quote-availability exclusions."""
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    holdout_path = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    features_path = Path("data/features/XAUUSD/XAUUSD_M5_features.parquet")

    assert dev_path.exists(), "Dev dataset missing"
    assert holdout_path.exists(), "Holdout dataset missing"
    assert features_path.exists(), "Feature dataset missing"

    df_dev = pd.read_parquet(dev_path)
    df_holdout = pd.read_parquet(holdout_path)
    df_feat = pd.read_parquet(features_path)

    # 1. Total M5 bar count matches
    total_m5 = len(df_feat)
    assert total_m5 == 342799
    assert len(df_dev) + len(df_holdout) == total_m5
    assert len(df_dev) == 283676
    assert len(df_holdout) == 59123

    # 2. Warmup quarantine arithmetic
    dev_warmup = (df_dev["is_warmup"] == 1).sum()
    assert dev_warmup == 8891
    dev_post_warmup = len(df_dev) - dev_warmup
    assert dev_post_warmup == 274785

    # 3. Exactly 1,072 ENTRY_UNAVAILABLE exclusions in post-warmup dev
    entry_unavail = ((df_dev["is_warmup"] == 0) & (df_dev["label_status"] == "ENTRY_UNAVAILABLE")).sum()
    assert entry_unavail == 1072

    # 4. Usable development rows evaluated for label distribution
    dev_usable = df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] != "ENTRY_UNAVAILABLE")]
    assert len(dev_usable) == 273713
    assert dev_post_warmup - entry_unavail == len(dev_usable)

    # 5. Full reconciliation identity
    assert dev_warmup + entry_unavail + len(dev_usable) == len(df_dev)

    # 6. Verify why the 1,072 rows occurred: market maintenance halts & weekend breaks
    unavail_df = df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] == "ENTRY_UNAVAILABLE")]
    dts = pd.to_datetime(unavail_df["timestamp"])
    weekdays = dts.dt.day_name()
    hours = dts.dt.hour
    minutes = dts.dt.minute

    # Mon-Thu daily rollover/maintenance breaks at 21:00 or 22:00 UTC
    mon_thu_breaks = ((weekdays.isin(["Monday", "Tuesday", "Wednesday", "Thursday"])) & (hours.isin([21, 22])) & (minutes == 0)).sum()
    assert mon_thu_breaks == 774

    # Friday weekend market closes
    friday_closes = (weekdays == "Friday").sum()
    assert friday_closes == 202

    # Holidays / early closes / brief gaps
    other_halts = len(unavail_df) - mon_thu_breaks - friday_closes
    assert other_halts == 96


def test_holdout_physical_isolation_and_no_master_in_labels_dir():
    """Verify that unpartitioned master labeled file is absent from normal training directory."""
    labels_dir = Path("data/labels/XAUUSD")
    master_file = labels_dir / "XAUUSD_M5_labeled.parquet"

    # Crucial security guarantee: Master file must NOT exist in data/labels/
    assert not master_file.exists(), (
        f"CRITICAL ISOLATION BREACH: {master_file} must not exist in training data directory. "
        f"Training data must contain development partition only."
    )

    # Development file must be present
    dev_file = labels_dir / "XAUUSD_M5_labeled_dev_2022_2025.parquet"
    assert dev_file.exists()


def test_training_loader_guards_and_anti_leakage():
    """Verify that training data loader enforces anti-leakage guards."""
    # 1. Normal load of development dataset
    df_dev = load_development_labeled_dataset()
    assert len(df_dev) == 273713
    assert (df_dev["is_warmup"] == 0).all()
    assert (df_dev["label_status"] != "ENTRY_UNAVAILABLE").all()
    assert pd.to_datetime(df_dev["timestamp"]).max() < pd.Timestamp("2026-01-01 00:00:00+00:00")

    # 2. Guard: Attempting to load from data/holdout/ raises HoldoutAccessViolationError
    holdout_file = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    with pytest.raises(HoldoutAccessViolationError):
        load_development_labeled_dataset(file_path=holdout_file)

    # 3. Guard: Passing a directory instead of a file raises ValueError (no wildcard loading)
    with pytest.raises(ValueError):
        load_development_labeled_dataset(file_path=Path("data/labels/XAUUSD"))

    # 4. Guard: Dataset containing 2026 timestamps raises HoldoutTimestampLeakageError
    leaky_df = pd.DataFrame({
        "timestamp": [
            pd.Timestamp("2025-12-31 23:55:00+00:00"),
            pd.Timestamp("2026-01-01 00:00:00+00:00")  # Leaked row!
        ],
        "is_warmup": [0, 0],
        "label_status": ["HIT_TARGET", "HIT_TARGET"]
    })
    tmp_path = Path("data/labels/XAUUSD/tmp_leaky_test.parquet")
    leaky_df.to_parquet(tmp_path)
    try:
        with pytest.raises(HoldoutTimestampLeakageError):
            load_development_labeled_dataset(file_path=tmp_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_holdout_checksum_integrity_unexamined():
    """Verify holdout SHA-256 integrity without inspecting outcome distributions."""
    holdout_path = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    assert holdout_path.exists()

    h = hashlib.sha256()
    with open(holdout_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    sha256_actual = h.hexdigest()

    expected_sha256 = "e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa"
    assert sha256_actual == expected_sha256, f"Holdout checksum modified! Expected {expected_sha256}, got {sha256_actual}"


def test_cost_accounting_spread_and_slippage():
    """Verify that spread is embedded in Ask/Bid and not double counted, and commission/slippage are round-turn."""
    cost_model = COST_SCENARIOS["conservative_spot_gold"]

    # Verify round-turn vs per-side conventions
    assert cost_model.commission_round_turn_usd == 0.05
    assert cost_model.commission_per_side_usd == 0.025
    assert cost_model.slippage_round_turn_usd == 0.10
    assert cost_model.slippage_per_side_usd == 0.05
    assert cost_model.total_friction_per_ounce_usd == 0.15

    # LONG: Entry at Ask 2000.50, Exit at Bid 2005.00
    # Gross PnL = 2005.00 - 2000.50 = +4.50 (Spread is already embedded in 2000.50 Ask vs 2005.00 Bid)
    # Net PnL = 4.50 - 0.15 = +4.35
    net_long = cost_model.calculate_net_pnl(side="BUY", entry_price=2000.50, exit_price=2005.00, quantity_ounces=1.0)
    assert net_long == 4.35

    # SHORT: Entry at Bid 2005.00, Exit at Ask 2000.50
    # Gross PnL = 2005.00 - 2000.50 = +4.50
    # Net PnL = 4.50 - 0.15 = +4.35
    net_short = cost_model.calculate_net_pnl(side="SELL", entry_price=2005.00, exit_price=2000.50, quantity_ounces=1.0)
    assert net_short == 4.35

    # ZERO COST SPREAD ONLY:
    # Overhead beyond spread must be exactly 0.00
    zero_model = COST_SCENARIOS["zero_cost_spread_only"]
    assert zero_model.total_friction_per_ounce_usd == 0.00
    zero_pnl = zero_model.calculate_net_pnl(side="BUY", entry_price=2000.50, exit_price=2005.00)
    assert zero_pnl == 4.50


def test_dual_touch_collision_and_stop_priority():
    """Verify that intrabar dual-touch collisions deterministically resolve with Stop-Loss priority."""
    # When long hits TP and SL simultaneously inside the same 1-minute bar,
    # collision policy must resolve as LOWER_STOP_LOSS, never UPPER_TAKE_PROFIT.
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    df_dev = pd.read_parquet(dev_path)

    # Filter to collision bars
    col_bars = df_dev[df_dev["is_collision"] == True]
    assert len(col_bars) > 0, "No collisions detected"

    # All resolved collisions must have collision_resolved_by == STOP_LOSS_PRIORITY
    assert (col_bars["collision_resolved_by"] == "STOP_LOSS_PRIORITY").all()

    # If long had a collision, long_barrier_hit MUST be LOWER_STOP_LOSS
    long_cols = df_dev[df_dev["long_collision"] == True]
    assert (long_cols["long_barrier_hit"] == "LOWER_STOP_LOSS").all()

    # If short had a collision, short_barrier_hit MUST be UPPER_STOP_LOSS (adverse barrier above entry)
    short_cols = df_dev[df_dev["short_collision"] == True]
    assert (short_cols["short_barrier_hit"] == "UPPER_STOP_LOSS").all()


def test_barrier_outcome_and_label_mutual_exclusivity():
    """Verify that class labels {-1, 0, +1} are mutually exclusive and match barrier returns."""
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    df_dev = pd.read_parquet(dev_path)
    usable = df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] != "ENTRY_UNAVAILABLE")]

    # Labels must be strictly in {-1, 0, 1}
    assert set(usable["label"].unique()).issubset({-1, 0, 1})

    # BUY (+1) requires long_net_pnl > 0 and short_net_pnl <= 0
    buys = usable[usable["label"] == 1]
    assert (buys["long_net_pnl"] > 0).all()
    assert (buys["short_net_pnl"] <= 0).all()

    # SELL (-1) requires short_net_pnl > 0 and long_net_pnl <= 0
    sells = usable[usable["label"] == -1]
    assert (sells["short_net_pnl"] > 0).all()
    assert (sells["long_net_pnl"] <= 0).all()

    # WAIT (0) cannot have unambiguous single-side profit > 0
    waits = usable[usable["label"] == 0]
    ambiguous_profit = (waits["long_net_pnl"] > 0) & (waits["short_net_pnl"] <= 0)
    assert ambiguous_profit.sum() == 0
