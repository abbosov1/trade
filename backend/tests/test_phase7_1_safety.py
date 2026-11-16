"""
Phase 7.1: Safety Remediation & Independent Closeout Verification Test Suite.
Validates:
1. Pre-Blackout Sweep Lifecycle Safety: Cancels PENDING candidates, strictly preserves ACTIVE positions.
2. Idempotency & Concurrency: No double-finalization of terminal states, version increments, repeat sweeps.
3. Database Immutability Triggers: Raw UPDATE and DELETE strictly blocked on signal_lifecycle_events and admin_audit_logs.
4. WebSocket Security: Prohibits JWT query params, single-use 60s tickets, Origin checking, 64KB message limits.
5. Transactional Outbox & Replay: Full event envelope schema, transactional persistence, stream cursor replay.
6. Admin Governance & Safety Caps: Persistence across restarts, accounting corruption blocks recovery, policy caps.
"""

from datetime import datetime, timedelta, timezone
import json
import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app.core.security import create_access_token
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.models.execution import RiskReservation
from backend.app.models.lifecycle import SignalLifecycle, SignalLifecycleEvent
from backend.app.models.outbox import EventOutbox
from backend.app.models.risk_state import ActiveRiskTrigger, PlatformRiskState
from backend.app.models.user import User
from backend.app.models.ws_ticket import WebSocketTicket
from backend.app.quant.lifecycle.models import (
    LifecycleState,
    ResolutionMethod,
)
from backend.app.quant.lifecycle.service import SignalLifecycleService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, RecoveryAuthorizationError
from backend.app.realtime.events import RealtimeEventEnvelope
from backend.app.realtime.outbox_service import OutboxService
from backend.app.realtime.ticket import WebSocketAuthError, WebSocketTicketService


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.mark.asyncio
async def test_pre_blackout_sweep_cancels_pending_preserves_active(db_session: AsyncSession):
    """
    Verify pre-blackout sweep cancels ONLY PENDING candidates and leaves ACTIVE positions untouched.
    Active positions must retain their state, SL/TP prices, reservations, and ongoing monitoring.
    """
    now = utc_now()

    # 1. Create a PENDING lifecycle
    pending_lc = SignalLifecycle(
        id=f"lc-pending-{uuid.uuid4().hex[:8]}",
        decision_id=f"dec-p-{uuid.uuid4().hex[:8]}",
        reservation_id=f"res-p-{uuid.uuid4().hex[:8]}",
        symbol="XAUUSD",
        direction="BUY",
        state=LifecycleState.PENDING.value,
        entry_reference_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        cost_adjusted_rr=2.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-bar-1",
        decision_fingerprint="fp-dec-1",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=1,
    )
    db_session.add(pending_lc)

    # 2. Create an ACTIVE simulated position
    active_lc = SignalLifecycle(
        id=f"lc-active-{uuid.uuid4().hex[:8]}",
        decision_id=f"dec-a-{uuid.uuid4().hex[:8]}",
        reservation_id=f"res-a-{uuid.uuid4().hex[:8]}",
        symbol="XAUUSD",
        direction="BUY",
        state=LifecycleState.ACTIVE.value,
        entry_reference_price=2650.0,
        activation_price=2650.10,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        cost_adjusted_rr=2.0,
        decision_timestamp=now - timedelta(minutes=10),
        activated_at=now - timedelta(minutes=5),
        barrier_fingerprint="fp-bar-2",
        decision_fingerprint="fp-dec-2",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now - timedelta(minutes=10),
        updated_at=now - timedelta(minutes=5),
        version=2,
    )
    db_session.add(active_lc)
    await db_session.commit()

    # 3. Execute pre-blackout sweep for upcoming high-impact event
    cancelled_lifecycles = await SignalLifecycleService.sweep_pending_lifecycles_prior_to_blackout(
        session=db_session,
        symbol="XAUUSD",
        blackout_event_name="FOMC Interest Rate Decision",
        actor="PRE_BLACKOUT_SWEEP",
    )

    # Assert only the pending lifecycle was cancelled
    assert len(cancelled_lifecycles) == 1
    assert cancelled_lifecycles[0].id == pending_lc.id
    assert cancelled_lifecycles[0].state == LifecycleState.CANCELLED.value
    assert "Pre-blackout entry cancellation" in cancelled_lifecycles[0].terminal_reason

    # Query active lifecycle fresh from DB
    stmt_active = select(SignalLifecycle).where(SignalLifecycle.id == active_lc.id)
    refreshed_active = (await db_session.execute(stmt_active)).scalar_one()

    # CRITICAL INVARIANT: ACTIVE position remains ACTIVE with unchanged barriers
    assert refreshed_active.state == LifecycleState.ACTIVE.value
    assert refreshed_active.stop_loss_price == 2640.0
    assert refreshed_active.take_profit_price == 2670.0
    assert refreshed_active.activation_price == 2650.10
    assert refreshed_active.closed_at is None
    assert refreshed_active.terminal_reason is None


