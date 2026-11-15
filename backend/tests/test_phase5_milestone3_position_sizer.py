"""
Phase 5 Milestone 3 & 3.1 Synthetic Unit Tests.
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
from backend.app.quant.models.instrument_spec import (
    BrokerInstrumentSpecification,
    VolumeLatticeConvention,
)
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
    volume_step_lattice: Optional[str] = "ZERO_ORIGIN",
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
        volume_step_lattice=volume_step_lattice,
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
        assert out.configured_maximum_risk_fraction == 0.01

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
        assert out.configured_maximum_risk_fraction == 0.01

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
        assert out.configured_maximum_risk_fraction == 0.01
        assert out.final_lots == 0.0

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
        assert out.configured_maximum_risk_fraction == 0.01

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
        assert out.configured_maximum_risk_fraction == 0.01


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
        expected_loss_per_lot = 5.15 * contract_size
        assert out.loss_per_lot_account == pytest.approx(expected_loss_per_lot, rel=1e-5)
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
# 3. VOLUME LATTICE REMEDIATION TESTS (ZERO_ORIGIN & MIN_ORIGIN)
# ===========================================================================

class TestVolumeLatticeRemediation:
    """Comprehensive tests for ZERO_ORIGIN and MIN_ORIGIN volume lattice quantization."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier(trade_stop_risk_price=5.00, round_turn_friction_usd=0.15)
        # loss_per_lot_usd = (5.00 + 0.15) * 100 = $515.00
        self.available_margin = 100000.0

    def test_mandatory_synthetic_zero_origin_lattice(self):
        """
        Mandatory synthetic example for ZERO_ORIGIN:
        volume_min = 0.03, volume_step = 0.02, volume_max = 0.15.
        Legal sequence: 0.04, 0.06, 0.08, 0.10, 0.12, 0.14.
        """
        spec = make_test_spec(
            volume_min=0.03,
            volume_max=0.15,
            volume_step=0.02,
            volume_step_lattice="ZERO_ORIGIN",
        )

        # 1. Raw volume below first legal volume (0.04)
        # Equity = $1900, 1% risk -> Budget = $19.00 -> raw = 19 / 515 = 0.03689 < 0.04
        out_below = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=1900.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_below.is_accepted is False
        assert PositionSizerRejectionReason.RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME.value in out_below.rejection_reasons
        assert out_below.final_lots == 0.0

        # 2. Raw volume = 0.045 -> selects 0.04
        # Budget = $23.175 (equity $2317.50 at 1%) -> raw lots = 0.045
        out_04 = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=2317.50,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_04.is_accepted is True
        assert out_04.final_lots == 0.04

        # 3. Raw volume = 0.075 -> selects 0.06
        out_06 = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=3862.50,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_06.is_accepted is True
        assert out_06.final_lots == 0.06

        # 4. Maximum volume capping: raw lots = 0.20 -> clamped to 0.14 (NEVER unaligned 0.15!)
        out_max = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_max.is_accepted is True
        assert out_max.final_lots == 0.14  # Strictly 0.14, never unaligned 0.15!
        assert out_max.metadata["last_legal_volume"] == 0.14

    def test_mandatory_synthetic_min_origin_lattice(self):
        """
        Mandatory synthetic example for MIN_ORIGIN:
        volume_min = 0.03, volume_step = 0.02, volume_max = 0.15.
        Legal sequence: 0.03, 0.05, 0.07, 0.09, 0.11, 0.13, 0.15.
        """
        spec = make_test_spec(
            volume_min=0.03,
            volume_max=0.15,
            volume_step=0.02,
            volume_step_lattice="MIN_ORIGIN",
        )

        # 1. Raw volume below first legal volume (0.03)
        # Budget = $14.00 (equity $1400 at 1%) -> raw lots = 14 / 515 = 0.02718 < 0.03
        out_below = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=1400.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_below.is_accepted is False
        assert PositionSizerRejectionReason.RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME.value in out_below.rejection_reasons

        # 2. Raw volume = 0.0388 (Budget = $20 on $2000 equity) -> selects 0.03 on MIN_ORIGIN!
        out_03 = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=2000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_03.is_accepted is True
        assert out_03.final_lots == 0.03
        assert out_03.actual_stop_loss_account == pytest.approx(0.03 * 515.0, rel=1e-5)
        assert out_03.actual_stop_loss_account <= 20.0

        # 3. Raw volume = 0.058 -> selects 0.05
        out_05 = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=3000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_05.is_accepted is True
        assert out_05.final_lots == 0.05

        # 4. Maximum volume capping: raw lots = 0.20 -> clamped to exactly 0.15 (which is legal on MIN_ORIGIN!)
        out_max = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_max.is_accepted is True
        assert out_max.final_lots == 0.15

    def test_min_origin_unaligned_max_volume(self):
        """
        MIN_ORIGIN with unaligned volume_max:
        volume_min = 0.03, volume_step = 0.02, volume_max = 0.14.
        Legal sequence: 0.03, 0.05, 0.07, 0.09, 0.11, 0.13. (0.14 is NOT in sequence!)
        Raw lots = 0.20 must clamp to 0.13, NEVER 0.14.
        """
        spec = make_test_spec(
            volume_min=0.03,
            volume_max=0.14,
            volume_step=0.02,
            volume_step_lattice="MIN_ORIGIN",
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.13
        assert out.metadata["last_legal_volume"] == 0.13

    def test_missing_or_unknown_volume_lattice_fails_closed(self):
        """Missing or unrecognized volume lattice convention fails closed with INVALID_VOLUME_LATTICE."""
        spec_none = make_test_spec(volume_step_lattice=None)
        out_none = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec_none,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_none.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_VOLUME_LATTICE.value in out_none.rejection_reasons

        spec_bad = make_test_spec(volume_step_lattice="INVALID_CONVENTION")
        out_bad = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec_bad,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_bad.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_VOLUME_LATTICE.value in out_bad.rejection_reasons

    def test_lattice_with_no_legal_volumes_fails_closed(self):
        """If volume_min and volume_step cannot produce any legal volume <= volume_max, fails closed."""
        spec_impossible = make_test_spec(
            volume_min=0.15,
            volume_max=0.15,
            volume_step=0.04,
            volume_step_lattice="ZERO_ORIGIN",  # ceil(0.15 / 0.04) * 0.04 = 0.16 > 0.15
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=50000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec_impossible,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_VOLUME_CONSTRAINTS.value in out.rejection_reasons

    def test_lattice_override_parameter(self):
        """Can override specification lattice using volume_lattice_override parameter."""
        spec = make_test_spec(
            volume_min=0.03,
            volume_max=0.15,
            volume_step=0.02,
            volume_step_lattice="ZERO_ORIGIN",
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=2000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
            volume_lattice_override=VolumeLatticeConvention.MIN_ORIGIN,
        )
        assert out.is_accepted is True
        assert out.final_lots == 0.03
        assert out.metadata["volume_lattice_convention"] == "MIN_ORIGIN"


# ===========================================================================
# 4. MARGIN CURRENCY REMEDIATION TESTS (ALL 4 COMBINATIONS)
# ===========================================================================

class TestMarginCurrencyRemediation:
    """Verifies two-leg dimensionally sound margin calculation across all 4 currency combinations."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier(entry_reference_price=2350.00)
        # Contract size = 100, margin_initial = 0.05
        # Notional profit = 100 * 2350 = $235,000 USD
        # Margin amount profit = 235,000 * 0.05 = $11,750 USD per standard lot

    def test_combination_1_profit_usd_margin_usd_account_usd(self):
        """Combination 1: Profit USD, Margin USD, Account USD (Double identity)."""
        spec = make_test_spec(profit_currency="USD", margin_currency="USD")
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
        )
        assert out.is_accepted is True
        assert out.metadata["profit_to_margin_rate"] == 1.0
        assert out.metadata["margin_to_account_rate"] == 1.0
        assert out.metadata["margin_per_lot_account"] == 11750.0

    def test_combination_2_profit_usd_margin_usd_account_eur(self):
        """Combination 2: Profit USD, Margin USD, Account EUR (Identity leg 1, converted leg 2)."""
        spec = make_test_spec(profit_currency="USD", margin_currency="USD")
        conv = make_test_conversion(from_currency="USD", to_currency="EUR", rate=0.92, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv],
        )
        assert out.is_accepted is True
        assert out.metadata["profit_to_margin_rate"] == 1.0
        assert out.metadata["margin_to_account_rate"] == 0.92
        # Margin per lot in EUR = 11750.0 * 1.0 * 0.92 = 10810.0 EUR
        assert out.metadata["margin_per_lot_account"] == pytest.approx(10810.0, rel=1e-5)

    def test_combination_3_profit_usd_margin_eur_account_eur(self):
        """Combination 3: Profit USD, Margin EUR, Account EUR (Converted leg 1, identity leg 2)."""
        spec = make_test_spec(profit_currency="USD", margin_currency="EUR")
        conv = make_test_conversion(from_currency="USD", to_currency="EUR", rate=0.92, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv],
        )
        assert out.is_accepted is True
        assert out.metadata["profit_to_margin_rate"] == 0.92
        assert out.metadata["margin_to_account_rate"] == 1.0
        # Margin amount in EUR = 11750.0 * 0.92 = 10810.0 EUR
        # Margin in Account (EUR) = 10810.0 * 1.0 = 10810.0 EUR
        assert out.metadata["margin_amount_margin"] == pytest.approx(10810.0, rel=1e-5)
        assert out.metadata["margin_per_lot_account"] == pytest.approx(10810.0, rel=1e-5)

    def test_combination_4_profit_usd_margin_eur_account_usd(self):
        """Combination 4: Profit USD, Margin EUR, Account USD (Two independent conversion legs)."""
        spec = make_test_spec(profit_currency="USD", margin_currency="EUR")
        conv_usd_eur = make_test_conversion(
            from_currency="USD", to_currency="EUR", rate=0.92, decision_at=self.decision_at,
        )
        conv_eur_usd = make_test_conversion(
            from_currency="EUR", to_currency="USD", rate=1.0869565, decision_at=self.decision_at,
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv_usd_eur, conv_eur_usd],
        )
        assert out.is_accepted is True
        assert out.metadata["profit_to_margin_rate"] == 0.92
        assert out.metadata["margin_to_account_rate"] == pytest.approx(1.0869565, rel=1e-5)
        # Margin profit (USD) = 11750.0
        # Margin EUR = 11750.0 * 0.92 = 10810.0 EUR
        # Margin account (USD) = 10810.0 * 1.0869565 = ~11750.0 USD
        assert out.metadata["margin_per_lot_account"] == pytest.approx(11750.0, rel=1e-4)

    def test_combination_4_missing_second_leg_fails_closed(self):
        """Combination 4 with missing EUR->USD conversion leg fails closed."""
        spec = make_test_spec(profit_currency="USD", margin_currency="EUR")
        conv_usd_eur = make_test_conversion(from_currency="USD", to_currency="EUR", rate=0.92, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv_usd_eur],  # Missing EUR->USD!
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value in out.rejection_reasons

    def test_combination_4_missing_first_leg_fails_closed(self):
        """Combination 4 with missing USD->EUR conversion leg fails closed."""
        spec = make_test_spec(profit_currency="USD", margin_currency="EUR")
        conv_eur_usd = make_test_conversion(from_currency="EUR", to_currency="USD", rate=1.0869565, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv_eur_usd],  # Missing USD->EUR!
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value in out.rejection_reasons

    def test_wrong_currency_direction_fails_closed(self):
        """Supplying inverted pair (EUR->USD instead of USD->EUR) fails closed."""
        spec = make_test_spec(profit_currency="USD", margin_currency="EUR")
        conv_inverted = make_test_conversion(from_currency="EUR", to_currency="USD", rate=1.0869565, decision_at=self.decision_at)
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=100000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv_inverted],
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value in out.rejection_reasons


# ===========================================================================
# 5. TIMESTAMP AWARENESS & CAUSALITY TESTS
# ===========================================================================

class TestTimestampAwarenessAndCausality:
    """Verifies that naive timestamps fail closed without unhandled TypeError exceptions."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.spec = make_test_spec(profit_currency="USD", margin_currency="USD")

    def test_naive_observed_timestamp_fails_closed_without_type_error(self):
        """Naive conv.observed_at fails closed with INVALID_INPUT_TIMESTAMP without raising TypeError."""
        naive_conv = CurrencyConversionRate(
            from_currency="USD",
            to_currency="EUR",
            rate=0.92,
            quote_convention="TO_PER_FROM",
            observed_at=datetime(2025, 6, 1, 11, 4),  # NAIVE!
            available_at=datetime(2025, 6, 1, 11, 4, 30, tzinfo=timezone.utc),
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[naive_conv],
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value in out.rejection_reasons

    def test_naive_available_timestamp_fails_closed_without_type_error(self):
        """Naive conv.available_at fails closed with INVALID_INPUT_TIMESTAMP without raising TypeError."""
        naive_conv = CurrencyConversionRate(
            from_currency="USD",
            to_currency="EUR",
            rate=0.92,
            quote_convention="TO_PER_FROM",
            observed_at=datetime(2025, 6, 1, 11, 4, tzinfo=timezone.utc),
            available_at=datetime(2025, 6, 1, 11, 4, 30),  # NAIVE!
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[naive_conv],
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value in out.rejection_reasons

    def test_naive_decision_timestamp_fails_closed(self):
        """Naive decision_at timestamp fails closed with INVALID_INPUT_TIMESTAMP."""
        naive_decision = datetime(2025, 6, 1, 11, 5)  # NAIVE!
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=50000.0,
            decision_at=naive_decision,
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value in out.rejection_reasons

    def test_non_utc_offset_normalized_safely(self):
        """Aware datetimes with non-UTC offset (e.g. UTC+2) are normalized to UTC safely."""
        utc_plus_2 = timezone(timedelta(hours=2))
        conv_plus_2 = CurrencyConversionRate(
            from_currency="USD",
            to_currency="EUR",
            rate=0.92,
            quote_convention="TO_PER_FROM",
            observed_at=datetime(2025, 6, 1, 13, 4, tzinfo=utc_plus_2),  # 11:04 UTC
            available_at=datetime(2025, 6, 1, 13, 4, 30, tzinfo=utc_plus_2),  # 11:04:30 UTC
        )
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="EUR",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=50000.0,
            decision_at=self.decision_at,
            conversions=[conv_plus_2],
        )
        assert out.is_accepted is True
        assert out.metadata["profit_to_account_rate"] == 0.92


# ===========================================================================
# 6. OUTPUT COMPLETENESS & REJECTION TAXONOMY TESTS
# ===========================================================================

class TestOutputCompletenessAndRejections:
    """Verifies output model fields, configured ceiling exposure, and fail-closed invariants."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.spec = make_test_spec()
        self.available_margin = 50000.0

    def test_configured_maximum_risk_fraction_exposed_on_output(self):
        """PositionSizingOutput exposes configured_maximum_risk_fraction on accepted and rejected runs."""
        # Accepted run
        out_ok = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.005,
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_ok.is_accepted is True
        assert out_ok.requested_risk_fraction == 0.005
        assert out_ok.configured_maximum_risk_fraction == 0.01
        assert out_ok.effective_risk_fraction == 0.005

        # Rejected run
        out_bad = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.02,  # Breaches 1%
            spec=self.spec,
            available_margin=self.available_margin,
            decision_at=self.decision_at,
        )
        assert out_bad.is_accepted is False
        assert out_bad.requested_risk_fraction == 0.02
        assert out_bad.configured_maximum_risk_fraction == 0.01
        assert out_bad.effective_risk_fraction == 0.0
        assert out_bad.final_lots == 0.0
        assert out_bad.actual_stop_loss_account == 0.0
        assert out_bad.required_margin_account == 0.0

    def test_all_21_rejection_reasons_exist_in_enum(self):
        """All expected rejection reasons exist in PositionSizerRejectionReason."""
        expected_reasons = {
            "INVALID_BARRIER_OUTPUT",
            "BARRIER_NOT_ACCEPTED",
            "INVALID_ACCOUNT_EQUITY",
            "INVALID_ACCOUNT_CURRENCY",
            "INVALID_RISK_FRACTION",
            "RISK_FRACTION_EXCEEDS_LIMIT",
            "INVALID_INSTRUMENT_SPECIFICATION",
            "INVALID_CONTRACT_SIZE",
            "INVALID_TICK_VALUE",
            "INVALID_VOLUME_CONSTRAINTS",
            "INVALID_VOLUME_LATTICE",
            "RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME",
            "CURRENCY_CONVERSION_UNAVAILABLE",
            "CURRENCY_CONVERSION_STALE",
            "CURRENCY_CONVERSION_NON_CAUSAL",
            "COST_INPUT_INVALID",
            "MARGIN_REQUIREMENT_UNAVAILABLE",
            "INSUFFICIENT_AVAILABLE_MARGIN",
            "MARGIN_ALLOCATION_LIMIT_EXCEEDED",
            "POST_ROUNDING_RISK_EXCEEDED",
            "INVALID_INPUT_TIMESTAMP",
        }
        enum_names = {r.name for r in PositionSizerRejectionReason}
        assert expected_reasons.issubset(enum_names)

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
        assert out.final_lots == 0.0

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
            account_equity=-1000.0,
            account_currency="",
            requested_risk_fraction=0.05,
            spec=None,
            available_margin=-500.0,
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


# ===========================================================================
# 7. MARGIN BUDGETING & HEADROOM TESTS
# ===========================================================================

class TestMarginBudgetingAndHeadroom:
    """Tests margin requirement accuracy, margin ceilings, and volume reduction."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier(entry_reference_price=2350.00)
        self.spec = make_test_spec(contract_size=100.0, margin_initial=0.05)
        # Margin per lot = 100 * 2350.00 * 0.05 = $11,750.00

    def test_margin_requirement_accuracy(self):
        """For 0.10 lot, required margin = $1,175.00."""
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
        """If required margin for min volume exceeds configured max allocation ceiling, fails closed."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=2000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=2000.0,
            decision_at=self.decision_at,
            max_margin_allocation_fraction_override=0.05,  # 5% ceiling = $100 < $117.50
        )
        assert out.is_accepted is False
        assert PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value in out.rejection_reasons

    def test_volume_reduced_by_margin_constraint(self):
        """Risk budget permits 1.0 lot, but available margin ($5,000) limits volume to 0.42 lots."""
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
# 8. INDEPENDENT RISK & MARGIN CONSTRAINTS (INTERSECTION TESTS)
# ===========================================================================

class TestIndependentRiskAndMarginConstraints:
    """Verifies that risk and margin are independent constraints and excess margin never enlarges lots."""

    def setup_method(self):
        self.sizer = PositionSizer()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.barrier = make_test_barrier()
        self.spec = make_test_spec()

    def test_excess_margin_never_enlarges_position_beyond_risk_budget(self):
        """Even with $1,000,000 in free margin, volume is strictly capped by the risk budget."""
        out = self.sizer.calculate_size(
            barrier=self.barrier,
            account_equity=10000.0,
            account_currency="USD",
            requested_risk_fraction=0.01,
            spec=self.spec,
            available_margin=1000000.0,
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
