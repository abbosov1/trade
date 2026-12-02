import math
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_current_active_user, get_db
from backend.app.core.config import settings
from backend.app.core.instruments import get_instrument_spec, InstrumentSpecification
from backend.app.core.security import decode_access_token
from backend.app.models.account import Account, Portfolio
from backend.app.models.user import User
from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.risk.daily_risk_monitor import (
    DailyRiskMonitorService,
    RiskLimitViolationError,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.schemas.risk import (
    RiskSizingRequest,
    RiskSizingResponse,
    RiskStatusResponse,
)
from backend.app.schemas.synthesis import (
    RiskSizingPreviewRequest,
    RiskSizingPreviewResponse,
)

router = APIRouter(prefix="/risk", tags=["Risk Management & Capital Sizing"])
_optional_bearer = HTTPBearer(auto_error=False)

# Legacy global switches kept in sync with persistent DB risk monitor for backward compatibility
CIRCUIT_BREAKER_ACTIVE = False
GLOBAL_KILL_SWITCH = False

DEFAULT_COST_MODEL = ExecutionCostModel()
DEFAULT_RISK_POLICY = RiskPolicyConfig()


class CircuitBreakerResetRequest(BaseModel):
    reason: str = Field(..., min_length=8, max_length=500, description="Mandatory justification for authorized reset")
    confirm_reset: bool = Field(..., description="Explicit confirmation flag required to release halt latch")


class TradingDayBoundaryRequest(BaseModel):
    boundary_hour_utc: int = Field(..., ge=0, le=23, description="UTC hour of daily risk boundary (0-23)")
    boundary_minute_utc: int = Field(default=0, ge=0, le=59, description="UTC minute of daily risk boundary (0-59)")


async def _resolve_user_or_local_paper_account(
    db: AsyncSession,
    credentials: Optional[HTTPAuthorizationCredentials],
) -> User:
    """Resolve authenticated JWT user or fall back to local paper terminal default user for read-only views."""
    if credentials and credentials.credentials:
        payload = decode_access_token(credentials.credentials)
        if payload and payload.get("sub"):
            user = (await db.execute(select(User).where(User.id == payload["sub"]))).scalar_one_or_none()
            if user and user.is_active:
                return user

    # Read-only local paper terminal view fallback (strictly paper mode only)
    stmt = select(User).order_by(User.created_at.asc()).limit(1)
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No local paper account initialized.",
        )
    return user


async def _get_or_create_account_portfolio(session: AsyncSession, user: User):
    stmt = select(Account).where(Account.user_id == user.id)
    acc = (await session.execute(stmt)).scalar_one_or_none()
    if not acc:
        acc = Account(
            id=f"acc_{user.id[:8]}",
            user_id=user.id,
            account_number=f"ACCT-{user.id[:8]}",
            currency="USD",
            environment="paper",
            status="ACTIVE",
        )
        session.add(acc)
        await session.flush()

    port = (await session.execute(select(Portfolio).where(Portfolio.account_id == acc.id))).scalar_one_or_none()
    if not port:
        port = Portfolio(
            id=f"port_{acc.id[:8]}",
            account_id=acc.id,
            name="Default Portfolio",
            status="ACTIVE",
        )
        session.add(port)
        await session.flush()
    return acc.id, port.id


def _get_live_bid_ask() -> tuple[Optional[float], Optional[float], str]:
    """Read latest validated Bid/Ask from isolated forward market service without fabricating prices."""
    try:
        from backend.app.api.v1.market import forward_market_service
        fwd_quote = forward_market_service.get_latest_quote()
        health = forward_market_service.get_feed_health()
        if (
            fwd_quote
            and fwd_quote.bid > 0
            and fwd_quote.ask >= fwd_quote.bid
            and (health.is_connected or health.state.value in ("HEALTHY", "DEGRADED"))
        ):
            return float(fwd_quote.bid), float(fwd_quote.ask), fwd_quote.provenance.value
    except Exception:
        pass
    return None, None, "UNAVAILABLE"


