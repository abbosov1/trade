"""
Phase 15.4.2: Unit and Regression Test Suite for Institutional Statistical Analysis Engine.

Verifies:
1. Zero trades edge case.
2. All winning trades (unbounded profit factor, recovery factor).
3. All losing trades (zero win rate, streak tracking).
4. Degenerate zero-variance returns (all identical).
5. Non-finite values (NaN/Inf) fail closed.
6. Serial correlation: Newey-West HAC vs analytical AR(1) long-run variance.
7. Negative serial correlation (variance reduction).
8. Outlier sensitivity (trimmed mean, drop max win/loss impact).
9. Sample size adequacy ratings (INSUFFICIENT, MODERATE, ADEQUATE).
10. Stationary block bootstrap deterministic reproducibility with fixed seed.
11. Cost layer decomposition (Mid-to-mid, Spread, Comm, Slip, Financing, Net).
12. Fail-closed transaction costs on missing financing rates.
13. Research integrity security guards (prohibiting holdout & contaminated paths).
14. Explicit AnnualizationConfig validation (prohibiting arbitrary factors).
15. Drawdown curves, duration, recovery factor, and streaks hand-calculated matches.
16. Deterministic 16-character SHA-256 report fingerprint.
"""

from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Tuple, Any
import math
import numpy as np
import pytest

from backend.app.quant.execution.cost_model import FinancingStatus
from backend.app.quant.stats import (
    AnnualizationConfig,
    AnnualizationMode,
    BootstrapMethod,
    InstitutionalStatisticalEngine,
    ResearchProvenance,
    SampleAdequacyRating,
    SecurityIntegrityViolationError,
    StatisticalInferenceConfig,
    TradeRecord,
    compute_core_metrics,
    compute_distribution_moments,
    compute_drawdown_metrics,
    compute_newey_west_hac,
    compute_risk_adjusted_metrics,
    compute_sample_size_diagnostics,
    compute_stationary_block_bootstrap,
    compute_streaks,
    compute_tail_risk,
    compute_wilson_score_ci,
    decompose_trade_costs,
    resolve_profit_factor,
    validate_research_dataset_integrity,
)


def create_sample_trade(
    trade_id: str,
    gross_pnl: float,
    spread: float = 30.0,
    comm: float = 5.0,
    slip: float = 20.0,
    financing: float = 0.0,
    financing_status: str = "ZERO_INTRADAY",
    is_cost_complete: bool = True,
    holding_seconds: float = 300.0,
    exit_time: Optional[datetime] = None,
) -> TradeRecord:
    """Helper to construct a typed TradeRecord."""
    net_pnl = (gross_pnl - comm - slip - financing) if is_cost_complete else None
    return TradeRecord(
        trade_id=trade_id,
        side="BUY" if gross_pnl >= 0 else "SELL",
        volume_lots=1.0,
        contract_size=100.0,
        entry_time_utc=datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc),
        exit_time_utc=exit_time or datetime(2026, 11, 25, 10, 5, 0, tzinfo=timezone.utc),
        holding_duration_seconds=holding_seconds,
        entry_price=2650.0,
        exit_price=2650.0 + (gross_pnl / 100.0),
        gross_pnl_usd=gross_pnl,
        spread_cost_usd=spread,
        commission_usd=comm,
        slippage_usd=slip,
        financing_cost_usd=financing if is_cost_complete else None,
        financing_status=financing_status,
        net_pnl_usd=net_pnl,
    )


def test_zero_trades_edge_case():
    """Requirement 9: Zero trades produces clean, finite output without division by zero."""
    engine = InstitutionalStatisticalEngine()
    report = engine.analyze_trades(trades=[])

    assert report.core_metrics.total_trades == 0
    assert report.core_metrics.win_rate == 0.0
    assert report.core_metrics.profit_factor == 0.0
    assert report.core_metrics.profit_factor_status == "NO_TRADES"
    assert report.core_metrics.max_drawdown_usd == 0.0
    assert report.core_metrics.max_drawdown_duration_trades == 0
    assert report.core_metrics.recovery_factor == 0.0
    assert report.risk_adjusted_metrics.annualized_sharpe_ratio == 0.0
    assert report.risk_adjusted_metrics.annualized_sortino_ratio == 0.0
    assert report.sample_size_diagnostics.sample_adequacy_rating == SampleAdequacyRating.INSUFFICIENT
    assert len(report.visualization.equity_curve) == 1
    assert report.visualization.equity_curve[0]["net_equity_usd"] == 100_000.0
    assert any("INSUFFICIENT_SAMPLE_SIZE" in w for w in report.warnings)


