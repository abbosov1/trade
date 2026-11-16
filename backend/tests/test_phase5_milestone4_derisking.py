"""
Phase 5 Milestone 4: Deterministic Simulated Derisking Synthetic Tests.
Tests:
- ZERO_ORIGIN vs MIN_ORIGIN volume lattice quantization for liquidation orders.
- Sub-minimum dust position prevention (closing 100% when residual < v_min).
- Maximum volume chunking.
- Stale quote rejection during emergency derisking.
- Post-liquidation position reconciliation and settlement ledger entries.
"""

from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Position
from backend.app.models.risk_state import ActiveRiskTrigger, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.derisking_engine import (
    DeriskingError,
    SimulatedDeriskingEngine,
    calculate_derisk_order_volume,
)
from backend.app.quant.risk.ledger_service import AccountLedgerService
from backend.app.quant.risk.risk_policy import RiskPolicyConfig


@pytest_asyncio.fixture
async def setup_derisk_entities(db_session: AsyncSession):
    """Fixture creating user, account, portfolio, and instrument specs."""
    user = User(
        email="derisk_test@example.com",
        hashed_password="secret_pass_hash",
        role="trader",
        default_balance=50000.0,
        default_risk_pct=0.01,
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        user_id=user.id,
        account_number="ACC-DERISK-001",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account)
    await db_session.flush()

    portfolio = Portfolio(
        account_id=account.id,
        name="Derisk Test Portfolio",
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

    spec_zero = BrokerInstrumentSpecification(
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
        volume_max=10.0,
        volume_step=0.01,
        stops_level=10,
        margin_initial=0.05,
        volume_step_lattice="ZERO_ORIGIN",
    )

    spec_min = BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="MockBroker",
        server="DemoServer",
        retrieval_timestamp=datetime.now(timezone.utc),
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        contract_size=100.0,
        volume_min=0.10,
        volume_max=10.0,
        volume_step=0.05,
        stops_level=10,
        margin_initial=0.05,
        volume_step_lattice="MIN_ORIGIN",
    )

    policy = RiskPolicyConfig()

    return user, account, portfolio, spec_zero, spec_min, policy


def test_zero_origin_derisk_quantization(setup_derisk_entities):
    """Verify ZERO_ORIGIN lattice rounds UP to legal step and avoids dust residual."""
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities

    # Case 1: Open 1.05 lots, target reduction 0.234 lots -> ceil to 0.24 lots, residual 0.81 >= 0.01
    vol, is_full = calculate_derisk_order_volume(
        v_remaining=1.05,
        v_target_reduction=0.234,
        spec=spec_zero,
    )
    assert vol == 0.24
    assert is_full is False

    # Case 2: Open 0.05 lots, target reduction 0.045 lots -> residual 0.005 < 0.01 (dust!) -> 100% close
    vol2, is_full2 = calculate_derisk_order_volume(
        v_remaining=0.05,
        v_target_reduction=0.045,
        spec=spec_zero,
    )
    assert vol2 == 0.05
    assert is_full2 is True


def test_min_origin_derisk_quantization(setup_derisk_entities):
    """Verify MIN_ORIGIN lattice (min=0.10, step=0.05) legal steps: 0.10, 0.15, 0.20, ..."""
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities

    # Target 0.12 lots -> ceil on lattice is 0.10 + 1*0.05 = 0.15 lots
    vol, is_full = calculate_derisk_order_volume(
        v_remaining=2.00,
        v_target_reduction=0.12,
        spec=spec_min,
    )
    assert vol == 0.15
    assert is_full is False

    # Target 0.04 lots (< min 0.10) -> order volume must be min 0.10
    vol2, is_full2 = calculate_derisk_order_volume(
        v_remaining=2.00,
        v_target_reduction=0.04,
        spec=spec_min,
    )
    assert vol2 == 0.10
    assert is_full2 is False

    # Residual dust check: Open 0.18 lots, target 0.10 -> residual 0.08 < min 0.10 -> 100% close
    vol3, is_full3 = calculate_derisk_order_volume(
        v_remaining=0.18,
        v_target_reduction=0.10,
        spec=spec_min,
    )
    assert vol3 == 0.18
    assert is_full3 is True