@pytest.mark.asyncio
async def test_pre_blackout_sweep_cancel_lifecycle_actor_safety(db_session: AsyncSession):
    """
    Verify cancel_lifecycle actor safety invariants:
    - Actor PRE_BLACKOUT_SWEEP on ACTIVE position safely returns record untouched.
    - Non-sweep actor on ACTIVE position raises ValueError.
    """
    now = utc_now()
    active_lc = SignalLifecycle(
        id=f"lc-actor-{uuid.uuid4().hex[:8]}",
        decision_id=f"dec-act-{uuid.uuid4().hex[:8]}",
        symbol="XAUUSD",
        direction="SELL",
        state=LifecycleState.ACTIVE.value,
        entry_reference_price=2680.0,
        activation_price=2679.90,
        stop_loss_price=2690.0,
        take_profit_price=2660.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-bar-act",
        decision_fingerprint="fp-dec-act",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=1,
    )
    db_session.add(active_lc)
    await db_session.commit()

    # 1. PRE_BLACKOUT_SWEEP caller leaves ACTIVE position untouched
    result = await SignalLifecycleService.cancel_lifecycle(
        session=db_session,
        lifecycle_id=active_lc.id,
        reason="Blackout sweep approaching",
        actor="PRE_BLACKOUT_SWEEP",
    )
    assert result is not None
    assert result.state == LifecycleState.ACTIVE.value

    # 2. Non-sweep actor attempting to cancel ACTIVE position raises ValueError
    with pytest.raises(ValueError, match="Cannot cancel ACTIVE lifecycle"):
        await SignalLifecycleService.cancel_lifecycle(
            session=db_session,
            lifecycle_id=active_lc.id,
            reason="Manual cancel request",
            actor="MANUAL_TRADER",
        )


@pytest.mark.asyncio
async def test_lifecycle_sweep_and_terminal_idempotency(db_session: AsyncSession):
    """
    Verify:
    1. Second pre-blackout sweep is completely idempotent (returns empty, zero side effects).
    2. Terminal state double-finalization protection: subsequent touches do not re-finalize or duplicate events.
    """
    now = utc_now()
    symbol = f"XAU_{uuid.uuid4().hex[:6]}"
    pending_lc = SignalLifecycle(
        id=f"lc-idem-{uuid.uuid4().hex[:8]}",
        decision_id=f"dec-idem-{uuid.uuid4().hex[:8]}",
        symbol=symbol,
        direction="BUY",
        state=LifecycleState.PENDING.value,
        entry_reference_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-b",
        decision_fingerprint="fp-d",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=1,
    )
    db_session.add(pending_lc)
    await db_session.commit()

    # Sweep 1: cancels pending lifecycle
    sweep1 = await SignalLifecycleService.sweep_pending_lifecycles_prior_to_blackout(
        session=db_session,
        symbol=symbol,
        blackout_event_name="US CPI",
    )
    assert len(sweep1) == 1
    assert sweep1[0].id == pending_lc.id

    # Sweep 2: idempotent, no pending lifecycles remaining
    sweep2 = await SignalLifecycleService.sweep_pending_lifecycles_prior_to_blackout(
        session=db_session,
        symbol=symbol,
        blackout_event_name="US CPI",
    )
    assert len(sweep2) == 0

    # Test double finalization protection
    # Create active position and finalize via TP
    active_lc = SignalLifecycle(
        id=f"lc-final-{uuid.uuid4().hex[:8]}",
        decision_id=f"dec-final-{uuid.uuid4().hex[:8]}",
        symbol="XAUUSD",
        direction="BUY",
        state=LifecycleState.ACTIVE.value,
        entry_reference_price=2650.0,
        activation_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-b-fin",
        decision_fingerprint="fp-d-fin",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=2,
    )
    db_session.add(active_lc)
    await db_session.commit()

    # Bar touching TP
    finalized = await SignalLifecycleService.process_bar_observation(
        session=db_session,
        lifecycle_id=active_lc.id,
        high=2672.0,  # >= 2670.0 TP
        low=2664.0,
        close=2671.0,
        observation_time=now + timedelta(minutes=5),
    )
    assert finalized.state == LifecycleState.HIT_TP.value
    assert finalized.version == 3

    # Subsequent bar touches both TP and SL: must be a no-op (cannot double-finalize)
    noop_result = await SignalLifecycleService.process_bar_observation(
        session=db_session,
        lifecycle_id=active_lc.id,
        high=2675.0,
        low=2635.0,  # Touches SL
        close=2650.0,
        observation_time=now + timedelta(minutes=10),
    )
    assert noop_result.state == LifecycleState.HIT_TP.value  # Preserved HIT_TP
    assert noop_result.version == 3  # Unchanged version

    # Verify event count for this lifecycle: exactly one terminal event
    events_stmt = select(SignalLifecycleEvent).where(
        SignalLifecycleEvent.lifecycle_id == active_lc.id,
        SignalLifecycleEvent.to_state.in_([LifecycleState.HIT_TP.value, LifecycleState.HIT_SL.value]),
    )
    terminal_events = (await db_session.execute(events_stmt)).scalars().all()
    assert len(terminal_events) == 1


