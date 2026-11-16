"""
Phase 5 Milestone 4: Atomic Order & Risk Reservation Lifecycle Synthetic Tests.
Tests:
- Atomic order creation and in-flight headroom reservation.
- Partial-fill tranche ingestion and proportional reservation transfer.
- Cancellation and exactly-once release.
- Cancellation race handling (execution fill takes precedence).
- Broker overfill detection and fail-closed fault escalation.
- Closed position financial trade settlement.
"""

from datetime import datetime, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Fill, Order, Position, RiskReservation, TradeSettlement
from backend.app.models.risk_state import ActiveRiskTrigger, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.ledger_service import AccountLedgerService
from backend.app.quant.risk.order_lifecycle import OrderExecutionError, OrderLifecycleService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager
from backend.app.quant.risk.risk_policy import RiskPolicyConfig


@pytest_asyncio.fixture
async def setup_reservation_entities(db_session: AsyncSession):
    """Fixture creating user, account, portfolio, and instrument spec."""
    user = User(
        email="res_test@example.com",
        hashed_password="secret_pass_hash",
        role="trader",
        default_balance=50000.0,
        default_risk_pct=0.01,
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        user_id=user.id,
        account_number="ACC-RES-001",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account)
    await db_session.flush()

    portfolio = Portfolio(
        account_id=account.id,
        name="Reservation Test Portfolio",
        max_heat_fraction=0.040000,
        max_gross_exposure_units=500.0,
        max_net_exposure_units=300.0,
        status="ACTIVE",
    )
    db_session.add(portfolio)
    await db_session.flush()

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 50000.0, "USD"
    )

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

    policy = RiskPolicyConfig()

    return user, account, portfolio, spec, policy


@pytest.mark.asyncio
async def test_atomic_order_and_reservation_creation(
    db_session: AsyncSession,
    setup_reservation_entities,
):
    """Verify atomic insertion of Order (RESERVED) and RiskReservation (ACTIVE)."""
    user, account, portfolio, spec, policy = setup_reservation_entities

    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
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
    )

    assert order.status == "RESERVED"
    assert order.requested_volume == 1.0
    assert order.remaining_volume == 1.0
    assert res.status == "ACTIVE"
    assert res.order_id == order.id
    assert res.reserved_stop_risk == 1000.00
    assert res.reserved_gross_units == 100.00


@pytest.mark.asyncio
async def test_partial_fill_tranche_and_risk_transfer(
    db_session: AsyncSession,
    setup_reservation_entities,
):
    """Verify that partial fill consumes reservation and creates committed tranche risk."""
    user, account, portfolio, spec, policy = setup_reservation_entities

    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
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
    )

    # Ingest Tranche 1: 0.4 lots @ 2650.20
    fill1, pos1 = await OrderLifecycleService.process_fill_tranche(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        tranche_index=1,
        fill_volume=0.4,
        fill_price=2650.20,
        spec=spec,
        commission_paid=6.00,
        broker_execution_id="exec-001",
    )

    assert fill1.fill_volume == 0.4
    assert fill1.tranche_index == 1
    assert pos1.status == "OPEN"
    assert pos1.open_volume == 0.4
    assert pos1.remaining_volume == 0.4

    # Approved allocation for 0.4 / 1.0 is 400.00 USD
    # Actual stop risk is |2650.20 - 2640.00| * 40 oz = 408.00 USD (slippage)
    # Committed tranche risk = max(400, 408) = 408.00 USD
    assert fill1.approved_tranche_risk == 400.00
    assert fill1.actual_fill_stop_risk == 408.00
    assert fill1.committed_tranche_risk == 408.00
    assert pos1.total_committed_risk == 408.00

    # Order state: filled=0.4, remaining=0.6, status=PARTIALLY_FILLED
    assert order.filled_volume == 0.4
    assert order.remaining_volume == 0.6
    assert order.status == "PARTIALLY_FILLED"

    # Reservation: reserved_stop_risk decremented by 400 -> 600.00 remaining
    assert res.reserved_stop_risk == 600.00
    assert res.status == "PARTIALLY_CONSUMED"

    # Ingest Tranche 2: remaining 0.6 lots @ 2650.00
    fill2, pos2 = await OrderLifecycleService.process_fill_tranche(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        tranche_index=2,
        fill_volume=0.6,
        fill_price=2650.00,
        spec=spec,
        commission_paid=9.00,
        broker_execution_id="exec-002",
        position_id=pos1.id,
    )

    assert fill2.fill_volume == 0.6
    assert pos2.open_volume == 1.0
    assert pos2.remaining_volume == 1.0
    assert order.status == "FILLED"
    assert order.remaining_volume == 0.0
    assert res.status == "CONSUMED"


