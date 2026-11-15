"""
Phase 5 Intelligent Signal & Risk Management Engine.
Milestone 1: Causal Multi-Timeframe Confirmation Evaluator.

Enforces strict causal point-in-time multi-timeframe alignment across M5, M15, H1, H4:
- Mandatory causal inequality: candle_close_at <= features_available_at <= decision_at
- Per-timeframe maximum staleness thresholds
- Explicit rejection of unfinished or future candles (no-lookahead guarantee)
- Deterministic directional confirmation rules:
  - BUY requires: M5 Bullish, M15 Bullish, H1 Bullish, H4 Bullish (or Neutral)
  - SELL requires: M5 Bearish, M15 Bearish, H1 Bearish, H4 Bearish (or Neutral)
  - Any conflict, neutral lower timeframe, invalidity, or staleness yields WAIT (fail-closed).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Dict, Iterable, List, Optional, Union

from backend.app.quant.signals.regime_evaluator import TrendState


class Timeframe(str, Enum):
    """Supported timeframes for multi-timeframe confirmation."""
    M5 = "M5"
    M15 = "M15"
    H1 = "H1"
    H4 = "H4"


class MTFConfirmationResult(str, Enum):
    """Result of causal multi-timeframe trend confirmation."""
    BUY = "BUY"
    SELL = "SELL"
    WAIT = "WAIT"


@dataclass(frozen=True)
class TimeframeSnapshot:
    """
    Point-in-time trend state and temporal metadata for a single timeframe bar.
    All timestamps must be timezone-aware UTC datetimes.
    """
    timeframe: Timeframe
    candle_open_at: datetime
    candle_close_at: datetime
    features_available_at: datetime
    trend: TrendState
    is_valid: bool = True
    bars_available: int = 200
    rejection_reasons: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class MTFConfirmationConfig:
    """
    Configurable parameters and staleness thresholds for causal MTF confirmation.
    Default values represent initial experimental hypotheses, not validated edges.
    """
    version: str = "v1.0.0"

    # Per-timeframe maximum staleness in seconds
    max_staleness_m5_seconds: float = 900.0       # 15 minutes (3 x M5 bars)
    max_staleness_m15_seconds: float = 2700.0     # 45 minutes (3 x M15 bars)
    max_staleness_h1_seconds: float = 10800.0     # 3 hours (3 x H1 bars)
    max_staleness_h4_seconds: float = 43200.0     # 12 hours (3 x H4 bars)

    min_bars_required: int = 200
    processing_delay_seconds: float = 0.1         # Configurable assumed processing delay (100 ms)
    allow_neutral_h4: bool = True                 # Whether NEUTRAL H4 context permits trade confirmation

    def get_max_staleness(self, tf: Timeframe) -> float:
        """Return the maximum staleness threshold in seconds for a given timeframe."""
        if tf == Timeframe.M5:
            return self.max_staleness_m5_seconds
        elif tf == Timeframe.M15:
            return self.max_staleness_m15_seconds
        elif tf == Timeframe.H1:
            return self.max_staleness_h1_seconds
        elif tf == Timeframe.H4:
            return self.max_staleness_h4_seconds
        raise ValueError(f"Unknown timeframe: {tf}")


@dataclass(frozen=True)
class MTFConfirmationOutput:
    """
    Deterministic output of causal multi-timeframe confirmation evaluation.
    """
    decision_at: datetime
    result: MTFConfirmationResult
    is_confirmed: bool
    snapshots: Dict[Timeframe, TimeframeSnapshot]
    rejection_reasons: List[str]
    config_version: str


class CausalMultiTimeframeConfirmationEvaluator:
    """
    Evaluates multi-timeframe directional alignment across M5, M15, H1, and H4.
    Strictly causal, zero-lookahead, and fail-closed.
    """

    REQUIRED_TIMEFRAMES = (Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H4)

    def __init__(self, config: Optional[MTFConfirmationConfig] = None):
        self.config = config or MTFConfirmationConfig()

    def evaluate_confirmation(
        self,
        decision_at: datetime,
        snapshots: Union[Dict[Timeframe, TimeframeSnapshot], Iterable[TimeframeSnapshot]],
        proposed_direction: Optional[Union[str, int, MTFConfirmationResult]] = None,
    ) -> MTFConfirmationOutput:
        """
        Evaluate causal multi-timeframe trend confirmation at point-in-time decision_at.

        Parameters:
        - decision_at: Exact point-in-time timestamp of trade decision (timezone-aware UTC).
        - snapshots: Mapping or collection of TimeframeSnapshot objects.
        - proposed_direction: Optional trade intent ("BUY", "SELL", +1, -1, or MTFConfirmationResult).

        Returns:
        - MTFConfirmationOutput with result (BUY, SELL, or WAIT) and explicit rejection reasons.
        """
        rejection_reasons: List[str] = []
        snapshots_map: Dict[Timeframe, TimeframeSnapshot] = {}

        # 1. Parse and validate snapshot collection
        if isinstance(snapshots, dict):
            snapshots_map = dict(snapshots)
        else:
            seen_timeframes = set()
            for s in snapshots:
                if s.timeframe in seen_timeframes:
                    rejection_reasons.append(f"DUPLICATE_TIMEFRAME_SNAPSHOT_{s.timeframe.value}")
                seen_timeframes.add(s.timeframe)
                snapshots_map[s.timeframe] = s

        # 2. Validate decision timestamp
        if decision_at.tzinfo is None or decision_at.tzinfo.utcoffset(decision_at) is None:
            rejection_reasons.append("DECISION_TIMEZONE_NAIVE")
            return MTFConfirmationOutput(
                decision_at=decision_at,
                result=MTFConfirmationResult.WAIT,
                is_confirmed=False,
                snapshots=snapshots_map,
                rejection_reasons=rejection_reasons,
                config_version=self.config.version,
            )

        # 3. Completeness check: all 4 required timeframes must be present
        for tf in self.REQUIRED_TIMEFRAMES:
            if tf not in snapshots_map:
                rejection_reasons.append(f"MISSING_TIMEFRAME_{tf.value}")

        # 4. Strict Temporal & Causal Validation for each timeframe
        for tf, snapshot in sorted(snapshots_map.items(), key=lambda x: x[0].value):
            prefix = tf.value

            # Timezone awareness
            for ts_name, ts_val in [
                ("OPEN", snapshot.candle_open_at),
                ("CLOSE", snapshot.candle_close_at),
                ("FEATURE_AVAILABILITY", snapshot.features_available_at),
            ]:
                if ts_val.tzinfo is None or ts_val.tzinfo.utcoffset(ts_val) is None:
                    rejection_reasons.append(f"{prefix}_TIMEZONE_NAIVE_{ts_name}")

            # Candle boundaries
            if snapshot.candle_open_at >= snapshot.candle_close_at:
                rejection_reasons.append(f"{prefix}_INVALID_CANDLE_BOUNDARIES")

            # Causal order: candle_close_at <= features_available_at
            if snapshot.candle_close_at > snapshot.features_available_at:
                rejection_reasons.append(f"{prefix}_NON_CAUSAL_FEATURE_AVAILABILITY")

            # Processing delay assumption
            if self.config.processing_delay_seconds > 0:
                min_available_at = snapshot.candle_close_at + timedelta(seconds=self.config.processing_delay_seconds - 1e-9)
                if snapshot.features_available_at < min_available_at:
                    rejection_reasons.append(f"{prefix}_INSUFFICIENT_PROCESSING_DELAY")

            # Point-in-time causal availability: features_available_at <= decision_at
            if snapshot.features_available_at > decision_at:
                rejection_reasons.append(f"{prefix}_FUTURE_FEATURE_TIMESTAMP")

            # Closed candle guarantee: candle_close_at <= decision_at
            if snapshot.candle_close_at > decision_at:
                rejection_reasons.append(f"{prefix}_UNCLOSED_CANDLE_TIMESTAMP")

            # Freshness / Staleness check
            staleness_sec = (decision_at - snapshot.candle_close_at).total_seconds()
            if staleness_sec < 0:
                # Candle closes in future relative to decision
                rejection_reasons.append(f"{prefix}_FUTURE_CANDLE_CLOSE")
            elif staleness_sec > self.config.get_max_staleness(tf):
                rejection_reasons.append(f"STALE_{prefix}")

            # History & Indicator Validity
            if not snapshot.is_valid:
                rejection_reasons.append(f"{prefix}_INVALID_SNAPSHOT")
            if snapshot.trend == TrendState.UNCERTAIN:
                rejection_reasons.append(f"{prefix}_TREND_UNCERTAIN")
            if snapshot.bars_available < self.config.min_bars_required:
                rejection_reasons.append(f"INSUFFICIENT_HISTORY_{prefix}")

            # Include any snapshot-level internal rejection reasons
            if snapshot.rejection_reasons:
                rejection_reasons.extend(snapshot.rejection_reasons)

        # Fail-closed if any validation or temporal defects exist
        if rejection_reasons:
            return MTFConfirmationOutput(
                decision_at=decision_at,
                result=MTFConfirmationResult.WAIT,
                is_confirmed=False,
                snapshots=snapshots_map,
                rejection_reasons=rejection_reasons,
                config_version=self.config.version,
            )

        # 5. Normalize Proposed Direction if provided
        normalized_direction: Optional[str] = None
        if proposed_direction is not None:
            if isinstance(proposed_direction, int):
                normalized_direction = "BUY" if proposed_direction > 0 else ("SELL" if proposed_direction < 0 else None)
            elif isinstance(proposed_direction, (str, MTFConfirmationResult)):
                dir_str = str(proposed_direction).upper()
                if "BUY" in dir_str or dir_str == "1":
                    normalized_direction = "BUY"
                elif "SELL" in dir_str or dir_str == "-1":
                    normalized_direction = "SELL"
                elif "WAIT" in dir_str:
                    normalized_direction = "WAIT"

        # 6. Directional Trend Alignment Evaluation
        m5_trend = snapshots_map[Timeframe.M5].trend
        m15_trend = snapshots_map[Timeframe.M15].trend
        h1_trend = snapshots_map[Timeframe.H1].trend
        h4_trend = snapshots_map[Timeframe.H4].trend

        # Base trigger requires non-neutral M5 trend
        if m5_trend == TrendState.NEUTRAL:
            rejection_reasons.append("M5_TREND_NEUTRAL")
            return MTFConfirmationOutput(
                decision_at=decision_at,
                result=MTFConfirmationResult.WAIT,
                is_confirmed=False,
                snapshots=snapshots_map,
                rejection_reasons=rejection_reasons,
                config_version=self.config.version,
            )

        # Evaluate BUY alignment
        if m5_trend == TrendState.BULLISH:
            if normalized_direction == "SELL":
                rejection_reasons.append("PROPOSED_DIRECTION_MISMATCH")
            if m15_trend == TrendState.BEARISH:
                rejection_reasons.append("CONFLICT_M5_VS_M15")
            elif m15_trend != TrendState.BULLISH:
                rejection_reasons.append("M15_NOT_BULLISH")

            if h1_trend == TrendState.BEARISH:
                rejection_reasons.append("CONFLICT_M5_VS_H1")
            elif h1_trend != TrendState.BULLISH:
                rejection_reasons.append("H1_NOT_BULLISH")

            if h4_trend == TrendState.BEARISH:
                rejection_reasons.append("CONFLICT_M5_VS_H4")
            elif h4_trend == TrendState.NEUTRAL:
                if not self.config.allow_neutral_h4:
                    rejection_reasons.append("H4_NOT_BULLISH")
            elif h4_trend != TrendState.BULLISH:
                rejection_reasons.append("H4_NOT_BULLISH")

            if not rejection_reasons:
                return MTFConfirmationOutput(
                    decision_at=decision_at,
                    result=MTFConfirmationResult.BUY,
                    is_confirmed=True,
                    snapshots=snapshots_map,
                    rejection_reasons=[],
                    config_version=self.config.version,
                )

        # Evaluate SELL alignment
        elif m5_trend == TrendState.BEARISH:
            if normalized_direction == "BUY":
                rejection_reasons.append("PROPOSED_DIRECTION_MISMATCH")
            if m15_trend == TrendState.BULLISH:
                rejection_reasons.append("CONFLICT_M5_VS_M15")
            elif m15_trend != TrendState.BEARISH:
                rejection_reasons.append("M15_NOT_BEARISH")

            if h1_trend == TrendState.BULLISH:
                rejection_reasons.append("CONFLICT_M5_VS_H1")
            elif h1_trend != TrendState.BEARISH:
                rejection_reasons.append("H1_NOT_BEARISH")

            if h4_trend == TrendState.BULLISH:
                rejection_reasons.append("CONFLICT_M5_VS_H4")
            elif h4_trend == TrendState.NEUTRAL:
                if not self.config.allow_neutral_h4:
                    rejection_reasons.append("H4_NOT_BEARISH")
            elif h4_trend != TrendState.BEARISH:
                rejection_reasons.append("H4_NOT_BEARISH")

            if not rejection_reasons:
                return MTFConfirmationOutput(
                    decision_at=decision_at,
                    result=MTFConfirmationResult.SELL,
                    is_confirmed=True,
                    snapshots=snapshots_map,
                    rejection_reasons=[],
                    config_version=self.config.version,
                )

        # If we reach here, conditions were not met
        return MTFConfirmationOutput(
            decision_at=decision_at,
            result=MTFConfirmationResult.WAIT,
            is_confirmed=False,
            snapshots=snapshots_map,
            rejection_reasons=rejection_reasons,
            config_version=self.config.version,
        )
