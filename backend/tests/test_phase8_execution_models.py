"""
Phase 8: Execution Models Unit Tests.
Verifies:
1. Versioned PaperExecutionPolicy governance and unvalidated assumption labeling.
2. Deterministic causal LatencyModel (seeded replay, timezone safety, causality rejection).
3. Direction-specific adverse SlippageModel and monotonicity (worse conditions never improve price).
4. Conservative Bid/Ask FillModel (BUY at Ask, SELL at Bid, exit pricing, gap open execution, ambiguous bar stop-first).
"""

from datetime import datetime, timedelta, timezone
import pytest

from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.latency_model import LatencyModel, LatencyModelError
from backend.app.execution.slippage_model import SlippageModel
from backend.app.execution.fill_model import FillModel, FillCalculationResult


def test_paper_execution_policy_governance():
    """Execution policy must be unapproved research assumptions and reject production approval."""
    policy = PaperExecutionPolicy()
    assert policy.version == "v1.0.0-paper"
    assert policy.status == "UNVALIDATED_RESEARCH_ASSUMPTION"
    assert policy.is_production_approved is False

    # Attempting to approve must fail closed
    with pytest.raises(ValueError, match="CRITICAL GOVERNANCE VIOLATION"):
        PaperExecutionPolicy(is_production_approved=True)

    # Max latency cannot be less than min latency
    with pytest.raises(ValueError, match="cannot be less than min_latency_ms"):
        PaperExecutionPolicy(min_latency_ms=200, max_latency_ms=100)

    # Fingerprint must be deterministic
    fp1 = policy.compute_fingerprint()
    fp2 = policy.compute_fingerprint()
    assert fp1 == fp2
    assert len(fp1) == 64


def test_latency_model_deterministic_replay():
    """Latency calculation must be strictly deterministic across replayed orders with same seed."""
    policy = PaperExecutionPolicy(min_latency_ms=50, max_latency_ms=250, deterministic_seed=42)

    order_id = "test-order-uuid-12345"
    lat1 = LatencyModel.compute_simulated_latency_ms(order_id, policy)
    lat2 = LatencyModel.compute_simulated_latency_ms(order_id, policy)

    assert lat1 == lat2
    assert 50 <= lat1 <= 250

    # Different order gets distinct deterministic latency
    lat_diff = LatencyModel.compute_simulated_latency_ms("different-order-uuid-99999", policy)
    assert 50 <= lat_diff <= 250


def test_latency_model_causality_and_timezone_enforcement():
    """Quotes arriving before eligible timestamp must be rejected; naive timezones must fail."""
    policy = PaperExecutionPolicy()
    now_utc = datetime.now(timezone.utc)

    # Naive timezone rejection
    naive_dt = datetime.now()
    with pytest.raises(LatencyModelError, match="must be timezone-aware"):
        LatencyModel.compute_eligible_timestamp(naive_dt, 100)

    with pytest.raises(LatencyModelError, match="must be timezone-aware"):
        LatencyModel.validate_quote_eligibility(naive_dt, now_utc)

    eligible_at = LatencyModel.compute_eligible_timestamp(now_utc, 150)
    assert eligible_at == now_utc + timedelta(milliseconds=150)

    # Quote 50ms before eligibility: REJECTED (causal violation)
    early_quote = now_utc + timedelta(milliseconds=100)
    is_ok, reason = LatencyModel.validate_quote_eligibility(early_quote, eligible_at)
    assert is_ok is False
    assert "causal violation" in reason

    # Quote exactly at or after eligibility: ACCEPTED
    valid_quote = now_utc + timedelta(milliseconds=150)
    is_ok, reason = LatencyModel.validate_quote_eligibility(valid_quote, eligible_at)
    assert is_ok is True
    assert reason == "ELIGIBLE"


def test_slippage_model_direction_specific_adverse():
    """Adverse slippage must increase BUY entry price and decrease SELL entry price."""
    policy = PaperExecutionPolicy(fixed_slippage_points=0.10)

    # BUY entry: Ask = 2650.50 -> Fill must be > Ask
    slip_pts, prov = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=1.0,
        spread_points=0.30,
        volatility_atr=2.0,
        policy=policy,
        is_gap=False,
    )
    assert slip_pts > 0.10
    buy_entry_price = SlippageModel.apply_directional_slippage(2650.50, slip_pts, "BUY", is_entry=True)
    assert buy_entry_price > 2650.50

    # SELL entry: Bid = 2650.20 -> Fill must be < Bid
    sell_entry_price = SlippageModel.apply_directional_slippage(2650.20, slip_pts, "SELL", is_entry=True)
    assert sell_entry_price < 2650.20

    # BUY exit (closing long at Bid): Liquidation must be < Bid
    buy_exit_price = SlippageModel.apply_directional_slippage(2650.20, slip_pts, "BUY", is_entry=False)
    assert buy_exit_price < 2650.20

    # SELL exit (closing short at Ask): Liquidation must be > Ask
    sell_exit_price = SlippageModel.apply_directional_slippage(2650.50, slip_pts, "SELL", is_entry=False)
    assert sell_exit_price > 2650.50