def test_max_volume_chunking(setup_derisk_entities):
    """Verify orders exceeding volume_max are clamped to volume_max."""
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities

    # Remaining 25.0 lots, target 15.0 lots (spec.volume_max = 10.0) -> chunk to 10.0
    vol, is_full = calculate_derisk_order_volume(
        v_remaining=25.0,
        v_target_reduction=15.0,
        spec=spec_zero,
    )
    assert vol == 10.0
    assert is_full is False


@pytest.mark.asyncio
async def test_simulated_derisking_execution_and_settlement(
    db_session: AsyncSession,
    setup_derisk_entities,
):
    """Verify successful partial liquidation updates position remaining volume and settles PnL."""
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities
    now_utc = datetime.now(timezone.utc)

    # Open BUY position: 2.0 lots @ 2650.00
    pos = Position(
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        open_volume=2.0,
        remaining_volume=2.0,
        volume_weighted_entry_price=2650.00,
        current_stop_loss=2640.00,
        total_committed_risk=2000.0,
        status="OPEN",
        opened_at=now_utc,
    )
    db_session.add(pos)
    await db_session.flush()

    # Plan derisking to reduce 100 oz (1.0 lot)
    plan = await SimulatedDeriskingEngine.plan_derisking(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        excess_exposure_units=100.0,
        spec=spec_zero,
    )
    assert plan.order_volume_lots == 1.0
    assert plan.is_full_close is False
    assert plan.close_side == "SELL"

    # Execute simulated liquidation @ Bid=2653.00, Ask=2653.25
    # Long liquidates at Bid: (2653.00 - 2650.00) * 1.0 lot * 100 oz = +300.00 USD
    updated_pos = await SimulatedDeriskingEngine.execute_simulated_derisking(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        plan=plan,
        quote_bid=2653.00,
        quote_ask=2653.25,
        quote_timestamp=now_utc,
        spec=spec_zero,
        policy=policy,
        commission_rate=0.0,
    )

    assert updated_pos.remaining_volume == 1.0
    assert updated_pos.status == "PARTIALLY_CLOSED"

    # Balance must reflect +300.00 profit: 50000 + 300 = 50300.00
    bal = await AccountLedgerService.get_settled_balance(db_session, account.id, portfolio.id)
    assert bal == 50300.0


@pytest.mark.asyncio
async def test_stale_quote_during_derisking_trips_fault_and_halts(
    db_session: AsyncSession,
    setup_derisk_entities,
):
    """Verify that stale quotes (> 5.0s) during derisking abort liquidation and trip DERISKING_EXECUTION_FAILED."""
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities
    now_utc = datetime.now(timezone.utc)

    pos = Position(
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        open_volume=1.0,
        remaining_volume=1.0,
        volume_weighted_entry_price=2650.00,
        current_stop_loss=2640.00,
        total_committed_risk=1000.0,
        status="OPEN",
        opened_at=now_utc,
    )
    db_session.add(pos)
    await db_session.flush()

    plan = await SimulatedDeriskingEngine.plan_derisking(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        excess_exposure_units=50.0,
        spec=spec_zero,
    )

    # Stale quote: age 10 seconds > 5.0s limit
    stale_quote_ts = now_utc - timedelta(seconds=10.0)

    with pytest.raises(DeriskingError, match="Derisking quote validation failed"):
        await SimulatedDeriskingEngine.execute_simulated_derisking(
            session=db_session,
            account_id=account.id,
            portfolio_id=portfolio.id,
            position_id=pos.id,
            plan=plan,
            quote_bid=2650.00,
            quote_ask=2650.25,
            quote_timestamp=stale_quote_ts,
            spec=spec_zero,
            policy=policy,
            valuation_timestamp=now_utc,
        )

    # Must be HALTED with DERISKING_EXECUTION_FAILED trigger
    trig_stmt = select(ActiveRiskTrigger).where(
        ActiveRiskTrigger.account_id == account.id,
        ActiveRiskTrigger.portfolio_id == portfolio.id,
        ActiveRiskTrigger.trigger_type == "DERISKING_EXECUTION_FAILED",
        ActiveRiskTrigger.is_active == True,
    )
    trig = (await db_session.execute(trig_stmt)).scalar_one()
    assert trig.severity == "HALT"
    assert trig.is_administrative is True


