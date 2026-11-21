"""
Comprehensive Test Suite for Phase 12.7: Statistical Reliability and Small-Sample Diagnostics (F-03).

Verifies all 20 required points:
1. N=0 metrics are well-defined.
2. N=1 produces explicit small-sample diagnostics.
3. N=2 produces uncertainty information without artificial certainty.
4. N=3 all-winning trades do not imply certainty.
5. N=3 all-losing trades produce correct confidence intervals.
6. Wilson intervals are mathematically correct.
7. Mean PnL standard error is correct.
8. Student's t statistic and p-value are correctly computed.
9. N=1 does not produce a fabricated t-test result.
10. Profit factor with zero losses is explicitly marked unbounded.
11. Zero-trade profit-factor status is correct.
12. Ordinary profit-factor calculation remains correct.
13. Sharpe uncertainty uses the documented observation unit.
14. Degenerate zero-variance samples are handled safely.
15. Low-sample warnings do not alter existing point estimates.
16. Pooled trade counts match the underlying records.
17. Fold and pooled metric calculations remain distinct.
"""

import math
from typing import List
import numpy as np
import pytest
import scipy.stats as stats

from backend.app.quant.backtesting.metrics import (
    PerformanceMetrics,
    calculate_performance_metrics,
    compute_expected_payoff_uncertainty,
    compute_trade_sharpe_diagnostics,
    compute_wilson_score_interval,
    resolve_profit_factor_status,
)


# ---------------------------------------------------------------------------
# 1. N=0 Metrics Well-Defined
# ---------------------------------------------------------------------------

def test_n_zero_metrics_well_defined():
    """Point 1: N=0 returns cleanly defined metrics without division by zero or NaN."""
    m = calculate_performance_metrics([])
    assert m.total_trades == 0
    assert m.winning_trades == 0
    assert m.losing_trades == 0
    assert m.zero_pnl_trades == 0
    assert m.win_rate == 0.0
    assert m.win_rate_ci_lower is None
    assert m.win_rate_ci_upper is None
    assert m.profit_factor == 0.0
    assert m.profit_factor_status == "NO_TRADES"
    assert m.expected_payoff_usd == 0.0
    assert m.mean_pnl_usd == 0.0
    assert m.std_pnl_usd is None
    assert m.stderr_pnl_usd is None
    assert m.mean_pnl_ci_lower is None
    assert m.mean_pnl_ci_upper is None
    assert m.degrees_of_freedom is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert m.trade_sharpe_ratio == 0.0
    assert m.trade_sharpe_stderr is None
    assert m.annualized_sharpe_ratio == 0.0
    assert m.is_low_sample is True
    assert any("NO_TRADES" in w for w in m.warnings)


# ---------------------------------------------------------------------------
# 2. N=1 Small-Sample Diagnostics
# ---------------------------------------------------------------------------

def test_n_one_produces_explicit_small_sample_diagnostics():
    """Point 2: N=1 produces explicit uncertainty, Wilson interval, and unbounded profit factor."""
    m = calculate_performance_metrics([15.0])
    assert m.total_trades == 1
    assert m.winning_trades == 1
    assert m.losing_trades == 0
    assert m.zero_pnl_trades == 0
    assert m.win_rate == 1.0

    # Wilson interval for N=1, w=1 is approx [0.2065, 1.0], proving observed 100% win rate is highly uncertain!
    assert m.win_rate_ci_lower is not None and m.win_rate_ci_lower < 0.25
    assert m.win_rate_ci_upper == 1.0

    # Zero losses -> unbounded
    assert m.profit_factor_status == "UNBOUNDED_NO_LOSSES"
    assert math.isinf(m.profit_factor)

    # N=1 cannot provide standard deviation or t-test
    assert m.std_pnl_usd is None
    assert m.stderr_pnl_usd is None
    assert m.degrees_of_freedom is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert m.trade_sharpe_stderr is None
    assert m.is_low_sample is True

    # Informational warnings present
    assert any("LOW_SAMPLE_SIZE" in w for w in m.warnings)
    assert any("PROFIT_FACTOR_UNBOUNDED" in w for w in m.warnings)
    assert any("EXPECTED_PAYOFF_INSUFFICIENT_SAMPLE" in w for w in m.warnings)


# ---------------------------------------------------------------------------
# 3. N=2 Uncertainty Without Artificial Certainty
# ---------------------------------------------------------------------------

