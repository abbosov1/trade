"""
Phase 5 Milestone 4: PostgreSQL Real Database Guarantees & Durability Verification.
Executed against local PostgreSQL 18 server (test_milestone4_db) via Unix socket.
Verifies:
- Database trigger immutability enforcement: UPDATE, DELETE, and TRUNCATE blocked.
- Pessimistic row-locking concurrency serialization with zero sequence gaps.
- Composite foreign keys and ON DELETE RESTRICT deletion protection.
- Application restart state recovery from PostgreSQL.
"""

import asyncio
from datetime import datetime, timezone
import os
import pytest
import pytest_asyncio
from sqlalchemy import text, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Fill, Order, Position, RiskReservation
from backend.app.models.ledger import AccountLedgerEvent, AccountLedgerHead
from backend.app.models.risk_state import ActiveRiskTrigger, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.ledger_service import AccountLedgerService
from backend.app.quant.risk.order_lifecycle import OrderLifecycleService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager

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


@pytest.mark.asyncio
async def test_postgresql_ledger_immutability_triggers(pg_session: AsyncSession):
    """Verify PostgreSQL-enforced trigger blocks UPDATE, DELETE, and TRUNCATE on account_ledger_events."""
    user_id = f"usr-immut-{os.urandom(4).hex()}"
    acc_id = f"acc-immut-{os.urandom(4).hex()}"
    port_id = f"port-immut-{os.urandom(4).hex()}"

    user = User(
        id=user_id,
        email=f"immut_{os.urandom(4).hex()}@example.com",
        hashed_password="hash",
        role="trader",
    )
    pg_session.add(user)
    await pg_session.flush()

    account = Account(
        id=acc_id,
        user_id=user_id,
        account_number=f"ACC-IMMUT-{os.urandom(4).hex()}",
    )
    pg_session.add(account)
    await pg_session.flush()

    portfolio = Portfolio(id=port_id, account_id=acc_id, name="Immutability Port")
    pg_session.add(portfolio)
    await pg_session.commit()

    # Post genesis event
    head, ev = await AccountLedgerService.initialize_account_ledger(
        pg_session, acc_id, port_id, 10000.0, "USD"
    )
    await pg_session.commit()
    ev_id = str(ev.id)

    # 1. Attempt raw UPDATE on account_ledger_events -> must fail via PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_update:
        await pg_session.execute(
            text(f"UPDATE account_ledger_events SET signed_amount = 0 WHERE id = '{ev_id}'")
        )
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_update.value)
    await pg_session.rollback()

    # 2. Attempt raw DELETE on account_ledger_events -> must fail via PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_delete:
        await pg_session.execute(
            text(f"DELETE FROM account_ledger_events WHERE id = '{ev_id}'")
        )
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_delete.value)
    await pg_session.rollback()

    # 3. Attempt raw TRUNCATE on account_ledger_events with CASCADE -> must fail via PostgreSQL trigger
    with pytest.raises(DBAPIError) as exc_trunc:
        await pg_session.execute(text("TRUNCATE TABLE account_ledger_events CASCADE"))
        await pg_session.commit()
    assert "CRITICAL INTEGRITY VIOLATION" in str(exc_trunc.value)
    await pg_session.rollback()


@pytest.mark.asyncio
async def test_postgresql_isolated_truncate_trigger_without_foreign_keys(pg_session: AsyncSession):
    """
    Verify PostgreSQL TRUNCATE protection independently on an isolated table
    without any foreign keys, proving the trigger alone strictly prevents TRUNCATE.
    """
    tbl_name = f"isolated_immut_{os.urandom(4).hex()}"
    trg_name = f"trg_{tbl_name}"

    try:
        # Create standalone isolated table with zero foreign keys
        await pg_session.execute(text(f"""
            CREATE TABLE {tbl_name} (
                id serial PRIMARY KEY,
                signed_amount numeric(18, 4) NOT NULL
            );
        """))

        # Attach immutability trigger
        await pg_session.execute(text(f"""
            CREATE TRIGGER {trg_name}
            BEFORE UPDATE OR DELETE OR TRUNCATE ON {tbl_name}
            FOR EACH STATEMENT EXECUTE FUNCTION trg_protect_account_ledger_immutability();
        """))

        # Insert test row
        await pg_session.execute(text(f"INSERT INTO {tbl_name} (signed_amount) VALUES (100.0);"))
        await pg_session.commit()

        # Attempt raw TRUNCATE on isolated table with ZERO foreign keys
        with pytest.raises(DBAPIError) as exc_isolated_trunc:
            await pg_session.execute(text(f"TRUNCATE TABLE {tbl_name}"))
            await pg_session.commit()

        # Must fail directly from the trigger, completely independent of foreign keys
        assert "CRITICAL INTEGRITY VIOLATION" in str(exc_isolated_trunc.value)
        await pg_session.rollback()

    finally:
        await pg_session.rollback()
        await pg_session.execute(text(f"DROP TABLE IF EXISTS {tbl_name} CASCADE;"))
        await pg_session.commit()


