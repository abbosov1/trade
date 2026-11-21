"""
Schemas and Data Structures for XAU/USD Quantitative Experiment Governance.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class ExperimentEventType(str, Enum):
    """Lifecycle events recorded in the append-only experiment registry."""
    EXPERIMENT_STARTED = "EXPERIMENT_STARTED"
    INPUTS_BOUND = "INPUTS_BOUND"
    BACKTEST_FOLD_START = "BACKTEST_FOLD_START"
    EXPERIMENT_COMPLETED = "EXPERIMENT_COMPLETED"
    EXPERIMENT_FAILED = "EXPERIMENT_FAILED"
    EXPERIMENT_INTERRUPTED = "EXPERIMENT_INTERRUPTED"


class ExecutionStatus(str, Enum):
    """Designation distinguishing reproducible official runs from dirty-tree exploratory runs."""
    OFFICIAL_EXPERIMENT = "OFFICIAL_EXPERIMENT"
    UNOFFICIAL_EXPLORATORY = "UNOFFICIAL_EXPLORATORY"


@dataclass(frozen=True)
class SoftwareProvenance:
    """Cryptographic software and code provenance captured at runtime."""
    git_commit: Optional[str]
    git_branch: Optional[str]
    git_is_dirty: bool
    git_diff_hash: Optional[str]
    app_version: str = "1.0.0"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ModelConfiguration:
    """Model architecture and parameter configuration."""
    model_id: str
    model_family: str
    hyperparameters: Dict[str, Any]
    random_seed: int
    calibration_method: str
    probability_source: str
    feature_set_version: str
    feature_schema_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BacktestConfiguration:
    """Quantitative backtesting and execution timing contract configuration."""
    cost_scenario: str
    commission_per_ounce_usd: float
    slippage_per_ounce_usd: float
    confidence_threshold: float
    ev_threshold_usd: float
    max_spread_to_atr: float
    exclude_session_breaks: bool
    execution_mode: str
    simulation_mode: str
    initial_capital_usd: float
    timing_contract: Dict[str, Any]
    barrier_config: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DataProvenanceRecord:
    """Verified data source and split boundary provenance."""
    dataset_path: str
    dataset_manifest_hash: Optional[str]
    parquet_hash: Optional[str]
    quote_cache_digest: Optional[str]
    split_config_hash: Optional[str]
    train_date_range_utc: Optional[Tuple[str, str]]
    eval_date_range_utc: Optional[Tuple[str, str]]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExperimentRecord:
    """Authoritative representation of a single immutable experiment event row."""
    event_id: int
    experiment_id: str
    trial_index: int
    trial_family_id: str
    instrument: str
    event_type: str
    event_timestamp_utc: str
    execution_status: str
    git_commit: Optional[str]
    git_branch: Optional[str]
    git_is_dirty: bool
    git_diff_hash: Optional[str]
    config_hash: str
    model_id: str
    payload: Dict[str, Any]
    created_at_utc: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
