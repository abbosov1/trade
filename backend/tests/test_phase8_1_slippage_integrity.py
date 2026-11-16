"""
Phase 8.1: Rigorous Mathematical Slippage Invariants and Monotonicity Test Suite.
Verifies:
1. Slippage is strictly non-negative at every permitted input.
2. Slippage never creates favorable price improvement.
3. BUY entry fill is never below Ask.
4. SELL entry fill is never above Bid.
5. BUY exit fill is never above Bid when adverse slippage is applied.
6. SELL exit fill is never below Ask when adverse slippage is applied.
7. Wider spread cannot improve execution result (monotonic non-decreasing).
8. Higher volatility cannot improve execution result.
9. Larger order size cannot improve execution result under configured model.
10. Spread ratio below 1.0 never generates a negative spread-expansion penalty.
11. Extreme inputs remain numerically bounded and clamped to max_slippage_points.
12. Deterministic execution: identical policy and inputs produce identical slippage.
"""

import math
import pytest
from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.slippage_model import SlippageModel


@pytest.fixture
def base_policy() -> PaperExecutionPolicy:
    """Standard unvalidated research paper execution policy."""
    return PaperExecutionPolicy(
        version="v1.0.0-paper",
        status="UNVALIDATED_RESEARCH_ASSUMPTION",
        is_production_approved=False,
        fixed_slippage_points=0.05,
        baseline_spread_points=0.25,
        spread_expansion_ratio=1.0,
        max_excess_spread_ratio=2.0,
        volatility_multiplier=0.05,
        volume_impact_factor=0.0001,
        volume_exponent=1.0,
        max_slippage_points=5.0,
        gap_slippage_multiplier=1.5,
    )


# ==============================================================================
# TEST 1 & 2: Non-Negativity & No Favorable Price Improvement
# ==============================================================================

@pytest.mark.parametrize("spread", [0.0001, 0.05, 0.15, 0.25, 0.50, 1.00, 2.50])
@pytest.mark.parametrize("volatility", [0.001, 0.5, 1.5, 3.0, 10.0])
@pytest.mark.parametrize("volume", [0.01, 0.1, 1.0, 5.0, 20.0])
@pytest.mark.parametrize("is_gap", [False, True])
def test_slippage_strictly_non_negative_and_no_price_improvement(
    base_policy: PaperExecutionPolicy,
    spread: float,
    volatility: float,
    volume: float,
    is_gap: bool,
):
    """Slippage magnitude must be strictly non-negative across all permitted parameter domains."""
    slip, prov = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=volume,
        spread_points=spread,
        volatility_atr=volatility,
        policy=base_policy,
        is_gap=is_gap,
    )
    assert slip >= 0.0
    assert prov["adverse_slippage_points"] >= 0.0
    assert prov["spread_component"] >= 0.0
    assert prov["volatility_component"] >= 0.0
    assert prov["volume_component"] >= 0.0
    assert prov["fixed_component"] >= 0.0


# ==============================================================================
# TEST 3, 4, 5, 6: Direction-Specific Fill Boundaries (Entry and Exit)
# ==============================================================================

@pytest.mark.parametrize("ask,bid", [(2650.25, 2650.00), (2700.50, 2700.10), (2500.80, 2500.00)])
@pytest.mark.parametrize("slip", [0.0, 0.05, 0.25, 1.50, 5.0])
def test_entry_and_exit_directional_adversity(ask: float, bid: float, slip: float):
    """
    Direction-specific adverse execution prices:
    - BUY entry executes at Ask + Slip >= Ask (never below Ask)
    - SELL entry executes at Bid - Slip <= Bid (never above Bid)
    - BUY exit (long liquidation) executes at Bid - Slip <= Bid (never above Bid)
    - SELL exit (short liquidation) executes at Ask + Slip >= Ask (never below Ask)
    """
    # 1. Entry Fills
    buy_entry = SlippageModel.apply_directional_slippage(ask, slip, side="BUY", is_entry=True)
    assert buy_entry >= ask
    assert abs(buy_entry - (ask + slip)) < 1e-5

    sell_entry = SlippageModel.apply_directional_slippage(bid, slip, side="SELL", is_entry=True)
    assert sell_entry <= bid
    assert abs(sell_entry - (bid - slip)) < 1e-5

    # 2. Exit Fills (Liquidation)
    buy_exit = SlippageModel.apply_directional_slippage(bid, slip, side="BUY", is_entry=False)
    assert buy_exit <= bid
    assert abs(buy_exit - (bid - slip)) < 1e-5

    sell_exit = SlippageModel.apply_directional_slippage(ask, slip, side="SELL", is_entry=False)
    assert sell_exit >= ask
    assert abs(sell_exit - (ask + slip)) < 1e-5


# ==============================================================================
# TEST 7: Wider Spread Cannot Improve Execution Result (Monotonicity)
# ==============================================================================

