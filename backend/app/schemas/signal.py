from datetime import datetime
from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict, Field


class SignalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    symbol: str
    timeframe: str
    timestamp: datetime
    signal_type: str  # 'BUY', 'SELL', 'WAIT'
    reason: Optional[str] = None
    p_buy: float
    p_sell: float
    p_wait: float
    confidence: float
    entry_price: Optional[float] = None
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    sl_pips: Optional[float] = None
    tp_pips: Optional[float] = None
    rr_ratio: Optional[float] = None
    estimated_costs: Optional[float] = None
    expected_value: Optional[float] = None
    market_regime: str
    model_version: str
    status: str
    realized_pips: Optional[float] = None
    closed_at: Optional[datetime] = None
    metadata_json: Dict[str, Any] = Field(default_factory=dict)


class PredictionHUDResponse(BaseModel):
    symbol: str
    timeframe: str
    timestamp: datetime
    decision: str  # 'BUY', 'SELL', 'WAIT'
    reason: Optional[str] = None
    probabilities: Dict[str, float]  # {'buy': ..., 'sell': ..., 'wait': ...}
    confidence: float
    expected_value_pips: Optional[float] = None
    execution_plan: Optional[Dict[str, Any]] = None
    market_regime: str
    model_version: str
    calibration_method: str = "Platt_Scaling"
    is_actionable: bool = False
