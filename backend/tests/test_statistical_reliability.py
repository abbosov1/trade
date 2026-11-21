"""
Comprehensive Test Suite for Phase 12.7.2: Corrected Statistical Edge Cases and Strict JSON Compatibility.

Verifies all required points:
1. Ordinary finite profit factor remains numerically correct.
2. Unbounded profit factor is represented as None.
3. profit_factor_status remains UNBOUNDED_NO_LOSSES.
4. Strict JSON serialization succeeds with allow_nan=False (RFC 8259 compliance).
5. Starlette JSONResponse succeeds without ValueError on unbounded profit factor.
6. Zero-trade metrics serialize correctly without division by zero.
7. Defined profit factor is not accidentally converted to null.
8. Downstream consumers format/handle optional profit factor correctly.
9. Identical positive PnLs produce unavailable inferential CI and p-value.
10. Identical negative PnLs produce unavailable inferential CI and p-value.
11. Identical zero PnLs produce unavailable inferential CI and p-value.
12. Degenerate zero-variance cases include DEGENERATE_ZERO_VARIANCE warning.
13. N=0 remains well-defined.
14. N=1 remains without fabricated inferential results.
15. Non-degenerate samples preserve correct Student's t calculations.
16. Per-trade SNR point estimate remains unchanged.
17. Annualized proxy calculation remains numerically unchanged.
18. Definitions and assumptions appear in serialized metric metadata / documentation.
19. Consumers do not interpret the proxy as conventional portfolio Sharpe.
"""

import json
import math
from typing import List, Optional
from fastapi.encoders import jsonable_encoder
import numpy as np
import pytest
import scipy.stats as stats
from starlette.responses import JSONResponse

from backend.app.quant.backtesting.metrics import (
    PerformanceMetrics,
    calculate_performance_metrics,
    compute_expected_payoff_uncertainty,
    compute_trade_sharpe_diagnostics,
    compute_wilson_score_interval,
    resolve_profit_factor_status,
)
from backend.scripts.run_phase4_backtest import _fmt_pf


# ---------------------------------------------------------------------------
# 1-8. Profit-Factor JSON Compatibility and Status Checks
# ---------------------------------------------------------------------------

def test_ordinary_finite_profit_factor_numerically_correct():
    """Point 1 & 7: Defined profit factor remains gross_profit / gross_loss, not converted to None."""
    pf, status = resolve_profit_factor_status(gross_profit=50.0, gross_loss=20.0, total_trades=5)
    assert pf == 2.50
    assert status == "DEFINED"

    m = calculate_performance_metrics([25.0, 25.0, -20.0])
    assert m.profit_factor == 2.50
    assert m.profit_factor_status == "DEFINED"


def test_unbounded_profit_factor_represented_as_none_and_status():
    """Points 2 & 3: Unbounded profit factor (zero losses) returns profit_factor=None with status UNBOUNDED_NO_LOSSES."""
    pf, status = resolve_profit_factor_status(gross_profit=100.0, gross_loss=0.0, total_trades=5)
    assert pf is None
    assert status == "UNBOUNDED_NO_LOSSES"

    m = calculate_performance_metrics([10.0, 20.0, 30.0])
    assert m.profit_factor is None
    assert m.profit_factor_status == "UNBOUNDED_NO_LOSSES"
    assert any("PROFIT_FACTOR_UNBOUNDED" in w for w in m.warnings)


def test_strict_json_serialization_succeeds_without_inf_or_nan():
    """Point 4: Strict JSON serialization with allow_nan=False succeeds for unbounded profit factor."""
    m = calculate_performance_metrics([15.0, 25.0])
    d = m.to_dict()
    assert d["profit_factor"] is None
    assert d["profit_factor_status"] == "UNBOUNDED_NO_LOSSES"

    # Must succeed with allow_nan=False (RFC 8259 strict compliance)
    serialized = json.dumps(d, allow_nan=False)
    assert '"profit_factor": null' in serialized
    assert "Infinity" not in serialized
    assert "NaN" not in serialized

    # Must round-trip cleanly with standard json
    parsed = json.loads(serialized)
    assert parsed["profit_factor"] is None
    assert parsed["profit_factor_status"] == "UNBOUNDED_NO_LOSSES"