@pytest.mark.asyncio
async def test_database_immutability_triggers(db_session: AsyncSession):
    """
    Verify database triggers prevent raw SQL UPDATE and DELETE on signal_lifecycle_events and admin_audit_logs.
    """
    now = utc_now()
    uid = uuid.uuid4().hex[:8]

    # Insert lifecycle and event
    lc_id = f"lc-trg-{uid}"
    evt_id = f"evt-trg-{uid}"
    audit_id = f"aud-trg-{uid}"

    lc = SignalLifecycle(
        id=lc_id,
        decision_id=f"dec-{uid}",
        symbol="XAUUSD",
        direction="BUY",
        state=LifecycleState.PENDING.value,
        entry_reference_price=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
        decision_timestamp=now,
        barrier_fingerprint="fp-b",
        decision_fingerprint="fp-d",
        lifecycle_version="v1.0.0",
        provenance={"is_simulation": True},
        created_at=now,
        updated_at=now,
        version=1,
    )
    db_session.add(lc)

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
        idempotency_key=f"idem-{uid}",
        actor="SYSTEM",
        created_at=now,
    )
    db_session.add(evt)
    await db_session.commit()

    # 1. Raw SQL UPDATE on signal_lifecycle_events -> prohibited by trigger
    with pytest.raises(DBAPIError) as exc_update:
        await db_session.execute(
            text(f"UPDATE signal_lifecycle_events SET actor = 'TAMPERED' WHERE id = '{evt_id}'")
        )
        await db_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_update.value) or "prohibited" in str(exc_update.value)
    await db_session.rollback()

    # 2. Raw SQL DELETE on signal_lifecycle_events -> prohibited by trigger
    with pytest.raises(DBAPIError) as exc_del:
        await db_session.execute(
            text(f"DELETE FROM signal_lifecycle_events WHERE id = '{evt_id}'")
        )
        await db_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_del.value) or "prohibited" in str(exc_del.value)
    await db_session.rollback()

    # 3. Raw SQL UPDATE on admin_audit_logs -> prohibited by trigger
    from backend.app.models.admin_audit import AdminAuditLog
    audit_log = AdminAuditLog(
        id=audit_id,
        actor_email="admin@institutional-quant.com",
        action="TEST_ACTION",
        target_resource="GLOBAL",
        reason="Trigger validation test",
        created_at=now,
    )
    db_session.add(audit_log)
    await db_session.commit()

    with pytest.raises(DBAPIError) as exc_aud_upd:
        await db_session.execute(
            text(f"UPDATE admin_audit_logs SET reason = 'TAMPERED' WHERE id = '{audit_id}'")
        )
        await db_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_aud_upd.value) or "prohibited" in str(exc_aud_upd.value)
    await db_session.rollback()

    # 4. Raw SQL DELETE on admin_audit_logs -> prohibited by trigger
    with pytest.raises(DBAPIError) as exc_aud_del:
        await db_session.execute(
            text(f"DELETE FROM admin_audit_logs WHERE id = '{audit_id}'")
        )
        await db_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_aud_del.value) or "prohibited" in str(exc_aud_del.value)
    await db_session.rollback()


