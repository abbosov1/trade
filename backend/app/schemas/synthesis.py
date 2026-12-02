from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class TradeDecisionCandidateResponse(BaseModel):
    """
    Exposes the authoritative Phase 5 Milestone 6 TradeDecisionCandidate contract.
    Contains decision status, direction, probabilities, EV, provenance, fingerprints, and audit trails.
    """
    decision_id: str
    symbol: str
    decision_timestamp: datetime
    decision_status: str  # "APPROVED", "WAIT", "REJECTED"
    direction: Optional[str] = None  # "BUY", "SELL", "WAIT"
    rejection_reasons: List[str] = Field(default_factory=list)
    model_probabilities: Dict[str, float] = Field(default_factory=dict)
    model_provenance: Dict[str, Any] = Field(default_factory=dict)
    regime_info: Dict[str, Any] = Field(default_factory=dict)
    mtf_confirmation: Dict[str, Any] = Field(default_factory=dict)
    news_restriction_status: Dict[str, Any] = Field(default_factory=dict)
    spread_surge_status: Dict[str, Any] = Field(default_factory=dict)
    barrier_details: Dict[str, Any] = Field(default_factory=dict)
    ev_calculation: Dict[str, Any] = Field(default_factory=dict)
    position_sizing: Dict[str, Any] = Field(default_factory=dict)
    risk_engine_result: Dict[str, Any] = Field(default_factory=dict)
    instrument_fingerprint: str
    configuration_fingerprint: str
    decision_fingerprint: str
    reservation_reference: Optional[str] = None
    order_reference: Optional[str] = None
    is_approved: bool = False


class RegimeMTFResponse(BaseModel):
    """
    Exposes Phase 5 Milestone 1 3D Regime & Causal MTF Confirmation.
    """
    symbol: str
    timestamp: datetime
    trend_state: str  # BULLISH, BEARISH, NEUTRAL, UNCERTAIN
    volatility_state: str  # LOW, NORMAL, EXPANDING, EXTREME, UNKNOWN
    market_quality: List[str] = Field(default_factory=list)
    is_tradeable: bool
    confirmation_result: str  # BUY, SELL, WAIT
    timeframes: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    rejection_reasons: List[str] = Field(default_factory=list)


class UpcomingEconomicEventItem(BaseModel):
    """Upcoming high-impact macroeconomic event."""
    event_id: str
    event_name: str
    canonical_event_code: str
    currency: str
    scheduled_at_utc: datetime
    impact_severity: str
    event_status: str


class NewsStatusResponse(BaseModel):
    """
    Exposes Phase 5 Milestone 5 Economic Calendar, Blackout & Spread Surge Status.
    """
    provider_name: str
    provider_status: str  # HEALTHY, STALE, UNAVAILABLE, ERROR
    calendar_freshness_seconds: Optional[float] = None
    is_synthetic: bool = False
    provenance: str = "SYNTHETIC_DEMO_CALENDAR"
    disclaimer: Optional[str] = None
    blackout_state: str  # OUTSIDE_BLACKOUT, PRE_EVENT_RESTRICTION, IMMINENT_RELEASE_FREEZE, etc.
    is_trading_blocked: bool
    blackout_reason: Optional[str] = None
    is_spread_surge_active: bool
    current_spread: float
    baseline_spread: float
    expansion_ratio: float
    upcoming_events: List[UpcomingEconomicEventItem] = Field(default_factory=list)


class RiskSizingPreviewRequest(BaseModel):
    """
    Request for hypothetical local position sizing preview.
    Non-executing; creates no reservations or broker payloads.
    """
    symbol: str = "XAUUSD"
    entry_price: float = Field(..., gt=0.0)
    sl_price: float = Field(..., gt=0.0)
    account_equity: Optional[float] = Field(default=None, gt=0.0)
    risk_pct: Optional[float] = Field(default=None, gt=0.0, le=0.10)


class RiskSizingPreviewResponse(BaseModel):
    """
    Full Phase 5 Milestone 3 position sizing preview output.
    """
    is_preview: bool = True
    symbol: str
    account_equity: float
    available_margin: float
    risk_budget_usd: float
    portfolio_heat_fraction: float
    stop_distance_usd: float
    stop_distance_pips: float
    monetary_risk_per_ounce_usd: float
    monetary_risk_per_lot_usd: float
    position_ounces: float
    recommended_lots: float
    rounded_lots: float
    estimated_monetary_loss_at_sl: float
    required_margin_usd: float
    instrument_fingerprint: str
    is_valid: bool
    rejection_reason: Optional[str] = None
