"""
Phase 9: Forward Observation Deduplicator & Monotonic Sequence Tracker.
Enforces idempotent ingestion, prevents state regression from out-of-order observations,
detects feed sequence gaps, and cleanly isolates distinct feed sessions.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Deque, Dict, Optional, Set

from backend.app.market_data.forward.models import ForwardQuote


@dataclass(frozen=True)
class DeduplicationResult:
    """Outcome of deduplication and sequence evaluation."""
    is_duplicate: bool
    is_out_of_order: bool
    is_sequence_gap: bool
    expected_sequence: Optional[int] = None
    observed_sequence: Optional[int] = None
    reason: Optional[str] = None


class ObservationDeduplicator:
    """
    Stateful deduplicator and sequence tracker for forward market observations.
    Scoped by instrument symbol and feed session identifier.
    """

    def __init__(self, fingerprint_window_size: int = 5000):
        self.fingerprint_window_size = fingerprint_window_size
        # Map: session_id -> last_seen_sequence
        self._last_sequence_by_session: Dict[str, int] = {}
        # Map: session_id -> last_provider_timestamp
        self._last_timestamp_by_session: Dict[str, datetime] = {}
        # Bounded deque and set for content fingerprint deduplication
        self._fingerprints_deque: Deque[str] = deque(maxlen=fingerprint_window_size)
        self._fingerprints_set: Set[str] = set()

    def process_observation(self, quote: ForwardQuote) -> DeduplicationResult:
        """
        Evaluates whether an incoming quote is a duplicate, out-of-order, or introduces a sequence gap.
        Updates internal sequence and fingerprint state if accepted.
        """
        session_id = quote.feed_session_id
        fp = quote.fingerprint()

        # 1. Content Fingerprint Deduplication
        if fp in self._fingerprints_set:
            return DeduplicationResult(
                is_duplicate=True,
                is_out_of_order=False,
                is_sequence_gap=False,
                reason=f"Identical quote content fingerprint {fp[:12]} already processed",
            )

        # 2. Sequence Number Validation (when provider sequence is provided)
        is_seq_gap = False
        expected_seq = None
        if quote.provider_sequence is not None:
            last_seq = self._last_sequence_by_session.get(session_id)
            if last_seq is not None:
                expected_seq = last_seq + 1
                if quote.provider_sequence <= last_seq:
                    return DeduplicationResult(
                        is_duplicate=True,
                        is_out_of_order=True,
                        is_sequence_gap=False,
                        expected_sequence=expected_seq,
                        observed_sequence=quote.provider_sequence,
                        reason=f"Observed sequence {quote.provider_sequence} <= last processed sequence {last_seq}",
                    )
                elif quote.provider_sequence > expected_seq:
                    # Detected gap in sequence stream
                    is_seq_gap = True

        # 3. Monotonic Provider Timestamp Ordering Check
        last_ts = self._last_timestamp_by_session.get(session_id)
        if last_ts is not None:
            if quote.provider_timestamp < last_ts:
                return DeduplicationResult(
                    is_duplicate=False,
                    is_out_of_order=True,
                    is_sequence_gap=is_seq_gap,
                    expected_sequence=expected_seq,
                    observed_sequence=quote.provider_sequence,
                    reason=f"Quote timestamp {quote.provider_timestamp.isoformat()} preceded last seen {last_ts.isoformat()}",
                )

        # 4. Record and update state (accepted observation)
        if len(self._fingerprints_deque) == self.fingerprint_window_size:
            oldest = self._fingerprints_deque.popleft()
            self._fingerprints_set.discard(oldest)

        self._fingerprints_deque.append(fp)
        self._fingerprints_set.add(fp)

        if quote.provider_sequence is not None:
            self._last_sequence_by_session[session_id] = quote.provider_sequence

        self._last_timestamp_by_session[session_id] = quote.provider_timestamp

        return DeduplicationResult(
            is_duplicate=False,
            is_out_of_order=False,
            is_sequence_gap=is_seq_gap,
            expected_sequence=expected_seq,
            observed_sequence=quote.provider_sequence,
            reason="Sequence gap detected" if is_seq_gap else None,
        )

    def reset_session(self, session_id: str) -> None:
        """Clear sequence and timestamp tracking for a specific session upon reconnect/restart."""
        self._last_sequence_by_session.pop(session_id, None)
        self._last_timestamp_by_session.pop(session_id, None)