def test_all_winning_trades_unbounded_profit_factor():
    """Requirement 2 & 9: All winning trades handle unbounded profit factor without NaN/Inf."""
    engine = InstitutionalStatisticalEngine()
    trades = [create_sample_trade(f"t_{i}", gross_pnl=100.0) for i in range(20)]
    report = engine.analyze_trades(trades=trades)

    assert report.core_metrics.total_trades == 20
    assert report.core_metrics.winning_trades == 20
    assert report.core_metrics.losing_trades == 0
    assert report.core_metrics.win_rate == 1.0
    # Profit factor must be None for strict JSON serialization, with UNBOUNDED_NO_LOSSES status
    assert report.core_metrics.profit_factor is None
    assert report.core_metrics.profit_factor_status == "UNBOUNDED_NO_LOSSES"
    assert report.core_metrics.max_drawdown_usd == 0.0
    assert report.core_metrics.recovery_factor is None  # Unbounded recovery
    assert report.core_metrics.max_consecutive_wins == 20
    assert report.core_metrics.current_streak == 20
    # Wilson score interval for 100% win rate
    assert report.statistical_inference.win_rate_ci_upper == 1.0
    assert report.statistical_inference.win_rate_ci_lower is not None
    assert report.statistical_inference.win_rate_ci_lower > 0.80


def test_all_losing_trades():
    """Requirement 2 & 9: All losing trades."""
    engine = InstitutionalStatisticalEngine()
    trades = [create_sample_trade(f"t_{i}", gross_pnl=-50.0) for i in range(25)]
    report = engine.analyze_trades(trades=trades)

    assert report.core_metrics.total_trades == 25
    assert report.core_metrics.winning_trades == 0
    assert report.core_metrics.losing_trades == 25
    assert report.core_metrics.win_rate == 0.0
    assert report.core_metrics.profit_factor == 0.0
    assert report.core_metrics.profit_factor_status == "DEFINED"
    assert report.core_metrics.max_consecutive_losses == 25
    assert report.core_metrics.current_streak == -25
    assert report.statistical_inference.win_rate_ci_lower == 0.0


def test_degenerate_zero_variance():
    """Requirement 9: Degenerate zero-variance returns (all trades identical)."""
    engine = InstitutionalStatisticalEngine()
    trades = [create_sample_trade(f"t_{i}", gross_pnl=50.0) for i in range(40)]
    report = engine.analyze_trades(trades=trades)

    assert report.core_metrics.total_trades == 40
    # Standard deviation is 0.0 -> Sharpe is 0.0
    assert report.risk_adjusted_metrics.std_return == 0.0
    assert report.risk_adjusted_metrics.annualized_sharpe_ratio == 0.0
    # HAC variance is 0.0
    assert report.statistical_inference.hac_variance == 0.0
    assert report.statistical_inference.hac_t_statistic is None


def test_non_finite_inputs_fail_closed():
    """Requirement 9: Non-finite inputs (NaN / Inf) raise hard ValueError."""
    engine = InstitutionalStatisticalEngine()
    with pytest.raises(ValueError, match="Non-finite values"):
        engine.analyze_pnls(pnls=[10.0, float("nan"), 20.0])

    with pytest.raises(ValueError, match="Non-finite values"):
        engine.analyze_pnls(pnls=[10.0, float("inf"), 20.0])