def test_starlette_json_response_succeeds():
    """Point 5: Starlette/FastAPI JSONResponse serializes unbounded profit factor without ValueError."""
    m = calculate_performance_metrics([10.0, 50.0])
    d = m.to_dict()
    encoded = jsonable_encoder(d)
    resp = JSONResponse(content=encoded)
    assert resp.status_code == 200
    body = resp.body.decode("utf-8")
    assert '"profit_factor":null' in body or '"profit_factor": null' in body
    assert "Infinity" not in body


def test_zero_trade_metrics_serialization():
    """Point 6: N=0 serializes cleanly with profit_factor=0.0 and status NO_TRADES."""
    m = calculate_performance_metrics([])
    d = m.to_dict()
    assert d["profit_factor"] == 0.0
    assert d["profit_factor_status"] == "NO_TRADES"

    serialized = json.dumps(d, allow_nan=False)
    assert '"profit_factor": 0.0' in serialized
    assert "Infinity" not in serialized

    resp = JSONResponse(content=jsonable_encoder(d))
    assert resp.status_code == 200


def test_consumer_formatting_safe_against_none():
    """Point 8: Consumers like run_phase4_backtest format None safely without TypeError."""
    assert _fmt_pf(None) == "N/A (unbounded)"
    assert _fmt_pf(2.5) == "2.50"
    assert _fmt_pf(0.0) == "0.00"


# ---------------------------------------------------------------------------
# 9-15. Degenerate Zero-Variance Inference Checks
# ---------------------------------------------------------------------------

def test_identical_positive_pnls_produce_unavailable_inference():
    """Points 9 & 12: Identical positive PnLs produce None for CI, t-stat, p-val, and emit DEGENERATE_ZERO_VARIANCE."""
    m = calculate_performance_metrics([5.0, 5.0, 5.0])
    assert m.total_trades == 3
    assert m.mean_pnl_usd == 5.0
    assert m.std_pnl_usd == 0.0
    assert m.stderr_pnl_usd == 0.0
    assert m.mean_pnl_ci_lower is None
    assert m.mean_pnl_ci_upper is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert any("DEGENERATE_ZERO_VARIANCE" in w for w in m.warnings)


def test_identical_negative_pnls_produce_unavailable_inference():
    """Points 10 & 12: Identical negative PnLs produce None for CI, t-stat, p-val, and emit DEGENERATE_ZERO_VARIANCE."""
    m = calculate_performance_metrics([-5.0, -5.0, -5.0])
    assert m.total_trades == 3
    assert m.mean_pnl_usd == -5.0
    assert m.std_pnl_usd == 0.0
    assert m.stderr_pnl_usd == 0.0
    assert m.mean_pnl_ci_lower is None
    assert m.mean_pnl_ci_upper is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert any("DEGENERATE_ZERO_VARIANCE" in w for w in m.warnings)


def test_identical_zero_pnls_produce_unavailable_inference():
    """Points 11 & 12: Identical zero PnLs produce None for CI, t-stat, p-val, and emit DEGENERATE_ZERO_VARIANCE."""
    m = calculate_performance_metrics([0.0, 0.0, 0.0])
    assert m.total_trades == 3
    assert m.mean_pnl_usd == 0.0
    assert m.std_pnl_usd == 0.0
    assert m.stderr_pnl_usd == 0.0
    assert m.mean_pnl_ci_lower is None
    assert m.mean_pnl_ci_upper is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert any("DEGENERATE_ZERO_VARIANCE" in w for w in m.warnings)


def test_n_zero_remains_well_defined():
    """Point 13: N=0 remains clean and well-defined."""
    m = calculate_performance_metrics([])
    assert m.total_trades == 0
    assert m.std_pnl_usd is None
    assert m.mean_pnl_ci_lower is None
    assert m.mean_pnl_ci_upper is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert m.profit_factor_status == "NO_TRADES"


