"""
Phase 16.0: Relational SQLAlchemy Model for Versioned ML Model Specifications.

Strictly distinguishes versioned ML Research Configurations (CONFIG_ONLY_UNTRAINED,
is_trained=False) from trained deployment artifacts (Phase 7 ModelRegistry).
Binds every model specification to Phase 15.4.3 ResearchExperiment, Phase 15.4.4
ValidationPlan, Phase 15.4.1 Cost Model fingerprint, and Phase 15.4.2 Stat fingerprint.
"""

from datetime import datetime, timezone
import uuid
from typing import Optional
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.db.base import Base


class MLModelSpecification(Base):
    """Persistent versioned ML model configuration (untrained until verified run completes)."""
    __tablename__ = "ml_model_specifications"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True,
    )
    model_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    algorithm: Mapped[str] = mapped_column(String(80), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)

    # Experiment & Validation Bindings (Phase 15.4.3 / 15.4.4)
    experiment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("research_experiments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    validation_plan_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("experiment_validation_plans.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # Dataset Provenance
    dataset_id: Mapped[str] = mapped_column(String(100), nullable=False)
    dataset_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    dataset_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    # Feature, Label, Preprocessing & Training Configurations
    feature_columns_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    feature_set_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    label_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    label_config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    preprocessing_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    preprocessing_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    training_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    evaluation_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Cross-Engine Provenance & Fingerprints (15.4.1 / 15.4.2 / Git / Seed)
    cost_model_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    stat_config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    validation_config_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    software_version: Mapped[str] = mapped_column(String(40), nullable=False, default="16.0.0")
    software_git_commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    spec_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Strict Untrained vs Trained Status Separation
    artifact_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="CONFIG_ONLY_UNTRAINED",
        index=True,
    )
    is_trained: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    artifact_checksum_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    artifact_uri: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
