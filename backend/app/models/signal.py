import uuid
from datetime import datetime
from typing import Any, Dict, Optional
from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    JSON,
    String
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base, TimestampMixin


class Signal(Base, TimestampMixin):
    """AI quantitative trading decision and execution plan."""
    __tablename__ = "signals"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    user_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    symbol: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    
    # Decisions: BUY, SELL, WAIT
    signal_type: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Calibrated Probabilities
    p_buy: Mapped[float] = mapped_column(Float, nullable=False)
    p_sell: Mapped[float] = mapped_column(Float, nullable=False)
    p_wait: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)

    # Execution Parameters
    entry_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sl_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    tp_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sl_pips: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    tp_pips: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rr_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    estimated_costs: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    expected_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Market State & Metadata
    market_regime: Mapped[str] = mapped_column(String(50), nullable=False)
    model_version: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30),
        default="PENDING",
        index=True,
        nullable=False
    )  # 'PENDING', 'ACTIVE', 'HIT_TP', 'HIT_SL', 'EXPIRED', 'CANCELLED'
    realized_pips: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Relationships
    trades = relationship("Trade", back_populates="signal")

    __table_args__ = (
        Index("idx_signals_sym_status", "symbol", "status", "timestamp"),
    )

    def __repr__(self) -> str:
        return f"<Signal {self.symbol} {self.signal_type} P_BUY={self.p_buy:.3f} Status={self.status}>"
