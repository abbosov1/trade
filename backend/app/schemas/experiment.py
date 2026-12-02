"""
Phase 15.4.3: Pydantic V2 Request and Response Schemas for Experiment Management API.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ExperimentCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    instrument: str = Field(default="XAUUSD", min_length=3, max_length=20)
    strategy_id: str = Field(..., min_length=2, max_length=100)
    strategy_version: str = Field(..., min_length=1, max_length=40)
    timeframe: str = Field(default="M5", min_length=2, max_length=10)
    dataset_id: str = Field(..., min_length=2, max_length=100)
    dataset_revision: int = Field(..., ge=1)
    dataset_sha256: str = Field(..., min_length=64, max_length=64)
    sample_start_utc: datetime
    sample_end_utc: datetime
    entry_config: Dict[str, Any] = Field(default_factory=dict)
    exit_config: Dict[str, Any] = Field(default_factory=dict)
    risk_config: Dict[str, Any] = Field(default_factory=dict)
    cost_model_id: str = Field(default="conservative_spot_gold", min_length=2, max_length=64)
    cost_model_version: Optional[str] = Field(default=None, max_length=40)
    stat_config: Optional[Dict[str, Any]] = None
    annualization_config: Optional[Dict[str, Any]] = None
    random_seed: Optional[int] = 42
    initial_status: str = Field(default="DRAFT")
    dataset_path_hint: Optional[str] = None
    change_reason: Optional[str] = Field(default=None, max_length=500)


class ExperimentUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    instrument: Optional[str] = Field(default=None, min_length=3, max_length=20)
    strategy_id: Optional[str] = Field(default=None, min_length=2, max_length=100)
    strategy_version: Optional[str] = Field(default=None, min_length=1, max_length=40)
    timeframe: Optional[str] = Field(default=None, min_length=2, max_length=10)
    dataset_id: Optional[str] = Field(default=None, min_length=2, max_length=100)
    dataset_revision: Optional[int] = Field(default=None, ge=1)
    dataset_sha256: Optional[str] = Field(default=None, min_length=64, max_length=64)
    sample_start_utc: Optional[datetime] = None
    sample_end_utc: Optional[datetime] = None
    entry_config: Optional[Dict[str, Any]] = None
    exit_config: Optional[Dict[str, Any]] = None
    risk_config: Optional[Dict[str, Any]] = None
    cost_model_id: Optional[str] = Field(default=None, min_length=2, max_length=64)
    cost_model_version: Optional[str] = Field(default=None, max_length=40)
    stat_config: Optional[Dict[str, Any]] = None
    annualization_config: Optional[Dict[str, Any]] = None
    random_seed: Optional[int] = None
    dataset_path_hint: Optional[str] = None
    change_reason: Optional[str] = Field(default=None, max_length=500)


class ExperimentCloneRequest(BaseModel):
    new_name: Optional[str] = Field(default=None, min_length=2, max_length=200)


class ExperimentTransitionRequest(BaseModel):
    target_status: str = Field(..., min_length=3, max_length=24)
    reason: Optional[str] = Field(default=None, max_length=500)
    execution_evidence: Optional[Dict[str, Any]] = None
    result_data: Optional[Dict[str, Any]] = None


class ExperimentArchiveRequest(BaseModel):
    reason: Optional[str] = Field(default="Archived by researcher", max_length=500)


class ExperimentCompareRequest(BaseModel):
    experiment_ids: List[str] = Field(..., min_length=2, max_length=10)


class ExperimentResultResponse(BaseModel):
    id: str
    experiment_id: str
    gross_pnl_usd: Optional[float]
    net_pnl_usd: Optional[float]
    expectancy_usd: Optional[float]
    profit_factor: Optional[float]
    profit_factor_status: Optional[str]
    win_rate: Optional[float]
    max_drawdown_usd: Optional[float]
    max_drawdown_pct: Optional[float]
    sharpe_ratio: Optional[float]
    sortino_ratio: Optional[float]
    calmar_ratio: Optional[float]
    confidence_intervals_json: Optional[Dict[str, Any]]
    effective_sample_size: Optional[float]
    trade_count: int
    total_transaction_costs_usd: Optional[float]
    financing_cost_completeness: str
    validation_status: str
    cost_model_fingerprint: str
    statistical_model_fingerprint: str
    execution_evidence_hash: str
    recorded_at_utc: datetime


class ExperimentRevisionResponse(BaseModel):
    id: str
    experiment_id: str
    revision_number: int
    action: str
    previous_status: Optional[str]
    new_status: str
    config_fingerprint: str
    configuration_snapshot: Dict[str, Any]
    diff_summary: Optional[Dict[str, Any]]
    change_reason: Optional[str]
    actor: str
    created_at_utc: datetime


class ExperimentResponse(BaseModel):
    id: str
    experiment_code: str
    name: str
    description: Optional[str]
    status: str
    instrument: str
    strategy_id: str
    strategy_version: str
    timeframe: str
    dataset_id: str
    dataset_revision: int
    dataset_sha256: str
    sample_start_utc: datetime
    sample_end_utc: datetime
    data_quality_status: str
    eligibility_status: str
    provenance_validation_status: str
    provenance_checks_json: Dict[str, Any]
    entry_config: Dict[str, Any]
    exit_config: Dict[str, Any]
    risk_config: Dict[str, Any]
    cost_model_id: str
    cost_model_version: str
    cost_model_fingerprint: str
    stat_config: Dict[str, Any]
    stat_config_fingerprint: str
    annualization_config: Dict[str, Any]
    random_seed: Optional[int]
    software_git_commit: Optional[str]
    software_git_branch: Optional[str]
    software_git_dirty: bool
    config_fingerprint: str
    current_revision: int
    parent_experiment_id: Optional[str]
    execution_evidence_json: Optional[Dict[str, Any]]
    is_locked: bool
    created_by: str
    updated_by: str
    created_at_utc: datetime
    updated_at_utc: datetime
    result: Optional[ExperimentResultResponse] = None
