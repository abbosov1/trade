"""
Automated Unit & Integration Tests for Phase 4 Step 2 Rebuild:
Feature engineering, dynamic H4 warmup, MTF causal alignment,
triple-barrier labeling, cost sensitivities, and sealed holdout isolation.
"""

import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.features.pipeline import FeaturePipeline
from backend.app.quant.labeling.triple_barrier import TripleBarrierLabeler, TripleBarrierConfig
from backend.app.quant.models.cost_model import COST_SCENARIOS


def test_h4_dynamic_warmup_and_indicator_convergence():
    """Verify that dynamic warmup correctly isolates the 200 H4 bars lookback."""
    feat_path = Path("data/features/XAUUSD/XAUUSD_M5_features.parquet")
    assert feat_path.exists(), "M5 feature parquet missing"

    df_feat = pd.read_parquet(feat_path)
    h4_path = Path("data/parquet/XAUUSD/XAUUSD_H4.parquet")
    df_h4 = pd.read_parquet(h4_path)

    # 200th H4 bar timestamp
    cutoff_ts = df_h4["timestamp"].iloc[200]
    expected_warmup_count = len(df_feat[df_feat["timestamp"] < cutoff_ts])

    actual_warmup_count = int(df_feat["is_warmup"].sum())
    assert actual_warmup_count == expected_warmup_count
    assert actual_warmup_count == 8891

    # After warmup cutoff, core indicators should have zero NaNs
    post_warmup = df_feat[df_feat["is_warmup"] == 0]
    for col in ("atr_14", "rsi_14", "macd_hist", "ema_200", "h1_ema_200", "h4_ema_200"):
        assert post_warmup[col].isnull().sum() == 0, f"NaNs detected in {col} post-warmup"


def test_sealed_holdout_isolation_and_checksum():
    """Verify that final holdout is partitioned separately, sealed, and strictly covers 2026."""
    holdout_path = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    master_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled.parquet")

    assert holdout_path.exists(), "Holdout dataset missing"
    assert dev_path.exists(), "Dev dataset missing"
    # Strict access isolation: master all-period file must NOT exist in training directory
    assert not master_path.exists(), "Master all-period file should not reside in training directory"

    df_holdout = pd.read_parquet(holdout_path)
    df_dev = pd.read_parquet(dev_path)

    # Exact row reconciliation
    assert len(df_dev) + len(df_holdout) == 342799
    assert len(df_holdout) == 59123
    assert len(df_dev) == 283676

    # Strict boundary check: dev ends in 2025, holdout starts in 2026
    cutoff = pd.Timestamp("2026-01-01 00:00:00", tz="UTC")
    assert df_dev["timestamp"].max() < cutoff
    assert df_holdout["timestamp"].min() >= cutoff

    # Checksum verification
    h = hashlib.sha256()
    with open(holdout_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    assert h.hexdigest() == "e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa"


def test_cost_sensitivity_scenarios():
    """Verify that multi-scenario cost calculations correctly scale friction tiers."""
    dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    df_dev = pd.read_parquet(dev_path)
    usable = df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] != "ENTRY_UNAVAILABLE")]

    # Friction tiers: ideal (0) < baseline (0.085) < conservative (0.15) < stress (0.32)
    # Net PnL must strictly follow: ideal > baseline > conservative > stress
    valid_longs = usable.dropna(subset=["long_net_pnl_ideal", "long_net_pnl_baseline", "long_net_pnl", "long_net_pnl_stress"])
    sample = valid_longs.iloc[:100]

    assert (sample["long_net_pnl_ideal"] >= sample["long_net_pnl_baseline"]).all()
    assert (sample["long_net_pnl_baseline"] >= sample["long_net_pnl"]).all()
    assert (sample["long_net_pnl"] >= sample["long_net_pnl_stress"]).all()


def test_mtf_boundary_transitions():
    """Verify point-in-time boundary transitions around hour and 4-hour boundaries."""
    feat_path = Path("data/features/XAUUSD/XAUUSD_M5_features.parquet")
    df = pd.read_parquet(feat_path)

    # Find an arbitrary hour transition, e.g. 14:00 to 15:00 UTC
    # Filter 14:50, 14:55, 15:00, 15:05
    sub = df[(df["timestamp"] >= "2024-05-15 14:45:00+00:00") & (df["timestamp"] <= "2024-05-15 15:10:00+00:00")]
    assert len(sub) == 6

    # M5 bars at 14:45, 14:50, 14:55 must have identical H1 features (attached from 14:00 H1 close)
    h1_val_1445 = sub.loc[sub["timestamp"] == "2024-05-15 14:45:00+00:00", "h1_close"].iloc[0]
    h1_val_1450 = sub.loc[sub["timestamp"] == "2024-05-15 14:50:00+00:00", "h1_close"].iloc[0]
    h1_val_1455 = sub.loc[sub["timestamp"] == "2024-05-15 14:55:00+00:00", "h1_close"].iloc[0]
    assert h1_val_1445 == h1_val_1450 == h1_val_1455

    # At 15:00:00, the new H1 bar completes and closes, so h1_close may update to reflect 15:00 H1 close
    h1_val_1500 = sub.loc[sub["timestamp"] == "2024-05-15 15:00:00+00:00", "h1_close"].iloc[0]
    h1_val_1505 = sub.loc[sub["timestamp"] == "2024-05-15 15:05:00+00:00", "h1_close"].iloc[0]
    assert h1_val_1500 == h1_val_1505
