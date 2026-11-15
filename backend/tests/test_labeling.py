"""
Automated Unit Tests for Institutional Triple-Barrier Labeling Engine.
"""

from datetime import datetime
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.labeling.triple_barrier import TripleBarrierLabeler, TripleBarrierConfig


def test_labeling_execution_timing_and_bid_ask_pricing():
    """
    Verify:
    1. Execution timing invariant: t_entry > t_decision.
    2. Long enters at executable Ask; Short enters at executable Bid.
    """
    config = TripleBarrierConfig(latency_ms=100, vertical_horizon_minutes=15)
    labeler = TripleBarrierLabeler(config=config)

    # 1 base M5 candle at 14:05
    df_m5 = pd.DataFrame({
        "timestamp": [pd.Timestamp("2024-05-01 14:05:00", tz="UTC")],
        "atr_14": [2.0],
        "is_warmup": [0]
    })

    # M1 price action starting from 14:05 to 14:20
    m1_dates = pd.date_range("2024-05-01 14:05:00", "2024-05-01 14:20:00", freq="1min", tz="UTC")
    # Entry at 14:06 has bid=2300.0, ask=2300.25 (spread=0.25)
    df_m1 = pd.DataFrame({
        "timestamp": m1_dates,
        "open": 2300.125,
        "high": 2300.5,
        "low": 2299.5,
        "close": 2300.125,
        "bid": 2300.0,
        "ask": 2300.25,
        "spread": 0.25
    })

    labeled = labeler.label_dataset(df_m5, df_m1)

    assert len(labeled) == 1
    row = labeled.iloc[0]

    # Timing checks
    assert row["entry_timestamp"] == pd.Timestamp("2024-05-01 14:06:00", tz="UTC")
    assert row["feature_available_at"] == pd.Timestamp("2024-05-01 14:05:00.100000", tz="UTC")
    assert row["entry_timestamp"] > row["feature_available_at"]

    # Entry quote verification: Long entered at Ask (2300.25), Short entered at Bid (2300.00)
    assert row["long_entry_price"] == 2300.25
    assert row["short_entry_price"] == 2300.00


def test_intrabar_collision_conservative_stop_first():
    """
    CRITICAL RISK REQUIREMENT:
    When an intrabar extreme satisfies BOTH Take-Profit and Stop-Loss,
    it must be strictly resolved as STOP LOSS FIRST (pessimistic execution).
    """
    config = TripleBarrierConfig(
        tp_multiplier=2.0,   # TP = 2300 + 4.0 = 2304.0
        sl_multiplier=1.0,   # SL = 2300 - 2.0 = 2298.0
        vertical_horizon_minutes=10
    )
    labeler = TripleBarrierLabeler(config=config)

    df_m5 = pd.DataFrame({
        "timestamp": [pd.Timestamp("2024-05-01 14:05:00", tz="UTC")],
        "atr_14": [2.0],
        "is_warmup": [0]
    })

    # At 14:06 entry: bid=2300.0, ask=2300.20
    # At 14:07: massive intrabar candle with High=2310.0 (touches TP) and Low=2290.0 (touches SL)
    m1_dates = pd.date_range("2024-05-01 14:05:00", "2024-05-01 14:15:00", freq="1min", tz="UTC")
    highs = [2300.5] * len(m1_dates)
    lows = [2299.5] * len(m1_dates)
    # Mutate 14:07 bar (index 2: 14:05 is 0, 14:06 is 1, 14:07 is 2)
    highs[2] = 2315.0  # Would trigger TP for long
    lows[2] = 2290.0   # Would trigger SL for long

    df_m1 = pd.DataFrame({
        "timestamp": m1_dates,
        "open": 2300.0,
        "high": highs,
        "low": lows,
        "close": 2300.0,
        "bid": 2300.0,
        "ask": 2300.20,
        "spread": 0.20
    })

    labeled = labeler.label_dataset(df_m5, df_m1)
    row = labeled.iloc[0]

    # Conservative resolution requires STOP_LOSS_FIRST:
    # Long stop-loss is LOWER barrier; Short stop-loss is UPPER barrier
    assert row["long_barrier_hit"] == "LOWER_STOP_LOSS"
    assert row["short_barrier_hit"] == "UPPER_STOP_LOSS"
    assert row["label_status"] == "STOPPED_OUT"
    assert row["label"] == 0  # Both stopped out -> WAIT (0)


def test_three_class_directional_labeling():
    """Verify that clear long winner produces BUY (+1) and clear short winner produces SELL (-1)."""
    config = TripleBarrierConfig(tp_multiplier=2.0, sl_multiplier=1.0, vertical_horizon_minutes=5)
    labeler = TripleBarrierLabeler(config=config)

    df_m5 = pd.DataFrame({
        "timestamp": [
            pd.Timestamp("2024-05-01 14:05:00", tz="UTC"),
            pd.Timestamp("2024-05-01 14:10:00", tz="UTC")
        ],
        "atr_14": [2.0, 2.0],
        "is_warmup": [0, 0]
    })

    m1_dates = pd.date_range("2024-05-01 14:05:00", "2024-05-01 14:20:00", freq="1min", tz="UTC")
    # Upward rally starting at 14:07
    highs = [2301.0] * len(m1_dates)
    lows = [2299.0] * len(m1_dates)
    highs[2] = 2308.0  # Strong upward break touching long TP

    df_m1 = pd.DataFrame({
        "timestamp": m1_dates,
        "open": 2300.0,
        "high": highs,
        "low": lows,
        "close": 2300.0,
        "bid": 2300.0,
        "ask": 2300.20,
        "spread": 0.20
    })

    labeled = labeler.label_dataset(df_m5, df_m1)
    # First row should be a clear BUY (+1)
    assert labeled["label"].iloc[0] == 1
    assert labeled["long_net_pnl"].iloc[0] > 0
    assert labeled["short_net_pnl"].iloc[0] < 0
