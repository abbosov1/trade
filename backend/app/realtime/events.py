from datetime import datetime, timezone
from typing import Any, Dict, Optional
import uuid
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RealtimeEventEnvelope(BaseModel):
    """
    Standardized versioned real-time event envelope for all WebSocket broadcasts.
    Preserves strict causality, sequence ordering, and explicit local simulation provenance.
    """
    schema_version: str = "v1.0"
    event_id: str = Field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:12]}")
    event_type: str = Field(
        ...,
        description="Event category: market.quote, market.candle, decision.candidate, lifecycle.transition, risk.halt, news.blackout, health.update"
    )
    sequence: int = Field(default=1, description="Monotonically increasing sequence number")
    occurred_at: datetime = Field(default_factory=utc_now)
    published_at: datetime = Field(default_factory=utc_now)
    source: str = "LOCAL_SIMULATION"
    correlation_id: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)
