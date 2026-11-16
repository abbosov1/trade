"""
Phase 5 Milestone 4: Deterministic Local Simulated Derisking Engine.
Supports ZERO_ORIGIN and MIN_ORIGIN volume lattices, dust position prevention,
maximum-volume chunking, and post-fill exposure recalculation.
Local simulation only: Zero external broker order submission.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import List, Optional, Tuple
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.execution import Position
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.order_lifecycle import OrderLifecycleService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, TriggerFaultDomain
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.quant.risk.valuation_service import ValuationFeedError, validate_quote


class DeriskingError(Exception):
    """Raised when derisking liquidation fails or encounters unrecoverable errors."""
    pass


@dataclass(frozen=True)
class DeriskOrderPlan:
    """Calculated liquidation order volume and parameters."""
    position_id: str
    symbol: str
    close_side: str
    target_reduction_lots: float
    order_volume_lots: float
    is_full_close: bool
    residual_volume_lots: float


def calculate_derisk_order_volume(
    v_remaining: float,
    v_target_reduction: float,
    spec: BrokerInstrumentSpecification,
) -> Tuple[float, bool]:
    """
    Computes exact legal broker order volume to derisk/reduce an open position.
    Returns (order_volume, is_full_close).
    Handles:
    1. ZERO_ORIGIN vs MIN_ORIGIN lattices.
    2. Ceil rounding to ensure target risk reduction is satisfied.
    3. Maximum volume chunking.
    4. Sub-minimum dust position prevention (if remaining < v_min, close 100%).
    """
    v_rem_dec = Decimal(str(round(v_remaining, 4)))
    v_target_dec = Decimal(str(round(v_target_reduction, 4)))
    v_min_dec = Decimal(str(round(spec.volume_min, 4)))
    v_max_dec = Decimal(str(round(spec.volume_max, 4)))
    v_step_dec = Decimal(str(round(spec.volume_step, 4)))

    target = min(v_rem_dec, v_target_dec)

    # If target is greater than or equal to remaining, close 100%
    if target >= v_rem_dec:
        return float(v_rem_dec), True

    lattice = (spec.volume_step_lattice or "ZERO_ORIGIN").upper()

    if lattice == "ZERO_ORIGIN":
        n = (target / v_step_dec).to_integral_value(rounding=ROUND_CEILING)
        v_derisk = n * v_step_dec
    elif lattice == "MIN_ORIGIN":
        if target <= v_min_dec:
            v_derisk = v_min_dec
        else:
            n = ((target - v_min_dec) / v_step_dec).to_integral_value(rounding=ROUND_CEILING)
            v_derisk = v_min_dec + n * v_step_dec
    else:
        # Fallback to zero origin
        n = (target / v_step_dec).to_integral_value(rounding=ROUND_CEILING)
        v_derisk = n * v_step_dec

    # Minimum volume constraint
    if v_derisk < v_min_dec:
        v_derisk = v_min_dec

    # Maximum volume chunking
    if v_derisk > v_max_dec:
        v_derisk = v_max_dec

    # Dust Position Prevention:
    # If partial close leaves residual < v_min, the remaining dust position
    # would be illegal and uncloseable on future steps. Liquidate 100% instead.
    residual = v_rem_dec - v_derisk
    if residual <= Decimal("0.0000") or residual < v_min_dec:
        return float(v_rem_dec), True

    v_final = min(v_derisk, v_rem_dec)
    is_full = (v_final >= v_rem_dec)
    return float(v_final), is_full


class SimulatedDeriskingEngine:
    """Deterministic simulated derisking executor."""

    @staticmethod
    async def plan_derisking(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        position_id: str,
        excess_exposure_units: float,
        spec: BrokerInstrumentSpecification,
    ) -> DeriskOrderPlan:
        """Plans exact liquidation order volume for an over-exposed position."""
        pos_stmt = select(Position).where(Position.id == position_id)
        pos = (await session.execute(pos_stmt)).scalar_one_or_none()
        if not pos or pos.status == "CLOSED":
            raise DeriskingError(f"Open position {position_id} not found")

        contract_size = float(spec.contract_size)
        target_lots = excess_exposure_units / contract_size if contract_size > 0 else 0.0

        order_vol, is_full = calculate_derisk_order_volume(
            v_remaining=float(pos.remaining_volume),
            v_target_reduction=target_lots,
            spec=spec,
        )

        close_side = "SELL" if pos.side.upper() == "BUY" else "BUY"
        residual = max(0.0, float(pos.remaining_volume) - order_vol)

        return DeriskOrderPlan(
            position_id=position_id,
            symbol=pos.symbol,
            close_side=close_side,
            target_reduction_lots=target_lots,
            order_volume_lots=order_vol,
            is_full_close=is_full,
            residual_volume_lots=residual,
        )

    @staticmethod
    async def execute_simulated_derisking(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        position_id: str,
        plan: DeriskOrderPlan,
        quote_bid: float,
        quote_ask: float,
        quote_timestamp: datetime,
        spec: BrokerInstrumentSpecification,
        policy: RiskPolicyConfig,
        commission_rate: float = 0.0,
        valuation_timestamp: Optional[datetime] = None,
        max_quote_staleness_seconds: float = 5.0,
    ) -> Position:
        """
        Executes deterministic local simulated liquidation.
        Validates quotes (fails closed on stale quotes) and updates position/settlement.
        """
        val_ts = valuation_timestamp or datetime.now(timezone.utc)

        # 1. Stale Quote Check
        try:
            validate_quote(
                bid=quote_bid,
                ask=quote_ask,
                quote_timestamp=quote_timestamp,
                valuation_timestamp=val_ts,
                max_staleness_seconds=max_quote_staleness_seconds,
            )
        except ValuationFeedError as e:
            # Stale quote during derisking trips administrative halt
            await PlatformRecoveryManager.trip_trigger(
                session=session,
                account_id=account_id,
                portfolio_id=portfolio_id,
                trigger_type="DERISKING_EXECUTION_FAILED",
                severity="HALT",
                fault_domain=TriggerFaultDomain.FEED_TRANSIENT.value,
                reason=f"Derisking aborted due to invalid/stale quote: {e}",
                is_administrative=True,
            )
            raise DeriskingError(f"Derisking quote validation failed: {e}")

        # 2. Executable Fill Price (Liquidating Long at Bid, Short at Ask)
        closing_px = quote_bid if plan.close_side == "SELL" else quote_ask

        # 3. Commission calculation
        commission = plan.order_volume_lots * float(spec.contract_size) * commission_rate

        # 4. Settle Position Tranche
        await OrderLifecycleService.settle_and_close_position(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            position_id=position_id,
            closing_price=closing_px,
            closed_volume=plan.order_volume_lots,
            spec=spec,
            policy=policy,
            commission_fee=commission,
        )

        pos_stmt = select(Position).where(Position.id == position_id)
        updated_pos = (await session.execute(pos_stmt)).scalar_one()
        return updated_pos
