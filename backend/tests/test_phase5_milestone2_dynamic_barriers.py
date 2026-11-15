"""
Phase 5 Milestone 2 Synthetic Unit Tests.
Dynamic ATR Triple-Barrier Adaptation & Regime-Conditioned Barrier Profiles.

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
from backend.app.quant.signals.dynamic_barriers import (
    DynamicBarrierCalculator,
    DynamicBarrierConfig,
    DynamicBarrierOutput,
    ExecutableQuote,
    PivotType,
    QuoteSide,
    RegimeBarrierProfile,
    StructuralPivot,
)
from backend.app.quant.signals.regime_evaluator import (
    MarketQuality,
    RegimeEvaluationResult,
    RegimeHysteresisState,
    TrendState,
    VolatilityState,
)


# ---------------------------------------------------------------------------
# Synthetic Test Fixture Helpers
# ---------------------------------------------------------------------------

def make_test_spec(
    symbol: str = "XAUUSD",
    digits: int = 2,
    point: float = 0.01,
    tick_size: float = 0.01,
    stops_level: int = 100,  # 100 points = 1.00 USD/oz
) -> BrokerInstrumentSpecification:
    """Creates a deterministic synthetic broker instrument specification."""
    return BrokerInstrumentSpecification(
        symbol=symbol,
        broker_name="SyntheticBroker",
        server="SyntheticServer",
        retrieval_timestamp=datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc),
        digits=digits,
        point=point,
        tick_size=tick_size,
        tick_value=1.0,
        contract_size=100.0,
        volume_min=0.01,
        volume_max=50.0,
        volume_step=0.01,
        stops_level=stops_level,
        margin_initial=0.05,
        margin_maintenance=0.05,
        margin_currency="USD",
        profit_currency="USD",
        swap_long=-5.0,
        swap_short=2.0,
        swap_mode=1,
        swap_rollover3days=3,
        trade_mode=2,
        is_trading_allowed=True,
    )


def make_test_quote(
    timestamp: datetime = datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc),
    bid: float = 2350.00,
    ask: float = 2350.25,
    atr_14: float = 3.00,
) -> ExecutableQuote:
    """Creates a deterministic synthetic executable quote."""
    return ExecutableQuote(
        timestamp=timestamp,
        bid=bid,
        ask=ask,
        atr_14=atr_14,
    )


def make_test_regime(
    trend: TrendState = TrendState.BULLISH,
    volatility: VolatilityState = VolatilityState.NORMAL,
    quality: frozenset[MarketQuality] = frozenset({MarketQuality.ACCEPTABLE}),
    is_tradeable: bool = True,
    is_valid: bool = True,
    timestamp: datetime = datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc),
) -> RegimeEvaluationResult:
    """Creates a deterministic synthetic regime evaluation result."""
    return RegimeEvaluationResult(
        timestamp=timestamp,
        trend=trend,
        volatility=volatility,
        quality=quality,
        volatility_ratio=1.0,
        rejection_reasons=[],
        next_hysteresis_state=RegimeHysteresisState(),
        is_valid=is_valid,
        is_tradeable=is_tradeable,
        config_version="v1.0.0",
    )


def make_test_pivot(
    pivot_type: PivotType = PivotType.SWING_LOW,
    price: float = 2344.00,
    pivot_at: datetime = datetime(2025, 6, 1, 10, 30, tzinfo=timezone.utc),
    confirmed_at: datetime = datetime(2025, 6, 1, 10, 45, tzinfo=timezone.utc),
    available_at: datetime = datetime(2025, 6, 1, 10, 45, 0, 100000, tzinfo=timezone.utc),
    quote_side: Optional[QuoteSide] = None,
    is_confirmed: bool = True,
) -> StructuralPivot:
    """Creates a causally confirmed point-in-time structural swing pivot."""
    if quote_side is None:
        quote_side = QuoteSide.BID if pivot_type == PivotType.SWING_LOW else QuoteSide.ASK
    return StructuralPivot(
        pivot_type=pivot_type,
        price=price,
        pivot_at=pivot_at,
        confirmed_at=confirmed_at,
        available_at=available_at,
        quote_side=quote_side,
        is_confirmed=is_confirmed,
    )


# ===========================================================================
# 1. PROFILE BEHAVIOR TESTS
# ===========================================================================

class TestProfileBehavior:
    """Tests for regime-conditioned barrier profiles."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.quote = make_test_quote(timestamp=datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc), atr_14=3.0)

    @pytest.mark.parametrize(
        "vol_regime,expected_stop_mult,expected_rr_mult,expected_duration_hours",
        [
            (VolatilityState.LOW, 1.2, 1.8, 4),
            (VolatilityState.NORMAL, 1.5, 1.7, 2),
            (VolatilityState.EXPANDING, 2.0, 1.5, 1),
        ],
    )
    def test_supported_volatility_profiles(self, vol_regime, expected_stop_mult, expected_rr_mult, expected_duration_hours):
        """Verify profile parameters applied for LOW, NORMAL, and EXPANDING volatility."""
        regime = make_test_regime(trend=TrendState.BULLISH, volatility=vol_regime)
        # Use swing low far enough that ATR stop dominates
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2348.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, regime, self.spec, pivot)

        assert out.is_accepted is True
        assert out.volatility_regime == vol_regime
        # ATR stop: 3.0 * expected_stop_mult
        expected_atr_stop_dist = 3.0 * expected_stop_mult
        assert out.stop_distance_pts == pytest.approx(expected_atr_stop_dist, abs=0.02)
        # Expiry duration
        assert out.vertical_barrier_at == self.decision_at + timedelta(hours=expected_duration_hours)

    def test_extreme_volatility_rejected(self):
        """EXTREME volatility regime fails closed with UNSUPPORTED_VOLATILITY_REGIME."""
        regime = make_test_regime(trend=TrendState.BULLISH, volatility=VolatilityState.EXTREME, is_tradeable=False)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2340.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, regime, self.spec, pivot)

        assert out.is_accepted is False
        assert "UNSUPPORTED_VOLATILITY_REGIME" in out.rejection_reasons
        assert "REGIME_NOT_TRADEABLE" in out.rejection_reasons

    def test_unknown_volatility_rejected(self):
        """UNKNOWN volatility regime fails closed with UNSUPPORTED_VOLATILITY_REGIME."""
        regime = make_test_regime(trend=TrendState.BULLISH, volatility=VolatilityState.UNKNOWN, is_tradeable=False)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2340.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, regime, self.spec, pivot)

        assert out.is_accepted is False
        assert "UNSUPPORTED_VOLATILITY_REGIME" in out.rejection_reasons

    def test_profile_parameter_overrides_and_versioning(self):
        """Custom profile configuration and version string are reflected in output."""
        custom_profile = RegimeBarrierProfile(
            regime=VolatilityState.NORMAL,
            atr_stop_multiplier=1.8,
            target_rr_multiplier=2.5,
            structural_buffer_pts=1.2,
            max_holding_duration=timedelta(minutes=90),
            version="v2.1.0-custom",
        )
        custom_config = DynamicBarrierConfig(
            version="v2.1.0-custom",
            profiles={VolatilityState.NORMAL: custom_profile},
        )
        calc = DynamicBarrierCalculator(custom_config)
        regime = make_test_regime(volatility=VolatilityState.NORMAL)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2348.0)

        out = calc.calculate_barriers("BUY", self.decision_at, self.quote, regime, self.spec, pivot)
        assert out.is_accepted is True
        assert out.profile_version == "v2.1.0-custom"
        assert out.vertical_barrier_at == self.decision_at + timedelta(minutes=90)


