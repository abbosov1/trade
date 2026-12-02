"""
Phase 8: Execution API Schemas & Data Transfer Objects.
Pydantic models for simulated orders, fills, positions, reconciliation, and analytics.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class FillTrancheResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    position_id: str
    tranche_index: int
    fill_volume: float
    fill_price: float
    approved_tranche_risk: float
    committed_tranche_risk: float
    commission_paid: float
    filled_at: datetime


class PaperOrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    account_id: str
    portfolio_id: str
    signal_id: Optional[str] = None
    correlation_id: Optional[str] = None
    symbol: str
    side: str
    order_type: str
    status: str
    requested_volume: float
    filled_volume: float
    remaining_volume: float
    entry_price_target: float
    stop_loss_price: float
    take_profit_price: Optional[float] = None
    execution_mode: str = "LOCAL_SIMULATION"
    simulated_latency_ms: Optional[float] = None
    eligible_execution_at: Optional[datetime] = None
    execution_policy_version: Optional[str] = None
    submitted_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    created_at: datetime


class SimulatedPositionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    account_id: str
    portfolio_id: str
    symbol: str
    side: str
    open_volume: float
    remaining_volume: float
    volume_weighted_entry_price: float
    current_stop_loss: float
    current_take_profit: Optional[float] = None
    total_committed_risk: float
    status: str
    opened_at: datetime
    closed_at: Optional[datetime] = None


class DispatchPaperOrderRequest(BaseModel):
    symbol: str = Field(default="XAUUSD", description="Trading pair symbol")
    side: str = Field(description="'BUY' or 'SELL'")
    order_type: str = Field(default="MARKET", description="'MARKET' or 'LIMIT'")
    requested_volume: float = Field(gt=0.0, description="Order volume in lots")
    entry_price_target: float = Field(gt=0.0, description="Target entry quote")
    stop_loss_price: float = Field(gt=0.0, description="Protective stop loss barrier")
    take_profit_price: Optional[float] = Field(default=None, description="Optional take profit barrier")
    reserved_stop_risk: float = Field(default=100.0, gt=0.0, description="Approved monetary stop risk in USD")
    reserved_margin: float = Field(default=500.0, gt=0.0, description="Approved margin in USD")
    auto_fill_market: bool = Field(default=False, description="If True and order_type='MARKET', immediately execute simulated fill against validated Bid/Ask")
    bid: Optional[float] = Field(default=None, gt=0.0, description="Executable market Bid quote for immediate simulation")
    ask: Optional[float] = Field(default=None, gt=0.0, description="Executable market Ask quote for immediate simulation")
    quote_source: str = Field(default="LOCAL_SIMULATION", description="Explicit provenance tag of quote used for simulated fill")


class ModifyPositionRequest(BaseModel):
    stop_loss_price: Optional[float] = Field(default=None, gt=0.0, description="New protective stop loss barrier")
    take_profit_price: Optional[float] = Field(default=None, gt=0.0, description="New take profit barrier")


class EmergencyFlattenRequest(BaseModel):
    idempotency_key: str = Field(..., min_length=6, max_length=100, description="Unique client key preventing duplicate flatten processing")
    reason: str = Field(default="USER_EMERGENCY_FLATTEN", min_length=3, max_length=300)
    confirm_flatten: bool = Field(..., description="Explicit confirmation flag required")
    bid: Optional[float] = Field(default=None, gt=0.0, description="Executable Bid quote (or fetched from live Exness feed if omitted)")
    ask: Optional[float] = Field(default=None, gt=0.0, description="Executable Ask quote (or fetched from live Exness feed if omitted)")
    quote_source: Optional[str] = Field(default=None, description="Explicit quote source label")


class ClosePositionRequest(BaseModel):
    bid: float = Field(gt=0.0, description="Current market Bid quote")
    ask: float = Field(gt=0.0, description="Current market Ask quote")
    volume_to_close: Optional[float] = Field(default=None, description="Volume to close, or None for entire remaining")
    is_gap: bool = Field(default=False, description="Whether position closure breached during gap opening")
    gap_opening_quote: Optional[float] = Field(default=None, description="Opening quote if gap occurred")


class ExecutionAnalyticsResponse(BaseModel):
    account_id: str
    portfolio_id: str
    total_orders: int
    filled_orders: int
    partially_filled_orders: int
    cancelled_orders: int
    rejected_orders: int
    fill_ratio: float
    total_requested_lots: float
    total_filled_lots: float
    settled_trades_count: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    gross_realized_pnl: float
    total_commissions: float
    net_realized_pnl: float
    max_drawdown_usd: float
    average_simulated_latency_ms: float
    risk_adjusted_performance: Any
    execution_mode: str = "LOCAL_SIMULATION_ONLY"


class ReconciliationResponse(BaseModel):
    account_id: str
    portfolio_id: str
    is_reconciled: bool
    checked_at: str
    discrepancies: List[Dict[str, Any]]
    orders_checked: int
    fills_checked: int
    positions_checked: int
    settlements_checked: int
    ledger_events_checked: int
