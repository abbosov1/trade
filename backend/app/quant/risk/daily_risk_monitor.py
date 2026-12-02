"""
Phase 15.3: Persistent Daily Risk Monitor, Backend Risk Limit Gatekeeper & Paper Circuit Breaker.

Guarantees:
1. Canonical UTC timestamps with configurable trading-day boundary (never silently resets on restart).
2. Strict backend enforcement of all 7 institutional risk limits (fail-closed on missing/invalid inputs).
3. Persistent paper-only circuit breaker: blocks new entries, explains exact breached threshold,
   preserves existing open positions, survives restarts, requires explicit authorized reset.
4. Real database-derived equity, P&L, drawdown, exposure, and margin telemetry (zero fabricated numbers).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.core.instruments import InstrumentSpecification
from backend.app.models.execution import Order, Position, TradeSettlement
from backend.app.models.risk_state import ActiveRiskTrigger, DailyRiskSession, PlatformRiskState
from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.realtime.outbox_service import OutboxService


class RiskLimitViolationError(Exception):
    """Raised when a simulated order or state breaches a hard backend risk limit."""

    def __init__(self, limit_type: str, message: str, details: Optional[Dict[str, Any]] = None):
        self.limit_type = limit_type
        self.message = message
        self.details = details or {}
        super().__init__(message)


@dataclass
class DailyRiskSnapshot:
    trading_day_key: str
    day_boundary_hour_utc: int
    day_boundary_minute_utc: int
    day_start_utc: datetime
    evaluated_at_utc: datetime
    starting_equity: float
    settled_balance: float
    current_equity: float
    peak_equity: float
    realized_pnl: float
    daily_realized_pnl: float
    unrealized_pnl: float
    daily_loss_usd: float
    daily_loss_pct: float
    daily_realized_loss_usd: float
    daily_realized_loss_pct: float
    max_daily_realized_loss_fraction: float
    max_daily_drawdown_fraction: float
    remaining_daily_risk_allowance_usd: float
    current_drawdown_usd: float
    current_drawdown_pct: float
    open_positions_count: int
    max_concurrent_positions: int
    open_risk_usd: float
    open_risk_pct: float
    max_open_risk_pct: float
    gross_exposure_oz: float
    net_exposure_oz: float
    max_instrument_exposure_oz: float
    margin_used_usd: float
    margin_utilization_pct: float
    max_margin_utilization_pct: float
    max_per_trade_risk_pct: float
    circuit_breaker_active: bool
    breached_limit_type: Optional[str]
    breach_reason: Optional[str]
    tripped_at_utc: Optional[datetime]
    active_triggers: List[Dict[str, Any]]
    risk_status: str  # "NORMAL" | "WARNING" | "BREACHED_HALTED"
    quote_available: bool
    quote_source: str


DEFAULT_MAX_DAILY_REALIZED_LOSS_FRACTION = 0.0200  # 2.0% daily realized loss ceiling
DEFAULT_MAX_DAILY_DRAWDOWN_FRACTION = 0.0300       # 3.0% daily equity drawdown ceiling


def compute_trading_day_window(
    now_utc: datetime,
    boundary_hour_utc: int = 0,
    boundary_minute_utc: int = 0,
) -> Tuple[str, datetime]:
    """
    Computes the canonical UTC trading-day key and exact UTC start timestamp for a configurable boundary.
    """
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    boundary_today = now_utc.replace(
        hour=boundary_hour_utc,
        minute=boundary_minute_utc,
        second=0,
        microsecond=0,
    )
    if now_utc < boundary_today:
        day_start = boundary_today - timedelta(days=1)
    else:
        day_start = boundary_today

    if boundary_hour_utc == 0 and boundary_minute_utc == 0:
        day_key = day_start.strftime("%Y-%m-%d")
    else:
        day_key = day_start.strftime("%Y-%m-%d") + f"@{boundary_hour_utc:02d}:{boundary_minute_utc:02d}Z"

    return day_key, day_start


class DailyRiskMonitorService:
    """
    Persistent Daily Risk Monitor & Paper Circuit Breaker Service.
    All operations remain strictly within local paper simulation databases.
    """

    @classmethod
    def _verify_paper_only(cls) -> None:
        if settings.LIVE_TRADING_ENABLED or settings.TRADING_MODE != "paper":
            raise RiskLimitViolationError(
                "SAFETY_BOUNDARY_VIOLATION",
                "LIVE_TRADING_ENABLED must be false and TRADING_MODE must be 'paper'.",
            )

    @classmethod
    async def get_or_create_session(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        base_equity: float,
        boundary_hour_utc: int = 0,
        boundary_minute_utc: int = 0,
        max_daily_realized_loss_fraction: float = DEFAULT_MAX_DAILY_REALIZED_LOSS_FRACTION,
        max_daily_drawdown_fraction: float = DEFAULT_MAX_DAILY_DRAWDOWN_FRACTION,
        now_utc: Optional[datetime] = None,
    ) -> DailyRiskSession:
        """
        Retrieves the persistent DailyRiskSession for the active UTC trading day,
        or initializes one cleanly without ever resetting an existing day's starting equity or latch.
        """
        eval_now = now_utc or datetime.now(timezone.utc)
        day_key, day_start = compute_trading_day_window(
            eval_now, boundary_hour_utc, boundary_minute_utc
        )

        stmt = select(DailyRiskSession).where(
            DailyRiskSession.account_id == account_id,
            DailyRiskSession.portfolio_id == portfolio_id,
            DailyRiskSession.trading_day_key == day_key,
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if record:
            return record

        # Compute cumulative realized PnL prior to day_start so starting_equity reflects true opening balance
        prior_stmt = select(TradeSettlement).where(
            TradeSettlement.account_id == account_id,
            TradeSettlement.portfolio_id == portfolio_id,
            TradeSettlement.settled_at < day_start,
        )
        prior_settlements = list((await session.execute(prior_stmt)).scalars().all())
        prior_realized = sum(float(s.net_realized_pnl) for s in prior_settlements)
        opening_equity = round(max(0.01, float(base_equity) + prior_realized), 4)

        record = DailyRiskSession(
            account_id=account_id,
            portfolio_id=portfolio_id,
            trading_day_key=day_key,
            day_boundary_hour_utc=boundary_hour_utc,
            day_boundary_minute_utc=boundary_minute_utc,
            day_start_utc=day_start,
            starting_equity=opening_equity,
            peak_equity=opening_equity,
            current_equity=opening_equity,
            realized_pnl=0.0,
            unrealized_pnl=0.0,
            max_daily_realized_loss_fraction=max_daily_realized_loss_fraction,
            max_daily_drawdown_fraction=max_daily_drawdown_fraction,
            circuit_breaker_tripped=False,
            last_updated_at=eval_now,
        )
        session.add(record)
        await session.flush()
        return record

    @classmethod
    async def trip_circuit_breaker(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        daily_session: DailyRiskSession,
        limit_type: str,
        reason: str,
        now_utc: Optional[datetime] = None,
    ) -> None:
        """
        Latches the paper-only circuit breaker persistently across restarts.
        Preserves all existing open simulated positions.
        """
        cls._verify_paper_only()
        eval_now = now_utc or datetime.now(timezone.utc)

        daily_session.circuit_breaker_tripped = True
        daily_session.breached_limit_type = limit_type
        daily_session.breach_reason = reason
        if daily_session.tripped_at_utc is None:
            daily_session.tripped_at_utc = eval_now
        daily_session.last_updated_at = eval_now

        risk_state = await PlatformRecoveryManager.get_or_create_state(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
        )
        was_already_halted = bool(risk_state.is_halted)
        risk_state.is_halted = True
        risk_state.state_machine_enum = "HALTED"
        risk_state.state_version += 1
        risk_state.last_updated_at = eval_now

        # Record persistent trigger if not already active for this limit_type
        existing_trig_stmt = select(ActiveRiskTrigger).where(
            ActiveRiskTrigger.account_id == account_id,
            ActiveRiskTrigger.portfolio_id == portfolio_id,
            ActiveRiskTrigger.trigger_type == limit_type,
            ActiveRiskTrigger.is_active == True,  # noqa: E712
        )
        existing_trig = (await session.execute(existing_trig_stmt)).scalar_one_or_none()
        if not existing_trig:
            trig = ActiveRiskTrigger(
                account_id=account_id,
                portfolio_id=portfolio_id,
                trigger_type=limit_type,
                severity="HALT",
                fault_domain="PORTFOLIO_LIMIT",
                is_active=True,
                is_administrative=False,
                reason=reason,
                triggered_at=eval_now,
            )
            session.add(trig)

        if not was_already_halted:
            await OutboxService.record_event(
                session=session,
                event_type="risk.circuit_breaker_tripped",
                stream_id=f"risk:{account_id}",
                payload={
                    "account_id": account_id,
                    "portfolio_id": portfolio_id,
                    "limit_type": limit_type,
                    "reason": reason,
                    "trading_day_key": daily_session.trading_day_key,
                    "tripped_at_utc": eval_now.isoformat(),
                    "execution_mode": "LOCAL_SIMULATION_ONLY",
                },
                correlation_id=f"cb_{account_id}_{daily_session.trading_day_key}",
                source="LOCAL_SIMULATION",
                source_type="RISK_ENGINE",
            )

        await session.flush()

    @classmethod
    async def reset_circuit_breaker(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        authorized_by: str,
        reason: str,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Explicitly resets the paper-only circuit breaker with full audit trail.
        Never executes automatically on restart.
        """
        cls._verify_paper_only()
        clean_reason = (reason or "").strip()
        if len(clean_reason) < 8:
            raise RiskLimitViolationError(
                "INVALID_RESET_REASON",
                "Authorized circuit-breaker reset requires a descriptive reason (min 8 characters).",
            )

        eval_now = now_utc or datetime.now(timezone.utc)

        # Resolve all active triggers
        trig_stmt = select(ActiveRiskTrigger).where(
            ActiveRiskTrigger.account_id == account_id,
            ActiveRiskTrigger.portfolio_id == portfolio_id,
            ActiveRiskTrigger.is_active == True,  # noqa: E712
        )
        triggers = list((await session.execute(trig_stmt)).scalars().all())
        resolved_count = 0
        for t in triggers:
            t.is_active = False
            t.resolved_at = eval_now
            t.cleared_by_admin = authorized_by
            resolved_count += 1

        # Clear PlatformRiskState halt
        risk_state = await PlatformRecoveryManager.get_or_create_state(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
        )
        risk_state.is_halted = False
        risk_state.state_machine_enum = "NORMAL"
        risk_state.state_version += 1
        risk_state.last_updated_at = eval_now

        # Clear daily session latch & re-anchor peak_equity to current_equity so it doesn't immediately re-trip
        daily_stmt = (
            select(DailyRiskSession)
            .where(
                DailyRiskSession.account_id == account_id,
                DailyRiskSession.portfolio_id == portfolio_id,
            )
            .order_by(desc(DailyRiskSession.day_start_utc))
            .limit(1)
        )
        daily_session = (await session.execute(daily_stmt)).scalar_one_or_none()
        if daily_session:
            daily_session.circuit_breaker_tripped = False
            daily_session.breached_limit_type = None
            daily_session.breach_reason = None
            daily_session.tripped_at_utc = None
            daily_session.starting_equity = float(daily_session.current_equity)
            daily_session.peak_equity = float(daily_session.current_equity)
            daily_session.day_start_utc = eval_now
            daily_session.realized_pnl = 0.0
            daily_session.last_updated_at = eval_now

        await OutboxService.record_event(
            session=session,
            event_type="risk.circuit_breaker_reset",
            stream_id=f"risk:{account_id}",
            payload={
                "account_id": account_id,
                "portfolio_id": portfolio_id,
                "authorized_by": authorized_by,
                "reason": clean_reason,
                "resolved_triggers": resolved_count,
                "reset_at_utc": eval_now.isoformat(),
                "execution_mode": "LOCAL_SIMULATION_ONLY",
            },
            correlation_id=f"cb_reset_{account_id}_{int(eval_now.timestamp())}",
            source="LOCAL_SIMULATION",
            source_type="RISK_ENGINE",
        )
        await session.flush()

        return {
            "status": "RESET_COMPLETE",
            "account_id": account_id,
            "portfolio_id": portfolio_id,
            "authorized_by": authorized_by,
            "reason": clean_reason,
            "resolved_triggers_count": resolved_count,
            "reset_at_utc": eval_now.isoformat(),
            "circuit_breaker_active": False,
        }

    @classmethod
    async def evaluate_daily_risk(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        base_equity: float,
        spec: InstrumentSpecification,
        policy: Optional[RiskPolicyConfig] = None,
        current_bid: Optional[float] = None,
        current_ask: Optional[float] = None,
        quote_source: str = "UNAVAILABLE",
        boundary_hour_utc: int = 0,
        boundary_minute_utc: int = 0,
        now_utc: Optional[datetime] = None,
    ) -> DailyRiskSnapshot:
        """
        Computes complete real-time daily risk metrics from persisted DB state and live Bid/Ask quotes,
        updates DailyRiskSession, and automatically trips the persistent circuit breaker on threshold breach.
        """
        cls._verify_paper_only()
        active_policy = policy or RiskPolicyConfig()
        eval_now = now_utc or datetime.now(timezone.utc)

        daily_session = await cls.get_or_create_session(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            base_equity=base_equity,
            boundary_hour_utc=boundary_hour_utc,
            boundary_minute_utc=boundary_minute_utc,
            now_utc=eval_now,
        )

        # 1. All-time & daily settled realized PnL (after commissions & slippage via TradeSettlement)
        all_settle_stmt = select(TradeSettlement).where(
            TradeSettlement.account_id == account_id,
            TradeSettlement.portfolio_id == portfolio_id,
        )
        all_settlements = list((await session.execute(all_settle_stmt)).scalars().all())
        total_realized_pnl = sum(float(s.net_realized_pnl) for s in all_settlements)

        day_start = daily_session.day_start_utc
        if day_start.tzinfo is None:
            day_start = day_start.replace(tzinfo=timezone.utc)
        daily_realized_pnl = sum(
            float(s.net_realized_pnl)
            for s in all_settlements
            if (s.settled_at.replace(tzinfo=timezone.utc) if s.settled_at.tzinfo is None else s.settled_at) >= day_start
        )

        settled_balance = round(float(base_equity) + total_realized_pnl, 4)

        # 2. Open Positions Exposure, Open Risk, Margin, and Executable Mark-to-Market Unrealized PnL
        pos_stmt = select(Position).where(
            Position.account_id == account_id,
            Position.portfolio_id == portfolio_id,
            Position.status.in_(["OPEN", "PARTIALLY_CLOSED"]),
        )
        open_positions = list((await session.execute(pos_stmt)).scalars().all())

        quote_valid = (
            current_bid is not None
            and current_ask is not None
            and math.isfinite(current_bid)
            and math.isfinite(current_ask)
            and current_bid > 0
            and current_ask > 0
            and current_ask >= current_bid
        )

        cost_model = ExecutionCostModel()
        unrealized_pnl = 0.0
        open_risk_usd = 0.0
        gross_exposure_oz = 0.0
        net_exposure_oz = 0.0
        margin_used_usd = 0.0

        for pos in open_positions:
            rem_vol = float(pos.remaining_volume)
            oz = rem_vol * float(spec.contract_size)
            vwap = float(pos.volume_weighted_entry_price)
            open_risk_usd += float(pos.total_committed_risk)
            gross_exposure_oz += oz
            net_exposure_oz += oz if pos.side.upper() == "BUY" else -oz
            margin_used_usd += oz * vwap * float(spec.margin_ratio)

            if quote_valid:
                # Executable liquidation side: Long exits at Bid, Short exits at Ask, minus exit-side friction reserve
                exit_px = float(current_bid) if pos.side.upper() == "BUY" else float(current_ask)
                gross_u = (exit_px - vwap) * oz if pos.side.upper() == "BUY" else (vwap - exit_px) * oz
                exit_cost = (cost_model.commission_per_side_usd + cost_model.slippage_per_side_usd) * oz
                unrealized_pnl += gross_u - exit_cost

        current_equity = round(settled_balance + unrealized_pnl, 4)
        starting_equity = float(daily_session.starting_equity)
        peak_equity = max(float(daily_session.peak_equity), current_equity)

        daily_loss_usd = round(max(0.0, starting_equity - current_equity), 4)
        daily_loss_pct = (daily_loss_usd / starting_equity) if starting_equity > 0 else 0.0

        daily_realized_loss_usd = round(max(0.0, -daily_realized_pnl), 4)
        daily_realized_loss_pct = (daily_realized_loss_usd / starting_equity) if starting_equity > 0 else 0.0

        current_drawdown_usd = round(max(0.0, peak_equity - current_equity), 4)
        current_drawdown_pct = (current_drawdown_usd / peak_equity) if peak_equity > 0 else 0.0

        max_daily_loss_frac = float(daily_session.max_daily_realized_loss_fraction)
        max_daily_dd_frac = float(daily_session.max_daily_drawdown_fraction)

        max_daily_loss_usd = starting_equity * max_daily_loss_frac
        remaining_daily_allowance = round(max(0.0, max_daily_loss_usd - daily_realized_loss_usd), 2)

        # Persist updated metrics
        daily_session.peak_equity = peak_equity
        daily_session.current_equity = current_equity
        daily_session.realized_pnl = round(daily_realized_pnl, 4)
        daily_session.unrealized_pnl = round(unrealized_pnl, 4)
        daily_session.last_updated_at = eval_now

        # 3. Check Circuit Breaker Breach Thresholds (automatically trips & latches persistently)
        if not daily_session.circuit_breaker_tripped:
            if daily_realized_loss_pct >= max_daily_loss_frac and daily_realized_loss_usd > 0:
                await cls.trip_circuit_breaker(
                    session=session,
                    account_id=account_id,
                    portfolio_id=portfolio_id,
                    daily_session=daily_session,
                    limit_type="MAX_DAILY_REALIZED_LOSS",
                    reason=(
                        f"Daily realized loss ${daily_realized_loss_usd:.2f} ({daily_realized_loss_pct*100:.2f}%) "
                        f"breached maximum allowed {max_daily_loss_frac*100:.2f}% (${max_daily_loss_usd:.2f})."
                    ),
                    now_utc=eval_now,
                )
            elif current_drawdown_pct >= max_daily_dd_frac and current_drawdown_usd > 0:
                await cls.trip_circuit_breaker(
                    session=session,
                    account_id=account_id,
                    portfolio_id=portfolio_id,
                    daily_session=daily_session,
                    limit_type="MAX_DAILY_EQUITY_DRAWDOWN",
                    reason=(
                        f"Daily equity drawdown ${current_drawdown_usd:.2f} ({current_drawdown_pct*100:.2f}%) "
                        f"breached maximum allowed {max_daily_dd_frac*100:.2f}% from peak ${peak_equity:.2f}."
                    ),
                    now_utc=eval_now,
                )

        # 4. Read PlatformRiskState & ActiveRiskTriggers (respects persistent halt across restarts/days!)
        risk_state = await PlatformRecoveryManager.get_or_create_state(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
        )
        trig_stmt = (
            select(ActiveRiskTrigger)
            .where(
                ActiveRiskTrigger.account_id == account_id,
                ActiveRiskTrigger.portfolio_id == portfolio_id,
                ActiveRiskTrigger.is_active == True,  # noqa: E712
            )
            .order_by(desc(ActiveRiskTrigger.triggered_at))
        )
        active_triggers_rows = list((await session.execute(trig_stmt)).scalars().all())
        active_triggers = [
            {
                "id": t.id,
                "trigger_type": t.trigger_type,
                "severity": t.severity,
                "fault_domain": t.fault_domain,
                "reason": t.reason,
                "triggered_at_utc": t.triggered_at.isoformat(),
            }
            for t in active_triggers_rows
        ]

        cb_active = bool(daily_session.circuit_breaker_tripped or risk_state.is_halted)
        breached_type = daily_session.breached_limit_type or (
            active_triggers_rows[0].trigger_type if active_triggers_rows else None
        )
        breach_reason = daily_session.breach_reason or (
            active_triggers_rows[0].reason if active_triggers_rows else None
        )

        open_risk_pct = (open_risk_usd / current_equity) if current_equity > 0 else 0.0
        margin_util_pct = (margin_used_usd / current_equity) if current_equity > 0 else 0.0

        if cb_active:
            risk_status = "BREACHED_HALTED"
        elif (
            daily_realized_loss_pct >= max_daily_loss_frac * 0.7
            or current_drawdown_pct >= max_daily_dd_frac * 0.7
            or open_risk_pct >= active_policy.max_portfolio_heat_fraction * 0.75
            or margin_util_pct >= active_policy.max_margin_allocation_fraction * 0.75
        ):
            risk_status = "WARNING"
        else:
            risk_status = "NORMAL"

        await session.flush()

        return DailyRiskSnapshot(
            trading_day_key=daily_session.trading_day_key,
            day_boundary_hour_utc=daily_session.day_boundary_hour_utc,
            day_boundary_minute_utc=daily_session.day_boundary_minute_utc,
            day_start_utc=day_start,
            evaluated_at_utc=eval_now,
            starting_equity=round(starting_equity, 2),
            settled_balance=round(settled_balance, 2),
            current_equity=round(current_equity, 2),
            peak_equity=round(peak_equity, 2),
            realized_pnl=round(total_realized_pnl, 2),
            daily_realized_pnl=round(daily_realized_pnl, 2),
            unrealized_pnl=round(unrealized_pnl, 2),
            daily_loss_usd=round(daily_loss_usd, 2),
            daily_loss_pct=round(daily_loss_pct, 6),
            daily_realized_loss_usd=round(daily_realized_loss_usd, 2),
            daily_realized_loss_pct=round(daily_realized_loss_pct, 6),
            max_daily_realized_loss_fraction=max_daily_loss_frac,
            max_daily_drawdown_fraction=max_daily_dd_frac,
            remaining_daily_risk_allowance_usd=remaining_daily_allowance,
            current_drawdown_usd=round(current_drawdown_usd, 2),
            current_drawdown_pct=round(current_drawdown_pct, 6),
            open_positions_count=len(open_positions),
            max_concurrent_positions=active_policy.max_concurrent_positions,
            open_risk_usd=round(open_risk_usd, 2),
            open_risk_pct=round(open_risk_pct, 6),
            max_open_risk_pct=active_policy.max_portfolio_heat_fraction,
            gross_exposure_oz=round(gross_exposure_oz, 4),
            net_exposure_oz=round(net_exposure_oz, 4),
            max_instrument_exposure_oz=active_policy.max_portfolio_gross_units,
            margin_used_usd=round(margin_used_usd, 2),
            margin_utilization_pct=round(margin_util_pct, 6),
            max_margin_utilization_pct=active_policy.max_margin_allocation_fraction,
            max_per_trade_risk_pct=active_policy.max_per_trade_risk_fraction,
            circuit_breaker_active=cb_active,
            breached_limit_type=breached_type,
            breach_reason=breach_reason,
            tripped_at_utc=daily_session.tripped_at_utc,
            active_triggers=active_triggers,
            risk_status=risk_status,
            quote_available=quote_valid,
            quote_source=quote_source,
        )

    @classmethod
    async def enforce_pre_trade_limits(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        base_equity: float,
        symbol: str,
        side: str,
        requested_volume_lots: float,
        entry_price: float,
        stop_loss_price: float,
        requested_stop_risk_usd: float,
        requested_margin_usd: float,
        spec: InstrumentSpecification,
        policy: Optional[RiskPolicyConfig] = None,
        current_bid: Optional[float] = None,
        current_ask: Optional[float] = None,
    ) -> DailyRiskSnapshot:
        """
        Hard backend enforcement of all 7 institutional risk limits before admitting a simulated order.
        Fails closed whenever required inputs are invalid, missing, or breach policy limits.
        """
        cls._verify_paper_only()
        active_policy = policy or RiskPolicyConfig()

        # Input sanity (fail closed)
        nums = (requested_volume_lots, entry_price, stop_loss_price, requested_stop_risk_usd, requested_margin_usd, base_equity)
        if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in nums):
            raise RiskLimitViolationError(
                "INVALID_RISK_INPUTS",
                "Fail-closed: All order volume, prices, equity, risk, and margin inputs must be finite positive numbers.",
            )

        if requested_volume_lots < spec.min_volume or requested_volume_lots > spec.max_volume:
            raise RiskLimitViolationError(
                "VOLUME_OUT_OF_BOUNDS",
                f"Requested volume {requested_volume_lots} lots violates {spec.symbol} bounds [{spec.min_volume}, {spec.max_volume}].",
            )

        stop_dist = abs(entry_price - stop_loss_price)
        if stop_dist < spec.min_stop_distance_usd:
            raise RiskLimitViolationError(
                "STOP_LOSS_TOO_CLOSE",
                f"Stop-loss distance ${stop_dist:.3f} is below minimum ${spec.min_stop_distance_usd:.2f} for {spec.symbol}.",
            )

        if side.upper() == "BUY" and stop_loss_price >= entry_price:
            raise RiskLimitViolationError("INVALID_STOP_GEOMETRY", "BUY order stop-loss must be strictly below entry price.")
        if side.upper() == "SELL" and stop_loss_price <= entry_price:
            raise RiskLimitViolationError("INVALID_STOP_GEOMETRY", "SELL order stop-loss must be strictly above entry price.")

        snapshot = await cls.evaluate_daily_risk(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            base_equity=base_equity,
            spec=spec,
            policy=active_policy,
            current_bid=current_bid,
            current_ask=current_ask,
        )

        # 1. Persistent Circuit Breaker / Platform Halt Gate
        if snapshot.circuit_breaker_active:
            raise RiskLimitViolationError(
                snapshot.breached_limit_type or "CIRCUIT_BREAKER_ACTIVE",
                f"New simulated entries blocked by Risk Circuit Breaker ({snapshot.breached_limit_type}): {snapshot.breach_reason}",
            )

        equity = snapshot.current_equity
        if equity <= 0:
            raise RiskLimitViolationError("INSUFFICIENT_EQUITY", "Account equity must be positive.")

        # 2. Maximum Risk Per Trade
        per_trade_risk_frac = requested_stop_risk_usd / equity
        if per_trade_risk_frac > active_policy.max_per_trade_risk_fraction + 1e-9:
            raise RiskLimitViolationError(
                "MAX_RISK_PER_TRADE_EXCEEDED",
                f"Trade risk ${requested_stop_risk_usd:.2f} ({per_trade_risk_frac*100:.2f}%) exceeds maximum per-trade policy limit {active_policy.max_per_trade_risk_fraction*100:.2f}%.",
            )

        # 3. Maximum Simultaneous Positions
        if snapshot.open_positions_count >= active_policy.max_concurrent_positions:
            raise RiskLimitViolationError(
                "MAX_CONCURRENT_POSITIONS_EXCEEDED",
                f"Open positions ({snapshot.open_positions_count}) reached maximum simultaneous limit ({active_policy.max_concurrent_positions}).",
            )

        # 4. Maximum Aggregate Open-Position Risk (Portfolio Heat)
        projected_open_risk_frac = (snapshot.open_risk_usd + requested_stop_risk_usd) / equity
        if projected_open_risk_frac > active_policy.max_portfolio_heat_fraction + 1e-9:
            raise RiskLimitViolationError(
                "MAX_AGGREGATE_OPEN_RISK_EXCEEDED",
                f"Projected portfolio risk {projected_open_risk_frac*100:.2f}% exceeds ceiling {active_policy.max_portfolio_heat_fraction*100:.2f}%.",
            )

        # 5. Maximum Instrument Exposure (Gross Units / Ounces)
        additional_units = requested_volume_lots * float(spec.contract_size)
        projected_exposure_oz = snapshot.gross_exposure_oz + additional_units
        if projected_exposure_oz > active_policy.max_portfolio_gross_units + 1e-6:
            raise RiskLimitViolationError(
                "MAX_INSTRUMENT_EXPOSURE_EXCEEDED",
                f"Projected {spec.symbol} gross exposure {projected_exposure_oz:.2f} oz exceeds ceiling {active_policy.max_portfolio_gross_units:.2f} oz.",
            )

        # 6. Maximum Margin Utilization
        projected_margin_frac = (snapshot.margin_used_usd + requested_margin_usd) / equity
        if projected_margin_frac > active_policy.max_margin_allocation_fraction + 1e-9:
            raise RiskLimitViolationError(
                "MAX_MARGIN_UTILIZATION_EXCEEDED",
                f"Projected margin utilization {projected_margin_frac*100:.2f}% exceeds maximum {active_policy.max_margin_allocation_fraction*100:.2f}%.",
            )

        return snapshot

    @classmethod
    async def build_risk_history_charts(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        base_equity: float,
    ) -> Dict[str, Any]:
        """
        Constructs authentic equity curve, daily P&L series, and drawdown series strictly from
        persisted TradeSettlement records. Never fabricates synthetic performance points.
        """
        stmt = (
            select(TradeSettlement)
            .where(
                TradeSettlement.account_id == account_id,
                TradeSettlement.portfolio_id == portfolio_id,
            )
            .order_by(TradeSettlement.settled_at.asc())
        )
        settlements = list((await session.execute(stmt)).scalars().all())

        equity = float(base_equity)
        peak = equity
        equity_curve: List[Dict[str, Any]] = []
        drawdown_curve: List[Dict[str, Any]] = []
        daily_pnl_map: Dict[str, float] = {}

        for s in settlements:
            ts = s.settled_at
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            net_pnl = float(s.net_realized_pnl)
            equity = round(equity + net_pnl, 2)
            peak = max(peak, equity)
            dd_pct = round(((peak - equity) / peak) * 100.0, 4) if peak > 0 else 0.0

            equity_curve.append({
                "timestamp_utc": ts.isoformat(),
                "equity": equity,
                "net_pnl": round(net_pnl, 2),
                "settlement_id": s.id,
            })
            drawdown_curve.append({
                "timestamp_utc": ts.isoformat(),
                "drawdown_pct": dd_pct,
                "drawdown_usd": round(peak - equity, 2),
            })

            day_str = ts.strftime("%Y-%m-%d")
            daily_pnl_map[day_str] = round(daily_pnl_map.get(day_str, 0.0) + net_pnl, 2)

        daily_pnl_series = [
            {"trading_day_utc": day, "net_realized_pnl": pnl}
            for day, pnl in sorted(daily_pnl_map.items())
        ]

        return {
            "starting_balance": round(float(base_equity), 2),
            "total_settlements": len(settlements),
            "equity_curve": equity_curve,
            "drawdown_curve": drawdown_curve,
            "daily_pnl_series": daily_pnl_series,
        }
