"""
Phase 15.4.4: Institutional Walk-Forward Validation and Data Leakage Prevention Package.
"""

from backend.app.quant.validation.schemas import (
    EmbargoConfig,
    EmbargoMode,
    FoldIntegrityManifest,
    LeakageFinding,
    LeakageSeverity,
    ObservationTimestampRecord,
    PreprocessorProvenance,
    PurgeConfig,
    SplitConfiguration,
    SplitMethod,
    ValidationPlanReport,
    ValidationPlanStatus,
)
from backend.app.quant.validation.leakage_detector import (
    STANDARD_METHODOLOGY_DISCLOSURES,
    detect_fold_boundary_leakage,
    detect_global_dataset_leakage,
)
from backend.app.quant.validation.splitter import (
    InstitutionalValidationEngine,
    generate_synthetic_timeline,
)

__all__ = [
    "EmbargoConfig",
    "EmbargoMode",
    "FoldIntegrityManifest",
    "InstitutionalValidationEngine",
    "LeakageFinding",
    "LeakageSeverity",
    "ObservationTimestampRecord",
    "PreprocessorProvenance",
    "PurgeConfig",
    "STANDARD_METHODOLOGY_DISCLOSURES",
    "SplitConfiguration",
    "SplitMethod",
    "ValidationPlanReport",
    "ValidationPlanStatus",
    "detect_fold_boundary_leakage",
    "detect_global_dataset_leakage",
    "generate_synthetic_timeline",
]
