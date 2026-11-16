"""
Phase 5 Milestone 5: Economic Calendar & News Event Relational Models.
Provides durable persistence, revision tracking, and point-in-time provenance
for high-impact economic news releases.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from backend.app.db.base import Base, TimestampMixin, utc_now


class UTCDateTime(TypeDecorator):
    """
    Timezone-aware UTC DateTime type decorator.
    Enforces timezone-aware UTC datetime binding and guarantees timezone.utc on deserialization.
    """
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            if value.tzinfo is None:
                raise ValueError(f"Naive datetime {value} is strictly prohibited; must have timezone.utc.")
            return value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None:
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
        return value


class EconomicCalendarEvent(Base, TimestampMixin):
    """
    Master economic calendar event entity representing a scheduled macroeconomic release.
    Maintains current pointer to latest revision while preserving historical immutability.
    """
    __tablename__ = "economic_calendar_events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    canonical_event_id: Mapped[str] = mapped_column(
        String(120),
        unique=True,
        nullable=False,
        index=True
    )
    provider_event_id: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        index=True
    )
    provider_name: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True
    )
    event_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )
    canonical_event_code: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        index=True
    )
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        index=True
    )
    country: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="US"
    )
    impact_severity: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True
    )
    scheduled_at_utc: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        index=True
    )
    event_status: Mapped[str] = mapped_column(
        String(30),
        default="SCHEDULED",
        nullable=False,
        index=True
    )
    actual_value: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    forecast_value: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    previous_value: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    source_url: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True
    )
    source_timezone: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    source_published_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime,
        nullable=True
    )
    ingested_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utc_now,
        nullable=False,
        index=True
    )
    current_revision_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )
    current_revision_number: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False
    )
    last_verified_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utc_now,
        nullable=False
    )
    raw_payload: Mapped[Dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False
    )

    revisions: Mapped[List[EconomicEventRevision]] = relationship(
        "EconomicEventRevision",
        back_populates="event",
        cascade="none",
        passive_deletes=True,
        order_by="EconomicEventRevision.revision_number.desc()"
    )

    __table_args__ = (
        UniqueConstraint(
            "provider_name", "provider_event_id",
            name="uq_calendar_provider_event"
        ),
        Index("idx_cal_currency_impact_scheduled", "currency", "impact_severity", "scheduled_at_utc"),
        CheckConstraint(
            "impact_severity IN ('HIGH', 'MEDIUM', 'LOW')",
            name="chk_calendar_impact"
        ),
        CheckConstraint(
            "event_status IN ('SCHEDULED', 'RESCHEDULED', 'CANCELLED', 'RELEASED', 'UNKNOWN')",
            name="chk_calendar_status"
        ),
    )


class EconomicEventRevision(Base):
    """
    Immutable revision entity capturing every version of an event schedule.
    Enables strict point-in-time query reconstruction (ingested_at <= t_decision).
    """
    __tablename__ = "economic_event_revisions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    event_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("economic_calendar_events.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    revision_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )
    scheduled_at_utc: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False
    )
    event_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False
    )
    actual_value: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    forecast_value: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    previous_value: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    source_published_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime,
        nullable=True
    )
    ingested_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utc_now,
        nullable=False,
        index=True
    )
    effective_from: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utc_now,
        nullable=False
    )
    superseded_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime,
        nullable=True,
        index=True
    )
    change_reason: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True
    )
    raw_payload: Mapped[Dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utc_now,
        nullable=False
    )

    event: Mapped[EconomicCalendarEvent] = relationship(
        "EconomicCalendarEvent",
        back_populates="revisions"
    )

    __table_args__ = (
        UniqueConstraint("event_id", "revision_number", name="uq_event_revision_number"),
        Index("idx_rev_event_pit", "event_id", "ingested_at", "superseded_at"),
    )


class CalendarProviderStatus(Base, TimestampMixin):
    """
    Durable status tracker for calendar data feeds.
    Survives application restarts to maintain fail-closed guarantees on stale or failed feeds.
    """
    __tablename__ = "calendar_provider_status"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    provider_name: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        nullable=False,
        index=True
    )
    last_successful_ingestion_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime,
        nullable=True
    )
    last_attempted_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utc_now,
        nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="HEALTHY",
        nullable=False,
        index=True
    )
    events_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    error_message: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('HEALTHY', 'STALE', 'UNAVAILABLE', 'ERROR')",
            name="chk_provider_status"
        ),
    )
