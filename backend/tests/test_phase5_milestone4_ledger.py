"""
Phase 5 Milestone 4: Comprehensive Synthetic Test Suite - Financial Ledger Integrity.
Tests:
- Gapless rollback-safe sequence allocation under row locking.
- Canonical SHA-256 hash chaining and tampering detection.
- Idempotency preservation.
- Exact reversal validation and double-reversal prevention.
- Balance derivation strictly from cumulative signed events.
- Cross-account isolation.
"""

from datetime import datetime, timezone
from decimal import Decimal
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.ledger import AccountLedgerEvent, AccountLedgerHead
from backend.app.models.user import User
from backend.app.quant.risk.ledger_service import (
    AccountLedgerService,
    LedgerIntegrityError,
    LedgerReversalError,
    compute_genesis_hash,
)


@pytest_asyncio.fixture
async def setup_account_and_portfolio(db_session: AsyncSession):
    """Fixture creating user, account, and portfolio for ledger tests."""
    user = User(
        email="ledger_test@example.com",
        hashed_password="hashed_secret",
        role="trader",
        default_balance=100000.0,
        default_risk_pct=0.01,
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        user_id=user.id,
        account_number="ACC-LEDGER-001",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account)
    await db_session.flush()

    portfolio = Portfolio(
        account_id=account.id,
        name="Main Gold Portfolio",
        max_heat_fraction=0.040000,
        max_gross_exposure_units=500.0,
        max_net_exposure_units=300.0,
        status="ACTIVE",
    )
    db_session.add(portfolio)
    await db_session.flush()

    return user, account, portfolio


@pytest.mark.asyncio
async def test_ledger_initialization_and_genesis_event(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify genesis event creation, sequence 1, and genesis hash chaining."""
    user, account, portfolio = setup_account_and_portfolio

    head, genesis_event = await AccountLedgerService.initialize_account_ledger(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        initial_balance=50000.0,
        currency="USD",
    )

    assert head.last_sequence_number == 1
    assert genesis_event.account_sequence_number == 1
    assert genesis_event.event_type == "INITIAL_CAPITAL_ALLOCATION"
    assert float(genesis_event.signed_amount) == 50000.0

    # Genesis prev_hash verification
    expected_genesis_hash = compute_genesis_hash(account.id, portfolio.id, "USD")
    assert genesis_event.prev_event_hash == expected_genesis_hash
    assert genesis_event.event_hash == head.last_event_hash

    # Verify cumulative balance
    balance = await AccountLedgerService.get_settled_balance(
        db_session, account.id, portfolio.id
    )
    assert balance == 50000.0

    # Verify hash chain integrity
    is_valid, err = await AccountLedgerService.verify_hash_chain_integrity(
        db_session, account.id
    )
    assert is_valid is True
    assert err is None


@pytest.mark.asyncio
async def test_sequential_ledger_events_and_hash_chain(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify strictly increasing sequence numbers, hash linking, and balance accumulation."""
    user, account, portfolio = setup_account_and_portfolio

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 10000.0, "USD"
    )

    # Post Event 2: Trade Settlement +250.00
    ev2 = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-002",
        event_type="TRADE_SETTLEMENT",
        signed_amount=250.0,
        currency="USD",
        original_amount=250.0,
        original_currency="USD",
    )
    assert ev2.account_sequence_number == 2

    # Post Event 3: Commission Fee -15.00
    ev3 = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-003",
        event_type="COMMISSION_FEE",
        signed_amount=-15.0,
        currency="USD",
        original_amount=-15.0,
        original_currency="USD",
    )
    assert ev3.account_sequence_number == 3
    assert ev3.prev_event_hash == ev2.event_hash

    # Post Event 4: Trade Settlement -100.00
    ev4 = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-004",
        event_type="TRADE_SETTLEMENT",
        signed_amount=-100.0,
        currency="USD",
        original_amount=-100.0,
        original_currency="USD",
    )
    assert ev4.account_sequence_number == 4
    assert ev4.prev_event_hash == ev3.event_hash

    # Verify cumulative balance: 10000 + 250 - 15 - 100 = 10135.00
    balance = await AccountLedgerService.get_settled_balance(
        db_session, account.id, portfolio.id
    )
    assert balance == 10135.0

    # Verify complete hash chain
    is_valid, err = await AccountLedgerService.verify_hash_chain_integrity(
        db_session, account.id
    )
    assert is_valid is True
    assert err is None


