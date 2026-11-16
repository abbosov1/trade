import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SignalLifecycle(Base):
    """
    Persistent, auditable tracking of approved pre-trade decision candidates
    and their local simulated execution lifecycle.
    SIMULATION ONLY — DOES NOT REPRESENT A REAL BROKER POSITION OR BROKER FILL.
    """
    __tablename__ = "signal_lifecycles"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    decision_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    reservation_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)  # "BUY", "SELL"
    state: Mapped[str] = mapped_column(
        String(30),
        default="PENDING",
        nullable=False,
        index=True
    )  # PENDING, ACTIVE, HIT_TP, HIT_SL, EXPIRED, CANCELLED

    entry_reference_price: Mapped[float] = mapped_column(Float, nullable=False)
    activation_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    stop_loss_price: Mapped[float] = mapped_column(Float, nullable=False)
    take_profit_price: Mapped[float] = mapped_column(Float, nullable=False)
    cost_adjusted_rr: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    decision_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    terminal_reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    resolution_method: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )  # EXACT_QUOTE, BAR_CONSERVATIVE_STOP_FIRST, VERTICAL_EXPIRY, PRE_BLACKOUT_SWEEP

    barrier_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    lifecycle_version: Mapped[str] = mapped_column(String(20), default="v1.0.0", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    provenance: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False
    )

    # Relationships
    events: Mapped[List["SignalLifecycleEvent"]] = relationship(
        "SignalLifecycleEvent",
        back_populates="lifecycle",
        cascade="all, delete-orphan",
        order_by="SignalLifecycleEvent.event_timestamp"
    )

    def __repr__(self) -> str:
        return f"<SignalLifecycle id={self.id} symbol={self.symbol} state={self.state} dir={self.direction}>"


class SignalLifecycleEvent(Base):
    """
    Append-only immutable event transition ledger for simulated signal lifecycles.
    """
    __tablename__ = "signal_lifecycle_events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    lifecycle_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("signal_lifecycles.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    from_state: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    to_state: Mapped[str] = mapped_column(String(30), nullable=False)
    event_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False
    )  # CREATED, ACTIVATED, HIT_TP, HIT_SL, EXPIRED, CANCELLED
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observation_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    actor: Mapped[str] = mapped_column(String(50), default="SIMULATION_ENGINE", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationship
    lifecycle: Mapped["SignalLifecycle"] = relationship("SignalLifecycle", back_populates="events")

    def __repr__(self) -> str:
        return f"<SignalLifecycleEvent id={self.id} {self.from_state}->{self.to_state} type={self.event_type}>"
