"""
Automated Unit Tests for Feature Engineering & Regime Detection Engines.
"""

from datetime import datetime
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.features.sessions import (
    GoldMarketSessionClassifier,
    TZ_UTC,
    TZ_LONDON,
    TZ_NEW_YORK
)
from backend.app.quant.features.indicators import TechnicalIndicatorEngine
from backend.app.quant.features.regimes import GoldMarketRegimeDetector, RegimeConfig
from backend.app.quant.models.cost_model import ExecutionCostModel, COST_SCENARIOS


def test_session_classifier_dst_and_institutional_windows():
    """Verify session classifications, DST handling, and LBMA fixing windows."""
    classifier = GoldMarketSessionClassifier()

    # 1. LBMA AM Gold Fixing: 10:30 London local time on a Wednesday in May (BST, UTC+1 -> 09:30 UTC)
    dt_am_fix = datetime(2024, 5, 15, 9, 30, tzinfo=TZ_UTC)
    res_am = classifier.classify_timestamp(dt_am_fix)
    assert res_am["is_london"] == 1
    assert res_am["is_lbma_am_fix"] == 1
    assert res_am["is_lbma_pm_fix"] == 0

    # 2. LBMA PM Gold Fixing: 15:00 London local time (14:00 UTC)
    dt_pm_fix = datetime(2024, 5, 15, 14, 0, tzinfo=TZ_UTC)
    res_pm = classifier.classify_timestamp(dt_pm_fix)
    assert res_pm["is_london"] == 1
    assert res_pm["is_lbma_pm_fix"] == 1
    assert res_pm["is_lbma_am_fix"] == 0

    # 3. London / NY Overlap (e.g. 14:30 London = 09:30 NY)
    dt_overlap = datetime(2024, 5, 15, 13, 30, tzinfo=TZ_UTC)
    res_ov = classifier.classify_timestamp(dt_overlap)
    assert res_ov["is_london"] == 1
    assert res_ov["is_new_york"] == 1
    assert res_ov["is_overlap"] == 1
    assert res_ov["session_name"] == "LONDON_NY_OVERLAP"

    # 4. Weekend Closure: Saturday
    dt_sat = datetime(2024, 5, 18, 12, 0, tzinfo=TZ_UTC)
    res_sat = classifier.classify_timestamp(dt_sat)
    assert res_sat["is_weekend_closed"] == 1
    assert res_sat["session_name"] == "WEEKEND_CLOSED"


def test_technical_indicator_engine_calculations():
    """Verify mathematical calculation of core technical indicators."""
    engine = TechnicalIndicatorEngine()

    # Generate synthetic price series (increasing linearly by $1 each bar)
    n = 60
    dates = pd.date_range("2024-05-01 10:00:00", periods=n, freq="5min", tz="UTC")
    close = np.linspace(2300.0, 2360.0, n)
    high = close + 1.0
    low = close - 1.0
    open_p = close - 0.5
    vol = np.full(n, 100.0)
    spread = np.full(n, 0.20)

    df = pd.DataFrame({
        "timestamp": dates,
        "open": open_p,
        "high": high,
        "low": low,
        "close": close,
        "volume": vol,
        "spread": spread
    })

    res = engine.compute_all_features(df)

    # ATR should be ~2.0 (high - low = 2.0)
    assert 1.9 < res["atr_14"].iloc[-1] < 2.1
    # Constant uptrend should yield RSI > 70
    assert res["rsi_14"].iloc[-1] > 70.0
    # EMA stack score should be +3 for perfect uptrend
    assert res["ema_stack_score"].iloc[-1] == 3
    # Spread to ATR ratio: 0.20 / 2.0 = 0.10
    assert 0.09 < res["spread_to_atr"].iloc[-1] < 0.11
    # Check Parkinson and Garman-Klass volatility are non-negative
    assert res["parkinson_vol_14"].iloc[-1] > 0
    assert res["garman_klass_vol_14"].iloc[-1] > 0


def test_market_regime_detector_deterministic():
    """Verify deterministic regime classifications and boolean flags."""
    detector = GoldMarketRegimeDetector()

    df = pd.DataFrame({
        "adx_14": [40.0, 15.0, 20.0],
        "plus_di_14": [30.0, 10.0, 15.0],
        "minus_di_14": [10.0, 25.0, 15.0],
        "ema_stack_score": [3, -2, 0],
        "vol_expansion_ratio": [1.1, 0.6, 1.8],
        "choppiness_index_14": [30.0, 70.0, 50.0],
        "spread_to_atr": [0.15, 0.15, 0.55],
        "is_maintenance_break": [0, 0, 0],
        "is_weekend_closed": [0, 0, 0]
    })

    res = detector.classify_regimes(df)

    # Row 0: ADX=40, +DI > -DI, stack=3, vol=1.1 -> STRONG_TREND_UP
    assert res["market_regime"].iloc[0] == "STRONG_TREND_UP"
    assert res["is_trending_up"].iloc[0] == 1

    # Row 2: spread_to_atr=0.55 > 0.40 -> ABNORMAL_SPREAD
    assert res["market_regime"].iloc[2] == "ABNORMAL_SPREAD"
    assert res["is_abnormal_spread"].iloc[2] == 1


def test_execution_cost_model_no_double_counting():
    """Verify execution cost model avoids double counting spread when executable quotes are used."""
    cost_model = COST_SCENARIOS["conservative_spot_gold"]

    # Long trade: Enter at Ask 2350.25, Exit at Bid 2360.00
    # Price difference already incorporates the 25-cent spread
    entry_ask = 2350.25
    exit_bid = 2360.00
    quantity = 1.0  # 1 ounce

    gross_pnl = exit_bid - entry_ask  # $9.75
    net_pnl = cost_model.calculate_net_pnl("BUY", entry_ask, exit_bid, quantity, spread_already_in_prices=True)

    # Expected net: Gross PnL ($9.75) - friction ($0.05 commission + $0.10 slippage = $0.15) = $9.60
    assert net_pnl == 9.60
