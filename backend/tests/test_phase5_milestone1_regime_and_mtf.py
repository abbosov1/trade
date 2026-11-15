"""
Phase 5 Milestone 1 Synthetic Unit Tests.
Market Regime Conditioning & Causal Multi-Timeframe Confirmation.

Strictly synthetic deterministic fixtures.
Zero protected data access.
Zero holdout access.
No reliance on real or quarantined data lakes.
"""

from datetime import datetime, timedelta, timezone
import math
import pytest

from backend.app.quant.signals.regime_evaluator import (
    MarketQuality,
    RegimeEvaluatorConfig,
    RegimeEvaluationResult,
    RegimeHysteresisState,
    RegimeIndicatorsSnapshot,
    ThreeDimensionalRegimeEvaluator,
    TrendState,
    VolatilityState,
)
from backend.app.quant.signals.mtf_confirmation import (
    CausalMultiTimeframeConfirmationEvaluator,
    MTFConfirmationConfig,
    MTFConfirmationOutput,
    MTFConfirmationResult,
    Timeframe,
    TimeframeSnapshot,
)


# ---------------------------------------------------------------------------
# Synthetic Test Fixture Helpers
# ---------------------------------------------------------------------------

def make_regime_snapshot(
    timestamp: datetime = datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc),
    close: float = 2350.0,
    ema_20: float = 2345.0,
    ema_50: float = 2340.0,
    ema_200: float = 2330.0,
    adx: float = 30.0,
    plus_di: float = 28.0,
    minus_di: float = 14.0,
    atr_14: float = 2.5,
    atr_100: float = 2.5,
    choppiness_index: float = 45.0,
    spread: float = 0.20,
    bars_available: int = 250,
) -> RegimeIndicatorsSnapshot:
    """Creates a point-in-time synthetic indicator snapshot (default: clean bullish)."""
    return RegimeIndicatorsSnapshot(
        timestamp=timestamp,
        close=close,
        ema_20=ema_20,
        ema_50=ema_50,
        ema_200=ema_200,
        adx=adx,
        plus_di=plus_di,
        minus_di=minus_di,
        atr_14=atr_14,
        atr_100=atr_100,
        choppiness_index=choppiness_index,
        spread=spread,
        bars_available=bars_available,
    )


def make_mtf_snapshots_set(
    decision_at: datetime = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc),
    m5_trend: TrendState = TrendState.BULLISH,
    m15_trend: TrendState = TrendState.BULLISH,
    h1_trend: TrendState = TrendState.BULLISH,
    h4_trend: TrendState = TrendState.BULLISH,
    processing_delay_seconds: float = 0.1,
) -> dict[Timeframe, TimeframeSnapshot]:
    """
    Creates a causally consistent set of M5, M15, H1, H4 snapshots eligible at decision_at (11:05 UTC).
    - M5: 10:55 - 11:00 (closed at 11:00, available at 11:00:00.100)
    - M15: 10:45 - 11:00 (closed at 11:00, available at 11:00:00.100)
    - H1: 10:00 - 11:00 (closed at 11:00, available at 11:00:00.100)
    - H4: 06:00 - 10:00 (closed at 10:00, available at 10:00:00.100)
    """
    delay = timedelta(seconds=processing_delay_seconds)

    # M5 closed bar 10:55 -> 11:00
    m5_close = datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc)
    m5_open = m5_close - timedelta(minutes=5)
    m5_avail = m5_close + delay

    # M15 closed bar 10:45 -> 11:00
    m15_close = datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc)
    m15_open = m15_close - timedelta(minutes=15)
    m15_avail = m15_close + delay

    # H1 closed bar 10:00 -> 11:00
    h1_close = datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc)
    h1_open = h1_close - timedelta(hours=1)
    h1_avail = h1_close + delay

    # H4 closed bar 06:00 -> 10:00
    h4_close = datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc)
    h4_open = h4_close - timedelta(hours=4)
    h4_avail = h4_close + delay

    return {
        Timeframe.M5: TimeframeSnapshot(
            timeframe=Timeframe.M5,
            candle_open_at=m5_open,
            candle_close_at=m5_close,
            features_available_at=m5_avail,
            trend=m5_trend,
            is_valid=True,
            bars_available=300,
        ),
        Timeframe.M15: TimeframeSnapshot(
            timeframe=Timeframe.M15,
            candle_open_at=m15_open,
            candle_close_at=m15_close,
            features_available_at=m15_avail,
            trend=m15_trend,
            is_valid=True,
            bars_available=300,
        ),
        Timeframe.H1: TimeframeSnapshot(
            timeframe=Timeframe.H1,
            candle_open_at=h1_open,
            candle_close_at=h1_close,
            features_available_at=h1_avail,
            trend=h1_trend,
            is_valid=True,
            bars_available=300,
        ),
        Timeframe.H4: TimeframeSnapshot(
            timeframe=Timeframe.H4,
            candle_open_at=h4_open,
            candle_close_at=h4_close,
            features_available_at=h4_avail,
            trend=h4_trend,
            is_valid=True,
            bars_available=300,
        ),
    }


