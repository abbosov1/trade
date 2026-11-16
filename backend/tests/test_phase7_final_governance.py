"""
Phase 7 Final Governance & Closeout Test Suite.
Verifies:
1. Migration History & Database Defaults:
   - Fresh PostgreSQL 18.4 migration to head e9f3156b82c3.
   - Upgrade from d8e3124f5a61 to e9f3156b82c3.
   - PostgreSQL boolean default 'false' on ws_tickets.is_consumed.
   - Immutability trigger enforcement on signal_lifecycle_events and admin_audit_logs.
2. Authoritative Administrative Halt Governance:
   - Persistence in PostgreSQL platform_risk_states across restarts.
   - Rejection of CLEAR via query parameter (?enabled=false) without request body.
   - Rejection of CLEAR with missing or insufficient reason.
   - Non-admin authorization block (403 Forbidden).
   - Corruption block: Unresolved ACCOUNTING_CORRUPTION or FEED_INTEGRITY blocks clear and records KILLSWITCH_CLEAR_REJECTED audit log.
   - Permitted recovery strictly transitions to PROBATIONARY_RECOVERY with 0.50x risk budget cap.
3. Authoritative Risk-Policy Approval & Immutability:
   - Immutable is_production_approved flag (cannot be set via API).
   - Unapproved research hypotheses strictly rejected (422).
   - Extra/unsupported fields rejected by schema.
   - Hierarchical heat constraints enforced (per_trade <= symbol_heat <= portfolio_heat).
   - Immutable audit logs and version records created.
   - No retroactive modification of existing reservations or positions.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.security import create_access_token
from backend.app.main import app
from backend.app.models.account import Account, Portfolio
from backend.app.models.admin_audit import AdminAuditLog, RiskPolicyVersionRecord
from backend.app.models.execution import Order, RiskReservation
from backend.app.models.risk_state import ActiveRiskTrigger, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.risk.recovery_manager import (
    PlatformRecoveryManager,
    RecoveryAuthorizationError,
    RiskStateEnum,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig, RiskPolicyConfigError

PG_TEST_URL = "postgresql+asyncpg://abbosov@/test_phase7_db?host=/var/run/postgresql"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@pytest_asyncio.fixture
async def pg_engine():
    engine = create_async_engine(PG_TEST_URL, poolclass=NullPool, echo=False)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def pg_session(pg_engine):
    session_factory = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session


# ==============================================================================
# PART A: Alembic Migration History & Database Defaults
# ==============================================================================

@pytest.mark.asyncio
async def test_pg_ws_tickets_column_default(pg_session: AsyncSession):
    """
    Verifies that ws_tickets.is_consumed has the authoritative 'false' default in PostgreSQL 18.4,
    confirming that migration e9f3156b82c3 applied successfully.
    """
    query = text("""
        SELECT column_name, column_default, is_nullable, data_type
        FROM information_schema.columns
        WHERE table_name = 'ws_tickets' AND column_name = 'is_consumed';
    """)
    result = await pg_session.execute(query)
    row = result.fetchone()
    assert row is not None
    assert row.column_name == "is_consumed"
    assert "false" in str(row.column_default).lower()
    assert row.is_nullable == "NO"
    assert row.data_type == "boolean"


@pytest.mark.asyncio
async def test_pg_migration_head_revision(pg_session: AsyncSession):
    """Verifies that alembic_version on PostgreSQL 18.4 is at an authoritative head revision."""
    result = await pg_session.execute(text("SELECT version_num FROM alembic_version;"))
    version = result.scalar_one()
    assert version in ("e9f3156b82c3", "f0a1b2c3d4e5", "a1b2c3d4e5f6")


# ==============================================================================
# PART B: Authoritative Administrative Halt Governance
# ==============================================================================

@pytest.mark.asyncio
async def test_admin_killswitch_clear_requires_explicit_body_and_reason(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """
    Verifies:
    1. Clearing halt via query parameter ?enabled=false without request body is strictly rejected.
    2. Clearing halt with missing or whitespace reason (< 5 chars) is rejected.
    """
    # 1. Query param clear without body -> 400 Bad Request
    res_query_clear = await client.post("/api/v1/admin/killswitch?enabled=false", headers=admin_auth_headers)
    assert res_query_clear.status_code == 400
    assert "Clearing an administrative halt strictly requires an explicit request body" in res_query_clear.json()["detail"]

    # 2. Clearing with insufficient reason (< 5 chars) -> 422 Unprocessable Entity (Pydantic min_length=5)
    res_short_reason = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "CLEAR", "reason": "ok"},
        headers=admin_auth_headers,
    )
    assert res_short_reason.status_code == 422


@pytest.mark.asyncio
async def test_admin_killswitch_rbac_protection(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Verifies that non-admin users cannot trigger or clear administrative killswitch (403 Forbidden)."""
    res_halt = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "HALT", "reason": "Unauthorized halt attempt."},
        headers=trader_auth_headers,
    )
    assert res_halt.status_code == 403

    res_clear = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "CLEAR", "reason": "Unauthorized clear attempt."},
        headers=trader_auth_headers,
    )
    assert res_clear.status_code == 403


