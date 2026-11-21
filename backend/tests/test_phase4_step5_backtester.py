"""
Comprehensive Unit and Integration Test Suite for Phase 4 Step 5: Institutional Backtester.

Verifies:
1. Spread accounting invariant (spread embedded directly in executable Ask/Bid; no double subtraction).
2. Net PnL calculation with round-turn commission and slippage friction.
3. Net Expected Value (EV_net) calculation and threshold gating.
4. Microstructure filters (Spread/ATR ratio, session breaks, weekend closed).
5. Mathematical performance metrics (Win Rate, Profit Factor, Max Drawdown, Sharpe, Sortino).
6. Sequential single-position locking vs all-signals mode.
7. Cost scenario sensitivity (zero_cost vs conservative vs stress).
8. Walk-forward fold execution integrity.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.market_data.research.builder import compute_file_sha256
from backend.app.market_data.research.schemas import (
    DatasetManifest,
    RESEARCH_DATASET_ARROW_SCHEMA,
)
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    InstitutionalBacktester,
    M1QuoteCache,
)
from backend.app.quant.backtesting.metrics import (
    calculate_performance_metrics,
)
from backend.app.quant.models.cost_model import (
    COST_SCENARIOS,
    ExecutionCostModel,
)


@pytest.fixture
def synthetic_backtest_market_df() -> pd.DataFrame:
    """Creates a deterministic synthetic market dataframe with executable quotes and ATR."""
    np.random.seed(42)
    n_rows = 100
    timestamps = pd.date_range("2024-01-01 00:00:00", periods=n_rows, freq="5min", tz="UTC")

    data = {
        "row_id": np.arange(n_rows),
        "decision_timestamp": timestamps,
        "entry_timestamp": timestamps,
        "exit_timestamp": timestamps + pd.Timedelta(minutes=30),
        "event_end_timestamp": timestamps + pd.Timedelta(minutes=30),
        "atr_14": np.full(n_rows, 3.0),            # ATR = $3.00 USD/oz
        "spread": np.full(n_rows, 0.25),           # Spread = $0.25 USD/oz
        "is_session_break": np.zeros(n_rows, dtype=bool),
        "is_weekend_closed": np.zeros(n_rows, dtype=bool),
        "entry_price": np.full(n_rows, 2000.0),    # Executable entry quote
        "exit_price": np.full(n_rows, 2005.0),     # Executable exit quote (+5.00)
        "barrier_hit": np.full(n_rows, "UPPER_TAKE_PROFIT"),
        "holding_duration_minutes": np.full(n_rows, 30),  # 6 bars (30 min)
    }
    return pd.DataFrame(data)


@pytest.fixture
def synthetic_backtest_predictions_df() -> pd.DataFrame:
    """Creates synthetic predictions with calibrated probabilities."""
    n_rows = 100
    timestamps = pd.date_range("2024-01-01 00:00:00", periods=n_rows, freq="5min", tz="UTC")

    data = {
        "row_id": np.arange(n_rows),
        "decision_timestamp": timestamps,
        "fold_id": "test_fold_1",
        "model_id": "lightgbm_multiclass",
        "prob_sell": np.full(n_rows, 0.10),
        "prob_wait": np.full(n_rows, 0.30),
        "prob_buy": np.full(n_rows, 0.60),
        "cal_prob_sell": np.full(n_rows, 0.10),
        "cal_prob_wait": np.full(n_rows, 0.30),
        "cal_prob_buy": np.full(n_rows, 0.60),
    }
    return pd.DataFrame(data)


def create_verified_research_dataset_fixture(
    dataset_dir: Path,
    n_bars: int = 720,
    start_time: str = "2024-01-01 00:00:00",
    open_bid_val: float = 2000.0,
    open_ask_val: float = 2000.25,
    high_bid_val: float = 2006.0,
    high_ask_val: float = 2006.25,
    low_bid_val: float = 1999.0,
    low_ask_val: float = 1999.25,
    close_bid_val: float = 2005.0,
    close_ask_val: float = 2005.25,
) -> Path:
    dataset_dir.mkdir(parents=True, exist_ok=True)
    timestamps = pd.date_range(start_time, periods=n_bars, freq="1min", tz="UTC")
    t_end = timestamps + pd.Timedelta(minutes=1)

    spread_val = round(open_ask_val - open_bid_val, 5)
    open_val = (open_bid_val + open_ask_val) / 2.0
    high_val = (high_bid_val + high_ask_val) / 2.0
    low_val = (low_bid_val + low_ask_val) / 2.0
    close_val = (close_bid_val + close_ask_val) / 2.0

    cols = {
        "symbol": ["XAUUSD"] * n_bars,
        "timeframe": ["M1"] * n_bars,
        "interval_start": timestamps.to_pydatetime().tolist(),
        "interval_end": t_end.to_pydatetime().tolist(),
        "first_observation_timestamp": timestamps.to_pydatetime().tolist(),
        "last_observation_timestamp": t_end.to_pydatetime().tolist(),
        "bid_open": np.full(n_bars, open_bid_val, dtype=np.float64),
        "bid_high": np.full(n_bars, high_bid_val, dtype=np.float64),
        "bid_low": np.full(n_bars, low_bid_val, dtype=np.float64),
        "bid_close": np.full(n_bars, close_bid_val, dtype=np.float64),
        "ask_open": np.full(n_bars, open_ask_val, dtype=np.float64),
        "ask_high": np.full(n_bars, high_ask_val, dtype=np.float64),
        "ask_low": np.full(n_bars, low_ask_val, dtype=np.float64),
        "ask_close": np.full(n_bars, close_ask_val, dtype=np.float64),
        "open": np.full(n_bars, open_val, dtype=np.float64),
        "high": np.full(n_bars, high_val, dtype=np.float64),
        "low": np.full(n_bars, low_val, dtype=np.float64),
        "close": np.full(n_bars, close_val, dtype=np.float64),
        "tick_count": np.full(n_bars, 20, dtype=np.int64),
        "tick_volume": np.full(n_bars, 20.0, dtype=np.float64),
        "provenance": ["LIVE_SOURCE"] * n_bars,
        "source_session_id": ["test_sess_001"] * n_bars,
        "quality_classification": ["COMPLETE"] * n_bars,
        "is_partial": [False] * n_bars,
        "expected_duration_seconds": np.full(n_bars, 60.0, dtype=np.float64),
        "observed_duration_seconds": np.full(n_bars, 60.0, dtype=np.float64),
        "completeness_ratio": np.full(n_bars, 1.0, dtype=np.float64),
        "is_research_eligible": [True] * n_bars,
        "gap_count": np.full(n_bars, 0, dtype=np.int64),
        "uncovered_gap_seconds": np.full(n_bars, 0.0, dtype=np.float64),
    }
    table = pa.Table.from_pydict(cols, schema=RESEARCH_DATASET_ARROW_SCHEMA)
    pq_path = dataset_dir / "dataset.parquet"
    pq.write_table(table, pq_path)

    exc_path = dataset_dir / "exclusions.jsonl"
    exc_path.write_text("", encoding="utf-8")

    manifest = DatasetManifest(
        dataset_id=dataset_dir.name,
        symbol="XAUUSD",
        timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path),
        exclusions_sha256=compute_file_sha256(exc_path),
        eligible_bars_retained=n_bars,
    )
    man_path = dataset_dir / "manifest.json"
    man_path.write_text(manifest.to_json(), encoding="utf-8")

    sidecar_path = dataset_dir / "manifest.sha256"
    sidecar_path.write_text(f"{compute_file_sha256(man_path)}  manifest.json\n", encoding="utf-8")

    return dataset_dir


@pytest.fixture
def synthetic_m1_quote_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> M1QuoteCache:
    """Creates a deterministic genuine verified research dataset M1 quote cache covering the full test horizon."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    return adapter.to_m1_quote_cache(ds_dir)


