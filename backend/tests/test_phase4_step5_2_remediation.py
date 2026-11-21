"""
Comprehensive Unit and Integration Tests for Phase 4 Step 5.2 Remediation.

Verifies:
1. Calibrated prediction loading with exact one-to-one observation coverage.
2. Rejection of duplicate keys, missing rows, and missing calibrated artifacts.
3. Strict no-silent-fallback policy for calibrated mode.
4. Fold 1 uncalibrated status handling.
5. Counterfactual direction-specific quote replay for Long and Short trades.
6. Conservative Stop-Loss first collision resolution.
7. Continuous position locking across walk-forward fold boundaries.
8. Timezone-aware America/New_York DST session break detection.
9. Disjoint fixed-trade-set cost sensitivity analysis.
10. Strict holdout access violation guards.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    CalibratedPredictionsError,
    HoldoutAccessViolationError,
    InstitutionalBacktester,
    M1QuoteCache,
    is_new_york_session_break,
    load_development_m1_quotes,
    load_walk_forward_predictions,
)
from backend.app.quant.backtesting.metrics import (
    calculate_performance_metrics,
)
from backend.tests.test_phase4_step5_backtester import create_verified_research_dataset_fixture
from backend.app.quant.models.cost_model import (
    COST_SCENARIOS,
)


# =========================================================================
# 1. Calibrated Probability Ingestion Tests
# =========================================================================

def test_load_walk_forward_predictions_raw_mode():
    """Verifies that raw mode reads raw uncalibrated probabilities."""
    preds_dir = Path("data/predictions/walk_forward")
    df = load_walk_forward_predictions(preds_dir, "lightgbm_multiclass", "fold_2_2024_Q2", probability_source="raw")

    assert len(df) == 17815
    assert df["probability_source"].iloc[0] == "raw"
    assert (df["active_prob_sell"] == df["prob_sell"]).all()
    assert (df["active_prob_wait"] == df["prob_wait"]).all()
    assert (df["active_prob_buy"] == df["prob_buy"]).all()
    assert (df["is_calibrated_active"] == False).all()


def test_load_walk_forward_predictions_calibrated_mode():
    """Verifies that calibrated mode reads temperature-scaled probabilities from pooled artifact."""
    preds_dir = Path("data/predictions/walk_forward")
    df = load_walk_forward_predictions(preds_dir, "lightgbm_multiclass", "fold_2_2024_Q2", probability_source="calibrated")

    assert len(df) == 17815
    assert df["probability_source"].iloc[0] == "calibrated"
    assert (df["active_prob_sell"] == df["cal_prob_sell"]).all()
    assert (df["active_prob_wait"] == df["cal_prob_wait"]).all()
    assert (df["active_prob_buy"] == df["cal_prob_buy"]).all()
    assert (df["is_calibrated_active"] == True).all()

    # Temperature scaled probabilities should differ from raw probabilities on Fold 2
    assert not np.allclose(df["active_prob_sell"].values, df["prob_sell"].values)


def test_load_walk_forward_predictions_fold_1_uncalibrated():
    """Verifies that Fold 1 preserves its documented uncalibrated status."""
    preds_dir = Path("data/predictions/walk_forward")
    df = load_walk_forward_predictions(preds_dir, "lightgbm_multiclass", "fold_1_2024_Q1", probability_source="calibrated")

    assert len(df) == 17277
    assert (df["is_calibrated_active"] == False).all()
    # In Fold 1, cal_prob_* equals prob_* by design (no prior OOF data)
    assert np.allclose(df["active_prob_sell"].values, df["prob_sell"].values)


def test_load_walk_forward_predictions_missing_calibrated_artifact_raises(tmp_path):
    """Verifies hard failure when calibrated pooled artifact does not exist (no silent fallback)."""
    # Create a dummy raw predictions file
    model_dir = tmp_path / "dummy_model"
    model_dir.mkdir(parents=True)
    raw_df = pd.DataFrame({
        "row_id": [1, 2],
        "decision_timestamp": ["2024-01-01", "2024-01-02"],
        "fold_id": ["fold_1", "fold_1"],
        "prob_sell": [0.2, 0.3],
        "prob_wait": [0.5, 0.4],
        "prob_buy": [0.3, 0.3],
    })
    raw_df.to_parquet(model_dir / "fold_1_predictions.parquet")

    # Attempting to load with calibrated mode without calibrated directory must raise CalibratedPredictionsError
    with pytest.raises(CalibratedPredictionsError, match="HARD FAILURE: Calibrated pooled artifact not found"):
        load_walk_forward_predictions(tmp_path, "dummy_model", "fold_1", probability_source="calibrated")


def test_load_walk_forward_predictions_duplicate_key_rejection(tmp_path):
    """Verifies rejection of duplicate keys in predictions."""
    model_dir = tmp_path / "dummy_model"
    model_dir.mkdir(parents=True)
    raw_df = pd.DataFrame({
        "row_id": [1, 1],  # Duplicate row_id!
        "decision_timestamp": ["2024-01-01", "2024-01-01"],
        "fold_id": ["fold_1", "fold_1"],
        "prob_sell": [0.2, 0.2],
        "prob_wait": [0.5, 0.5],
        "prob_buy": [0.3, 0.3],
    })
    raw_df.to_parquet(model_dir / "fold_1_predictions.parquet")

    with pytest.raises(ValueError, match="Duplicate row_id detected"):
        load_walk_forward_predictions(tmp_path, "dummy_model", "fold_1", probability_source="raw")


# =========================================================================
# 2. Counterfactual M1 Quote Replay Tests
# =========================================================================

@pytest.fixture
def synthetic_m1_cache() -> M1QuoteCache:
    """Creates a deterministic synthetic M1 quote cache for testing."""
    n_bars = 200
    timestamps = pd.date_range("2024-01-01 00:00:00", periods=n_bars, freq="1min", tz="UTC")
    ts_us = timestamps.tz_convert(None).to_numpy(dtype="datetime64[us]")

    # Constant base price at 2000.0, spread = 0.50
    # Ask = 2000.25, Bid = 1999.75
    opens = np.full(n_bars, 2000.0, dtype=np.float64)
    highs = np.full(n_bars, 2000.5, dtype=np.float64)
    lows = np.full(n_bars, 1999.5, dtype=np.float64)
    closes = np.full(n_bars, 2000.0, dtype=np.float64)
    spreads = np.full(n_bars, 0.50, dtype=np.float64)
    bids = np.full(n_bars, 1999.75, dtype=np.float64)
    asks = np.full(n_bars, 2000.25, dtype=np.float64)

    return M1QuoteCache(
        m1_ts_us=ts_us,
        m1_open=opens,
        m1_high=highs,
        m1_low=lows,
        m1_close=closes,
        m1_spread=spreads,
        m1_bid=bids,
        m1_ask=asks,
        total_bars=n_bars,
        min_timestamp=str(timestamps[0]),
        max_timestamp=str(timestamps[-1]),
    )


def test_counterfactual_m1_quote_replay_long_take_profit(synthetic_m1_cache):
    """Verifies that Long trade enters at Ask and exits at Bid when TP is hit."""
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)

    # Spike high on bar 10 to trigger Long TP
    # Entry at bar 1 (00:01:00 UTC): Ask = 2000.25. ATR = 3.0 -> TP = 2000.25 + 6.0 = 2006.25
    # High at bar 10: high=2007.0 -> Bid_high = 2007.0 - 0.25 = 2006.75 >= 2006.25
    synthetic_m1_cache.m1_high[10] = 2007.0

    decision_ts = pd.Timestamp("2024-01-01 00:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=3.0,
        config=cfg,
        m1_cache=synthetic_m1_cache,
    )

    assert trade is not None
    assert trade["entry_price"] == 2000.25  # Ask open proxy = 2000.0 + 0.25
    assert trade["exit_price"] == 2006.25   # TP level
    assert trade["exit_reason"] == "TAKE_PROFIT"
    assert trade["duration_minutes"] == 9    # Bar 1 to Bar 10


def test_counterfactual_m1_quote_replay_short_stop_loss(synthetic_m1_cache):
    """Verifies that Short trade enters at Bid and exits at Ask when SL is hit."""
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)

    # Entry at bar 1: Bid = 1999.75. ATR = 3.0 -> SL = 1999.75 + 3.0 = 2002.75
    # High at bar 5: high=2003.0 -> Ask_high = 2003.0 + 0.25 = 2003.25 >= 2002.75
    synthetic_m1_cache.m1_high[5] = 2003.0

    decision_ts = pd.Timestamp("2024-01-01 00:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="SELL",
        atr=3.0,
        config=cfg,
        m1_cache=synthetic_m1_cache,
    )

    assert trade is not None
    assert trade["entry_price"] == 1999.75  # Bid open proxy = 2000.0 - 0.25
    assert trade["exit_price"] == 2002.75   # SL level
    assert trade["exit_reason"] == "STOP_LOSS"
    assert trade["duration_minutes"] == 4    # Bar 1 to Bar 5


def test_counterfactual_conservative_collision_resolution(synthetic_m1_cache):
    """Verifies that same-bar TP and SL collisions conservatively trigger Stop-Loss first."""
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)

    # Bar 8: High reaches 2010.0 (touches TP 2006.25) AND Low drops to 1995.0 (touches SL 1997.25)
    synthetic_m1_cache.m1_high[8] = 2010.0
    synthetic_m1_cache.m1_low[8] = 1995.0

    decision_ts = pd.Timestamp("2024-01-01 00:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=3.0,
        config=cfg,
        m1_cache=synthetic_m1_cache,
    )

    assert trade is not None
    assert trade["exit_reason"] == "STOP_LOSS"
    assert trade["is_collision"] == True
    assert trade["exit_price"] == 1997.25  # SL level (not TP)


# =========================================================================
# 3. Position Locking & Boundary Tests
# =========================================================================

def test_continuous_position_locking_across_folds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verifies that an open position locks signals across fold boundaries."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(
        dataset_root / "ds_pos_lock",
        n_bars=180,
        start_time="2024-01-01 08:00:00",
        open_bid_val=1999.90,
        open_ask_val=2000.10,
        high_bid_val=2000.90,
        high_ask_val=2001.10,
        low_bid_val=1998.90,
        low_ask_val=1999.10,
        close_bid_val=1999.90,
        close_ask_val=2000.10,
    )
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache, allow_unregistered_test_execution=True)

    # Fold 1 ends at 08:15 with an active position exiting at 09:00 UTC
    fold_1_exit = pd.Timestamp("2024-01-01 09:00:00", tz="UTC")

    # Fold 2 starts at 08:30 UTC
    preds_fold_2 = pd.DataFrame({
        "row_id": [100, 101, 102],
        "decision_timestamp": pd.to_datetime(["2024-01-01 08:30:00", "2024-01-01 08:45:00", "2024-01-01 09:15:00"], utc=True),
        "fold_id": ["fold_2", "fold_2", "fold_2"],
        "active_prob_buy": [0.70, 0.70, 0.70],
        "active_prob_sell": [0.10, 0.10, 0.10],
    })
    market_fold_2 = pd.DataFrame({
        "row_id": [100, 101, 102],
        "atr_14": [3.0, 3.0, 3.0],
        "spread": [0.20, 0.20, 0.20],
        "entry_price": [2000.0, 2000.0, 2000.0],
        "exit_price": [2005.0, 2005.0, 2005.0],
        "barrier_hit": ["TAKE_PROFIT", "TAKE_PROFIT", "TAKE_PROFIT"],
        "holding_duration_minutes": [30, 30, 30],
    })

    cfg = BacktestConfig(execution_mode="sequential", confidence_threshold=0.50, ev_threshold_usd=0.50)

    # Passing initial_position_exit_ts = fold_1_exit
    res, last_ts, count = backtester.run_backtest_fold(
        predictions_df=preds_fold_2,
        market_df=market_fold_2,
        config=cfg,
        initial_position_exit_ts=fold_1_exit,
        return_state=True,
    )

    # The first two bars (08:30 and 08:45) must be locked out by Fold 1 position!
    # Only the third bar (09:15 > 09:00) is eligible to trade.
    assert res.skipped_signals_by_reason["POSITION_LOCKED"] == 2
    assert res.total_trades == 1


# =========================================================================
# 4. DST Session Rollover Tests
# =========================================================================

def test_dst_aware_new_york_session_break():
    """Verifies that NY rollover (17:00-18:00 NY) adapts correctly between EDT and EST."""
    # Summer (EDT = UTC-4): 17:00 NY is 21:00 UTC
    edt_break = pd.Timestamp("2024-07-15 21:15:00", tz="UTC")
    edt_regular = pd.Timestamp("2024-07-15 22:15:00", tz="UTC")
    assert is_new_york_session_break(edt_break) == True
    assert is_new_york_session_break(edt_regular) == False

    # Winter (EST = UTC-5): 17:00 NY is 22:00 UTC
    est_regular = pd.Timestamp("2024-01-15 21:15:00", tz="UTC")
    est_break = pd.Timestamp("2024-01-15 22:15:00", tz="UTC")
    assert is_new_york_session_break(est_regular) == False
    assert is_new_york_session_break(est_break) == True


# =========================================================================
# 5. Fixed-Trade-Set Cost Sensitivity Tests
# =========================================================================

def test_fixed_trade_set_cost_sensitivity():
    """Verifies that fixed-trade-set sensitivity evaluates identical trade counts."""
    backtester = InstitutionalBacktester()
    dummy_trades = [
        {"gross_pnl_usd": 10.0, "holding_duration_bars": 5, "exit_reason": "TAKE_PROFIT"},
        {"gross_pnl_usd": -5.0, "holding_duration_bars": 3, "exit_reason": "STOP_LOSS"},
    ]

    sens = backtester.evaluate_fixed_trade_set_sensitivity(dummy_trades)

    # All scenarios must evaluate exactly 2 trades
    for sc in ("zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"):
        assert sens[sc]["total_trades"] == 2

    # Net PnL must strictly decrease as friction increases
    zero_net = sens["zero_cost_spread_only"]["metrics"]["net_profit_usd"]
    cons_net = sens["conservative_spot_gold"]["metrics"]["net_profit_usd"]
    stress_net = sens["stress_test_extreme"]["metrics"]["net_profit_usd"]

    assert zero_net > cons_net > stress_net


# =========================================================================
# 6. Holdout Access Guard Tests
# =========================================================================

def test_holdout_access_violation_guard():
    """Verifies that attempting to load M1 quotes from data/holdout raises HoldoutAccessViolationError."""
    holdout_path = Path("data/holdout/XAUUSD/holdout_m1.parquet")
    with pytest.raises(HoldoutAccessViolationError, match="SECURITY VIOLATION"):
        load_development_m1_quotes(holdout_path)