@pytest.mark.asyncio
async def test_postgresql_concurrent_ledger_writers(pg_engine):
    """Verify concurrent async writers on PostgreSQL serialize without sequence gaps or duplicates."""
    acc_id = f"acc-conc-{os.urandom(4).hex()}"
    port_id = f"port-conc-{os.urandom(4).hex()}"
    user_id = f"usr-conc-{os.urandom(4).hex()}"

    session_maker = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as init_session:
        user = User(id=user_id, email=f"conc_{os.urandom(4).hex()}@example.com", hashed_password="hash")
        init_session.add(user)
        await init_session.flush()
        account = Account(id=acc_id, user_id=user_id, account_number=f"ACC-CONC-{os.urandom(4).hex()}")
        init_session.add(account)
        await init_session.flush()
        portfolio = Portfolio(id=port_id, account_id=acc_id, name="Concurrent Port")
        init_session.add(portfolio)
        await init_session.commit()

        await AccountLedgerService.initialize_account_ledger(init_session, acc_id, port_id, 1000.0, "USD")
        await init_session.commit()

    # Concurrent posting tasks
    async def post_event_worker(idx: int):
        async with session_maker() as worker_session:
            await AccountLedgerService.post_ledger_event(
                session=worker_session,
                account_id=acc_id,
                portfolio_id=port_id,
                idempotency_key=f"conc-tx-{idx}-{os.urandom(4).hex()}",
                event_type="TRADE_SETTLEMENT",
                signed_amount=10.0,
                currency="USD",
                original_amount=10.0,
                original_currency="USD",
            )
            await worker_session.commit()

    # Dispatch 10 concurrent writers
    tasks = [post_event_worker(i) for i in range(2, 12)]
    await asyncio.gather(*tasks)

    # Verify results in fresh session
    async with session_maker() as check_session:
        head_stmt = select(AccountLedgerHead).where(AccountLedgerHead.account_id == acc_id)
        head = (await check_session.execute(head_stmt)).scalar_one()
        assert head.last_sequence_number == 11

        # Check all sequences 1 to 11 exist monotonically
        is_valid, err = await AccountLedgerService.verify_hash_chain_integrity(check_session, acc_id)
        assert is_valid is True
        assert err is None

        # Settled balance: 1000 + 10 * 10 = 1100.00
        balance = await AccountLedgerService.get_settled_balance(check_session, acc_id, port_id)
        assert balance == 1100.0


@pytest.mark.asyncio
async def test_postgresql_on_delete_restrict_protection(pg_session: AsyncSession):
    """Verify PostgreSQL ON DELETE RESTRICT prevents deleting accounts with populated financial history."""
    acc_id = f"acc-del-{os.urandom(4).hex()}"
    port_id = f"port-del-{os.urandom(4).hex()}"
    user_id = f"usr-del-{os.urandom(4).hex()}"

    user = User(id=user_id, email=f"del_{os.urandom(4).hex()}@example.com", hashed_password="hash")
    pg_session.add(user)
    await pg_session.flush()
    account = Account(id=acc_id, user_id=user_id, account_number=f"ACC-DEL-{os.urandom(4).hex()}")
    pg_session.add(account)
    await pg_session.flush()
    portfolio = Portfolio(id=port_id, account_id=acc_id, name="Delete Protected Port")
    pg_session.add(portfolio)
    await pg_session.commit()

    await AccountLedgerService.initialize_account_ledger(pg_session, acc_id, port_id, 5000.0, "USD")
    await pg_session.commit()

    # Attempt to delete account with ledger events -> must fail via ON DELETE RESTRICT
    with pytest.raises((IntegrityError, DBAPIError)):
        await pg_session.execute(text(f"DELETE FROM accounts WHERE id = '{acc_id}'"))
        await pg_session.commit()
    await pg_session.rollback()

    # Attempt to delete portfolio with ledger events -> must fail via ON DELETE RESTRICT
    with pytest.raises((IntegrityError, DBAPIError)):
        await pg_session.execute(text(f"DELETE FROM portfolios WHERE id = '{port_id}'"))
        await pg_session.commit()
    await pg_session.rollback()


