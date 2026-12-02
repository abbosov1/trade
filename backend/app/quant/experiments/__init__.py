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
from backend.app.quant.experiments.dataset_catalog import (
    APPROVED_PHASE14_MANIFEST_PATHS,
    DatasetCatalogEntry,
    DatasetProvenanceValidationResult,
    ResearchDatasetCatalog,
    get_default_dataset_catalog,
)
from backend.app.quant.experiments.manager import (
    CANONICAL_COST_SCENARIO_IDS,
    ExperimentManagementService,
    ExperimentStatus,
    ExperimentValidationError,
    build_canonical_experiment_payload,
    compute_experiment_diff,
    list_approved_cost_models,
    resolve_cost_model_profile,
)
from backend.app.quant.experiments.workflow import (
    ResearchWorkflowService,
    statistical_report_to_result_payload,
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
    "APPROVED_PHASE14_MANIFEST_PATHS",
    "DatasetCatalogEntry",
    "DatasetProvenanceValidationResult",
    "ResearchDatasetCatalog",
    "get_default_dataset_catalog",
    "CANONICAL_COST_SCENARIO_IDS",
    "ExperimentManagementService",
    "ExperimentStatus",
    "ExperimentValidationError",
    "build_canonical_experiment_payload",
    "compute_experiment_diff",
    "list_approved_cost_models",
    "resolve_cost_model_profile",
    "ResearchWorkflowService",
    "statistical_report_to_result_payload",
]
