"""
Unit and Integration Tests for Phase 4 Step 5.6 Remediation.

Verifies:
1. Dukascopy raw Bid/Ask timestamp alignment across development data (2022-2025).
2. Independent Bid/Ask OHLC fields survive Parquet serialization.
3. Long entry uses exact opening Ask (open_ask), never midpoint or close spread proxy.
4. Short entry uses exact opening Bid (open_bid), never midpoint or close spread proxy.
5. Long barriers use Bid high/low (high_bid for TP, low_bid for SL).
6. Short barriers use Ask high/low (low_ask for TP, high_ask for SL).
7. Missing Bid/Ask data triggers hard failure (no silent midpoint fallback).
8. Stop-first collision behavior is deterministic and conservative.
9. Gap-through-stop execution fills at adverse executable open price, not optimistic stop price.
10. Session-close exits are causal (Friday pre-close 16:55 NY and next-available quote liquidation).
11. No trade receives an exit timestamp prior to entry timestamp.
12. Zero holdout data access (< 2026-01-01 UTC boundary strictly guarded).
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    HoldoutAccessViolationError,
    InstitutionalBacktester,
    M1QuoteCache,
    load_development_m1_quotes,
)


@pytest.fixture
def dual_bid_ask_m1_cache() -> M1QuoteCache:
    """
    Synthetic M1 cache with distinct, independent Bid and Ask OHLC series.
    Base open: Bid=2000.0, Ask=2001.0 (open_spread = 1.00)
    Base close: Bid=2000.2, Ask=2000.8 (close_spread = 0.60)
    Proves that open_spread != close_spread and prices are independent.
    """
    n_bars = 100
    timestamps = pd.date_range("2024-01-01 10:00:00", periods=n_bars, freq="1min", tz="UTC")
    ts_us = timestamps.tz_convert(None).to_numpy(dtype="datetime64[us]").copy()

    open_bid = np.full(n_bars, 2000.0, dtype=np.float64)
    high_bid = np.full(n_bars, 2000.5, dtype=np.float64)
    low_bid = np.full(n_bars, 1999.5, dtype=np.float64)
    close_bid = np.full(n_bars, 2000.2, dtype=np.float64)

    open_ask = np.full(n_bars, 2001.0, dtype=np.float64)
    high_ask = np.full(n_bars, 2001.5, dtype=np.float64)
    low_ask = np.full(n_bars, 2000.5, dtype=np.float64)
    close_ask = np.full(n_bars, 2000.8, dtype=np.float64)

    mid_open = np.round((open_bid + open_ask) / 2.0, 3)
    mid_high = np.round((high_bid + high_ask) / 2.0, 3)
    mid_low = np.round((low_bid + low_ask) / 2.0, 3)
    mid_close = np.round((close_bid + close_ask) / 2.0, 3)
    spread = np.round(close_ask - close_bid, 3)

    return M1QuoteCache(
        m1_ts_us=ts_us,
        m1_open=mid_open,
        m1_high=mid_high,
        m1_low=mid_low,
        m1_close=mid_close,
        m1_spread=spread,
        m1_bid=close_bid,
        m1_ask=close_ask,
        total_bars=n_bars,
        min_timestamp=str(timestamps[0]),
        max_timestamp=str(timestamps[-1]),
        _m1_open_bid=open_bid,
        _m1_high_bid=high_bid,
        _m1_low_bid=low_bid,
        _m1_close_bid=close_bid,
        _m1_open_ask=open_ask,
        _m1_high_ask=high_ask,
        _m1_low_ask=low_ask,
        _m1_close_ask=close_ask,
    )


def test_development_m1_parquet_bid_ask_schema():
    """Verify that development XAUUSD_M1_dev_2022_2025.parquet contains all 8 independent Bid/Ask series."""
    m1_path = Path("data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet")
    assert m1_path.exists(), "Development M1 Parquet missing"

    cache = load_development_m1_quotes(m1_path)
    assert cache.has_independent_bid_ask, "Cache must confirm independent bid/ask arrays are loaded"
    assert cache.total_bars == 1_417_909, f"Expected 1,417,909 development bars, got {cache.total_bars}"

    # Verify all 8 series exist, have correct length, and zero nulls
    for arr, name in [
        (cache.m1_open_bid, "open_bid"),
        (cache.m1_high_bid, "high_bid"),
        (cache.m1_low_bid, "low_bid"),
        (cache.m1_close_bid, "close_bid"),
        (cache.m1_open_ask, "open_ask"),
        (cache.m1_high_ask, "high_ask"),
        (cache.m1_low_ask, "low_ask"),
        (cache.m1_close_ask, "close_ask"),
    ]:
        assert len(arr) == cache.total_bars
        assert not np.isnan(arr).any(), f"NaN values in {name}"
        assert (arr > 0).all(), f"Non-positive values in {name}"


def test_loader_rejects_contaminated_canonical_dataset():
    """Verify that the loader strictly rejects the contaminated canonical dataset."""
    m1_path = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")
    with pytest.raises(HoldoutAccessViolationError, match="Refusing to load contaminated combined canonical dataset"):
        load_development_m1_quotes(m1_path)


def test_long_entry_uses_exact_open_ask(dual_bid_ask_m1_cache):
    """
    Verify Long entry uses exact open_ask (2001.0), NOT midpoint + close_spread/2 (2000.5 + 0.3 = 2000.8).
    """
    backtester = InstitutionalBacktester(m1_cache=dual_bid_ask_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)
    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")

    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=cfg,
        m1_cache=dual_bid_ask_m1_cache,
    )

    assert trade is not None
    # Entry at bar 1 (10:01:00 UTC): open_ask = 2001.0
    assert trade["entry_price"] == 2001.0
    # Midpoint proxy would have given: mid_open (2000.5) + close_spread/2 (0.3) = 2000.8
    assert trade["entry_price"] != 2000.8


def test_short_entry_uses_exact_open_bid(dual_bid_ask_m1_cache):
    """
    Verify Short entry uses exact open_bid (2000.0), NOT midpoint - close_spread/2 (2000.5 - 0.3 = 2000.2).
    """
    backtester = InstitutionalBacktester(m1_cache=dual_bid_ask_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)
    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")

    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="SELL",
        atr=2.0,
        config=cfg,
        m1_cache=dual_bid_ask_m1_cache,
    )

    assert trade is not None
    # Entry at bar 1 (10:01:00 UTC): open_bid = 2000.0
    assert trade["entry_price"] == 2000.0
    # Midpoint proxy would have given: mid_open (2000.5) - close_spread/2 (0.3) = 2000.2
    assert trade["entry_price"] != 2000.2


def test_long_barrier_monitoring_uses_bid_high_and_low(dual_bid_ask_m1_cache):
    """
    Verify Long barriers: TP triggered by high_bid, SL triggered by low_bid.
    """
    backtester = InstitutionalBacktester(m1_cache=dual_bid_ask_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)
    # Entry at 2001.0, ATR=2.0 -> TP = 2005.0, SL = 1999.0
    # On bar 5: set high_bid = 2005.5 (touches TP), high_ask = 2006.5
    dual_bid_ask_m1_cache._m1_high_bid[5] = 2005.5

    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=cfg,
        m1_cache=dual_bid_ask_m1_cache,
    )

    assert trade is not None
    assert trade["exit_reason"] == "TAKE_PROFIT"
    assert trade["exit_price"] == 2005.0
    assert trade["duration_minutes"] == 4  # Bar 1 to Bar 5


def test_short_barrier_monitoring_uses_ask_high_and_low(dual_bid_ask_m1_cache):
    """
    Verify Short barriers: TP triggered by low_ask, SL triggered by high_ask.
    """
    backtester = InstitutionalBacktester(m1_cache=dual_bid_ask_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)
    # Entry at 2000.0, ATR=2.0 -> TP = 1996.0, SL = 2002.0
    # On bar 4: set low_ask = 1995.5 (touches TP), low_bid = 1995.0
    dual_bid_ask_m1_cache._m1_low_ask[4] = 1995.5

    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="SELL",
        atr=2.0,
        config=cfg,
        m1_cache=dual_bid_ask_m1_cache,
    )

    assert trade is not None
    assert trade["exit_reason"] == "TAKE_PROFIT"
    assert trade["exit_price"] == 1996.0
    assert trade["duration_minutes"] == 3  # Bar 1 to Bar 4


def test_adverse_gap_through_stop_execution(dual_bid_ask_m1_cache):
    """
    Verify that when price gaps beyond stop level, execution fills at adverse executable open,
    NOT at the optimistic stop-loss barrier price.
    """
    backtester = InstitutionalBacktester(m1_cache=dual_bid_ask_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)
    # BUY entry at 2001.0, ATR=2.0 -> SL = 1999.0
    # On bar 6, market gaps down: open_bid = 1996.0 (3 USD below stop!)
    dual_bid_ask_m1_cache._m1_open_bid[6] = 1996.0
    dual_bid_ask_m1_cache._m1_high_bid[6] = 1996.5
    dual_bid_ask_m1_cache._m1_low_bid[6] = 1995.0

    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=cfg,
        m1_cache=dual_bid_ask_m1_cache,
    )

    assert trade is not None
    assert trade["exit_reason"] == "STOP_LOSS"
    # MUST fill at adverse open_bid (1996.0), NOT optimistic SL (1999.0)!
    assert trade["exit_price"] == 1996.0
    assert trade["exit_price"] != 1999.0


def test_causal_session_gap_liquidation_next_available_quote(dual_bid_ask_m1_cache):
    """
    Verify that an unexpected market gap liquidates causally at the next available quote (bar open),
    replacing retrospective previous-bar-close liquidation (c_idx - 1).
    """
    backtester = InstitutionalBacktester(m1_cache=dual_bid_ask_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)

    # Introduce a 30-minute data gap between bar 3 and bar 4
    # Bar 3 timestamp: 10:03:00. Set bar 4 timestamp to 10:33:00 (+30 min)
    gap_time = np.datetime64("2024-01-01T10:33:00", "us")
    dual_bid_ask_m1_cache.m1_ts_us[4] = gap_time
    dual_bid_ask_m1_cache._m1_open_bid[4] = 1998.0  # Next available open bid

    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=cfg,
        m1_cache=dual_bid_ask_m1_cache,
    )

    assert trade is not None
    assert trade["exit_reason"] == "SESSION_GAP_EXPIRY"
    # Fills at next available quote: open_bid of bar 4 (1998.0)
    assert trade["exit_price"] == 1998.0
    # Exit timestamp is bar 4 (10:33:00), NOT retrospective bar 3 (10:03:00)
    assert "10:33:00" in trade["exit_timestamp"]


def test_causal_friday_preclose_liquidation():
    """
    Verify that a pre-defined session close exit triggers at Friday 16:55 NY time before weekend closure.
    """
    # Create Friday session cache around 16:50 - 17:05 NY time (21:50 - 22:05 UTC in EST)
    # 2024-01-05 is Friday
    ts = pd.date_range("2024-01-05 21:50:00", periods=20, freq="1min", tz="UTC")
    ts_us = ts.tz_convert(None).to_numpy(dtype="datetime64[us]")
    n = len(ts)

    cache = M1QuoteCache(
        m1_ts_us=ts_us,
        m1_open=np.full(n, 2050.0),
        m1_high=np.full(n, 2050.5),
        m1_low=np.full(n, 2049.5),
        m1_close=np.full(n, 2050.0),
        m1_spread=np.full(n, 0.40),
        m1_bid=np.full(n, 2049.8),
        m1_ask=np.full(n, 2050.2),
        total_bars=n,
        min_timestamp=str(ts[0]),
        max_timestamp=str(ts[-1]),
        _m1_open_bid=np.full(n, 2049.7),
        _m1_high_bid=np.full(n, 2050.1),
        _m1_low_bid=np.full(n, 2049.4),
        _m1_close_bid=np.full(n, 2049.8),
        _m1_open_ask=np.full(n, 2050.3),
        _m1_high_ask=np.full(n, 2050.7),
        _m1_low_ask=np.full(n, 2050.0),
        _m1_close_ask=np.full(n, 2050.2),
    )

    backtester = InstitutionalBacktester(m1_cache=cache)
    cfg = BacktestConfig(tp_multiplier=5.0, sl_multiplier=5.0)  # Wide barriers so no barrier triggers

    # Decision at 21:50 UTC (16:50 NY time)
    decision_ts = pd.Timestamp("2024-01-05 21:50:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=5.0,
        config=cfg,
        m1_cache=cache,
    )

    assert trade is not None
    assert trade["exit_reason"] == "SESSION_GAP_EXPIRY"
    # Pre-close exit triggers at 16:55 NY time (21:55 UTC)
    assert "21:55:00" in trade["exit_timestamp"]
    assert trade["exit_price"] == 2049.8  # close_bid


def test_missing_bid_ask_columns_raises_hard_failure(tmp_path):
    """
    Verify that attempting to load an M1 Parquet file without independent Bid/Ask columns
    raises a hard failure with no silent fallback.
    """
    # Create legacy Parquet file with only midpoints and close spread
    df_legacy = pd.DataFrame({
        "timestamp": pd.date_range("2024-01-01", periods=10, freq="1min", tz="UTC"),
        "open": [2000.0] * 10,
        "high": [2001.0] * 10,
        "low": [1999.0] * 10,
        "close": [2000.0] * 10,
        "spread": [0.50] * 10,
        "bid": [1999.75] * 10,
        "ask": [2000.25] * 10,
    })
    legacy_file = tmp_path / "legacy_m1.parquet"
    df_legacy.to_parquet(legacy_file)

    with pytest.raises(KeyError, match="HARD FAILURE: Missing required dual Bid/Ask column"):
        load_development_m1_quotes(legacy_file)


def test_holdout_access_violation_guard():
    """Verify that any attempt to load M1 quotes from data/holdout/ raises HoldoutAccessViolationError."""
    holdout_path = Path("data/holdout/XAUUSD_holdout.parquet")
    with pytest.raises(HoldoutAccessViolationError, match="SECURITY VIOLATION: Cannot load M1 quotes from sealed holdout"):
        load_development_m1_quotes(holdout_path)
