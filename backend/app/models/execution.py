"""
Phase 5 Milestone 4: Execution, Orders, Reservations & Positions Models.
Provides simulated atomic order lifecycles, risk reservations, partial fills,
hedging positions, and closed trade settlements.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base, TimestampMixin, utc_now


class Order(Base, TimestampMixin):
    """Simulated or paper broker order entity."""
    __tablename__ = "orders"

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
    signal_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("signals.id", ondelete="RESTRICT"),
        nullable=True
    )
    symbol: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )
    side: Mapped[str] = mapped_column(
        String(10),
        nullable=False
    )
    order_type: Mapped[str] = mapped_column(
        String(20),
        default="MARKET",
        nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="PENDING_RESERVATION",
        nullable=False,
        index=True
    )
    requested_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        nullable=False
    )
    filled_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        default=0.0000,
        nullable=False
    )
    remaining_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        nullable=False
    )
    entry_price_target: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    stop_loss_price: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    take_profit_price: Mapped[Optional[float]] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=True
    )
    spec_fingerprint: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True
    )
    submitted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    closed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_orders_portfolio",
            ondelete="RESTRICT"
        ),
        UniqueConstraint("account_id", "portfolio_id", "id", name="uq_account_order"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="chk_order_side"),
        CheckConstraint(
            "status IN ("
            "'PENDING_RESERVATION', 'RESERVED', 'SUBMITTED', "
            "'PARTIALLY_FILLED', 'FILLED', 'CANCELLED', 'EXPIRED', 'REJECTED')",
            name="chk_order_status"
        ),
    )


class RiskReservation(Base):
    """In-flight headroom reservation covering monetary stop risk, margin, and exposure."""
    __tablename__ = "risk_reservations"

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
    order_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False
    )
    reserved_stop_risk: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    reserved_margin: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    reserved_gross_units: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    reserved_net_units: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="ACTIVE",
        nullable=False
    )
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )
    released_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_reservations_portfolio",
            ondelete="RESTRICT"
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'PARTIALLY_CONSUMED', 'CONSUMED', 'RELEASED', 'EXPIRED')",
            name="chk_reservation_status"
        ),
    )


class Position(Base, TimestampMixin):
    """Hedging position master entity representing an open or closed market holding."""
    __tablename__ = "positions"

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
    symbol: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )
    side: Mapped[str] = mapped_column(
        String(10),
        nullable=False
    )
    open_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        nullable=False
    )
    remaining_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        nullable=False
    )
    volume_weighted_entry_price: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    current_stop_loss: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    current_take_profit: Mapped[Optional[float]] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=True
    )
    total_committed_risk: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    spec_fingerprint: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="OPEN",
        nullable=False,
        index=True
    )
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )
    closed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_positions_portfolio",
            ondelete="RESTRICT"
        ),
        UniqueConstraint("account_id", "portfolio_id", "id", name="uq_account_position"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="chk_position_side"),
        CheckConstraint(
            "status IN ('OPEN', 'PARTIALLY_CLOSED', 'CLOSED')",
            name="chk_position_status"
        ),
    )


class Fill(Base):
    """Granular execution fill tranche record."""
    __tablename__ = "fills"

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
    position_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("positions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    order_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    tranche_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )
    fill_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        nullable=False
    )
    fill_price: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    approved_tranche_risk: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    actual_fill_stop_risk: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    committed_tranche_risk: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    commission_paid: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        default=0.0000,
        nullable=False
    )
    filled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )
    broker_execution_id: Mapped[Optional[str]] = mapped_column(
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
            name="fk_fills_portfolio",
            ondelete="RESTRICT"
        ),
        UniqueConstraint("position_id", "tranche_index", name="uq_position_tranche"),
    )


class TradeSettlement(Base):
    """Final financial trade settlement record on position closure."""
    __tablename__ = "trade_settlements"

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
    position_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("positions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    ledger_event_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("account_ledger_events.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    closed_volume: Mapped[float] = mapped_column(
        Numeric(12, 4, asdecimal=False),
        nullable=False
    )
    closing_price: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    gross_realized_pnl: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    total_commission: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        default=0.0000,
        nullable=False
    )
    total_financing_swap: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        default=0.0000,
        nullable=False
    )
    net_realized_pnl: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    settled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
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
            name="fk_settlements_portfolio",
            ondelete="RESTRICT"
        ),
    )
