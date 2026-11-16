"""
Phase 5 Milestone 5: Deterministic Causal Spread-Surge Protection.
Monitors executable bid/ask spreads against a causal rolling median baseline
with hysteresis triggers and recovery conditions.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import statistics
from typing import Deque, List, Optional, Tuple


class SpreadSurgeError(Exception):
    """Raised when quote feed violates integrity during spread surge evaluation."""
    pass


@dataclass(frozen=True)
class SpreadSurgeConfig:
    """Configuration for causal spread surge detection."""
    spread_multiplier: float = 2.0           # Spread expansion factor over baseline
    lookback_samples: int = 60               # Maximum historical samples in rolling baseline
    min_samples_required: int = 20           # Minimum observations required to form a valid baseline
    absolute_spread_floor: float = 0.20       # Absolute minimum spread baseline in USD/oz for XAU/USD
    consecutive_triggers: int = 2            # Consecutive elevated spreads required to activate surge
    consecutive_recoveries: int = 3          # Consecutive normal spreads required to clear surge
    max_quote_staleness_seconds: float = 5.0 # Maximum quote age allowed before fail-closed abort


@dataclass(frozen=True)
class SpreadObservation:
    """Historical point-in-time spread observation."""
    spread: float
    timestamp: datetime


@dataclass(frozen=True)
class SpreadSurgeEvaluationResult:
    """Result of causal spread surge evaluation."""
    is_surge_active: bool
    current_spread: float
    baseline_spread: float
    expansion_ratio: float
    threshold_spread: float
    samples_count: int
    trigger_counter: int
    recovery_counter: int
    reason: Optional[str]


class SpreadSurgeDetector:
    """
    Causal, point-in-time spread surge detector.
    Tracks historical executable spreads, computes causal rolling median baseline,
    and applies two-way hysteresis to prevent flapping around news volatility.
    """

    def __init__(self, config: Optional[SpreadSurgeConfig] = None):
        self.config = config or SpreadSurgeConfig()
        self._history: Deque[SpreadObservation] = deque(maxlen=self.config.lookback_samples)
        self._is_active: bool = False
        self._consecutive_elevated: int = 0
        self._consecutive_normal: int = 0

    @property
    def is_active(self) -> bool:
        """Current surge state."""
        return self._is_active

    @property
    def samples_count(self) -> int:
        """Number of observations currently in rolling baseline."""
        return len(self._history)

    def calculate_baseline(self) -> Optional[float]:
        """
        Computes causal rolling median baseline spread with absolute floor.
        Returns None if insufficient samples are present.
        """
        if len(self._history) < self.config.min_samples_required:
            return None

        spreads = [obs.spread for obs in self._history]
        median_spread = statistics.median(spreads)
        return max(float(median_spread), self.config.absolute_spread_floor)

    def evaluate_quote(
        self,
        bid: float,
        ask: float,
        quote_timestamp: datetime,
        as_of_time: Optional[datetime] = None,
    ) -> SpreadSurgeEvaluationResult:
        """
        Evaluates an inbound executable quote against the causal baseline.
        If the quote passes validation, updates rolling state with strict causality.
        """
        now_utc = as_of_time or datetime.now(timezone.utc)

        # 1. Quote Timezone & Staleness Validation
        if quote_timestamp.tzinfo is None:
            raise SpreadSurgeError("Quote timestamp must be timezone-aware UTC")

        q_utc = quote_timestamp.astimezone(timezone.utc)
        age = (now_utc - q_utc).total_seconds()
        if age > self.config.max_quote_staleness_seconds:
            raise SpreadSurgeError(
                f"Quote is stale: age={age:.2f}s > max={self.config.max_quote_staleness_seconds:.1f}s"
            )
        if age < -1.0:
            raise SpreadSurgeError(f"Future quote timestamp rejected: quote={q_utc} > now={now_utc}")

        # 2. Crossed Quote Validation
        if ask <= bid:
            raise SpreadSurgeError(f"Crossed or non-positive spread quote: bid={bid}, ask={ask}")

        current_spread = round(ask - bid, 4)

        # 3. Compute Baseline from PRIOR samples (Strict Causality!)
        baseline = self.calculate_baseline()

        if baseline is None:
            # Insufficient samples: Record sample and fail-closed or warm up
            self._history.append(SpreadObservation(spread=current_spread, timestamp=q_utc))
            return SpreadSurgeEvaluationResult(
                is_surge_active=False,
                current_spread=current_spread,
                baseline_spread=self.config.absolute_spread_floor,
                expansion_ratio=1.0,
                threshold_spread=self.config.absolute_spread_floor * self.config.spread_multiplier,
                samples_count=len(self._history),
                trigger_counter=self._consecutive_elevated,
                recovery_counter=self._consecutive_normal,
                reason=f"Warming up baseline ({len(self._history)}/{self.config.min_samples_required} samples)",
            )

        threshold = baseline * self.config.spread_multiplier
        ratio = round(current_spread / baseline, 2)

        # 4. Hysteresis State Machine
        if current_spread > threshold:
            self._consecutive_elevated += 1
            self._consecutive_normal = 0
            if self._consecutive_elevated >= self.config.consecutive_triggers:
                self._is_active = True
        else:
            self._consecutive_normal += 1
            self._consecutive_elevated = 0
            if self._consecutive_normal >= self.config.consecutive_recoveries:
                self._is_active = False

        # 5. Append observation to history for FUTURE calculations
        self._history.append(SpreadObservation(spread=current_spread, timestamp=q_utc))

        reason = None
        if self._is_active:
            reason = f"Spread expanded {ratio:.1f}x baseline ({current_spread:.2f} > {threshold:.2f} USD/oz)"

        return SpreadSurgeEvaluationResult(
            is_surge_active=self._is_active,
            current_spread=current_spread,
            baseline_spread=round(baseline, 4),
            expansion_ratio=ratio,
            threshold_spread=round(threshold, 4),
            samples_count=len(self._history),
            trigger_counter=self._consecutive_elevated,
            recovery_counter=self._consecutive_normal,
            reason=reason,
        )

    def reset(self) -> None:
        """Resets detector state and history."""
        self._history.clear()
        self._is_active = False
        self._consecutive_elevated = 0
        self._consecutive_normal = 0
