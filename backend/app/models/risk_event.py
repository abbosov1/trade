import uuid
from typing import Any, Dict, Optional
from sqlalchemy import (
    ForeignKey,
    JSON,
    String
)
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.db.base import Base, TimestampMixin


class RiskEvent(Base, TimestampMixin):
    """Audit log of risk limit violations, circuit breaker events, and emergency actions."""
    __tablename__ = "risk_events"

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
    event_type: Mapped[str] = mapped_column(
        String(50),
        index=True,
        nullable=False
    )  # 'DRAWDOWN_BREACH', 'EXCESSIVE_SPREAD', 'MARGIN_CALL', 'KILL_SWITCH', 'MAX_RISK_EXCEEDED'
    severity: Mapped[str] = mapped_column(
        String(20),
        default="WARNING",
        nullable=False
    )  # 'INFO', 'WARNING', 'CRITICAL'
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    snapshot_data: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    def __repr__(self) -> str:
        return f"<RiskEvent {self.event_type} severity={self.severity}>"
