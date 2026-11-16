import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    String
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base, TimestampMixin


class Trade(Base, TimestampMixin):
    """Execution record for simulated or paper broker positions."""
    __tablename__ = "trades"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    signal_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("signals.id", ondelete="SET NULL"),
        nullable=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    account_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True
    )
    portfolio_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        nullable=True,
        index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)  # 'BUY', 'SELL'
    quantity_lots: Mapped[float] = mapped_column(Float, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sl_price: Mapped[float] = mapped_column(Float, nullable=False)
    tp_price: Mapped[float] = mapped_column(Float, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pips: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    commission: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    slippage_pips: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    execution_status: Mapped[str] = mapped_column(
        String(30),
        default="OPEN",
        index=True,
        nullable=False
    )  # 'OPEN', 'CLOSED', 'REJECTED'
    execution_mode: Mapped[str] = mapped_column(
        String(30),
        default="SIMULATED",
        nullable=False
    )  # 'SIMULATED', 'ALPACA_PAPER', 'OANDA_PRACTICE'
    broker_order_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    user = relationship("User", back_populates="trades")
    signal = relationship("Signal", back_populates="trades")

    __table_args__ = (
        Index("idx_trades_user_status_time", "user_id", "execution_status", "opened_at"),
    )

    def __repr__(self) -> str:
        return f"<Trade {self.symbol} {self.side} Lots={self.quantity_lots} Status={self.execution_status}>"