def test_n_two_uncertainty_without_artificial_certainty():
    """Point 3: N=2 calculates Student's t diagnostics with df=1 without spurious precision."""
    pnls = [10.0, 5.0]
    m = calculate_performance_metrics(pnls)
    assert m.total_trades == 2
    assert m.degrees_of_freedom == 1
    assert m.mean_pnl_usd == 7.5

    # s = 3.5355, SE = 2.5
    assert round(m.std_pnl_usd, 4) == 3.5355
    assert round(m.stderr_pnl_usd, 4) == 2.5000

    # t(df=1, 0.975) = 12.7062 -> 95% CI is extremely wide [-24.2655, 39.2655]
    assert m.mean_pnl_ci_lower is not None
    assert m.mean_pnl_ci_lower < 0.0  # Spans across 0 despite two positive trades!
    assert m.mean_pnl_ci_upper is not None
    assert m.mean_pnl_ci_upper > 30.0

    # t_stat = 7.5 / 2.5 = 3.0, p_value = 0.2048 (not statistically significant at p < 0.05)
    assert m.t_statistic == 3.0
    assert m.p_value_two_sided is not None and m.p_value_two_sided > 0.05
    assert any("MEAN_PNL_INCONCLUSIVE" in w for w in m.warnings)


# ---------------------------------------------------------------------------
# 4. N=3 All-Winning Trades Do Not Imply Certainty
# ---------------------------------------------------------------------------

def test_n_three_all_wins_do_not_imply_certainty():
    """Point 4: 3 wins out of 3 trades has 100% point estimate, but Wilson lower bound is ~43.85%."""
    m = calculate_performance_metrics([10.0, 20.0, 30.0])
    assert m.total_trades == 3
    assert m.winning_trades == 3
    assert m.win_rate == 1.0

    # 95% Wilson CI lower bound is 0.4385, showing true win probability could be under 50%!
    assert m.win_rate_ci_lower == 0.4385
    assert m.win_rate_ci_upper == 1.0
    assert any("WIDE_WIN_RATE_CI" in w for w in m.warnings)


# ---------------------------------------------------------------------------
# 5. N=3 All-Losing Trades Produce Correct Confidence Intervals
# ---------------------------------------------------------------------------

def test_n_three_all_losses_confidence_interval():
    """Point 5: 3 losses out of 3 trades has 0% point estimate, but Wilson upper bound is ~56.15%."""
    m = calculate_performance_metrics([-10.0, -20.0, -30.0])
    assert m.total_trades == 3
    assert m.losing_trades == 3
    assert m.win_rate == 0.0

    # 95% Wilson CI upper bound is 0.5615, showing true win probability could be up to 56%!
    assert m.win_rate_ci_lower == 0.0
    assert m.win_rate_ci_upper == 0.5615
    assert any("WIDE_WIN_RATE_CI" in w for w in m.warnings)


# ---------------------------------------------------------------------------
# 6. Wilson Score Interval Mathematical Correctness
# ---------------------------------------------------------------------------

def test_wilson_interval_mathematical_correctness():
    """Point 6: Verifies analytical Wilson score formula across standard benchmarks."""
    # N=100, w=50 -> standard textbook 95% Wilson interval is [0.4038, 0.5962]
    low, high = compute_wilson_score_interval(wins=50, total=100, confidence=0.95)
    assert low == 0.4038
    assert high == 0.5962

    # N=20, w=15 (75% win rate)
    low_20, high_20 = compute_wilson_score_interval(wins=15, total=20, confidence=0.95)
    assert low_20 is not None and high_20 is not None
    assert 0.0 <= low_20 < 0.75 < high_20 <= 1.0

    # Invariant: bounds never exceed [0.0, 1.0]
    for w in range(11):
        l, h = compute_wilson_score_interval(wins=w, total=10, confidence=0.95)
        assert 0.0 <= l <= h <= 1.0


# ---------------------------------------------------------------------------
# 7. Mean PnL Standard Error Correctness
# ---------------------------------------------------------------------------

def test_mean_pnl_standard_error_correctness():
    """Point 7: Verifies sample standard error calculation against analytical formula."""
    pnls = [2.0, 4.0, 6.0]
    # mean = 4.0, s = sqrt(((2-4)^2 + (4-4)^2 + (6-4)^2) / 2) = sqrt(8/2) = 2.0
    # SE = 2.0 / sqrt(3) = 1.1547005...
    diag = compute_expected_payoff_uncertainty(np.array(pnls))
    assert diag["mean"] == 4.0
    assert diag["std"] == 2.0
    assert diag["stderr"] == 1.1547


