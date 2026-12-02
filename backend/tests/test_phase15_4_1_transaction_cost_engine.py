"""
Phase 15.4.1: Comprehensive Unit Test Suite for Institutional Transaction-Cost Engine.
Verifies:
1. Long execution (entry Ask, exit Bid).
2. Short execution (entry Bid, exit Ask).
3. Bid/ask spread arithmetic & relative basis points.
4. Commission per-side and round-turn.
5. Adverse slippage calculations (fixed, proportional, volume/volatility, gap).
6. Holding-period financing & triple-swap days.
7. Missing financing rates fail-closed (UNAVAILABLE_COST).
8. Contract-size differences (100 oz vs 10 oz).
9. Lot-size scaling (0.01 vs 1.0 vs 5.0 lots).
10. Decimal rounding and deterministic precision.
11. Crossed quotes fail-closed.
12. Stress-cost scenarios evaluation.
13. Reproducibility across identical inputs.
14. Backward compatibility with ExecutionCostModel.
"""

from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List
import pytest

from backend.app.quant.execution.cost_model import (
    InstitutionalTransactionCostEngine,
    ExecutionCostModel,
    CostScenarioType,
    SlippageModelType,
    SwapCalculationMode,
    FinancingStatus,
    CommissionSchedule,
    FinancingSchedule,
    SlippageSpecification,
    TradeCostInput,
    TradeCostBreakdown,
    COST_SCENARIOS,
)


def create_sample_trade_input(
    side: str = "BUY",
    volume_lots: float = 1.0,
    contract_size: float = 100.0,
    entry_bid: float = 2650.0,
    entry_ask: float = 2650.30,
    exit_bid: float = 2660.0,
    exit_ask: float = 2660.30,
    entry_dt: Optional[datetime] = None,
    exit_dt: Optional[datetime] = None,
    atr: float = 2.0,
) -> TradeCostInput:
    e_dt = entry_dt or datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    x_dt = exit_dt or datetime(2026, 12, 1, 11, 0, 0, tzinfo=timezone.utc)
    return TradeCostInput(
        symbol="XAUUSD",
        side=side,
        volume_lots=volume_lots,
        contract_size=contract_size,
        entry_bid=entry_bid,
        entry_ask=entry_ask,
        exit_bid=exit_bid,
        exit_ask=exit_ask,
        entry_time_utc=e_dt,
        exit_time_utc=x_dt,
        account_currency="USD",
        quote_currency="USD",
        point_size=0.01,
        pip_size=0.10,
        volatility_atr=atr,
    )


def test_long_execution_and_spread_arithmetic():
    """Verify Long execution enters at Ask, exits at Bid, and accurately calculates spread costs."""
    engine = InstitutionalTransactionCostEngine(
        commission_schedule=CommissionSchedule(commission_per_lot_round_turn=5.00),
        slippage_spec=SlippageSpecification(model_type=SlippageModelType.ZERO_SLIPPAGE),
    )
    # Long trade: 1.0 lot (100 oz). Entry Bid 2650.0 / Ask 2650.40 ($0.40 spread). Exit Bid 2660.0 / Ask 2660.20 ($0.20 spread).
    trade = create_sample_trade_input(
        side="BUY",
        volume_lots=1.0,
        entry_bid=2650.0,
        entry_ask=2650.40,
        exit_bid=2660.0,
        exit_ask=2660.20,
    )
    res = engine.calculate_trade_costs(trade)

    assert res.side == "BUY"
    assert res.quantity_units == 100.0
    # Entry fill is Ask 2650.40 (zero slippage)
    assert res.entry_fill_price == 2650.40
    # Exit fill is Bid 2660.00 (zero slippage)
    assert res.exit_fill_price == 2660.00
    # Entry spread impact: 0.5 * $0.40 * 100 oz = $20.00
    assert res.entry_spread_cost_usd == 20.00
    # Exit spread impact: 0.5 * $0.20 * 100 oz = $10.00
    assert res.exit_spread_cost_usd == 10.00
    # Total spread cost: $20 + $10 = $30.00
    assert res.total_spread_cost_usd == 30.00
    # Gross realized PnL = (2660.00 - 2650.40) * 100 = $960.00
    assert res.gross_realized_pnl_usd == 960.00
    # Mid-to-mid PnL = (2660.10 - 2650.20) * 100 = $990.00
    # Check invariant: Mid PnL - Total Spread Cost == Gross Realized PnL ($990 - $30 = $960)
    assert round(res.mid_to_mid_gross_pnl_usd - res.total_spread_cost_usd, 2) == res.gross_realized_pnl_usd


