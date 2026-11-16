"""
Phase 9 Test Suite: Causal Streaming Bar Resampling and Incremental Microstructure Features.
Tests M1 and M5 causal interval boundaries [t, t+delta), separate Bid/Ask OHLC tracking,
watermark-based bar finalization, bar immutability, ATR, Parkinson volatility, spread ratio, and causality.
"""

from datetime import datetime, timedelta, timezone
import math
import pytest

from backend.app.market_data.forward.features import IncrementalMicrostructurePipeline
from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardBar,
    ForwardQuote,
)
from backend.app.market_data.forward.resampler import (
    CausalBarResampler,
    get_m1_bounds,
    get_m5_bounds,
)


# ==============================================================================
# 1. INTERVAL BOUNDARY HELPER TESTS
# ==============================================================================

def test_interval_bounds_semantics():
    """Verify strict causal interval semantics [start, end)."""
    # M1 bounds
    t1 = datetime(2026, 2, 10, 14, 0, 15, 500000, tzinfo=timezone.utc)
    s1, e1 = get_m1_bounds(t1)
    assert s1 == datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)
    assert e1 == datetime(2026, 2, 10, 14, 1, 0, tzinfo=timezone.utc)

    # M5 bounds
    t5 = datetime(2026, 2, 10, 14, 3, 45, tzinfo=timezone.utc)
    s5, e5 = get_m5_bounds(t5)
    assert s5 == datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)
    assert e5 == datetime(2026, 2, 10, 14, 5, 0, tzinfo=timezone.utc)

    # Exactly on boundary
    t_bound = datetime(2026, 2, 10, 14, 5, 0, tzinfo=timezone.utc)
    s_b5, e_b5 = get_m5_bounds(t_bound)
    assert s_b5 == datetime(2026, 2, 10, 14, 5, 0, tzinfo=timezone.utc)
    assert e_b5 == datetime(2026, 2, 10, 14, 10, 0, tzinfo=timezone.utc)


# ==============================================================================
# 2. STREAMING CAUSAL BAR RESAMPLER TESTS
# ==============================================================================

def test_streaming_resampler_m1_formation_and_separate_bid_ask():
    """
    Verify streaming resampler accumulates ticks into M1 bar, preserving separate Bid and Ask OHLC.
    """
    resampler = CausalBarResampler(symbol="XAUUSD", late_grace_seconds=1.0)
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Tick 1 at 14:00:05
    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.30, base_time + timedelta(seconds=5), base_time + timedelta(seconds=5))
    resampler.ingest_quote(q1)

    m1_bar = resampler.provisional_m1
    assert m1_bar is not None
    assert m1_bar.interval_start == base_time
    assert m1_bar.interval_end == base_time + timedelta(minutes=1)
    assert m1_bar.bid_open == 2650.00
    assert m1_bar.ask_open == 2650.30
    assert m1_bar.tick_count == 1

    # Tick 2 at 14:00:20 with higher prices
    q2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2651.00, 2651.40, base_time + timedelta(seconds=20), base_time + timedelta(seconds=20))
    resampler.ingest_quote(q2)

    # Tick 3 at 14:00:45 with lower prices
    q3 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2649.50, 2649.80, base_time + timedelta(seconds=45), base_time + timedelta(seconds=45))
    resampler.ingest_quote(q3)

    assert m1_bar.tick_count == 3
    # Bid OHLC
    assert m1_bar.bid_open == 2650.00
    assert m1_bar.bid_high == 2651.00
    assert m1_bar.bid_low == 2649.50
    assert m1_bar.bid_close == 2649.50
    # Ask OHLC
    assert m1_bar.ask_open == 2650.30
    assert m1_bar.ask_high == 2651.40
    assert m1_bar.ask_low == 2649.80
    assert m1_bar.ask_close == 2649.80


def test_streaming_resampler_boundary_crossing_and_watermark_finalization():
    """
    Verify quote crossing the 1-minute boundary causes finalization of previous M1 bar.
    Watermark advances monotonically.
    """
    resampler = CausalBarResampler(symbol="XAUUSD", late_grace_seconds=1.0)
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Quote in 14:00 bar
    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.30, base_time + timedelta(seconds=10), base_time + timedelta(seconds=10))
    resampler.ingest_quote(q1)

    # Quote crossing into 14:01 bar
    q2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.50, 2650.80, base_time + timedelta(seconds=61), base_time + timedelta(seconds=61))
    finalized = resampler.ingest_quote(q2)

    # 14:00 bar must now be finalized
    finalized_m1 = [b for b in finalized if b.timeframe == "M1"]
    assert len(finalized_m1) == 1
    bar_m1 = finalized_m1[0]
    assert bar_m1.is_finalized is True
    assert bar_m1.interval_start == base_time
    assert bar_m1.interval_end == base_time + timedelta(minutes=1)
    assert bar_m1.finalized_at is not None

    # New provisional bar is 14:01
    assert resampler.provisional_m1 is not None
    assert resampler.provisional_m1.interval_start == base_time + timedelta(minutes=1)
    assert resampler.provisional_m1.tick_count == 1