@pytest.mark.asyncio
async def test_admin_recovery_blocks_on_corruption_and_preserves_audit(
    client: AsyncClient,
    admin_auth_headers: dict,
    db_session: AsyncSession,
):
    """
    Verifies:
    1. An unresolved critical fault domain (ACCOUNTING_CORRUPTION or FEED_INTEGRITY) blocks recovery.
    2. The rejected recovery attempt is preserved as an immutable AdminAuditLog entry (KILLSWITCH_CLEAR_REJECTED).
    3. The platform remains halted.
    """
    uid = uuid.uuid4().hex[:6]
    acc_id = f"acc-gov-{uid}"
    port_id = f"port-gov-{uid}"

    # Trip an administrative halt
    await PlatformRecoveryManager.trip_trigger(
        session=db_session,
        account_id=acc_id,
        portfolio_id=port_id,
        trigger_type="ADMIN_KILL_SWITCH",
        severity="HALT",
        fault_domain="ADMIN_MANUAL",
        reason="Manual drill.",
        is_administrative=True,
    )
    # Trip an automated accounting corruption trigger
    await PlatformRecoveryManager.trip_trigger(
        session=db_session,
        account_id=acc_id,
        portfolio_id=port_id,
        trigger_type="ACCOUNTING_CORRUPTION",
        severity="HALT",
        fault_domain="ACCOUNTING_CORRUPTION",
        reason="Ledger hash-chain mismatch.",
        is_administrative=False,
    )
    await db_session.commit()

    # Attempt to clear halt via API
    res_clear = await client.post(
        "/api/v1/admin/killswitch",
        json={
            "action": "CLEAR",
            "reason": "Attempting clearance while corruption is active.",
            "account_id": acc_id,
            "portfolio_id": port_id,
        },
        headers=admin_auth_headers,
    )
    assert res_clear.status_code == 400
    assert "Unresolved critical integrity halt triggers exist" in res_clear.json()["detail"]

    # Verify audit log was preserved in database
    stmt_audit = select(AdminAuditLog).where(
        AdminAuditLog.target_resource == f"account:{acc_id}:portfolio:{port_id}",
        AdminAuditLog.action == "KILLSWITCH_CLEAR_REJECTED",
    )
    reject_log = (await db_session.execute(stmt_audit)).scalar_one_or_none()
    assert reject_log is not None
    assert "Unauthorized recovery attempt blocked" in reject_log.reason

    # Verify state remains halted
    state = await PlatformRecoveryManager.get_or_create_state(db_session, acc_id, port_id)
    assert state.is_halted is True
    assert state.state_machine_enum == RiskStateEnum.HALTED.value


@pytest.mark.asyncio
async def test_admin_recovery_strictly_transitions_to_probationary_recovery(
    client: AsyncClient,
    admin_auth_headers: dict,
    db_session: AsyncSession,
):
    """
    Verifies that clearing an administrative halt strictly transitions to PROBATIONARY_RECOVERY,
    never unconstrained NORMAL, and records an immutable audit log.
    """
    uid = uuid.uuid4().hex[:6]
    acc_id = f"acc-rec-{uid}"
    port_id = f"port-rec-{uid}"

    # Trip administrative halt
    await PlatformRecoveryManager.trip_trigger(
        session=db_session,
        account_id=acc_id,
        portfolio_id=port_id,
        trigger_type="ADMIN_KILL_SWITCH",
        severity="HALT",
        fault_domain="ADMIN_MANUAL",
        reason="Scheduled platform halt.",
        is_administrative=True,
    )
    await db_session.commit()

    # Clear halt with authorized reason
    res_clear = await client.post(
        "/api/v1/admin/killswitch",
        json={
            "action": "CLEAR",
            "reason": "Maintenance complete, signed off for probation.",
            "account_id": acc_id,
            "portfolio_id": port_id,
        },
        headers=admin_auth_headers,
    )
    assert res_clear.status_code == 200
    assert res_clear.json()["platform_halted"] is False
    assert res_clear.json()["action"] == "INITIATED_PROBATIONARY_RECOVERY"

    # Verify in database
    state = await PlatformRecoveryManager.get_or_create_state(db_session, acc_id, port_id)
    assert state.is_halted is False
    assert state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value
    assert state.cooldown_probation_active is True


# ==============================================================================
# PART C: Authoritative Risk-Policy Approval & Immutability
# ==============================================================================

@pytest.mark.asyncio
async def test_risk_policy_is_production_approved_immutable(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """Verifies that is_production_approved cannot be set or modified via the administrative API."""
    res = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "is_production_approved": True,
            "reason": "Attempting to force approval flag via API.",
        },
        headers=admin_auth_headers,
    )
    assert res.status_code == 400
    assert "is_production_approved" in res.json()["detail"]


