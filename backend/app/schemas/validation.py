"""
Phase 15.4.4: Pydantic V2 Schemas for Walk-Forward Validation & Leakage Prevention API.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class PurgeConfigPayload(BaseModel):
    enabled: bool = True
    purge_on_label_overlap: bool = True
    purge_on_info_availability: bool = True
    safety_margin_seconds: float = Field(default=0.0, ge=0.0)


class EmbargoConfigPayload(BaseModel):
    mode: str = Field(default="TIME_BASED")  # TIME_BASED, OBSERVATION_BASED, LABEL_HORIZON_AWARE
    embargo_duration_seconds: float = Field(default=4800.0, ge=0.0)
    embargo_observations: Optional[int] = Field(default=None, ge=0)
    label_horizon_multiplier: float = Field(default=1.0, ge=0.0)
    justification: str = Field(
        default="Time-based buffer mitigating serial correlation and volatility clustering across partition boundaries."
    )


class ValidationPlanPreviewRequest(BaseModel):
    """
    Request payload for generating a strictly synthetic structural fold & leakage preview.
    Does NOT access any protected dataset or execute any backtest/training.
    """
    dataset_id: str = Field(default="synthetic_preview_timeline")
    dataset_revision: int = Field(default=1, ge=1)
    dataset_sha256: str = Field(default="0" * 64)
    sample_start_utc: datetime
    sample_end_utc: datetime
    observation_step_seconds: float = Field(default=300.0, gt=0.0)
    label_horizon_seconds: float = Field(default=4800.0, ge=0.0)
    split_method: str = Field(default="EXPANDING_WINDOW")
    train_window_seconds: float = Field(..., gt=0.0)
    validation_window_seconds: float = Field(..., gt=0.0)
    test_window_seconds: float = Field(default=0.0, ge=0.0)
    step_seconds: Optional[float] = Field(default=None, gt=0.0)
    train_val_gap_seconds: float = Field(default=0.0, ge=0.0)
    val_test_gap_seconds: float = Field(default=0.0, ge=0.0)
    max_folds: Optional[int] = Field(default=12, ge=1, le=50)
    shuffle: bool = False
    purge_config: PurgeConfigPayload = Field(default_factory=PurgeConfigPayload)
    embargo_config: EmbargoConfigPayload = Field(default_factory=EmbargoConfigPayload)
    random_seed: Optional[int] = 42
    preprocessor_scope: str = Field(default="TRAIN_ONLY")
    feature_columns: Optional[List[str]] = None


class ValidationPlanCreateRequest(BaseModel):
    experiment_id: str
    split_method: str = Field(default="EXPANDING_WINDOW")
    train_window_seconds: float = Field(..., gt=0.0)
    validation_window_seconds: float = Field(..., gt=0.0)
    test_window_seconds: float = Field(default=0.0, ge=0.0)
    step_seconds: Optional[float] = Field(default=None, gt=0.0)
    train_val_gap_seconds: float = Field(default=0.0, ge=0.0)
    val_test_gap_seconds: float = Field(default=0.0, ge=0.0)
    max_folds: Optional[int] = Field(default=12, ge=1, le=50)
    shuffle: bool = False
    observation_step_seconds: float = Field(default=300.0, gt=0.0)
    label_horizon_seconds: float = Field(default=4800.0, ge=0.0)
    purge_config: PurgeConfigPayload = Field(default_factory=PurgeConfigPayload)
    embargo_config: EmbargoConfigPayload = Field(default_factory=EmbargoConfigPayload)
    random_seed: Optional[int] = 42
    preprocessor_scope: str = Field(default="TRAIN_ONLY")
    feature_columns: Optional[List[str]] = None


class ValidationPlanCompleteRequest(BaseModel):
    execution_evidence: Dict[str, Any]
    notes: Optional[str] = None


class ValidationPlanResponse(BaseModel):
    id: str
    experiment_id: str
    dataset_id: str
    dataset_revision: int
    dataset_sha256: str
    split_method: str
    train_window_seconds: float
    validation_window_seconds: float
    test_window_seconds: float
    step_seconds: Optional[float]
    train_val_gap_seconds: float
    val_test_gap_seconds: float
    purge_config_json: Dict[str, Any]
    embargo_config_json: Dict[str, Any]
    embargo_fingerprint: str
    random_seed: Optional[int]
    software_version: str
    software_git_commit: Optional[str]
    config_fingerprint: str
    status: str
    is_leak_free: bool
    total_folds: int
    folds_summary_json: List[Dict[str, Any]]
    leakage_findings_json: List[Dict[str, Any]]
    methodology_disclosures_json: List[str]
    execution_evidence_json: Optional[Dict[str, Any]]
    created_by: str
    created_at_utc: datetime
    updated_at_utc: datetime