@pytest.mark.asyncio
async def test_application_restart_state_recovery_from_postgresql(pg_engine):
    """Verify application restart durability: reconstruct open positions, reservations, and halt states."""
    acc_id = f"acc-restart-{os.urandom(4).hex()}"
    port_id = f"port-restart-{os.urandom(4).hex()}"
    user_id = f"usr-restart-{os.urandom(4).hex()}"

    spec = BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="MockBroker",
        server="DemoServer",
        retrieval_timestamp=datetime.now(timezone.utc),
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

    session_maker = async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)

    # Process 1: Create account, order reservation, open position tranche, and trip administrative halt
    async with session_maker() as session1:
        user = User(id=user_id, email=f"restart_{os.urandom(4).hex()}@example.com", hashed_password="hash")
        session1.add(user)
        await session1.flush()
        account = Account(id=acc_id, user_id=user_id, account_number=f"ACC-RESTART-{os.urandom(4).hex()}")
        session1.add(account)
        await session1.flush()
        portfolio = Portfolio(id=port_id, account_id=acc_id, name="Restart Durability Port")
        session1.add(portfolio)
        await session1.commit()

        await AccountLedgerService.initialize_account_ledger(session1, acc_id, port_id, 75000.0, "USD")
        await session1.commit()

        # Submit order with reservation
        order, res = await OrderLifecycleService.create_order_with_reservation(
            session=session1,
            account_id=acc_id,
            portfolio_id=port_id,
            symbol="XAUUSD",
            side="BUY",
            order_type="MARKET",
            requested_volume=1.0,
            entry_price_target=2650.00,
            stop_loss_price=2640.00,
            take_profit_price=2670.00,
            reserved_stop_risk=1000.00,
            reserved_margin=13250.00,
            reserved_gross_units=100.00,
            reserved_net_units=100.00,
            spec_fingerprint=spec.fingerprint,
        )
        await session1.commit()

        # Fill partial tranche 0.4 lots
        fill1, pos1 = await OrderLifecycleService.process_fill_tranche(
            session=session1,
            account_id=acc_id,
            portfolio_id=port_id,
            order_id=order.id,
            tranche_index=1,
            fill_volume=0.4,
            fill_price=2650.20,
            spec=spec,
            broker_execution_id=f"broker-exec-{os.urandom(4).hex()}",
        )
        await session1.commit()

        # Trip administrative halt
        await PlatformRecoveryManager.trip_trigger(
            session=session1,
            account_id=acc_id,
            portfolio_id=port_id,
            trigger_type="EXECUTION_OVERFILL_FAULT",
            severity="HALT",
            fault_domain="FEED_INTEGRITY",
            reason="Simulated overfill requiring administrative clearance",
            is_administrative=True,
        )
        await session1.commit()

    # SIMULATE COMPLETE APPLICATION RESTART:
    # Open completely new, unprimed database session from fresh connection
    async with session_maker() as session2:
        # 1. Recover Settled Balance
        recovered_balance = await AccountLedgerService.get_settled_balance(session2, acc_id, port_id)
        assert recovered_balance == 75000.0

        # 2. Recover Open Positions
        pos_stmt = select(Position).where(
            Position.account_id == acc_id,
            Position.status.in_(["OPEN", "PARTIALLY_CLOSED"]),
        )
        recovered_positions = (await session2.execute(pos_stmt)).scalars().all()
        assert len(recovered_positions) == 1
        pos = recovered_positions[0]
        assert pos.remaining_volume == 0.4
        assert pos.volume_weighted_entry_price == 2650.20
        assert pos.spec_fingerprint == spec.fingerprint  # Original specification provenance retained!

        # 3. Recover Active Headroom Reservations
        res_stmt = select(RiskReservation).where(
            RiskReservation.account_id == acc_id,
            RiskReservation.status == "PARTIALLY_CONSUMED",
        )
        recovered_res = (await session2.execute(res_stmt)).scalars().all()
        assert len(recovered_res) == 1
        assert recovered_res[0].reserved_stop_risk == 600.0  # 1000 - 400 = 600 remaining

        # 4. Recover Administrative Halt State
        state = await PlatformRecoveryManager.get_or_create_state(session2, acc_id, port_id)
        assert state.is_halted is True
        assert state.state_machine_enum == "HALTED"

        # 5. Recover Active Triggers
        trig_stmt = select(ActiveRiskTrigger).where(
            ActiveRiskTrigger.account_id == acc_id,
            ActiveRiskTrigger.is_active == True,
        )
        active_triggers = (await session2.execute(trig_stmt)).scalars().all()
        assert len(active_triggers) == 1
        assert active_triggers[0].trigger_type == "EXECUTION_OVERFILL_FAULT"
        assert active_triggers[0].is_administrative is True