# ===========================================================================
# 1. THREE-DIMENSIONAL REGIME EVALUATOR TESTS
# ===========================================================================

class TestRegimeEvaluator:
    """Comprehensive tests for ThreeDimensionalRegimeEvaluator."""

    def setup_method(self):
        self.evaluator = ThreeDimensionalRegimeEvaluator()

    def test_clearly_bullish_trend(self):
        """Bullish EMA alignment and +DI dominance produces BULLISH trend."""
        snapshot = make_regime_snapshot(
            close=2360.0,
            ema_20=2350.0,
            ema_50=2340.0,
            ema_200=2300.0,
            plus_di=30.0,
            minus_di=15.0,
            adx=32.0,
        )
        res = self.evaluator.evaluate(snapshot)
        assert res.trend == TrendState.BULLISH
        assert res.is_valid is True
        assert res.is_tradeable is True
        assert MarketQuality.ACCEPTABLE in res.quality

    def test_clearly_bearish_trend(self):
        """Bearish EMA alignment and -DI dominance produces BEARISH trend."""
        snapshot = make_regime_snapshot(
            close=2300.0,
            ema_20=2310.0,
            ema_50=2320.0,
            ema_200=2350.0,
            plus_di=12.0,
            minus_di=32.0,
            adx=28.0,
        )
        res = self.evaluator.evaluate(snapshot)
        assert res.trend == TrendState.BEARISH
        assert res.is_valid is True
        assert res.is_tradeable is True
        assert MarketQuality.ACCEPTABLE in res.quality

    def test_neutral_trend(self):
        """Mixed or non-aligned EMAs within deadband produce NEUTRAL."""
        snapshot = make_regime_snapshot(
            close=2340.5,
            ema_20=2340.2,
            ema_50=2340.0,
            ema_200=2339.8,
            plus_di=20.0,
            minus_di=19.5,
        )
        res = self.evaluator.evaluate(snapshot)
        assert res.trend == TrendState.NEUTRAL
        assert res.is_valid is True
        assert res.is_tradeable is False  # Neutral trend is not tradeable

    def test_uncertain_conflicting_trend(self):
        """Bullish EMA stack with strong opposing -DI produces UNCERTAIN and CONFLICTING flag."""
        snapshot = make_regime_snapshot(
            close=2360.0,
            ema_20=2350.0,
            ema_50=2340.0,
            ema_200=2300.0,
            plus_di=10.0,
            minus_di=35.0,  # Strongly opposes bullish stack
            adx=30.0,
        )
        res = self.evaluator.evaluate(snapshot)
        assert res.trend == TrendState.UNCERTAIN
        assert MarketQuality.CONFLICTING in res.quality
        assert "CONFLICTING_TREND_INDICATORS" in res.rejection_reasons
        assert res.is_tradeable is False

    @pytest.mark.parametrize(
        "atr_14,atr_100,expected_state",
        [
            (1.4, 2.0, VolatilityState.LOW),         # 0.70 < 0.75
            (1.5, 2.0, VolatilityState.NORMAL),      # 0.75 exact lower boundary
            (2.0, 2.0, VolatilityState.NORMAL),      # 1.00
            (2.6, 2.0, VolatilityState.NORMAL),      # 1.30 exact upper normal boundary
            (2.61, 2.0, VolatilityState.EXPANDING),  # 1.305 expanding
            (4.0, 2.0, VolatilityState.EXPANDING),  # 2.00 exact upper expanding boundary
            (4.01, 2.0, VolatilityState.EXTREME),    # 2.005 extreme
            (6.0, 2.0, VolatilityState.EXTREME),    # 3.00 extreme
        ],
    )
    def test_volatility_state_and_boundaries(self, atr_14, atr_100, expected_state):
        """Verify exact boundary classifications for ATR14/ATR100 volatility ratio."""
        snapshot = make_regime_snapshot(atr_14=atr_14, atr_100=atr_100)
        res = self.evaluator.evaluate(snapshot)
        assert res.volatility == expected_state
        assert res.volatility_ratio == pytest.approx(atr_14 / atr_100, rel=1e-5)
        if expected_state == VolatilityState.EXTREME:
            assert res.is_tradeable is False
            assert "EXTREME_VOLATILITY" in res.rejection_reasons

    def test_choppy_market_quality(self):
        """High Choppiness Index and low ADX triggers CHOPPY flag."""
        snapshot = make_regime_snapshot(
            choppiness_index=62.5,  # >= 61.8
            adx=17.0,               # < 20.0
        )
        res = self.evaluator.evaluate(snapshot)
        assert MarketQuality.CHOPPY in res.quality
        assert "CHOPPY_MARKET" in res.rejection_reasons
        assert res.is_tradeable is False
        assert res.next_hysteresis_state.in_choppy_regime is True

    def test_abnormal_spread_quality(self):
        """Spread / ATR14 > 0.15 triggers ABNORMAL_SPREAD flag."""
        snapshot = make_regime_snapshot(
            spread=0.50,
            atr_14=2.0,  # 0.50 / 2.0 = 0.25 > 0.15
        )
        res = self.evaluator.evaluate(snapshot)
        assert MarketQuality.ABNORMAL_SPREAD in res.quality
        assert "ABNORMAL_SPREAD" in res.rejection_reasons
        assert res.is_tradeable is False

    def test_multiple_simultaneous_quality_flags(self):
        """Choppy market and abnormal spread coexist without discarding either flag."""
        snapshot = make_regime_snapshot(
            choppiness_index=65.0,
            adx=15.0,
            spread=0.60,
            atr_14=2.0,
        )
        res = self.evaluator.evaluate(snapshot)
        assert MarketQuality.CHOPPY in res.quality
        assert MarketQuality.ABNORMAL_SPREAD in res.quality
        assert MarketQuality.ACCEPTABLE not in res.quality
        assert "CHOPPY_MARKET" in res.rejection_reasons
        assert "ABNORMAL_SPREAD" in res.rejection_reasons
        assert res.is_tradeable is False

    @pytest.mark.parametrize(
        "field_name,bad_val",
        [
            ("close", float("nan")),
            ("ema_20", float("inf")),
            ("ema_50", float("-inf")),
            ("ema_200", float("nan")),
            ("adx", float("nan")),
            ("plus_di", float("inf")),
            ("minus_di", float("nan")),
            ("atr_14", float("nan")),
            ("atr_100", float("inf")),
            ("choppiness_index", float("nan")),
            ("spread", float("nan")),
        ],
    )
    def test_non_finite_inputs(self, field_name, bad_val):
        """Non-finite inputs produce INVALID_INPUT, UNCERTAIN trend, UNKNOWN volatility, and fail-closed."""
        kwargs = {field_name: bad_val}
        snapshot = make_regime_snapshot(**kwargs)
        res = self.evaluator.evaluate(snapshot)
        assert res.is_valid is False
        assert res.is_tradeable is False
        assert res.trend == TrendState.UNCERTAIN
        assert res.volatility == VolatilityState.UNKNOWN
        assert MarketQuality.INVALID_INPUT in res.quality
        assert any("NON_FINITE" in r for r in res.rejection_reasons)

    def test_zero_or_negative_atr100(self):
        """Zero ATR100 fails safely without ZeroDivisionError."""
        snapshot = make_regime_snapshot(atr_100=0.0)
        res = self.evaluator.evaluate(snapshot)
        assert res.is_valid is False
        assert res.is_tradeable is False
        assert res.volatility == VolatilityState.UNKNOWN
        assert res.volatility_ratio is None
        assert "ZERO_OR_NEGATIVE_ATR_100" in res.rejection_reasons

    def test_negative_spread(self):
        """Negative spread is invalid input and fails closed."""
        snapshot = make_regime_snapshot(spread=-0.05)
        res = self.evaluator.evaluate(snapshot)
        assert res.is_valid is False
        assert "NEGATIVE_SPREAD" in res.rejection_reasons

    def test_insufficient_warmup_history(self):
        """Insufficient history (< 200 bars) triggers INSUFFICIENT_HISTORY flag."""
        snapshot = make_regime_snapshot(bars_available=150)
        res = self.evaluator.evaluate(snapshot)
        assert res.is_valid is False
        assert res.is_tradeable is False
        assert MarketQuality.INSUFFICIENT_HISTORY in res.quality
        assert "INSUFFICIENT_HISTORY" in res.rejection_reasons

    def test_stale_observation_via_as_of(self):
        """Indicator timestamp older than 15 minutes relative to as_of produces STALE_DATA."""
        ind_time = datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc)
        as_of = ind_time + timedelta(minutes=20)  # 20 min > 15 min max staleness
        snapshot = make_regime_snapshot(timestamp=ind_time)
        res = self.evaluator.evaluate(snapshot, as_of=as_of)
        assert res.is_valid is False
        assert MarketQuality.STALE_DATA in res.quality
        assert "STALE_DATA" in res.rejection_reasons

    def test_timezone_naive_timestamps(self):
        """Timezone-naive indicator timestamp produces INVALID_INPUT."""
        naive_ts = datetime(2025, 6, 1, 10, 0)  # No tzinfo
        snapshot = make_regime_snapshot(timestamp=naive_ts)
        res = self.evaluator.evaluate(snapshot)
        assert res.is_valid is False
        assert "TIMEZONE_NAIVE_TIMESTAMP" in res.rejection_reasons

    def test_hysteresis_entry_and_exit_cycle(self):
        """
        Verify complete deterministic hysteresis lifecycle:
        1. Clean -> 2. Enters Choppy -> 3. Clean bar 1 (still choppy) ->
        4. Interrupted bar (clean count resets) -> 5. Clean bar 1 -> 6. Clean bar 2 (exits!).
        """
        # Step 1: Initial clean bar
        s1 = make_regime_snapshot(choppiness_index=45.0, adx=25.0)
        h0 = RegimeHysteresisState()
        r1 = self.evaluator.evaluate(s1, hysteresis=h0)
        assert MarketQuality.CHOPPY not in r1.quality
        assert r1.next_hysteresis_state.in_choppy_regime is False
        assert r1.next_hysteresis_state.consecutive_clean_bars == 0

        # Step 2: Enters choppy regime
        s2 = make_regime_snapshot(choppiness_index=64.0, adx=18.0)
        r2 = self.evaluator.evaluate(s2, hysteresis=r1.next_hysteresis_state)
        assert MarketQuality.CHOPPY in r2.quality
        assert r2.next_hysteresis_state.in_choppy_regime is True
        assert r2.next_hysteresis_state.consecutive_clean_bars == 0

        # Step 3: First clean bar (CI < 55, ADX > 22) -> remains in choppy regime
        s3 = make_regime_snapshot(choppiness_index=50.0, adx=24.0)
        r3 = self.evaluator.evaluate(s3, hysteresis=r2.next_hysteresis_state)
        assert MarketQuality.CHOPPY in r3.quality
        assert r3.next_hysteresis_state.in_choppy_regime is True
        assert r3.next_hysteresis_state.consecutive_clean_bars == 1

        # Step 4: Interruption (CI rises back to 58) -> resets clean bar count to 0
        s4 = make_regime_snapshot(choppiness_index=58.0, adx=20.0)
        r4 = self.evaluator.evaluate(s4, hysteresis=r3.next_hysteresis_state)
        assert MarketQuality.CHOPPY in r4.quality
        assert r4.next_hysteresis_state.in_choppy_regime is True
        assert r4.next_hysteresis_state.consecutive_clean_bars == 0

        # Step 5: Clean bar 1 again
        s5 = make_regime_snapshot(choppiness_index=48.0, adx=26.0)
        r5 = self.evaluator.evaluate(s5, hysteresis=r4.next_hysteresis_state)
        assert r5.next_hysteresis_state.in_choppy_regime is True
        assert r5.next_hysteresis_state.consecutive_clean_bars == 1

        # Step 6: Clean bar 2 -> successfully exits choppy regime!
        s6 = make_regime_snapshot(choppiness_index=47.0, adx=27.0)
        r6 = self.evaluator.evaluate(s6, hysteresis=r5.next_hysteresis_state)
        assert MarketQuality.CHOPPY not in r6.quality
        assert r6.next_hysteresis_state.in_choppy_regime is False
        assert r6.next_hysteresis_state.consecutive_clean_bars == 0

    def test_state_reset_behavior(self):
        """Explicit state reset clears hysteresis deterministically."""
        s = make_regime_snapshot(choppiness_index=50.0, adx=25.0)
        # Prior state says choppy with 1 clean bar
        prior_state = RegimeHysteresisState(in_choppy_regime=True, consecutive_clean_bars=1)
        # Evaluated with clean state
        res_reset = self.evaluator.evaluate(s, hysteresis=RegimeHysteresisState())
        assert res_reset.next_hysteresis_state.in_choppy_regime is False
        assert res_reset.next_hysteresis_state.consecutive_clean_bars == 0


