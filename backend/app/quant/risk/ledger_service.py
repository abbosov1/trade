"""
Phase 5 Milestone 4: Immutable Financial Ledger Service.
Provides transactionally locked sequence allocation, length-prefixed canonical
SHA-256 hash chaining, exact reversal validation, and auditable balance derivation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.ledger import (
    AccountCashFlow,
    AccountLedgerEvent,
    AccountLedgerHead,
)


class LedgerIntegrityError(Exception):
    """Raised when ledger immutability, sequence, or hash integrity is violated."""
    pass


class LedgerReversalError(Exception):
    """Raised when an invalid reversal is attempted."""
    pass


def compute_genesis_hash(account_id: str, portfolio_id: str, currency: str) -> str:
    """Computes deterministic genesis seed hash for sequence 1."""
    genesis_str = f"GENESIS:{account_id}:{portfolio_id}:{currency.upper()}"
    return hashlib.sha256(genesis_str.encode("utf-8")).hexdigest()


def serialize_canonical_ledger_payload(
    account_id: str,
    portfolio_id: str,
    seq_num: int,
    idempotency_key: str,
    event_type: str,
    signed_amount: float,
    currency: str,
    original_amount: float,
    original_currency: str,
    fx_rate: float,
    posted_at: datetime,
    related_entity_type: str,
    related_entity_id: str,
    reversal_of_event_id: str,
    prev_hash: str,
) -> str:
    """
    Serializes ledger event into a length-prefixed canonical string format.
    Eliminates JSON ordering ambiguity and floating-point serialization discrepancies.
    Format: len(field):field|len(field):field|...
    """
    amt_str = f"{Decimal(str(signed_amount)):.4f}"
    orig_amt_str = f"{Decimal(str(original_amount)):.4f}"
    fx_str = f"{Decimal(str(fx_rate)):.8f}"
    
    # Ensure UTC ISO 8601 formatting
    if posted_at.tzinfo is None:
        posted_at_utc = posted_at.replace(tzinfo=timezone.utc)
    else:
        posted_at_utc = posted_at.astimezone(timezone.utc)
    ts_str = posted_at_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    fields = [
        str(account_id),
        str(portfolio_id),
        str(seq_num),
        str(idempotency_key),
        str(event_type),
        amt_str,
        str(currency).upper(),
        orig_amt_str,
        str(original_currency).upper(),
        fx_str,
        ts_str,
        str(related_entity_type or ""),
        str(related_entity_id or ""),
        str(reversal_of_event_id or ""),
        str(prev_hash),
    ]

    return "|".join(f"{len(f)}:{f}" for f in fields)


def compute_event_hash(canonical_payload: str) -> str:
    """Computes SHA-256 digest of canonical payload string."""
    return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()


class AccountLedgerService:
    """Institutional financial ledger service enforcing immutability and atomic sequencing."""

    @staticmethod
    async def initialize_account_ledger(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        initial_balance: float,
        currency: str = "USD",
        idempotency_key: Optional[str] = None,
    ) -> Tuple[AccountLedgerHead, AccountLedgerEvent]:
        """
        Initializes an account ledger head and posts the immutable genesis
        INITIAL_CAPITAL_ALLOCATION event.
        """
        # 1. Check if head already exists
        head_stmt = (
            select(AccountLedgerHead)
            .where(AccountLedgerHead.account_id == account_id)
            .with_for_update()
        )
        existing_head = (await session.execute(head_stmt)).scalar_one_or_none()
        if existing_head:
            # Return existing genesis event
            event_stmt = select(AccountLedgerEvent).where(
                AccountLedgerEvent.account_id == account_id,
                AccountLedgerEvent.account_sequence_number == 1,
            )
            event = (await session.execute(event_stmt)).scalar_one()
            return existing_head, event

        # 2. Compute Genesis Hash for Seq 1
        genesis_prev_hash = compute_genesis_hash(account_id, portfolio_id, currency)
        head = AccountLedgerHead(
            account_id=account_id,
            portfolio_id=portfolio_id,
            last_sequence_number=0,
            last_event_hash=genesis_prev_hash,
            updated_at=datetime.now(timezone.utc),
        )
        session.add(head)
        await session.flush()

        # 3. Post Initial Capital Genesis Event
        key = idempotency_key or f"genesis-{account_id}-{portfolio_id}"
        event = await AccountLedgerService.post_ledger_event(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            idempotency_key=key,
            event_type="INITIAL_CAPITAL_ALLOCATION",
            signed_amount=initial_balance,
            currency=currency,
            original_amount=initial_balance,
            original_currency=currency,
            fx_rate=1.0,
            fx_provenance={"source": "INITIAL_ALLOCATION", "rate": 1.0},
        )

        return head, event

    @staticmethod
    async def post_ledger_event(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        idempotency_key: str,
        event_type: str,
        signed_amount: float,
        currency: str,
        original_amount: float,
        original_currency: str,
        fx_rate: float = 1.0,
        fx_provenance: Optional[Dict[str, Any]] = None,
        related_entity_type: Optional[str] = None,
        related_entity_id: Optional[str] = None,
        reversal_of_event_id: Optional[str] = None,
    ) -> AccountLedgerEvent:
        """
        Atomically post an immutable ledger event under row lock.
        Rollback safe: transaction failure rolls back sequence counter without gaps.
        """
        # 1. Idempotency Check: if key already exists, return existing event
        existing_stmt = select(AccountLedgerEvent).where(
            AccountLedgerEvent.idempotency_key == idempotency_key
        )
        existing_event = (await session.execute(existing_stmt)).scalar_one_or_none()
        if existing_event:
            return existing_event

        # 2. Pessimistic Row Lock on Account Ledger Head
        head_stmt = (
            select(AccountLedgerHead)
            .where(AccountLedgerHead.account_id == account_id)
            .with_for_update()
        )
        head = (await session.execute(head_stmt)).scalar_one_or_none()
        if not head:
            raise LedgerIntegrityError(f"Ledger head missing for account {account_id}")

        # 3. Allocate Next Gapless Sequence
        next_seq = head.last_sequence_number + 1
        prev_hash = head.last_event_hash
        posted_at_utc = datetime.now(timezone.utc)
        event_id = str(uuid.uuid4())

        # 4. Serialize and Hash Canonical Payload
        canonical_str = serialize_canonical_ledger_payload(
            account_id=account_id,
            portfolio_id=portfolio_id,
            seq_num=next_seq,
            idempotency_key=idempotency_key,
            event_type=event_type,
            signed_amount=signed_amount,
            currency=currency,
            original_amount=original_amount,
            original_currency=original_currency,
            fx_rate=fx_rate,
            posted_at=posted_at_utc,
            related_entity_type=related_entity_type or "",
            related_entity_id=related_entity_id or "",
            reversal_of_event_id=reversal_of_event_id or "",
            prev_hash=prev_hash,
        )
        event_hash = compute_event_hash(canonical_str)

        # 5. Insert Immutable Event
        event = AccountLedgerEvent(
            id=event_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            account_sequence_number=next_seq,
            idempotency_key=idempotency_key,
            event_type=event_type,
            signed_amount=signed_amount,
            currency=currency.upper(),
            original_amount=original_amount,
            original_currency=original_currency.upper(),
            fx_rate=fx_rate,
            fx_rate_provenance=fx_provenance or {},
            posted_at=posted_at_utc,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
            reversal_of_event_id=reversal_of_event_id,
            prev_event_hash=prev_hash,
            event_hash=event_hash,
            created_at=posted_at_utc,
        )
        session.add(event)

        # 6. Advance Head
        head.last_sequence_number = next_seq
        head.last_event_hash = event_hash
        head.updated_at = posted_at_utc

        await session.flush()
        return event

    @staticmethod
    async def post_correction_reversal(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        original_event_id: str,
        idempotency_key: str,
        reason: str,
    ) -> AccountLedgerEvent:
        """
        Posts an exact correction reversal for an existing ledger event.
        Enforces:
        - Original event must exist and belong to the same account/portfolio.
        - Original event cannot be a reversal itself.
        - Exactly one reversal per event (unique reversal constraint).
        - Reversal signed amount is exact negation (-1 * original.signed_amount).
        """
        # 1. Lookup Original Event
        orig_stmt = select(AccountLedgerEvent).where(
            AccountLedgerEvent.id == original_event_id
        )
        orig_event = (await session.execute(orig_stmt)).scalar_one_or_none()
        if not orig_event:
            raise LedgerReversalError(f"Original event {original_event_id} not found")

        if orig_event.account_id != account_id or orig_event.portfolio_id != portfolio_id:
            raise LedgerReversalError(
                f"Account/portfolio mismatch for event {original_event_id}"
            )

        # 2. Cannot reverse a reversal
        if orig_event.event_type == "CORRECTION_REVERSAL" or orig_event.reversal_of_event_id is not None:
            raise LedgerReversalError("Cannot reverse a reversal event")

        # 3. Check if already reversed
        rev_check_stmt = select(AccountLedgerEvent).where(
            AccountLedgerEvent.reversal_of_event_id == original_event_id
        )
        existing_rev = (await session.execute(rev_check_stmt)).scalar_one_or_none()
        if existing_rev:
            raise LedgerReversalError(
                f"Event {original_event_id} has already been reversed by {existing_rev.id}"
            )

        # 4. Exact Negation
        negated_signed_amount = -float(orig_event.signed_amount)
        negated_orig_amount = -float(orig_event.original_amount)

        # 5. Post Reversal Event
        return await AccountLedgerService.post_ledger_event(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            idempotency_key=idempotency_key,
            event_type="CORRECTION_REVERSAL",
            signed_amount=negated_signed_amount,
            currency=orig_event.currency,
            original_amount=negated_orig_amount,
            original_currency=orig_event.original_currency,
            fx_rate=orig_event.fx_rate,
            fx_provenance={
                "reversal_reason": reason,
                "reversal_of_event_id": original_event_id,
                "original_fx_provenance": orig_event.fx_rate_provenance,
            },
            related_entity_type="account_ledger_events",
            related_entity_id=original_event_id,
            reversal_of_event_id=original_event_id,
        )

    @staticmethod
    async def get_settled_balance(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
    ) -> float:
        """
        Derives settled cash balance strictly as the cumulative sum of signed ledger amounts.
        Balance = SUM(signed_amount)
        """
        stmt = select(func.sum(AccountLedgerEvent.signed_amount)).where(
            AccountLedgerEvent.account_id == account_id,
            AccountLedgerEvent.portfolio_id == portfolio_id,
        )
        total = (await session.execute(stmt)).scalar()
        return round(float(total or 0.0), 4)

    @staticmethod
    async def verify_hash_chain_integrity(
        session: AsyncSession,
        account_id: str,
    ) -> Tuple[bool, Optional[str]]:
        """
        Verifies the complete SHA-256 hash chain and sequence continuity for an account.
        Returns (is_valid, error_detail).
        """
        stmt = (
            select(AccountLedgerEvent)
            .where(AccountLedgerEvent.account_id == account_id)
            .order_by(AccountLedgerEvent.account_sequence_number.asc())
        )
        events = (await session.execute(stmt)).scalars().all()
        if not events:
            return True, None

        head_stmt = select(AccountLedgerHead).where(AccountLedgerHead.account_id == account_id)
        head = (await session.execute(head_stmt)).scalar_one_or_none()
        if not head:
            return False, f"Missing ledger head for account {account_id}"

        expected_prev_hash: Optional[str] = None

        for idx, event in enumerate(events, start=1):
            # Check sequence continuity
            if event.account_sequence_number != idx:
                return (
                    False,
                    f"Sequence gap or out of order at index {idx}: expected {idx}, found {event.account_sequence_number}",
                )

            # Check genesis prev_hash
            if idx == 1:
                genesis_hash = compute_genesis_hash(
                    event.account_id, event.portfolio_id, event.currency
                )
                if event.prev_event_hash != genesis_hash:
                    return (
                        False,
                        f"Genesis prev_hash mismatch: expected {genesis_hash}, found {event.prev_event_hash}",
                    )
            else:
                if event.prev_event_hash != expected_prev_hash:
                    return (
                        False,
                        f"Hash chain break at seq {event.account_sequence_number}: expected prev_hash {expected_prev_hash}, found {event.prev_event_hash}",
                    )

            # Recompute canonical payload and digest
            recomputed_canonical = serialize_canonical_ledger_payload(
                account_id=event.account_id,
                portfolio_id=event.portfolio_id,
                seq_num=event.account_sequence_number,
                idempotency_key=event.idempotency_key,
                event_type=event.event_type,
                signed_amount=event.signed_amount,
                currency=event.currency,
                original_amount=event.original_amount,
                original_currency=event.original_currency,
                fx_rate=event.fx_rate,
                posted_at=event.posted_at,
                related_entity_type=event.related_entity_type or "",
                related_entity_id=event.related_entity_id or "",
                reversal_of_event_id=event.reversal_of_event_id or "",
                prev_hash=event.prev_event_hash,
            )
            recomputed_hash = compute_event_hash(recomputed_canonical)

            if event.event_hash != recomputed_hash:
                return (
                    False,
                    f"Event hash tampering detected at seq {event.account_sequence_number}: stored {event.event_hash}, computed {recomputed_hash}",
                )

            expected_prev_hash = event.event_hash

        # Verify head alignment
        last_event = events[-1]
        if head.last_sequence_number != last_event.account_sequence_number:
            return (
                False,
                f"Ledger head sequence mismatch: head={head.last_sequence_number}, last_event={last_event.account_sequence_number}",
            )
        if head.last_event_hash != last_event.event_hash:
            return (
                False,
                f"Ledger head hash mismatch: head={head.last_event_hash}, last_event={last_event.event_hash}",
            )

        return True, None
