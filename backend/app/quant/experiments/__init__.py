"""
XAU/USD Quantitative Experiment Governance and Reproducibility Package.

Provides local, append-only SQLite experiment tracking, cryptographic configuration
hashing, software provenance auditing, and fail-closed trial recording.
"""

from backend.app.quant.experiments.schemas import (
    ExperimentEventType,
    ExecutionStatus,
    SoftwareProvenance,
    ExperimentRecord,
)
from backend.app.quant.experiments.provenance import (
    DEFAULT_APPROVED_M5_ROOT_NAME,
    DatasetSecurityError,
    get_approved_research_data_root,
    validate_and_resolve_dataset_path,
    load_verified_dataset_bytes,
    get_software_provenance,
    compute_canonical_config_hash,
    sanitize_json_payload,
)
from backend.app.quant.experiments.registry import (
    BASELINE_DECLARATION,
    DEFAULT_EXPERIMENT_DIR,
    DEFAULT_EXPERIMENT_DB_PATH,
    ExperimentRegistry,
    ExperimentRegistryError,
    ExperimentImmutabilityViolationError,
)

__all__ = [
    "BASELINE_DECLARATION",
    "DEFAULT_EXPERIMENT_DIR",
    "DEFAULT_EXPERIMENT_DB_PATH",
    "ExperimentRegistry",
    "ExperimentRegistryError",
    "ExperimentImmutabilityViolationError",
    "ExperimentEventType",
    "ExecutionStatus",
    "SoftwareProvenance",
    "ExperimentRecord",
    "get_software_provenance",
    "compute_canonical_config_hash",
    "sanitize_json_payload",
    "DEFAULT_APPROVED_M5_ROOT_NAME",
    "DatasetSecurityError",
    "get_approved_research_data_root",
    "validate_and_resolve_dataset_path",
    "load_verified_dataset_bytes",
]
