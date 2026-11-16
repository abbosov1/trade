import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy import (
    BigInteger,
    DateTime,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class EventOutbox(Base):
    """
    Transactional Outbox for critical platform events.
    Guarantees at-least-once durable delivery of lifecycle transitions,
    administrative halt actions, and risk-policy modifications.
    """
    __tablename__ = "event_outbox"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    stream_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    sequence: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="LOCAL_SIMULATION", nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), default="SIMULATION_ENGINE", nullable=False)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    payload: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("stream_id", "sequence", name="uq_outbox_stream_sequence"),
    )

    def __repr__(self) -> str:
        return f"<EventOutbox id={self.id} stream={self.stream_id} seq={self.sequence} type={self.event_type} status={self.status}>"
