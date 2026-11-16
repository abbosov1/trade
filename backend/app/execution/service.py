"""
Phase 8: High-Level Paper Execution Service & Lifecycle Orchestrator.
Orchestrates:
1. Candidate ingestion and idempotent paper order placement.
2. Market quote matching against eligible pending orders (causal latency validation).
3. Direction-specific fill calculation and atomic tranche commit via OrderLifecycleService.
4. Position closure and immutable financial ledger settlement.
5. Atomic emission of all required execution outbox events.
6. Execution analytics and mark-to-market valuation using executable liquidation sides.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.execution import (
    Fill,
    Order,
    Position,
    RiskReservation,
    TradeSettlement,
)
from backend.app.models.ledger import AccountLedgerEvent
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.order_lifecycle import OrderLifecycleService
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.quant.synthesis.models import TradeDecisionCandidate
from backend.app.realtime.outbox_service import OutboxService
from backend.app.execution.fill_model import FillCalculationResult, FillModel
from backend.app.execution.latency_model import LatencyModel
from backend.app.execution.paper_broker import LocalPaperBroker
from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.reconciliation import AuthoritativeReconciliationEngine, ReconciliationReport


class PaperExecutionService:
    """
    Central orchestration service for local paper execution.
    """

    @classmethod
    async def submit_candidate_order(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        candidate: TradeDecisionCandidate,
        policy: PaperExecutionPolicy,
        spec: BrokerInstrumentSpecification,
        quote_timestamp: Optional[datetime] = None,
    ) -> Tuple[Order, RiskReservation, bool]:
        """
        Dispatches a simulated paper order from an approved Phase 5 decision candidate.
        """
        correlation_id = LocalPaperBroker.generate_correlation_id(
            decision_id=candidate.decision_id,
            account_id=account_id,
            portfolio_id=portfolio_id
        )

        b = candidate.barrier_details
        s = getattr(candidate, "position_sizing", None) or getattr(candidate, "sizing_details", {})

        requested_vol = float(s.get("recommended_volume_lots", 0.01))
        entry_target = float(b.get("entry_reference_price", 0.0))
        sl_price = float(b.get("stop_loss_price", 0.0))
        tp_price = float(b.get("take_profit_price")) if b.get("take_profit_price") else None

        reserved_stop_risk = float(s.get("approved_monetary_risk_usd", 100.0))
        reserved_margin = float(s.get("margin_required_usd", 500.0))
        reserved_gross = float(s.get("gross_exposure_units", requested_vol * float(spec.contract_size)))
        reserved_net = float(s.get("net_exposure_units", requested_vol * float(spec.contract_size)))

        order, reservation, is_new = await LocalPaperBroker.dispatch_order_idempotent(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            symbol=candidate.symbol,
            side=candidate.direction.value,
            order_type="MARKET",
            requested_volume=requested_vol,
            entry_price_target=entry_target,
            stop_loss_price=sl_price,
            take_profit_price=tp_price,
            reserved_stop_risk=reserved_stop_risk,
            reserved_margin=reserved_margin,
            reserved_gross_units=reserved_gross,
            reserved_net_units=reserved_net,
            policy=policy,
            spec=spec,
            correlation_id=correlation_id,
            candidate=candidate,
            quote_timestamp=quote_timestamp,
        )

        if is_new:
            # Emit order.submitted event to transactional outbox
            stream_id = f"execution:{order.symbol}"
            await OutboxService.record_event(
                session=session,
                event_type="order.submitted",
                stream_id=stream_id,
                payload={
                    "order_id": order.id,
                    "account_id": account_id,
                    "portfolio_id": portfolio_id,
                    "symbol": order.symbol,
                    "side": order.side,
                    "order_type": order.order_type,
                    "requested_volume": float(order.requested_volume),
                    "entry_price_target": float(order.entry_price_target),
                    "stop_loss_price": float(order.stop_loss_price),
                    "take_profit_price": float(order.take_profit_price) if order.take_profit_price else None,
                    "eligible_execution_at": order.eligible_execution_at.isoformat() if order.eligible_execution_at else None,
                    "correlation_id": correlation_id,
                    "execution_mode": order.execution_mode,
                },
                correlation_id=correlation_id,
                source="LOCAL_SIMULATION",
                source_type="EXECUTION_ENGINE",
            )

        return order, reservation, is_new

    @classmethod
    async def process_market_quote(
        cls,
        session: AsyncSession,
        order_id: str,
        bid: float,
        ask: float,
        quote_timestamp: datetime,
        policy: PaperExecutionPolicy,
        spec: BrokerInstrumentSpecification,
        spread_points: Optional[float] = None,
        volatility_atr: Optional[float] = None,
        available_liquidity_lots: Optional[float] = None,
    ) -> Optional[Fill]:
        """
        Attempts to match an executable market quote against an open/pending order.
        Respects causal latency eligibility: rejects if quote arrived prior to eligibility.
        """
        # 1. Lock Order
        order_stmt = select(Order).where(Order.id == order_id).with_for_update()
        order = (await session.execute(order_stmt)).scalar_one_or_none()
        if not order:
            return None

        if order.status in ("FILLED", "CANCELLED", "EXPIRED", "REJECTED"):
            return None

        # 2. Causal Latency Timing Validation
        if order.eligible_execution_at:
            is_eligible, reason = LatencyModel.validate_quote_eligibility(
                quote_timestamp=quote_timestamp,
                eligible_execution_at=order.eligible_execution_at,
            )
            if not is_eligible:
                # Quote arrived before order eligibility; cannot execute causally
                return None

        # 3. Calculate Fill via Conservative FillModel
        fill_calc: FillCalculationResult = FillModel.calculate_entry_fill(
            side=order.side,
            bid=bid,
            ask=ask,
            requested_volume=float(order.remaining_volume),
            spread_points=spread_points,
            volatility_atr=volatility_atr,
            policy=policy,
            available_liquidity_lots=available_liquidity_lots,
        )

        if fill_calc.filled_volume <= 0.0001:
            return None

        # 4. Determine Tranche Index
        count_stmt = select(Fill).where(Fill.order_id == order_id)
        existing_fills = list((await session.execute(count_stmt)).scalars().all())
        tranche_index = len(existing_fills) + 1

        broker_exec_id = f"sim_fill_{order_id}_{tranche_index}_{uuid.uuid4().hex[:6]}"

        # Existing position lookup (if partially filled earlier)
        pos_id = existing_fills[0].position_id if existing_fills else None

        # 5. Process Fill Tranche atomically via OrderLifecycleService
        fill, position = await OrderLifecycleService.process_fill_tranche(
            session=session,
            account_id=order.account_id,
            portfolio_id=order.portfolio_id,
            order_id=order_id,
            tranche_index=tranche_index,
            fill_volume=fill_calc.filled_volume,
            fill_price=fill_calc.simulated_fill_price,
            spec=spec,
            commission_paid=fill_calc.commission_paid,
            broker_execution_id=broker_exec_id,
            position_id=pos_id,
        )

        stream_id = f"execution:{order.symbol}"

        # 6. Emit fill.tranche outbox event
        await OutboxService.record_event(
            session=session,
            event_type="fill.tranche",
            stream_id=stream_id,
            payload={
                "fill_id": fill.id,
                "order_id": order.id,
                "position_id": position.id,
                "tranche_index": tranche_index,
                "fill_volume": float(fill.fill_volume),
                "fill_price": float(fill.fill_price),
                "slippage_points": fill_calc.adverse_slippage_points,
                "commission_paid": float(fill.commission_paid),
                "committed_risk": float(fill.committed_tranche_risk),
                "is_complete": fill_calc.is_complete,
            },
            correlation_id=order.correlation_id,
            source="LOCAL_SIMULATION",
            source_type="EXECUTION_ENGINE",
        )

        # 7. Emit order state outbox event (partially_filled vs filled)
        order_event_type = "order.filled" if order.status == "FILLED" else "order.partially_filled"
        await OutboxService.record_event(
            session=session,
            event_type=order_event_type,
            stream_id=stream_id,
            payload={
                "order_id": order.id,
                "status": order.status,
                "filled_volume": float(order.filled_volume),
                "remaining_volume": float(order.remaining_volume),
                "closed_at": order.closed_at.isoformat() if order.closed_at else None,
            },
            correlation_id=order.correlation_id,
            source="LOCAL_SIMULATION",
            source_type="EXECUTION_ENGINE",
        )

        # 8. Emit position event (opened vs updated)
        pos_event_type = "position.opened" if tranche_index == 1 else "position.updated"
        await OutboxService.record_event(
            session=session,
            event_type=pos_event_type,
            stream_id=stream_id,
            payload={
                "position_id": position.id,
                "symbol": position.symbol,
                "side": position.side,
                "open_volume": float(position.open_volume),
                "remaining_volume": float(position.remaining_volume),
                "volume_weighted_entry_price": float(position.volume_weighted_entry_price),
                "status": position.status,
            },
            correlation_id=order.correlation_id,
            source="LOCAL_SIMULATION",
            source_type="EXECUTION_ENGINE",
        )

        await session.flush()
        return fill

    @classmethod
    async def close_position_simulated(
        cls,
        session: AsyncSession,
        position_id: str,
        bid: float,
        ask: float,
        spec: BrokerInstrumentSpecification,
        risk_policy: RiskPolicyConfig,
        exec_policy: PaperExecutionPolicy,
        volume_to_close: Optional[float] = None,
        is_gap: bool = False,
        gap_opening_quote: Optional[float] = None,
    ) -> TradeSettlement:
        """
        Closes an open position at executable liquidation price and posts ledger settlement.
        """
        pos_stmt = select(Position).where(Position.id == position_id).with_for_update()
        position = (await session.execute(pos_stmt)).scalar_one_or_none()
        if not position:
            raise ValueError(f"Position {position_id} not found.")

        close_vol = volume_to_close if volume_to_close is not None else float(position.remaining_volume)

        # Calculate liquidation fill
        fill_calc = FillModel.calculate_exit_fill(
            side=position.side,
            bid=bid,
            ask=ask,
            volume_to_close=close_vol,
            spread_points=ask - bid,
            volatility_atr=None,
            policy=exec_policy,
            is_gap=is_gap,
            gap_opening_quote=gap_opening_quote,
        )

        # Settle via OrderLifecycleService (immutable ledger event + settlement record)
        settlement = await OrderLifecycleService.settle_and_close_position(
            session=session,
            account_id=position.account_id,
            portfolio_id=position.portfolio_id,
            position_id=position_id,
            closing_price=fill_calc.simulated_fill_price,
            closed_volume=close_vol,
            spec=spec,
            policy=risk_policy,
            commission_fee=fill_calc.commission_paid,
            financing_swap=0.0,
            currency="USD",
            fx_rate=1.0,
        )

        stream_id = f"execution:{position.symbol}"

        # Emit position.closed outbox event
        await OutboxService.record_event(
            session=session,
            event_type="position.closed",
            stream_id=stream_id,
            payload={
                "position_id": position.id,
                "settlement_id": settlement.id,
                "ledger_event_id": settlement.ledger_event_id,
                "closed_volume": float(settlement.closed_volume),
                "closing_price": float(settlement.closing_price),
                "gross_realized_pnl": float(settlement.gross_realized_pnl),
                "net_realized_pnl": float(settlement.net_realized_pnl),
                "commission_paid": float(settlement.total_commission),
                "position_status": position.status,
            },
            correlation_id=f"close_{position.id}",
            source="LOCAL_SIMULATION",
            source_type="EXECUTION_ENGINE",
        )

        await session.flush()
        return settlement

    @classmethod
    async def cancel_order(
        cls,
        session: AsyncSession,
        order_id: str,
        reason: str = "CANCELLED",
    ) -> Order:
        """
        Cancels or expires a paper order and releases remaining reservations.
        """
        order_stmt = select(Order).where(Order.id == order_id).with_for_update()
        order = (await session.execute(order_stmt)).scalar_one_or_none()
        if not order:
            raise ValueError(f"Order {order_id} not found.")

        cancelled = await OrderLifecycleService.cancel_or_expire_order(
            session=session,
            account_id=order.account_id,
            portfolio_id=order.portfolio_id,
            order_id=order_id,
            reason=reason,
        )

        stream_id = f"execution:{order.symbol}"
        event_type = "order.cancelled" if reason.upper() == "CANCELLED" else "order.expired"

        await OutboxService.record_event(
            session=session,
            event_type=event_type,
            stream_id=stream_id,
            payload={
                "order_id": order.id,
                "status": order.status,
                "reason": reason,
                "closed_at": order.closed_at.isoformat() if order.closed_at else None,
            },
            correlation_id=order.correlation_id,
            source="LOCAL_SIMULATION",
            source_type="EXECUTION_ENGINE",
        )

        await session.flush()
        return cancelled

    @classmethod
    async def calculate_mark_to_market(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        current_bid: float,
        current_ask: float,
        spec: BrokerInstrumentSpecification,
    ) -> Dict[str, Any]:
        """
        Computes accurate mark-to-market valuation for all open positions using liquidation executable sides:
        - Longs valued at Bid
        - Shorts valued at Ask
        """
        pos_stmt = select(Position).where(
            Position.account_id == account_id,
            Position.portfolio_id == portfolio_id,
            Position.status.in_(["OPEN", "PARTIALLY_CLOSED"])
        )
        positions = list((await session.execute(pos_stmt)).scalars().all())

        contract_size = float(spec.contract_size)
        total_unrealized_pnl = 0.0
        used_margin = 0.0
        gross_exposure_oz = 0.0
        net_exposure_oz = 0.0

        for pos in positions:
            rem_vol = float(pos.remaining_volume)
            vwap = float(pos.volume_weighted_entry_price)
            oz = rem_vol * contract_size
            gross_exposure_oz += oz

            if pos.side.upper() == "BUY":
                # Long: liquidated at Bid
                pnl = (current_bid - vwap) * oz
                net_exposure_oz += oz
                margin = (vwap * oz) * float(spec.margin_initial)
            else:
                # Short: liquidated at Ask
                pnl = (vwap - current_ask) * oz
                net_exposure_oz -= oz
                margin = (vwap * oz) * float(spec.margin_initial)

            total_unrealized_pnl += pnl
            used_margin += margin

        # Ledger cash balance calculation
        ledger_stmt = select(AccountLedgerEvent).where(
            AccountLedgerEvent.account_id == account_id,
            AccountLedgerEvent.portfolio_id == portfolio_id
        )
        ledger_events = list((await session.execute(ledger_stmt)).scalars().all())
        cash_balance = sum(float(le.signed_amount) for le in ledger_events)

        equity = cash_balance + total_unrealized_pnl
        free_margin = max(0.0, equity - used_margin)

        return {
            "account_id": account_id,
            "portfolio_id": portfolio_id,
            "cash_balance": round(cash_balance, 2),
            "unrealized_pnl": round(total_unrealized_pnl, 2),
            "equity": round(equity, 2),
            "used_margin": round(used_margin, 2),
            "free_margin": round(free_margin, 2),
            "open_positions_count": len(positions),
            "gross_exposure_oz": round(gross_exposure_oz, 2),
            "net_exposure_oz": round(net_exposure_oz, 2),
            "valuation_timestamp": datetime.now(timezone.utc).isoformat(),
        }

    @classmethod
    async def get_execution_analytics(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
    ) -> Dict[str, Any]:
        """
        Computes execution performance and quality metrics across orders, fills, and settlements.
        Strict governance: Returns METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS when observations < 30.
        """
        # Settlements
        settle_stmt = select(TradeSettlement).where(
            TradeSettlement.account_id == account_id,
            TradeSettlement.portfolio_id == portfolio_id
        ).order_by(TradeSettlement.settled_at.asc())
        settlements = list((await session.execute(settle_stmt)).scalars().all())

        # Orders
        orders_stmt = select(Order).where(
            Order.account_id == account_id,
            Order.portfolio_id == portfolio_id
        )
        orders = list((await session.execute(orders_stmt)).scalars().all())

        # Fills
        fills_stmt = select(Fill).where(
            Fill.account_id == account_id,
            Fill.portfolio_id == portfolio_id
        )
        fills = list((await session.execute(fills_stmt)).scalars().all())

        total_orders = len(orders)
        filled_orders = sum(1 for o in orders if o.status == "FILLED")
        partially_filled = sum(1 for o in orders if o.status == "PARTIALLY_FILLED")
        cancelled_orders = sum(1 for o in orders if o.status in ("CANCELLED", "EXPIRED"))
        rejected_orders = sum(1 for o in orders if o.status == "REJECTED")

        total_requested_vol = sum(float(o.requested_volume) for o in orders)
        total_filled_vol = sum(float(o.filled_volume) for o in orders)
        fill_ratio = (total_filled_vol / total_requested_vol) if total_requested_vol > 0 else 0.0

        # Latency statistics
        latencies = [float(o.simulated_latency_ms) for o in orders if o.simulated_latency_ms is not None]
        avg_latency_ms = (sum(latencies) / len(latencies)) if latencies else 0.0

        # Financial returns
        pnls = [float(s.net_realized_pnl) for s in settlements]
        gross_pnl = sum(float(s.gross_realized_pnl) for s in settlements)
        total_commissions = sum(float(s.total_commission) for s in settlements) + sum(float(f.commission_paid) for f in fills)
        net_pnl = sum(pnls)

        winning_trades = sum(1 for p in pnls if p > 0)
        losing_trades = sum(1 for p in pnls if p < 0)
        win_rate = (winning_trades / len(pnls)) if pnls else 0.0

        # Drawdown calculation
        cumulative_pnl = 0.0
        peak = 0.0
        max_drawdown = 0.0
        for p in pnls:
            cumulative_pnl += p
            if cumulative_pnl > peak:
                peak = cumulative_pnl
            dd = peak - cumulative_pnl
            if dd > max_drawdown:
                max_drawdown = dd

        # Risk-adjusted return governance requirement: require >= 30 observations
        if len(pnls) < 30:
            sharpe_metric = "METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS"
        else:
            mean_return = sum(pnls) / len(pnls)
            var_return = sum((p - mean_return) ** 2 for p in pnls) / (len(pnls) - 1)
            std_return = math.sqrt(var_return) if var_return > 0 else 0.0
            sharpe_metric = round((mean_return / std_return), 4) if std_return > 0 else "0.0"

        return {
            "account_id": account_id,
            "portfolio_id": portfolio_id,
            "total_orders": total_orders,
            "filled_orders": filled_orders,
            "partially_filled_orders": partially_filled,
            "cancelled_orders": cancelled_orders,
            "rejected_orders": rejected_orders,
            "fill_ratio": round(fill_ratio, 4),
            "total_requested_lots": round(total_requested_vol, 4),
            "total_filled_lots": round(total_filled_vol, 4),
            "settled_trades_count": len(settlements),
            "winning_trades": winning_trades,
            "losing_trades": losing_trades,
            "win_rate": round(win_rate, 4),
            "gross_realized_pnl": round(gross_pnl, 2),
            "total_commissions": round(total_commissions, 2),
            "net_realized_pnl": round(net_pnl, 2),
            "max_drawdown_usd": round(max_drawdown, 2),
            "average_simulated_latency_ms": round(avg_latency_ms, 2),
            "risk_adjusted_performance": sharpe_metric,
            "execution_mode": "LOCAL_SIMULATION_ONLY",
        }