def test_serial_correlation_newey_west_vs_analytical_ar1():
    """
    Requirement 4 & 9: Newey-West HAC covariance matches analytical AR(1) long-run variance.
    For an AR(1) process x_t = rho * x_{t-1} + eps_t with sigma_eps=1.0 and rho=0.6:
        gamma_0 = sigma_eps^2 / (1 - rho^2) = 1.0 / (1 - 0.36) = 1.5625
        Omega = sigma_eps^2 / (1 - rho)^2 = 1.0 / (0.4)^2 = 6.25
    Therefore, Newey-West HAC variance must capture this positive persistence:
        Omega_HAC >> gamma_0
    """
    rng = np.random.RandomState(12345)
    T = 2000
    rho = 0.6
    sigma_eps = 1.0

    # Generate AR(1) series
    eps = rng.normal(0.0, sigma_eps, size=T)
    x = np.zeros(T)
    for t in range(1, T):
        x[t] = rho * x[t - 1] + eps[t]

    lags_used, omega_hac, se_hac, t_stat, p_val, ci_lower, ci_upper = compute_newey_west_hac(
        series=x,
        max_lags=25,
        confidence_level=0.95,
    )

    sample_var = float(np.var(x, ddof=1))

    # Analytical verification:
    # 1. Sample variance should be close to 1.56
    assert 1.2 < sample_var < 1.9
    # 2. Long run variance Omega_HAC should be close to 6.25 (well above sample variance)
    assert omega_hac > 2.0 * sample_var
    assert 4.5 < omega_hac < 8.0
    # 3. HAC standard error must be substantially larger than naive IID standard error
    naive_se = math.sqrt(sample_var / T)
    assert se_hac > 1.5 * naive_se

    # 4. Effective sample size N_eff diagnostic
    inf_cfg = StatisticalInferenceConfig()
    diag = compute_sample_size_diagnostics(x, inf_cfg, omega_hac)
    assert 0.5 < diag.first_order_autocorrelation < 0.7
    # N_eff should be ~ T * (1 - 0.6) / (1 + 0.6) = T * 0.4 / 1.6 = 0.25 * T = 500
    assert 300 < diag.effective_sample_size_neff < 700


def test_negative_serial_correlation_variance_reduction():
    """Requirement 4 & 9: Negative autocorrelation correctly reduces long-run HAC variance."""
    # Alternating sequence (+5, -5, +5, -5, ...)
    T = 200
    x = np.array([5.0 if i % 2 == 0 else -5.0 for i in range(T)])
    sample_var = float(np.var(x, ddof=1))  # ~ 25.0

    lags_used, omega_hac, se_hac, _, _, _, _ = compute_newey_west_hac(x, max_lags=5)

    # Under alternating sign, autocovariances at odd lags are negative
    # Omega_HAC should be substantially smaller than sample variance
    assert omega_hac < 0.2 * sample_var
    naive_se = math.sqrt(sample_var / T)
    assert se_hac < naive_se


def test_outlier_sensitivity_and_trimmed_mean():
    """Requirement 5 & 9: Outlier sensitivity, trimmed mean, and impact of removing extreme trades."""
    pnls = [10.0] * 100
    # Inject one massive outlier
    pnls[50] = 5000.0
    pnls_arr = np.array(pnls)

    inf_cfg = StatisticalInferenceConfig()
    lags, omega, se, _, _, _, _ = compute_newey_west_hac(pnls_arr)
    diag = compute_sample_size_diagnostics(pnls_arr, inf_cfg, omega)

    # 5% trimmed mean should eliminate the single extreme outlier and be exactly 10.0
    assert diag.trimmed_mean_5pct_usd == 10.0
    # Mean with outlier is (99 * 10 + 5000) / 100 = 59.90
    assert diag.max_win_usd == 5000.0
    assert diag.impact_of_removing_max_win_pnl_usd == -5000.0


def test_sample_size_adequacy_ratings():
    """Requirement 5: Diagnostic ratings for small, moderate, and adequate samples."""
    inf_cfg = StatisticalInferenceConfig(low_sample_threshold=30, moderate_sample_threshold=100)

    # N = 15 -> INSUFFICIENT
    d15 = compute_sample_size_diagnostics(np.ones(15), inf_cfg, 1.0)
    assert d15.sample_adequacy_rating == SampleAdequacyRating.INSUFFICIENT

    # N = 60 -> MODERATE
    d60 = compute_sample_size_diagnostics(np.ones(60), inf_cfg, 1.0)
    assert d60.sample_adequacy_rating == SampleAdequacyRating.MODERATE

    # N = 150 -> ADEQUATE
    d150 = compute_sample_size_diagnostics(np.ones(150), inf_cfg, 1.0)
    assert d150.sample_adequacy_rating == SampleAdequacyRating.ADEQUATE