@pytest.mark.asyncio
async def test_order_cancellation_releases_reservation_exactly_once(
    db_session: AsyncSession,
    setup_reservation_entities,
):
    """Verify that order cancellation releases unused reservation headroom exactly once."""
    user, account, portfolio, spec, policy = setup_reservation_entities

    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="LIMIT",
        requested_volume=0.5,
        entry_price_target=2645.00,
        stop_loss_price=2635.00,
        take_profit_price=2665.00,
        reserved_stop_risk=500.00,
        reserved_margin=6625.00,
        reserved_gross_units=50.00,
        reserved_net_units=50.00,
    )

    assert res.status == "ACTIVE"
    assert res.reserved_stop_risk == 500.00

    # Cancel order
    cancelled_order = await OrderLifecycleService.cancel_or_expire_order(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        reason="CANCELLED",
    )

    assert cancelled_order.status == "CANCELLED"
    assert res.status == "RELEASED"
    assert res.reserved_stop_risk == 0.0
    assert res.reserved_margin == 0.0
    assert res.reserved_gross_units == 0.0
    assert res.released_at is not None

    # Redundant second cancellation must be idempotent
    redundant = await OrderLifecycleService.cancel_or_expire_order(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        reason="CANCELLED",
    )
    assert redundant.status == "CANCELLED"


@pytest.mark.asyncio
async def test_cancellation_race_fill_takes_precedence(
    db_session: AsyncSession,
    setup_reservation_entities,
):
    """Verify cancellation race: fill arriving before broker receives cancel takes legal precedence."""
    user, account, portfolio, spec, policy = setup_reservation_entities

    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=0.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        take_profit_price=2670.00,
        reserved_stop_risk=500.00,
        reserved_margin=6625.00,
        reserved_gross_units=50.00,
        reserved_net_units=50.00,
    )

    # Order was locally marked SUBMITTED
    order.status = "SUBMITTED"
    await db_session.flush()

    # Incoming fill from broker arrives:
    fill, pos = await OrderLifecycleService.process_fill_tranche(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        tranche_index=1,
        fill_volume=0.5,
        fill_price=2650.10,
        spec=spec,
        broker_execution_id="race-exec-001",
    )

    assert fill.fill_volume == 0.5
    assert pos.status == "OPEN"
    assert order.status == "FILLED"
    assert res.status == "CONSUMED"


@pytest.mark.asyncio
async def test_broker_overfill_trips_fault_and_halts(
    db_session: AsyncSession,
    setup_reservation_entities,
):
    """Verify that fill exceeding requested volume trips EXECUTION_OVERFILL_FAULT and HALTS platform."""
    user, account, portfolio, spec, policy = setup_reservation_entities

    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=0.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        take_profit_price=2670.00,
        reserved_stop_risk=500.00,
        reserved_margin=6625.00,
        reserved_gross_units=50.00,
        reserved_net_units=50.00,
    )

    # Broker reports 0.8 lots (0.3 overfill)
    fill, pos = await OrderLifecycleService.process_fill_tranche(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        tranche_index=1,
        fill_volume=0.8,
        fill_price=2650.00,
        spec=spec,
        broker_execution_id="overfill-exec-001",
    )

    # Ingested volume is capped at 0.5 to prevent untracked holdings
    assert fill.fill_volume == 0.5
    assert pos.open_volume == 0.5

    # Platform state must be HALTED
    state_stmt = select(PlatformRiskState).where(
        PlatformRiskState.account_id == account.id,
        PlatformRiskState.portfolio_id == portfolio.id,
    )
    state = (await db_session.execute(state_stmt)).scalar_one()
    assert state.is_halted is True
    assert state.state_machine_enum == "HALTED"

    # Active trigger record must exist
    trig_stmt = select(ActiveRiskTrigger).where(
        ActiveRiskTrigger.account_id == account.id,
        ActiveRiskTrigger.portfolio_id == portfolio.id,
        ActiveRiskTrigger.trigger_type == "EXECUTION_OVERFILL_FAULT",
        ActiveRiskTrigger.is_active == True,
    )
    trig = (await db_session.execute(trig_stmt)).scalar_one()
    assert trig.severity == "HALT"
    assert trig.is_administrative is True


@pytest.mark.asyncio
async def test_settle_and_close_position_posts_ledger_event(
    db_session: AsyncSession,
    setup_reservation_entities,
):
    """Verify position closure creates TradeSettlement and posts immutable ledger event."""
    user, account, portfolio, spec, policy = setup_reservation_entities

    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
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
    )

    fill, pos = await OrderLifecycleService.process_fill_tranche(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        order_id=order.id,
        tranche_index=1,
        fill_volume=1.0,
        fill_price=2650.00,
        spec=spec,
    )

    # Close position @ 2655.00 (+5.00 USD/oz * 100 oz = +500.00 gross PnL - 10 comm = +490.00 net)
    settlement = await OrderLifecycleService.settle_and_close_position(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        closing_price=2655.00,
        closed_volume=1.0,
        spec=spec,
        policy=policy,
        commission_fee=10.00,
    )

    assert settlement.gross_realized_pnl == 500.00
    assert settlement.net_realized_pnl == 490.00
    assert settlement.closed_volume == 1.0
    assert pos.status == "CLOSED"
    assert pos.remaining_volume == 0.0

    # Ledger event must exist and balance updated to 50000 + 490 = 50490.00
    bal = await AccountLedgerService.get_settled_balance(db_session, account.id, portfolio.id)
    assert bal == 50490.00
