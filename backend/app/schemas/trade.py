from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class TradeCreate(BaseModel):
    symbol: str
    side: str = Field(..., pattern="^(BUY|SELL)$")
    quantity_lots: float = Field(..., gt=0)
    entry_price: float = Field(..., gt=0)
    sl_price: float = Field(..., gt=0)
    tp_price: float = Field(..., gt=0)
    signal_id: Optional[str] = None
    execution_mode: str = "SIMULATED"


class TradeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    signal_id: Optional[str] = None
    user_id: str
    symbol: str
    side: str
    quantity_lots: float
    entry_price: float
    exit_price: Optional[float] = None
    sl_price: float
    tp_price: float
    realized_pnl: float
    realized_pips: float
    commission: float
    slippage_pips: float
    execution_status: str
    execution_mode: str
    opened_at: datetime
    closed_at: Optional[datetime] = None