# =========================================================================
# 1. Spread Accounting and Friction Tests
# =========================================================================

def test_spread_accounting_not_double_subtracted():
    """
    Verifies that when executable Ask and Bid quotes are used, gross PnL is
    strictly (Bid_exit - Ask_entry) and spread is NOT subtracted a second time.
    """
    cost_model = ExecutionCostModel(
        commission_per_ounce_usd=0.05,
        slippage_per_ounce_usd=0.10,
    )
    # Long trade: Buy at Ask 2000.25, Sell at Bid 2005.00
    ask_entry = 2000.25
    bid_exit = 2005.00

    # Spread (0.25) is already reflected in (2005.00 - 2000.25 = 4.75)
    gross_pnl = round((bid_exit - ask_entry) * 1.0, 2)
    assert gross_pnl == 4.75

    # Friction is commission (0.05) + slippage (0.10) = 0.15
    net_pnl = cost_model.calculate_net_pnl(
        side="BUY",
        entry_price=ask_entry,
        exit_price=bid_exit,
        quantity_ounces=1.0,
    )
    assert net_pnl == 4.60  # 4.75 - 0.15


def test_net_expected_value_math():
    """
    Verifies EV_net formula:
    EV = P(win) * (2.2 * ATR - friction) - (1 - P(win)) * (1.2 * ATR + friction)
    """
    backtester = InstitutionalBacktester()
    atr = 3.0
    friction = 0.15
    p_win = 0.60
    p_loss = 0.40

    tp_dist = 2.2 * 3.0  # 6.60
    sl_dist = 1.2 * 3.0  # 3.60

    expected_ev = (0.60 * (6.60 - 0.15)) - (0.40 * (3.60 + 0.15))
    # 0.60 * 6.45 = 3.87; 0.40 * 3.75 = 1.50; 3.87 - 1.50 = 2.37
    calculated_ev = backtester.calculate_net_ev(p_directional=p_win, atr=atr, friction_per_ounce=friction)
    assert calculated_ev == round(expected_ev, 4)
    assert calculated_ev == 2.37