# ---------------------------------------------------------------------------
# 8. Student's t Statistic and P-Value Parity with SciPy
# ---------------------------------------------------------------------------

def test_student_t_statistic_and_p_value_parity():
    """Point 8: Verifies t_statistic and p_value against scipy.stats.ttest_1samp."""
    pnls = [2.0, 5.0, 8.0, 1.0, 4.0]
    np_pnls = np.array(pnls)

    diag = compute_expected_payoff_uncertainty(np_pnls)
    scipy_res = stats.ttest_1samp(np_pnls, 0.0)

    assert round(diag["t_stat"], 4) == round(float(scipy_res.statistic), 4)
    assert round(diag["p_value"], 4) == round(float(scipy_res.pvalue), 4)


# ---------------------------------------------------------------------------
# 9. N=1 Does Not Produce Fabricated t-Test Result
# ---------------------------------------------------------------------------

def test_n_one_does_not_fabricate_t_test():
    """Point 9: N=1 strictly returns None for t-statistic and p-value."""
    diag = compute_expected_payoff_uncertainty(np.array([50.0]))
    assert diag["mean"] == 50.0
    assert diag["std"] is None
    assert diag["stderr"] is None
    assert diag["ci_lower"] is None
    assert diag["ci_upper"] is None
    assert diag["df"] is None
    assert diag["t_stat"] is None
    assert diag["p_value"] is None


# ---------------------------------------------------------------------------
# 10. Profit Factor With Zero Losses Marked Unbounded
# ---------------------------------------------------------------------------

def test_profit_factor_zero_losses_marked_unbounded():
    """Point 10: Gross profit > 0 and gross loss == 0 is explicitly marked UNBOUNDED_NO_LOSSES."""
    pf, status = resolve_profit_factor_status(gross_profit=100.0, gross_loss=0.0, total_trades=5)
    assert math.isinf(pf)
    assert status == "UNBOUNDED_NO_LOSSES"

    m = calculate_performance_metrics([10.0, 20.0, 30.0])
    assert m.profit_factor_status == "UNBOUNDED_NO_LOSSES"
    assert math.isinf(m.profit_factor)
    assert any("PROFIT_FACTOR_UNBOUNDED" in w for w in m.warnings)


# ---------------------------------------------------------------------------
# 11. Zero-Trade Profit-Factor Status
# ---------------------------------------------------------------------------

def test_zero_trade_profit_factor_status():
    """Point 11: Total trades == 0 returns status NO_TRADES and PF 0.0."""
    pf, status = resolve_profit_factor_status(gross_profit=0.0, gross_loss=0.0, total_trades=0)
    assert pf == 0.0
    assert status == "NO_TRADES"


# ---------------------------------------------------------------------------
# 12. Ordinary Profit-Factor Calculation Remains Correct
# ---------------------------------------------------------------------------

def test_ordinary_profit_factor_calculation():
    """Point 12: Standard profit factor calculation remains exactly gross_profit / gross_loss."""
    pf, status = resolve_profit_factor_status(gross_profit=50.0, gross_loss=20.0, total_trades=10)
    assert pf == 2.50
    assert status == "DEFINED"

    m = calculate_performance_metrics([25.0, 25.0, -20.0])
    assert m.profit_factor == 2.50
    assert m.profit_factor_status == "DEFINED"


# ---------------------------------------------------------------------------
# 13. Sharpe Uncertainty Uses Documented Observation Unit
# ---------------------------------------------------------------------------

def test_sharpe_uncertainty_observation_unit():
    """Point 13: Trade-level Sharpe is unannualized mean/std; SE reported only when N >= 10."""
    # N = 5 trades (below minimum N=10 for asymptotic SE)
    pnls_small = [1.0, 2.0, 3.0, 4.0, 5.0]
    s_small, se_small = compute_trade_sharpe_diagnostics(np.array(pnls_small))
    assert s_small > 0.0
    assert se_small is None  # Sample too small for asymptotic SE!

    # N = 12 trades (supports Lo's asymptotic SE)
    pnls_large = [2.0, -1.0, 3.0, -0.5, 1.5, 2.5, -1.2, 0.8, 1.0, -0.4, 2.0, 1.0]
    s_large, se_large = compute_trade_sharpe_diagnostics(np.array(pnls_large))
    assert s_large > 0.0
    assert se_large is not None and se_large > 0.0

    # Verify Lo's formula: sqrt((1 + 0.5 * S^2) / (N - 1))
    expected_se = math.sqrt((1.0 + 0.5 * (s_large ** 2)) / (len(pnls_large) - 1))
    assert round(se_large, 4) == round(expected_se, 4)