@pytest.mark.asyncio
async def test_idempotency_preserves_state_without_duplication(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify that posting with identical idempotency key returns existing event without re-posting."""
    user, account, portfolio = setup_account_and_portfolio

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 20000.0, "USD"
    )

    ev_a = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="unique-idemp-001",
        event_type="TRADE_SETTLEMENT",
        signed_amount=500.0,
        currency="USD",
        original_amount=500.0,
        original_currency="USD",
    )
    assert ev_a.account_sequence_number == 2

    # Re-post identical idempotency key
    ev_b = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="unique-idemp-001",
        event_type="TRADE_SETTLEMENT",
        signed_amount=500.0,
        currency="USD",
        original_amount=500.0,
        original_currency="USD",
    )
    assert ev_b.id == ev_a.id
    assert ev_b.account_sequence_number == 2

    # Balance must remain 20500, not 21000
    balance = await AccountLedgerService.get_settled_balance(
        db_session, account.id, portfolio.id
    )
    assert balance == 20500.0


@pytest.mark.asyncio
async def test_hash_tampering_detection(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify that unauthorized modification of a ledger row is detected by chain verification."""
    user, account, portfolio = setup_account_and_portfolio

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 10000.0, "USD"
    )

    ev = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-tamper-01",
        event_type="TRADE_SETTLEMENT",
        signed_amount=100.0,
        currency="USD",
        original_amount=100.0,
        original_currency="USD",
    )

    # Tamper with the signed amount directly in the database object
    ev.signed_amount = 9999.0
    await db_session.flush()

    is_valid, err = await AccountLedgerService.verify_hash_chain_integrity(
        db_session, account.id
    )
    assert is_valid is False
    assert "tampering detected" in err.lower()


@pytest.mark.asyncio
async def test_correction_reversal_lifecycle(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify valid correction reversal, double reversal denial, and cannot reverse a reversal."""
    user, account, portfolio = setup_account_and_portfolio

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 10000.0, "USD"
    )

    # Post erroneous event: +300.00
    ev = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-erroneous",
        event_type="BALANCE_ADJUSTMENT",
        signed_amount=300.0,
        currency="USD",
        original_amount=300.0,
        original_currency="USD",
    )
    assert ev.account_sequence_number == 2
    bal1 = await AccountLedgerService.get_settled_balance(db_session, account.id, portfolio.id)
    assert bal1 == 10300.0

    # Post valid correction reversal
    rev_ev = await AccountLedgerService.post_correction_reversal(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        original_event_id=ev.id,
        idempotency_key="rev-erroneous",
        reason="Erroneous adjustment reversal",
    )
    assert rev_ev.account_sequence_number == 3
    assert rev_ev.event_type == "CORRECTION_REVERSAL"
    assert float(rev_ev.signed_amount) == -300.0
    assert rev_ev.reversal_of_event_id == ev.id

    # Balance must return to 10000.0
    bal2 = await AccountLedgerService.get_settled_balance(db_session, account.id, portfolio.id)
    assert bal2 == 10000.0

    # Attempt second reversal of the same event -> must fail
    with pytest.raises(LedgerReversalError, match="already been reversed"):
        await AccountLedgerService.post_correction_reversal(
            session=db_session,
            account_id=account.id,
            portfolio_id=portfolio.id,
            original_event_id=ev.id,
            idempotency_key="rev-duplicate",
            reason="Duplicate reversal attempt",
        )

    # Attempt reversal of the reversal event itself -> must fail
    with pytest.raises(LedgerReversalError, match="Cannot reverse a reversal"):
        await AccountLedgerService.post_correction_reversal(
            session=db_session,
            account_id=account.id,
            portfolio_id=portfolio.id,
            original_event_id=rev_ev.id,
            idempotency_key="rev-of-rev",
            reason="Reverse the reversal",
        )


@pytest.mark.asyncio
async def test_cross_account_reversal_isolation(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify that an account cannot reverse another account's ledger event."""
    user, account1, portfolio1 = setup_account_and_portfolio

    # Create account 2
    account2 = Account(
        user_id=user.id,
        account_number="ACC-LEDGER-002",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account2)
    await db_session.flush()

    portfolio2 = Portfolio(
        account_id=account2.id,
        name="Portfolio 2",
        status="ACTIVE",
    )
    db_session.add(portfolio2)
    await db_session.flush()

    await AccountLedgerService.initialize_account_ledger(
        db_session, account1.id, portfolio1.id, 5000.0, "USD"
    )
    await AccountLedgerService.initialize_account_ledger(
        db_session, account2.id, portfolio2.id, 5000.0, "USD"
    )

    ev_acc1 = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account1.id,
        portfolio_id=portfolio1.id,
        idempotency_key="acc1-tx1",
        event_type="TRADE_SETTLEMENT",
        signed_amount=100.0,
        currency="USD",
        original_amount=100.0,
        original_currency="USD",
    )

    # Account 2 attempts to reverse Account 1's event -> fails
    with pytest.raises(LedgerReversalError, match="Account/portfolio mismatch"):
        await AccountLedgerService.post_correction_reversal(
            session=db_session,
            account_id=account2.id,
            portfolio_id=portfolio2.id,
            original_event_id=ev_acc1.id,
            idempotency_key="acc2-rogue-rev",
            reason="Cross-account attack",
        )


