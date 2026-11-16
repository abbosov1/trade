"""
Phase 8: Deterministic Causal Latency Emulation.
Simulates network and exchange order processing latency using seeded deterministic replay.
Guarantees causality: market observations stamped prior to eligible execution timestamp are strictly rejected.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Tuple
from backend.app.execution.policy import PaperExecutionPolicy


class LatencyModelError(Exception):
    """Raised when causal timing or timezone validation fails."""
    pass


class LatencyModel:
    """
    Deterministic causal order latency simulator.
    Uses SHA-256 hash of (order_id, policy_seed) to produce reproducible latency in [min_latency_ms, max_latency_ms].
    """

    @staticmethod
    def compute_simulated_latency_ms(order_id: str, policy: PaperExecutionPolicy) -> int:
        """
        Derives deterministic latency in milliseconds for a specific order.
        Guarantees that replaying the order produces the exact same simulated latency.
        """
        if policy.min_latency_ms == policy.max_latency_ms:
            return policy.min_latency_ms

        hash_seed = f"{order_id}:{policy.deterministic_seed}:{policy.version}".encode("utf-8")
        hash_digest = hashlib.sha256(hash_seed).hexdigest()
        raw_int = int(hash_digest[:8], 16)
        latency_span = policy.max_latency_ms - policy.min_latency_ms + 1
        return policy.min_latency_ms + (raw_int % latency_span)

    @staticmethod
    def compute_eligible_timestamp(submitted_at: datetime, latency_ms: int) -> datetime:
        """
        Computes the earliest point in time at which the simulated order can causally execute.
        Requires timezone-aware UTC datetime.
        """
        if submitted_at.tzinfo is None:
            raise LatencyModelError("submitted_at must be timezone-aware (UTC).")
        return submitted_at + timedelta(milliseconds=latency_ms)

    @staticmethod
    def validate_quote_eligibility(
        quote_timestamp: datetime,
        eligible_execution_at: datetime
    ) -> Tuple[bool, str]:
        """
        Verifies whether an incoming market quote is causally eligible to match an order.
        Rejects quotes that arrived before the order's eligible execution timestamp.
        """
        if quote_timestamp.tzinfo is None:
            raise LatencyModelError("quote_timestamp must be timezone-aware (UTC).")
        if eligible_execution_at.tzinfo is None:
            raise LatencyModelError("eligible_execution_at must be timezone-aware (UTC).")

        if quote_timestamp < eligible_execution_at:
            delta_ms = (eligible_execution_at - quote_timestamp).total_seconds() * 1000.0
            return False, f"Quote timestamp {quote_timestamp.isoformat()} is prior to eligible execution {eligible_execution_at.isoformat()} (causal violation: {delta_ms:.1f}ms early)"
        return True, "ELIGIBLE"
