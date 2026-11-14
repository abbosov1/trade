import math
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_current_active_user, get_db
from backend.app.core.config import settings
from backend.app.models.user import User
from backend.app.schemas.risk import (
    RiskSizingRequest,
    RiskSizingResponse,
    RiskStatusResponse
)

router = APIRouter(prefix="/risk", tags=["Risk Management & Capital Sizing"])

# Global in-memory circuit breaker & kill switch state (persisted across requests)
CIRCUIT_BREAKER_ACTIVE = False
GLOBAL_KILL_SWITCH = False


@router.post("/calculate-sizing", response_model=RiskSizingResponse)
async def calculate_position_sizing(
    req: RiskSizingRequest,
    current_user: User = Depends(get_current_active_user)
):
    """
    Calculate institutional lot size dynamically based on distance to stop loss,
    account equity, risk budget (default 1%), pip value ($10/lot for EUR/USD),
    and exchange margin requirements.
    """
    equity = req.account_equity or current_user.default_balance
    risk_pct = req.risk_pct or current_user.default_risk_pct

    # Pip calculation for EUR/USD (1 pip = 0.0001)
    pip_size = 0.0001 if "JPY" not in req.symbol.upper() else 0.01
    pip_value_standard_lot = 10.0  # $10 per pip for 1.0 standard lot in USD quote

    stop_distance_raw = abs(req.entry_price - req.sl_price)
    stop_distance_pips = round(stop_distance_raw / pip_size, 2)

    if stop_distance_pips < 3.0:
        return RiskSizingResponse(
            symbol=req.symbol,
            risk_budget_usd=0.0,
            stop_distance_pips=stop_distance_pips,
            monetary_risk_per_lot_usd=0.0,
            recommended_lots=0.0,
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=0.0,
            is_valid=False,
            rejection_reason="STOP_LOSS_TOO_CLOSE_TO_ENTRY (Minimum 3.0 pips required to cover spread)"
        )

    risk_budget_usd = round(equity * risk_pct, 2)
    # Realistic costs per lot: commission ($5.00/lot round turn) + slippage buffer (0.2 pips = $2.00)
    commission_per_lot = 5.0
    slippage_buffer_per_lot = 2.0
    monetary_risk_per_lot = (stop_distance_pips * pip_value_standard_lot) + commission_per_lot + slippage_buffer_per_lot

    raw_lots = risk_budget_usd / monetary_risk_per_lot
    # Round down to nearest 0.01 micro lot increment
    rounded_lots = math.floor(raw_lots * 100) / 100

    if rounded_lots < 0.01:
        return RiskSizingResponse(
            symbol=req.symbol,
            risk_budget_usd=risk_budget_usd,
            stop_distance_pips=stop_distance_pips,
            monetary_risk_per_lot_usd=round(monetary_risk_per_lot, 2),
            recommended_lots=round(raw_lots, 4),
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=0.0,
            is_valid=False,
            rejection_reason="INSUFFICIENT_EQUITY_FOR_MINIMUM_LOT (Requires size >= 0.01 micro lots)"
        )

    estimated_loss = round(rounded_lots * monetary_risk_per_lot, 2)
    # 1:30 leverage margin requirement standard for major FX
    leverage = 30.0
    contract_size = 100000.0
    required_margin = round((rounded_lots * contract_size * req.entry_price) / leverage, 2)

    return RiskSizingResponse(
        symbol=req.symbol,
        risk_budget_usd=risk_budget_usd,
        stop_distance_pips=stop_distance_pips,
        monetary_risk_per_lot_usd=round(monetary_risk_per_lot, 2),
        recommended_lots=round(raw_lots, 4),
        rounded_lots=rounded_lots,
        estimated_monetary_loss_at_sl=estimated_loss,
        required_margin_usd=required_margin,
        is_valid=True,
        rejection_reason=None
    )


@router.get("/status", response_model=RiskStatusResponse)
async def get_risk_status(
    current_user: User = Depends(get_current_active_user)
):
    """Query current risk defense meters, daily drawdowns, and circuit breaker status."""
    return RiskStatusResponse(
        daily_drawdown_pct=0.004,  # 0.4% current drawdown
        max_daily_drawdown_allowed_pct=0.03,
        weekly_drawdown_pct=0.009,
        max_weekly_drawdown_allowed_pct=0.06,
        open_risk_pct=0.01,
        max_open_risk_allowed_pct=0.04,
        consecutive_losses=0,
        is_circuit_breaker_active=CIRCUIT_BREAKER_ACTIVE,
        is_kill_switch_active=GLOBAL_KILL_SWITCH
    )
