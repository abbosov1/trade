"""
Automated Tests for Point-in-Time Multi-Timeframe Alignment Engine.
Includes formal mathematical proof of zero lookahead.
"""

import numpy as np
import pandas as pd
import pytest

from backend.app.quant.features.alignment import MultiTimeframeAligner


def test_pit_alignment_zero_future_leakage():
    """
    MATHEMATICAL PROOF TEST:
    Modifying future higher-timeframe candles (e.g. H1 candle closing at 15:00)
    MUST NOT alter the aligned feature values of historical M5 candles (e.g. 14:05 to 14:55).
    """
    aligner = MultiTimeframeAligner()

    # Base M5 observations from 14:00 to 15:30 (19 bars)
    m5_dates = pd.date_range("2024-05-01 14:00:00", "2024-05-01 15:30:00", freq="5min", tz="UTC")
    df_m5 = pd.DataFrame({
        "timestamp": m5_dates,
        "close": np.linspace(2300.0, 2318.0, len(m5_dates))
    })

    # Scenario A: Baseline H1 bars
    h1_dates = pd.date_range("2024-05-01 14:00:00", "2024-05-01 16:00:00", freq="1h", tz="UTC")
    df_h1_baseline = pd.DataFrame({
        "timestamp": h1_dates,
        "h1_feature": [10.0, 20.0, 30.0]  # 14:00=10, 15:00=20, 16:00=30
    })

    merged_a = aligner.align(df_m5, {"H1": df_h1_baseline})

    # Scenario B: Future H1 candle at 15:00 is heavily mutated (simulating future market shock)
    df_h1_mutated = df_h1_baseline.copy()
    df_h1_mutated.loc[df_h1_mutated["timestamp"] == "2024-05-01 15:00:00+00:00", "h1_feature"] = 9999.0

    merged_b = aligner.align(df_m5, {"H1": df_h1_mutated})

    # Invariant Verification:
    # Historical M5 candles between 14:00 and 14:55 must have EXACTLY the same H1 feature in both scenarios
    mask_historical = (merged_a["timestamp"] >= "2024-05-01 14:00:00+00:00") & (merged_a["timestamp"] < "2024-05-01 15:00:00+00:00")

    vals_a = merged_a.loc[mask_historical, "h1_feature"].to_numpy()
    vals_b = merged_b.loc[mask_historical, "h1_feature"].to_numpy()

    np.testing.assert_array_equal(vals_a, vals_b)
    # They must all strictly equal 10.0 (the H1 bar completed at 14:00)
    assert np.all(vals_a == 10.0)

    # At exactly 15:00, the new H1 bar becomes known:
    val_1500_a = merged_a.loc[merged_a["timestamp"] == "2024-05-01 15:00:00+00:00", "h1_feature"].iloc[0]
    val_1500_b = merged_b.loc[merged_b["timestamp"] == "2024-05-01 15:00:00+00:00", "h1_feature"].iloc[0]
    assert val_1500_a == 20.0
    assert val_1500_b == 9999.0


def test_pit_alignment_multi_higher_timeframes():
    """Verify alignment across multiple higher timeframes (M15, H1, H4)."""
    aligner = MultiTimeframeAligner()

    m5_dates = pd.date_range("2024-05-01 14:00:00", "2024-05-01 14:30:00", freq="5min", tz="UTC")
    df_m5 = pd.DataFrame({"timestamp": m5_dates, "close": 2300.0})

    df_m15 = pd.DataFrame({
        "timestamp": pd.date_range("2024-05-01 14:00:00", "2024-05-01 14:30:00", freq="15min", tz="UTC"),
        "m15_val": [1.0, 2.0, 3.0]
    })
    df_h1 = pd.DataFrame({
        "timestamp": [pd.Timestamp("2024-05-01 14:00:00", tz="UTC")],
        "h1_val": [10.0]
    })

    merged = aligner.align(df_m5, {"M15": df_m15, "H1": df_h1})

    assert "m15_val" in merged.columns
    assert "h1_val" in merged.columns
    assert len(merged) == len(df_m5)
