"""
Institutional Machine Learning Subsystem for XAU/USD Gold Platform.
Phase 4 Step 3: Dataset Builder and Purged Walk-Forward Validation Engine.
"""

from backend.app.quant.ml.schemas import (
    FEATURE_ALLOWLIST,
    NUMERIC_FEATURES,
    CATEGORICAL_FEATURES,
    TARGET_SCHEMA,
    METADATA_SCHEMA,
    CLASS_ORDER_RAW,
    CLASS_NAMES,
    RAW_TO_CLASS_NAME,
    CLASS_NAME_TO_RAW,
    RAW_TO_INDEX,
    INDEX_TO_RAW,
    INDEX_TO_CLASS_NAME,
    PROBABILITY_COLUMNS,
    CALIBRATED_PROBABILITY_COLUMNS,
    compute_schema_hash,
    validate_feature_columns,
    validate_target_columns,
    validate_schema_separation,
)
from backend.app.quant.ml.dataset_builder import (
    DevelopmentDatasetBuilder,
    DatasetManifest,
)
from backend.app.quant.ml.walk_forward import (
    PurgedWalkForwardSplitter,
    WalkForwardFold,
    WalkForwardManifest,
)
from backend.app.quant.ml.model_trainer import (
    ModelConfig,
    APPROVED_MODEL_CONFIGS,
    ConvergenceStatus,
    FoldTrainingResult,
    WalkForwardModelTrainer,
    build_model_pipeline,
)
from backend.app.quant.ml.evaluator import (
    ClassMetrics,
    EvaluationMetrics,
    WalkForwardEvaluator,
    calculate_multiclass_brier_score,
    ReliabilityBin,
    ClassCalibrationDiagnostics,
    calculate_binary_brier_score,
    calculate_ovr_calibration_diagnostics,
)
from backend.app.quant.ml.calibrator import (
    FoldCalibrationReport,
    MulticlassTemperatureScaler,
    ChronologicalWalkForwardCalibrator,
    calculate_expected_calibration_error,
)

__all__ = [
    "FEATURE_ALLOWLIST",
    "NUMERIC_FEATURES",
    "CATEGORICAL_FEATURES",
    "TARGET_SCHEMA",
    "METADATA_SCHEMA",
    "CLASS_ORDER_RAW",
    "CLASS_NAMES",
    "RAW_TO_CLASS_NAME",
    "CLASS_NAME_TO_RAW",
    "RAW_TO_INDEX",
    "INDEX_TO_RAW",
    "INDEX_TO_CLASS_NAME",
    "PROBABILITY_COLUMNS",
    "CALIBRATED_PROBABILITY_COLUMNS",
    "compute_schema_hash",
    "validate_feature_columns",
    "validate_target_columns",
    "validate_schema_separation",
    "DevelopmentDatasetBuilder",
    "DatasetManifest",
    "PurgedWalkForwardSplitter",
    "WalkForwardFold",
    "WalkForwardManifest",
    "ModelConfig",
    "APPROVED_MODEL_CONFIGS",
    "ConvergenceStatus",
    "FoldTrainingResult",
    "WalkForwardModelTrainer",
    "build_model_pipeline",
    "ClassMetrics",
    "EvaluationMetrics",
    "WalkForwardEvaluator",
    "calculate_multiclass_brier_score",
    "ReliabilityBin",
    "ClassCalibrationDiagnostics",
    "calculate_binary_brier_score",
    "calculate_ovr_calibration_diagnostics",
    "FoldCalibrationReport",
    "MulticlassTemperatureScaler",
    "ChronologicalWalkForwardCalibrator",
    "calculate_expected_calibration_error",
]