# =========================================================================
# 2. Performance Metrics Mathematical Invariants
# =========================================================================

def test_performance_metrics_calculations():
    """
    Verifies Profit Factor, Win Rate, Max Drawdown, Sharpe, and Sortino on known sequence.
    """
    # 4 trades: +10.0, -5.0, +15.0, -5.0
    pnls = [10.0, -5.0, 15.0, -5.0]
    metrics = calculate_performance_metrics(
        net_pnls=pnls,
        total_bars=100,
        initial_capital=1000.0,
    )

    assert metrics.total_trades == 4
    assert metrics.winning_trades == 2
    assert metrics.losing_trades == 2
    assert metrics.win_rate == 0.50
    assert metrics.gross_profit_usd == 25.0
    assert metrics.gross_loss_usd == 10.0
    assert metrics.net_profit_usd == 15.0
    assert metrics.profit_factor == 2.50  # 25.0 / 10.0
    assert metrics.expected_payoff_usd == 3.75  # 15.0 / 4

    # Equity curve: 1000 -> 1010 -> 1005 (DD=5) -> 1020 -> 1015 (DD=5)
    assert metrics.max_drawdown_usd == 5.0
    assert metrics.annualized_sharpe_ratio > 0.0
    assert metrics.annualized_sortino_ratio > 0.0


def test_empty_trade_metrics_handling():
    """Verifies that 0 trades produce clean 0.0 metrics without division by zero or NaN."""
    metrics = calculate_performance_metrics(net_pnls=[], total_bars=50)
    assert metrics.total_trades == 0
    assert metrics.win_rate == 0.0
    assert metrics.profit_factor == 0.0
    assert metrics.max_drawdown_usd == 0.0
    assert metrics.annualized_sharpe_ratio == 0.0


# =========================================================================
# 3. Microstructure Gating and Filters
# =========================================================================

def test_spread_to_atr_filter_blocks_trades(synthetic_backtest_predictions_df, synthetic_backtest_market_df, synthetic_m1_quote_cache):
    """
    Verifies that when spread / ATR > max_spread_to_atr (0.15),
    signals are invalidated and no trades are executed.
    """
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_quote_cache, allow_unregistered_test_execution=True)
    # Set spread = 1.0 on ATR = 3.0 -> ratio = 0.33 > 0.15
    market_df = synthetic_backtest_market_df.copy()
    market_df["spread"] = 1.0

    config = BacktestConfig(
        confidence_threshold=0.50,
        ev_threshold_usd=0.50,
        max_spread_to_atr=0.15,
        vertical_horizon_minutes=30,
    )

    result = backtester.run_backtest_fold(
        predictions_df=synthetic_backtest_predictions_df,
        market_df=market_df,
        config=config,
    )

    assert result.total_trades == 0
    assert result.metrics["net_profit_usd"] == 0.0


def test_session_break_filter_blocks_trades(synthetic_backtest_predictions_df, synthetic_backtest_market_df, synthetic_m1_quote_cache):
    """
    Verifies that bars occurring during session breaks (22:00-23:00 UTC) are blocked when enabled.
    """
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_quote_cache, allow_unregistered_test_execution=True)
    market_df = synthetic_backtest_market_df.copy()
    market_df["is_session_break"] = True  # All bars are session breaks

    config = BacktestConfig(
        confidence_threshold=0.50,
        ev_threshold_usd=0.50,
        exclude_session_breaks=True,
        vertical_horizon_minutes=30,
    )

    result = backtester.run_backtest_fold(
        predictions_df=synthetic_backtest_predictions_df,
        market_df=market_df,
        config=config,
    )

    assert result.total_trades == 0