# ===========================================================================
# 2. QUOTE VALIDATION TESTS
# ===========================================================================

class TestQuoteValidation:
    """Tests for executable quote validation."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.regime = make_test_regime()
        self.pivot = make_test_pivot()

    def test_valid_bid_ask_quote(self):
        """Valid quote produces accepted output with correct spread in provenance."""
        quote = make_test_quote(bid=2350.00, ask=2350.25, atr_14=2.5)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is True
        assert out.entry_reference_price == 2350.25

    def test_crossed_quote_rejected(self):
        """Crossed quote (Ask < Bid) fails closed with INVALID_QUOTE."""
        quote = make_test_quote(bid=2350.50, ask=2350.00)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_QUOTE" in out.rejection_reasons

    @pytest.mark.parametrize("bid,ask", [(-2350.0, 2350.25), (0.0, 2350.25), (2350.0, -10.0), (2350.0, 0.0)])
    def test_negative_or_zero_price_rejected(self, bid, ask):
        """Negative or zero Bid/Ask prices fail closed with INVALID_QUOTE."""
        quote = make_test_quote(bid=bid, ask=ask)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_QUOTE" in out.rejection_reasons

    def test_zero_spread_quote_accepted(self):
        """Zero spread quote (Ask == Bid > 0) is valid executable pricing."""
        quote = make_test_quote(bid=2350.00, ask=2350.00)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is True

    @pytest.mark.parametrize(
        "bad_field,bad_val",
        [
            ("bid", float("nan")),
            ("bid", float("inf")),
            ("ask", float("nan")),
            ("ask", float("-inf")),
            ("atr_14", float("nan")),
            ("atr_14", 0.0),
            ("atr_14", -1.5),
        ],
    )
    def test_non_finite_and_invalid_atr_rejected(self, bad_field, bad_val):
        """NaN/Inf quote prices or non-positive ATR fail closed."""
        kwargs = {"bid": 2350.00, "ask": 2350.25, "atr_14": 2.5}
        kwargs[bad_field] = bad_val
        quote = make_test_quote(**kwargs)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        if bad_field == "atr_14":
            assert "INVALID_ATR" in out.rejection_reasons
        else:
            assert "INVALID_QUOTE" in out.rejection_reasons

    def test_stale_quote_rejected(self):
        """Quote older than max_quote_staleness_seconds (15 min) fails closed with STALE_QUOTE."""
        stale_time = self.decision_at - timedelta(minutes=20)
        quote = make_test_quote(timestamp=stale_time)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "STALE_QUOTE" in out.rejection_reasons

    def test_future_quote_rejected(self):
        """Quote timestamp ahead of decision_at fails closed with INVALID_QUOTE."""
        future_time = self.decision_at + timedelta(seconds=5)
        quote = make_test_quote(timestamp=future_time)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_QUOTE" in out.rejection_reasons

    def test_timezone_naive_quote_rejected(self):
        """Timezone-naive quote timestamp fails closed with INVALID_QUOTE."""
        naive_time = datetime(2025, 6, 1, 11, 0)  # No tzinfo
        quote = make_test_quote(timestamp=naive_time)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_QUOTE" in out.rejection_reasons


# ===========================================================================
# 3. STRUCTURAL PIVOT VALIDATION TESTS
# ===========================================================================

class TestStructuralPivotValidation:
    """Tests for structural swing pivot validation and temporal causality."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.quote = make_test_quote(timestamp=datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc))
        self.regime = make_test_regime()

    def test_confirmed_swing_low_for_buy(self):
        """Confirmed swing low for BUY succeeds."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2340.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot)
        assert out.is_accepted is True

    def test_confirmed_swing_high_for_sell(self):
        """Confirmed swing high for SELL succeeds."""
        regime_sell = make_test_regime(trend=TrendState.BEARISH)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2360.0)
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, regime_sell, self.spec, pivot)
        assert out.is_accepted is True

    def test_unconfirmed_pivot_rejected(self):
        """Unconfirmed pivot (is_confirmed=False) fails closed with STRUCTURE_NOT_CONFIRMED."""
        pivot = make_test_pivot(is_confirmed=False)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot)
        assert out.is_accepted is False
        assert "STRUCTURE_NOT_CONFIRMED" in out.rejection_reasons

    def test_confirmation_after_decision_rejected(self):
        """Pivot confirmed after decision_at fails closed with NON_CAUSAL_PIVOT."""
        pivot = make_test_pivot(
            confirmed_at=self.decision_at + timedelta(minutes=2),
            available_at=self.decision_at + timedelta(minutes=2, seconds=1),
        )
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot)
        assert out.is_accepted is False
        assert "NON_CAUSAL_PIVOT" in out.rejection_reasons

    def test_feature_availability_after_decision_rejected(self):
        """Pivot available after decision_at fails closed with NON_CAUSAL_PIVOT."""
        pivot = make_test_pivot(
            confirmed_at=self.decision_at - timedelta(minutes=1),
            available_at=self.decision_at + timedelta(seconds=10),
        )
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot)
        assert out.is_accepted is False
        assert "NON_CAUSAL_PIVOT" in out.rejection_reasons

    def test_future_pivot_timestamp_rejected(self):
        """Pivot bar occurring in the future relative to decision_at fails closed with NON_CAUSAL_PIVOT."""
        pivot = make_test_pivot(
            pivot_at=self.decision_at + timedelta(minutes=5),
            confirmed_at=self.decision_at + timedelta(minutes=10),
            available_at=self.decision_at + timedelta(minutes=10),
        )
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot)
        assert out.is_accepted is False
        assert "NON_CAUSAL_PIVOT" in out.rejection_reasons

    def test_stale_pivot_rejected(self):
        """Pivot older than 24 hours fails closed with STRUCTURE_STALE."""
        old_time = self.decision_at - timedelta(hours=25)
        pivot = make_test_pivot(
            pivot_at=old_time - timedelta(hours=1),
            confirmed_at=old_time,
            available_at=old_time + timedelta(seconds=1),
        )
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot)
        assert out.is_accepted is False
        assert "STRUCTURE_STALE" in out.rejection_reasons

    def test_incorrect_pivot_direction_rejected(self):
        """Using SWING_HIGH for BUY or SWING_LOW for SELL fails closed with STRUCTURE_DIRECTION_MISMATCH."""
        # SWING_HIGH for BUY
        bad_buy_pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2360.0)
        out_buy = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, bad_buy_pivot)
        assert out_buy.is_accepted is False
        assert "STRUCTURE_DIRECTION_MISMATCH" in out_buy.rejection_reasons

        # SWING_LOW for SELL
        regime_sell = make_test_regime(trend=TrendState.BEARISH)
        bad_sell_pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2340.0)
        out_sell = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, regime_sell, self.spec, bad_sell_pivot)
        assert out_sell.is_accepted is False
        assert "STRUCTURE_DIRECTION_MISMATCH" in out_sell.rejection_reasons

    def test_missing_pivot_rejected_by_default(self):
        """Missing pivot fails closed with STRUCTURE_UNAVAILABLE under default configuration."""
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot=None)
        assert out.is_accepted is False
        assert "STRUCTURE_UNAVAILABLE" in out.rejection_reasons

    def test_atr_only_fallback_when_explicitly_configured(self):
        """When allow_atr_only_fallback=True, missing pivot succeeds with pure ATR stop."""
        config = DynamicBarrierConfig(allow_atr_only_fallback=True)
        calc = DynamicBarrierCalculator(config)
        out = calc.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, pivot=None)
        assert out.is_accepted is True
        # NORMAL regime ATR stop: 3.0 * 1.5 = 4.5
        assert out.stop_distance_pts == pytest.approx(4.5, abs=0.02)


# ===========================================================================
# 4. BARRIER MATHEMATICS & TICK ROUNDING TESTS
# ===========================================================================

class TestBarrierMathematicsAndRounding:
    """Tests for barrier calculation math, structural anchoring, and decimal tick rounding."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec(digits=2, tick_size=0.01, stops_level=100)  # min stop = 1.00 USD
        self.quote = make_test_quote(bid=2350.00, ask=2350.25, atr_14=3.00)
        self.regime_buy = make_test_regime(trend=TrendState.BULLISH)
        self.regime_sell = make_test_regime(trend=TrendState.BEARISH)

    def test_long_barrier_placement_executable_side(self):
        """
        Long trade:
        Entry = Ask (2350.25).
        Stop level = Bid exit side.
        Target level = Bid exit side.
        """
        # NORMAL regime: ATR mult = 1.5 -> ATR stop dist = 4.5 -> raw ATR stop = 2350.25 - 4.5 = 2345.75
        # Structural swing low = 2346.0, buffer = 0.75 -> raw struct stop = 2345.25 (lower/wider than 2345.75)
        # Conservative choice selects min(2345.75, 2345.25) = 2345.25!
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2346.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot)

        assert out.is_accepted is True
        assert out.entry_reference_price == 2350.25
        assert out.stop_loss_price == 2345.25
        # Stop distance = 2350.25 - 2345.25 = 5.00
        assert out.stop_distance_pts == 5.00
        # Target: 5.00 * 1.7 (NORMAL target mult) = 8.50 -> 2350.25 + 8.50 = 2358.75
        assert out.take_profit_price == 2358.75
        assert out.target_distance_pts == 8.50
        assert out.gross_reward_to_risk == pytest.approx(1.7, rel=1e-3)

    def test_short_barrier_placement_executable_side(self):
        """
        Short trade:
        Entry = Bid (2350.00).
        Stop level = Ask exit side.
        Target level = Ask exit side.
        """
        # NORMAL regime: ATR stop dist = 4.5 -> raw ATR stop = 2350.00 + 4.5 = 2354.50
        # Structural swing high = 2354.0, buffer = 0.75 -> raw struct stop = 2354.75 (higher/wider than 2354.50)
        # Conservative choice selects max(2354.50, 2354.75) = 2354.75!
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2354.0)
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, self.regime_sell, self.spec, pivot)

        assert out.is_accepted is True
        assert out.entry_reference_price == 2350.00
        assert out.stop_loss_price == 2354.75
        # Stop distance = 2354.75 - 2350.00 = 4.75
        assert out.stop_distance_pts == 4.75
        # Target: 4.75 * 1.7 = 8.075 -> rounded DOWN to 8.07 or 8.08 (tick 0.01)
        # Target price: 2350.00 - 8.075 = 2341.925 -> round DOWN (floor) = 2341.92
        assert out.take_profit_price == 2341.92
        assert out.target_distance_pts == pytest.approx(8.08, abs=0.01)

    def test_directionally_conservative_tick_rounding(self):
        """
        Verify decimal-safe directionally conservative tick rounding:
        - BUY Stop: rounded DOWN (floor) to nearest tick.
        - BUY Target: rounded UP (ceiling) to nearest tick.
        - SELL Stop: rounded UP (ceiling) to nearest tick.
        - SELL Target: rounded DOWN (floor) to nearest tick.
        """
        # Use tick_size = 0.05, digits = 2
        spec_05 = make_test_spec(tick_size=0.05, digits=2, stops_level=20)
        quote_buy = make_test_quote(bid=2350.00, ask=2350.23, atr_14=2.0)  # Stop candidate will have fractional cents

        # BUY test:
        # ATR mult 1.5 -> dist 3.0 -> stop candidate = 2350.23 - 3.00 = 2347.23
        # Round DOWN to 0.05 tick -> 2347.20!
        pivot_buy = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2348.0)
        out_buy = self.calculator.calculate_barriers("BUY", self.decision_at, quote_buy, self.regime_buy, spec_05, pivot_buy)

        assert out_buy.is_accepted is True
        assert out_buy.stop_loss_price == 2347.20  # 2347.23 floored to 0.05 is 2347.20
        # Target: raw stop dist = 2350.23 - 2347.23 = 3.00 -> raw target = 2350.23 + 5.10 = 2355.33
        # Round UP to 0.05 tick -> 2355.35!
        assert out_buy.take_profit_price == 2355.35

        # SELL test:
        quote_sell = make_test_quote(bid=2350.23, ask=2350.48, atr_14=2.0)
        # ATR mult 1.5 -> dist 3.0 -> stop candidate = 2350.23 + 3.00 = 2353.23
        # Round UP to 0.05 tick -> 2353.25!
        pivot_sell = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2352.0)
        out_sell = self.calculator.calculate_barriers("SELL", self.decision_at, quote_sell, self.regime_sell, spec_05, pivot_sell)

        assert out_sell.is_accepted is True
        assert out_sell.stop_loss_price == 2353.25  # 2353.23 ceiled to 0.05 is 2353.25
        # Target: raw stop dist = 3.00 -> raw target = 2350.23 - 5.10 = 2345.13
        # Round DOWN to 0.05 tick -> 2345.10!
        assert out_sell.take_profit_price == 2345.10

    def test_minimum_broker_stop_distance_violation_rejected(self):
        """Stop distance below broker stops_level fails closed with STOP_DISTANCE_BELOW_MINIMUM."""
        # Broker requires 500 points = 5.00 USD minimum stop
        spec_tight = make_test_spec(stops_level=500)
        # Quote ATR 1.0 -> NORMAL stop dist 1.5 USD < 5.00 USD
        quote_low_atr = make_test_quote(atr_14=1.0)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2349.5)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote_low_atr, self.regime_buy, spec_tight, pivot)

        assert out.is_accepted is False
        assert "STOP_DISTANCE_BELOW_MINIMUM" in out.rejection_reasons

    def test_excessively_wide_stop_rejected(self):
        """Stop distance exceeding max_stop_distance_pts (50 USD) fails closed with STOP_DISTANCE_EXCEEDS_POLICY."""
        # Swing low at 2290.0 -> structural stop at 2289.25 -> dist = 2350.25 - 2289.25 = 61.00 USD > 50.0 USD
        pivot_wide = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2290.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot_wide)

        assert out.is_accepted is False
        assert "STOP_DISTANCE_EXCEEDS_POLICY" in out.rejection_reasons

    def test_atr_stop_selection_when_wider_than_structural_buy(self):
        """
        When structural swing low is close to entry (e.g. 2349.00), structural stop candidate is 2348.25.
        ATR stop candidate is 2350.25 - 4.50 = 2345.75.
        Conservative stop selects min(2345.75, 2348.25) = 2345.75 (respects ATR breathing room).
        """
        pivot_close = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2349.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot_close)

        assert out.is_accepted is True
        assert out.stop_loss_price == 2345.75
        assert out.stop_distance_pts == 4.50

    def test_atr_stop_selection_when_wider_than_structural_sell(self):
        """
        When structural swing high is close to entry (e.g. 2351.00), structural stop candidate is 2351.75.
        ATR stop candidate is 2350.00 + 4.50 = 2354.50.
        Conservative stop selects max(2354.50, 2351.75) = 2354.50 (respects ATR breathing room).
        """
        pivot_close = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2351.0)
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, self.regime_sell, self.spec, pivot_close)

        assert out.is_accepted is True
        assert out.stop_loss_price == 2354.50
        assert out.stop_distance_pts == 4.50

    def test_structural_stop_above_entry_buy_rejected(self):
        """When swing low is above entry Ask, fails closed with STRUCTURE_INVALID_PRICE."""
        pivot_high = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2355.0)  # Low above Ask 2350.25
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot_high)

        assert out.is_accepted is False
        assert "STRUCTURE_INVALID_PRICE" in out.rejection_reasons

    def test_structural_stop_below_entry_sell_rejected(self):
        """When swing high is below entry Bid, fails closed with STRUCTURE_INVALID_PRICE."""
        pivot_low = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2345.0)  # High below Bid 2350.00
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, self.regime_sell, self.spec, pivot_low)

        assert out.is_accepted is False
        assert "STRUCTURE_INVALID_PRICE" in out.rejection_reasons


