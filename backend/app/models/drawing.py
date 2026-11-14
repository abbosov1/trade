import uuid
from typing import Any, Dict
from sqlalchemy import (
    ForeignKey,
    JSON,
    String,
    UniqueConstraint
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base, TimestampMixin


class UserDrawing(Base, TimestampMixin):
    """User technical analysis drawings (trendlines, fibonacci, support/resistance) persisted per symbol/TF."""
    __tablename__ = "user_drawings"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False)
    drawing_data: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Relationships
    user = relationship("User", back_populates="drawings")

    __table_args__ = (
        UniqueConstraint("user_id", "symbol", "timeframe", name="uq_drawings_user_sym_tf"),
    )

    def __repr__(self) -> str:
        return f"<UserDrawing user={self.user_id} symbol={self.symbol} tf={self.timeframe}>"