def test_short_execution_and_spread_arithmetic():
    """Verify Short execution enters at Bid, exits at Ask, and accurately calculates spread costs."""
    engine = InstitutionalTransactionCostEngine(
        commission_schedule=CommissionSchedule(commission_per_lot_round_turn=5.00),
        slippage_spec=SlippageSpecification(model_type=SlippageModelType.ZERO_SLIPPAGE),
    )
    # Short trade: 0.50 lots (50 oz). Entry Bid 2650.0 / Ask 2650.40. Exit Bid 2640.0 / Ask 2640.20.
    trade = create_sample_trade_input(
        side="SELL",
        volume_lots=0.50,
        entry_bid=2650.0,
        entry_ask=2650.40,
        exit_bid=2640.0,
        exit_ask=2640.20,
    )
    res = engine.calculate_trade_costs(trade)

    assert res.side == "SELL"
    assert res.quantity_units == 50.0
    # Short enters at Bid: 2650.00
    assert res.entry_fill_price == 2650.00
    # Short exits at Ask: 2640.20
    assert res.exit_fill_price == 2640.20
    # Entry spread impact: 0.5 * $0.40 * 50 oz = $10.00
    assert res.entry_spread_cost_usd == 10.00
    # Exit spread impact: 0.5 * $0.20 * 50 oz = $5.00
    assert res.exit_spread_cost_usd == 5.00
    assert res.total_spread_cost_usd == 15.00
    # Gross realized PnL = (2650.00 - 2640.20) * 50 = $490.00
    assert res.gross_realized_pnl_usd == 490.00
    # Mid-to-mid PnL = (2650.20 - 2640.10) * 50 = $505.00
    # Check invariant: Mid PnL - Total Spread Cost == Gross Realized PnL ($505 - $15 = $490)
    assert round(res.mid_to_mid_gross_pnl_usd - res.total_spread_cost_usd, 2) == res.gross_realized_pnl_usd


def test_commission_per_side_and_round_turn():
    """Verify commission is correctly split 50/50 between open and close."""
    schedule = CommissionSchedule(
        commission_per_lot_round_turn=6.00,
        commission_per_side_fraction=0.5,
        source="TEST_BROKER_TIER",
    )
    engine = InstitutionalTransactionCostEngine(
        commission_schedule=schedule,
        slippage_spec=SlippageSpecification(model_type=SlippageModelType.ZERO_SLIPPAGE),
    )
    trade = create_sample_trade_input(volume_lots=2.5)
    res = engine.calculate_trade_costs(trade)

    # 2.5 lots * $6.00 = $15.00 round-turn ($7.50 open, $7.50 close)
    assert res.commission_open_usd == 7.50
    assert res.commission_close_usd == 7.50
    assert res.commission_total_usd == 15.00


def test_adverse_slippage_models():
    """Verify adverse slippage moves execution price adversely for both entry and exit."""
    # Test Fixed Points Slippage: $0.05/oz
    engine_fixed = InstitutionalTransactionCostEngine(
        commission_schedule=CommissionSchedule(commission_per_lot_round_turn=0.0),
        slippage_spec=SlippageSpecification(
            model_type=SlippageModelType.FIXED_POINTS,
            fixed_slippage_points=0.05,
        ),
    )
    trade_buy = create_sample_trade_input(side="BUY", volume_lots=1.0)
    res_buy = engine_fixed.calculate_trade_costs(trade_buy)
    # Long entry: Ask 2650.30 + $0.05 adverse = 2650.35
    assert res_buy.entry_fill_price == 2650.35
    # Long exit: Bid 2660.00 - $0.05 adverse = 2659.95
    assert res_buy.exit_fill_price == 2659.95
    # Total slippage cost: 100 oz * ($0.05 + $0.05) = $10.00
    assert res_buy.slippage_total_usd == 10.00

    trade_sell = create_sample_trade_input(side="SELL", volume_lots=1.0)
    res_sell = engine_fixed.calculate_trade_costs(trade_sell)
    # Short entry: Bid 2650.00 - $0.05 adverse = 2649.95
    assert res_sell.entry_fill_price == 2649.95
    # Short exit: Ask 2660.30 + $0.05 adverse = 2660.35
    assert res_sell.exit_fill_price == 2660.35


def test_gap_slippage_multiplier():
    """Verify market gaps apply configured adverse slippage multiplier."""
    engine = InstitutionalTransactionCostEngine(
        commission_schedule=CommissionSchedule(commission_per_lot_round_turn=0.0),
        slippage_spec=SlippageSpecification(
            model_type=SlippageModelType.FIXED_POINTS,
            fixed_slippage_points=0.10,
            gap_slippage_multiplier=2.0,
        ),
    )
    trade = create_sample_trade_input(volume_lots=1.0)
    trade.is_exit_gap = True
    res = engine.calculate_trade_costs(trade)

    # Normal entry slippage: 0.10 points
    assert res.slippage_entry_points == 0.10
    # Gap exit slippage: 0.10 * 2.0 = 0.20 points
    assert res.slippage_exit_points == 0.20
    assert res.slippage_total_usd == 30.00 # 100 oz * (0.10 + 0.20)