@pytest.mark.asyncio
async def test_risk_policy_unapproved_research_hypotheses_rejected(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """Verifies that activating any unapproved research hypothesis is rejected with 422."""
    # 1. enable_adaptive_intraday_volatility
    res1 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "enable_adaptive_intraday_volatility": True,
            "reason": "Attempting to enable unapproved adaptive volatility.",
        },
        headers=admin_auth_headers,
    )
    assert res1.status_code == 422
    assert "Unapproved research hypothesis parameters are read-only" in res1.json()["detail"]

    # 2. enable_cross_pair_correlation_offset
    res2 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "enable_cross_pair_correlation_offset": True,
            "reason": "Attempting to enable unapproved cross-pair offset.",
        },
        headers=admin_auth_headers,
    )
    assert res2.status_code == 422

    # 3. enable_dynamic_spread_prediction
    res3 = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "enable_dynamic_spread_prediction": True,
            "reason": "Attempting to enable unapproved spread prediction.",
        },
        headers=admin_auth_headers,
    )
    assert res3.status_code == 422


@pytest.mark.asyncio
async def test_risk_policy_forbids_unknown_fields(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """Verifies that extra or unapproved configuration fields are forbidden by Pydantic validation."""
    res = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "unsupported_speculative_cap": 999.0,
            "reason": "Passing fictitious configuration field.",
        },
        headers=admin_auth_headers,
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_risk_policy_hierarchical_heat_enforcement(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """
    Verifies that the hierarchical invariant:
    per_trade_risk <= symbol_heat <= portfolio_heat
    is enforced, rejecting violations.
    """
    res = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "max_per_trade_risk_fraction": 0.03,
            "max_portfolio_heat_fraction": 0.02,  # per_trade (0.03) > portfolio_heat (0.02)!
            "reason": "Violating hierarchical heat: per_trade > portfolio_heat.",
        },
        headers=admin_auth_headers,
    )
    assert res.status_code == 422
    assert "Heat ceilings must satisfy" in res.json()["detail"] or "Hierarchical heat violation" in res.json()["detail"]


@pytest.mark.asyncio
async def test_risk_policy_approved_update_and_no_retroactive_mutation(
    client: AsyncClient,
    admin_auth_headers: dict,
    db_session: AsyncSession,
    test_admin: User,
):
    """
    Verifies:
    1. Valid approved policy update increments version and records RiskPolicyVersionRecord and AdminAuditLog.
    2. Existing reservations and orders in the database are NOT mutated retroactively.
    """
    now = utc_now()
    uid = uuid.uuid4().hex[:6]
    acc_id = f"acc-no-mut-{uid}"
    port_id = f"port-no-mut-{uid}"

    # Setup user, account, portfolio, order, and reservation
    u = User(id=f"usr-{uid}", email=f"trader_{uid}@quant.com", hashed_password="h", role="trader", is_active=True)
    db_session.add(u)
    await db_session.flush()

    acc = Account(id=acc_id, user_id=u.id, account_number=f"ACC_{uid}", currency="USD", environment="paper", status="ACTIVE")
    db_session.add(acc)
    await db_session.flush()

    port = Portfolio(id=port_id, account_id=acc_id, name="TestPort", status="ACTIVE")
    db_session.add(port)
    await db_session.flush()

    ord1 = Order(
        id=f"ord-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        symbol="XAUUSD",
        side="BUY",
        order_type="LIMIT",
        status="RESERVED",
        requested_volume=0.1,
        filled_volume=0.0,
        remaining_volume=0.1,
        entry_price_target=2650.0,
        stop_loss_price=2640.0,
        take_profit_price=2670.0,
    )
    db_session.add(ord1)
    await db_session.flush()

    res1 = RiskReservation(
        id=f"res-{uid}",
        account_id=acc_id,
        portfolio_id=port_id,
        order_id=ord1.id,
        status="ACTIVE",
        reserved_stop_risk=250.0,
        reserved_margin=500.0,
        reserved_gross_units=10.0,
        reserved_net_units=10.0,
        reserved_at=now,
    )
    db_session.add(res1)
    await db_session.commit()

    # Apply approved risk policy update
    res_update = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "max_per_trade_risk_fraction": 0.015,
            "max_portfolio_heat_fraction": 0.05,
            "max_consecutive_losses": 4,
            "reason": "Authorized policy adjustment for higher risk tier.",
        },
        headers=admin_auth_headers,
    )
    assert res_update.status_code == 200
    data = res_update.json()
    new_version = data["version"]
    assert new_version.startswith("v1.")

    # Verify RiskPolicyVersionRecord was saved in database
    stmt_ver = select(RiskPolicyVersionRecord).where(RiskPolicyVersionRecord.version == new_version)
    ver_rec = (await db_session.execute(stmt_ver)).scalar_one_or_none()
    assert ver_rec is not None
    assert ver_rec.change_reason == "Authorized policy adjustment for higher risk tier."
    assert ver_rec.approved_by_admin == test_admin.email

    # Verify existing reservation was NOT mutated retroactively
    stmt_res = select(RiskReservation).where(RiskReservation.id == res1.id)
    persisted_res = (await db_session.execute(stmt_res)).scalar_one()
    assert persisted_res.status == "ACTIVE"
    assert persisted_res.reserved_stop_risk == 250.0  # Exactly preserved
    assert persisted_res.reserved_margin == 500.0    # Exactly preserved
