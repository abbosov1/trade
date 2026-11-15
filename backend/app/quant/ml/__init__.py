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

__all__ = [
    "FEATURE_ALLOWLIST",
    "NUMERIC_FEATURES",
    "CATEGORICAL_FEATURES",
    "TARGET_SCHEMA",
    "METADATA_SCHEMA",
    "compute_schema_hash",
    "validate_feature_columns",
    "validate_target_columns",
    "validate_schema_separation",
    "DevelopmentDatasetBuilder",
    "DatasetManifest",
    "PurgedWalkForwardSplitter",
    "WalkForwardFold",
    "WalkForwardManifest",
]
