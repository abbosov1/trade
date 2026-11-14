from typing import Optional
from pydantic import BaseModel, Field


class RiskSizingRequest(BaseModel):
    symbol: str = "EURUSD"
    entry_price: float = Field(..., gt=0)
    sl_price: float = Field(..., gt=0)
    side: str = Field("BUY", pattern="^(BUY|SELL)$")
    account_equity: Optional[float] = Field(None, gt=0)
    risk_pct: Optional[float] = Field(None, gt=0, le=0.05)  # Cap at 5% max


class RiskSizingResponse(BaseModel):
    symbol: str
    risk_budget_usd: float
    stop_distance_pips: float
    monetary_risk_per_lot_usd: float
    recommended_lots: float
    rounded_lots: float
    estimated_monetary_loss_at_sl: float
    required_margin_usd: float
    is_valid: bool
    rejection_reason: Optional[str] = None


class RiskStatusResponse(BaseModel):
    daily_drawdown_pct: float
    max_daily_drawdown_allowed_pct: float = 0.03
    weekly_drawdown_pct: float
    max_weekly_drawdown_allowed_pct: float = 0.06
    open_risk_pct: float
    max_open_risk_allowed_pct: float = 0.04
    consecutive_losses: int
    is_circuit_breaker_active: bool
    is_kill_switch_active: bool
