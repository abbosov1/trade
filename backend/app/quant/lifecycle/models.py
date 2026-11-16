from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class LifecycleState(str, Enum):
    """Deterministic states for simulated signal lifecycle tracking."""
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    HIT_TP = "HIT_TP"
    HIT_SL = "HIT_SL"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ResolutionMethod(str, Enum):
    """Method used to resolve terminal lifecycle outcome."""
    EXACT_QUOTE = "EXACT_QUOTE"
    BAR_CONSERVATIVE_STOP_FIRST = "BAR_CONSERVATIVE_STOP_FIRST"
    VERTICAL_HORIZON_EXPIRY = "VERTICAL_HORIZON_EXPIRY"
    PRE_BLACKOUT_SWEEP = "PRE_BLACKOUT_SWEEP"
    ADMINISTRATIVE_CANCEL = "ADMINISTRATIVE_CANCEL"


class LifecycleEventResponse(BaseModel):
    """Schema for individual lifecycle event in transition history."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    lifecycle_id: str
    from_state: Optional[str]
    to_state: str
    event_type: str
    event_timestamp: datetime
    observation_timestamp: datetime
    price: Optional[float] = None
    reason: str
    actor: str
    created_at: datetime


class SignalLifecycleResponse(BaseModel):
    """Authoritative API response schema for a simulated signal lifecycle record."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    decision_id: str
    reservation_id: Optional[str] = None
    symbol: str
    direction: str  # "BUY", "SELL"
    state: str  # "PENDING", "ACTIVE", "HIT_TP", "HIT_SL", "EXPIRED", "CANCELLED"
    entry_reference_price: float
    activation_price: Optional[float] = None
    stop_loss_price: float
    take_profit_price: float
    cost_adjusted_rr: Optional[float] = None
    decision_timestamp: datetime
    activated_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    exit_price: Optional[float] = None
    terminal_reason: Optional[str] = None
    resolution_method: Optional[str] = None
    barrier_fingerprint: str
    decision_fingerprint: str
    lifecycle_version: str
    version: int = 1
    provenance: Dict[str, Any]
    created_at: datetime
    updated_at: datetime
    is_simulation: bool = True