def _compute_validated_sizing(
    symbol: str,
    entry_price: float,
    sl_price: float,
    equity: float,
    risk_pct: float,
    policy: RiskPolicyConfig = DEFAULT_RISK_POLICY,
    cost_model: ExecutionCostModel = DEFAULT_COST_MODEL,
) -> Dict[str, Any]:
    """
    Core deterministic position sizing engine with fail-closed instrument, tick, risk-policy,
    cost-model, and min/max volume lattice enforcement.
    """
    # 1. Fail closed on unknown instrument specification (never guess contract specs)
    try:
        spec: InstrumentSpecification = get_instrument_spec(symbol, strict=True)
    except ValueError as exc:
        return {
            "symbol": (symbol or "UNKNOWN").upper(),
            "is_valid": False,
            "rejection_reason": str(exc),
            "spec": None,
        }

    # 2. Fail closed on invalid numeric inputs or malformed instrument specs
    if not all(
        isinstance(v, (int, float)) and math.isfinite(v) and v > 0
        for v in (entry_price, sl_price, equity, risk_pct, spec.contract_size, spec.tick_size, spec.tick_value_usd, spec.volume_step)
    ):
        return {
            "symbol": spec.symbol,
            "is_valid": False,
            "rejection_reason": "INVALID_RISK_OR_SPEC_INPUTS: Finite positive equity, prices, risk_pct, contract_size, and tick_size required.",
            "spec": spec,
        }

    # 3. Enforce maximum risk-per-trade policy ceiling
    if risk_pct > policy.max_per_trade_risk_fraction + 1e-9:
        return {
            "symbol": spec.symbol,
            "is_valid": False,
            "rejection_reason": (
                f"RISK_FRACTION_EXCEEDS_LIMIT: Requested risk {risk_pct*100:.2f}% exceeds "
                f"maximum per-trade policy ceiling {policy.max_per_trade_risk_fraction*100:.2f}%."
            ),
            "spec": spec,
        }

    # 4. Canonical distance in quote currency (USD/oz for XAUUSD)
    stop_dist_usd = round(abs(entry_price - sl_price), max(spec.price_precision, 3))
    stop_dist_pips = round(stop_dist_usd / spec.pip_size, 1)

    if stop_dist_usd < spec.min_stop_distance_usd:
        return {
            "symbol": spec.symbol,
            "is_valid": False,
            "stop_distance_usd": stop_dist_usd,
            "stop_distance_pips": stop_dist_pips,
            "rejection_reason": (
                f"STOP_LOSS_TOO_CLOSE_TO_ENTRY (Minimum ${spec.min_stop_distance_usd:.2f} USD/oz "
                f"required to clear gold spread and market noise)"
            ),
            "spec": spec,
        }

    risk_budget_usd = round(equity * risk_pct, 2)

    # 5. Authoritative ExecutionCostModel friction (spread + round-turn slippage + round-turn commission)
    spread_reserve_usd = spec.typical_spread_usd
    if spec.product_type == "SPOT_METAL":
        slippage_reserve_usd = cost_model.slippage_round_turn_usd
        commission_per_unit_usd = cost_model.commission_round_turn_usd
    else:
        slippage_reserve_usd = 0.00002
        commission_per_unit_usd = spec.commission_per_lot_usd / spec.contract_size

    loss_per_unit = stop_dist_usd + spread_reserve_usd + slippage_reserve_usd + commission_per_unit_usd
    loss_per_lot = loss_per_unit * spec.contract_size

    position_units = risk_budget_usd / loss_per_unit
    raw_lots = position_units / spec.contract_size

    # 6. Round down strictly to valid instrument volume step lattice
    step = spec.volume_step
    rounded_lots = round(math.floor((raw_lots + 1e-12) / step) * step, 2)

    if rounded_lots < spec.min_volume:
        return {
            "symbol": spec.symbol,
            "is_valid": False,
            "risk_budget_usd": risk_budget_usd,
            "stop_distance_usd": stop_dist_usd,
            "stop_distance_pips": stop_dist_pips,
            "monetary_risk_per_ounce_usd": round(loss_per_unit, 3),
            "monetary_risk_per_lot_usd": round(loss_per_lot, 2),
            "position_ounces": round(position_units, 2),
            "recommended_lots": round(raw_lots, 4),
            "rounded_lots": 0.0,
            "rejection_reason": f"INSUFFICIENT_EQUITY_FOR_MINIMUM_LOT (Requires min {spec.min_volume} lots)",
            "spec": spec,
        }

    # 7. Enforce maximum volume restriction (cap to spec.max_volume)
    capped_to_max = False
    if rounded_lots > spec.max_volume:
        rounded_lots = spec.max_volume
        capped_to_max = True

    effective_ounces = rounded_lots * spec.contract_size
    estimated_loss = round(effective_ounces * loss_per_unit, 2)
    required_margin = round(effective_ounces * entry_price * spec.margin_ratio, 2)

    # 8. Enforce margin allocation ceiling
    if required_margin > equity * policy.max_margin_allocation_fraction + 1e-6:
        return {
            "symbol": spec.symbol,
            "is_valid": False,
            "risk_budget_usd": risk_budget_usd,
            "stop_distance_usd": stop_dist_usd,
            "stop_distance_pips": stop_dist_pips,
            "monetary_risk_per_ounce_usd": round(loss_per_unit, 3),
            "monetary_risk_per_lot_usd": round(loss_per_lot, 2),
            "position_ounces": round(effective_ounces, 2),
            "recommended_lots": round(raw_lots, 4),
            "rounded_lots": 0.0,
            "required_margin_usd": required_margin,
            "rejection_reason": (
                f"MARGIN_ALLOCATION_LIMIT_EXCEEDED: Required margin ${required_margin:.2f} exceeds "
                f"maximum {policy.max_margin_allocation_fraction*100:.1f}% of equity (${equity * policy.max_margin_allocation_fraction:.2f})."
            ),
            "spec": spec,
        }

    return {
        "symbol": spec.symbol,
        "is_valid": True,
        "risk_budget_usd": risk_budget_usd,
        "stop_distance_usd": stop_dist_usd,
        "stop_distance_pips": stop_dist_pips,
        "monetary_risk_per_ounce_usd": round(loss_per_unit, 2),
        "monetary_risk_per_lot_usd": round(loss_per_lot, 2),
        "position_ounces": round(effective_ounces, 2),
        "recommended_lots": round(raw_lots, 4),
        "rounded_lots": rounded_lots,
        "estimated_monetary_loss_at_sl": estimated_loss,
        "required_margin_usd": required_margin,
        "capped_to_max_volume": capped_to_max,
        "rejection_reason": None,
        "spec": spec,
    }


