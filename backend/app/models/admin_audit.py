import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy import (
    DateTime,
    ForeignKey,
    JSON,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AdminAuditLog(Base):
    """
    Append-only immutable administrative action audit log.
    Records all safety-critical operations including killswitch toggles,
    risk policy modifications, and model registry changes.
    """
    __tablename__ = "admin_audit_logs"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    user_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )
    actor_email: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True
    )  # KILLSWITCH_HALT, KILLSWITCH_CLEAR, RISK_POLICY_UPDATE, MODEL_STATUS_CHANGE
    target_resource: Mapped[str] = mapped_column(String(100), nullable=False)
    before_state: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    after_state: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    ip_address: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    def __repr__(self) -> str:
        return f"<AdminAuditLog id={self.id} actor={self.actor_email} action={self.action}>"


class RiskPolicyVersionRecord(Base):
    """
    Immutable versioned record of risk policy configurations.
    Tracks allowable administrative modifications with cryptographic fingerprint.
    """
    __tablename__ = "risk_policy_versions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    version: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    configuration_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    change_reason: Mapped[str] = mapped_column(String(500), nullable=False)
    approved_by_admin: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    def __repr__(self) -> str:
        return f"<RiskPolicyVersionRecord version={self.version} fp={self.configuration_fingerprint}>"