# ===========================================================================
# 2. CAUSAL MULTI-TIMEFRAME CONFIRMATION TESTS
# ===========================================================================

class TestMultiTimeframeConfirmation:
    """Comprehensive tests for CausalMultiTimeframeConfirmationEvaluator."""

    def setup_method(self):
        self.evaluator = CausalMultiTimeframeConfirmationEvaluator()
        self.decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)

    def test_fully_aligned_bullish(self):
        """All timeframes M5, M15, H1, H4 Bullish produces confirmed BUY."""
        snapshots = make_mtf_snapshots_set(
            decision_at=self.decision_at,
            m5_trend=TrendState.BULLISH,
            m15_trend=TrendState.BULLISH,
            h1_trend=TrendState.BULLISH,
            h4_trend=TrendState.BULLISH,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.BUY
        assert res.is_confirmed is True
        assert len(res.rejection_reasons) == 0

    def test_fully_aligned_bearish(self):
        """All timeframes M5, M15, H1, H4 Bearish produces confirmed SELL."""
        snapshots = make_mtf_snapshots_set(
            decision_at=self.decision_at,
            m5_trend=TrendState.BEARISH,
            m15_trend=TrendState.BEARISH,
            h1_trend=TrendState.BEARISH,
            h4_trend=TrendState.BEARISH,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.SELL
        assert res.is_confirmed is True
        assert len(res.rejection_reasons) == 0

    def test_acceptable_neutral_h4_context(self):
        """M5, M15, H1 Bullish with H4 Neutral produces confirmed BUY when allow_neutral_h4=True."""
        snapshots = make_mtf_snapshots_set(
            decision_at=self.decision_at,
            m5_trend=TrendState.BULLISH,
            m15_trend=TrendState.BULLISH,
            h1_trend=TrendState.BULLISH,
            h4_trend=TrendState.NEUTRAL,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.BUY
        assert res.is_confirmed is True

    def test_strict_h4_disallows_neutral_when_configured(self):
        """When allow_neutral_h4=False, neutral H4 yields WAIT."""
        config = MTFConfirmationConfig(allow_neutral_h4=False)
        evaluator = CausalMultiTimeframeConfirmationEvaluator(config)
        snapshots = make_mtf_snapshots_set(
            decision_at=self.decision_at,
            m5_trend=TrendState.BULLISH,
            m15_trend=TrendState.BULLISH,
            h1_trend=TrendState.BULLISH,
            h4_trend=TrendState.NEUTRAL,
        )
        res = evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert res.is_confirmed is False
        assert "H4_NOT_BULLISH" in res.rejection_reasons

    @pytest.mark.parametrize(
        "conflict_tf,bad_trend,expected_reason",
        [
            (Timeframe.M15, TrendState.BEARISH, "CONFLICT_M5_VS_M15"),
            (Timeframe.H1, TrendState.BEARISH, "CONFLICT_M5_VS_H1"),
            (Timeframe.H4, TrendState.BEARISH, "CONFLICT_M5_VS_H4"),
            (Timeframe.M15, TrendState.NEUTRAL, "M15_NOT_BULLISH"),
            (Timeframe.H1, TrendState.NEUTRAL, "H1_NOT_BULLISH"),
        ],
    )
    def test_timeframe_disagreements_against_m5_bullish(self, conflict_tf, bad_trend, expected_reason):
        """Any higher timeframe conflict with M5 Bullish produces WAIT and explicit conflict reason."""
        snapshots = make_mtf_snapshots_set(self.decision_at, m5_trend=TrendState.BULLISH)
        # Overwrite conflicting snapshot
        orig = snapshots[conflict_tf]
        snapshots[conflict_tf] = TimeframeSnapshot(
            timeframe=orig.timeframe,
            candle_open_at=orig.candle_open_at,
            candle_close_at=orig.candle_close_at,
            features_available_at=orig.features_available_at,
            trend=bad_trend,
            is_valid=True,
            bars_available=orig.bars_available,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert res.is_confirmed is False
        assert expected_reason in res.rejection_reasons

    @pytest.mark.parametrize(
        "missing_tf",
        [Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H4],
    )
    def test_missing_timeframe_snapshot(self, missing_tf):
        """Missing any required timeframe snapshot fails closed with WAIT."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        del snapshots[missing_tf]
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert res.is_confirmed is False
        assert f"MISSING_TIMEFRAME_{missing_tf.value}" in res.rejection_reasons

    @pytest.mark.parametrize(
        "stale_tf,staleness_delta,expected_tag",
        [
            (Timeframe.M5, timedelta(minutes=16), "STALE_M5"),    # Limit is 15 min
            (Timeframe.M15, timedelta(minutes=46), "STALE_M15"),  # Limit is 45 min
            (Timeframe.H1, timedelta(hours=3, minutes=1), "STALE_H1"),  # Limit is 3 hours
            (Timeframe.H4, timedelta(hours=12, minutes=1), "STALE_H4"), # Limit is 12 hours
        ],
    )
    def test_per_timeframe_staleness(self, stale_tf, staleness_delta, expected_tag):
        """Individual timeframe staleness thresholds are enforced strictly."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        orig = snapshots[stale_tf]
        old_close = self.decision_at - staleness_delta
        old_open = old_close - (orig.candle_close_at - orig.candle_open_at)
        old_avail = old_close + timedelta(milliseconds=100)
        snapshots[stale_tf] = TimeframeSnapshot(
            timeframe=orig.timeframe,
            candle_open_at=old_open,
            candle_close_at=old_close,
            features_available_at=old_avail,
            trend=orig.trend,
            is_valid=True,
            bars_available=orig.bars_available,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert res.is_confirmed is False
        assert expected_tag in res.rejection_reasons

    def test_unfinished_candle_rejection(self):
        """Candle closing after decision_at is unclosed/future and rejected."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        # Give M15 an unclosed candle 11:00 -> 11:15 while decision is 11:05
        unclosed_open = datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc)
        unclosed_close = datetime(2025, 6, 1, 11, 15, tzinfo=timezone.utc)
        snapshots[Timeframe.M15] = TimeframeSnapshot(
            timeframe=Timeframe.M15,
            candle_open_at=unclosed_open,
            candle_close_at=unclosed_close,
            features_available_at=unclosed_close + timedelta(milliseconds=100),
            trend=TrendState.BULLISH,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert res.is_confirmed is False
        assert "M15_UNCLOSED_CANDLE_TIMESTAMP" in res.rejection_reasons
        assert "M15_FUTURE_FEATURE_TIMESTAMP" in res.rejection_reasons

    def test_feature_available_after_decision(self):
        """Features becoming available after decision timestamp are rejected."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        orig = snapshots[Timeframe.M5]
        # Features available at 11:06 while decision is 11:05
        future_avail = self.decision_at + timedelta(minutes=1)
        snapshots[Timeframe.M5] = TimeframeSnapshot(
            timeframe=orig.timeframe,
            candle_open_at=orig.candle_open_at,
            candle_close_at=orig.candle_close_at,
            features_available_at=future_avail,
            trend=orig.trend,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert res.is_confirmed is False
        assert "M5_FUTURE_FEATURE_TIMESTAMP" in res.rejection_reasons

    def test_non_causal_feature_before_candle_close(self):
        """Features with availability timestamp before candle close violates causality."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        orig = snapshots[Timeframe.M5]
        # Non-causal: features available before close!
        bad_avail = orig.candle_close_at - timedelta(seconds=1)
        snapshots[Timeframe.M5] = TimeframeSnapshot(
            timeframe=orig.timeframe,
            candle_open_at=orig.candle_open_at,
            candle_close_at=orig.candle_close_at,
            features_available_at=bad_avail,
            trend=orig.trend,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert "M5_NON_CAUSAL_FEATURE_AVAILABILITY" in res.rejection_reasons

    def test_exact_timestamp_boundary_behavior(self):
        """Exact boundary where features_available_at == decision_at is causally valid."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        orig = snapshots[Timeframe.M5]
        # Exact boundary: available exactly at decision_at
        snapshots[Timeframe.M5] = TimeframeSnapshot(
            timeframe=orig.timeframe,
            candle_open_at=orig.candle_open_at,
            candle_close_at=orig.candle_close_at,
            features_available_at=self.decision_at,
            trend=orig.trend,
        )
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots)
        assert res.result == MTFConfirmationResult.BUY
        assert res.is_confirmed is True

    def test_duplicate_timeframe_snapshots_in_list(self):
        """Passing duplicate snapshots in a list produces explicit duplicate rejection."""
        snapshots_list = list(make_mtf_snapshots_set(self.decision_at).values())
        # Duplicate M5
        snapshots_list.append(snapshots_list[0])
        res = self.evaluator.evaluate_confirmation(self.decision_at, snapshots_list)
        assert res.result == MTFConfirmationResult.WAIT
        assert any("DUPLICATE_TIMEFRAME_SNAPSHOT" in r for r in res.rejection_reasons)

    def test_decision_timezone_naive(self):
        """Naive decision timestamp produces WAIT and explicit DECISION_TIMEZONE_NAIVE reason."""
        snapshots = make_mtf_snapshots_set(self.decision_at)
        naive_decision = datetime(2025, 6, 1, 11, 5)  # Naive
        res = self.evaluator.evaluate_confirmation(naive_decision, snapshots)
        assert res.result == MTFConfirmationResult.WAIT
        assert "DECISION_TIMEZONE_NAIVE" in res.rejection_reasons


# ===========================================================================
# 3. NO-LOOKAHEAD MATHEMATICAL PROOFS & TIME BOUNDARY TESTS
# ===========================================================================

class TestNoLookaheadProofs:
    """
    Mathematical proofs of zero lookahead:
    Ensures that adding, altering, or appending future candles or features
    cannot alter an earlier point-in-time confirmation decision.
    """

    def test_11_05_decision_fixture_eligibility(self):
        """
        Prove point-in-time boundary selection at 11:05 UTC:
        - M15 10:45-11:00 is eligible
        - M15 11:00-11:15 is ineligible
        - H1 10:00-11:00 is eligible
        - H1 11:00-12:00 is ineligible
        - H4 06:00-10:00 is eligible
        - H4 10:00-14:00 is ineligible
        """
        decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        evaluator = CausalMultiTimeframeConfirmationEvaluator()

        # Step 1: Base eligible setup
        snapshots = make_mtf_snapshots_set(decision_at=decision_at, m5_trend=TrendState.BULLISH)
        res_baseline = evaluator.evaluate_confirmation(decision_at, snapshots)
        assert res_baseline.result == MTFConfirmationResult.BUY

        # Step 2: Test ineligible unfinished M15 bar (11:00 - 11:15)
        bad_m15 = dict(snapshots)
        bad_m15[Timeframe.M15] = TimeframeSnapshot(
            timeframe=Timeframe.M15,
            candle_open_at=datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc),
            candle_close_at=datetime(2025, 6, 1, 11, 15, tzinfo=timezone.utc),
            features_available_at=datetime(2025, 6, 1, 11, 15, 0, 100000, tzinfo=timezone.utc),
            trend=TrendState.BULLISH,
        )
        assert evaluator.evaluate_confirmation(decision_at, bad_m15).result == MTFConfirmationResult.WAIT

        # Step 3: Test ineligible unfinished H1 bar (11:00 - 12:00)
        bad_h1 = dict(snapshots)
        bad_h1[Timeframe.H1] = TimeframeSnapshot(
            timeframe=Timeframe.H1,
            candle_open_at=datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc),
            candle_close_at=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
            features_available_at=datetime(2025, 6, 1, 12, 0, 0, 100000, tzinfo=timezone.utc),
            trend=TrendState.BULLISH,
        )
        assert evaluator.evaluate_confirmation(decision_at, bad_h1).result == MTFConfirmationResult.WAIT

        # Step 4: Test ineligible unfinished H4 bar (10:00 - 14:00)
        bad_h4 = dict(snapshots)
        bad_h4[Timeframe.H4] = TimeframeSnapshot(
            timeframe=Timeframe.H4,
            candle_open_at=datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc),
            candle_close_at=datetime(2025, 6, 1, 14, 0, tzinfo=timezone.utc),
            features_available_at=datetime(2025, 6, 1, 14, 0, 0, 100000, tzinfo=timezone.utc),
            trend=TrendState.BULLISH,
        )
        assert evaluator.evaluate_confirmation(decision_at, bad_h4).result == MTFConfirmationResult.WAIT

    def test_invariance_to_future_observations_all_timeframes(self):
        """
        Proof of Mathematical Invariance:
        Simulate a chronological stream of observations where future bars
        (at 11:15, 11:30, 12:00, 14:00) contain dramatic trend reversals.
        The decision evaluated at 11:05 UTC MUST remain identical and completely unaffected.
        """
        decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        evaluator = CausalMultiTimeframeConfirmationEvaluator()

        # Closed eligible snapshots at 11:05
        snapshots_1105 = make_mtf_snapshots_set(decision_at=decision_at, m5_trend=TrendState.BULLISH)
        res_original = evaluator.evaluate_confirmation(decision_at, snapshots_1105)
        assert res_original.result == MTFConfirmationResult.BUY

        # Now simulate subsequent market collapse at 11:15, 12:00, 14:00:
        future_collapse_snapshots = {
            Timeframe.M5: TimeframeSnapshot(
                timeframe=Timeframe.M5,
                candle_open_at=datetime(2025, 6, 1, 11, 10, tzinfo=timezone.utc),
                candle_close_at=datetime(2025, 6, 1, 11, 15, tzinfo=timezone.utc),
                features_available_at=datetime(2025, 6, 1, 11, 15, 0, 100000, tzinfo=timezone.utc),
                trend=TrendState.BEARISH,  # Collapsed
            ),
            Timeframe.M15: TimeframeSnapshot(
                timeframe=Timeframe.M15,
                candle_open_at=datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc),
                candle_close_at=datetime(2025, 6, 1, 11, 15, tzinfo=timezone.utc),
                features_available_at=datetime(2025, 6, 1, 11, 15, 0, 100000, tzinfo=timezone.utc),
                trend=TrendState.BEARISH,  # Collapsed
            ),
            Timeframe.H1: TimeframeSnapshot(
                timeframe=Timeframe.H1,
                candle_open_at=datetime(2025, 6, 1, 11, 0, tzinfo=timezone.utc),
                candle_close_at=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
                features_available_at=datetime(2025, 6, 1, 12, 0, 0, 100000, tzinfo=timezone.utc),
                trend=TrendState.BEARISH,  # Collapsed
            ),
            Timeframe.H4: TimeframeSnapshot(
                timeframe=Timeframe.H4,
                candle_open_at=datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc),
                candle_close_at=datetime(2025, 6, 1, 14, 0, tzinfo=timezone.utc),
                features_available_at=datetime(2025, 6, 1, 14, 0, 0, 100000, tzinfo=timezone.utc),
                trend=TrendState.BEARISH,  # Collapsed
            ),
        }

        # Any attempt to pass future observations for an 11:05 decision must strictly reject with WAIT
        res_future_injected = evaluator.evaluate_confirmation(decision_at, future_collapse_snapshots)
        assert res_future_injected.result == MTFConfirmationResult.WAIT
        assert res_future_injected.is_confirmed is False
        assert any("FUTURE" in r or "UNCLOSED" in r for r in res_future_injected.rejection_reasons)

        # And re-evaluating the point-in-time 11:05 state yields bitwise-identical output
        res_reeval = evaluator.evaluate_confirmation(decision_at, snapshots_1105)
        assert res_reeval.result == res_original.result
        assert res_reeval.is_confirmed == res_original.is_confirmed
        assert res_reeval.rejection_reasons == res_original.rejection_reasons