def test_stationary_bootstrap_reproducibility():
    """Requirement 4 & 9: Politis & Romano (1994) Stationary Bootstrap deterministic reproducibility."""
    rng = np.random.RandomState(42)
    pnls = rng.normal(5.0, 20.0, size=100)

    cfg1 = StatisticalInferenceConfig(
        confidence_level=0.95,
        bootstrap_replications=500,
        bootstrap_mean_block_length=5.0,
        random_seed=777,
    )
    cfg2 = StatisticalInferenceConfig(
        confidence_level=0.95,
        bootstrap_replications=500,
        bootstrap_mean_block_length=5.0,
        random_seed=777,
    )

    res1 = compute_stationary_block_bootstrap(pnls, cfg1)
    res2 = compute_stationary_block_bootstrap(pnls, cfg2)

    # Exact deterministic identity
    assert res1["mean_ci_lower"] == res2["mean_ci_lower"]
    assert res1["mean_ci_upper"] == res2["mean_ci_upper"]
    assert res1["sharpe_median"] == res2["sharpe_median"]
    assert res1["win_rate_ci_lower"] == res2["win_rate_ci_lower"]
    assert res1["win_rate_ci_upper"] == res2["win_rate_ci_upper"]


def test_transaction_cost_layers_complete():
    """Requirement 6: Complete 6-layer transaction cost decomposition."""
    trades = [
        create_sample_trade(
            trade_id=f"t_{i}",
            gross_pnl=100.0,
            spread=30.0,
            comm=5.0,
            slip=20.0,
            financing=10.0,
            financing_status="ACCRUED",
            is_cost_complete=True,
        )
        for i in range(10)
    ]

    decomp = decompose_trade_costs(trades)

    assert decomp.is_cost_complete is True
    assert decomp.cost_completeness_status == "COMPLETE"
    assert decomp.total_trades_evaluated == 10
    assert decomp.incomplete_trades_count == 0

    # Invariants:
    # 1. Gross Quote PnL = 10 * 100 = 1000.0
    # 2. Total Spread = 10 * 30 = 300.0
    # 3. Mid-to-Mid = 1000 + 300 = 1300.0
    assert decomp.gross_mid_to_mid_pnl_usd == 1300.0
    assert decomp.total_spread_cost_usd == 300.0
    assert decomp.spread_adjusted_pnl_usd == 1000.0

    # 4. Total Commission = 10 * 5 = 50.0
    assert decomp.total_commission_usd == 50.0
    assert decomp.commission_adjusted_pnl_usd == 950.0

    # 5. Total Slippage = 10 * 20 = 200.0
    assert decomp.total_slippage_usd == 200.0
    assert decomp.slippage_adjusted_pnl_usd == 750.0

    # 6. Total Financing = 10 * 10 = 100.0
    assert decomp.total_financing_cost_usd == 100.0
    assert decomp.financing_adjusted_pnl_usd == 650.0
    assert decomp.final_net_realized_pnl_usd == 650.0


def test_transaction_cost_fail_closed_on_missing_financing():
    """Requirement 6 & 9: Incomplete financing rates fail closed, withholding net PnL."""
    trades = [
        create_sample_trade(f"t_{i}", gross_pnl=100.0, is_cost_complete=True)
        for i in range(5)
    ]
    # Inject one trade with missing financing rate
    trades.append(
        create_sample_trade(
            trade_id="t_missing_fin",
            gross_pnl=100.0,
            financing=0.0,
            financing_status="UNAVAILABLE_COST",
            is_cost_complete=False,
        )
    )

    decomp = decompose_trade_costs(trades)

    assert decomp.is_cost_complete is False
    assert decomp.cost_completeness_status == "INCOMPLETE_MISSING_FINANCING_RATES"
    assert decomp.incomplete_trades_count == 1
    # Net metrics must be withheld as None
    assert decomp.total_financing_cost_usd is None
    assert decomp.financing_adjusted_pnl_usd is None
    assert decomp.final_net_realized_pnl_usd is None

    # Full engine check
    engine = InstitutionalStatisticalEngine()
    report = engine.analyze_trades(trades=trades)
    assert report.core_metrics.net_pnl_usd is None
    assert report.core_metrics.expectancy_per_trade_usd is None
    assert any("INCOMPLETE_COST_WARNING" in w for w in report.warnings)


