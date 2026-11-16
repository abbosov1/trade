"""
Phase 5 Milestone 4: Account and Portfolio Relational Models.
Provides multi-tenant account records and portfolio-scoped allocation hierarchies.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base, TimestampMixin, utc_now


class Account(Base, TimestampMixin):
    """Master account entity defining legal identity and deposit currency."""
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    account_number: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        nullable=False,
        index=True
    )
    currency: Mapped[str] = mapped_column(
        String(10),
        default="USD",
        nullable=False
    )
    environment: Mapped[str] = mapped_column(
        String(20),
        default="paper",
        nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="ACTIVE",
        nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "environment IN ('paper', 'backtest', 'live')",
            name="chk_account_environment"
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'SUSPENDED', 'DEACTIVATED', 'CLOSED')",
            name="chk_account_status"
        ),
    )

    # Relationships
    portfolios: Mapped[List["Portfolio"]] = relationship(
        "Portfolio",
        back_populates="account",
        cascade="none",
        passive_deletes=True
    )


class Portfolio(Base, TimestampMixin):
    """Portfolio entity scoping risk allocation, heat limits, and underlying exposures."""
    __tablename__ = "portfolios"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False
    )
    description: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True
    )
    max_heat_fraction: Mapped[float] = mapped_column(
        Numeric(8, 6, asdecimal=False),
        default=0.040000,
        nullable=False
    )
    max_gross_exposure_units: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        default=500.0000,
        nullable=False
    )
    max_net_exposure_units: Mapped[float] = mapped_column(
        Numeric(18, 4, asdecimal=False),
        default=300.0000,
        nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="ACTIVE",
        nullable=False
    )

    __table_args__ = (
        UniqueConstraint("account_id", "id", name="uq_portfolio_account"),
        CheckConstraint(
            "status IN ('ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="chk_portfolio_status"
        ),
    )

    # Relationships
    account: Mapped["Account"] = relationship(
        "Account",
        back_populates="portfolios"
    )
