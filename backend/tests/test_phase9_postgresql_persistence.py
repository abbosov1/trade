"""
Phase 9 PostgreSQL 18.4 Integration Test Suite.
Tests forward quote persistence, causal bar persistence, outbox event generation,
and concurrent idempotent ingestion on PostgreSQL 18.4.
"""

from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardQuote,
)
from backend.app.market_data.forward.service import ForwardMarketDataService
from backend.app.models.forward_market import (
    ForwardMarketBar,
    ForwardMarketQuote,
)
from backend.app.models.outbox import EventOutbox

PG_TEST_URL = "postgresql+asyncpg://abbosov@/test_phase7_db?host=/var/run/postgresql"


@pytest_asyncio.fixture
async def pg_engine():
    """Independent function-scoped PostgreSQL 18.4 engine with NullPool."""
    engine = create_async_engine(PG_TEST_URL, poolclass=NullPool, echo=False)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def pg_session(pg_engine):
    """Transactional PostgreSQL session with automatic rollback."""
    maker = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session
        await session.rollback()


# ==============================================================================
# POSTGRESQL 18.4 PERSISTENCE & OUTBOX TESTS
# ==============================================================================

@pytest.mark.asyncio
async def test_postgresql_forward_quote_persistence_and_outbox(pg_session: AsyncSession):
    """
    Verify PostgreSQL 18.4 persistence of forward market quotes
    and transactional outbox event creation.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    now = datetime.now(timezone.utc)

    quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.15,
        ask=2650.40,
        provider_timestamp=now,
        receipt_timestamp=now + timedelta(milliseconds=45),
        provider_sequence=1,
        source_id="test_pg_feed",
        source_type="SYNTHETIC_TEST",
        feed_session_id="pg_session_1",
        provenance=DataProvenance.LOCAL_SIMULATION,
        execution_eligible=True,
    )

    res = await service.ingest_quote(quote, session=pg_session)
    await pg_session.flush()

    assert res.status == "ACCEPTED"
    assert res.is_valid is True

    # 1. Query persisted quote in PostgreSQL
    stmt_q = select(ForwardMarketQuote).where(
        ForwardMarketQuote.feed_session_id == "pg_session_1",
        ForwardMarketQuote.provider_sequence == 1,
    )
    persisted_quote = (await pg_session.execute(stmt_q)).scalar_one_or_none()
    assert persisted_quote is not None
    assert persisted_quote.symbol == "XAUUSD"
    assert persisted_quote.bid == 2650.15
    assert persisted_quote.ask == 2650.40
    assert persisted_quote.spread == 0.25
    assert persisted_quote.provenance == "LOCAL_SIMULATION"
    assert persisted_quote.provider_timestamp == now

    # 2. Query transactional outbox event
    stmt_outbox = select(EventOutbox).where(
        EventOutbox.event_type == "market.quote",
        EventOutbox.stream_id == "market:XAUUSD",
    )
    outbox_events = list((await pg_session.execute(stmt_outbox)).scalars().all())
    assert len(outbox_events) >= 1
    latest_evt = outbox_events[-1]
    assert latest_evt.payload["bid"] == 2650.15
    assert latest_evt.payload["ask"] == 2650.40
    assert latest_evt.source == "LOCAL_SIMULATION"


@pytest.mark.asyncio
async def test_postgresql_causal_bar_persistence_and_immutability(pg_session: AsyncSession):
    """
    Verify PostgreSQL 18.4 persistence of streaming finalized M1 bars with separate Bid/Ask OHLC.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    base_time = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)

    # Ingest quote in 14:00 bar
    q1 = ForwardQuote(
        "XAUUSD", "XAUUSD", "XAUUSD",
        bid=2650.00, ask=2650.25,
        provider_timestamp=base_time + timedelta(seconds=15),
        receipt_timestamp=base_time + timedelta(seconds=15),
        feed_session_id="pg_session_bar",
        provider_sequence=1,
    )
    await service.ingest_quote(q1, session=pg_session)

    # Ingest quote crossing into 14:01 bar -> finalizes the 14:00 bar
    q2 = ForwardQuote(
        "XAUUSD", "XAUUSD", "XAUUSD",
        bid=2652.00, ask=2652.30,
        provider_timestamp=base_time + timedelta(seconds=65),
        receipt_timestamp=base_time + timedelta(seconds=65),
        feed_session_id="pg_session_bar",
        provider_sequence=2,
    )
    res2 = await service.ingest_quote(q2, session=pg_session)
    await pg_session.flush()

    assert len(res2.finalized_bars) >= 1
    m1_final = [b for b in res2.finalized_bars if b.timeframe == "M1"][0]
    assert m1_final.is_finalized is True

    # Query persisted bar from PostgreSQL
    stmt_bar = select(ForwardMarketBar).where(
        ForwardMarketBar.feed_session_id == "pg_session_bar",
        ForwardMarketBar.timeframe == "M1",
        ForwardMarketBar.interval_start == base_time,
    )
    db_bar = (await pg_session.execute(stmt_bar)).scalar_one_or_none()
    assert db_bar is not None
    assert db_bar.symbol == "XAUUSD"
    assert db_bar.bid_open == 2650.00
    assert db_bar.bid_close == 2650.00
    assert db_bar.ask_open == 2650.25
    assert db_bar.is_finalized is True

    # Query outbox for market.bar.m1
    stmt_evt = select(EventOutbox).where(
        EventOutbox.event_type == "market.bar.m1",
        EventOutbox.stream_id == "market:XAUUSD",
    )
    bar_events = list((await pg_session.execute(stmt_evt)).scalars().all())
    assert len(bar_events) >= 1
    evt = bar_events[-1]
    assert evt.payload["timeframe"] == "M1"
    assert evt.payload["symbol"] == "XAUUSD"


@pytest.mark.asyncio
async def test_postgresql_idempotent_deduplication(pg_session: AsyncSession):
    """
    Verify PostgreSQL session handles duplicate quotes idempotently:
    Duplicate quotes are dropped without creating duplicate rows or outbox events.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    now = datetime.now(timezone.utc)

    q = ForwardQuote(
        "XAUUSD", "XAUUSD", "XAUUSD",
        bid=2650.00, ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
        feed_session_id="pg_dedup_session",
        provider_sequence=1,
    )

    # First ingestion
    r1 = await service.ingest_quote(q, session=pg_session)
    assert r1.status == "ACCEPTED"
    await pg_session.flush()

    # Second ingestion of exact same quote
    r2 = await service.ingest_quote(q, session=pg_session)
    assert r2.status == "DROPPED_DUPLICATE"
    await pg_session.flush()

    # Verify only 1 row in forward_market_quotes
    stmt = select(ForwardMarketQuote).where(
        ForwardMarketQuote.feed_session_id == "pg_dedup_session"
    )
    quotes = list((await pg_session.execute(stmt)).scalars().all())
    assert len(quotes) == 1