def test_n_one_remains_without_fabricated_results():
    """Point 14: N=1 preserves sample mean but strictly sets std, CI, t-stat, and p-val to None."""
    m = calculate_performance_metrics([12.5])
    assert m.total_trades == 1
    assert m.mean_pnl_usd == 12.5
    assert m.std_pnl_usd is None
    assert m.stderr_pnl_usd is None
    assert m.mean_pnl_ci_lower is None
    assert m.mean_pnl_ci_upper is None
    assert m.t_statistic is None
    assert m.p_value_two_sided is None
    assert any("EXPECTED_PAYOFF_INSUFFICIENT_SAMPLE" in w for w in m.warnings)


def test_non_degenerate_samples_preserve_correct_student_t():
    """Point 15: Standard non-degenerate samples calculate Student's t CI and significance accurately."""
    pnls = [2.0, 4.0, 6.0]
    m = calculate_performance_metrics(pnls)
    assert m.total_trades == 3
    assert m.mean_pnl_usd == 4.0
    assert m.std_pnl_usd == 2.0
    assert m.stderr_pnl_usd == 1.1547
    assert m.degrees_of_freedom == 2
    assert m.mean_pnl_ci_lower == -0.9683
    assert m.mean_pnl_ci_upper == 8.9683
    assert m.t_statistic == 3.4641
    assert m.p_value_two_sided == 0.0742


# ---------------------------------------------------------------------------
# 16-19. Sharpe Semantics and Observation-Unit Checks
# ---------------------------------------------------------------------------

def test_sharpe_point_estimates_numerically_invariant():
    """Points 16 & 17: Per-trade SNR and annualized proxy remain numerically identical to documented formulas."""
    pnls = [10.0, -5.0, 15.0, -5.0]
    total_bars = 100
    m = calculate_performance_metrics(pnls, total_bars=total_bars)

    # Per-trade SNR: mean / std
    mean_val = 3.75
    std_val = float(np.std(pnls, ddof=1))
    expected_s_trade = round(mean_val / std_val, 4)
    assert m.trade_sharpe_ratio == expected_s_trade

    # Annualized proxy: S_trade * sqrt(trades_per_year)
    tpy = (4 / total_bars) * (252 * 288)
    expected_ann = round(float((mean_val / std_val) * math.sqrt(max(1.0, tpy))), 4)
    assert m.annualized_sharpe_ratio == expected_ann


def test_sharpe_assumptions_and_definitions_documented():
    """Points 18 & 19: Metric docstrings and warnings clearly qualify Sharpe as trade SNR, not calendar portfolio Sharpe."""
    m = calculate_performance_metrics([1.0, 2.0, 3.0, 4.0, 5.0])
    caveat = [w for w in m.warnings if "STATISTICAL_ASSUMPTIONS_CAVEAT" in w]
    assert len(caveat) > 0
    assert "Annualized Sharpe is a trade-rate scaled proxy" in caveat[0]
    assert "not a calendar-period portfolio return Sharpe" in caveat[0]


# ---------------------------------------------------------------------------
# Additional Invariants (Wilson Score & Pooled Distinctions)
# ---------------------------------------------------------------------------

def test_wilson_interval_proves_uncertainty_for_all_wins_and_losses():
    """Verifies that Wilson intervals strictly prevent false certainty for small N."""
    # N=1, w=1
    l1, h1 = compute_wilson_score_interval(1, 1)
    assert l1 < 0.25 and h1 == 1.0

    # N=3, w=3
    l3, h3 = compute_wilson_score_interval(3, 3)
    assert l3 == 0.4385 and h3 == 1.0

    # N=3, w=0
    l0, h0 = compute_wilson_score_interval(0, 3)
    assert l0 == 0.0 and h0 == 0.5615


def test_fold_and_pooled_metrics_distinction():
    """Pooled metrics are computed from pooled trades, distinct from unweighted fold averages."""
    fold1 = [100.0]        # Win rate 100%
    fold2 = [-10.0] * 9    # Win rate 0%
    m_f1 = calculate_performance_metrics(fold1)
    m_f2 = calculate_performance_metrics(fold2)
    m_pool = calculate_performance_metrics(fold1 + fold2)

    unweighted_avg = (m_f1.win_rate + m_f2.win_rate) / 2.0
    assert unweighted_avg == 0.50
    assert m_pool.win_rate == 0.10
    assert m_pool.win_rate != unweighted_avg