def test_slippage_model_monotonicity_under_stress():
    """Worse conditions (wider spread, higher vol, larger volume, gap) must NEVER produce lower slippage."""
    policy = PaperExecutionPolicy()

    # Baseline
    slip_base, _ = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=0.1, spread_points=0.20, volatility_atr=1.5, policy=policy, is_gap=False
    )

    # Wider spread
    slip_wide_spread, _ = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=0.1, spread_points=0.80, volatility_atr=1.5, policy=policy, is_gap=False
    )
    assert slip_wide_spread > slip_base

    # Higher volatility
    slip_high_vol, _ = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=0.1, spread_points=0.20, volatility_atr=5.0, policy=policy, is_gap=False
    )
    assert slip_high_vol > slip_base

    # Larger volume
    slip_large_vol, _ = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=50.0, spread_points=0.20, volatility_atr=1.5, policy=policy, is_gap=False
    )
    assert slip_large_vol > slip_base

    # Market gap opening
    slip_gap, _ = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=0.1, spread_points=0.20, volatility_atr=1.5, policy=policy, is_gap=True
    )
    assert slip_gap > slip_base


def test_slippage_model_fallback_transparency():
    """Missing or invalid spread/volatility must use conservative fallbacks and flag provenance."""
    policy = PaperExecutionPolicy(
        conservative_fallback_spread_points=0.45,
        conservative_fallback_volatility=3.00,
    )

    # Missing spread and volatility (None)
    slip_pts, prov = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=0.5, spread_points=None, volatility_atr=None, policy=policy
    )
    assert prov["used_spread_fallback"] is True
    assert prov["used_volatility_fallback"] is True
    assert prov["effective_spread"] == 0.45
    assert prov["effective_volatility"] == 3.00
    assert slip_pts > 0.0


def test_fill_model_entry_and_partial_fill():
    """FillModel must calculate entry fills with single-count commission and support partial fills."""
    policy = PaperExecutionPolicy(
        partial_fill_supported=True,
        synthetic_liquidity_cap_lots=1.0,  # Cap at 1.0 lot
        commission_per_lot=5.0,
    )

    # Order for 2.5 lots against Bid=2650.00, Ask=2650.30
    res = FillModel.calculate_entry_fill(
        side="BUY",
        bid=2650.00,
        ask=2650.30,
        requested_volume=2.5,
        spread_points=0.30,
        volatility_atr=2.0,
        policy=policy,
    )

    # Tranche filled 1.0 lot, remaining 1.5 lots
    assert res.filled_volume == 1.0
    assert res.remaining_volume == 1.5
    assert res.is_complete is False
    assert res.reference_quote_price == 2650.30  # Ask
    assert res.simulated_fill_price > 2650.30     # Ask + slippage
    assert res.commission_paid == 5.0            # 1.0 lot * $5.0


def test_fill_model_adverse_gap_execution():
    """Market gap through stop loss must execute at opening executable quote, NEVER at barrier price!"""
    policy = PaperExecutionPolicy(fixed_slippage_points=0.05, gap_slippage_multiplier=1.5)

    # Long position: SL is at 2640.00
    # Market gaps down, opening bar Bid is at 2632.00 (8 points below SL!)
    res = FillModel.calculate_exit_fill(
        side="BUY",
        bid=2632.00,
        ask=2632.40,
        volume_to_close=1.0,
        spread_points=0.40,
        volatility_atr=2.0,
        policy=policy,
        is_gap=True,
        gap_opening_quote=2632.00,
    )

    assert res.is_gap_fill is True
    assert res.reference_quote_price == 2632.00
    # Fill price must be <= 2632.00 (opening Bid minus adverse exit slippage), NEVER 2640.00!
    assert res.simulated_fill_price <= 2632.00
    assert res.simulated_fill_price < 2640.00


def test_fill_model_ambiguous_intra_bar_conservative_stop_first():
    """When both SL and TP are touched in the same bar, resolution must be conservative STOP-FIRST."""
    # Long position: entry 2650, SL 2640, TP 2660
    # Wide bar: Open 2648, High 2662 (TP breached), Low 2638 (SL breached), Close 2655
    outcome, exit_ref, is_gap = FillModel.resolve_ambiguous_intra_bar(
        side="BUY",
        bar_open=2648.0,
        bar_high=2662.0,
        bar_low=2638.0,
        bar_close=2655.0,
        stop_loss_price=2640.0,
        take_profit_price=2660.0,
    )

    assert outcome == "STOP_LOSS"
    assert exit_ref == 2640.0
    assert is_gap is False

    # Short position: entry 2650, SL 2660, TP 2640
    # Wide bar: Open 2652, High 2665 (SL breached), Low 2635 (TP breached), Close 2645
    outcome_short, exit_ref_short, is_gap_short = FillModel.resolve_ambiguous_intra_bar(
        side="SELL",
        bar_open=2652.0,
        bar_high=2665.0,
        bar_low=2635.0,
        bar_close=2645.0,
        stop_loss_price=2660.0,
        take_profit_price=2640.0,
    )

    assert outcome_short == "STOP_LOSS"
    assert exit_ref_short == 2660.0
    assert is_gap_short is False