# ===========================================================================
# 5. TRANSACTION COSTS TESTS
# ===========================================================================

class TestTransactionCosts:
    """Tests for non-overlapping transaction cost treatment and net R:R calculation."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.quote = make_test_quote(bid=2350.00, ask=2350.25, atr_14=3.00)
        self.regime = make_test_regime()
        self.pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2345.0)

    def test_zero_transaction_costs(self):
        """Zero cost results in identical gross and cost-adjusted R:R."""
        out = self.calculator.calculate_barriers(
            "BUY", self.decision_at, self.quote, self.regime, self.spec, self.pivot,
            round_turn_cost_override=0.0,
        )
        assert out.is_accepted is True
        assert out.round_turn_friction_usd == 0.0
        assert out.cost_adjusted_reward_to_risk == pytest.approx(out.gross_reward_to_risk, rel=1e-4)

    def test_cost_model_integration_without_double_counting_spread(self):
        """
        Verify ExecutionCostModel commission ($0.05) + slippage ($0.10) = $0.15/oz round-turn.
        Spread ($0.25) is NOT added to round-turn friction.
        """
        cost_model = ExecutionCostModel(
            name="test_conservative",
            commission_per_ounce_usd=0.05,
            slippage_per_ounce_usd=0.10,
        )
        out = self.calculator.calculate_barriers(
            "BUY", self.decision_at, self.quote, self.regime, self.spec, self.pivot,
            cost_model=cost_model,
        )
        assert out.is_accepted is True
        assert out.round_turn_friction_usd == 0.15  # Only commission + slippage

        # Gross: stop dist = 6.00, target dist = 10.20 -> gross R:R = 1.70
        # Net reward = 10.20 - 0.15 = 10.05
        # Net risk = 6.00 + 0.15 = 6.15
        # Net R:R = 10.05 / 6.15 = 1.6341
        expected_net_rr = round((out.target_distance_pts - 0.15) / (out.stop_distance_pts + 0.15), 4)
        assert out.cost_adjusted_reward_to_risk == pytest.approx(expected_net_rr, rel=1e-4)
        assert out.cost_adjusted_reward_to_risk < out.gross_reward_to_risk

    def test_invalid_negative_cost_rejected(self):
        """Negative transaction cost fails closed with INVALID_COST_INPUT."""
        out = self.calculator.calculate_barriers(
            "BUY", self.decision_at, self.quote, self.regime, self.spec, self.pivot,
            round_turn_cost_override=-0.10,
        )
        assert out.is_accepted is False
        assert "INVALID_COST_INPUT" in out.rejection_reasons

    def test_nonpositive_net_reward_rejected(self):
        """Massive transaction friction exceeding gross target fails closed with NONPOSITIVE_NET_REWARD."""
        # Set round-turn friction to 20 USD, exceeding the 10.20 USD target
        out = self.calculator.calculate_barriers(
            "BUY", self.decision_at, self.quote, self.regime, self.spec, self.pivot,
            round_turn_cost_override=20.0,
        )
        assert out.is_accepted is False
        assert "NONPOSITIVE_NET_REWARD" in out.rejection_reasons


# ===========================================================================
# 6. VERTICAL BARRIER & TIMEZONE SAFETY TESTS
# ===========================================================================

class TestVerticalBarrierAndTimezoneSafety:
    """Tests for vertical barrier timestamp calculation and timezone safety."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.quote = make_test_quote()
        self.regime = make_test_regime()
        self.pivot = make_test_pivot()

    def test_correct_future_timestamp_by_regime(self):
        """Vertical barrier is strictly in the future according to the regime's duration."""
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is True
        assert out.vertical_barrier_at > self.decision_at
        assert out.vertical_barrier_at == self.decision_at + timedelta(hours=2)

    def test_timezone_naive_decision_timestamp_rejected(self):
        """Naive decision timestamp fails closed with INVALID_DECISION_TIMESTAMP."""
        naive_decision = datetime(2025, 6, 1, 11, 5)  # No tzinfo
        out = self.calculator.calculate_barriers("BUY", naive_decision, self.quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_DECISION_TIMESTAMP" in out.rejection_reasons

    def test_zero_or_negative_duration_profile_rejected(self):
        """Profile with zero or negative max_holding_duration fails closed with INVALID_VERTICAL_BARRIER."""
        bad_profile = RegimeBarrierProfile(
            regime=VolatilityState.NORMAL,
            atr_stop_multiplier=1.5,
            target_rr_multiplier=1.7,
            structural_buffer_pts=0.75,
            max_holding_duration=timedelta(0),  # Zero duration
        )
        bad_config = DynamicBarrierConfig(profiles={VolatilityState.NORMAL: bad_profile})
        calc = DynamicBarrierCalculator(bad_config)
        out = calc.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_VERTICAL_BARRIER" in out.rejection_reasons


# ===========================================================================
# 7. FAIL-CLOSED AUDIT & MULTIPLE REJECTION TESTS
# ===========================================================================

class TestFailClosedAudits:
    """Tests for strict fail-closed behavior across edge cases."""

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.quote = make_test_quote()
        self.regime = make_test_regime()
        self.pivot = make_test_pivot()

    def test_non_tradeable_regime_fails_closed(self):
        """Regime marked is_tradeable=False fails closed."""
        untradeable = make_test_regime(is_tradeable=False)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, untradeable, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "REGIME_NOT_TRADEABLE" in out.rejection_reasons

    def test_directional_regime_conflict_fails_closed(self):
        """Proposed BUY with BEARISH regime fails closed with DIRECTIONAL_REGIME_CONFLICT."""
        bearish_regime = make_test_regime(trend=TrendState.BEARISH)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, bearish_regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "DIRECTIONAL_REGIME_CONFLICT" in out.rejection_reasons

    def test_abnormal_spread_quality_fails_closed(self):
        """Market quality containing ABNORMAL_SPREAD fails closed."""
        abnormal_regime = make_test_regime(quality=frozenset({MarketQuality.ABNORMAL_SPREAD}), is_tradeable=False)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, abnormal_regime, self.spec, self.pivot)
        assert out.is_accepted is False
        assert "ABNORMAL_SPREAD" in out.rejection_reasons

    def test_multiple_simultaneous_rejection_reasons(self):
        """Multiple independent flaws coexist in rejection_reasons without masking each other."""
        # 1. Bearish regime for BUY
        # 2. Stale quote
        # 3. Unconfirmed pivot
        stale_quote = make_test_quote(timestamp=self.decision_at - timedelta(minutes=30))
        bearish_regime = make_test_regime(trend=TrendState.BEARISH)
        unconfirmed_pivot = make_test_pivot(is_confirmed=False)

        out = self.calculator.calculate_barriers(
            "BUY", self.decision_at, stale_quote, bearish_regime, self.spec, unconfirmed_pivot,
        )
        assert out.is_accepted is False
        assert "STALE_QUOTE" in out.rejection_reasons
        assert "DIRECTIONAL_REGIME_CONFLICT" in out.rejection_reasons
        assert "STRUCTURE_NOT_CONFIRMED" in out.rejection_reasons
        assert len(out.rejection_reasons) >= 3

    def test_invalid_instrument_spec_rejected(self):
        """Spec with non-positive point or tick size fails closed with INVALID_INSTRUMENT_SPECIFICATION."""
        bad_spec = make_test_spec(point=-0.01, tick_size=0.0)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime, bad_spec, self.pivot)
        assert out.is_accepted is False
        assert "INVALID_INSTRUMENT_SPECIFICATION" in out.rejection_reasons