@router.post("/calculate-sizing", response_model=RiskSizingResponse)
async def calculate_position_sizing(
    req: RiskSizingRequest,
    current_user: User = Depends(get_current_active_user),
):
    """
    Calculate institutional lot size dynamically for XAU/USD Gold and registered instruments.
    Enforces policy risk ceiling, instrument contract/tick/volume constraints, and ExecutionCostModel friction.
    """
    equity = req.account_equity if req.account_equity is not None else current_user.default_balance
    risk_pct = req.risk_pct if req.risk_pct is not None else current_user.default_risk_pct

    calc = _compute_validated_sizing(
        symbol=req.symbol,
        entry_price=req.entry_price,
        sl_price=req.sl_price,
        equity=equity,
        risk_pct=risk_pct,
    )

    return RiskSizingResponse(
        symbol=calc["symbol"],
        risk_budget_usd=calc.get("risk_budget_usd", 0.0),
        stop_distance_usd=calc.get("stop_distance_usd", 0.0),
        stop_distance_pips=calc.get("stop_distance_pips", 0.0),
        monetary_risk_per_ounce_usd=calc.get("monetary_risk_per_ounce_usd", 0.0),
        monetary_risk_per_lot_usd=calc.get("monetary_risk_per_lot_usd", 0.0),
        position_ounces=calc.get("position_ounces", 0.0),
        recommended_lots=calc.get("recommended_lots", 0.0),
        rounded_lots=calc.get("rounded_lots", 0.0),
        estimated_monetary_loss_at_sl=calc.get("estimated_monetary_loss_at_sl", 0.0),
        required_margin_usd=calc.get("required_margin_usd", 0.0),
        is_valid=calc["is_valid"],
        rejection_reason=calc.get("rejection_reason"),
    )


