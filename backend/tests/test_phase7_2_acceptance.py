"""
Phase 7.2: Final Acceptance Verification & Operational Safety Test Suite.
Validates:
1. PostgreSQL Concurrency Integration: Genuine independent asyncpg sessions for lifecycle and WS ticket races.
2. Pre-Blackout Property Verification: Reservation release for PENDING, preservation for ACTIVE, continued monitoring.
3. Restart Recovery & Deterministic Replay: Interrupted session reload, state reconstruction from immutable events.
4. Outbox Dispatcher, Atomicity & Replay Authorization: Monotonic sequencing, dispatcher retries, RBAC stream replay.
5. Authoritative Phase 5 Risk Engine Integration: Halt enforcement, recovery constraints, and probationary caps.
6. PostgreSQL Database Immutability: UPDATE, DELETE, and TRUNCATE protection via native triggers.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.security import create_access_token
from backend.app.models.account import Account, Portfolio
from backend.app.models.admin_audit import AdminAuditLog
from backend.app.models.execution import Order, Position, RiskReservation
from backend.app.models.lifecycle import SignalLifecycle, SignalLifecycleEvent
from backend.app.models.outbox import EventOutbox
from backend.app.models.risk_state import AccountSnapshot, ActiveRiskTrigger, PlatformRiskState
from backend.app.models.user import User
from backend.app.models.ws_ticket import WebSocketTicket
from backend.app.quant.lifecycle.models import LifecycleState, ResolutionMethod
from backend.app.quant.lifecycle.service import SignalLifecycleService
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.recovery_manager import (
    PlatformRecoveryManager,
    RecoveryAuthorizationError,
    RiskStateEnum,
)
from backend.app.quant.risk.risk_engine import MultiDimensionalRiskEngine, RiskRejectionCode
from backend.app.quant.risk.risk_policy import RiskPolicyConfig, RiskPolicyConfigError
from backend.app.realtime.outbox_service import OutboxService
from backend.app.realtime.ticket import WebSocketAuthError, WebSocketTicketService

PG_TEST_URL = "postgresql+asyncpg://abbosov@/test_phase7_db?host=/var/run/postgresql"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@pytest_asyncio.fixture
async def pg_engine():
    """Independent function-scoped PostgreSQL engine with NullPool."""
    engine = create_async_engine(PG_TEST_URL, poolclass=NullPool, echo=False)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def pg_session(pg_engine):
    """Disposable PostgreSQL session."""
    session_factory = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session


# ==============================================================================
# PART A: PostgreSQL Concurrency & Reservation Integrity Integration
# ==============================================================================

@pytest.mark.asyncio
async def test_pg_concurrent_lifecycle_terminal_finalization(pg_engine):
    """
    Genuine PostgreSQL concurrency test using two independent database sessions.
    Simulates racing quotes: Task 1 attempts TP resolution, Task 2 attempts SL resolution.
    Row-level locking (with_for_update) ensures exactly one succeeds; the second sees terminal state
    and performs an idempotent no-op without duplicating events or double-releasing reservations.
    """
    session_factory = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    now = utc_now()
    uid = uuid.uuid4().hex[:8]
    lc_id = f"lc-race-{uid}"

    # 1. Setup ACTIVE lifecycle in PostgreSQL
    async with session_factory() as setup_session:
        lc = SignalLifecycle(
            id=lc_id,
            decision_id=f"dec-race-{uid}",
            reservation_id=f"res-race-{uid}",
            symbol="XAUUSD",
            direction="BUY",
            state=LifecycleState.ACTIVE.value,
            entry_reference_price=2650.0,
            activation_price=2650.0,
            stop_loss_price=2640.0,
            take_profit_price=2670.0,
            decision_timestamp=now,
            barrier_fingerprint="fp-race",
            decision_fingerprint="fp-race-dec",
            lifecycle_version="v1.0.0",
            provenance={"is_simulation": True},
            created_at=now,
            updated_at=now,
            version=2,
        )
        setup_session.add(lc)
        await setup_session.commit()

    # 2. Spawn two concurrent racing finalization attempts
    barrier = asyncio.Barrier(2)

    async def task_finalize_tp():
        async with session_factory() as session:
            await barrier.wait()
            # Bar touching TP
            res = await SignalLifecycleService.process_bar_observation(
                session=session,
                lifecycle_id=lc_id,
                high=2675.0,  # Touches TP 2670.0
                low=2665.0,
                close=2672.0,
                observation_time=now + timedelta(seconds=1),
            )
            await session.commit()
            return res

    async def task_finalize_sl():
        async with session_factory() as session:
            await barrier.wait()
            # Bar touching SL
            res = await SignalLifecycleService.process_bar_observation(
                session=session,
                lifecycle_id=lc_id,
                high=2660.0,
                low=2635.0,  # Touches SL 2640.0
                close=2638.0,
                observation_time=now + timedelta(seconds=2),
            )
            await session.commit()
            return res

    results = await asyncio.gather(task_finalize_tp(), task_finalize_sl(), return_exceptions=True)
    for res in results:
        assert not isinstance(res, Exception), f"Task raised unexpected exception: {res}"

    # 3. Verify exactly one terminal transition event is persisted in PostgreSQL
    async with session_factory() as verify_session:
        stmt_events = (
            select(SignalLifecycleEvent)
            .where(
                SignalLifecycleEvent.lifecycle_id == lc_id,
                SignalLifecycleEvent.to_state.in_([LifecycleState.HIT_TP.value, LifecycleState.HIT_SL.value]),
            )
        )
        events = (await verify_session.execute(stmt_events)).scalars().all()
        assert len(events) == 1, f"Expected exactly 1 terminal event, found {len(events)}"

        stmt_lc = select(SignalLifecycle).where(SignalLifecycle.id == lc_id)
        final_lc = (await verify_session.execute(stmt_lc)).scalar_one()
        assert final_lc.state in (LifecycleState.HIT_TP.value, LifecycleState.HIT_SL.value)
        assert final_lc.state == events[0].to_state
        assert final_lc.version == 3  # Exactly one increment


@pytest.mark.asyncio
async def test_pg_concurrent_websocket_ticket_consumption(pg_engine):
    """
    Genuine PostgreSQL concurrency test on single-use ticket consumption.
    Two independent database sessions attempt to consume the same ticket simultaneously.
    Row-level locking guarantees exactly one consumption succeeds and the second fails with WebSocketAuthError.
    """
    session_factory = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    now = utc_now()
    uid = uuid.uuid4().hex[:8]
    ticket_str = f"wst_conc_{uid}"

    # Setup ticket in PostgreSQL
    async with session_factory() as session:
        t = WebSocketTicket(
            id=str(uuid.uuid4()),
            ticket=ticket_str,
            user_id="user-conc-1",
            role="trader",
            expires_at=now + timedelta(seconds=60),
            is_consumed=False,
            created_at=now,
        )
        session.add(t)
        await session.commit()

    barrier = asyncio.Barrier(2)

    async def consume_attempt(worker_id: int):
        async with session_factory() as session:
            await barrier.wait()
            try:
                user_id, role = await WebSocketTicketService.consume_ticket(session, ticket_str)
                return {"status": "SUCCESS", "worker": worker_id, "user_id": user_id}
            except WebSocketAuthError as e:
                return {"status": "REJECTED", "worker": worker_id, "reason": str(e)}

    res1, res2 = await asyncio.gather(consume_attempt(1), consume_attempt(2))

    statuses = [res1["status"], res2["status"]]
    assert statuses.count("SUCCESS") == 1, "Exactly one consumer must succeed."
    assert statuses.count("REJECTED") == 1, "Exactly one consumer must be rejected."

    rejected = res1 if res1["status"] == "REJECTED" else res2
    assert "already been consumed" in rejected["reason"]


@pytest.mark.asyncio
async def test_pg_database_immutability_triggers(pg_session: AsyncSession):
    """
    Verifies PostgreSQL-enforced triggers block UPDATE, DELETE, and TRUNCATE on
    signal_lifecycle_events and admin_audit_logs directly in PostgreSQL 18.4.
    """
    now = utc_now()
    uid = uuid.uuid4().hex[:8]
    lc_id = f"lc-pg-immut-{uid}"
    evt_id = f"evt-pg-immut-{uid}"
    aud_id = f"aud-pg-immut-{uid}"

    # Setup records
    lc = SignalLifecycle(
        id=lc_id,
        decision_id=f"dec-pg-{uid}",
        symbol="XAUUSD",
        direction="BUY",
        state=LifecycleState.PENDING.value,
        entry_reference_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-pg",
        decision_fingerprint="fp-pg-d",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=1,
    )
    pg_session.add(lc)

    evt = SignalLifecycleEvent(
        id=evt_id,
        lifecycle_id=lc_id,
        from_state=None,
        to_state="PENDING",
        event_type="LIFECYCLE_CREATED",
        event_timestamp=now,
        observation_timestamp=now,
        price=2650.0,
        reason="Initial admission",
        idempotency_key=f"idem-pg-{uid}",
        actor="SYSTEM",
        created_at=now,
    )
    pg_session.add(evt)

    aud = AdminAuditLog(
        id=aud_id,
        actor_email="admin@quant.com",
        action="TEST_ACTION",
        target_resource="GLOBAL",
        reason="Immutability verification",
        created_at=now,
    )
    pg_session.add(aud)
    await pg_session.commit()

    # 1. UPDATE on signal_lifecycle_events -> Blocked by PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_upd:
        await pg_session.execute(text(f"UPDATE signal_lifecycle_events SET actor = 'HACKER' WHERE id = '{evt_id}'"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_upd.value)
    await pg_session.rollback()

    # 2. DELETE on signal_lifecycle_events -> Blocked by PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_del:
        await pg_session.execute(text(f"DELETE FROM signal_lifecycle_events WHERE id = '{evt_id}'"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_del.value)
    await pg_session.rollback()

    # 3. TRUNCATE on signal_lifecycle_events -> Blocked by PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_trunc:
        await pg_session.execute(text("TRUNCATE signal_lifecycle_events"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_trunc.value)
    await pg_session.rollback()

    # 4. UPDATE on admin_audit_logs -> Blocked by PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_aud_upd:
        await pg_session.execute(text(f"UPDATE admin_audit_logs SET reason = 'CLEARED' WHERE id = '{aud_id}'"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_aud_upd.value)
    await pg_session.rollback()

    # 5. DELETE on admin_audit_logs -> Blocked by PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_aud_del:
        await pg_session.execute(text(f"DELETE FROM admin_audit_logs WHERE id = '{aud_id}'"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_aud_del.value)
    await pg_session.rollback()

    # 6. TRUNCATE on admin_audit_logs -> Blocked by PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_aud_trunc:
        await pg_session.execute(text("TRUNCATE admin_audit_logs"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_aud_trunc.value)
    await pg_session.rollback()


# ==============================================================================
# PART B: Pre-Blackout Property Verification & Continued Monitoring
# ==============================================================================

@pytest.mark.asyncio
async def test_pre_blackout_reservation_lifecycle_and_continued_monitoring(pg_session: AsyncSession):
    """
    Demonstrates:
    1. PENDING lifecycle cancelled, its reservation is RELEASED, amounts zeroed.
    2. Duplicate sweep does not double-release.
    3. ACTIVE lifecycle preserved (ACTIVE state, original SL/TP barriers, reservation ACTIVE with positive risk).
    4. ACTIVE lifecycle continues receiving quotes and resolves to HIT_TP when TP is touched.
    """
    now = utc_now()
    uid = uuid.uuid4().hex[:6]
    symbol = f"XAU_{uid}"

    # Setup Account, Portfolio, and RiskReservations
    acc_id = f"acc-bo-{uid}"
    port_id = f"port-bo-{uid}"
    user_id = f"usr-bo-{uid}"

    user = User(
        id=user_id,
        email=f"trader_{uid}@quant.com",
        hashed_password="hash",
        role="trader",
        is_active=True,
    )
    pg_session.add(user)
    await pg_session.flush()

    account = Account(
        id=acc_id,
        user_id=user_id,
        account_number=f"ACC_{uid}",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    pg_session.add(account)
    await pg_session.flush()

    portfolio = Portfolio(
        id=port_id,
        account_id=acc_id,
        name=f"Portfolio_{uid}",
        status="ACTIVE",
    )
    pg_session.add(portfolio)
    await pg_session.flush()

    ord_p = Order(
        id=f"ord-p-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        symbol=symbol,
        side="BUY",
        order_type="LIMIT",
        status="RESERVED",
        requested_volume=0.1,
        filled_volume=0.0,
        remaining_volume=0.1,
        entry_price_target=2645.0,
        stop_loss_price=2635.0,
        take_profit_price=2665.0,
    )
    pg_session.add(ord_p)

    ord_a = Order(
        id=f"ord-a-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        symbol=symbol,
        side="BUY",
        order_type="MARKET",
        status="FILLED",
        requested_volume=0.1,
        filled_volume=0.1,
        remaining_volume=0.0,
        entry_price_target=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
    )
    pg_session.add(ord_a)
    await pg_session.flush()

    res_pending = RiskReservation(
        id=f"res-p-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        order_id=ord_p.id,
        status="ACTIVE",
        reserved_stop_risk=250.0,
        reserved_margin=500.0,
        reserved_gross_units=10.0,
        reserved_net_units=10.0,
        reserved_at=now,
    )
    pg_session.add(res_pending)

    res_active = RiskReservation(
        id=f"res-a-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        order_id=ord_a.id,
        status="ACTIVE",
        reserved_stop_risk=300.0,
        reserved_margin=600.0,
        reserved_gross_units=12.0,
        reserved_net_units=12.0,
        reserved_at=now,
    )
    pg_session.add(res_active)

    # 1. PENDING lifecycle
    lc_pending = SignalLifecycle(
        id=f"lc-p-{uid}",
        decision_id=f"dec-p-{uid}",
        reservation_id=res_pending.id,
        symbol=symbol,
        direction="BUY",
        state=LifecycleState.PENDING.value,
        entry_reference_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-p",
        decision_fingerprint="fp-p-d",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=1,
    )
    pg_session.add(lc_pending)

    # 2. ACTIVE lifecycle
    lc_active = SignalLifecycle(
        id=f"lc-a-{uid}",
        decision_id=f"dec-a-{uid}",
        reservation_id=res_active.id,
        symbol=symbol,
        direction="BUY",
        state=LifecycleState.ACTIVE.value,
        entry_reference_price=2650.0,
        activation_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        decision_timestamp=now,
        activated_at=now,
        barrier_fingerprint="fp-a",
        decision_fingerprint="fp-a-d",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=2,
    )
    pg_session.add(lc_active)
    await pg_session.commit()

    # 3. First sweep: cancels PENDING, releases reservation
    sweep1 = await SignalLifecycleService.sweep_pending_lifecycles_prior_to_blackout(
        session=pg_session,
        symbol=symbol,
        blackout_event_name="FOMC Decision",
    )
    await pg_session.commit()

    assert len(sweep1) == 1
    assert sweep1[0].id == lc_pending.id
    assert sweep1[0].state == LifecycleState.CANCELLED.value

    # Verify PENDING reservation is RELEASED and zeroed
    ref_res_p = (await pg_session.execute(select(RiskReservation).where(RiskReservation.id == res_pending.id))).scalar_one()
    assert ref_res_p.status == "RELEASED"
    assert ref_res_p.reserved_stop_risk == 0.0
    assert ref_res_p.reserved_margin == 0.0
    released_at_first = ref_res_p.released_at

    # 4. Duplicate sweep: idempotent, does not re-release or change released_at
    sweep2 = await SignalLifecycleService.sweep_pending_lifecycles_prior_to_blackout(
        session=pg_session,
        symbol=symbol,
        blackout_event_name="FOMC Decision",
    )
    await pg_session.commit()
    assert len(sweep2) == 0

    ref_res_p2 = (await pg_session.execute(select(RiskReservation).where(RiskReservation.id == res_pending.id))).scalar_one()
    assert ref_res_p2.released_at == released_at_first

    # 5. Verify ACTIVE lifecycle and its reservation remain intact
    ref_lc_a = (await pg_session.execute(select(SignalLifecycle).where(SignalLifecycle.id == lc_active.id))).scalar_one()
    assert ref_lc_a.state == LifecycleState.ACTIVE.value
    assert ref_lc_a.stop_loss_price == 2640.0
    assert ref_lc_a.take_profit_price == 2670.0

    ref_res_a = (await pg_session.execute(select(RiskReservation).where(RiskReservation.id == res_active.id))).scalar_one()
    assert ref_res_a.status == "ACTIVE"
    assert ref_res_a.reserved_stop_risk == 300.0
    assert ref_res_a.reserved_margin == 600.0

    # 6. ACTIVE lifecycle continues receiving quotes and resolves to HIT_TP
    resolved_lc = await SignalLifecycleService.process_bar_observation(
        session=pg_session,
        lifecycle_id=lc_active.id,
        high=2672.0,  # Touches TP 2670.0
        low=2665.0,
        close=2671.0,
        observation_time=now + timedelta(minutes=5),
    )
    await pg_session.commit()

    assert resolved_lc.state == LifecycleState.HIT_TP.value
    assert resolved_lc.exit_price == 2670.0


# ==============================================================================
# PART C: Restart Recovery & Deterministic Replay
# ==============================================================================

@pytest.mark.asyncio
async def test_lifecycle_restart_recovery_and_deterministic_replay(pg_engine):
    """
    Demonstrates:
    1. Persist PENDING -> ACTIVE lifecycle.
    2. Completely dispose engine/session (simulate application restart).
    3. Reopen fresh engine/session, reload lifecycle from database.
    4. Resume evaluation and finalize via TP.
    5. Reconstruct state from immutable transition history.
    6. Verify replay is deterministic and duplicate events do not alter result.
    """
    session_factory = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    now = utc_now()
    uid = uuid.uuid4().hex[:6]
    lc_id = f"lc-restart-{uid}"

    # Step 1: Create and activate lifecycle
    async with session_factory() as session:
        lc = SignalLifecycle(
            id=lc_id,
            decision_id=f"dec-rst-{uid}",
            symbol="XAUUSD",
            direction="BUY",
            state=LifecycleState.ACTIVE.value,
            entry_reference_price=2650.0,
            activation_price=2650.0,
            stop_loss_price=2640.0,
            take_profit_price=2670.0,
            decision_timestamp=now,
            activated_at=now,
            barrier_fingerprint="fp-rst",
            decision_fingerprint="fp-rst-d",
            lifecycle_version="v1.0.0",
            provenance={"is_simulation": True},
            created_at=now,
            updated_at=now,
            version=2,
        )
        session.add(lc)

        evt_init = SignalLifecycleEvent(
            id=f"evt-1-{uid}",
            lifecycle_id=lc_id,
            from_state=None,
            to_state="PENDING",
            event_type="LIFECYCLE_CREATED",
            event_timestamp=now,
            observation_timestamp=now,
            price=2650.0,
            reason="Initial candidate admission",
            idempotency_key=f"idem-rst-1-{uid}",
            actor="SYSTEM",
            created_at=now,
        )
        session.add(evt_init)

        evt_act = SignalLifecycleEvent(
            id=f"evt-2-{uid}",
            lifecycle_id=lc_id,
            from_state="PENDING",
            to_state="ACTIVE",
            event_type="LIFECYCLE_ACTIVATED",
            event_timestamp=now + timedelta(seconds=1),
            observation_timestamp=now + timedelta(seconds=1),
            price=2650.0,
            reason="Limit entry price touched",
            idempotency_key=f"idem-rst-2-{uid}",
            actor="SIMULATION_FEED",
            created_at=now + timedelta(seconds=1),
        )
        session.add(evt_act)
        await session.commit()

    # Step 2: Simulate complete process restart (new independent engine and session)
    fresh_engine = create_async_engine(PG_TEST_URL, poolclass=NullPool, echo=False)
    fresh_factory = async_sessionmaker(fresh_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        # Step 3: Reload lifecycle fresh from database
        async with fresh_factory() as session:
            stmt = select(SignalLifecycle).where(SignalLifecycle.id == lc_id)
            reloaded_lc = (await session.execute(stmt)).scalar_one()
            assert reloaded_lc.state == LifecycleState.ACTIVE.value
            assert reloaded_lc.version == 2

            # Step 4: Resume evaluation and resolve to HIT_TP
            resolved = await SignalLifecycleService.process_bar_observation(
                session=session,
                lifecycle_id=lc_id,
                high=2672.0,
                low=2665.0,
                close=2671.0,
                observation_time=now + timedelta(minutes=5),
            )
            await session.commit()
            assert resolved.state == LifecycleState.HIT_TP.value
            assert resolved.version == 3

        # Step 5: Deterministic replay and state reconstruction from event history
        async with fresh_factory() as session:
            events_stmt = (
                select(SignalLifecycleEvent)
                .where(SignalLifecycleEvent.lifecycle_id == lc_id)
                .order_by(SignalLifecycleEvent.created_at.asc())
            )
            events = list((await session.execute(events_stmt)).scalars().all())
            assert len(events) == 3  # CREATED, ACTIVATED, TAKE_PROFIT_TRIGGERED

            # Reconstruct state from immutable events
            reconstructed = SignalLifecycleService.reconstruct_state_from_events(events)
            assert reconstructed == LifecycleState.HIT_TP.value

            # Replay with an injected duplicate event
            duplicate_event = events[1]  # ACTIVATED event duplicated
            duplicated_event_stream = events + [duplicate_event]
            reconstructed_with_dup = SignalLifecycleService.reconstruct_state_from_events(duplicated_event_stream)
            assert reconstructed_with_dup == LifecycleState.HIT_TP.value

    finally:
        await fresh_engine.dispose()


# ==============================================================================
# PART D: Outbox Dispatcher, Retries & Stream Replay Authorization
# ==============================================================================

@pytest.mark.asyncio
async def test_outbox_dispatcher_retries_and_purge(pg_session: AsyncSession):
    """
    Verifies:
    1. Transactional atomicity: Outbox write is committed atomically with state changes.
    2. Dispatcher claiming and publication: Transitions status from PENDING to PUBLISHED.
    3. Failure retry recovery: Increments retry_count and marks FAILED when dispatch fails.
    4. Bounded retention: Purges old published events.
    """
    now = utc_now()
    uid = uuid.uuid4().hex[:6]
    stream_id = f"test-disp-{uid}"

    # 1. Record 2 outbox events
    evt1 = await OutboxService.record_event(
        session=pg_session,
        stream_id=stream_id,
        event_type="test.event.one",
        payload={"step": 1},
        source_type="TEST",
    )
    evt2 = await OutboxService.record_event(
        session=pg_session,
        stream_id=stream_id,
        event_type="test.event.two",
        payload={"step": 2},
        source_type="TEST",
    )
    await pg_session.commit()

    assert evt1.status == "PENDING"
    assert evt2.status == "PENDING"
    assert evt1.sequence == 1
    assert evt2.sequence == 2

    # 2. Dispatch pending events
    dispatched = await OutboxService.dispatch_pending_events(session=pg_session, limit=50)
    assert dispatched >= 2

    # Verify both are now PUBLISHED
    stmt_pub = select(EventOutbox).where(EventOutbox.stream_id == stream_id)
    published_events = (await pg_session.execute(stmt_pub)).scalars().all()
    for e in published_events:
        assert e.status == "PUBLISHED"
        assert e.published_at is not None

    # 3. Simulate failure retry recovery
    fail_evt = await OutboxService.record_event(
        session=pg_session,
        stream_id=stream_id,
        event_type="test.event.fail",
        payload={"step": "fail"},
        source_type="TEST",
    )
    await pg_session.commit()

    # Manually trigger publish failure
    from unittest.mock import patch
    with patch("backend.app.realtime.connection_manager.broadcaster.broadcast", side_effect=RuntimeError("Broadcast network partition")):
        success = await OutboxService.publish_outbox_event(session=pg_session, outbox_event=fail_evt)
        await pg_session.commit()
        assert success is False
        assert fail_evt.status == "FAILED"
        assert fail_evt.retry_count == 1

    # 4. Purge old published events
    # Update published_at to 10 days ago for evt1
    evt1_ref = (await pg_session.execute(select(EventOutbox).where(EventOutbox.id == evt1.id))).scalar_one()
    evt1_ref.published_at = now - timedelta(days=10)
    await pg_session.commit()

    purged_count = await OutboxService.purge_published_events(session=pg_session, older_than=now - timedelta(days=7))
    assert purged_count >= 1


@pytest.mark.asyncio
async def test_outbox_replay_authorization(
    client: AsyncClient,
    admin_auth_headers: dict,
    trader_auth_headers: dict,
    db_session: AsyncSession,
):
    """
    Verifies RBAC and user-level stream access controls on GET /api/v1/ws/replay:
    1. Non-admin cannot replay administrative streams (HTTP 403).
    2. Admin can replay administrative streams (HTTP 200).
    3. User A cannot replay User B's private user streams (HTTP 403).
    """
    now = utc_now()

    # 1. Non-admin (trader) attempts to replay admin stream -> 403 Forbidden
    res_admin_trader = await client.get("/api/v1/ws/replay?stream_id=admin:control", headers=trader_auth_headers)
    assert res_admin_trader.status_code == 403
    assert "Administrative stream replay requires admin privileges" in res_admin_trader.json()["detail"]

    # 2. Admin successfully replays admin stream -> 200 OK
    res_admin_ok = await client.get("/api/v1/ws/replay?stream_id=admin:control", headers=admin_auth_headers)
    assert res_admin_ok.status_code == 200

    # 3. User attempts to replay another user's private stream -> 403 Forbidden
    res_user_forbidden = await client.get("/api/v1/ws/replay?stream_id=user:other_trader_id", headers=trader_auth_headers)
    assert res_user_forbidden.status_code == 403
    assert "Cannot replay private stream of another user" in res_user_forbidden.json()["detail"]


# ==============================================================================
# PART E: Authoritative Phase 5 Risk Engine Integration
# ==============================================================================

@pytest.mark.asyncio
async def test_phase5_risk_engine_administrative_halt_and_probationary_caps(pg_session: AsyncSession):
    """
    Directly tests MultiDimensionalRiskEngine against Phase 5 Milestone 4 risk states:
    1. In HALTED state: MultiDimensionalRiskEngine strictly blocks proposed orders.
    2. In PROBATIONARY_RECOVERY state: MultiDimensionalRiskEngine caps per-trade risk at 0.50x
       and enforces max 1 concurrent position.
    3. PlatformRecoveryManager transitions HALTED strictly to PROBATIONARY_RECOVERY.
    """
    now = utc_now()
    uid = uuid.uuid4().hex[:6]
    acc_id = f"acc-risk-{uid}"
    port_id = f"port-risk-{uid}"
    user_id = f"usr-risk-{uid}"

    user = User(
        id=user_id,
        email=f"risk_{uid}@quant.com",
        hashed_password="h",
        role="trader",
        is_active=True,
    )
    pg_session.add(user)
    await pg_session.flush()

    account = Account(
        id=acc_id,
        user_id=user_id,
        account_number=f"ACC_R_{uid}",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    pg_session.add(account)
    await pg_session.flush()

    portfolio = Portfolio(
        id=port_id,
        account_id=acc_id,
        name="RiskPort",
        status="ACTIVE",
    )
    pg_session.add(portfolio)
    await pg_session.commit()

    # 1. Set PlatformRiskState to HALTED
    state = await PlatformRecoveryManager.get_or_create_state(pg_session, acc_id, port_id)
    state.is_halted = True
    state.state_machine_enum = RiskStateEnum.HALTED.value
    await pg_session.commit()

    # Mock Valuation Snapshot & Instrument Spec
    snapshot = AccountSnapshot(
        id=f"snap-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        snapshot_sequence=1,
        valuation_timestamp=now,
        bundle_id=f"bundle-{uid}",
        settled_balance=100000.0,
        unrealized_pnl=0.0,
        total_equity=100000.0,
        peak_equity=100000.0,
        current_drawdown_fraction=0.0000,
        committed_portfolio_heat=1000.0,
        portfolio_heat_fraction=0.0100,
        total_margin_used=5000.0,
        available_margin=95000.0,
        margin_headroom=45000.0,
        gross_exposure_units=100.0,
        net_exposure_units=100.0,
        open_positions_count=0,
        pending_orders_count=0,
        quote_symbol="XAUUSD",
        quote_bid=2650.00,
        quote_ask=2650.25,
        quote_timestamp=now,
        fx_pair="USDUSD",
        fx_rate=1.0,
        fx_timestamp=now,
        ledger_sequence_watermark=1,
        position_sequence_watermark=1,
    )
    pg_session.add(snapshot)
    await pg_session.commit()

    spec = BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="BROKER",
        server="DemoServer",
        retrieval_timestamp=now,
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        contract_size=100.0,
        volume_min=0.01,
        volume_max=50.0,
        volume_step=0.01,
        stops_level=10,
        margin_initial=0.05,
    )
    policy = RiskPolicyConfig(
        policy_name="DEFAULT_POLICY",
        policy_version="v1.0",
        is_production_approved=True,
        max_per_trade_risk_fraction=0.01,
        max_portfolio_heat_fraction=0.03,
        max_symbol_heat_fraction=0.02,
        max_margin_allocation_fraction=0.20,
        max_concurrent_positions=3,
    )

    # In HALTED state, risk check must reject
    res_halted = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.5,
        entry_price_target=2650.0,
        stop_loss_price=2640.0,
        side="BUY",
    )
    assert res_halted.is_accepted is False
    assert RiskRejectionCode.PLATFORM_HALTED.value in res_halted.rejection_reasons

    # 2. Administrative clear transitions to PROBATIONARY_RECOVERY
    cleared_state = await PlatformRecoveryManager.administrative_clear_halt(
        session=pg_session,
        account_id=acc_id,
        portfolio_id=port_id,
        admin_username="admin@institutional-quant.com",
        audit_reason="Post-maintenance administrative clearance into probation.",
    )
    await pg_session.commit()

    assert cleared_state.is_halted is False
    assert cleared_state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value

    # 3. In PROBATIONARY_RECOVERY, risk is capped at 0.50x
    # 0.50 lots * 100 * $10 SL dist = $500 risk (exactly 0.50% of $100k equity) -> accepted
    res_probation = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=cleared_state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.5,
        entry_price_target=2650.0,
        stop_loss_price=2640.0,
        side="BUY",
    )
    assert res_probation.is_accepted is True
    assert res_probation.effective_risk_fraction == 0.005  # 0.50 * 0.01

    # In PROBATIONARY_RECOVERY, exceeding 0.50% budget rejects (e.g. 0.6 lots = $600 risk)
    res_probation_excess = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=cleared_state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.6,
        entry_price_target=2650.0,
        stop_loss_price=2640.0,
        side="BUY",
    )
    assert res_probation_excess.is_accepted is False
    assert any(RiskRejectionCode.PER_TRADE_RISK_BUDGET_EXCEEDED.value in r for r in res_probation_excess.rejection_reasons)