# ===========================================================================
# 8. MILESTONE 2.1 REMEDIATION TESTS
# ===========================================================================

class TestMilestone21BrokerDistanceValidation:
    """
    Remediation tests for broker stop distance validation measured from current
    market exit quotes (Bid for BUY, Ask for SELL) and separation from trade risk.
    """

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.regime_buy = make_test_regime(trend=TrendState.BULLISH)
        self.regime_sell = make_test_regime(trend=TrendState.BEARISH)

    def test_buy_stop_passes_from_entry_ask_but_fails_from_market_bid(self):
        """
        Critical audit case:
        Entry = Ask (2350.50), Market exit = Bid (2350.00), spread = 0.50.
        Broker stops_level = 100 points = 1.00 USD/oz.
        Stop price = 2349.30.
        Trade stop risk = 2350.50 - 2349.30 = 1.20 USD >= 1.00 USD (would pass if measured from entry).
        Broker placement distance = 2350.00 - 2349.30 = 0.70 USD < 1.00 USD (FAILS broker rule).
        Must be rejected with STOP_DISTANCE_BELOW_MINIMUM.
        """
        spec = make_test_spec(digits=2, tick_size=0.01, stops_level=100)
        # Use atr_14 = 0.8 so ATR stop is 2350.50 - (0.8 * 1.5) = 2349.30
        quote = make_test_quote(bid=2350.00, ask=2350.50, atr_14=0.8)
        # Pivot at 2350.05, buffer 0.75 -> raw struct stop = 2349.30
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2350.05, quote_side=QuoteSide.BID)

        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime_buy, spec, pivot)

        assert out.is_accepted is False
        assert "STOP_DISTANCE_BELOW_MINIMUM" in out.rejection_reasons
        assert out.trade_stop_risk_price == 1.20
        assert out.broker_sl_placement_distance_price == 0.70

    def test_sell_stop_passes_from_entry_bid_but_fails_from_market_ask(self):
        """
        Critical audit case for SELL:
        Entry = Bid (2350.00), Market exit = Ask (2350.50), spread = 0.50.
        Broker stops_level = 100 points = 1.00 USD/oz.
        Stop price = 2351.20.
        Trade stop risk = 2351.20 - 2350.00 = 1.20 USD >= 1.00 USD (would pass if measured from entry).
        Broker placement distance = 2351.20 - 2350.50 = 0.70 USD < 1.00 USD (FAILS broker rule).
        Must be rejected with STOP_DISTANCE_BELOW_MINIMUM.
        """
        spec = make_test_spec(digits=2, tick_size=0.01, stops_level=100)
        # Use atr_14 = 0.8 so ATR stop is 2350.00 + (0.8 * 1.5) = 2351.20
        quote = make_test_quote(bid=2350.00, ask=2350.50, atr_14=0.8)
        # Pivot at 2350.45, buffer 0.75 -> raw struct stop = 2351.20
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2350.45, quote_side=QuoteSide.ASK)

        out = self.calculator.calculate_barriers("SELL", self.decision_at, quote, self.regime_sell, spec, pivot)

        assert out.is_accepted is False
        assert "STOP_DISTANCE_BELOW_MINIMUM" in out.rejection_reasons
        assert out.trade_stop_risk_price == 1.20
        assert out.broker_sl_placement_distance_price == 0.70

    def test_buy_take_profit_distance_below_broker_minimum_fails_closed(self):
        """
        Take-profit placement distance measured from current Bid must respect broker stops_level.
        """
        # stops_level = 500 points = 5.00 USD
        spec = make_test_spec(digits=2, tick_size=0.01, stops_level=500)
        # ATR = 1.0 -> stop dist = 1.50 -> target dist = 2.55 -> target price = 2352.80
        # broker_tp_dist = 2352.80 - 2350.00 = 2.80 USD < 5.00 USD
        quote = make_test_quote(bid=2350.00, ask=2350.25, atr_14=1.0)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2349.5, quote_side=QuoteSide.BID)

        out = self.calculator.calculate_barriers("BUY", self.decision_at, quote, self.regime_buy, spec, pivot)

        assert out.is_accepted is False
        assert "TARGET_DISTANCE_BELOW_MINIMUM" in out.rejection_reasons
        assert out.broker_tp_placement_distance_price == 2.80

    def test_sell_take_profit_distance_below_broker_minimum_fails_closed(self):
        """
        Take-profit placement distance for SELL measured from current Ask must respect broker stops_level.
        """
        # stops_level = 500 points = 5.00 USD
        spec = make_test_spec(digits=2, tick_size=0.01, stops_level=500)
        quote = make_test_quote(bid=2350.00, ask=2350.25, atr_14=1.0)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2350.5, quote_side=QuoteSide.ASK)

        out = self.calculator.calculate_barriers("SELL", self.decision_at, quote, self.regime_sell, spec, pivot)

        assert out.is_accepted is False
        assert "TARGET_DISTANCE_BELOW_MINIMUM" in out.rejection_reasons


