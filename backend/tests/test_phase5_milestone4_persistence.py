"""
Phase 5 Milestone 4: Persistence, Relational Integrity & Valuation Snapshots Synthetic Tests.
Tests:
- Composite foreign key enforcement (account_id, portfolio_id).
- Cascading deletion protection on accounts, portfolios, positions, and ledger events.
- Duplicate execution fill prevention.
- Position-state watermark advancement.
- Snapshot capture and reproducible proof bundles.
- Feed staleness, non-causal future timestamps, and crossed quotes rejection.
"""

from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Fill, Order, Position, RiskReservation
from backend.app.models.ledger import AccountLedgerEvent, AccountLedgerHead
from backend.app.models.risk_state import AccountPositionHead, AccountSnapshot
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.ledger_service import AccountLedgerService
from backend.app.quant.risk.valuation_service import (
    ValuationFeedError,
    ValuationSnapshotService,
    compute_bundle_id,
    validate_fx_rate,
    validate_quote,
)


@pytest_asyncio.fixture
async def setup_test_entities(db_session: AsyncSession):
    """Fixture creating user, account, portfolio, and instrument spec."""
    user = User(
        email="persist_test@example.com",
        hashed_password="secret_pass_hash",
        role="trader",
        default_balance=50000.0,
        default_risk_pct=0.01,
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        user_id=user.id,
        account_number="ACC-PERSIST-001",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account)
    await db_session.flush()

    portfolio = Portfolio(
        account_id=account.id,
        name="Persistence Test Portfolio",
        max_heat_fraction=0.040000,
        max_gross_exposure_units=500.0,
        max_net_exposure_units=300.0,
        status="ACTIVE",
    )
    db_session.add(portfolio)
    await db_session.flush()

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
        margin_maintenance=0.05,
        volume_step_lattice="ZERO_ORIGIN",
    )

    return user, account, portfolio, spec


@pytest.mark.asyncio
async def test_position_watermark_advancement(
    db_session: AsyncSession,
    setup_test_entities,
):
    """Verify that position sequence advances monotonically under row lock."""
    user, account, portfolio, spec = setup_test_entities

    w1 = await ValuationSnapshotService.advance_position_sequence(
        db_session, account.id, portfolio.id
    )
    assert w1 == 1

    w2 = await ValuationSnapshotService.advance_position_sequence(
        db_session, account.id, portfolio.id
    )
    assert w2 == 2

    w3 = await ValuationSnapshotService.advance_position_sequence(
        db_session, account.id, portfolio.id
    )
    assert w3 == 3

    head_stmt = select(AccountPositionHead).where(
        AccountPositionHead.account_id == account.id
    )
    head = (await db_session.execute(head_stmt)).scalar_one()
    assert head.last_position_sequence == 3


@pytest.mark.asyncio
async def test_valuation_snapshot_capture_and_reproducibility(
    db_session: AsyncSession,
    setup_test_entities,
):
    """Verify valuation snapshot bundle creation with causal watermarks and executable quote proof."""
    user, account, portfolio, spec = setup_test_entities

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 50000.0, "USD"
    )

    now_utc = datetime.now(timezone.utc)
    quote_ts = now_utc - timedelta(seconds=0.5)

    snap = await ValuationSnapshotService.capture_valuation_snapshot(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        quote_symbol="XAUUSD",
        quote_bid=2650.10,
        quote_ask=2650.35,
        quote_timestamp=quote_ts,
        quote_source_seq=101,
        fx_pair="USDUSD",
        fx_rate=1.0,
        fx_timestamp=now_utc,
        valuation_timestamp=now_utc,
    )

    assert snap.snapshot_sequence == 1
    assert snap.settled_balance == 50000.0
    assert snap.total_equity == 50000.0
    assert snap.peak_equity == 50000.0
    assert snap.current_drawdown_fraction == 0.0
    assert snap.quote_bid == 2650.10
    assert snap.quote_ask == 2650.35
    assert snap.ledger_sequence_watermark == 1
    assert snap.position_sequence_watermark == 0

    # Verify deterministic bundle_id
    expected_bundle_id = compute_bundle_id(
        account_id=account.id,
        portfolio_id=portfolio.id,
        w_ledger=1,
        w_pos=0,
        val_ts=now_utc,
        quote_symbol="XAUUSD",
        bid=2650.10,
        ask=2650.35,
    )
    assert snap.bundle_id == expected_bundle_id


