"""
Phase 15.4.3: Relational SQLAlchemy Models for Institutional Quantitative Experiment Management.

Models:
1. ResearchExperiment: Canonical experiment configuration, dataset provenance, cost/stat model bindings,
   reproducibility fingerprint, lifecycle state, and immutability lock.
2. ResearchExperimentRevision: Strictly append-only configuration revision and modification history.
3. ResearchExperimentResult: Standardized verified experiment results schema retaining cost and
   statistical model fingerprints (never fabricated).
"""

from datetime import datetime, timezone
import uuid
from typing import Optional
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base


class ResearchExperiment(Base):
    """Master record for an institutional quantitative research experiment."""
    __tablename__ = "research_experiments"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        index=True,
    )
    experiment_code: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Explicit Lifecycle State: DRAFT, READY, BLOCKED, COMPLETED, FAILED, ARCHIVED
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="DRAFT", index=True)

    # Primary Instrument & Strategy
    instrument: Mapped[str] = mapped_column(String(20), nullable=False, default="XAUUSD", index=True)
    strategy_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    strategy_version: Mapped[str] = mapped_column(String(40), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False, default="M5")

    # Dataset Provenance
    dataset_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    dataset_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    dataset_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sample_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sample_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    data_quality_status: Mapped[str] = mapped_column(String(64), nullable=False)
    eligibility_status: Mapped[str] = mapped_column(String(64), nullable=False)
    provenance_validation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    provenance_checks_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Strategy Entry / Exit / Risk Configuration
    entry_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    exit_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    risk_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Phase 15.4.1 Cost Model Integration
    cost_model_id: Mapped[str] = mapped_column(String(64), nullable=False)
    cost_model_version: Mapped[str] = mapped_column(String(40), nullable=False, default="15.4.1")
    cost_model_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    # Phase 15.4.2 Statistical Configuration Integration
    stat_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    stat_config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    annualization_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    random_seed: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Reproducibility & Software Provenance
    software_git_commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    software_git_branch: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    software_git_dirty: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    parent_experiment_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, index=True)

    # Verified Execution Evidence & Immutability Lock
    execution_evidence_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Ownership & Timestamps
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(100), nullable=False)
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

    revisions = relationship(
        "ResearchExperimentRevision",
        back_populates="experiment",
        order_by="ResearchExperimentRevision.revision_number.asc()",
    )
    result = relationship(
        "ResearchExperimentResult",
        back_populates="experiment",
        uselist=False,
    )


class ResearchExperimentRevision(Base):
    """Append-only configuration revision and audit history for ResearchExperiment."""
    __tablename__ = "research_experiment_revisions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    experiment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("research_experiments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_status: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    new_status: Mapped[str] = mapped_column(String(24), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    diff_summary: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    change_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        UniqueConstraint("experiment_id", "revision_number", name="uq_exp_revision_number"),
    )

    experiment = relationship("ResearchExperiment", back_populates="revisions")


class ResearchExperimentResult(Base):
    """
    Standardized future experiment-results schema.
    Populated strictly from verified execution evidence (never manufactured).
    """
    __tablename__ = "research_experiment_results"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    experiment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("research_experiments.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        index=True,
    )
    gross_pnl_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    net_pnl_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    expectancy_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    profit_factor: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    profit_factor_status: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    win_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    max_drawdown_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    max_drawdown_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sharpe_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sortino_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    calmar_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    confidence_intervals_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    effective_sample_size: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    trade_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_transaction_costs_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    financing_cost_completeness: Mapped[str] = mapped_column(String(40), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(40), nullable=False)
    cost_model_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    statistical_model_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    execution_evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    experiment = relationship("ResearchExperiment", back_populates="result")
