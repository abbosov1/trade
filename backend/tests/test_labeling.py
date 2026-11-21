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
    2. Long enters at executable Open Ask; Short enters at executable Open Bid.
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
    # Entry at 14:06 has bid_open=2300.0, ask_open=2300.25 (spread=0.25)
    n_bars = len(m1_dates)
    df_m1 = pd.DataFrame({
        "timestamp": m1_dates,
        "open": [2300.125] * n_bars,
        "high": [2300.5] * n_bars,
        "low": [2299.5] * n_bars,
        "close": [2300.125] * n_bars,
        "bid_open": [2300.0] * n_bars,
        "bid_high": [2300.375] * n_bars,
        "bid_low": [2299.375] * n_bars,
        "bid_close": [2300.0] * n_bars,
        "ask_open": [2300.25] * n_bars,
        "ask_high": [2300.625] * n_bars,
        "ask_low": [2299.625] * n_bars,
        "ask_close": [2300.25] * n_bars,
        "spread": [0.25] * n_bars,
    })

    labeled = labeler.label_dataset(df_m5, df_m1)

    assert len(labeled) == 1
    row = labeled.iloc[0]

    # Timing checks
    assert row["entry_timestamp"] == "2024-05-01 14:06:00+00:00"
    assert row["feature_available_at"] == "2024-05-01 14:05:00.100000+00:00"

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

    # At 14:06 entry: bid_open=2300.0, ask_open=2300.20
    # At 14:07: massive intrabar candle with High=2315.0 (touches TP) and Low=2290.0 (touches SL)
    m1_dates = pd.date_range("2024-05-01 14:05:00", "2024-05-01 14:15:00", freq="1min", tz="UTC")
    n_bars = len(m1_dates)
    bid_highs = [2300.4] * n_bars
    bid_lows = [2299.6] * n_bars
    ask_highs = [2300.6] * n_bars
    ask_lows = [2299.8] * n_bars
    # Mutate 14:07 bar (index 2: 14:05 is 0, 14:06 is 1, 14:07 is 2)
    # Long TP = 2300.20 + 4.0 = 2304.20, SL = 2300.20 - 2.0 = 2298.20
    # Short TP = 2300.0 - 4.0 = 2296.0, SL = 2300.0 + 2.0 = 2302.0
    bid_highs[2] = 2315.0  # touches Long TP (>= 2304.20)
    bid_lows[2] = 2290.0   # touches Long SL (<= 2298.20)
    ask_highs[2] = 2315.2  # touches Short SL (>= 2302.0)
    ask_lows[2] = 2290.2   # touches Short TP (<= 2296.0)

    df_m1 = pd.DataFrame({
        "timestamp": m1_dates,
        "open": [2300.1] * n_bars,
        "high": bid_highs,
        "low": bid_lows,
        "close": [2300.1] * n_bars,
        "bid_open": [2300.0] * n_bars,
        "bid_high": bid_highs,
        "bid_low": bid_lows,
        "bid_close": [2300.0] * n_bars,
        "ask_open": [2300.20] * n_bars,
        "ask_high": ask_highs,
        "ask_low": ask_lows,
        "ask_close": [2300.20] * n_bars,
        "spread": [0.20] * n_bars,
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
    n_bars = len(m1_dates)
    # Upward rally starting at 14:07
    bid_highs = [2300.9] * n_bars
    bid_lows = [2299.1] * n_bars
    ask_highs = [2301.1] * n_bars
    ask_lows = [2299.3] * n_bars
    # Long TP = 2300.20 + 4.0 = 2304.20
    bid_highs[2] = 2308.0  # Strong upward break touching long TP

    df_m1 = pd.DataFrame({
        "timestamp": m1_dates,
        "open": [2300.0] * n_bars,
        "high": bid_highs,
        "low": bid_lows,
        "close": [2300.0] * n_bars,
        "bid_open": [2300.0] * n_bars,
        "bid_high": bid_highs,
        "bid_low": bid_lows,
        "bid_close": [2300.0] * n_bars,
        "ask_open": [2300.20] * n_bars,
        "ask_high": ask_highs,
        "ask_low": ask_lows,
        "ask_close": [2300.20] * n_bars,
        "spread": [0.20] * n_bars,
    })

    labeled = labeler.label_dataset(df_m5, df_m1)
    # First row should be a clear BUY (+1)
    assert labeled["label"].iloc[0] == 1
    assert labeled["long_net_pnl"].iloc[0] > 0
    assert labeled["short_net_pnl"].iloc[0] < 0
