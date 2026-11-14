from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class CandleBase(BaseModel):
    symbol: str = Field(..., max_length=20)
    timeframe: str = Field(..., max_length=10)
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    bid: Optional[float] = None
    ask: Optional[float] = None
    spread: Optional[float] = None
    data_source: str = "histdata"


class CandleCreate(CandleBase):
    pass


class CandleResponse(CandleBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class QuoteResponse(BaseModel):
    symbol: str
    timestamp: datetime
    bid: float
    ask: float
    spread: float
    last_price: float
    session: str  # 'Asian', 'London', 'New York', 'London/NY Overlap'
