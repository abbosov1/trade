"""
Phase 9: Real-Time Feed Health & Data Quality Monitor.
Implements the multi-state feed health state machine (HEALTHY, DEGRADED, STALE, DISCONNECTED, UNAVAILABLE, INVALID),
monitors latency, clock skew, sequence gaps, staleness, and enforces hysteresis-based recovery.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import logging
from typing import Callable, Deque, List, Optional
import uuid

from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthSnapshot,
    FeedHealthState,
    ForwardQuote,
)

logger = logging.getLogger(__name__)


class FeedHealthMonitor:
    """
    Monitors forward market-data stream health, latency, clock skew, and staleness.
    Transitions through HEALTHY, DEGRADED, STALE, DISCONNECTED states.
    """

    def __init__(
        self,
        source_id: str = "default_source",
        feed_session_id: str = "session_0",
        stale_threshold_seconds: float = 30.0,
        recovery_consecutive_quotes: int = 3,
        provenance: DataProvenance = DataProvenance.LOCAL_SIMULATION,
        on_state_change: Optional[Callable[[FeedHealthState, FeedHealthState, str], None]] = None,
    ):
        self.source_id = source_id
        self.feed_session_id = feed_session_id
        self.stale_threshold_seconds = stale_threshold_seconds
        self.recovery_consecutive_quotes = recovery_consecutive_quotes
        self.provenance = provenance
        self.on_state_change = on_state_change

        self._state: FeedHealthState = FeedHealthState.DISCONNECTED
        self._is_connected: bool = False
        self._last_observation_time: Optional[datetime] = None
        self._last_receipt_time: Optional[datetime] = None
        self._current_sequence: int = 0
        self._sequence_gaps: int = 0
        self._reconnect_count: int = 0
        self._invalid_quotes: int = 0
        self._dropped_duplicates: int = 0
        self._out_of_order_quotes: int = 0
        self._recent_latencies: Deque[float] = deque(maxlen=50)
        self._recent_clock_skews: Deque[float] = deque(maxlen=50)
        self._consecutive_valid: int = 0
        self._surge_active: bool = False
        self._spike_active: bool = False

    @property
    def state(self) -> FeedHealthState:
        return self._state

    def set_connected(self, connected: bool) -> None:
        """Update transport connection state."""
        self._is_connected = connected
        if not connected:
            self._transition_to(FeedHealthState.DISCONNECTED, "Transport socket/HTTP disconnected")
            self._consecutive_valid = 0
        elif self._state == FeedHealthState.DISCONNECTED:
            self._transition_to(FeedHealthState.DEGRADED, "Connected, awaiting fresh quotes")

    def register_reconnect(self, new_session_id: str) -> None:
        """Record a transport reconnection event."""
        self.feed_session_id = new_session_id
        self._reconnect_count += 1
        self._is_connected = True
        self._transition_to(FeedHealthState.DEGRADED, f"Reconnected (session {new_session_id})")
        self._consecutive_valid = 0

    def record_valid_quote(self, quote: ForwardQuote) -> None:
        """Record arrival of a verified, valid forward quote."""
        now = quote.receipt_timestamp
        self._last_observation_time = quote.provider_timestamp
        self._last_receipt_time = now

        if quote.provider_sequence is not None:
            self._current_sequence = quote.provider_sequence

        latency_ms = (quote.receipt_timestamp - quote.provider_timestamp).total_seconds() * 1000.0
        self._recent_latencies.append(latency_ms)

        skew_ms = (quote.receipt_timestamp - quote.provider_timestamp).total_seconds() * 1000.0
        self._recent_clock_skews.append(skew_ms)

        self._consecutive_valid += 1
        if self._consecutive_valid >= self.recovery_consecutive_quotes:
            if self._state != FeedHealthState.HEALTHY:
                self._transition_to(FeedHealthState.HEALTHY, f"{self.recovery_consecutive_quotes} consecutive valid quotes received")

    def record_invalid_quote(self, reason: str) -> None:
        """Record arrival of an invalid or rejected quote."""
        self._invalid_quotes += 1
        self._consecutive_valid = 0
        if self._state == FeedHealthState.HEALTHY:
            self._transition_to(FeedHealthState.DEGRADED, f"Invalid quote received: {reason}")

    def record_duplicate(self) -> None:
        """Record arrival of a duplicate quote."""
        self._dropped_duplicates += 1

    def record_out_of_order(self) -> None:
        """Record arrival of an out-of-order quote."""
        self._out_of_order_quotes += 1
        self._consecutive_valid = 0
        if self._state == FeedHealthState.HEALTHY:
            self._transition_to(FeedHealthState.DEGRADED, "Out-of-order observation received")

    def record_sequence_gap(self, expected: Optional[int], observed: Optional[int]) -> None:
        """Record detection of a sequence gap."""
        self._sequence_gaps += 1
        self._consecutive_valid = 0
        if self._state == FeedHealthState.HEALTHY:
            self._transition_to(FeedHealthState.DEGRADED, f"Sequence gap: expected {expected}, got {observed}")

    def set_surge_active(self, active: bool) -> None:
        self._surge_active = active

    def set_spike_active(self, active: bool) -> None:
        self._spike_active = active
        if active and self._state == FeedHealthState.HEALTHY:
            self._transition_to(FeedHealthState.DEGRADED, "Extreme price spike anomaly active")

    def check_staleness(self, current_time: Optional[datetime] = None) -> FeedHealthState:
        """
        Evaluates feed staleness against current time.
        If time since last valid quote exceeds threshold, transitions to STALE.
        """
        now = current_time or datetime.now(timezone.utc)
        if not self._is_connected:
            return self._state

        if self._last_observation_time is not None:
            age = (now - self._last_observation_time).total_seconds()
            if age > self.stale_threshold_seconds:
                if self._state not in (FeedHealthState.STALE, FeedHealthState.DISCONNECTED):
                    self._transition_to(
                        FeedHealthState.STALE,
                        f"Feed data age {age:.1f}s exceeded staleness threshold {self.stale_threshold_seconds}s"
                    )
                    self._consecutive_valid = 0

        return self._state

    def get_snapshot(self) -> FeedHealthSnapshot:
        """Generate point-in-time feed health snapshot."""
        now = datetime.now(timezone.utc)
        age = (now - self._last_observation_time).total_seconds() if self._last_observation_time else 0.0

        avg_lat = sum(self._recent_latencies) / len(self._recent_latencies) if self._recent_latencies else 0.0
        avg_skew = sum(self._recent_clock_skews) / len(self._recent_clock_skews) if self._recent_clock_skews else 0.0

        spread_status = "SURGE" if self._surge_active else ("SPIKE" if self._spike_active else "NORMAL")

        # Disconnected feed cannot claim live provenance
        effective_prov = self.provenance
        if (not self._is_connected or self._state == FeedHealthState.DISCONNECTED) and effective_prov == DataProvenance.LIVE_SOURCE:
            effective_prov = DataProvenance.DISPLAY_ONLY

        return FeedHealthSnapshot(
            state=self._state,
            source_id=self.source_id,
            feed_session_id=self.feed_session_id,
            is_connected=self._is_connected,
            last_observation_timestamp=self._last_observation_time,
            last_receipt_timestamp=self._last_receipt_time,
            data_age_seconds=age,
            receipt_latency_ms=avg_lat,
            clock_skew_ms=avg_skew,
            current_sequence=self._current_sequence,
            sequence_gaps=self._sequence_gaps,
            reconnect_count=self._reconnect_count,
            invalid_quote_count=self._invalid_quotes,
            dropped_duplicates_count=self._dropped_duplicates,
            out_of_order_count=self._out_of_order_quotes,
            spread_status=spread_status,
            surge_active=self._surge_active,
            spike_anomaly_active=self._spike_active,
            provenance=effective_prov,
        )

    def _transition_to(self, new_state: FeedHealthState, reason: str) -> None:
        if self._state != new_state:
            old_state = self._state
            self._state = new_state
            logger.info(f"Feed health transition: {old_state.value} -> {new_state.value} ({reason})")
            if self.on_state_change:
                try:
                    self.on_state_change(old_state, new_state, reason)
                except Exception as e:
                    logger.error(f"Error in on_state_change callback: {e}")
