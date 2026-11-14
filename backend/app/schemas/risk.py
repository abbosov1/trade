from typing import Optional
from pydantic import BaseModel, Field


class RiskSizingRequest(BaseModel):
    symbol: str = "XAUUSD"
    entry_price: float = Field(..., gt=0, description="Entry price in USD per troy ounce")
    sl_price: float = Field(..., gt=0, description="Stop loss price in USD per troy ounce")
    side: str = Field("BUY", pattern="^(BUY|SELL)$")
    account_equity: Optional[float] = Field(None, gt=0)
    risk_pct: Optional[float] = Field(None, gt=0, le=0.05)  # Cap at 5% max


class RiskSizingResponse(BaseModel):
    symbol: str
    risk_budget_usd: float
    stop_distance_usd: float            # Distance in USD per ounce (e.g. $5.50/oz)
    stop_distance_pips: float           # Distance in pips ($0.10/pip for gold -> 55.0 pips)
    monetary_risk_per_ounce_usd: float  # Total monetary risk per ounce including friction
    monetary_risk_per_lot_usd: float    # Monetary risk per 1.0 standard lot (100 oz)
    position_ounces: float              # Exact risk-budgeted troy ounces
    recommended_lots: float             # Raw unrounded lot size
    rounded_lots: float                 # Lot size rounded down to 0.01 micro lot
    estimated_monetary_loss_at_sl: float # Actual loss in USD if stop is hit
    required_margin_usd: float          # Margin required to open position (5% for spot gold)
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
