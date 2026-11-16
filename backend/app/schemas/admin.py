from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class KillSwitchRequest(BaseModel):
    """Emergency administrator kill switch request with mandatory reason."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["HALT", "CLEAR"] = Field(..., description="HALT freezes trading; CLEAR initiates probationary recovery")
    reason: str = Field(..., min_length=5, max_length=500, description="Mandatory audit explanation for kill switch toggle")
    account_id: Optional[str] = Field(default="primary_account")
    portfolio_id: Optional[str] = Field(default="primary_portfolio")


class KillSwitchResponse(BaseModel):
    """Kill switch status response."""
    global_kill_switch_active: bool
    platform_halted: bool
    action: str
    reason: str
    actor: str
    timestamp: datetime


class RiskPolicyUpdateRequest(BaseModel):
    """
    Controlled administrative update of strictly allowlisted risk policy parameters.
    Values outside approved bounds are rejected at the API boundary.
    """
    model_config = ConfigDict(extra="forbid")

    max_per_trade_risk_fraction: Optional[float] = Field(
        default=None,
        ge=0.001,
        le=0.03,
        description="Max per-trade risk fraction (0.1% to 3.0%)"
    )
    max_portfolio_heat_fraction: Optional[float] = Field(
        default=None,
        ge=0.01,
        le=0.08,
        description="Max total portfolio heat (1.0% to 8.0%)"
    )
    max_consecutive_losses: Optional[int] = Field(
        default=None,
        ge=2,
        le=10,
        description="Consecutive loss streak limit before mandatory cooldown (2 to 10)"
    )
    max_quote_staleness_seconds: Optional[float] = Field(
        default=None,
        ge=1.0,
        le=30.0,
        description="Max quote staleness threshold (1.0s to 30.0s)"
    )
    enable_adaptive_intraday_volatility: Optional[bool] = Field(
        default=None,
        description="Unapproved research hypothesis (MUST REMAIN FALSE)"
    )
    enable_cross_pair_correlation_offset: Optional[bool] = Field(
        default=None,
        description="Unapproved research hypothesis (MUST REMAIN FALSE)"
    )
    enable_dynamic_spread_prediction: Optional[bool] = Field(
        default=None,
        description="Unapproved research hypothesis (MUST REMAIN FALSE)"
    )
    is_production_approved: Optional[bool] = Field(
        default=None,
        description="Read-only production approval state (CANNOT BE SET VIA API)"
    )
    reason: str = Field(..., min_length=5, max_length=500, description="Mandatory audit reason for parameter modification")


class RiskPolicyConfigResponse(BaseModel):
    """Current risk policy configuration and allowable bounds."""
    version: str
    configuration_fingerprint: str
    policy_name: str
    is_production_approved: bool
    parameters: Dict[str, Any]
    allowlisted_parameters: List[str]
    bounds: Dict[str, Dict[str, Any]]
    last_updated_at: datetime
    approved_by_admin: Optional[str] = None


class AdminAuditLogResponse(BaseModel):
    """Schema for administrative audit trail events."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: Optional[str] = None
    actor_email: str
    action: str
    target_resource: str
    before_state: Optional[Dict[str, Any]] = None
    after_state: Optional[Dict[str, Any]] = None
    reason: str
    ip_address: Optional[str] = None
    created_at: datetime
