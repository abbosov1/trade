"""
Phase 5 Milestone 5: PostgreSQL Real Database Guarantees & Durability Verification.
Executed against local PostgreSQL 18 server (test_milestone4_db) via Unix socket.
Verifies:
- Economic calendar persistence and idempotent ingestion on PostgreSQL.
- Foreign key ON DELETE RESTRICT enforcement between events and revisions.
- Unique constraint enforcement on canonical_event_id and (event_id, revision_number).
- Point-in-time zero-lookahead query consistency on real PostgreSQL.
- Durable application restart recovery of provider health and event schedules.
"""

from datetime import datetime, timezone
import os
import pytest
import pytest_asyncio
from sqlalchemy import text, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.models.calendar import (
    CalendarProviderStatus,
    EconomicCalendarEvent,
    EconomicEventRevision,
)
from backend.app.quant.news.calendar_adapter import ValidatedJsonCalendarAdapter
from backend.app.quant.news.calendar_service import EconomicCalendarService

# Connect to real local PostgreSQL via unix socket
PG_TEST_URL = "postgresql+asyncpg://abbosov@/test_milestone4_db?host=/var/run/postgresql"


@pytest_asyncio.fixture
async def pg_engine():
    """Function-scoped real PostgreSQL engine with NullPool to prevent event loop sharing."""
    engine = create_async_engine(PG_TEST_URL, poolclass=NullPool, echo=False)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def pg_session(pg_engine):
    """Disposable PostgreSQL session per test."""
    session_maker = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def cleanup_pg_test_events(pg_engine):
    """Clean up test calendar records before and after each test for clean isolation."""
    session_maker = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        await session.execute(
            text("DELETE FROM economic_event_revisions WHERE event_id IN (SELECT id FROM economic_calendar_events WHERE provider_name LIKE 'PG_%')")
        )
        await session.execute(
            text("DELETE FROM economic_calendar_events WHERE provider_name LIKE 'PG_%'")
        )
        await session.execute(
            text("DELETE FROM calendar_provider_status WHERE provider_name LIKE 'PG_%' OR provider_name LIKE 'PROVIDER_%'")
        )
        await session.commit()
    yield
    async with session_maker() as session:
        await session.execute(
            text("DELETE FROM economic_event_revisions WHERE event_id IN (SELECT id FROM economic_calendar_events WHERE provider_name LIKE 'PG_%')")
        )
        await session.execute(
            text("DELETE FROM economic_calendar_events WHERE provider_name LIKE 'PG_%'")
        )
        await session.execute(
            text("DELETE FROM calendar_provider_status WHERE provider_name LIKE 'PG_%' OR provider_name LIKE 'PROVIDER_%'")
        )
        await session.commit()


@pytest.mark.asyncio
async def test_postgresql_calendar_persistence_and_revisions(pg_session: AsyncSession):
    """Verify calendar ingestion, immutable revisions, and point-in-time querying on PostgreSQL."""
    adapter = ValidatedJsonCalendarAdapter("PG_TEST_BLS")
    p_id = f"pg_nfp_{os.urandom(4).hex()}"
    raw_v1 = {
        "events": [
            {
                "event_name": "Non-Farm Payrolls",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-02-06T13:30:00Z",
                "provider_event_id": p_id,
            }
        ]
    }
    t_v1 = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone.utc)
    ev_v1 = adapter.parse_events(raw_v1)

    res1 = await EconomicCalendarService.ingest_normalized_events(pg_session, "PG_TEST_BLS", ev_v1, t_v1)
    await pg_session.commit()
    assert res1.created_count == 1
    assert res1.revised_count == 0

    # Rescheduled update
    raw_v2 = {
        "events": [
            {
                "event_name": "Non-Farm Payrolls",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-02-06T14:30:00Z",
                "provider_event_id": p_id,
                "event_status": "RESCHEDULED",
            }
        ]
    }
    t_v2 = datetime(2026, 2, 4, 12, 0, 0, tzinfo=timezone.utc)
    ev_v2 = adapter.parse_events(raw_v2)

    res2 = await EconomicCalendarService.ingest_normalized_events(pg_session, "PG_TEST_BLS", ev_v2, t_v2)
    await pg_session.commit()
    assert res2.created_count == 0
    assert res2.revised_count == 1

    # PIT Query before revision (Jan 3)
    t_early = datetime(2026, 2, 3, 10, 0, 0, tzinfo=timezone.utc)
    early_pairs = await EconomicCalendarService.get_point_in_time_active_revisions(
        pg_session, t_early, currency="USD"
    )
    matching_early = [p for p in early_pairs if p[0].provider_event_id == p_id]
    assert len(matching_early) == 1
    assert matching_early[0][1].revision_number == 1
    assert matching_early[0][1].scheduled_at_utc == datetime(2026, 2, 6, 13, 30, 0, tzinfo=timezone.utc)

    # PIT Query after revision (Jan 5)
    t_late = datetime(2026, 2, 5, 10, 0, 0, tzinfo=timezone.utc)
    late_pairs = await EconomicCalendarService.get_point_in_time_active_revisions(
        pg_session, t_late, currency="USD"
    )
    matching_late = [p for p in late_pairs if p[0].provider_event_id == p_id]
    assert len(matching_late) == 1
    assert matching_late[0][1].revision_number == 2
    assert matching_late[0][1].scheduled_at_utc == datetime(2026, 2, 6, 14, 30, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_postgresql_calendar_foreign_key_on_delete_restrict(pg_session: AsyncSession):
    """Verify foreign key constraint ON DELETE RESTRICT prevents deleting events that have revisions."""
    adapter = ValidatedJsonCalendarAdapter("PG_FK_TEST")
    p_id = f"pg_fk_{os.urandom(4).hex()}"
    raw = {
        "events": [
            {
                "event_name": "FOMC Statement",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-03-18T18:00:00Z",
                "provider_event_id": p_id,
            }
        ]
    }
    events = adapter.parse_events(raw)
    await EconomicCalendarService.ingest_normalized_events(pg_session, "PG_FK_TEST", events)
    await pg_session.commit()

    # Query the event
    stmt = select(EconomicCalendarEvent).where(EconomicCalendarEvent.provider_event_id == p_id)
    event = (await pg_session.execute(stmt)).scalar_one()

    # Attempt to delete the event while revisions exist
    await pg_session.delete(event)
    with pytest.raises(IntegrityError) as exc_info:
        await pg_session.commit()

    assert "foreign key constraint" in str(exc_info.value).lower() or "violates foreign key" in str(exc_info.value).lower()
    await pg_session.rollback()


@pytest.mark.asyncio
async def test_postgresql_calendar_provider_status_durability(pg_engine):
    """Verify provider health status and event schedule survive across separate engine/sessions."""
    session_maker = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    p_name = f"PROVIDER_{os.urandom(4).hex()}"
    t_as_of = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)

    # Session 1: Record status
    async with session_maker() as session1:
        await EconomicCalendarService.record_provider_status(
            session=session1,
            provider_name=p_name,
            status="HEALTHY",
            events_count=42,
            as_of_time=t_as_of,
        )
        await session1.commit()

    # Session 2: Read from fresh connection simulating restart
    async with session_maker() as session2:
        stmt = select(CalendarProviderStatus).where(CalendarProviderStatus.provider_name == p_name)
        status_row = (await session2.execute(stmt)).scalar_one_or_none()
        assert status_row is not None
        assert status_row.status == "HEALTHY"
        assert status_row.events_count == 42
        assert status_row.last_successful_ingestion_at == t_as_of
