"""
Phase 16.0: Pydantic V2 Schemas for XAU/USD ML Research Infrastructure API.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class FeatureAuditSyntheticRequest(BaseModel):
    num_bars: int = Field(default=60, ge=30, le=500)
    feature_columns: List[str] = Field(
        default_factory=lambda: ["log_ret_1", "atr_14", "rsi_14", "ema_9"]
    )
    inject_non_causal_lookahead: bool = False


class LabelConfigPayload(BaseModel):
    label_id: str = Field(default="xauusd_tb_m5_v1", min_length=2, max_length=80)
    label_type: str = Field(default="TRIPLE_BARRIER")
    version: str = Field(default="1.0.0", min_length=1, max_length=40)
    horizon_bars: int = Field(default=16, ge=1, le=500)
    bar_duration_seconds: float = Field(default=300.0, gt=0.0)
    entry_latency_ms: int = Field(default=100, ge=0)
    positive_threshold_bps: float = Field(default=10.0)
    neutral_band_bps: float = Field(default=5.0, ge=0.0)
    tp_atr_multiplier: float = Field(default=2.2, gt=0.0)
    sl_atr_multiplier: float = Field(default=1.2, gt=0.0)
    cost_scenario_id: str = Field(default="conservative_spot_gold")


class PreprocessingConfigPayload(BaseModel):
    config_id: str = Field(default="xauusd_fold_aware_default")
    version: str = Field(default="1.0.0")
    numeric_imputer: str = Field(default="MEDIAN")
    categorical_imputer: str = Field(default="MOST_FREQUENT")
    scaler: str = Field(default="STANDARD")
    feature_selection: str = Field(default="VARIANCE_THRESHOLD")
    variance_threshold: float = Field(default=1e-8, ge=0.0)


class EvaluationConfigPayload(BaseModel):
    eval_config_id: str = Field(default="xauusd_standard_eval")
    version: str = Field(default="1.0.0")
    calibration_bins: int = Field(default=10, ge=2, le=50)
    cost_model_id: str = Field(default="conservative_spot_gold")
    compute_feature_importance: bool = True
    importance_permutations: int = Field(default=10, ge=1, le=100)


class MLModelSpecCreateRequest(BaseModel):
    experiment_id: str
    validation_plan_id: Optional[str] = None
    model_id: str = Field(..., min_length=2, max_length=80)
    algorithm: str = Field(default="multinomial_logistic_regression")
    model_version: str = Field(default="1.0.0", min_length=1, max_length=40)
    feature_columns: List[str] = Field(..., min_length=1)
    label_config: LabelConfigPayload = Field(default_factory=LabelConfigPayload)
    preprocessing_config: PreprocessingConfigPayload = Field(default_factory=PreprocessingConfigPayload)
    training_hyperparameters: Optional[Dict[str, Any]] = None
    evaluation_config: Optional[EvaluationConfigPayload] = None
    random_seed: Optional[int] = 42


class MLModelSpecResponse(BaseModel):
    id: str
    model_id: str
    algorithm: str
    model_version: str
    experiment_id: str
    validation_plan_id: Optional[str]
    dataset_id: str
    dataset_revision: int
    dataset_sha256: str
    feature_columns_json: List[str]
    feature_set_fingerprint: str
    label_config_json: Dict[str, Any]
    label_config_fingerprint: str
    preprocessing_config_json: Dict[str, Any]
    preprocessing_fingerprint: str
    training_config_json: Dict[str, Any]
    evaluation_config_json: Dict[str, Any]
    cost_model_fingerprint: str
    stat_config_fingerprint: str
    validation_config_fingerprint: Optional[str]
    software_version: str
    software_git_commit: Optional[str]
    random_seed: int
    spec_fingerprint: str
    artifact_status: str
    is_trained: bool
    artifact_checksum_sha256: Optional[str]
    artifact_uri: Optional[str]
    created_by: str
    created_at_utc: datetime
    updated_at_utc: datetime
