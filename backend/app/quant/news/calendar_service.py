"""
Phase 5 Milestone 5: Economic Calendar Persistence & Ingestion Service.
Handles revision-aware event updates, deduplication, and zero-lookahead point-in-time queries.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.calendar import (
    CalendarProviderStatus,
    EconomicCalendarEvent,
    EconomicEventRevision,
)
from backend.app.quant.news.calendar_models import (
    EventStatus,
    ImpactSeverity,
    NormalizedCalendarEvent,
)


@dataclass(frozen=True)
class CalendarIngestionResult:
    """Summary metrics of a calendar ingestion operation."""
    provider_name: str
    total_received: int
    created_count: int
    revised_count: int
    verified_unchanged_count: int
    ingested_at: datetime


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class EconomicCalendarService:
    """
    Durable economic calendar service.
    Guarantees immutable historical revisions and point-in-time zero-lookahead queries.
    """

    @classmethod
    async def ingest_normalized_events(
        cls,
        session: AsyncSession,
        provider_name: str,
        events: List[NormalizedCalendarEvent],
        ingestion_time: Optional[datetime] = None,
    ) -> CalendarIngestionResult:
        """
        Deduplicates and ingests normalized events.
        Creates immutable revisions when release time or status changes.
        """
        now_utc = ingestion_time or datetime.now(timezone.utc)
        created = 0
        revised = 0
        unchanged = 0

        for norm in events:
            # Check for existing event by (provider_name, provider_event_id) or canonical_event_id
            stmt = select(EconomicCalendarEvent).where(
                or_(
                    and_(
                        EconomicCalendarEvent.provider_name == norm.provider_name,
                        EconomicCalendarEvent.provider_event_id == norm.provider_event_id,
                    ),
                    EconomicCalendarEvent.canonical_event_id == norm.canonical_event_id,
                )
            ).with_for_update()

            res = await session.execute(stmt)
            existing_event = res.scalar_one_or_none()

            if not existing_event:
                # 1. Create Master Event & Initial Revision (revision_number = 1)
                event_id = str(uuid.uuid4())
                revision_id = str(uuid.uuid4())

                event = EconomicCalendarEvent(
                    id=event_id,
                    canonical_event_id=norm.canonical_event_id,
                    provider_event_id=norm.provider_event_id,
                    provider_name=norm.provider_name,
                    event_name=norm.event_name,
                    canonical_event_code=norm.canonical_event_code,
                    currency=norm.currency.upper(),
                    country=norm.country,
                    impact_severity=norm.impact_severity.value,
                    scheduled_at_utc=norm.scheduled_at_utc,
                    event_status=norm.event_status.value,
                    actual_value=norm.actual_value,
                    forecast_value=norm.forecast_value,
                    previous_value=norm.previous_value,
                    source_url=norm.source_url,
                    source_timezone=norm.source_timezone,
                    source_published_at=norm.source_published_at,
                    ingested_at=now_utc,
                    current_revision_id=revision_id,
                    current_revision_number=1,
                    last_verified_at=now_utc,
                    raw_payload=norm.raw_payload,
                    created_at=now_utc,
                    updated_at=now_utc,
                )
                session.add(event)

                initial_rev = EconomicEventRevision(
                    id=revision_id,
                    event_id=event_id,
                    revision_number=1,
                    scheduled_at_utc=norm.scheduled_at_utc,
                    event_status=norm.event_status.value,
                    actual_value=norm.actual_value,
                    forecast_value=norm.forecast_value,
                    previous_value=norm.previous_value,
                    source_published_at=norm.source_published_at,
                    ingested_at=now_utc,
                    effective_from=now_utc,
                    superseded_at=None,
                    change_reason="INITIAL_INGESTION",
                    raw_payload=norm.raw_payload,
                    created_at=now_utc,
                )
                session.add(initial_rev)
                created += 1

            else:
                # 2. Check if schedule or status changed -> requires new immutable revision
                schedule_changed = _as_utc(existing_event.scheduled_at_utc) != _as_utc(norm.scheduled_at_utc)
                status_changed = existing_event.event_status != norm.event_status.value

                if schedule_changed or status_changed:
                    # Supersede current active revision
                    rev_stmt = select(EconomicEventRevision).where(
                        EconomicEventRevision.event_id == existing_event.id,
                        EconomicEventRevision.superseded_at.is_(None),
                    ).with_for_update()
                    current_rev = (await session.execute(rev_stmt)).scalar_one_or_none()
                    if current_rev:
                        current_rev.superseded_at = now_utc

                    new_rev_number = existing_event.current_revision_number + 1
                    new_rev_id = str(uuid.uuid4())

                    reason_parts = []
                    if schedule_changed:
                        reason_parts.append(f"RESCHEDULED: {existing_event.scheduled_at_utc} -> {norm.scheduled_at_utc}")
                    if status_changed:
                        reason_parts.append(f"STATUS: {existing_event.event_status} -> {norm.event_status.value}")
                    change_reason = "; ".join(reason_parts)

                    new_rev = EconomicEventRevision(
                        id=new_rev_id,
                        event_id=existing_event.id,
                        revision_number=new_rev_number,
                        scheduled_at_utc=norm.scheduled_at_utc,
                        event_status=norm.event_status.value,
                        actual_value=norm.actual_value or existing_event.actual_value,
                        forecast_value=norm.forecast_value or existing_event.forecast_value,
                        previous_value=norm.previous_value or existing_event.previous_value,
                        source_published_at=norm.source_published_at or existing_event.source_published_at,
                        ingested_at=now_utc,
                        effective_from=now_utc,
                        superseded_at=None,
                        change_reason=change_reason,
                        raw_payload=norm.raw_payload,
                        created_at=now_utc,
                    )
                    session.add(new_rev)

                    # Update master event pointer
                    existing_event.scheduled_at_utc = norm.scheduled_at_utc
                    existing_event.event_status = norm.event_status.value
                    existing_event.current_revision_id = new_rev_id
                    existing_event.current_revision_number = new_rev_number
                    existing_event.last_verified_at = now_utc
                    existing_event.updated_at = now_utc
                    if norm.actual_value is not None:
                        existing_event.actual_value = norm.actual_value
                    revised += 1

                else:
                    # Idempotent re-import / verification
                    existing_event.last_verified_at = now_utc
                    existing_event.updated_at = now_utc
                    if norm.actual_value is not None and existing_event.actual_value != norm.actual_value:
                        existing_event.actual_value = norm.actual_value
                    unchanged += 1

        # 3. Update Provider Status
        await cls.record_provider_status(
            session=session,
            provider_name=provider_name,
            status="HEALTHY",
            events_count=len(events),
            as_of_time=now_utc,
        )

        await session.flush()
        return CalendarIngestionResult(
            provider_name=provider_name,
            total_received=len(events),
            created_count=created,
            revised_count=revised,
            verified_unchanged_count=unchanged,
            ingested_at=now_utc,
        )

    @classmethod
    async def get_point_in_time_active_revisions(
        cls,
        session: AsyncSession,
        t_decision: datetime,
        currency: str = "USD",
        min_severity: str = "HIGH",
        window_start: Optional[datetime] = None,
        window_end: Optional[datetime] = None,
    ) -> List[Tuple[EconomicCalendarEvent, EconomicEventRevision]]:
        """
        Strict point-in-time query:
        Returns active event revisions that were known at or before t_decision.
        Enforces:
        1. ingested_at <= t_decision (zero future lookahead!)
        2. superseded_at IS NULL OR superseded_at > t_decision (was not yet replaced by t_decision)
        """
        # Timezone validation
        if t_decision.tzinfo is None:
            raise ValueError(f"t_decision must be timezone-aware UTC: {t_decision}")

        t_utc = t_decision.astimezone(timezone.utc)

        # Build PIT query joining master event and revisions
        stmt = (
            select(EconomicCalendarEvent, EconomicEventRevision)
            .join(EconomicEventRevision, EconomicCalendarEvent.id == EconomicEventRevision.event_id)
            .where(
                EconomicCalendarEvent.currency == currency.upper(),
                EconomicEventRevision.ingested_at <= t_utc,
                or_(
                    EconomicEventRevision.superseded_at.is_(None),
                    EconomicEventRevision.superseded_at > t_utc,
                ),
            )
        )

        # Severity filter
        if min_severity == "HIGH":
            stmt = stmt.where(EconomicCalendarEvent.impact_severity == "HIGH")
        elif min_severity == "MEDIUM":
            stmt = stmt.where(EconomicCalendarEvent.impact_severity.in_(["HIGH", "MEDIUM"]))

        # Time window on scheduled_at_utc from the revision (e.g. within 2 hours of decision)
        if window_start:
            stmt = stmt.where(EconomicEventRevision.scheduled_at_utc >= window_start)
        if window_end:
            stmt = stmt.where(EconomicEventRevision.scheduled_at_utc <= window_end)

        stmt = stmt.order_by(EconomicEventRevision.scheduled_at_utc.asc())
        results = (await session.execute(stmt)).all()
        return [(row[0], row[1]) for row in results]

    @classmethod
    async def record_provider_status(
        cls,
        session: AsyncSession,
        provider_name: str,
        status: str = "HEALTHY",
        events_count: int = 0,
        error_message: Optional[str] = None,
        as_of_time: Optional[datetime] = None,
    ) -> CalendarProviderStatus:
        """Updates or creates durable provider health record."""
        now_utc = as_of_time or datetime.now(timezone.utc)

        stmt = select(CalendarProviderStatus).where(
            CalendarProviderStatus.provider_name == provider_name
        ).with_for_update()
        provider = (await session.execute(stmt)).scalar_one_or_none()

        if not provider:
            provider = CalendarProviderStatus(
                id=str(uuid.uuid4()),
                provider_name=provider_name,
                last_successful_ingestion_at=now_utc if status == "HEALTHY" else None,
                last_attempted_at=now_utc,
                status=status,
                events_count=events_count,
                error_message=error_message,
                created_at=now_utc,
                updated_at=now_utc,
            )
            session.add(provider)
        else:
            provider.last_attempted_at = now_utc
            provider.status = status
            provider.error_message = error_message
            if status == "HEALTHY":
                provider.last_successful_ingestion_at = now_utc
                provider.events_count = events_count
            provider.updated_at = now_utc

        await session.flush()
        return provider

    @classmethod
    async def is_calendar_healthy_and_fresh(
        cls,
        session: AsyncSession,
        provider_name: str,
        as_of_time: datetime,
        max_staleness_seconds: float = 86400.0,
    ) -> Tuple[bool, Optional[str]]:
        """
        Validates that the calendar provider has a healthy durable status
        and recent successful ingestion within max_staleness_seconds.
        """
        stmt = select(CalendarProviderStatus).where(
            CalendarProviderStatus.provider_name == provider_name
        )
        provider = (await session.execute(stmt)).scalar_one_or_none()

        if not provider:
            return False, f"Provider '{provider_name}' has no recorded status (calendar uninitialized)"

        if provider.status in ("UNAVAILABLE", "ERROR"):
            return False, f"Provider '{provider_name}' status is {provider.status}: {provider.error_message}"

        if not provider.last_successful_ingestion_at:
            return False, f"Provider '{provider_name}' has never completed a successful ingestion"

        age = (as_of_time - provider.last_successful_ingestion_at).total_seconds()
        if age > max_staleness_seconds:
            return False, f"Provider '{provider_name}' calendar data is stale (age={age:.1f}s > max={max_staleness_seconds:.1f}s)"

        return True, None
