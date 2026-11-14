import uuid
from typing import Optional
from sqlalchemy import Boolean, Float, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base, TimestampMixin


class User(Base, TimestampMixin):
    """Platform user model with role-based access and risk preferences."""
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False
    )
    hashed_password: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )
    role: Mapped[str] = mapped_column(
        String(50),
        default="trader",
        nullable=False
    )  # 'admin', 'trader', 'readonly'
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False
    )
    default_balance: Mapped[float] = mapped_column(
        Float,
        default=10000.0,
        nullable=False
    )
    default_risk_pct: Mapped[float] = mapped_column(
        Float,
        default=0.01,  # 1% standard institutional risk
        nullable=False
    )

    # Relationships
    trades = relationship("Trade", back_populates="user", cascade="all, delete-orphan")
    drawings = relationship("UserDrawing", back_populates="user", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<User email={self.email} role={self.role}>"
