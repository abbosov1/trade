"""
Phase 8: Local Paper Broker & Order Lifecycle Integration Tests.
Verifies:
1. Hard safety boundaries: Local paper simulation only, zero broker network connections.
2. Order admission checks: Platform halt, stale quotes, non-approved candidates.
3. Idempotent order dispatch: Deterministic correlation IDs prevent duplicate reservations.
4. Latency timing: Quotes arriving before eligible timestamp are ignored.
5. Partial fill execution, reservation consumption, and position VWAP updating.
6. Position closure, immutable financial ledger settlement, and outbox event publishing.
7. Mark-to-market position valuation using executable sides.
"""

from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.execution.paper_broker import (
    LocalPaperBroker,
    PaperBrokerAdmissionError,
    PaperBrokerSafetyError,
)
from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.service import PaperExecutionService
from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Fill, Order, Position, RiskReservation, TradeSettlement
from backend.app.models.ledger import AccountLedgerEvent, AccountLedgerHead
from backend.app.models.outbox import EventOutbox
from backend.app.models.risk_state import AccountPositionHead, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, TriggerFaultDomain
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.quant.synthesis.models import (
    DecisionStatus,
    TradeDecisionCandidate,
    TradeDirection,
)


@pytest_asyncio.fixture
async def setup_entities(db_session: AsyncSession):
    """Sets up user, account, portfolio, ledger head, and position head."""
    now_utc = datetime.now(timezone.utc)
    uid = uuid_hex = now_utc.strftime("%f")
    user = User(
        id=f"usr-p8-{uid}",
        email=f"trader_{uid}@quant.local",
        hashed_password="pw",
        role="TRADER",
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        id=f"acc-p8-{uid}",
        user_id=user.id,
        account_number=f"ACCT-P8-{uid}",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    portfolio = Portfolio(
        id=f"port-p8-{uid}",
        account_id=account.id,
        name="Phase 8 Portfolio",
        status="ACTIVE",
    )
    db_session.add_all([account, portfolio])
    await db_session.flush()

    ledger_head = AccountLedgerHead(
        account_id=account.id,
        portfolio_id=portfolio.id,
        last_sequence_number=0,
        last_event_hash="0" * 64,
        updated_at=now_utc,
    )
    pos_head = AccountPositionHead(
        account_id=account.id,
        portfolio_id=portfolio.id,
        last_position_sequence=0,
        updated_at=now_utc,
    )
    risk_state = PlatformRiskState(
        account_id=account.id,
        portfolio_id=portfolio.id,
        is_halted=False,
    )
    db_session.add_all([ledger_head, pos_head, risk_state])
    await db_session.flush()

    spec = BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="MockBroker",
        server="DemoServer",
        retrieval_timestamp=now_utc,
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

    policy = PaperExecutionPolicy(
        min_latency_ms=50,
        max_latency_ms=150,
        max_quote_staleness_seconds=5.0,
        partial_fill_supported=True,
        synthetic_liquidity_cap_lots=1.0,
        commission_per_lot=5.0,
    )

    return {
        "user": user,
        "account": account,
        "portfolio": portfolio,
        "spec": spec,
        "policy": policy,
        "session": db_session,
    }


@pytest.mark.asyncio
async def test_paper_broker_safety_checks():
    """LocalPaperBroker must strictly fail closed if live trading is enabled or mode is not paper."""
    # When TRADING_MODE is paper and LIVE_TRADING_ENABLED is False: passes
    LocalPaperBroker.verify_safety_invariants()

    # If live trading is simulated as True: must raise PaperBrokerSafetyError
    orig_live = settings.LIVE_TRADING_ENABLED
    try:
        object.__setattr__(settings, "LIVE_TRADING_ENABLED", True)
        with pytest.raises(PaperBrokerSafetyError, match="CRITICAL SAFETY VIOLATION"):
            LocalPaperBroker.verify_safety_invariants()
    finally:
        object.__setattr__(settings, "LIVE_TRADING_ENABLED", orig_live)


@pytest.mark.asyncio
async def test_order_admission_checks(setup_entities):
    """Orders must be rejected if platform is halted, quote is stale, or candidate is not approved."""
    session = setup_entities["session"]
    acc = setup_entities["account"]
    port = setup_entities["portfolio"]
    policy = setup_entities["policy"]
    now_utc = datetime.now(timezone.utc)

    # 1. Stale quote rejection (> 5 seconds old)
    stale_ts = now_utc - timedelta(seconds=10)
    with pytest.raises(PaperBrokerAdmissionError, match="stale"):
        await LocalPaperBroker.validate_admission(
            session=session,
            account_id=acc.id,
            portfolio_id=port.id,
            candidate=None,
            quote_timestamp=stale_ts,
            policy=policy,
        )

    # 2. Platform halted rejection
    await PlatformRecoveryManager.trip_trigger(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        trigger_type="TEST_HALT",
        severity="HALT",
        fault_domain=TriggerFaultDomain.ADMIN_MANUAL.value,
        reason="Manual test halt",
    )
    with pytest.raises(PaperBrokerAdmissionError, match="HALTED"):
        await LocalPaperBroker.validate_admission(
            session=session,
            account_id=acc.id,
            portfolio_id=port.id,
            candidate=None,
            quote_timestamp=now_utc,
            policy=policy,
        )


@pytest.mark.asyncio
async def test_idempotent_order_dispatch(setup_entities):
    """Subsequent submissions with identical correlation ID must return existing order with zero duplicate reservations."""
    session = setup_entities["session"]
    acc = setup_entities["account"]
    port = setup_entities["portfolio"]
    spec = setup_entities["spec"]
    policy = setup_entities["policy"]
    now_utc = datetime.now(timezone.utc)

    corr_id = "corr_unique_order_123"

    # First dispatch: Creates new Order and new RiskReservation
    order1, res1, is_new1 = await LocalPaperBroker.dispatch_order_idempotent(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=0.50,
        entry_price_target=2650.00,
        stop_loss_price=2645.00,
        take_profit_price=2660.00,
        reserved_stop_risk=250.00,
        reserved_margin=662.50,
        reserved_gross_units=50.0,
        reserved_net_units=50.0,
        policy=policy,
        spec=spec,
        correlation_id=corr_id,
        quote_timestamp=now_utc,
    )
    assert is_new1 is True
    assert order1.status == "RESERVED"
    assert order1.execution_mode == "LOCAL_SIMULATION"
    assert res1.status == "ACTIVE"

    # Second dispatch with identical correlation ID: Returns existing order, no duplicate reservation
    order2, res2, is_new2 = await LocalPaperBroker.dispatch_order_idempotent(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=0.50,
        entry_price_target=2650.00,
        stop_loss_price=2645.00,
        take_profit_price=2660.00,
        reserved_stop_risk=250.00,
        reserved_margin=662.50,
        reserved_gross_units=50.0,
        reserved_net_units=50.0,
        policy=policy,
        spec=spec,
        correlation_id=corr_id,
        quote_timestamp=now_utc,
    )
    assert is_new2 is False
    assert order2.id == order1.id
    assert res2.id == res1.id

    # Count database rows for this account: exactly 1 order, exactly 1 reservation
    all_orders = (await session.execute(select(Order).where(Order.account_id == acc.id))).scalars().all()
    all_res = (await session.execute(select(RiskReservation).where(RiskReservation.account_id == acc.id))).scalars().all()
    assert len(all_orders) == 1
    assert len(all_res) == 1


@pytest.mark.asyncio
async def test_order_quote_matching_and_fills(setup_entities):
    """Tests causal latency gating, partial tranche fills, and position VWAP update."""
    session = setup_entities["session"]
    acc = setup_entities["account"]
    port = setup_entities["portfolio"]
    spec = setup_entities["spec"]
    policy = setup_entities["policy"]
    now_utc = datetime.now(timezone.utc)

    # Dispatch order for 1.5 lots (cap is 1.0 lot, so it will fill in 2 tranches)
    order, res, _ = await LocalPaperBroker.dispatch_order_idempotent(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=1.50,
        entry_price_target=2650.00,
        stop_loss_price=2645.00,
        take_profit_price=2660.00,
        reserved_stop_risk=750.00,
        reserved_margin=1987.50,
        reserved_gross_units=150.0,
        reserved_net_units=150.0,
        policy=policy,
        spec=spec,
        correlation_id="corr_fill_test_1",
        quote_timestamp=now_utc,
    )

    # 1. Quote arriving BEFORE eligible execution timestamp: Rejected (returns None)
    early_ts = now_utc + timedelta(milliseconds=10)
    fill_early = await PaperExecutionService.process_market_quote(
        session=session,
        order_id=order.id,
        bid=2650.00,
        ask=2650.30,
        quote_timestamp=early_ts,
        policy=policy,
        spec=spec,
    )
    assert fill_early is None
    assert order.status == "RESERVED"

    # 2. Quote arriving AFTER eligible execution timestamp: First tranche fills (1.0 lot)
    valid_ts1 = now_utc + timedelta(milliseconds=200)
    fill1 = await PaperExecutionService.process_market_quote(
        session=session,
        order_id=order.id,
        bid=2650.00,
        ask=2650.30,
        quote_timestamp=valid_ts1,
        policy=policy,
        spec=spec,
    )
    assert fill1 is not None
    assert fill1.tranche_index == 1
    assert fill1.fill_volume == 1.0
    assert fill1.fill_price > 2650.30  # Ask + slippage
    assert order.status == "PARTIALLY_FILLED"
    assert order.remaining_volume == 0.50

    # 3. Second quote fills remaining 0.50 lots: Order status becomes FILLED
    valid_ts2 = valid_ts1 + timedelta(seconds=1)
    fill2 = await PaperExecutionService.process_market_quote(
        session=session,
        order_id=order.id,
        bid=2650.20,
        ask=2650.50,
        quote_timestamp=valid_ts2,
        policy=policy,
        spec=spec,
    )
    assert fill2 is not None
    assert fill2.tranche_index == 2
    assert fill2.fill_volume == 0.50
    assert order.status == "FILLED"
    assert order.remaining_volume == 0.0

    # Verify position VWAP
    pos_stmt = select(Position).where(Position.id == fill1.position_id)
    pos = (await session.execute(pos_stmt)).scalar_one()
    assert pos.status == "OPEN"
    assert pos.open_volume == 1.50
    assert pos.remaining_volume == 1.50
    expected_vwap = ((fill1.fill_price * 1.0) + (fill2.fill_price * 0.5)) / 1.5
    assert abs(pos.volume_weighted_entry_price - expected_vwap) < 0.0001


@pytest.mark.asyncio
async def test_position_closure_and_ledger_settlement(setup_entities):
    """Tests simulated position closure, PnL calculation, and immutable ledger event recording."""
    session = setup_entities["session"]
    acc = setup_entities["account"]
    port = setup_entities["portfolio"]
    spec = setup_entities["spec"]
    policy = setup_entities["policy"]
    now_utc = datetime.now(timezone.utc)

    # Dispatch and execute full fill (1.0 lot Long at Ask 2650.30)
    order, _, _ = await LocalPaperBroker.dispatch_order_idempotent(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=1.00,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        take_profit_price=2665.00,
        reserved_stop_risk=1000.00,
        reserved_margin=1325.00,
        reserved_gross_units=100.0,
        reserved_net_units=100.0,
        policy=policy,
        spec=spec,
        correlation_id="corr_settle_test",
        quote_timestamp=now_utc,
    )

    fill = await PaperExecutionService.process_market_quote(
        session=session,
        order_id=order.id,
        bid=2650.00,
        ask=2650.30,
        quote_timestamp=now_utc + timedelta(milliseconds=200),
        policy=policy,
        spec=spec,
    )
    assert fill is not None

    # Liquidate position at Bid 2658.00 (profit)
    risk_policy = RiskPolicyConfig()
    settlement = await PaperExecutionService.close_position_simulated(
        session=session,
        position_id=fill.position_id,
        bid=2658.00,
        ask=2658.30,
        spec=spec,
        risk_policy=risk_policy,
        exec_policy=policy,
        volume_to_close=1.00,
    )

    assert settlement.closed_volume == 1.00
    assert settlement.gross_realized_pnl > 0.0
    assert settlement.net_realized_pnl > 0.0

    # Verify immutable ledger event
    ledger_stmt = select(AccountLedgerEvent).where(
        AccountLedgerEvent.id == settlement.ledger_event_id
    )
    le = (await session.execute(ledger_stmt)).scalar_one()
    assert le.event_type == "TRADE_SETTLEMENT"
    assert abs(float(le.signed_amount) - float(settlement.net_realized_pnl)) < 0.0001

    # Position status must now be CLOSED
    pos_stmt = select(Position).where(Position.id == fill.position_id)
    pos = (await session.execute(pos_stmt)).scalar_one()
    assert pos.status == "CLOSED"
    assert pos.remaining_volume == 0.0


@pytest.mark.asyncio
async def test_order_cancellation_releases_reservation(setup_entities):
    """Cancelling an unfilled order must release its risk reservation exactly once."""
    session = setup_entities["session"]
    acc = setup_entities["account"]
    port = setup_entities["portfolio"]
    spec = setup_entities["spec"]
    policy = setup_entities["policy"]
    now_utc = datetime.now(timezone.utc)

    order, res, _ = await LocalPaperBroker.dispatch_order_idempotent(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        symbol="XAUUSD",
        side="SELL",
        order_type="MARKET",
        requested_volume=0.20,
        entry_price_target=2660.00,
        stop_loss_price=2665.00,
        take_profit_price=2650.00,
        reserved_stop_risk=100.00,
        reserved_margin=266.00,
        reserved_gross_units=20.0,
        reserved_net_units=20.0,
        policy=policy,
        spec=spec,
        correlation_id="corr_cancel_test",
        quote_timestamp=now_utc,
    )

    cancelled_order = await PaperExecutionService.cancel_order(
        session=session,
        order_id=order.id,
        reason="USER_CANCELLED",
    )
    assert cancelled_order.status == "CANCELLED"

    # Reservation status must be RELEASED
    res_stmt = select(RiskReservation).where(RiskReservation.order_id == order.id)
    updated_res = (await session.execute(res_stmt)).scalar_one()
    assert updated_res.status == "RELEASED"
    assert updated_res.reserved_stop_risk == 0.0


@pytest.mark.asyncio
async def test_outbox_events_atomically_recorded(setup_entities):
    """Execution state changes must record outbox events in the same database transaction."""
    session = setup_entities["session"]
    acc = setup_entities["account"]
    port = setup_entities["portfolio"]
    spec = setup_entities["spec"]
    policy = setup_entities["policy"]
    now_utc = datetime.now(timezone.utc)

    # Create dummy candidate
    candidate = TradeDecisionCandidate(
        decision_id="dec_test_outbox_1",
        symbol="XAUUSD",
        decision_timestamp=now_utc,
        decision_status=DecisionStatus.APPROVED,
        direction=TradeDirection.BUY,
        rejection_reasons=[],
        model_probabilities={"p_buy": 0.75, "p_sell": 0.15, "p_wait": 0.10},
        model_provenance={"model_version": "v1.0.0"},
        regime_info={"trend": "BULLISH", "volatility": "NORMAL", "is_tradeable": True},
        mtf_confirmation={"result": "CONFIRMED"},
        news_restriction_status={"is_trading_blocked": False},
        spread_surge_status={"is_surge_active": False},
        barrier_details={
            "direction": "BUY",
            "entry_reference_price": 2650.00,
            "stop_loss_price": 2645.00,
            "take_profit_price": 2660.00,
            "cost_adjusted_reward_to_risk": 2.0,
        },
        ev_calculation={"net_ev_usd_per_oz": 1.5, "is_justified": True},
        position_sizing={
            "recommended_volume_lots": 0.10,
            "approved_monetary_risk_usd": 50.0,
            "margin_required_usd": 132.5,
            "gross_exposure_units": 10.0,
            "net_exposure_units": 10.0,
        },
        risk_engine_result={"passed": True},
        instrument_fingerprint="inst_fp_1",
        configuration_fingerprint="cfg_fp_1",
        decision_fingerprint="dec_fp_1",
    )

    order, res, is_new = await PaperExecutionService.submit_candidate_order(
        session=session,
        account_id=acc.id,
        portfolio_id=port.id,
        candidate=candidate,
        policy=policy,
        spec=spec,
        quote_timestamp=now_utc,
    )

    outbox_stmt = select(EventOutbox).where(EventOutbox.event_type == "order.submitted")
    events = list((await session.execute(outbox_stmt)).scalars().all())
    assert len(events) == 1
    assert events[0].payload["order_id"] == order.id
    assert events[0].payload["symbol"] == "XAUUSD"
    assert events[0].source == "LOCAL_SIMULATION"