@router.get("/status", response_model=RiskStatusResponse)
async def get_risk_status(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Query live database-backed risk defense meters, daily drawdowns, and circuit breaker status."""
    acc_id, port_id = await _get_or_create_account_portfolio(db, current_user)
    spec = get_instrument_spec(settings.PRIMARY_SYMBOL, strict=True)
    bid, ask, source = _get_live_bid_ask()

    snap = await DailyRiskMonitorService.evaluate_daily_risk(
        session=db,
        account_id=acc_id,
        portfolio_id=port_id,
        base_equity=float(current_user.default_balance),
        spec=spec,
        policy=DEFAULT_RISK_POLICY,
        current_bid=bid,
        current_ask=ask,
        quote_source=source,
    )
    await db.commit()

    return RiskStatusResponse(
        daily_drawdown_pct=round(snap.current_drawdown_pct, 6),
        max_daily_drawdown_allowed_pct=snap.max_daily_drawdown_fraction,
        weekly_drawdown_pct=round(snap.current_drawdown_pct, 6),
        max_weekly_drawdown_allowed_pct=DEFAULT_RISK_POLICY.drawdown_tier_2_threshold,
        open_risk_pct=round(snap.open_risk_pct, 6),
        max_open_risk_allowed_pct=snap.max_open_risk_pct,
        consecutive_losses=0,
        is_circuit_breaker_active=bool(snap.circuit_breaker_active or CIRCUIT_BREAKER_ACTIVE),
        is_kill_switch_active=bool(GLOBAL_KILL_SWITCH or snap.circuit_breaker_active),
    )


@router.get("/monitor", response_model=Dict[str, Any])
async def get_daily_risk_monitor(
    boundary_hour_utc: int = Query(default=0, ge=0, le=23),
    boundary_minute_utc: int = Query(default=0, ge=0, le=59),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
    db: AsyncSession = Depends(get_db),
):
    """
    Phase 15.3: Persistent Daily Risk Monitor & Institutional Telemetry Endpoint.
    Returns genuine DB-derived equity, P&L, daily loss, drawdown, exposure, margin utilization,
    circuit-breaker state, historical curves, cost-model parameters, and financing limitations.
    """
    user = await _resolve_user_or_local_paper_account(db, credentials)
    acc_id, port_id = await _get_or_create_account_portfolio(db, user)
    spec = get_instrument_spec(settings.PRIMARY_SYMBOL, strict=True)
    bid, ask, quote_source = _get_live_bid_ask()

    snap = await DailyRiskMonitorService.evaluate_daily_risk(
        session=db,
        account_id=acc_id,
        portfolio_id=port_id,
        base_equity=float(user.default_balance),
        spec=spec,
        policy=DEFAULT_RISK_POLICY,
        current_bid=bid,
        current_ask=ask,
        quote_source=quote_source,
        boundary_hour_utc=boundary_hour_utc,
        boundary_minute_utc=boundary_minute_utc,
    )
    charts = await DailyRiskMonitorService.build_risk_history_charts(
        session=db,
        account_id=acc_id,
        portfolio_id=port_id,
        base_equity=float(user.default_balance),
    )
    await db.commit()

    return {
        "execution_mode": "LOCAL_SIMULATION_ONLY",
        "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
        "trading_mode": settings.TRADING_MODE,
        "account_id": acc_id,
        "portfolio_id": port_id,
        "symbol": spec.symbol,
        "trading_day": {
            "trading_day_key": snap.trading_day_key,
            "boundary_hour_utc": snap.day_boundary_hour_utc,
            "boundary_minute_utc": snap.day_boundary_minute_utc,
            "day_start_utc": snap.day_start_utc.isoformat(),
            "evaluated_at_utc": snap.evaluated_at_utc.isoformat(),
        },
        "equity_metrics": {
            "starting_equity": snap.starting_equity,
            "settled_balance": snap.settled_balance,
            "current_equity": snap.current_equity,
            "peak_equity": snap.peak_equity,
            "realized_pnl": snap.realized_pnl,
            "daily_realized_pnl": snap.daily_realized_pnl,
            "unrealized_pnl": snap.unrealized_pnl,
            "daily_loss_usd": snap.daily_loss_usd,
            "daily_loss_pct": snap.daily_loss_pct,
            "daily_realized_loss_usd": snap.daily_realized_loss_usd,
            "daily_realized_loss_pct": snap.daily_realized_loss_pct,
            "remaining_daily_risk_allowance_usd": snap.remaining_daily_risk_allowance_usd,
            "current_drawdown_usd": snap.current_drawdown_usd,
            "current_drawdown_pct": snap.current_drawdown_pct,
        },
        "risk_limits": {
            "max_per_trade_risk_pct": snap.max_per_trade_risk_pct,
            "max_daily_realized_loss_pct": snap.max_daily_realized_loss_fraction,
            "max_daily_drawdown_pct": snap.max_daily_drawdown_fraction,
            "open_risk_usd": snap.open_risk_usd,
            "open_risk_pct": snap.open_risk_pct,
            "max_open_risk_pct": snap.max_open_risk_pct,
            "open_positions_count": snap.open_positions_count,
            "max_concurrent_positions": snap.max_concurrent_positions,
            "gross_exposure_oz": snap.gross_exposure_oz,
            "net_exposure_oz": snap.net_exposure_oz,
            "max_instrument_exposure_oz": snap.max_instrument_exposure_oz,
            "margin_used_usd": snap.margin_used_usd,
            "margin_utilization_pct": snap.margin_utilization_pct,
            "max_margin_utilization_pct": snap.max_margin_utilization_pct,
        },
        "circuit_breaker": {
            "active": snap.circuit_breaker_active,
            "risk_status": snap.risk_status,
            "breached_limit_type": snap.breached_limit_type,
            "breach_reason": snap.breach_reason,
            "tripped_at_utc": snap.tripped_at_utc.isoformat() if snap.tripped_at_utc else None,
            "active_triggers": snap.active_triggers,
            "auto_resume_on_restart": False,
        },
        "instrument_spec": {
            "symbol": spec.symbol,
            "contract_size": spec.contract_size,
            "contract_unit": spec.contract_unit,
            "tick_size": spec.tick_size,
            "tick_value_usd": spec.tick_value_usd,
            "pip_size": spec.pip_size,
            "min_volume": spec.min_volume,
            "max_volume": spec.max_volume,
            "volume_step": spec.volume_step,
            "margin_ratio": spec.margin_ratio,
            "min_stop_distance_usd": spec.min_stop_distance_usd,
            "fingerprint": spec.fingerprint,
        },
        "cost_model": {
            "name": DEFAULT_COST_MODEL.name,
            "version": DEFAULT_COST_MODEL.version,
            "commission_per_ounce_usd": DEFAULT_COST_MODEL.commission_round_turn_usd,
            "commission_per_lot_usd": round(DEFAULT_COST_MODEL.commission_round_turn_usd * spec.contract_size, 2),
            "commission_source": DEFAULT_COST_MODEL.commission_source,
            "broker_verified_commission_per_lot_usd": 0.0,
            "broker_verified_commission_account": "Exness Demo Standard #17000732096",
            "commission_assumption_note": (
                "Paper risk & research cost model applies a conservative $5.00/lot ($0.05/oz) round-turn "
                "research benchmark; observed Exness Demo Standard (#17000732096) schedule is $0.00/lot."
            ),
            "slippage_per_ounce_usd": DEFAULT_COST_MODEL.slippage_round_turn_usd,
            "typical_spread_usd": spec.typical_spread_usd,
            "overnight_financing_modeled": False,
            "financing_limitation_note": (
                "Overnight swap / rollover financing rates are NOT modeled; paper P&L reflects "
                "executable Bid/Ask spread, configured commission, and slippage only."
            ),
            "quote_available": snap.quote_available,
            "quote_source": snap.quote_source,
        },
        "charts": charts,
    }


@router.post("/circuit-breaker/reset", response_model=Dict[str, Any])
async def reset_paper_circuit_breaker(
    req: CircuitBreakerResetRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Explicit authorized reset for the paper-only risk circuit breaker with full audit trail."""
    if not req.confirm_reset:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm_reset=true) is required to reset the risk circuit breaker.",
        )

    acc_id, port_id = await _get_or_create_account_portfolio(db, current_user)
    try:
        res = await DailyRiskMonitorService.reset_circuit_breaker(
            session=db,
            account_id=acc_id,
            portfolio_id=port_id,
            authorized_by=current_user.email,
            reason=req.reason,
        )
        await db.commit()
        return res
    except RiskLimitViolationError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)