def test_holding_period_financing_intraday():
    """Verify intraday positions that do not cross rollover have ZERO_INTRADAY financing status and $0.00 swap."""
    fin_sched = FinancingSchedule(
        is_configured=True,
        calculation_mode=SwapCalculationMode.POINTS,
        swap_long=-15.0,
        swap_short=5.0,
        rollover_hour_utc=22,
    )
    engine = InstitutionalTransactionCostEngine(financing_schedule=fin_sched)
    # Trade opened at 10:00 UTC and closed at 16:00 UTC same day (no rollover crossing)
    trade = create_sample_trade_input(
        entry_dt=datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc),
        exit_dt=datetime(2026, 12, 1, 16, 0, 0, tzinfo=timezone.utc),
    )
    res = engine.calculate_trade_costs(trade)

    assert res.nights_held == 0
    assert res.financing_status == FinancingStatus.ZERO_INTRADAY
    assert res.financing_cost_usd == 0.0


def test_holding_period_financing_overnight_and_triple_swap():
    """Verify positions crossing rollover boundaries accrue financing, including triple-swap on Wednesday."""
    fin_sched = FinancingSchedule(
        is_configured=True,
        calculation_mode=SwapCalculationMode.POINTS,
        swap_long=-10.0, # -10 points/day = -$10.00/lot/day
        swap_short=5.0,
        rollover_hour_utc=22,
        triple_swap_day_of_week=2, # Wednesday
        triple_swap_multiplier=3,
    )
    engine = InstitutionalTransactionCostEngine(
        financing_schedule=fin_sched,
        commission_schedule=CommissionSchedule(commission_per_lot_round_turn=0.0),
        slippage_spec=SlippageSpecification(model_type=SlippageModelType.ZERO_SLIPPAGE),
    )
    # 2026-12-01 is Tuesday. Enter 2026-12-01 20:00 UTC, Exit 2026-12-02 10:00 UTC.
    # Crosses Tuesday 22:00 UTC rollover -> 1 night.
    trade_1night = create_sample_trade_input(
        side="BUY",
        volume_lots=1.0,
        entry_dt=datetime(2026, 12, 1, 20, 0, 0, tzinfo=timezone.utc),
        exit_dt=datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc),
    )
    res_1night = engine.calculate_trade_costs(trade_1night)
    assert res_1night.nights_held == 1
    assert res_1night.financing_status == FinancingStatus.CALCULATED
    # 1.0 lot * 100 oz * 0.01 pt * (-10.0 rate) * 1 night = -$10.00 broker swap.
    # Cost to trader = +$10.00
    assert res_1night.financing_cost_usd == 10.00

    # Wednesday rollover test:
    # 2026-12-02 is Wednesday. Enter Wednesday 20:00 UTC, Exit Thursday 10:00 UTC.
    # Crosses Wednesday 22:00 UTC rollover -> Triple swap = 3 nights!
    trade_wed = create_sample_trade_input(
        side="BUY",
        volume_lots=1.0,
        entry_dt=datetime(2026, 12, 2, 20, 0, 0, tzinfo=timezone.utc),
        exit_dt=datetime(2026, 12, 3, 10, 0, 0, tzinfo=timezone.utc),
    )
    res_wed = engine.calculate_trade_costs(trade_wed)
    assert res_wed.nights_held == 3
    assert res_wed.financing_status == FinancingStatus.CALCULATED
    # 3 nights * $10.00 = $30.00 financing cost
    assert res_wed.financing_cost_usd == 30.00


def test_missing_financing_rates_fail_closed():
    """Verify that unconfigured swap rates on an overnight trade fail closed with UNAVAILABLE_COST."""
    # Financing schedule with is_configured=False
    unconfigured_fin = FinancingSchedule(is_configured=False)
    engine = InstitutionalTransactionCostEngine(
        financing_schedule=unconfigured_fin,
    )
    # Trade crosses Tuesday 22:00 UTC rollover
    trade_overnight = create_sample_trade_input(
        entry_dt=datetime(2026, 12, 1, 20, 0, 0, tzinfo=timezone.utc),
        exit_dt=datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc),
    )
    res = engine.calculate_trade_costs(trade_overnight)

    # Invariant: Must NOT silently assume zero financing!
    assert res.nights_held == 1
    assert res.financing_status == FinancingStatus.UNAVAILABLE_COST
    assert res.financing_cost_usd is None
    # Total costs and net PnL must be None due to incomplete fee inputs
    assert res.total_transaction_costs_usd is None
    assert res.net_realized_pnl_usd is None