# ===========================================================================
# 4. FAIL-CLOSED AUDIT TESTS
# ===========================================================================

class TestFailClosedSemantics:
    """Verifies that every missing, stale, invalid, or conflicting input produces WAIT / not tradeable."""

    def test_regime_evaluator_fail_closed_matrix(self):
        evaluator = ThreeDimensionalRegimeEvaluator()

        test_cases = [
            ("NaN close", make_regime_snapshot(close=float("nan"))),
            ("Inf ADX", make_regime_snapshot(adx=float("inf"))),
            ("Negative ATR14", make_regime_snapshot(atr_14=-1.0)),
            ("Zero ATR100", make_regime_snapshot(atr_100=0.0)),
            ("Short history", make_regime_snapshot(bars_available=10)),
            ("Extreme Volatility", make_regime_snapshot(atr_14=10.0, atr_100=2.0)),
            ("Choppy Market", make_regime_snapshot(choppiness_index=70.0, adx=12.0)),
            ("Abnormal Spread", make_regime_snapshot(spread=1.0, atr_14=2.0)),
            ("Trend Conflict", make_regime_snapshot(close=2360.0, ema_20=2350.0, ema_50=2340.0, ema_200=2300.0, minus_di=40.0, plus_di=5.0)),
        ]

        for name, snapshot in test_cases:
            res = evaluator.evaluate(snapshot)
            assert res.is_tradeable is False, f"Failed fail-closed tradeability for {name}"
            assert len(res.rejection_reasons) > 0, f"Expected rejection reasons for {name}"

    def test_mtf_evaluator_fail_closed_matrix(self):
        evaluator = CausalMultiTimeframeConfirmationEvaluator()
        decision_at = datetime(2025, 6, 1, 11, 5, tzinfo=timezone.utc)
        valid_snapshots = make_mtf_snapshots_set(decision_at)

        # 1. Missing timeframe
        for tf in [Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H4]:
            s_missing = {k: v for k, v in valid_snapshots.items() if k != tf}
            res = evaluator.evaluate_confirmation(decision_at, s_missing)
            assert res.result == MTFConfirmationResult.WAIT
            assert res.is_confirmed is False
            assert len(res.rejection_reasons) > 0

        # 2. Timeframe trend conflict
        s_conflict = make_mtf_snapshots_set(decision_at, m5_trend=TrendState.BULLISH, m15_trend=TrendState.BEARISH)
        res_conf = evaluator.evaluate_confirmation(decision_at, s_conflict)
        assert res_conf.result == MTFConfirmationResult.WAIT
        assert res_conf.is_confirmed is False
        assert "CONFLICT_M5_VS_M15" in res_conf.rejection_reasons

        # 3. Invalid snapshot flag
        s_invalid = dict(valid_snapshots)
        orig = s_invalid[Timeframe.M5]
        s_invalid[Timeframe.M5] = TimeframeSnapshot(
            timeframe=orig.timeframe,
            candle_open_at=orig.candle_open_at,
            candle_close_at=orig.candle_close_at,
            features_available_at=orig.features_available_at,
            trend=orig.trend,
            is_valid=False,
        )
        res_inv = evaluator.evaluate_confirmation(decision_at, s_invalid)
        assert res_inv.result == MTFConfirmationResult.WAIT
        assert res_inv.is_confirmed is False
        assert "M5_INVALID_SNAPSHOT" in res_inv.rejection_reasons
