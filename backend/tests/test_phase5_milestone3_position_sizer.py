"""
Phase 5 Milestone 3 Synthetic Unit Tests.
Institutional Volatility-Adjusted Position Sizing & Margin Risk Budgeting.

Strictly synthetic deterministic fixtures.
Zero protected data access.
Zero holdout access.
No reliance on real or quarantined data lakes.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
from typing import Optional
import pytest

from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.position_sizer import (
    CurrencyConversionRate,
    PositionSizer,
    PositionSizerConfig,
    PositionSizerRejectionReason,
    PositionSizingOutput,
)
from backend.app.quant.signals.dynamic_barriers import DynamicBarrierOutput
from backend.app.quant.signals.regime_evaluator import VolatilityState


# ---------------------------------------------------------------------------
# Synthetic Test Fixture Helpers
# ---------------------------------------------------------------------------

def make_test_barrier(
    is_accepted: bool = True,
    direction: str = "BUY",
    entry_reference_price: float = 2350.25,
    stop_loss_price: float = 2345.25,
    take_profit_price: float = 2358.75,
    trade_stop_risk_price: float = 5.00,
    trade_target_reward_price: float = 8.50,
    round_turn_friction_usd: float = 0.15,
    volatility_regime: VolatilityState = VolatilityState.NORMAL,
    config_fingerprint: str = "7bc5205016cdf083",
    vertical_barrier_at: datetime = datetime(2025, 6, 1, 13, 5, tzinfo=timezone.utc),
) -> DynamicBarrierOutput:
    """Creates a deterministic synthetic DynamicBarrierOutput fixture."""
    return DynamicBarrierOutput(
        is_accepted=is_accepted,
        direction=direction,
        entry_reference_price=entry_reference_price,
        stop_loss_price=stop_loss_price,
        take_profit_price=take_profit_price,
        vertical_barrier_at=vertical_barrier_at,
        trade_stop_risk_price=trade_stop_risk_price,
        trade_target_reward_price=trade_target_reward_price,
        broker_sl_placement_distance_price=4.75,
        broker_tp_placement_distance_price=8.75,
        round_turn_friction_usd=round_turn_friction_usd,
        gross_reward_to_risk=1.7,
        cost_adjusted_reward_to_risk=1.62,
        tick_rounding_details={"tick_size": 0.01, "digits": 2},
        volatility_regime=volatility_regime,
        profile_version="v1.0.0",
        config_fingerprint=config_fingerprint,
        rejection_reasons=[] if is_accepted else ["BARRIER_REJECTED"],
        provenance={"test": "synthetic"},
    )


def make_test_spec(
    symbol: str = "XAUUSD",
    digits: int = 2,
    point: float = 0.01,
    tick_size: float = 0.01,
    tick_value: float = 1.0,
    contract_size: float = 100.0,
    volume_min: float = 0.01,
    volume_max: float = 50.0,
    volume_step: float = 0.01,
    stops_level: int = 100,
    margin_initial: float = 0.05,  # 5% margin rate
    margin_currency: str = "USD",
    profit_currency: str = "USD",
) -> BrokerInstrumentSpecification:
    """Creates a deterministic synthetic BrokerInstrumentSpecification fixture."""
    return BrokerInstrumentSpecification(
        symbol=symbol,
        broker_name="SyntheticBroker",
        server="SyntheticServer",
        retrieval_timestamp=datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc),
        digits=digits,
        point=point,
        tick_size=tick_size,
        tick_value=tick_value,
        contract_size=contract_size,
        volume_min=volume_min,
        volume_max=volume_max,
        volume_step=volume_step,
        stops_level=stops_level,
        margin_initial=margin_initial,
        margin_maintenance=margin_initial,
        margin_currency=margin_currency,
        profit_currency=profit_currency,
        swap_long=-5.0,
        swap_short=2.0,
        swap_mode=1,
        swap_rollover3days=3,
        trade_mode=2,
        is_trading_allowed=True,
    )


def make_test_conversion(
    from_currency: str = "USD",
    to_currency: str = "EUR",
    rate: float = 0.92,
    decision_at: datetime = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc),
    observed_offset_seconds: Optional[float] = None,
    available_offset_seconds: float = 30.0,
) -> CurrencyConversionRate:
    """Creates a deterministic point-in-time causal FX conversion rate."""
    if observed_offset_seconds is None:
        observed_offset_seconds = available_offset_seconds + 30.0
    return CurrencyConversionRate(
        from_currency=from_currency,
        to_currency=to_currency,
        rate=rate,
        quote_convention="TO_PER_FROM",
        observed_at=decision_at - timedelta(seconds=observed_offset_seconds),
        available_at=decision_at - timedelta(seconds=available_offset_seconds),
    )


# ===========================================================================
# 1. RISK BUDGET TESTS
# ===========================================================================

class TestRiskBudgetCalculations:
    """Tests for risk budget enforcement, equity scaling, and ceiling guards."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.spec = make_test_spec()
        self.available_margin = 50000.0

    @pytest.mark.parametrize(
        "equity,risk_fraction,expected_budget",
        [
            (10000.0, 0.01, 100.0),
            (50000.0, 0.005, 250.0),
            (100000.0, 0.0025, 250.0),
            (25000.0, 0.01, 250.0),
        ],
    )
    def test_risk_budget_calculation_across_equities(self, equity, risk_fraction, expected_budget):
        """Monetary risk budget scales linearly with equity and requested risk fraction."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=equity,
            account_currency="USD",
            requested_risk_fraction=risk_fraction,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.risk_budget_account == pytest.approx(expected_budget, rel=1e-5)
        assert out.requested_risk_fraction == risk_fraction
        assert out.effective_risk_fraction == risk_fraction

    def test_exact_maximum_risk_ceiling_accepted(self):
        """Exact maximum risk ceiling (1.0% = 0.01) is accepted."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.risk_budget_account == 1000.0

    def test_risk_fraction_exceeding_ceiling_fails_closed(self):
        """Requested risk fraction above 1% ceiling fails closed with RISK_FRACTION_EXCEEDS_LIMIT."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.015,  # 1.5% > 1.0% max
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.RISK_FRACTION_EXCEEDS_LIMIT.value in out.rejection_reasons

    @pytest.mark.parametrize("bad_equity", [0.0, -1000.0, float("nan"), float("inf"), float("-inf")])
    def test_invalid_equity_fails_closed(self, bad_equity):
        """Zero, negative, or non-finite equity fails closed with INVALID_ACCOUNT_EQUITY."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=bad_equity,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_ACCOUNT_EQUITY.value in out.rejection_reasons

    @pytest.mark.parametrize("bad_risk", [0.0, -0.01, float("nan"), float("inf")])
    def test_invalid_risk_fraction_fails_closed(self, bad_risk):
        """Zero, negative, or non-finite risk fraction fails closed with INVALID_RISK_FRACTION."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=bad_risk,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_RISK_FRACTION.value in out.rejection_reasons


# ===========================================================================
# 2. CONTRACT SIZE & CURRENCY CONVERSION TESTS
# ===========================================================================

class TestContractSizeAndCurrencyConversions:
    """Tests contract size dynamics and causal FX currency conversions."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.available_margin = 50000.0

    @pytest.mark.parametrize("contract_size", [100.0, 10.0, 1.0])
    def test_different_contract_sizes(self, contract_size):
        """Calculates correct per-lot loss and lot sizing across standard, mini, and micro contracts."""
        spec = make_test_spec(contract_size=contract_size)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,  # Budget = $500
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        # loss_per_unit = 5.00 + 0.15 = 5.15 USD/oz
        expected_loss_per_lot = 5.15 * contract_size
        assert out.loss_per_lot_account == pytest.approx(expected_loss_per_lot, rel=1e-5)
        # Raw lots = 500 / loss_per_lot
        expected_raw_lots = 500.0 / expected_loss_per_lot
        assert out.raw_lots == pytest.approx(expected_raw_lots, rel=1e-4)

    def test_account_currency_equals_profit_currency_no_conversion_needed(self):
        """When account currency equals profit currency (USD == USD), conversion rate is exactly 1.0."""
        spec = make_test_spec(profit_currency="USD")
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.metadata["profit_to_account_rate"] == 1.0

    def test_profit_currency_differs_from_account_currency_with_valid_conversion(self):
        """
        Profit in USD, Account in EUR.
        Conversion rate = 0.92 EUR per USD.
        Loss per lot in USD = 5.15 * 100 = 515.0 USD.
        Loss per lot in EUR = 515.0 * 0.92 = 473.80 EUR.
        """
        spec = make_test_spec(profit_currency="USD", margin_currency="USD")
        conv = make_test_conversion(from_currency="USD", to_currency="EUR", rate=0.92, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,  # EUR
            account_currency="EUR",
            requested_risk_fraction=0.01,  # 100 EUR budget
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            conversions=[conv],
        )
        assert out.is_accepted is True
        assert out.loss_per_lot_account == pytest.approx(473.80, rel=1e-4)
        # raw lots = 100 / 473.80 = 0.211059 -> rounded = 0.21
        assert out.final_lots == 0.21
        assert out.actual_stop_loss_account == pytest.approx(0.21 * 473.80, rel=1e-4)
        assert out.actual_stop_loss_account <= out.risk_budget_account

    def test_missing_currency_conversion_fails_closed(self):
        """Foreign account currency without conversion rate fails closed with CURRENCY_CONVERSION_UNAVAILABLE."""
        spec = make_test_spec(profit_currency="USD")
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="GBP",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            conversions=None,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value in out.rejection_reasons

    def test_stale_currency_conversion_fails_closed(self):
        """Conversion rate older than max staleness (3600s) fails closed with CURRENCY_CONVERSION_STALE."""
        spec = make_test_spec(profit_currency="USD")
        stale_conv = make_test_conversion(
            from_currency="USD", to_currency="EUR", rate=0.92, decision_at=self.decision_at,
            available_offset_seconds=4000.0,  # > 3600s
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            conversions=[stale_conv],
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_STALE.value in out.rejection_reasons

    def test_future_non_causal_currency_conversion_fails_closed(self):
        """Conversion rate available in the future fails closed with CURRENCY_CONVERSION_NON_CAUSAL."""
        spec = make_test_spec(profit_currency="USD")
        future_conv = CurrencyConversionRate(
            from_currency="USD",
            to_currency="EUR",
            rate=0.92,
            quote_convention="TO_PER_FROM",
            observed_at=self.decision_at - timedelta(seconds=10),
            available_at=self.decision_at + timedelta(seconds=10),  # Future availability!
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            conversions=[future_conv],
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_NON_CAUSAL.value in out.rejection_reasons

    @pytest.mark.parametrize("bad_rate", [0.0, -0.92, float("nan"), float("inf")])
    def test_invalid_conversion_rate_fails_closed(self, bad_rate):
        """Zero, negative, or non-finite conversion rate fails closed with CURRENCY_CONVERSION_UNAVAILABLE."""
        spec = make_test_spec(profit_currency="USD")
        conv = make_test_conversion(from_currency="USD", to_currency="EUR", rate=bad_rate, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            conversions=[conv],
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value in out.rejection_reasons

    @pytest.mark.parametrize("bad_contract", [0.0, -100.0, float("nan")])
    def test_invalid_contract_size_fails_closed(self, bad_contract):
        """Non-positive or non-finite contract size fails closed with INVALID_CONTRACT_SIZE."""
        spec = make_test_spec(contract_size=bad_contract)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_CONTRACT_SIZE.value in out.rejection_reasons


# ===========================================================================
# 3. VOLUME STEP ROUNDING & LATTICE BOUNDARY TESTS
# ===========================================================================

class TestVolumeCalculationsAndRounding:
    """Tests volume lattice discretization, downward floor rounding, and bounds."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()  # Loss per lot = $515.00
        self.available_margin = 100000.0

    def test_exact_volume_step_downward_rounding(self):
        """
        Risk budget = $600.00.
        Loss per lot = $515.00.
        Raw lots = 600 / 515 = 1.165048...
        Volume step = 0.01.
        Must round strictly DOWN to 1.16 lots (never 1.17!).
        """
        spec = make_test_spec(volume_step=0.01)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=60000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,  # Budget = $600
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 1.16
        assert out.actual_stop_loss_account == pytest.approx(1.16 * 515.00, rel=1e-5)
        assert out.actual_stop_loss_account <= 600.00

    def test_coarse_volume_step_rounding(self):
        """Volume step = 0.10: raw 1.165 rounds DOWN to 1.10 lots."""
        spec = make_test_spec(volume_step=0.10, volume_min=0.10)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=60000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 1.10
        assert out.actual_stop_loss_account <= 600.00

    def test_raw_volume_below_minimum_fails_closed(self):
        """
        Account equity = $1000.
        Risk fraction = 0.01 -> Budget = $10.00.
        Loss per min lot (0.01) = 0.01 * 515.0 = $5.15.
        Wait, if loss is $5.15, $10.00 budget permits 0.01!
        Let's set stop risk = $15.00/oz -> loss per 0.01 lot = $15.15.
        Budget ($10.00) < Min loss ($15.15) -> Raw lots = 0.0066 < 0.01.
        Must fail closed with RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME.
        Never rounds up to 0.01!
        """
        barrier_wide = make_test_barrier(trade_stop_risk_price=15.00, round_turn_friction_usd=0.15)
        spec = make_test_spec(volume_min=0.01)
        out = self.sizer.calculate_size(
            barrier=barrier_wide,
            account_equity=1000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,  # Budget = $10.00
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME.value in out.rejection_reasons
        assert out.final_lots == 0.0

    def test_maximum_volume_capping(self):
        """
        Huge equity ($10,000,000) with 1% risk = $100,000 budget.
        Raw lots = 100000 / 515 = 194.17 lots.
        Max allowed volume = 50.0 lots.
        Volume must be capped downward at exactly 50.0 lots.
        """
        spec = make_test_spec(volume_max=50.0)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin * 10,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 50.0
        assert out.actual_stop_loss_account == 50.0 * 515.00

    @pytest.mark.parametrize(
        "min_v,max_v,step_v",
        [
            (-0.01, 50.0, 0.01),
            (0.01, 0.005, 0.01),
            (0.01, 50.0, 0.0),
            (0.01, 50.0, -0.01),
        ],
    )
    def test_inconsistent_volume_lattice_fails_closed(self, min_v, max_v, step_v):
        """Inconsistent volume lattice definitions fail closed with INVALID_VOLUME_CONSTRAINTS."""
        spec = make_test_spec(volume_min=min_v, volume_max=max_v, volume_step=step_v)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_VOLUME_CONSTRAINTS.value in out.rejection_reasons

    def test_effective_units_represented(self):
        """Effective units matches final_lots * contract_size."""
        spec = make_test_spec(contract_size=100.0)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,  # 100 USD budget -> 0.19 lots
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.19
        assert out.effective_units == 19.0  # 19 troy ounces


# ===========================================================================
# 4. MARGIN CALCULATION & MARGIN CEILING TESTS
# ===========================================================================

class TestMarginBudgetingAndHeadroom:
    """Tests margin requirement calculations, headroom checks, and allocation limits."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier(entry_reference_price=2350.00)
        self.spec = make_test_spec(contract_size=100.0, margin_initial=0.05)  # 5% margin rate
        # Margin per lot = 100 * 2350.00 * 0.05 = $11,750.00

    def test_margin_requirement_accuracy(self):
        """
        Entry price = 2350.00.
        Contract size = 100.
        Margin initial = 0.05 (5%).
        Margin per 1.0 lot = 100 * 2350.00 * 0.05 = $11,750.00.
        For 0.10 lot, required margin = $1,175.00.
        """
        # Set budget to yield exactly 0.10 lot
        # loss_per_lot = 515.0 -> for 0.10 lot, need budget ~ $51.50 -> equity = $5,150 at 1%
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=5150.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.10
        assert out.required_margin_account == pytest.approx(1175.00, rel=1e-4)
        assert out.margin_utilization == pytest.approx(1175.00 / 5150.0, rel=1e-4)
        assert out.remaining_margin_headroom == pytest.approx(50000.0 - 1175.00, rel=1e-4)

    def test_insufficient_available_margin_for_minimum_lot_fails_closed(self):
        """If available margin cannot support even 0.01 min lot ($117.50), fails closed."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=50.0,  # $50 < $117.50 min margin
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value in out.rejection_reasons
        assert out.final_lots == 0.0

    def test_margin_allocation_ceiling_exceeded_fails_closed(self):
        """
        If required margin for min volume exceeds configured max allocation ceiling (e.g. 5% equity),
        fails closed with MARGIN_ALLOCATION_LIMIT_EXCEEDED.
        """
        # Account equity = $2000. Margin ceiling 5% = $100.
        # Min lot (0.01) margin is $117.50 > $100.
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=2000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=2000.0,
            decision_at=self.decision_at,
            max_margin_allocation_fraction_override=0.05,  # 5% ceiling
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value in out.rejection_reasons

    def test_volume_reduced_by_margin_constraint(self):
        """
        Risk budget permits 1.0 lot ($515 risk on $100k equity at 0.515% risk = $515 budget).
        Available margin is only $5,000.
        Margin per lot = $11,750.
        Max lots from margin = 5000 / 11750 = 0.4255 -> rounds down to 0.42 lots.
        Final volume must be reduced to 0.42 lots to respect margin constraint!
        """
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.00515,  # Budget = $515.00 -> 1.0 lot risk
            spec=self.spec,
            available_margin=5000.0,  # Limits to ~0.42 lots
            decision_at=self.decision_at,
            max_margin_allocation_fraction_override=0.50,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.42
        assert out.required_margin_account <= 5000.0
        assert out.actual_stop_loss_account <= 515.00


# ===========================================================================
# 5. INDEPENDENT RISK & MARGIN CONSTRAINTS (INTERSECTION TESTS)
# ===========================================================================

class TestIndependentRiskAndMarginConstraints:
    """Verifies that risk and margin are independent constraints and excess margin never enlarges lots."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.spec = make_test_spec()

    def test_excess_margin_never_enlarges_position_beyond_risk_budget(self):
        """
        Even with $1,000,000 in free margin, volume is strictly capped by the risk budget.
        Equity = $10,000, 1% risk = $100 budget -> max 0.19 lots.
        """
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=1000000.0,  # Massive available margin
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.19
        assert out.actual_stop_loss_account <= 100.0

    def test_tight_risk_budget_binds_when_margin_is_ample(self):
        """Risk budget binds when margin is ample."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.002,  # $20 budget -> 0.03 lots
            spec=self.spec,
            available_margin=10000.0,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.03
        assert out.actual_stop_loss_account <= 20.0


# ===========================================================================
# 6. FAIL-CLOSED AUDIT TESTS
# ===========================================================================

class TestFailClosedAudits:
    """Comprehensive fail-closed matrix ensuring every flawed input is rejected with typed reasons."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.spec = make_test_spec()
        self.available_margin = 50000.0

    def test_unaccepted_barrier_fails_closed(self):
        """Barrier with is_accepted=False fails closed with BARRIER_NOT_ACCEPTED."""
        bad_barrier = make_test_barrier(is_accepted=False)
        out = self.sizer.calculate_size(
            barrier=bad_barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.BARRIER_NOT_ACCEPTED.value in out.rejection_reasons

    def test_missing_barrier_fingerprint_fails_closed(self):
        """Barrier with empty config_fingerprint fails closed with INVALID_BARRIER_OUTPUT."""
        bad_barrier = make_test_barrier(config_fingerprint="")
        out = self.sizer.calculate_size(
            barrier=bad_barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value in out.rejection_reasons

    @pytest.mark.parametrize("bad_risk_price", [0.0, -5.0, float("nan")])
    def test_non_positive_stop_risk_price_fails_closed(self, bad_risk_price):
        """Non-positive or NaN trade_stop_risk_price fails closed with INVALID_BARRIER_OUTPUT."""
        bad_barrier = make_test_barrier(trade_stop_risk_price=bad_risk_price)
        out = self.sizer.calculate_size(
            barrier=bad_barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value in out.rejection_reasons

    @pytest.mark.parametrize("bad_regime", [VolatilityState.EXTREME, VolatilityState.UNKNOWN])
    def test_extreme_or_unknown_regime_fails_closed(self, bad_regime):
        """EXTREME or UNKNOWN volatility regime fails closed with BARRIER_NOT_ACCEPTED."""
        bad_barrier = make_test_barrier(volatility_regime=bad_regime)
        out = self.sizer.calculate_size(
            barrier=bad_barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.BARRIER_NOT_ACCEPTED.value in out.rejection_reasons

    def test_timezone_naive_decision_timestamp_fails_closed(self):
        """Timezone-naive decision timestamp fails closed with INVALID_INPUT_TIMESTAMP."""
        naive_ts = datetime(2025, 6, 1, 11, 5)  # No tzinfo
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=naive_ts,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value in out.rejection_reasons

    def test_empty_account_currency_fails_closed(self):
        """Empty or whitespace account currency fails closed with INVALID_ACCOUNT_CURRENCY."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_ACCOUNT_CURRENCY.value in out.rejection_reasons

    def test_negative_cost_override_fails_closed(self):
        """Negative transaction cost override fails closed with COST_INPUT_INVALID."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            round_turn_cost_override=-0.15,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.COST_INPUT_INVALID.value in out.rejection_reasons

    def test_none_spec_fails_closed(self):
        """None instrument specification fails closed with INVALID_INSTRUMENT_SPECIFICATION."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=None,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_INSTRUMENT_SPECIFICATION.value in out.rejection_reasons

    def test_multiple_simultaneous_flaws_collected_without_masking(self):
        """Multiple independent flaws coexist in rejection_reasons without masking."""
        bad_barrier = make_test_barrier(is_accepted=False)
        out = self.sizer.calculate_size(
            barrier=bad_barrier,
            account_equity=-1000.0,  # Invalid equity
            account_currency="",      # Invalid currency
            requested_risk_fraction=0.05,  # Exceeds limit
            spec=None,               # Invalid spec
            available_margin=-500.0, # Insufficient margin
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        reasons = out.rejection_reasons
        assert PositionSizerRejectionReason.BARRIER_NOT_ACCEPTED.value in reasons
        assert PositionSizerRejectionReason.INVALID_ACCOUNT_EQUITY.value in reasons
        assert PositionSizerRejectionReason.INVALID_ACCOUNT_CURRENCY.value in reasons
        assert PositionSizerRejectionReason.RISK_FRACTION_EXCEEDS_LIMIT.value in reasons
        assert PositionSizerRejectionReason.INVALID_INSTRUMENT_SPECIFICATION.value in reasons
        assert PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value in reasons
        assert len(reasons) >= 5