def test_chunked_derisking_volumes_and_no_overliquidation(setup_derisk_entities):
    """Verify plan_chunked_derisking_volumes splits oversized liquidations and strictly prevents over-liquidation."""
    from backend.app.quant.risk.derisking_engine import plan_chunked_derisking_volumes
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities

    # Case 1: Target reduction (35.0 lots) exceeds open remaining volume (25.0 lots)
    # spec_zero.volume_max = 10.0
    # Must clamp to 25.0 lots and produce chunks [10.0, 10.0, 5.0]
    chunks = plan_chunked_derisking_volumes(
        v_remaining=25.0,
        v_target_reduction=35.0,
        spec=spec_zero,
    )
    assert chunks == [10.0, 10.0, 5.0]
    assert sum(chunks) == 25.0  # Exactly remaining volume, NO over-liquidation!

    # Case 2: Target reduction 7.25 lots (spec_zero.volume_max = 10.0) -> single chunk
    chunks_small = plan_chunked_derisking_volumes(
        v_remaining=20.0,
        v_target_reduction=7.25,
        spec=spec_zero,
    )
    assert chunks_small == [7.25]


@pytest.mark.asyncio
async def test_ambiguous_derisking_acknowledgement_handling(
    db_session: AsyncSession,
    setup_derisk_entities,
):
    """Verify ambiguous or unacknowledged derisking trips DERISKING_EXECUTION_FAILED, halts account, and preserves position."""
    from backend.app.quant.risk.derisking_engine import handle_ambiguous_derisking_acknowledgement
    user, account, portfolio, spec_zero, spec_min, policy = setup_derisk_entities
    now_utc = datetime.now(timezone.utc)

    # Create position
    pos = Position(
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        open_volume=5.0,
        remaining_volume=5.0,
        volume_weighted_entry_price=2650.00,
        current_stop_loss=2640.00,
        total_committed_risk=5000.0,
        status="OPEN",
        opened_at=now_utc,
    )
    db_session.add(pos)
    await db_session.flush()

    # Simulate broker timeout / unacknowledged liquidation
    await handle_ambiguous_derisking_acknowledgement(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        reason="Broker gateway timeout on liquidation submission; state ambiguous",
    )
    await db_session.flush()

    # Verify:
    # 1. Platform risk state is immediately HALTED
    state_stmt = select(PlatformRiskState).where(
        PlatformRiskState.account_id == account.id,
        PlatformRiskState.portfolio_id == portfolio.id,
    )
    state = (await db_session.execute(state_stmt)).scalar_one()
    assert state.is_halted is True
    assert state.state_machine_enum == "HALTED"

    # 2. DERISKING_EXECUTION_FAILED trigger is active and administrative
    trig_stmt = select(ActiveRiskTrigger).where(
        ActiveRiskTrigger.account_id == account.id,
        ActiveRiskTrigger.portfolio_id == portfolio.id,
        ActiveRiskTrigger.trigger_type == "DERISKING_EXECUTION_FAILED",
        ActiveRiskTrigger.is_active == True,
    )
    trig = (await db_session.execute(trig_stmt)).scalar_one()
    assert trig.severity == "HALT"
    assert trig.is_administrative is True

    # 3. Position status remains OPEN with full remaining volume (NOT prematurely closed without broker fill!)
    pos_stmt = select(Position).where(Position.id == pos.id)
    pos_after = (await db_session.execute(pos_stmt)).scalar_one()
    assert pos_after.status == "OPEN"
    assert pos_after.remaining_volume == 5.0