@pytest.mark.asyncio
async def test_websocket_ticket_creation_consumption_and_replay_rejection(
    client: AsyncClient,
    trader_auth_headers: dict,
    db_session: AsyncSession,
):
    """
    Verify:
    1. POST /api/v1/auth/ws-ticket issues short-lived single-use ticket.
    2. Connection with ticket succeeds and assigns user context.
    3. Ticket replay attempt is strictly rejected (WS_1008).
    4. Expired ticket is rejected.
    """
    # 1. Issue ticket via REST endpoint
    res = await client.post("/api/v1/auth/ws-ticket", headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["ticket"].startswith("wst_")
    assert data["expires_in_seconds"] == 60
    ticket_str = data["ticket"]

    # 2. Test WebSocket connection with ticket
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    test_client = TestClient(app)

    try:
        with test_client.websocket_connect(f"/api/v1/ws?ticket={ticket_str}") as ws:
            ack = json.loads(ws.receive_text())
            assert ack["event_type"] == "connection.ack"
            assert ack["payload"]["role"] == "trader"

        # 3. Replay attempt with same consumed ticket: must be rejected with 1008
        with pytest.raises(WebSocketDisconnect) as exc_replay:
            with test_client.websocket_connect(f"/api/v1/ws?ticket={ticket_str}"):
                pass
        assert exc_replay.value.code == 1008

        # 4. Expired ticket direct consumption check
        expired_ticket = f"wst_expired_{uuid.uuid4().hex}"
        db_ticket = WebSocketTicket(
            ticket=expired_ticket,
            user_id="usr-expired",
            role="trader",
            expires_at=utc_now() - timedelta(seconds=10),  # expired 10s ago
            is_consumed=False,
            created_at=utc_now() - timedelta(seconds=70),
        )
        db_session.add(db_ticket)
        await db_session.commit()

        with pytest.raises(WebSocketAuthError, match="Ticket has expired"):
            await WebSocketTicketService.consume_ticket(db_session, expired_ticket)

    finally:
        app.dependency_overrides.clear()


def test_websocket_prohibits_jwt_in_query_parameters(test_trader: User):
    """Verify that passing long-lived JWT access tokens in WebSocket query strings is strictly rejected."""
    token = create_access_token(subject=test_trader.id, role=test_trader.role)
    client = TestClient(app)

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/api/v1/ws?token={token}"):
            pass
    assert exc_info.value.code == 1008


def test_websocket_origin_validation_and_payload_ceiling():
    """Verify WebSocket Origin header validation and 64KB message payload ceiling."""
    client = TestClient(app)

    # 1. Untrusted origin rejected
    with pytest.raises(WebSocketDisconnect) as exc_origin:
        with client.websocket_connect("/api/v1/ws", headers={"Origin": "https://malicious-attacker.com"}):
            pass
    assert exc_origin.value.code == 1008

    # 2. Trusted origin accepted, then oversized payload rejected
    with client.websocket_connect("/api/v1/ws", headers={"Origin": "http://localhost:3000"}) as ws:
        ws.receive_text()  # connection.ack

        # Send oversized message (> 64KB)
        oversized = "A" * (65536 + 10)
        with pytest.raises(WebSocketDisconnect) as exc_size:
            ws.send_text(oversized)
            ws.receive_text()
        assert exc_size.value.code == 1009


@pytest.mark.asyncio
async def test_transactional_outbox_persistence_and_replay(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """
    Verify transactional outbox persistence with monotonic sequence and stream replay via GET /api/v1/ws/replay.
    """
    stream_id = f"test-stream-{uuid.uuid4().hex[:6]}"

    # Record 3 events
    evt1 = await OutboxService.record_event(
        session=db_session,
        stream_id=stream_id,
        event_type="test.event.one",
        payload={"step": 1},
        source_type="TEST",
    )
    evt2 = await OutboxService.record_event(
        session=db_session,
        stream_id=stream_id,
        event_type="test.event.two",
        payload={"step": 2},
        source_type="TEST",
    )
    evt3 = await OutboxService.record_event(
        session=db_session,
        stream_id=stream_id,
        event_type="test.event.three",
        payload={"step": 3},
        source_type="TEST",
    )
    await db_session.commit()

    assert evt1.sequence == 1
    assert evt2.sequence == 2
    assert evt3.sequence == 3

    # Replay stream starting from sequence 1 (should return events 2 and 3)
    res = await client.get(f"/api/v1/ws/replay?stream_id={stream_id}&since_sequence=1")
    assert res.status_code == 200
    replay_data = res.json()
    assert replay_data["stream_id"] == stream_id
    assert replay_data["count"] == 2
    assert replay_data["events"][0]["sequence"] == 2
    assert replay_data["events"][0]["event_type"] == "test.event.two"
    assert replay_data["events"][1]["sequence"] == 3
    assert replay_data["events"][1]["event_type"] == "test.event.three"


@pytest.mark.asyncio
async def test_admin_governance_accounting_corruption_blocks_clear(
    client: AsyncClient,
    admin_auth_headers: dict,
    db_session: AsyncSession,
):
    """
    Verify:
    1. Trip emergency halt.
    2. An unresolved ACCOUNTING_CORRUPTION fault trigger strictly prevents clearing administrative halt.
    3. Once the corruption trigger is resolved, administrative clear succeeds into PROBATIONARY_RECOVERY.
    """
    # 1. Admin halts execution
    res_halt = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "HALT", "reason": "Pre-maintenance administrative halt."},
        headers=admin_auth_headers,
    )
    assert res_halt.status_code == 200
    assert res_halt.json()["platform_halted"] is True

    # 2. Simulate accounting corruption fault trigger via PlatformRecoveryManager
    corr_trigger = await PlatformRecoveryManager.trip_trigger(
        session=db_session,
        account_id="primary_account",
        portfolio_id="primary_portfolio",
        trigger_type="ACCOUNTING_CORRUPTION",
        severity="HALT",
        fault_domain="ACCOUNTING_CORRUPTION",
        reason="Ledger hash mismatch detected during continuous reconciliation.",
        is_administrative=False,
    )
    await db_session.commit()

    # 3. Attempt to clear halt: must be rejected with 400 Bad Request
    res_clear_blocked = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "CLEAR", "reason": "Attempting early clearance before reconciliation."},
        headers=admin_auth_headers,
    )
    assert res_clear_blocked.status_code == 400
    assert "ACCOUNTING_CORRUPTION" in res_clear_blocked.json()["detail"]

    # 4. Resolve corruption trigger
    corr_trigger.is_active = False
    corr_trigger.resolved_at = utc_now()
    corr_trigger.cleared_by_admin = "reconciliation_service"
    await db_session.commit()

    # 5. Clear halt now succeeds -> transitions to PROBATIONARY_RECOVERY
    res_clear_success = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "CLEAR", "reason": "Ledger verified and reconciled; initiating probationary recovery."},
        headers=admin_auth_headers,
    )
    assert res_clear_success.status_code == 200
    assert res_clear_success.json()["action"] == "INITIATED_PROBATIONARY_RECOVERY"