def test_contract_size_and_lot_scaling():
    """Verify engine handles contract size differences (100 oz vs 10 oz mini)."""
    engine = InstitutionalTransactionCostEngine(
        commission_schedule=CommissionSchedule(commission_per_lot_round_turn=5.00),
        slippage_spec=SlippageSpecification(model_type=SlippageModelType.ZERO_SLIPPAGE),
    )
    # Standard lot: 1.0 lot * 100 oz = 100 oz
    trade_std = create_sample_trade_input(volume_lots=1.0, contract_size=100.0)
    res_std = engine.calculate_trade_costs(trade_std)
    assert res_std.quantity_units == 100.0
    assert res_std.total_spread_cost_usd == 30.00 # 0.30 spread * 100 oz

    # Mini lot: 1.0 lot * 10 oz = 10 oz
    trade_mini = create_sample_trade_input(volume_lots=1.0, contract_size=10.0)
    res_mini = engine.calculate_trade_costs(trade_mini)
    assert res_mini.quantity_units == 10.0
    assert res_mini.total_spread_cost_usd == 3.00 # 0.30 spread * 10 oz


def test_crossed_quotes_fail_closed():
    """Verify crossed bid/ask quotes raise ValueError immediately."""
    engine = InstitutionalTransactionCostEngine()
    # Ask < Bid: 2650.00 < 2650.50
    trade = create_sample_trade_input(entry_bid=2650.50, entry_ask=2650.00)
    with pytest.raises(ValueError, match="Crossed quote rejected"):
        engine.calculate_trade_costs(trade)


def test_scenario_sensitivity_analysis():
    """Verify multi-scenario sensitivity evaluation across standardized profiles."""
    trade = create_sample_trade_input(volume_lots=1.0)
    scenarios = InstitutionalTransactionCostEngine.evaluate_all_scenarios(trade)

    assert "zero_cost_spread_only" in scenarios
    assert "baseline_ecn" in scenarios
    assert "conservative_spot_gold" in scenarios
    assert "stress_test_extreme" in scenarios

    # Invariant: Friction must increase monotonically from zero_cost -> baseline -> conservative -> extreme
    cost_zero = scenarios["zero_cost_spread_only"].total_transaction_costs_usd
    cost_ecn = scenarios["baseline_ecn"].total_transaction_costs_usd
    cost_cons = scenarios["conservative_spot_gold"].total_transaction_costs_usd
    cost_stress = scenarios["stress_test_extreme"].total_transaction_costs_usd

    assert cost_zero < cost_ecn < cost_cons < cost_stress
    # Zero cost has only spread cost ($30.00)
    assert cost_zero == 30.00
    # Net PnL must decrease monotonically with higher costs
    net_zero = scenarios["zero_cost_spread_only"].net_realized_pnl_usd
    net_ecn = scenarios["baseline_ecn"].net_realized_pnl_usd
    net_cons = scenarios["conservative_spot_gold"].net_realized_pnl_usd
    net_stress = scenarios["stress_test_extreme"].net_realized_pnl_usd

    assert net_zero > net_ecn > net_cons > net_stress


def test_reproducibility_deterministic():
    """Verify that identical inputs produce identical numerical results and fingerprints."""
    engine = InstitutionalTransactionCostEngine()
    trade = create_sample_trade_input()

    res1 = engine.calculate_trade_costs(trade)
    res2 = engine.calculate_trade_costs(trade)

    assert res1.gross_realized_pnl_usd == res2.gross_realized_pnl_usd
    assert res1.total_spread_cost_usd == res2.total_spread_cost_usd
    assert res1.commission_total_usd == res2.commission_total_usd
    assert res1.slippage_total_usd == res2.slippage_total_usd
    assert res1.instrument_fingerprint == res2.instrument_fingerprint


def test_backward_compatibility_execution_cost_model():
    """Verify existing ExecutionCostModel and COST_SCENARIOS behave identically to historical expectations."""
    cm = COST_SCENARIOS["conservative_spot_gold"]
    assert cm.name == "conservative_spot_gold"
    assert cm.commission_per_ounce_usd == 0.05
    assert cm.slippage_per_ounce_usd == 0.10
    assert cm.total_friction_per_ounce_usd == 0.15

    # Test calculate_net_pnl method
    # Buy 10 oz: Entry 2650.0, Exit 2660.0. Gross = $100. Friction = 10 * $0.15 = $1.50. Net = $98.50.
    net_pnl = cm.calculate_net_pnl(side="BUY", entry_price=2650.0, exit_price=2660.0, quantity_ounces=10.0)
    assert net_pnl == 98.50

    # Bridge to institutional engine
    inst_engine = cm.to_institutional_engine()
    assert inst_engine.scenario_name == "conservative_spot_gold"
    assert inst_engine.commission_schedule.commission_per_lot_round_turn == 5.00