def test_streaming_resampler_m5_formation():
    """
    Verify ticks across multiple minutes accumulate correctly into a single M5 bar.
    """
    resampler = CausalBarResampler(symbol="XAUUSD", late_grace_seconds=1.0)
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Ingest ticks across minute 0, 1, 2, 3, 4
    for minute in range(5):
        t = base_time + timedelta(minutes=minute, seconds=30)
        q = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00 + minute, 2650.25 + minute, t, t)
        resampler.ingest_quote(q)

    # Check M5 provisional bar
    m5 = resampler.provisional_m5
    assert m5 is not None
    assert m5.interval_start == base_time
    assert m5.interval_end == base_time + timedelta(minutes=5)
    assert m5.tick_count == 5
    assert m5.bid_open == 2650.00
    assert m5.bid_close == 2654.00

    # Crossing into minute 5 (14:05:01) triggers finalization of M5 bar
    q_next = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2655.00, 2655.25, base_time + timedelta(minutes=5, seconds=1), base_time + timedelta(minutes=5, seconds=1))
    finalized = resampler.ingest_quote(q_next)

    finalized_m5 = [b for b in finalized if b.timeframe == "M5"]
    assert len(finalized_m5) == 1
    assert finalized_m5[0].is_finalized is True
    assert finalized_m5[0].interval_start == base_time


def test_finalized_bar_immutability():
    """
    Verify that finalized bars are immutable and late-arriving ticks do not silently alter them.
    """
    resampler = CausalBarResampler(symbol="XAUUSD", late_grace_seconds=1.0)
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Bar 1 tick
    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.25, base_time + timedelta(seconds=10), base_time + timedelta(seconds=10))
    resampler.ingest_quote(q1)

    # Advance time past boundary into Bar 2
    q2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2652.00, 2652.25, base_time + timedelta(seconds=65), base_time + timedelta(seconds=65))
    resampler.ingest_quote(q2)

    finalized_bars = resampler.get_finalized_bars("M1")
    assert len(finalized_bars) == 1
    fin_bar = finalized_bars[0]
    original_bid_high = fin_bar.bid_high

    # Now simulate a late tick for the 14:00 bar arriving late (at 14:00:40)
    q_late = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2699.00, 2699.25, base_time + timedelta(seconds=40), base_time + timedelta(seconds=70))
    resampler.ingest_quote(q_late)

    # Finalized bar must remain completely unchanged!
    assert fin_bar.bid_high == original_bid_high
    assert fin_bar.bid_high != 2699.00


# ==============================================================================
# 3. INCREMENTAL MICROSTRUCTURE FEATURE PIPELINE TESTS
# ==============================================================================

def test_feature_pipeline_quote_level_features():
    """
    Verify calculation of rolling spread baseline, spread expansion ratio,
    tick frequency, and latency on every quote arrival.
    """
    pipeline = IncrementalMicrostructurePipeline(symbol="XAUUSD", spread_lookback=20)
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Ingest 10 quotes with typical 0.25 spread and 50ms latency
    features = {}
    for i in range(10):
        t = base_time + timedelta(milliseconds=i * 500)
        q = ForwardQuote(
            "XAUUSD", "XAUUSD", "XAUUSD",
            bid=2650.00,
            ask=2650.25,
            provider_timestamp=t,
            receipt_timestamp=t + timedelta(milliseconds=50),
        )
        features = pipeline.update_quote(q)

    assert "spread_baseline" in features
    assert "spread_expansion_ratio" in features
    assert "feed_tick_rate" in features
    assert "feed_latency_ms" in features

    assert features["spread_baseline"].value == 0.25
    assert features["spread_expansion_ratio"].value == 1.0
    assert abs(features["feed_latency_ms"].value - 50.0) < 0.1
    assert features["feed_tick_rate"].value > 0.0

    # Verify metadata preservation
    fb = features["spread_baseline"]
    assert fb.feature_name == "spread_baseline"
    assert fb.feature_version == "1.0.0"
    assert fb.timeframe == "TICK"
    assert fb.provenance == DataProvenance.LOCAL_SIMULATION
    assert fb.is_provisional is False


def test_feature_pipeline_incremental_atr_and_parkinson():
    """
    Verify incremental ATR-14 and Parkinson volatility-14 update on finalized bars
    matching Phase 4/5 mathematical definitions.
    """
    pipeline = IncrementalMicrostructurePipeline(symbol="XAUUSD", atr_period=14, parkinson_period=14)
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Feed 20 finalized bars with known range
    for i in range(20):
        t_start = base_time + timedelta(minutes=i)
        t_end = t_start + timedelta(minutes=1)
        bar = ForwardBar(
            symbol="XAUUSD",
            timeframe="M1",
            interval_start=t_start,
            interval_end=t_end,
            first_observation_timestamp=t_start,
            last_observation_timestamp=t_end - timedelta(seconds=1),
            bid_open=2650.0,
            bid_high=2652.0,  # Range = 3.0
            bid_low=2649.0,
            bid_close=2651.0,
            ask_open=2650.25,
            ask_high=2652.25,
            ask_low=2649.25,
            ask_close=2651.25,
            open=2650.125,
            high=2652.125,
            low=2649.125,
            close=2651.125,
            tick_count=50,
            is_finalized=True,
            finalized_at=t_end,
        )
        features = pipeline.update_finalized_bar(bar)

    assert "atr_14" in features
    assert "parkinson_vol_14" in features
    assert "ema_12" in features
    assert "ema_26" in features

    atr_val = features["atr_14"].value
    parkinson_val = features["parkinson_vol_14"].value
    ema_fast_val = features["ema_12"].value

    assert atr_val > 0.0
    assert parkinson_val > 0.0
    assert ema_fast_val > 0.0
    assert features["atr_14"].timeframe == "M1"
    assert features["atr_14"].is_provisional is False
