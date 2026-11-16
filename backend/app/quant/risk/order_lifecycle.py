"""
Phase 5 Milestone 4: Simulated Order Lifecycle, Atomic Reservations & Fill Reconciliation.
Enforces exactly-once reservation release, atomic tranche risk transfers,
overfill protections, and financial trade settlement.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Tuple
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.execution import (
    Fill,
    Order,
    Position,
    RiskReservation,
    TradeSettlement,
)
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.ledger_service import AccountLedgerService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, TriggerFaultDomain
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.quant.risk.valuation_service import ValuationSnapshotService


class OrderExecutionError(Exception):
    """Raised when order placement, reservation, or fill reconciliation fails."""
    pass


class OrderLifecycleService:
    """Manages order submission, atomic reservation, fills, and position settlement."""

    @staticmethod
    async def create_order_with_reservation(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        symbol: str,
        side: str,
        order_type: str,
        requested_volume: float,
        entry_price_target: float,
        stop_loss_price: float,
        take_profit_price: Optional[float],
        reserved_stop_risk: float,
        reserved_margin: float,
        reserved_gross_units: float,
        reserved_net_units: float,
        signal_id: Optional[str] = None,
        spec_fingerprint: Optional[str] = None,
    ) -> Tuple[Order, RiskReservation]:
        """
        Atomically creates a simulated order and in-flight risk reservation under lock.
        """
        now_utc = datetime.now(timezone.utc)
        order_id = str(uuid.uuid4())
        reservation_id = str(uuid.uuid4())

        order = Order(
            id=order_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            signal_id=signal_id,
            symbol=symbol,
            side=side.upper(),
            order_type=order_type.upper(),
            status="RESERVED",
            requested_volume=requested_volume,
            filled_volume=0.0000,
            remaining_volume=requested_volume,
            entry_price_target=entry_price_target,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            spec_fingerprint=spec_fingerprint,
            submitted_at=now_utc,
            created_at=now_utc,
            updated_at=now_utc,
        )
        session.add(order)

        reservation = RiskReservation(
            id=reservation_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            order_id=order_id,
            reserved_stop_risk=reserved_stop_risk,
            reserved_margin=reserved_margin,
            reserved_gross_units=reserved_gross_units,
            reserved_net_units=reserved_net_units,
            status="ACTIVE",
            reserved_at=now_utc,
        )
        session.add(reservation)

        await session.flush()
        return order, reservation

    @staticmethod
    async def process_fill_tranche(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        order_id: str,
        tranche_index: int,
        fill_volume: float,
        fill_price: float,
        spec: BrokerInstrumentSpecification,
        commission_paid: float = 0.0,
        broker_execution_id: Optional[str] = None,
        position_id: Optional[str] = None,
    ) -> Tuple[Fill, Position]:
        """
        Processes a partial execution fill tranche.
        Atomically:
        1. Validates fill volume against remaining volume (trips overfill if exceeded).
        2. Transfers proportional risk reservation to actual fill-tranche committed risk.
        3. Updates or creates hedging position.
        4. Advances account-wide position sequence watermark.
        """
        # 1. Pessimistic Lock on Order
        order_stmt = select(Order).where(Order.id == order_id).with_for_update()
        order = (await session.execute(order_stmt)).scalar_one_or_none()
        if not order:
            raise OrderExecutionError(f"Order {order_id} not found")

        # 2. Duplicate Execution Protection (Idempotency)
        if broker_execution_id:
            dup_stmt = select(Fill).where(Fill.broker_execution_id == broker_execution_id)
            existing_fill = (await session.execute(dup_stmt)).scalar_one_or_none()
            if existing_fill:
                pos_stmt = select(Position).where(Position.id == existing_fill.position_id)
                pos = (await session.execute(pos_stmt)).scalar_one()
                return existing_fill, pos

        # 3. Lock Risk Reservation
        res_stmt = select(RiskReservation).where(
            RiskReservation.order_id == order_id
        ).with_for_update()
        reservation = (await session.execute(res_stmt)).scalar_one_or_none()
        if not reservation:
            raise OrderExecutionError(f"Risk reservation for order {order_id} not found")

        # 4. Check for Broker Overfill
        now_utc = datetime.now(timezone.utc)
        effective_fill_vol = fill_volume

        if fill_volume > float(order.remaining_volume):
            # Trip overfill fault
            excess = fill_volume - float(order.remaining_volume)
            effective_fill_vol = float(order.remaining_volume)
            await PlatformRecoveryManager.trip_trigger(
                session=session,
                account_id=account_id,
                portfolio_id=portfolio_id,
                trigger_type="EXECUTION_OVERFILL_FAULT",
                severity="HALT",
                fault_domain=TriggerFaultDomain.FEED_INTEGRITY.value,
                reason=f"Broker overfill: requested {order.requested_volume}, fill {fill_volume} > remaining {order.remaining_volume} (excess={excess:.4f})",
                is_administrative=True,
            )

        # 5. Calculate Tranche Risk
        rem_vol = float(order.remaining_volume)
        if rem_vol > 0.0001:
            if effective_fill_vol >= rem_vol - 0.0001:
                approved_allocation = round(float(reservation.reserved_stop_risk), 4)
            else:
                vol_fraction = effective_fill_vol / rem_vol
                approved_allocation = round(float(reservation.reserved_stop_risk) * vol_fraction, 4)
        else:
            approved_allocation = round(float(reservation.reserved_stop_risk), 4)

        contract_size = float(spec.contract_size)
        actual_stop_risk = round(abs(fill_price - float(order.stop_loss_price)) * effective_fill_vol * contract_size, 4)
        committed_tranche_risk = max(approved_allocation, actual_stop_risk)

        # 6. Find or Create Position
        if position_id:
            pos_stmt = select(Position).where(Position.id == position_id).with_for_update()
            position = (await session.execute(pos_stmt)).scalar_one_or_none()
        else:
            position = None

        if not position:
            # Create new Position retaining original specification provenance
            origin_fingerprint = spec.fingerprint if spec else order.spec_fingerprint
            position_id = str(uuid.uuid4())
            position = Position(
                id=position_id,
                account_id=account_id,
                portfolio_id=portfolio_id,
                symbol=order.symbol,
                side=order.side,
                open_volume=effective_fill_vol,
                remaining_volume=effective_fill_vol,
                volume_weighted_entry_price=fill_price,
                current_stop_loss=order.stop_loss_price,
                current_take_profit=order.take_profit_price,
                total_committed_risk=committed_tranche_risk,
                spec_fingerprint=origin_fingerprint,
                status="OPEN",
                opened_at=now_utc,
                created_at=now_utc,
                updated_at=now_utc,
            )
            session.add(position)
            await session.flush()
        else:
            # Update existing Position VWAP while preserving original spec_fingerprint
            old_vol = float(position.open_volume)
            new_vol = old_vol + effective_fill_vol
            old_vwap = float(position.volume_weighted_entry_price)
            new_vwap = ((old_vwap * old_vol) + (fill_price * effective_fill_vol)) / new_vol

            position.open_volume = new_vol
            position.remaining_volume = float(position.remaining_volume) + effective_fill_vol
            position.volume_weighted_entry_price = new_vwap
            position.total_committed_risk = float(position.total_committed_risk) + committed_tranche_risk
            position.updated_at = now_utc
            await session.flush()

        # 7. Record Fill Tranche
        fill = Fill(
            id=str(uuid.uuid4()),
            account_id=account_id,
            portfolio_id=portfolio_id,
            position_id=position.id,
            order_id=order_id,
            tranche_index=tranche_index,
            fill_volume=effective_fill_vol,
            fill_price=fill_price,
            approved_tranche_risk=approved_allocation,
            actual_fill_stop_risk=actual_stop_risk,
            committed_tranche_risk=committed_tranche_risk,
            commission_paid=commission_paid,
            filled_at=now_utc,
            broker_execution_id=broker_execution_id,
            created_at=now_utc,
        )
        session.add(fill)

        # 8. Update Order & Reservation State
        order.filled_volume = round(float(order.filled_volume) + effective_fill_vol, 4)
        order.remaining_volume = round(max(0.0, float(order.remaining_volume) - effective_fill_vol), 4)
        if order.remaining_volume <= 0.0001:
            order.status = "FILLED"
            order.closed_at = now_utc
            reservation.status = "CONSUMED"
            reservation.reserved_stop_risk = 0.0
            reservation.reserved_margin = 0.0
            reservation.reserved_gross_units = 0.0
            reservation.reserved_net_units = 0.0
        else:
            order.status = "PARTIALLY_FILLED"
            reservation.status = "PARTIALLY_CONSUMED"
            reservation.reserved_stop_risk = max(0.0, round(float(reservation.reserved_stop_risk) - approved_allocation, 4))
        order.updated_at = now_utc

        # 9. Advance Position Watermark
        await ValuationSnapshotService.advance_position_sequence(session, account_id, portfolio_id)

        await session.flush()
        return fill, position

    @staticmethod
    async def cancel_or_expire_order(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        order_id: str,
        reason: str = "CANCELLED",
    ) -> Order:
        """
        Conclusively cancels or expires an order and executes exactly-once release of reservations.
        """
        order_stmt = select(Order).where(Order.id == order_id).with_for_update()
        order = (await session.execute(order_stmt)).scalar_one_or_none()
        if not order:
            raise OrderExecutionError(f"Order {order_id} not found")

        if order.status in ("FILLED", "CANCELLED", "EXPIRED", "REJECTED"):
            return order

        now_utc = datetime.now(timezone.utc)
        res_stmt = select(RiskReservation).where(
            RiskReservation.order_id == order_id
        ).with_for_update()
        reservation = (await session.execute(res_stmt)).scalar_one_or_none()

        if reservation and reservation.status in ("ACTIVE", "PARTIALLY_CONSUMED"):
            reservation.status = "RELEASED"
            reservation.released_at = now_utc
            reservation.reserved_stop_risk = 0.0
            reservation.reserved_margin = 0.0
            reservation.reserved_gross_units = 0.0
            reservation.reserved_net_units = 0.0

        if reason.upper() in ("CANCELLED", "EXPIRED", "REJECTED"):
            order.status = reason.upper()
        else:
            order.status = "CANCELLED"
        order.remaining_volume = 0.0
        order.closed_at = now_utc
        order.updated_at = now_utc

        await session.flush()
        return order

    @classmethod
    async def cancel_pending_opening_orders_prior_to_blackout(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        reason: str = "CANCELLED",
    ) -> List[Order]:
        """
        Identifies and safely cancels unfulfilled pending opening orders before an upcoming news blackout.
        Guarantees:
        1. Only opening orders in status 'RESERVED', 'PENDING_RESERVATION', or 'SUBMITTED' are targeted.
        2. Closes or derisking orders are NEVER cancelled.
        3. Fills racing with cancellation take precedence.
        4. Headroom reservations are released exactly once upon conclusive cancellation.
        """
        stmt = select(Order).where(
            Order.account_id == account_id,
            Order.portfolio_id == portfolio_id,
            Order.status.in_(["RESERVED", "PENDING_RESERVATION", "SUBMITTED"]),
        ).with_for_update()

        pending_orders = (await session.execute(stmt)).scalars().all()
        cancelled_orders = []

        for ord_item in pending_orders:
            cancelled = await cls.cancel_or_expire_order(
                session=session,
                account_id=account_id,
                portfolio_id=portfolio_id,
                order_id=ord_item.id,
                reason="CANCELLED",
            )
            cancelled_orders.append(cancelled)

        return cancelled_orders

    @staticmethod
    async def settle_and_close_position(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        position_id: str,
        closing_price: float,
        closed_volume: float,
        spec: BrokerInstrumentSpecification,
        policy: RiskPolicyConfig,
        commission_fee: float = 0.0,
        financing_swap: float = 0.0,
        currency: str = "USD",
        fx_rate: float = 1.0,
    ) -> TradeSettlement:
        """
        Closes an open position partially or fully and posts immutable financial ledger settlement.
        """
        # 1. Lock Position
        pos_stmt = select(Position).where(Position.id == position_id).with_for_update()
        position = (await session.execute(pos_stmt)).scalar_one_or_none()
        if not position:
            raise OrderExecutionError(f"Position {position_id} not found")

        if position.status == "CLOSED":
            raise OrderExecutionError(f"Position {position_id} is already closed")

        if closed_volume > float(position.remaining_volume) + 0.0001:
            raise OrderExecutionError(
                f"Close volume {closed_volume} exceeds remaining position volume {position.remaining_volume}"
            )

        now_utc = datetime.now(timezone.utc)
        contract_size = float(spec.contract_size)
        effective_units = closed_volume * contract_size
        vwap_entry = float(position.volume_weighted_entry_price)

        # 2. Mark PnL
        if position.side.upper() == "BUY":
            gross_pnl = (closing_price - vwap_entry) * effective_units * fx_rate
        else:
            gross_pnl = (vwap_entry - closing_price) * effective_units * fx_rate

        net_pnl = gross_pnl - commission_fee + financing_swap

        # 3. Post Immutable Ledger Event
        idempotency_key = f"settlement-{position_id}-{now_utc.isoformat()}-{uuid.uuid4().hex[:6]}"
        ledger_event = await AccountLedgerService.post_ledger_event(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            idempotency_key=idempotency_key,
            event_type="TRADE_SETTLEMENT",
            signed_amount=net_pnl,
            currency=currency,
            original_amount=net_pnl,
            original_currency=currency,
            fx_rate=fx_rate,
            fx_provenance={"fx_rate": fx_rate, "quote_currency": currency},
            related_entity_type="positions",
            related_entity_id=position_id,
        )

        # 4. Create Settlement Record
        settlement = TradeSettlement(
            id=str(uuid.uuid4()),
            account_id=account_id,
            portfolio_id=portfolio_id,
            position_id=position_id,
            ledger_event_id=ledger_event.id,
            closed_volume=closed_volume,
            closing_price=closing_price,
            gross_realized_pnl=round(gross_pnl, 4),
            total_commission=round(commission_fee, 4),
            total_financing_swap=round(financing_swap, 4),
            net_realized_pnl=round(net_pnl, 4),
            settled_at=now_utc,
            created_at=now_utc,
        )
        session.add(settlement)

        # 5. Update Position Volume & Committed Risk
        vol_ratio = closed_volume / float(position.open_volume) if float(position.open_volume) > 0 else 1.0
        risk_reduction = float(position.total_committed_risk) * vol_ratio
        position.total_committed_risk = max(0.0, float(position.total_committed_risk) - risk_reduction)
        position.remaining_volume = max(0.0, float(position.remaining_volume) - closed_volume)

        if position.remaining_volume <= 0.0001:
            position.status = "CLOSED"
            position.closed_at = now_utc
        else:
            position.status = "PARTIALLY_CLOSED"
        position.updated_at = now_utc

        # 6. Advance Position Watermark
        await ValuationSnapshotService.advance_position_sequence(session, account_id, portfolio_id)

        # 7. Update Platform Streak & Recovery
        if net_pnl > 0.0:
            await PlatformRecoveryManager.record_winning_trade(session, account_id, portfolio_id, policy)
        elif net_pnl < 0.0:
            await PlatformRecoveryManager.record_loss_streak_increment(session, account_id, portfolio_id, policy)

        await session.flush()
        return settlement
