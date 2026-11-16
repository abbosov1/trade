"""
Phase 5 Milestone 4: Financial Ledger Relational Models.
Provides immutable financial journal entries, transaction-locked ledger heads,
and audit-compliant cash flow records.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional
import uuid

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base, TimestampMixin, utc_now


class AccountLedgerHead(Base):
    """Pessimistic row-level lock target for gapless, atomic sequence allocation."""
    __tablename__ = "account_ledger_heads"

    account_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        primary_key=True
    )
    portfolio_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )
    last_sequence_number: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        nullable=False
    )
    last_event_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_ledger_heads_portfolio",
            ondelete="RESTRICT"
        ),
    )


class AccountLedgerEvent(Base):
    """
    Immutable financial transaction record.
    Append-only: UPDATE, DELETE, and TRUNCATE are prohibited.
    """
    __tablename__ = "account_ledger_events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        index=True
    )
    portfolio_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        index=True
    )
    account_sequence_number: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        nullable=False,
        index=True
    )
    event_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False
    )
    signed_amount: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False
    )
    original_amount: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    original_currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False
    )
    fx_rate: Mapped[float] = mapped_column(
        Numeric(18, 8, asdecimal=False),
        default=1.00000000,
        nullable=False
    )
    fx_rate_provenance: Mapped[Dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False
    )
    posted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True
    )
    related_entity_type: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True
    )
    related_entity_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        nullable=True
    )
    reversal_of_event_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("account_ledger_events.id", ondelete="RESTRICT"),
        nullable=True
    )
    prev_event_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False
    )
    event_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_ledger_events_portfolio",
            ondelete="RESTRICT"
        ),
        UniqueConstraint(
            "account_id", "account_sequence_number",
            name="uq_account_ledger_seq"
        ),
        UniqueConstraint(
            "reversal_of_event_id",
            name="uq_reversal_single_target"
        ),
        CheckConstraint(
            "event_type IN ("
            "'INITIAL_CAPITAL_ALLOCATION', 'CASH_DEPOSIT', 'CASH_WITHDRAWAL', "
            "'TRADE_SETTLEMENT', 'COMMISSION_FEE', 'FINANCING_SWAP', "
            "'CORRECTION_REVERSAL', 'BALANCE_ADJUSTMENT')",
            name="chk_ledger_event_type"
        ),
        Index("idx_ledger_events_account_posted", "account_id", "portfolio_id", "posted_at"),
    )


class AccountCashFlow(Base):
    """Categorized audit trail for realized balance movements and external cash flows."""
    __tablename__ = "account_cash_flows"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        index=True
    )
    portfolio_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        index=True
    )
    ledger_event_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("account_ledger_events.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    flow_category: Mapped[str] = mapped_column(
        String(50),
        nullable=False
    )
    amount: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False
    )
    realized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    reference_id: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_cash_flows_portfolio",
            ondelete="RESTRICT"
        ),
        CheckConstraint(
            "flow_category IN ('SETTLEMENT', 'COMMISSION', 'SWAP', 'DEPOSIT', 'WITHDRAWAL')",
            name="chk_cash_flow_category"
        ),
    )