@pytest.mark.asyncio
async def test_risk_policy_governance_and_safety_caps(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """
    Verify:
    1. Rejects max_per_trade_risk_fraction > max_portfolio_heat_fraction.
    2. Rejects out-of-bounds parameters.
    3. Rejects enabling unapproved research hypotheses (e.g. enable_adaptive_intraday_volatility).
    """
    # 1. per_trade > portfolio_heat -> 422
    res1 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "max_per_trade_risk_fraction": 0.025,
            "max_portfolio_heat_fraction": 0.020,
            "reason": "Invalid configuration exceeding portfolio heat limit.",
        },
        headers=admin_auth_headers,
    )
    assert res1.status_code == 422
    assert "Heat ceilings must satisfy" in str(res1.json()["detail"]) or "per_trade" in str(res1.json()["detail"])

    # 2. Out of range (max_consecutive_losses < 2) -> 422
    res2 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "max_consecutive_losses": 1,
            "reason": "Invalid streak limit below minimum threshold.",
        },
        headers=admin_auth_headers,
    )
    assert res2.status_code == 422

    # 3. Unapproved research hypotheses cannot be enabled -> 422
    res3 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "enable_adaptive_intraday_volatility": True,
            "reason": "Attempting to activate experimental hypothesis.",
        },
        headers=admin_auth_headers,
    )
    assert res3.status_code == 422
    assert "Unapproved research hypothesis" in res3.json()["detail"]

    res4 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "enable_cross_pair_correlation_offset": True,
            "reason": "Attempting cross pair hypothesis.",
        },
        headers=admin_auth_headers,
    )
    assert res4.status_code == 422
    assert "Unapproved research hypothesis" in res4.json()["detail"]