def test_research_integrity_prohibits_holdout_and_contaminated_paths():
    """Requirement 7 & 10: Security validator strictly blocks holdout and contaminated data references."""
    # Prohibited holdout keyword in dataset_id
    with pytest.raises(SecurityIntegrityViolationError, match="SECURITY VIOLATION.*holdout"):
        validate_research_dataset_integrity(dataset_id="xauusd_holdout_partition_2026")

    # Prohibited canonical M1 path
    with pytest.raises(SecurityIntegrityViolationError, match="SECURITY VIOLATION.*data/parquet/XAUUSD/XAUUSD_M1.parquet"):
        validate_research_dataset_integrity(
            dataset_id="valid_id",
            dataset_path="data/parquet/XAUUSD/XAUUSD_M1.parquet",
        )

    # Prohibited development dataset path
    with pytest.raises(SecurityIntegrityViolationError, match="SECURITY VIOLATION.*development_dataset.parquet"):
        validate_research_dataset_integrity(
            dataset_id="valid_id",
            dataset_path="/home/abbosov/work/trade/data/datasets/development_dataset.parquet",
        )

    # Valid dataset ID passes
    validate_research_dataset_integrity(dataset_id="research_dataset_rev3_valid")


def test_annualization_config_validation():
    """Requirement 3: Prohibits arbitrary/negative annualization factors."""
    with pytest.raises(ValueError, match="strictly positive"):
        AnnualizationConfig.custom(periods_per_year=-12.0, description="Invalid")

    with pytest.raises(ValueError, match="strictly positive"):
        AnnualizationConfig.custom(periods_per_year=0.0, description="Invalid")

    daily = AnnualizationConfig.daily_252()
    assert daily.periods_per_year == 252.0
    assert daily.mode == AnnualizationMode.DAILY_252

    m5 = AnnualizationConfig.m5_intraday(trading_days_per_year=252, hours_per_day=23.0)
    assert m5.periods_per_year == 12 * 23 * 252  # 69,552


def test_streaks_calculation_and_drawdowns():
    """Requirement 2: Accurate streak counting and drawdown calculations against known sequence."""
    pnls = np.array([10.0, 20.0, 30.0, -10.0, -20.0, 5.0, 5.0, 5.0, 5.0, -5.0])

    max_wins, max_losses, curr_streak = compute_streaks(pnls)
    assert max_wins == 4       # [+5, +5, +5, +5]
    assert max_losses == 2     # [-10, -20]
    assert curr_streak == -1   # tail is -5.0

    max_dd_usd, max_dd_pct, max_dd_trades, _, _, _ = compute_drawdown_metrics(pnls, initial_capital=100.0)
    # Equity sequence from 100:
    # 100 -> 110 -> 130 -> 160 (Peak) -> 150 -> 130 (Valley) -> 135 -> 140 -> 145 -> 150 -> 145
    # Max DD from 160 to 130 = $30.00
    assert max_dd_usd == 30.0
    # Pct DD: 30 / 160 = 18.75%
    assert max_dd_pct == 18.75
    # Drawdown lasted from index 3 (after 160) to end, never reached new high: 7 trades
    assert max_dd_trades == 7


def test_reproducible_report_fingerprint():
    """Requirement 1 & 7: Deterministic calculation fingerprint across identical runs."""
    trades = [
        create_sample_trade(f"t_{i}", gross_pnl=(15.0 if i % 2 == 0 else -10.0))
        for i in range(20)
    ]

    engine = InstitutionalStatisticalEngine()
    rep1 = engine.analyze_trades(trades=trades, dataset_id="reproducibility_test_run")
    rep2 = engine.analyze_trades(trades=trades, dataset_id="reproducibility_test_run")

    assert rep1.analysis_fingerprint != ""
    assert rep1.analysis_fingerprint == rep2.analysis_fingerprint
    assert len(rep1.analysis_fingerprint) == 16
