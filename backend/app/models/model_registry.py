import uuid
from datetime import datetime
from typing import Any, Dict, Optional
from sqlalchemy import (
    Boolean,
    DateTime,
    JSON,
    String
)
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.db.base import Base, TimestampMixin


class ModelRegistry(Base, TimestampMixin):
    """Institutional Machine Learning Model Lifecycle and Champion/Challenger Registry."""
    __tablename__ = "model_registry"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True
    )
    model_version: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    model_type: Mapped[str] = mapped_column(String(50), nullable=False)  # 'LightGBM_Classifier', 'Logistic_Baseline'
    dataset_version: Mapped[str] = mapped_column(String(50), nullable=False)
    feature_version: Mapped[str] = mapped_column(String(50), nullable=False)
    hyperparameters: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    validation_metrics: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    artifact_path: Mapped[str] = mapped_column(String(500), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_champion: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(30),
        default="CANDIDATE",
        nullable=False
    )  # 'CANDIDATE', 'APPROVED', 'REJECTED', 'DEPRECATED'
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deployed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<ModelRegistry version={self.model_version} type={self.model_type} champion={self.is_champion}>"