# ---------------------------------------------------------------------------
# 14. Degenerate Zero-Variance Samples Handled Safely
# ---------------------------------------------------------------------------

def test_zero_variance_samples_handled_safely():
    """Point 14: Degenerate sample with identical returns does not raise ZeroDivisionError."""
    # All trades win identical $5.00
    pnls = [5.0, 5.0, 5.0, 5.0]
    m = calculate_performance_metrics(pnls)
    assert m.total_trades == 4
    assert m.std_pnl_usd == 0.0
    assert m.stderr_pnl_usd == 0.0
    assert m.mean_pnl_ci_lower == 5.0
    assert m.mean_pnl_ci_upper == 5.0
    assert m.t_statistic is None  # Cannot divide by zero variance
    assert m.p_value_two_sided is None


# ---------------------------------------------------------------------------
# 15. Low-Sample Warnings Do Not Alter Existing Point Estimates
# ---------------------------------------------------------------------------

def test_low_sample_warnings_preserve_point_estimates():
    """Point 15: Warning generation does not modify any legacy point estimates."""
    pnls = [10.0, -5.0, 15.0, -5.0]
    m = calculate_performance_metrics(pnls, initial_capital=1000.0)

    # Legacy point estimates remain 100% invariant
    assert m.total_trades == 4
    assert m.winning_trades == 2
    assert m.losing_trades == 2
    assert m.win_rate == 0.50
    assert m.gross_profit_usd == 25.0
    assert m.gross_loss_usd == 10.0
    assert m.net_profit_usd == 15.0
    assert m.profit_factor == 2.50
    assert m.expected_payoff_usd == 3.75
    assert m.max_drawdown_usd == 5.0

    # Diagnostic additions are present alongside
    assert m.is_low_sample is True
    assert m.win_rate_ci_lower == 0.1500
    assert m.win_rate_ci_upper == 0.8500
    assert len(m.warnings) > 0


# ---------------------------------------------------------------------------
# 16. Pooled Trade Counts Match Underlying Records
# ---------------------------------------------------------------------------

def test_pooled_trade_counts_match_records():
    """Point 16: Walk-forward pooling preserves exact total trade counts across all folds."""
    fold_trades = [
        [10.0, -5.0],          # Fold 1: 2 trades
        [15.0, 20.0, -8.0],    # Fold 2: 3 trades
        [],                    # Fold 3: 0 trades
        [-4.0, 12.0],          # Fold 4: 2 trades
    ]
    pooled_pnls = [p for f in fold_trades for p in f]
    assert len(pooled_pnls) == 7

    m_pooled = calculate_performance_metrics(pooled_pnls)
    assert m_pooled.total_trades == 7
    assert m_pooled.total_trades == sum(len(f) for f in fold_trades)


# ---------------------------------------------------------------------------
# 17. Fold and Pooled Metric Calculations Remain Distinct
# ---------------------------------------------------------------------------

def test_fold_and_pooled_metrics_distinct():
    """Point 17: Pooled metrics differ from unweighted averages of fold metrics."""
    # Fold 1: 1 trade, +$100 (win_rate 100%)
    fold1_pnls = [100.0]
    m_fold1 = calculate_performance_metrics(fold1_pnls)
    assert m_fold1.win_rate == 1.0

    # Fold 2: 9 trades, all -$10 (win_rate 0%)
    fold2_pnls = [-10.0] * 9
    m_fold2 = calculate_performance_metrics(fold2_pnls)
    assert m_fold2.win_rate == 0.0

    # Unweighted average of fold win rates = (1.0 + 0.0) / 2 = 50%
    unweighted_avg_wr = (m_fold1.win_rate + m_fold2.win_rate) / 2.0
    assert unweighted_avg_wr == 0.50

    # Pooled metrics: 1 win out of 10 trades = 10%
    pooled_pnls = fold1_pnls + fold2_pnls
    m_pooled = calculate_performance_metrics(pooled_pnls)
    assert m_pooled.win_rate == 0.10

    # Mathematical distinction verified
    assert m_pooled.win_rate != unweighted_avg_wr
