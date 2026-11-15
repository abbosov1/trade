"""
Phase 5 Intelligent Signal & Risk Management Engine.
Milestone 1: Three-Dimensional Market Regime Evaluator.

Provides point-in-time, causal evaluation of market conditions across three
independent dimensions:
1. TrendState (BULLISH, BEARISH, NEUTRAL, UNCERTAIN)
2. VolatilityState (LOW, NORMAL, EXPANDING, EXTREME, UNKNOWN)
3. MarketQuality (set of explicit conditions: ACCEPTABLE, CHOPPY, ABNORMAL_SPREAD,
   STALE_DATA, CONFLICTING, INVALID_INPUT, INSUFFICIENT_HISTORY)

Implements deterministic hysteresis for regime transitions, strict input validation,
zero-range protection, and fail-closed trade eligibility semantics.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import FrozenSet, List, Optional, Set


class TrendState(str, Enum):
    """Directional trend state determined causally from technical indicators."""
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    UNCERTAIN = "UNCERTAIN"


class VolatilityState(str, Enum):
    """Volatility state determined by the ratio of short-term to baseline ATR."""
    LOW = "LOW"
    NORMAL = "NORMAL"
    EXPANDING = "EXPANDING"
    EXTREME = "EXTREME"
    UNKNOWN = "UNKNOWN"


class MarketQuality(str, Enum):
    """Orthogonal quality flags indicating data integrity and trading conditions."""
    ACCEPTABLE = "ACCEPTABLE"
    CHOPPY = "CHOPPY"
    ABNORMAL_SPREAD = "ABNORMAL_SPREAD"
    STALE_DATA = "STALE_DATA"
    CONFLICTING = "CONFLICTING"
    INVALID_INPUT = "INVALID_INPUT"
    INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"


@dataclass(frozen=True)
class RegimeIndicatorsSnapshot:
    """
    Point-in-time snapshot of technical indicators required for regime evaluation.
    All fields represent causally computed values from closed bars at or before timestamp.
    """
    timestamp: datetime
    close: float
    ema_20: float
    ema_50: float
    ema_200: float
    adx: float
    plus_di: float
    minus_di: float
    atr_14: float
    atr_100: float
    choppiness_index: float
    spread: float
    bars_available: int = 200


@dataclass(frozen=True)
class RegimeEvaluatorConfig:
    """
    Configurable quantitative thresholds and parameters for regime evaluation.
    Default values represent initial experimental hypotheses, not validated trading edges.
    """
    version: str = "v1.0.0"

    # Trend thresholds
    ema_deadband_pts: float = 1.0  # Deadband in price units (USD for XAU/USD)
    adx_trend_threshold: float = 25.0  # ADX threshold for strong directional trend
    di_spread_min: float = 2.0  # Minimum difference between +DI and -DI to avoid whipsaws
    di_conflict_threshold: float = 5.0  # Difference threshold when DI opposes EMA stack

    # Volatility thresholds (ATR14 / ATR100)
    vol_ratio_low: float = 0.75
    vol_ratio_expanding: float = 1.30
    vol_ratio_extreme: float = 2.00

    # Choppiness and hysteresis
    choppiness_entry_threshold: float = 61.8  # CI >= 61.8 indicates choppy market
    adx_choppy_threshold: float = 20.0  # ADX < 20 indicates weak directional movement
    choppiness_exit_threshold: float = 55.0  # CI < 55.0 required to exit choppy regime
    adx_exit_threshold: float = 22.0  # ADX > 22.0 required to exit choppy regime
    choppiness_exit_consecutive_bars: int = 2  # Number of consecutive clean bars to exit

    # Market quality thresholds
    spread_atr_ratio_threshold: float = 0.15  # spread / ATR14 > 15% is abnormal spread
    min_bars_required: int = 200  # Minimum bar history for valid 200 EMA
    max_staleness_seconds: float = 900.0  # Default 15 minutes for M5


@dataclass(frozen=True)
class RegimeHysteresisState:
    """
    Immutable state for tracking hysteresis across consecutive evaluations.
    Passed explicitly between evaluations to eliminate hidden mutable state.
    """
    in_choppy_regime: bool = False
    consecutive_clean_bars: int = 0


@dataclass(frozen=True)
class RegimeEvaluationResult:
    """
    Deterministic result of point-in-time 3D market regime evaluation.
    """
    timestamp: datetime
    trend: TrendState
    volatility: VolatilityState
    quality: FrozenSet[MarketQuality]
    volatility_ratio: Optional[float]
    rejection_reasons: List[str]
    next_hysteresis_state: RegimeHysteresisState
    is_valid: bool
    is_tradeable: bool
    config_version: str


class ThreeDimensionalRegimeEvaluator:
    """
    Evaluates market regime across three orthogonal dimensions:
    1. Trend
    2. Volatility
    3. Market Quality

    All evaluations are deterministic, point-in-time, and fail-closed.
    """

    def __init__(self, config: Optional[RegimeEvaluatorConfig] = None):
        self.config = config or RegimeEvaluatorConfig()

    def evaluate(
        self,
        indicators: RegimeIndicatorsSnapshot,
        hysteresis: Optional[RegimeHysteresisState] = None,
        as_of: Optional[datetime] = None,
    ) -> RegimeEvaluationResult:
        """
        Evaluate regime from indicators snapshot with optional prior hysteresis state.

        Parameters:
        - indicators: Point-in-time technical indicator snapshot.
        - hysteresis: Prior hysteresis state (defaults to clean/default state if None).
        - as_of: Optional decision/evaluation timestamp for staleness validation.

        Returns:
        - RegimeEvaluationResult containing 3D states, quality flags, and next hysteresis state.
        """
        current_hysteresis = hysteresis or RegimeHysteresisState()
        rejection_reasons: List[str] = []
        quality_flags: Set[MarketQuality] = set()
        is_valid = True

        # 1. Input Validation: Timezone Awareness
        if indicators.timestamp.tzinfo is None or indicators.timestamp.tzinfo.utcoffset(indicators.timestamp) is None:
            rejection_reasons.append("TIMEZONE_NAIVE_TIMESTAMP")
            quality_flags.add(MarketQuality.INVALID_INPUT)
            is_valid = False

        if as_of is not None:
            if as_of.tzinfo is None or as_of.tzinfo.utcoffset(as_of) is None:
                rejection_reasons.append("TIMEZONE_NAIVE_AS_OF")
                quality_flags.add(MarketQuality.INVALID_INPUT)
                is_valid = False
            elif is_valid:
                delta_sec = (as_of - indicators.timestamp).total_seconds()
                if delta_sec < 0:
                    rejection_reasons.append("FUTURE_INDICATOR_TIMESTAMP")
                    quality_flags.add(MarketQuality.INVALID_INPUT)
                    is_valid = False
                elif delta_sec > self.config.max_staleness_seconds:
                    rejection_reasons.append("STALE_DATA")
                    quality_flags.add(MarketQuality.STALE_DATA)
                    is_valid = False

        # 2. Input Validation: Finite Numeric Values
        numeric_fields = {
            "close": indicators.close,
            "ema_20": indicators.ema_20,
            "ema_50": indicators.ema_50,
            "ema_200": indicators.ema_200,
            "adx": indicators.adx,
            "plus_di": indicators.plus_di,
            "minus_di": indicators.minus_di,
            "atr_14": indicators.atr_14,
            "atr_100": indicators.atr_100,
            "choppiness_index": indicators.choppiness_index,
            "spread": indicators.spread,
        }
        for name, val in numeric_fields.items():
            if not math.isfinite(val):
                rejection_reasons.append(f"NON_FINITE_{name.upper()}")
                quality_flags.add(MarketQuality.INVALID_INPUT)
                is_valid = False

        # 3. Input Validation: History Length & Minimum Required Bars
        if indicators.bars_available < self.config.min_bars_required:
            rejection_reasons.append("INSUFFICIENT_HISTORY")
            quality_flags.add(MarketQuality.INSUFFICIENT_HISTORY)
            is_valid = False

        # 4. Input Validation: Spread & ATR non-negativity
        if math.isfinite(indicators.spread) and indicators.spread < 0:
            rejection_reasons.append("NEGATIVE_SPREAD")
            quality_flags.add(MarketQuality.INVALID_INPUT)
            is_valid = False

        if math.isfinite(indicators.atr_14) and indicators.atr_14 <= 0:
            rejection_reasons.append("ZERO_OR_NEGATIVE_ATR_14")
            quality_flags.add(MarketQuality.INVALID_INPUT)
            is_valid = False

        if math.isfinite(indicators.atr_100) and indicators.atr_100 <= 0:
            rejection_reasons.append("ZERO_OR_NEGATIVE_ATR_100")
            quality_flags.add(MarketQuality.INVALID_INPUT)
            is_valid = False

        # 5. Volatility State Evaluation
        volatility_state: VolatilityState
        volatility_ratio: Optional[float] = None

        if not is_valid or indicators.atr_100 <= 0 or not math.isfinite(indicators.atr_14) or not math.isfinite(indicators.atr_100):
            volatility_state = VolatilityState.UNKNOWN
            volatility_ratio = None
        else:
            volatility_ratio = indicators.atr_14 / indicators.atr_100
            if volatility_ratio < self.config.vol_ratio_low:
                volatility_state = VolatilityState.LOW
            elif volatility_ratio <= self.config.vol_ratio_expanding:
                volatility_state = VolatilityState.NORMAL
            elif volatility_ratio <= self.config.vol_ratio_extreme:
                volatility_state = VolatilityState.EXPANDING
            else:
                volatility_state = VolatilityState.EXTREME
                rejection_reasons.append("EXTREME_VOLATILITY")

        # 6. Trend State Evaluation
        trend_state: TrendState
        if not is_valid:
            trend_state = TrendState.UNCERTAIN
        else:
            d = self.config.ema_deadband_pts
            c = indicators.close
            e20 = indicators.ema_20
            e50 = indicators.ema_50
            e200 = indicators.ema_200
            p_di = indicators.plus_di
            m_di = indicators.minus_di

            # Strictly deadbanded EMA ordering
            is_ema_bullish = (c > e20 + d) and (e20 > e50 + d) and (e50 > e200 + d)
            is_ema_bearish = (c < e20 - d) and (e20 < e50 - d) and (e50 < e200 - d)

            # Directional Movement confirmation
            is_di_bullish = p_di > m_di + self.config.di_spread_min
            is_di_bearish = m_di > p_di + self.config.di_spread_min

            # Conflicting signals
            is_di_conflicting_bull = is_ema_bullish and (m_di > p_di + self.config.di_conflict_threshold)
            is_di_conflicting_bear = is_ema_bearish and (p_di > m_di + self.config.di_conflict_threshold)
            is_macro_conflicting = (e20 > e50 + d) and (c < e200 - d)

            if is_di_conflicting_bull or is_di_conflicting_bear or is_macro_conflicting:
                trend_state = TrendState.UNCERTAIN
                quality_flags.add(MarketQuality.CONFLICTING)
                rejection_reasons.append("CONFLICTING_TREND_INDICATORS")
            elif is_ema_bullish and is_di_bullish:
                trend_state = TrendState.BULLISH
            elif is_ema_bearish and is_di_bearish:
                trend_state = TrendState.BEARISH
            else:
                trend_state = TrendState.NEUTRAL

        # 7. Choppiness & Hysteresis State Transition
        next_in_choppy = current_hysteresis.in_choppy_regime
        next_clean_bars = current_hysteresis.consecutive_clean_bars

        if is_valid:
            ci = indicators.choppiness_index
            adx = indicators.adx

            is_choppy_entry = (ci >= self.config.choppiness_entry_threshold) and (adx < self.config.adx_choppy_threshold)
            is_clean_exit = (ci < self.config.choppiness_exit_threshold) and (adx > self.config.adx_exit_threshold)

            if current_hysteresis.in_choppy_regime:
                if is_clean_exit:
                    next_clean_bars = current_hysteresis.consecutive_clean_bars + 1
                    if next_clean_bars >= self.config.choppiness_exit_consecutive_bars:
                        next_in_choppy = False
                        next_clean_bars = 0
                else:
                    next_clean_bars = 0
                    next_in_choppy = True
            else:
                if is_choppy_entry:
                    next_in_choppy = True
                    next_clean_bars = 0
                else:
                    next_clean_bars = 0

            if next_in_choppy:
                quality_flags.add(MarketQuality.CHOPPY)
                rejection_reasons.append("CHOPPY_MARKET")

        next_hysteresis = RegimeHysteresisState(
            in_choppy_regime=next_in_choppy,
            consecutive_clean_bars=next_clean_bars,
        )

        # 8. Spread Friction Quality Flag
        if is_valid and math.isfinite(indicators.spread) and indicators.atr_14 > 0:
            spread_ratio = indicators.spread / indicators.atr_14
            if spread_ratio > self.config.spread_atr_ratio_threshold:
                quality_flags.add(MarketQuality.ABNORMAL_SPREAD)
                rejection_reasons.append("ABNORMAL_SPREAD")

        # 9. Quality Flag Aggregation
        disqualifying_flags = {
            MarketQuality.CHOPPY,
            MarketQuality.ABNORMAL_SPREAD,
            MarketQuality.STALE_DATA,
            MarketQuality.CONFLICTING,
            MarketQuality.INVALID_INPUT,
            MarketQuality.INSUFFICIENT_HISTORY,
        }
        if not quality_flags.intersection(disqualifying_flags):
            quality_flags.add(MarketQuality.ACCEPTABLE)

        # 10. Trade Eligibility Synthesis (Strict Fail-Closed)
        is_tradeable = (
            is_valid
            and (MarketQuality.ACCEPTABLE in quality_flags)
            and (trend_state in (TrendState.BULLISH, TrendState.BEARISH))
            and (volatility_state in (VolatilityState.LOW, VolatilityState.NORMAL, VolatilityState.EXPANDING))
        )

        return RegimeEvaluationResult(
            timestamp=indicators.timestamp,
            trend=trend_state,
            volatility=volatility_state,
            quality=frozenset(quality_flags),
            volatility_ratio=volatility_ratio,
            rejection_reasons=rejection_reasons,
            next_hysteresis_state=next_hysteresis,
            is_valid=is_valid,
            is_tradeable=is_tradeable,
            config_version=self.config.version,
        )