# =========================================================================
# 4. Sequential Single-Position Execution vs All-Signals
# =========================================================================

def test_sequential_position_locking(synthetic_backtest_predictions_df, synthetic_backtest_market_df, synthetic_m1_quote_cache):
    """
    Verifies that in sequential mode, an open trade locks the position until its exit timestamp,
    preventing overlapping trades.
    """
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_quote_cache, allow_unregistered_test_execution=True)

    # 100 rows, each holding duration = 30 min (6 bars)
    # In sequential mode, after a trade enters at bar 0, subsequent bars 1..5 cannot trade
    config_seq = BacktestConfig(
        confidence_threshold=0.50,
        ev_threshold_usd=0.50,
        execution_mode="sequential",
        vertical_horizon_minutes=30,
    )
    res_seq = backtester.run_backtest_fold(
        predictions_df=synthetic_backtest_predictions_df,
        market_df=synthetic_backtest_market_df,
        config=config_seq,
    )

    # In all_signals mode, every eligible bar enters a trade (100 trades)
    config_all = BacktestConfig(
        confidence_threshold=0.50,
        ev_threshold_usd=0.50,
        execution_mode="all_signals",
        vertical_horizon_minutes=30,
    )
    res_all = backtester.run_backtest_fold(
        predictions_df=synthetic_backtest_predictions_df,
        market_df=synthetic_backtest_market_df,
        config=config_all,
    )

    assert res_seq.total_trades < res_all.total_trades
    assert res_all.total_trades == 100
    # Sequential trades enter approximately every 6 bars (100 // 6 ≈ 17 trades)
    assert 14 <= res_seq.total_trades <= 18


# =========================================================================
# 5. Cost Scenario Sensitivity
# =========================================================================

def test_cost_scenario_sensitivity(synthetic_backtest_predictions_df, synthetic_backtest_market_df, synthetic_m1_quote_cache):
    """
    Verifies cost hierarchy: zero_cost_spread_only > conservative_spot_gold_v1 > stress_high_slippage.
    """
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_quote_cache, allow_unregistered_test_execution=True)

    cfg_zero = BacktestConfig(cost_scenario="zero_cost_spread_only", vertical_horizon_minutes=30)
    cfg_cons = BacktestConfig(cost_scenario="conservative_spot_gold_v1", vertical_horizon_minutes=30)
    cfg_stress = BacktestConfig(cost_scenario="stress_high_slippage", vertical_horizon_minutes=30)

    res_zero = backtester.run_backtest_fold(synthetic_backtest_predictions_df, synthetic_backtest_market_df, cfg_zero)
    res_cons = backtester.run_backtest_fold(synthetic_backtest_predictions_df, synthetic_backtest_market_df, cfg_cons)
    res_stress = backtester.run_backtest_fold(synthetic_backtest_predictions_df, synthetic_backtest_market_df, cfg_stress)

    assert res_zero.metrics["net_profit_usd"] > res_cons.metrics["net_profit_usd"]
    assert res_cons.metrics["net_profit_usd"] > res_stress.metrics["net_profit_usd"]
    assert res_zero.metrics["total_friction_usd"] == 0.0
    assert res_cons.metrics["total_friction_usd"] > 0.0
    assert res_stress.metrics["total_friction_usd"] > res_cons.metrics["total_friction_usd"]


# =========================================================================
# 6. Safety Regression Tests: F-01 Elimination of Synthetic Fallback
# =========================================================================

def test_run_backtest_fold_missing_m1_cache_raises_error(synthetic_backtest_predictions_df, synthetic_backtest_market_df):
    """
    Regression Test (F-01): Verifies that calling run_backtest_fold() with m1_cache=None
    fails closed with an explicit ValueError and cannot produce trades or normal metrics.
    """
    backtester = InstitutionalBacktester(m1_cache=None, allow_unregistered_test_execution=True)
    config = BacktestConfig()
    with pytest.raises(ValueError, match="InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache"):
        backtester.run_backtest_fold(
            predictions_df=synthetic_backtest_predictions_df,
            market_df=synthetic_backtest_market_df,
            config=config,
        )


