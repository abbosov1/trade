"""
Market data schemas for REST endpoints.
Includes explicit data provenance taxonomy, execution eligibility,
and forward feed health and streaming bar responses.
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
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
    provenance: str = "HISTORICAL"
    execution_eligible: bool = False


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
    provenance: str = "LOCAL_SIMULATION"
    execution_eligible: bool = False
    feed_state: str = "HEALTHY"
    latency_ms: float = 0.0
    is_live: bool = False
    is_available: bool = True


class ForwardFeedHealthResponse(BaseModel):
    state: str
    source_id: str
    feed_session_id: str
    is_connected: bool
    data_age_seconds: float
    receipt_latency_ms: float
    clock_skew_ms: float
    current_sequence: int
    sequence_gaps: int
    reconnect_count: int
    invalid_quote_count: int
    dropped_duplicates_count: int
    out_of_order_count: int
    spread_status: str
    surge_active: bool
    spike_anomaly_active: bool
    provenance: str
    details: Optional[str] = None


class ForwardQuoteResponse(BaseModel):
    instrument: str
    symbol: str
    bid: float
    ask: float
    spread: float
    mid_price: float
    provider_timestamp: datetime
    receipt_timestamp: datetime
    provider_sequence: Optional[int] = None
    source_id: str
    source_type: str
    feed_session_id: str
    provenance: str
    execution_eligible: bool
    data_quality_status: str


class ForwardBarResponse(BaseModel):
    symbol: str
    timeframe: str
    interval_start: datetime
    interval_end: datetime
    bid_open: float
    bid_high: float
    bid_low: float
    bid_close: float
    ask_open: float
    ask_high: float
    ask_low: float
    ask_close: float
    open: float
    high: float
    low: float
    close: float
    tick_count: int
    tick_volume: float = 0.0
    provenance: str
    is_finalized: bool
    finalized_at: Optional[datetime] = None