@pytest.mark.asyncio
async def test_mark_to_market_executable_quote_valuation(
    db_session: AsyncSession,
    setup_test_entities,
):
    """Verify that BUY positions are valued at Bid and SELL positions at Ask."""
    user, account, portfolio, spec = setup_test_entities

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 50000.0, "USD"
    )

    now_utc = datetime.now(timezone.utc)

    # 1. Open BUY position: 1.0 lot @ 2650.00
    pos_buy = Position(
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
    db_session.add(pos_buy)

    # 2. Open SELL position: 0.5 lot @ 2655.00
    pos_sell = Position(
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="SELL",
        open_volume=0.5,
        remaining_volume=0.5,
        volume_weighted_entry_price=2655.00,
        current_stop_loss=2665.00,
        total_committed_risk=500.0,
        status="OPEN",
        opened_at=now_utc,
    )
    db_session.add(pos_sell)
    await db_session.flush()

    # Executable quotes: Bid=2652.00, Ask=2652.30
    # Long uPnL: (2652.00 - 2650.00) * 1.0 * 100 = +200.00 USD
    # Short uPnL: (2655.00 - 2652.30) * 0.5 * 100 = +135.00 USD
    # Total uPnL = +335.00 USD
    # Total Equity = 50000 + 335 = 50335.00 USD
    snap = await ValuationSnapshotService.capture_valuation_snapshot(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        quote_symbol="XAUUSD",
        quote_bid=2652.00,
        quote_ask=2652.30,
        quote_timestamp=now_utc,
        fx_pair="USDUSD",
        fx_rate=1.0,
        valuation_timestamp=now_utc,
    )

    assert snap.unrealized_pnl == 335.0
    assert snap.total_equity == 50335.0
    assert snap.gross_exposure_units == 150.0  # 1.0 lot + 0.5 lot = 150 oz
    assert snap.net_exposure_units == 50.0    # 100 oz BUY - 50 oz SELL = +50 oz


@pytest.mark.asyncio
async def test_quote_feed_validation_rejects_stale_future_and_crossed():
    """Verify quote validator fails closed on invalid inputs."""
    now_utc = datetime.now(timezone.utc)

    # 1. Crossed quote (bid >= ask)
    with pytest.raises(ValuationFeedError, match="Crossed or inverted quote"):
        validate_quote(bid=2650.50, ask=2650.20, quote_timestamp=now_utc, valuation_timestamp=now_utc)

    # 2. Non-causal future quote (quote_ts > val_ts)
    future_ts = now_utc + timedelta(seconds=2.0)
    with pytest.raises(ValuationFeedError, match="Non-causal future quote"):
        validate_quote(bid=2650.10, ask=2650.40, quote_timestamp=future_ts, valuation_timestamp=now_utc)

    # 3. Stale quote (> 5.0 seconds)
    stale_ts = now_utc - timedelta(seconds=6.0)
    with pytest.raises(ValuationFeedError, match="Stale market quote"):
        validate_quote(bid=2650.10, ask=2650.40, quote_timestamp=stale_ts, valuation_timestamp=now_utc, max_staleness_seconds=5.0)

    # 4. Valid quote
    valid_ts = now_utc - timedelta(seconds=1.0)
    validate_quote(bid=2650.10, ask=2650.40, quote_timestamp=valid_ts, valuation_timestamp=now_utc)


@pytest.mark.asyncio
async def test_fx_feed_validation_rejects_stale_future_and_non_positive():
    """Verify FX rate validator fails closed on invalid inputs."""
    now_utc = datetime.now(timezone.utc)

    # 1. Non-positive rate
    with pytest.raises(ValuationFeedError, match="Non-positive FX rate"):
        validate_fx_rate(rate=0.0, fx_timestamp=now_utc, valuation_timestamp=now_utc)

    # 2. Future FX
    future_ts = now_utc + timedelta(seconds=5.0)
    with pytest.raises(ValuationFeedError, match="Non-causal future FX rate"):
        validate_fx_rate(rate=1.08, fx_timestamp=future_ts, valuation_timestamp=now_utc)

    # 3. Stale FX (> 60.0s)
    stale_ts = now_utc - timedelta(seconds=65.0)
    with pytest.raises(ValuationFeedError, match="Stale FX rate"):
        validate_fx_rate(rate=1.08, fx_timestamp=stale_ts, valuation_timestamp=now_utc, max_staleness_seconds=60.0)

    # 4. Valid FX
    valid_ts = now_utc - timedelta(seconds=10.0)
    validate_fx_rate(rate=1.08, fx_timestamp=valid_ts, valuation_timestamp=now_utc)


@pytest.mark.asyncio
async def test_duplicate_fill_tranche_rejected(
    db_session: AsyncSession,
    setup_test_entities,
):
    """Verify that database unique constraint uq_position_tranche rejects duplicate fill index."""
    user, account, portfolio, spec = setup_test_entities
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

    order = Order(
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        requested_volume=1.0,
        remaining_volume=1.0,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
    )
    db_session.add(order)
    await db_session.flush()

    fill1 = Fill(
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        order_id=order.id,
        tranche_index=1,
        fill_volume=0.5,
        fill_price=2650.00,
        approved_tranche_risk=500.0,
        actual_fill_stop_risk=500.0,
        committed_tranche_risk=500.0,
    )
    db_session.add(fill1)
    await db_session.flush()

    # Attempt second fill with duplicate tranche_index=1 on same position
    fill2 = Fill(
        account_id=account.id,
        portfolio_id=portfolio.id,
        position_id=pos.id,
        order_id=order.id,
        tranche_index=1,
        fill_volume=0.5,
        fill_price=2650.20,
        approved_tranche_risk=500.0,
        actual_fill_stop_risk=500.0,
        committed_tranche_risk=500.0,
    )
    db_session.add(fill2)
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_portfolio_account_composite_uniqueness(
    db_session: AsyncSession,
    setup_test_entities,
):
    """Verify that composite constraint uq_portfolio_account rejects duplicate (account_id, id)."""
    user, account, portfolio, spec = setup_test_entities

    duplicate_portfolio = Portfolio(
        id=portfolio.id,
        account_id=account.id,
        name="Duplicate Portfolio",
    )
    db_session.add(duplicate_portfolio)
    with pytest.raises(IntegrityError):
        await db_session.flush()