def test_spread_monotonicity(base_policy: PaperExecutionPolicy):
    """As spread expands from baseline to extreme surge, adverse slippage must monotonically increase."""
    spreads = [0.10, 0.20, 0.25, 0.35, 0.50, 0.75, 1.00, 1.50, 2.00]
    previous_slip = -1.0

    for sp in spreads:
        slip, prov = SlippageModel.calculate_adverse_slippage_points(
            volume_lots=1.0,
            spread_points=sp,
            volatility_atr=2.0,
            policy=base_policy,
        )
        assert slip >= previous_slip, f"Slippage decreased when spread widened: {slip} < {previous_slip} at spread {sp}"
        previous_slip = slip


# ==============================================================================
# TEST 8: Higher Volatility Cannot Improve Execution Result (Monotonicity)
# ==============================================================================

def test_volatility_monotonicity(base_policy: PaperExecutionPolicy):
    """As volatility increases, adverse slippage must monotonically increase."""
    volatilities = [0.5, 1.0, 2.0, 3.5, 5.0, 8.0, 15.0]
    previous_slip = -1.0

    for vol in volatilities:
        slip, _ = SlippageModel.calculate_adverse_slippage_points(
            volume_lots=1.0,
            spread_points=0.25,
            volatility_atr=vol,
            policy=base_policy,
        )
        assert slip >= previous_slip, f"Slippage decreased when volatility rose: {slip} < {previous_slip} at ATR {vol}"
        previous_slip = slip


# ==============================================================================
# TEST 9: Larger Order Size Cannot Improve Execution Result (Monotonicity)
# ==============================================================================

def test_volume_monotonicity(base_policy: PaperExecutionPolicy):
    """Larger requested volume must produce equal or greater adverse slippage."""
    lots_sequence = [0.01, 0.05, 0.10, 0.50, 1.0, 2.0, 5.0, 10.0, 50.0]
    previous_slip = -1.0

    for lots in lots_sequence:
        slip, _ = SlippageModel.calculate_adverse_slippage_points(
            volume_lots=lots,
            spread_points=0.25,
            volatility_atr=2.0,
            policy=base_policy,
        )
        assert slip >= previous_slip, f"Slippage decreased when volume increased: {slip} < {previous_slip} at lots {lots}"
        previous_slip = slip


# ==============================================================================
# TEST 10: Spread Ratio Below 1.0 Never Generates Negative Penalty
# ==============================================================================

@pytest.mark.parametrize("sub_ratio_spread", [0.01, 0.05, 0.10, 0.15, 0.20, 0.2499])
def test_tight_spread_ratio_below_one_penalty_clamped_to_zero(
    base_policy: PaperExecutionPolicy,
    sub_ratio_spread: float,
):
    """
    When Spread < Baseline (Ratio < 1.0), E(Ratio) = max(0, min(Ratio - 1, R_max)) == 0.0.
    Therefore, the spread expansion penalty exp(E(Ratio)) - 1 == 0.0.
    It must NEVER be negative (which would improperly discount fixed/volatility slippage).
    """
    slip, prov = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=1.0,
        spread_points=sub_ratio_spread,
        volatility_atr=2.0,
        policy=base_policy,
    )
    # Excess ratio must be clamped to exactly 0.0
    assert prov["excess_ratio_clamped"] == 0.0
    assert prov["spread_component"] == 0.0

    # Total slippage must equal fixed + vol + volume, without any negative deduction
    expected_non_spread = (
        base_policy.fixed_slippage_points
        + (base_policy.volatility_multiplier * 2.0)
        + (base_policy.volume_impact_factor * 1.0)
    )
    assert abs(slip - round(expected_non_spread, 4)) < 1e-4


# ==============================================================================
# TEST 11: Extreme Inputs Remain Numerically Bounded
# ==============================================================================

def test_extreme_inputs_clamped_to_max_slippage(base_policy: PaperExecutionPolicy):
    """Under absurdly extreme market conditions, output is bounded by max_slippage_points without overflow."""
    slip, prov = SlippageModel.calculate_adverse_slippage_points(
        volume_lots=10000.0,
        spread_points=50.0,
        volatility_atr=100.0,
        policy=base_policy,
        is_gap=True,
    )
    assert slip == base_policy.max_slippage_points
    assert prov["adverse_slippage_points"] == base_policy.max_slippage_points
    assert math.isfinite(slip)


# ==============================================================================
# TEST 12: Determinism: Identical Policy and Inputs Produce Identical Slippage
# ==============================================================================

def test_slippage_deterministic_replay(base_policy: PaperExecutionPolicy):
    """Evaluating identical parameters 100 times produces bit-exact identical results."""
    results = [
        SlippageModel.calculate_adverse_slippage_points(
            volume_lots=2.5,
            spread_points=0.35,
            volatility_atr=2.8,
            policy=base_policy,
            is_gap=False,
        )[0]
        for _ in range(100)
    ]
    assert len(set(results)) == 1
    assert results[0] > 0.0
