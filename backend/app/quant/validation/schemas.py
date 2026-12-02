"""
Phase 15.4.4: Schemas, Contracts, and Fingerprinting for Institutional Walk-Forward Validation
and Data Leakage Prevention.

Enforces:
- Prohibition of random shuffling for time-series validation.
- Explicit timestamp contracts (feature observation, label start, label end, information availability).
- Explicit purge and embargo configurations with deterministic SHA-256 fingerprints.
- Explicit BLOCKED vs READY/VALID status semantics on leakage findings.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from backend.app.quant.experiments.provenance import (
    compute_canonical_config_hash,
    sanitize_json_payload,
)


class SplitMethod(str, Enum):
    """Supported chronological time-series split methodologies."""
    EXPANDING_WINDOW = "EXPANDING_WINDOW"
    ROLLING_WINDOW = "ROLLING_WINDOW"
    FIXED_DURATION = "FIXED_DURATION"


class EmbargoMode(str, Enum):
    """Supported post-partition embargo strategies."""
    TIME_BASED = "TIME_BASED"
    OBSERVATION_BASED = "OBSERVATION_BASED"
    LABEL_HORIZON_AWARE = "LABEL_HORIZON_AWARE"


class LeakageSeverity(str, Enum):
    """Severity taxonomy for structural leakage checks."""
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    WARNING = "WARNING"


class ValidationPlanStatus(str, Enum):
    """Lifecycle states for validation plans bound to Phase 15.4.3 experiments."""
    DRAFT = "DRAFT"
    READY = "READY"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class ObservationTimestampRecord:
    """
    Canonical causal timestamp bundle for a single time-series observation.
    All timestamps must be timezone-aware UTC (or explicitly flagged if missing/naive).
    """
    index: int
    observation_timestamp_utc: Optional[datetime]
    label_start_timestamp_utc: Optional[datetime]
    label_end_timestamp_utc: Optional[datetime]
    information_available_utc: Optional[datetime]


@dataclass(frozen=True)
class PreprocessorProvenance:
    """
    Provenance record describing how feature preprocessing / scaling was fitted.
    Used to detect out-of-training normalization and fit leakage.
    """
    fitted_on_partition: str = "TRAIN_ONLY"  # e.g. "TRAIN_ONLY", "FULL_DATASET", "VALIDATION", "TEST"
    fit_start_utc: Optional[datetime] = None
    fit_end_utc: Optional[datetime] = None
    scaler_name: str = "StandardScaler"
    is_causal_rolling: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            "fitted_on_partition": self.fitted_on_partition,
            "fit_start_utc": self.fit_start_utc.isoformat() if self.fit_start_utc else None,
            "fit_end_utc": self.fit_end_utc.isoformat() if self.fit_end_utc else None,
            "scaler_name": self.scaler_name,
            "is_causal_rolling": self.is_causal_rolling,
        })


@dataclass(frozen=True)
class PurgeConfig:
    """Label-interval-aware purging configuration."""
    enabled: bool = True
    purge_on_label_overlap: bool = True
    purge_on_info_availability: bool = True
    safety_margin_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.safety_margin_seconds < 0:
            raise ValueError(f"safety_margin_seconds must be non-negative, got {self.safety_margin_seconds}")

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            "enabled": self.enabled,
            "purge_on_label_overlap": self.purge_on_label_overlap,
            "purge_on_info_availability": self.purge_on_info_availability,
            "safety_margin_seconds": float(self.safety_margin_seconds),
        })

    def compute_fingerprint(self) -> str:
        return compute_canonical_config_hash(self.to_dict())


@dataclass(frozen=True)
class EmbargoConfig:
    """
    Post-partition embargo configuration preventing serial-correlation leakage
    after validation and/or test partition boundaries.
    """
    mode: EmbargoMode = EmbargoMode.TIME_BASED
    embargo_duration_seconds: float = 4800.0
    embargo_observations: Optional[int] = None
    label_horizon_multiplier: float = 1.0
    justification: str = "Time-based buffer mitigating serial correlation and volatility clustering across partition boundaries."

    def __post_init__(self) -> None:
        if self.embargo_duration_seconds < 0:
            raise ValueError(f"embargo_duration_seconds cannot be negative: {self.embargo_duration_seconds}")
        if self.label_horizon_multiplier < 0:
            raise ValueError(f"label_horizon_multiplier cannot be negative: {self.label_horizon_multiplier}")
        if self.mode == EmbargoMode.OBSERVATION_BASED:
            if self.embargo_observations is None or self.embargo_observations < 0:
                raise ValueError("OBSERVATION_BASED embargo requires non-negative embargo_observations count.")
            if not self.justification or len(self.justification.strip()) < 10:
                raise ValueError("OBSERVATION_BASED embargo requires explicit methodological justification.")

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            "mode": self.mode.value,
            "embargo_duration_seconds": float(self.embargo_duration_seconds),
            "embargo_observations": self.embargo_observations,
            "label_horizon_multiplier": float(self.label_horizon_multiplier),
            "justification": self.justification,
        })

    def compute_fingerprint(self) -> str:
        return compute_canonical_config_hash(self.to_dict())


@dataclass(frozen=True)
class SplitConfiguration:
    """
    Complete chronological split specification.
    Strictly prohibits random shuffling (shuffle=True fails closed).
    """
    split_method: SplitMethod
    train_window_seconds: float
    validation_window_seconds: float
    test_window_seconds: float = 0.0
    step_seconds: Optional[float] = None
    train_val_gap_seconds: float = 0.0
    val_test_gap_seconds: float = 0.0
    max_folds: Optional[int] = None
    shuffle: bool = False
    purge_config: PurgeConfig = field(default_factory=PurgeConfig)
    embargo_config: EmbargoConfig = field(default_factory=EmbargoConfig)
    random_seed: Optional[int] = None

    def __post_init__(self) -> None:
        if self.shuffle:
            raise ValueError(
                "CHRONOLOGICAL_VIOLATION: Random shuffling (shuffle=True) is strictly prohibited for time-series validation."
            )
        if self.train_window_seconds <= 0:
            raise ValueError(f"train_window_seconds must be strictly positive, got {self.train_window_seconds}")
        if self.validation_window_seconds <= 0:
            raise ValueError(f"validation_window_seconds must be strictly positive, got {self.validation_window_seconds}")
        if self.test_window_seconds < 0:
            raise ValueError(f"test_window_seconds cannot be negative, got {self.test_window_seconds}")
        if self.train_val_gap_seconds < 0 or self.val_test_gap_seconds < 0:
            raise ValueError("Partition gaps cannot be negative.")
        if self.step_seconds is not None and self.step_seconds <= 0:
            raise ValueError(f"step_seconds must be strictly positive when specified, got {self.step_seconds}")
        if self.max_folds is not None and self.max_folds < 1:
            raise ValueError(f"max_folds must be >= 1, got {self.max_folds}")

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            "split_method": self.split_method.value,
            "shuffle": False,
            "train_window_seconds": float(self.train_window_seconds),
            "validation_window_seconds": float(self.validation_window_seconds),
            "test_window_seconds": float(self.test_window_seconds),
            "step_seconds": float(self.step_seconds) if self.step_seconds is not None else None,
            "train_val_gap_seconds": float(self.train_val_gap_seconds),
            "val_test_gap_seconds": float(self.val_test_gap_seconds),
            "max_folds": self.max_folds,
            "purge_config": self.purge_config.to_dict(),
            "embargo_config": self.embargo_config.to_dict(),
            "random_seed": self.random_seed,
        })

    def compute_fingerprint(self) -> str:
        return compute_canonical_config_hash(self.to_dict())


@dataclass
class LeakageFinding:
    """Individual structural or temporal leakage audit finding."""
    check_code: str
    severity: LeakageSeverity
    message: str
    affected_count: int
    affected_indices: List[int] = field(default_factory=list)
    fold_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            "check_code": self.check_code,
            "severity": self.severity.value,
            "message": self.message,
            "affected_count": self.affected_count,
            "affected_indices": self.affected_indices[:50],  # cap serialized index preview
            "fold_id": self.fold_id,
        })


@dataclass
class FoldIntegrityManifest:
    """Complete chronological boundary, observation counts, purge/embargo stats, and leakage report for one fold."""
    fold_id: str
    fold_index: int
    split_method: str
    train_interval_utc: Tuple[str, str]
    validation_interval_utc: Tuple[str, str]
    test_interval_utc: Optional[Tuple[str, str]]
    raw_train_count: int
    train_count: int
    validation_count: int
    test_count: int
    purged_count: int
    embargoed_count: int
    label_overlap_count: int
    purged_interval_utc: Optional[Tuple[str, str]]
    embargoed_interval_utc: Optional[Tuple[str, str]]
    leakage_findings: List[LeakageFinding]
    is_leak_free: bool
    status: str  # "VALID" or "BLOCKED"
    dataset_fingerprint: str
    split_config_fingerprint: str
    train_indices: List[int] = field(default_factory=list)
    validation_indices: List[int] = field(default_factory=list)
    test_indices: List[int] = field(default_factory=list)
    purged_indices: List[int] = field(default_factory=list)
    embargoed_indices: List[int] = field(default_factory=list)

    def to_summary_dict(self) -> Dict[str, Any]:
        """Serializable summary without bulky raw index arrays."""
        return sanitize_json_payload({
            "fold_id": self.fold_id,
            "fold_index": self.fold_index,
            "split_method": self.split_method,
            "train_interval_utc": list(self.train_interval_utc),
            "validation_interval_utc": list(self.validation_interval_utc),
            "test_interval_utc": list(self.test_interval_utc) if self.test_interval_utc else None,
            "raw_train_count": self.raw_train_count,
            "train_count": self.train_count,
            "validation_count": self.validation_count,
            "test_count": self.test_count,
            "purged_count": self.purged_count,
            "embargoed_count": self.embargoed_count,
            "label_overlap_count": self.label_overlap_count,
            "purged_interval_utc": list(self.purged_interval_utc) if self.purged_interval_utc else None,
            "embargoed_interval_utc": list(self.embargoed_interval_utc) if self.embargoed_interval_utc else None,
            "leakage_findings": [f.to_dict() for f in self.leakage_findings],
            "is_leak_free": self.is_leak_free,
            "status": self.status,
            "dataset_fingerprint": self.dataset_fingerprint,
            "split_config_fingerprint": self.split_config_fingerprint,
        })


@dataclass
class ValidationPlanReport:
    """Master output of generating and auditing a chronological walk-forward validation plan."""
    validation_id: str
    experiment_id: Optional[str]
    dataset_id: str
    dataset_revision: int
    dataset_sha256: str
    split_config: SplitConfiguration
    split_config_fingerprint: str
    embargo_fingerprint: str
    software_version: str
    software_git_commit: Optional[str]
    overall_status: str  # "READY" or "BLOCKED"
    is_leak_free: bool
    total_observations: int
    folds: List[FoldIntegrityManifest]
    global_leakage_findings: List[LeakageFinding]
    methodology_disclosures: List[str]
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            "validation_id": self.validation_id,
            "experiment_id": self.experiment_id,
            "dataset_id": self.dataset_id,
            "dataset_revision": self.dataset_revision,
            "dataset_sha256": self.dataset_sha256,
            "split_config": self.split_config.to_dict(),
            "split_config_fingerprint": self.split_config_fingerprint,
            "embargo_fingerprint": self.embargo_fingerprint,
            "software_version": self.software_version,
            "software_git_commit": self.software_git_commit,
            "overall_status": self.overall_status,
            "is_leak_free": self.is_leak_free,
            "total_observations": self.total_observations,
            "folds": [f.to_summary_dict() for f in self.folds],
            "global_leakage_findings": [g.to_dict() for g in self.global_leakage_findings],
            "methodology_disclosures": self.methodology_disclosures,
            "created_at_utc": self.created_at_utc,
        })