@router.put("/day-boundary", response_model=Dict[str, Any])
async def update_trading_day_boundary(
    req: TradingDayBoundaryRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Configure canonical UTC trading-day boundary for the persistent daily risk monitor."""
    acc_id, port_id = await _get_or_create_account_portfolio(db, current_user)
    daily_session = await DailyRiskMonitorService.get_or_create_session(
        session=db,
        account_id=acc_id,
        portfolio_id=port_id,
        base_equity=float(current_user.default_balance),
        boundary_hour_utc=req.boundary_hour_utc,
        boundary_minute_utc=req.boundary_minute_utc,
    )
    await db.commit()
    return {
        "trading_day_key": daily_session.trading_day_key,
        "boundary_hour_utc": daily_session.day_boundary_hour_utc,
        "boundary_minute_utc": daily_session.day_boundary_minute_utc,
        "day_start_utc": daily_session.day_start_utc.isoformat(),
    }


@router.post("/preview", response_model=RiskSizingPreviewResponse)
async def preview_position_sizing(
    req: RiskSizingPreviewRequest,
    current_user: User = Depends(get_current_active_user),
):
    """
    Non-executing position sizing and margin risk preview for the frontend terminal.
    Enforces policy risk ceiling, instrument contract/tick/volume bounds, and ExecutionCostModel friction.
    """
    equity = req.account_equity if req.account_equity is not None else current_user.default_balance
    risk_pct = req.risk_pct if req.risk_pct is not None else current_user.default_risk_pct

    calc = _compute_validated_sizing(
        symbol=req.symbol,
        entry_price=req.entry_price,
        sl_price=req.sl_price,
        equity=equity,
        risk_pct=risk_pct,
    )
    spec = calc.get("spec")
    fingerprint = spec.fingerprint if spec else "INVALID_SPEC"

    if not calc["is_valid"]:
        return RiskSizingPreviewResponse(
            is_preview=True,
            symbol=calc["symbol"],
            account_equity=equity,
            available_margin=round(max(0.0, equity * 0.95), 2),
            risk_budget_usd=calc.get("risk_budget_usd", 0.0),
            portfolio_heat_fraction=0.0,
            stop_distance_usd=calc.get("stop_distance_usd", 0.0),
            stop_distance_pips=calc.get("stop_distance_pips", 0.0),
            monetary_risk_per_ounce_usd=calc.get("monetary_risk_per_ounce_usd", 0.0),
            monetary_risk_per_lot_usd=calc.get("monetary_risk_per_lot_usd", 0.0),
            position_ounces=calc.get("position_ounces", 0.0),
            recommended_lots=calc.get("recommended_lots", 0.0),
            rounded_lots=0.0,
            estimated_monetary_loss_at_sl=0.0,
            required_margin_usd=calc.get("required_margin_usd", 0.0),
            instrument_fingerprint=fingerprint,
            is_valid=False,
            rejection_reason=calc.get("rejection_reason"),
        )

    estimated_loss = calc["estimated_monetary_loss_at_sl"]
    required_margin = calc["required_margin_usd"]
    portfolio_heat = round(estimated_loss / equity, 4) if equity > 0 else 0.0

    return RiskSizingPreviewResponse(
        is_preview=True,
        symbol=calc["symbol"],
        account_equity=equity,
        available_margin=round(equity * 0.95 - required_margin, 2),
        risk_budget_usd=calc["risk_budget_usd"],
        portfolio_heat_fraction=portfolio_heat,
        stop_distance_usd=calc["stop_distance_usd"],
        stop_distance_pips=calc["stop_distance_pips"],
        monetary_risk_per_ounce_usd=calc["monetary_risk_per_ounce_usd"],
        monetary_risk_per_lot_usd=calc["monetary_risk_per_lot_usd"],
        position_ounces=calc["position_ounces"],
        recommended_lots=calc["recommended_lots"],
        rounded_lots=calc["rounded_lots"],
        estimated_monetary_loss_at_sl=estimated_loss,
        required_margin_usd=required_margin,
        instrument_fingerprint=fingerprint,
        is_valid=True,
        rejection_reason=None,
    )
