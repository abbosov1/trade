"""
Phase 5 Milestone 4: Risk State, Position Sequencing & Valuation Snapshot Models.
Provides account-wide position sequence heads, valuation provenance snapshots,
and single-source-of-truth platform risk state machines.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, utc_now


class AccountPositionHead(Base):
    """Account-wide position sequence lock target for consistent state transitions."""
    __tablename__ = "account_position_heads"

    account_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        primary_key=True
    )
    portfolio_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )
    last_position_sequence: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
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
            name="fk_position_heads_portfolio",
            ondelete="RESTRICT"
        ),
    )


class AccountSnapshot(Base):
    """Point-in-time reproducible valuation cut bundle with causal proof."""
    __tablename__ = "account_snapshots"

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
    snapshot_sequence: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )
    valuation_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True
    )
    bundle_id: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True
    )
    settled_balance: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    unrealized_pnl: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    total_equity: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    peak_equity: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    current_drawdown_fraction: Mapped[float] = mapped_column(
        Numeric(8, 6, asdecimal=False),
        nullable=False
    )
    committed_portfolio_heat: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    portfolio_heat_fraction: Mapped[float] = mapped_column(
        Numeric(8, 6, asdecimal=False),
        nullable=False
    )
    total_margin_used: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    available_margin: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    margin_headroom: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    gross_exposure_units: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    net_exposure_units: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        nullable=False
    )
    open_positions_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    pending_orders_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )

    # Valuation feed proof
    quote_symbol: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )
    quote_bid: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    quote_ask: Mapped[float] = mapped_column(
        Numeric(18, 5, asdecimal=False),
        nullable=False
    )
    quote_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    quote_source_sequence: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        nullable=True
    )
    fx_pair: Mapped[str] = mapped_column(
        String(20),
        default="USDUSD",
        nullable=False
    )
    fx_rate: Mapped[float] = mapped_column(
        Numeric(18, 8, asdecimal=False),
        default=1.00000000,
        nullable=False
    )
    fx_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    fx_source_sequence: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        nullable=True
    )

    # Causal sequence watermarks
    ledger_sequence_watermark: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )
    position_sequence_watermark: Mapped[int] = mapped_column(
        BigInteger,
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
            name="fk_snapshots_portfolio",
            ondelete="RESTRICT"
        ),
        UniqueConstraint(
            "account_id", "snapshot_sequence",
            name="uq_account_snapshot_seq"
        ),
        Index("idx_snapshots_val_time", "account_id", "valuation_timestamp"),
    )


class PlatformRiskState(Base):
    """Single-source-of-truth circuit breaker state per account/portfolio."""
    __tablename__ = "platform_risk_state"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )
    portfolio_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )
    state_machine_enum: Mapped[str] = mapped_column(
        String(50),
        default="NORMAL",
        nullable=False
    )
    is_halted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False
    )
    consecutive_losses: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    cooldown_probation_active: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False
    )
    cooldown_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    probation_clean_bars_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    probation_winning_trades_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    drawdown_tier: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    volatility_regime: Mapped[str] = mapped_column(
        String(30),
        default="NORMAL",
        nullable=False
    )
    active_triggers_mask: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )
    state_version: Mapped[int] = mapped_column(
        BigInteger,
        default=1,
        nullable=False
    )
    last_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_risk_state_portfolio",
            ondelete="RESTRICT"
        ),
        UniqueConstraint("account_id", "portfolio_id", name="uq_platform_risk_portfolio"),
        CheckConstraint(
            "state_machine_enum IN ("
            "'NORMAL', 'HEAT_WARNING', 'DRAWDOWN_THROTTLED', 'VOLATILITY_RESTRICTED', "
            "'COOLDOWN', 'PROBATIONARY_RECOVERY', 'HALTED')",
            name="chk_risk_state_enum"
        ),
        CheckConstraint("drawdown_tier BETWEEN 0 AND 3", name="chk_drawdown_tier"),
    )


class ActiveRiskTrigger(Base):
    """Discrete active circuit breaker triggers and audit log."""
    __tablename__ = "active_risk_triggers"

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
    trigger_type: Mapped[str] = mapped_column(
        String(60),
        nullable=False
    )
    severity: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )
    fault_domain: Mapped[str] = mapped_column(
        String(30),
        nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        index=True
    )
    is_administrative: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False
    )
    reason: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    cleared_by_admin: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_active_triggers_portfolio",
            ondelete="RESTRICT"
        ),
        CheckConstraint(
            "severity IN ('WARNING', 'RESTRICTION', 'HALT')",
            name="chk_trigger_severity"
        ),
        CheckConstraint(
            "fault_domain IN ('FEED_TRANSIENT', 'FEED_INTEGRITY', 'PORTFOLIO_LIMIT', 'ACCOUNTING_CORRUPTION', 'ADMIN_MANUAL')",
            name="chk_trigger_fault_domain"
        ),
    )


class DailyRiskSession(Base):
    """
    Phase 15.3: Persistent daily risk monitor anchored to a configurable UTC trading-day boundary.
    Guarantees daily loss limits, peak equity, and circuit-breaker latches survive restarts.
    """
    __tablename__ = "daily_risk_sessions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True,
    )
    account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    portfolio_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    trading_day_key: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    day_boundary_hour_utc: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    day_boundary_minute_utc: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    day_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    starting_equity: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), nullable=False)
    peak_equity: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), nullable=False)
    current_equity: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), default=0.0, nullable=False)
    unrealized_pnl: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), default=0.0, nullable=False)

    max_daily_realized_loss_fraction: Mapped[float] = mapped_column(
        Numeric(8, 6, asdecimal=False), default=0.0200, nullable=False
    )
    max_daily_drawdown_fraction: Mapped[float] = mapped_column(
        Numeric(8, 6, asdecimal=False), default=0.0300, nullable=False
    )

    circuit_breaker_tripped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    breached_limit_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    breach_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tripped_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_daily_risk_sessions_portfolio",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "account_id", "portfolio_id", "trading_day_key",
            name="uq_daily_risk_session_day",
        ),
    )


class PaperFlattenAudit(Base):
    """
    Phase 15.3: Persistent idempotent audit trail for atomic paper-only emergency flatten-all operations.
    Prevents duplicate processing and records exact simulated costs, timestamps, and closed positions.
    """
    __tablename__ = "paper_flatten_audits"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    portfolio_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    requested_by_user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(30), default="LOCAL_SIMULATION_ONLY", nullable=False
    )
    positions_closed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    orders_cancelled_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_closed_volume_lots: Mapped[float] = mapped_column(Numeric(14, 4, asdecimal=False), default=0.0, nullable=False)
    total_gross_pnl_usd: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), default=0.0, nullable=False)
    total_commission_usd: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), default=0.0, nullable=False)
    total_slippage_usd: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), default=0.0, nullable=False)
    total_net_pnl_usd: Mapped[float] = mapped_column(Numeric(18, 4, asdecimal=False), default=0.0, nullable=False)
    bid_quote: Mapped[float] = mapped_column(Numeric(18, 5, asdecimal=False), nullable=False)
    ask_quote: Mapped[float] = mapped_column(Numeric(18, 5, asdecimal=False), nullable=False)
    quote_source: Mapped[str] = mapped_column(String(60), nullable=False)
    closed_positions_detail: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    executed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "portfolio_id"],
            ["portfolios.account_id", "portfolios.id"],
            name="fk_paper_flatten_audit_portfolio",
            ondelete="RESTRICT",
        ),
    )