@pytest.mark.asyncio
async def test_rollback_safety_preserves_gapless_sequence(
    db_session: AsyncSession,
    setup_account_and_portfolio,
):
    """Verify that an aborted transaction rolls back sequence counter without introducing gaps."""
    user, account, portfolio = setup_account_and_portfolio

    await AccountLedgerService.initialize_account_ledger(
        db_session, account.id, portfolio.id, 10000.0, "USD"
    )

    # Event 2
    ev2 = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-committed-02",
        event_type="TRADE_SETTLEMENT",
        signed_amount=100.0,
        currency="USD",
        original_amount=100.0,
        original_currency="USD",
    )
    assert ev2.account_sequence_number == 2

    # Simulate transaction abort using a nested savepoint
    nested = await db_session.begin_nested()
    try:
        # Post event in nested transaction
        await AccountLedgerService.post_ledger_event(
            session=db_session,
            account_id=account.id,
            portfolio_id=portfolio.id,
            idempotency_key="tx-aborted-03",
            event_type="TRADE_SETTLEMENT",
            signed_amount=50.0,
            currency="USD",
            original_amount=50.0,
            original_currency="USD",
        )
        # Force abort
        raise RuntimeError("Simulated transaction abort")
    except RuntimeError:
        await nested.rollback()

    # Verify head sequence remains 2
    head_stmt = select(AccountLedgerHead).where(AccountLedgerHead.account_id == account.id)
    head = (await db_session.execute(head_stmt)).scalar_one()
    assert head.last_sequence_number == 2
    assert head.last_event_hash == ev2.event_hash

    # Next successful transaction must get seq 3 (zero sequence gap!)
    ev3 = await AccountLedgerService.post_ledger_event(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        idempotency_key="tx-committed-03",
        event_type="TRADE_SETTLEMENT",
        signed_amount=200.0,
        currency="USD",
        original_amount=200.0,
        original_currency="USD",
    )
    assert ev3.account_sequence_number == 3
    assert ev3.prev_event_hash == ev2.event_hash

    # Complete chain integrity must be valid
    is_valid, err = await AccountLedgerService.verify_hash_chain_integrity(
        db_session, account.id
    )
    assert is_valid is True
    assert err is None