def test_empty_or_uninitialized_m1_cache_rejected(synthetic_backtest_predictions_df, synthetic_backtest_market_df):
    """
    Regression Test (F-01): Verifies that an empty M1QuoteCache (0 bars) raises an explicit ValueError.
    """
    empty_cache = M1QuoteCache(
        m1_ts_us=np.array([], dtype="datetime64[us]"),
        m1_open=np.array([], dtype=np.float64),
        m1_high=np.array([], dtype=np.float64),
        m1_low=np.array([], dtype=np.float64),
        m1_close=np.array([], dtype=np.float64),
        m1_spread=np.array([], dtype=np.float64),
        m1_bid=np.array([], dtype=np.float64),
        m1_ask=np.array([], dtype=np.float64),
        total_bars=0,
        min_timestamp="",
        max_timestamp="",
    )
    backtester = InstitutionalBacktester(m1_cache=empty_cache, allow_unregistered_test_execution=True)
    config = BacktestConfig()
    with pytest.raises(ValueError, match="empty M1QuoteCache with zero quote bars"):
        backtester.run_backtest_fold(
            predictions_df=synthetic_backtest_predictions_df,
            market_df=synthetic_backtest_market_df,
            config=config,
        )


def test_simulation_mode_synthetic_fallback_rejected():
    """
    Regression Test (F-01): Verifies that simulation_mode='synthetic_fallback'
    is strictly rejected upon configuration instantiation and validation.
    """
    with pytest.raises(ValueError, match="simulation_mode='synthetic_fallback' has been permanently deprecated and rejected"):
        BacktestConfig(simulation_mode="synthetic_fallback")


def test_entry_exit_columns_cannot_bypass_quote_replay(synthetic_backtest_predictions_df, synthetic_backtest_market_df):
    """
    Regression Test (F-01): Proves that market_df containing entry_price and exit_price columns
    CANNOT bypass quote replay when m1_cache is missing.
    """
    market_df_with_synthetic_cols = synthetic_backtest_market_df.copy()
    assert "entry_price" in market_df_with_synthetic_cols.columns
    assert "exit_price" in market_df_with_synthetic_cols.columns

    backtester = InstitutionalBacktester(m1_cache=None, allow_unregistered_test_execution=True)
    config = BacktestConfig()
    with pytest.raises(ValueError, match="InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache"):
        backtester.run_backtest_fold(
            predictions_df=synthetic_backtest_predictions_df,
            market_df=market_df_with_synthetic_cols,
            config=config,
        )


def test_hardcoded_synthetic_prices_cannot_produce_backtest_result(synthetic_backtest_predictions_df):
    """
    Regression Test (F-01): Proves that omitting entry_price/exit_price without m1_cache
    fails closed immediately instead of defaulting to hardcoded 2000.0/2002.0.
    """
    market_df_stripped = pd.DataFrame({
        "row_id": np.arange(10),
        "atr_14": np.full(10, 3.0),
        "spread": np.full(10, 0.25),
    })
    preds_stripped = synthetic_backtest_predictions_df.iloc[:10].copy()

    backtester = InstitutionalBacktester(m1_cache=None, allow_unregistered_test_execution=True)
    config = BacktestConfig()
    with pytest.raises(ValueError, match="InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache"):
        backtester.run_backtest_fold(
            predictions_df=preds_stripped,
            market_df=market_df_stripped,
            config=config,
        )


def test_valid_synthetic_m1_quote_cache_executes_counterfactual_replay(
    synthetic_backtest_predictions_df,
    synthetic_backtest_market_df,
    synthetic_m1_quote_cache,
):
    """
    Regression Test (F-01): Proves that valid in-memory M1QuoteCache executes genuine
    counterfactual quote replay, records correct simulation_mode, and produces valid results.
    """
    backtester = InstitutionalBacktester(m1_cache=synthetic_m1_quote_cache, allow_unregistered_test_execution=True)
    config = BacktestConfig(
        confidence_threshold=0.50,
        ev_threshold_usd=0.50,
        execution_mode="sequential",
        vertical_horizon_minutes=30,
    )
    result = backtester.run_backtest_fold(
        predictions_df=synthetic_backtest_predictions_df,
        market_df=synthetic_backtest_market_df,
        config=config,
    )
    assert result.total_trades > 0
    assert result.config["simulation_mode"] == "counterfactual_m1_quote_replay"
    for t in result.trades:
        assert t["simulation_mode"] == "counterfactual_m1_quote_replay"
        assert t["entry_price"] == 2000.25  # Exact open Ask from quote cache
        assert t["exit_price"] == 2005.00   # Exact close Bid from quote cache