class TestMilestone21StructuralPivotQuoteSide:
    """
    Remediation tests for structural pivot executable quote-side provenance.
    Enforces BUY requires SWING_LOW on BID; SELL requires SWING_HIGH on ASK.
    Rejects MID and mismatched quote sides.
    """

    def setup_method(self):
        self.calculator = DynamicBarrierCalculator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        self.spec = make_test_spec()
        self.quote = make_test_quote()
        self.regime_buy = make_test_regime(trend=TrendState.BULLISH)
        self.regime_sell = make_test_regime(trend=TrendState.BEARISH)

    def test_buy_with_bid_quote_side_accepted(self):
        """BUY with SWING_LOW on BID quote side is accepted."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2345.0, quote_side=QuoteSide.BID)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot)
        assert out.is_accepted is True
        assert out.provenance["pivot_quote_side"] == "BID"

    def test_buy_with_ask_quote_side_rejected(self):
        """BUY with SWING_LOW on ASK quote side fails closed with STRUCTURE_QUOTE_SIDE_MISMATCH."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2345.0, quote_side=QuoteSide.ASK)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot)
        assert out.is_accepted is False
        assert "STRUCTURE_QUOTE_SIDE_MISMATCH" in out.rejection_reasons

    def test_buy_with_mid_quote_side_rejected(self):
        """BUY with SWING_LOW on MID quote side fails closed with STRUCTURE_QUOTE_SIDE_MISMATCH."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2345.0, quote_side=QuoteSide.MID)
        out = self.calculator.calculate_barriers("BUY", self.decision_at, self.quote, self.regime_buy, self.spec, pivot)
        assert out.is_accepted is False
        assert "STRUCTURE_QUOTE_SIDE_MISMATCH" in out.rejection_reasons

    def test_sell_with_ask_quote_side_accepted(self):
        """SELL with SWING_HIGH on ASK quote side is accepted."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2355.0, quote_side=QuoteSide.ASK)
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, self.regime_sell, self.spec, pivot)
        assert out.is_accepted is True
        assert out.provenance["pivot_quote_side"] == "ASK"

    def test_sell_with_bid_quote_side_rejected(self):
        """SELL with SWING_HIGH on BID quote side fails closed with STRUCTURE_QUOTE_SIDE_MISMATCH."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2355.0, quote_side=QuoteSide.BID)
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, self.regime_sell, self.spec, pivot)
        assert out.is_accepted is False
        assert "STRUCTURE_QUOTE_SIDE_MISMATCH" in out.rejection_reasons

    def test_sell_with_mid_quote_side_rejected(self):
        """SELL with SWING_HIGH on MID quote side fails closed with STRUCTURE_QUOTE_SIDE_MISMATCH."""
        pivot = make_test_pivot(pivot_type=PivotType.SWING_HIGH, price=2355.0, quote_side=QuoteSide.MID)
        out = self.calculator.calculate_barriers("SELL", self.decision_at, self.quote, self.regime_sell, self.spec, pivot)
        assert out.is_accepted is False
        assert "STRUCTURE_QUOTE_SIDE_MISMATCH" in out.rejection_reasons


class TestMilestone21DimensionalSeparation:
    """
    Tests dimensional independence when broker point != broker tick_size.
    Ensures broker minimum distance uses stops_level * point while tick rounding uses tick_size.
    """

    def test_distinct_point_and_tick_size(self):
        """
        Specification with digits=3, point=0.001, tick_size=0.01, stops_level=50.
        min_broker_stop_distance_usd = 50 * 0.001 = 0.050 USD/oz.
        Tick rounding must quantize to 0.01, not 0.001.
        """
        spec = make_test_spec(digits=3, point=0.001, tick_size=0.01, stops_level=50)
        assert spec.min_broker_stop_distance_usd == 0.050

        calc = DynamicBarrierCalculator()
        decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        quote = make_test_quote(bid=2350.005, ask=2350.255, atr_14=3.0)
        regime = make_test_regime(trend=TrendState.BULLISH)
        pivot = make_test_pivot(pivot_type=PivotType.SWING_LOW, price=2345.123, quote_side=QuoteSide.BID)

        out = calc.calculate_barriers("BUY", decision_at, quote, regime, spec, pivot)
        assert out.is_accepted is True
        # Check that stop loss price is rounded to 0.01 tick
        d_stop = Decimal(str(out.stop_loss_price))
        assert (d_stop % Decimal("0.01")) == Decimal("0")
        assert out.broker_sl_placement_distance_price >= spec.min_broker_stop_distance_usd


class TestMilestone21UnitNamingAndAliases:
    """
    Tests price-distance unit naming conventions and backward-compatibility aliases.
    """

    def test_regime_barrier_profile_unit_naming(self):
        """RegimeBarrierProfile provides structural_buffer_price and backwards-compatible structural_buffer_pts."""
        profile = RegimeBarrierProfile(
            regime=VolatilityState.NORMAL,
            atr_stop_multiplier=1.5,
            target_rr_multiplier=1.7,
            structural_buffer_price=0.85,
            max_holding_duration=timedelta(hours=2),
        )
        assert profile.structural_buffer_price == 0.85
        assert profile.structural_buffer_pts == 0.85

        # Construction using legacy kwarg structural_buffer_pts
        profile_legacy = RegimeBarrierProfile(
            regime=VolatilityState.NORMAL,
            atr_stop_multiplier=1.5,
            target_rr_multiplier=1.7,
            structural_buffer_pts=0.65,
            max_holding_duration=timedelta(hours=2),
        )
        assert profile_legacy.structural_buffer_price == 0.65
        assert profile_legacy.structural_buffer_pts == 0.65

    def test_dynamic_barrier_config_unit_naming(self):
        """DynamicBarrierConfig provides max_stop_distance_price and backwards-compatible max_stop_distance_pts."""
        config = DynamicBarrierConfig(max_stop_distance_price=45.0)
        assert config.max_stop_distance_price == 45.0
        assert config.max_stop_distance_pts == 45.0

        # Construction using legacy kwarg
        config_legacy = DynamicBarrierConfig(max_stop_distance_pts=35.0)
        assert config_legacy.max_stop_distance_price == 35.0
        assert config_legacy.max_stop_distance_pts == 35.0

    def test_dynamic_barrier_output_unit_naming(self):
        """DynamicBarrierOutput exposes explicit price units and aliases."""
        calc = DynamicBarrierCalculator()
        decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        spec = make_test_spec()
        quote = make_test_quote()
        regime = make_test_regime()
        pivot = make_test_pivot()

        out = calc.calculate_barriers("BUY", decision_at, quote, regime, spec, pivot)
        assert out.is_accepted is True

        # Primary fields
        assert out.trade_stop_risk_price > 0
        assert out.trade_target_reward_price > 0
        assert out.broker_sl_placement_distance_price > 0
        assert out.broker_tp_placement_distance_price > 0

        # Aliases
        assert out.stop_distance_price == out.trade_stop_risk_price
        assert out.target_distance_price == out.trade_target_reward_price
        assert out.stop_distance_pts == out.trade_stop_risk_price
        assert out.target_distance_pts == out.trade_target_reward_price


class TestMilestone21ConfigurationFingerprint:
    """
    Tests deterministic canonical SHA-256 configuration fingerprint.
    """

    def test_identical_configs_produce_identical_fingerprint(self):
        """Two identical configuration instances yield identical fingerprints."""
        c1 = DynamicBarrierConfig()
        c2 = DynamicBarrierConfig()
        assert c1.config_fingerprint == c2.config_fingerprint
        assert len(c1.config_fingerprint) == 16

    def test_config_fingerprint_changes_on_material_modification(self):
        """Modifying any material parameter produces a distinct fingerprint."""
        base = DynamicBarrierConfig()

        # Change max_stop_distance_price
        c_stop = DynamicBarrierConfig(max_stop_distance_price=60.0)
        assert c_stop.config_fingerprint != base.config_fingerprint

        # Change allow_atr_only_fallback
        c_fallback = DynamicBarrierConfig(allow_atr_only_fallback=True)
        assert c_fallback.config_fingerprint != base.config_fingerprint

        # Change max_pivot_age_seconds
        c_age = DynamicBarrierConfig(max_pivot_age_seconds=3600.0)
        assert c_age.config_fingerprint != base.config_fingerprint

        # Change profile parameter
        custom_profiles = dict(base.profiles)
        custom_profiles[VolatilityState.NORMAL] = RegimeBarrierProfile(
            regime=VolatilityState.NORMAL,
            atr_stop_multiplier=1.8,  # changed from 1.5
            target_rr_multiplier=1.7,
            structural_buffer_price=0.75,
            max_holding_duration=timedelta(hours=2),
        )
        c_prof = DynamicBarrierConfig(profiles=custom_profiles)
        assert c_prof.config_fingerprint != base.config_fingerprint

    def test_output_exposes_config_fingerprint(self):
        """DynamicBarrierOutput includes the config_fingerprint matching its calculator."""
        calc = DynamicBarrierCalculator()
        decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        spec = make_test_spec()
        quote = make_test_quote()
        regime = make_test_regime()
        pivot = make_test_pivot()

        out = calc.calculate_barriers("BUY", decision_at, quote, regime, spec, pivot)
        assert out.config_fingerprint == calc.config.config_fingerprint

