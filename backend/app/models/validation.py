"""
Phase 15.4.4: Relational SQLAlchemy Model for Experiment Validation Plans.

Binds chronological walk-forward split, purge, embargo, and leakage audit configurations
to Phase 15.4.3 ResearchExperiment records.
"""

from datetime import datetime, timezone
import uuid
from typing import Optional
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.db.base import Base


class ExperimentValidationPlan(Base):
    """Persistent walk-forward validation configuration and structural fold integrity report."""
    __tablename__ = "experiment_validation_plans"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True,
    )
    experiment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("research_experiments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    dataset_id: Mapped[str] = mapped_column(String(100), nullable=False)
    dataset_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    dataset_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    # Split & Window Configuration
    split_method: Mapped[str] = mapped_column(String(32), nullable=False)
    train_window_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    validation_window_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    test_window_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    step_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    train_val_gap_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    val_test_gap_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Purging & Embargo Configuration
    purge_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    embargo_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    embargo_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    # Reproducibility & Provenance
    random_seed: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    software_version: Mapped[str] = mapped_column(String(40), nullable=False, default="15.4.4")
    software_git_commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Governance Status: READY, BLOCKED, COMPLETED, FAILED
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="READY", index=True)
    is_leak_free: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    total_folds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Structural Audit Payloads (NO fabricated backtest metrics)
    folds_summary_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    leakage_findings_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    methodology_disclosures_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    execution_evidence_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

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
