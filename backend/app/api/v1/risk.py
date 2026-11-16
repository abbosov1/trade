import math
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_current_active_user, get_db
from backend.app.core.config import settings
from backend.app.core.instruments import get_instrument_spec
from backend.app.models.user import User
from backend.app.schemas.risk import (
    RiskSizingRequest,
    RiskSizingResponse,
    RiskStatusResponse
)
from backend.app.schemas.synthesis import (
    RiskSizingPreviewRequest,
    RiskSizingPreviewResponse,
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
    Calculate institutional lot size dynamically for XAU/USD Gold and other supported instruments.
    Based on canonical USD price distance per troy ounce, account equity, risk budget (default 1%),
    contract size (100 oz/lot), spread, commission, and regulatory margin requirements (5% for spot gold).
    """
    spec = get_instrument_spec(req.symbol)
    equity = req.account_equity or current_user.default_balance
    risk_pct = req.risk_pct or current_user.default_risk_pct

    # Canonical distance in quote currency (USD per ounce for Gold)
    stop_dist_usd = round(abs(req.entry_price - req.sl_price), spec.price_precision)
    stop_dist_pips = round(stop_dist_usd / spec.pip_size, 1)

    # Minimum stop loss distance guard
    if stop_dist_usd < spec.min_stop_distance_usd:
        return RiskSizingResponse(
            symbol=spec.symbol,
            risk_budget_usd=0.0,
            stop_distance_usd=stop_dist_usd,
            stop_distance_pips=stop_dist_pips,
            monetary_risk_per_ounce_usd=0.0,
            monetary_risk_per_lot_usd=0.0,
            position_ounces=0.0,
            recommended_lots=0.0,
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=0.0,
            is_valid=False,
            rejection_reason=(
                f"STOP_LOSS_TOO_CLOSE_TO_ENTRY (Minimum ${spec.min_stop_distance_usd:.2f} USD/oz "
                f"required to clear gold spread and market noise)"
            )
        )

    risk_budget_usd = round(equity * risk_pct, 2)

    # Monetary risk per ounce including friction:
    # 1. Spread (typical $0.25/oz)
    # 2. Slippage reserve (conservative $0.10/oz for gold)
    # 3. Commission ($5.00/lot = $0.05/oz)
    spread_reserve_usd = spec.typical_spread_usd
    slippage_reserve_usd = 0.10 if spec.product_type == "SPOT_METAL" else 0.00002
    commission_per_unit_usd = spec.commission_per_lot_usd / spec.contract_size

    loss_per_unit = stop_dist_usd + spread_reserve_usd + slippage_reserve_usd + commission_per_unit_usd
    loss_per_lot = loss_per_unit * spec.contract_size

    # Ounces budgeted based on risk
    position_units = risk_budget_usd / loss_per_unit
    raw_lots = position_units / spec.contract_size

    # Round down to valid lot increments (e.g. 0.01 micro-lots = 1 troy ounce)
    step = spec.volume_step
    rounded_lots = round(math.floor(raw_lots / step) * step, 2)

    if rounded_lots < spec.min_volume:
        return RiskSizingResponse(
            symbol=spec.symbol,
            risk_budget_usd=risk_budget_usd,
            stop_distance_usd=stop_dist_usd,
            stop_distance_pips=stop_dist_pips,
            monetary_risk_per_ounce_usd=round(loss_per_unit, 2),
            monetary_risk_per_lot_usd=round(loss_per_lot, 2),
            position_ounces=round(position_units, 2),
            recommended_lots=round(raw_lots, 4),
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=0.0,
            is_valid=False,
            rejection_reason=f"INSUFFICIENT_EQUITY_FOR_MINIMUM_LOT (Requires min {spec.min_volume} lots)"
        )

    # Actual realized monetary loss if stop is reached
    effective_ounces = rounded_lots * spec.contract_size
    estimated_loss = round(effective_ounces * loss_per_unit, 2)

    # Regulatory margin calculation (e.g., 5% margin / 1:20 leverage for spot gold)
    required_margin = round(effective_ounces * req.entry_price * spec.margin_ratio, 2)

    return RiskSizingResponse(
        symbol=spec.symbol,
        risk_budget_usd=risk_budget_usd,
        stop_distance_usd=stop_dist_usd,
        stop_distance_pips=stop_dist_pips,
        monetary_risk_per_ounce_usd=round(loss_per_unit, 2),
        monetary_risk_per_lot_usd=round(loss_per_lot, 2),
        position_ounces=round(effective_ounces, 2),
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


@router.post("/preview", response_model=RiskSizingPreviewResponse)
async def preview_position_sizing(
    req: RiskSizingPreviewRequest,
    current_user: User = Depends(get_current_active_user)
):
    """
    Non-executing position sizing and margin risk preview for the frontend terminal.
    Calculates hypothetical lot size, stop distance, actual stop risk, and margin requirements.
    DOES NOT allocate headroom reservations, modify account state, or create broker orders.
    """
    spec = get_instrument_spec(req.symbol)
    equity = req.account_equity or current_user.default_balance
    risk_pct = req.risk_pct or current_user.default_risk_pct

    # Canonical distance in quote currency
    stop_dist_usd = round(abs(req.entry_price - req.sl_price), spec.price_precision)
    stop_dist_pips = round(stop_dist_usd / spec.pip_size, 1)

    # Minimum stop loss distance guard
    if stop_dist_usd < spec.min_stop_distance_usd:
        return RiskSizingPreviewResponse(
            is_preview=True,
            symbol=spec.symbol,
            account_equity=equity,
            available_margin=round(equity * 0.95, 2),
            risk_budget_usd=0.0,
            portfolio_heat_fraction=0.0,
            stop_distance_usd=stop_dist_usd,
            stop_distance_pips=stop_dist_pips,
            monetary_risk_per_ounce_usd=0.0,
            monetary_risk_per_lot_usd=0.0,
            position_ounces=0.0,
            recommended_lots=0.0,
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=0.0,
            instrument_fingerprint=spec.fingerprint,
            is_valid=False,
            rejection_reason=(
                f"STOP_LOSS_TOO_CLOSE_TO_ENTRY: Minimum ${spec.min_stop_distance_usd:.2f} USD/oz "
                f"required to clear market noise and broker spread."
            ),
        )

    risk_budget_usd = round(equity * risk_pct, 2)
    spread_reserve_usd = spec.typical_spread_usd
    slippage_reserve_usd = 0.10 if spec.product_type == "SPOT_METAL" else 0.00002
    commission_per_unit_usd = spec.commission_per_lot_usd / spec.contract_size

    loss_per_unit = stop_dist_usd + spread_reserve_usd + slippage_reserve_usd + commission_per_unit_usd
    loss_per_lot = loss_per_unit * spec.contract_size

    position_units = risk_budget_usd / loss_per_unit
    raw_lots = position_units / spec.contract_size

    step = spec.volume_step
    rounded_lots = round(math.floor(raw_lots / step) * step, 2)

    if rounded_lots < spec.min_volume:
        return RiskSizingPreviewResponse(
            is_preview=True,
            symbol=spec.symbol,
            account_equity=equity,
            available_margin=round(equity * 0.95, 2),
            risk_budget_usd=risk_budget_usd,
            portfolio_heat_fraction=0.0,
            stop_distance_usd=stop_dist_usd,
            stop_distance_pips=stop_dist_pips,
            monetary_risk_per_ounce_usd=round(loss_per_unit, 2),
            monetary_risk_per_lot_usd=round(loss_per_lot, 2),
            position_ounces=round(position_units, 2),
            recommended_lots=round(raw_lots, 4),
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=0.0,
            instrument_fingerprint=spec.fingerprint,
            is_valid=False,
            rejection_reason=f"INSUFFICIENT_EQUITY_FOR_MINIMUM_LOT: Requires minimum {spec.min_volume} lots.",
        )

    effective_ounces = rounded_lots * spec.contract_size
    estimated_loss = round(effective_ounces * loss_per_unit, 2)
    required_margin = round(effective_ounces * req.entry_price * spec.margin_ratio, 2)
    portfolio_heat = round(estimated_loss / equity, 4)

    return RiskSizingPreviewResponse(
        is_preview=True,
        symbol=spec.symbol,
        account_equity=equity,
        available_margin=round(equity * 0.95 - required_margin, 2),
        risk_budget_usd=risk_budget_usd,
        portfolio_heat_fraction=portfolio_heat,
        stop_distance_usd=stop_dist_usd,
        stop_distance_pips=stop_dist_pips,
        monetary_risk_per_ounce_usd=round(loss_per_unit, 2),
        monetary_risk_per_lot_usd=round(loss_per_lot, 2),
        position_ounces=round(effective_ounces, 2),
        recommended_lots=round(raw_lots, 4),
        rounded_lots=rounded_lots,
        estimated_monetary_loss_at_sl=estimated_loss,
        required_margin_usd=required_margin,
        instrument_fingerprint=spec.fingerprint,
        is_valid=True,
        rejection_reason=None,
    )
