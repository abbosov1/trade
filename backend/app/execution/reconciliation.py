"""
Phase 8: Authoritative Multi-Way Reconciliation Engine.
Cross-verifies paper orders, fill tranches, hedging positions, risk reservations,
financial trade settlements, and ledger hash chains.
Guarantees:
1. Invariant enforcement: Volume, status, risk, and cash totals must strictly reconcile.
2. Discrepancy protection: Any mismatch trips an emergency risk halt (ACCOUNTING_CORRUPTION domain)
   and creates an immutable ExecutionDiscrepancyReport.
3. Immutability: History is never silently recalculated or modified to hide discrepancies.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.execution import (
    ExecutionDiscrepancyReport,
    Fill,
    Order,
    Position,
    RiskReservation,
    TradeSettlement,
)
from backend.app.models.ledger import AccountLedgerEvent
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, TriggerFaultDomain
from backend.app.realtime.outbox_service import OutboxService


@dataclass
class DiscrepancyItem:
    """Individual discrepancy violation detected during reconciliation."""
    discrepancy_type: str
    severity: str
    entity_type: str
    entity_id: str
    expected_value: Any
    actual_value: Any
    details: str


@dataclass
class ReconciliationReport:
    """Consolidated multi-way audit report."""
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


class AuthoritativeReconciliationEngine:
    """
    Independent audit reconciliation engine for local paper execution.
    Detects any divergence between order intentions, execution fills, open/closed positions,
    in-flight risk reservations, and financial ledger postings.
    """

    @classmethod
    async def reconcile_portfolio(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        trip_halt_on_error: bool = True,
    ) -> ReconciliationReport:
        """
        Executes complete multi-way reconciliation across all simulated entities.
        """
        now_utc = datetime.now(timezone.utc)
        discrepancies: List[DiscrepancyItem] = []

        # 1. Load All Relevant Entities
        orders_stmt = select(Order).where(
            Order.account_id == account_id,
            Order.portfolio_id == portfolio_id
        )
        orders = list((await session.execute(orders_stmt)).scalars().all())

        fills_stmt = select(Fill).where(
            Fill.account_id == account_id,
            Fill.portfolio_id == portfolio_id
        )
        fills = list((await session.execute(fills_stmt)).scalars().all())

        positions_stmt = select(Position).where(
            Position.account_id == account_id,
            Position.portfolio_id == portfolio_id
        )
        positions = list((await session.execute(positions_stmt)).scalars().all())

        res_stmt = select(RiskReservation).where(
            RiskReservation.account_id == account_id,
            RiskReservation.portfolio_id == portfolio_id
        )
        reservations = list((await session.execute(res_stmt)).scalars().all())

        settlements_stmt = select(TradeSettlement).where(
            TradeSettlement.account_id == account_id,
            TradeSettlement.portfolio_id == portfolio_id
        )
        settlements = list((await session.execute(settlements_stmt)).scalars().all())

        ledger_stmt = select(AccountLedgerEvent).where(
            AccountLedgerEvent.account_id == account_id,
            AccountLedgerEvent.portfolio_id == portfolio_id
        ).order_by(AccountLedgerEvent.account_sequence_number.asc())
        ledger_events = list((await session.execute(ledger_stmt)).scalars().all())

        # Index Lookups
        fills_by_order: Dict[str, List[Fill]] = {}
        for f in fills:
            fills_by_order.setdefault(f.order_id, []).append(f)

        fills_by_position: Dict[str, List[Fill]] = {}
        for f in fills:
            fills_by_position.setdefault(f.position_id, []).append(f)

        settlements_by_position: Dict[str, List[TradeSettlement]] = {}
        for s in settlements:
            settlements_by_position.setdefault(s.position_id, []).append(s)

        reservations_by_order: Dict[str, RiskReservation] = {
            r.order_id: r for r in reservations
        }

        ledger_by_id: Dict[str, AccountLedgerEvent] = {
            le.id: le for le in ledger_events
        }

        # -------------------------------------------------------------
        # INVARIANT 1: Order Volume & Status Consistency
        # -------------------------------------------------------------
        for ord_item in orders:
            order_fills = fills_by_order.get(ord_item.id, [])
            sum_filled = round(sum(float(f.fill_volume) for f in order_fills), 4)
            order_filled = round(float(ord_item.filled_volume), 4)
            order_req = round(float(ord_item.requested_volume), 4)
            order_rem = round(float(ord_item.remaining_volume), 4)

            # Sum of fill tranches must match order filled volume
            if abs(sum_filled - order_filled) > 0.0001:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="ORDER_FILL_VOLUME_MISMATCH",
                    severity="CRITICAL",
                    entity_type="Order",
                    entity_id=ord_item.id,
                    expected_value=sum_filled,
                    actual_value=order_filled,
                    details=f"Order {ord_item.id} filled_volume {order_filled} != sum of fills {sum_filled}"
                ))

            # Requested minus filled must equal remaining (or 0 if order was conclusively cancelled/expired)
            if ord_item.status in ("CANCELLED", "EXPIRED", "REJECTED"):
                expected_rem = 0.0
            else:
                expected_rem = round(max(0.0, order_req - order_filled), 4)

            if abs(expected_rem - order_rem) > 0.0001:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="ORDER_REMAINING_VOLUME_MISMATCH",
                    severity="CRITICAL",
                    entity_type="Order",
                    entity_id=ord_item.id,
                    expected_value=expected_rem,
                    actual_value=order_rem,
                    details=f"Order {ord_item.id} remaining_volume {order_rem} != expected ({expected_rem})"
                ))

            # Terminal status invariant
            res = reservations_by_order.get(ord_item.id)
            if order_rem <= 0.0001 and ord_item.status not in ("FILLED", "CANCELLED", "EXPIRED", "REJECTED"):
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="ORDER_TERMINAL_STATUS_MISMATCH",
                    severity="CRITICAL",
                    entity_type="Order",
                    entity_id=ord_item.id,
                    expected_value="FILLED",
                    actual_value=ord_item.status,
                    details=f"Order {ord_item.id} has remaining_volume 0 but status is {ord_item.status}"
                ))

            if ord_item.status == "FILLED" and res and res.status != "CONSUMED":
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="RESERVATION_STATUS_MISMATCH",
                    severity="CRITICAL",
                    entity_type="RiskReservation",
                    entity_id=res.id,
                    expected_value="CONSUMED",
                    actual_value=res.status,
                    details=f"Order {ord_item.id} is FILLED but reservation {res.id} status is {res.status}"
                ))

            if ord_item.status in ("CANCELLED", "EXPIRED", "REJECTED"):
                if res and res.status not in ("RELEASED", "EXPIRED"):
                    discrepancies.append(DiscrepancyItem(
                        discrepancy_type="UNRELEASED_CANCELLED_RESERVATION",
                        severity="CRITICAL",
                        entity_type="RiskReservation",
                        entity_id=res.id,
                        expected_value="RELEASED",
                        actual_value=res.status,
                        details=f"Order {ord_item.id} cancelled/expired, but reservation {res.id} status is {res.status}"
                    ))

        # -------------------------------------------------------------
        # INVARIANT 2: Position Volume & Closure Consistency
        # -------------------------------------------------------------
        for pos in positions:
            pos_fills = fills_by_position.get(pos.id, [])
            pos_settlements = settlements_by_position.get(pos.id, [])

            sum_pos_fills = round(sum(float(f.fill_volume) for f in pos_fills), 4)
            sum_pos_closed = round(sum(float(s.closed_volume) for s in pos_settlements), 4)

            open_vol = round(float(pos.open_volume), 4)
            rem_vol = round(float(pos.remaining_volume), 4)

            # Open volume must equal sum of its fill tranches
            if abs(sum_pos_fills - open_vol) > 0.0001:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="POSITION_OPEN_VOLUME_MISMATCH",
                    severity="CRITICAL",
                    entity_type="Position",
                    entity_id=pos.id,
                    expected_value=sum_pos_fills,
                    actual_value=open_vol,
                    details=f"Position {pos.id} open_volume {open_vol} != sum of fills {sum_pos_fills}"
                ))

            # Remaining volume must equal open volume minus closed settlements
            expected_pos_rem = round(max(0.0, open_vol - sum_pos_closed), 4)
            if abs(expected_pos_rem - rem_vol) > 0.0001:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="POSITION_REMAINING_VOLUME_MISMATCH",
                    severity="CRITICAL",
                    entity_type="Position",
                    entity_id=pos.id,
                    expected_value=expected_pos_rem,
                    actual_value=rem_vol,
                    details=f"Position {pos.id} remaining_volume {rem_vol} != open ({open_vol}) - closed ({sum_pos_closed})"
                ))

            # Status consistency
            if rem_vol <= 0.0001 and pos.status != "CLOSED":
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="POSITION_STATUS_MISMATCH",
                    severity="CRITICAL",
                    entity_type="Position",
                    entity_id=pos.id,
                    expected_value="CLOSED",
                    actual_value=pos.status,
                    details=f"Position {pos.id} remaining_volume is 0 but status is {pos.status}"
                ))

        # -------------------------------------------------------------
        # INVARIANT 3: Trade Settlements & Financial Ledger Agreement
        # -------------------------------------------------------------
        for st in settlements:
            le = ledger_by_id.get(st.ledger_event_id)
            if not le:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="SETTLEMENT_UNLINKED_LEDGER_EVENT",
                    severity="CRITICAL",
                    entity_type="TradeSettlement",
                    entity_id=st.id,
                    expected_value=st.ledger_event_id,
                    actual_value=None,
                    details=f"Settlement {st.id} points to non-existent ledger event {st.ledger_event_id}"
                ))
            else:
                st_net = round(float(st.net_realized_pnl), 4)
                le_amt = round(float(le.signed_amount), 4)
                if abs(st_net - le_amt) > 0.0001:
                    discrepancies.append(DiscrepancyItem(
                        discrepancy_type="SETTLEMENT_LEDGER_AMOUNT_MISMATCH",
                        severity="CRITICAL",
                        entity_type="TradeSettlement",
                        entity_id=st.id,
                        expected_value=st_net,
                        actual_value=le_amt,
                        details=f"Settlement {st.id} net PnL ({st_net}) != ledger event amount ({le_amt})"
                    ))

        # -------------------------------------------------------------
        # INVARIANT 4: Ledger Event Hash Chain Integrity
        # -------------------------------------------------------------
        expected_prev_hash = "0" * 64
        expected_seq = 1
        for le in ledger_events:
            if le.account_sequence_number != expected_seq:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="LEDGER_SEQUENCE_GAP",
                    severity="CRITICAL",
                    entity_type="AccountLedgerEvent",
                    entity_id=le.id,
                    expected_value=expected_seq,
                    actual_value=le.account_sequence_number,
                    details=f"Ledger event sequence gap: expected {expected_seq}, found {le.account_sequence_number}"
                ))
            if le.prev_event_hash != expected_prev_hash:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="LEDGER_HASH_CHAIN_CORRUPTION",
                    severity="CRITICAL",
                    entity_type="AccountLedgerEvent",
                    entity_id=le.id,
                    expected_value=expected_prev_hash,
                    actual_value=le.prev_event_hash,
                    details=f"Ledger event {le.id} prev_event_hash broken"
                ))
            expected_prev_hash = le.event_hash
            expected_seq = le.account_sequence_number + 1

        # -------------------------------------------------------------
        # INVARIANT 5: Non-Negativity Constraints
        # -------------------------------------------------------------
        for ord_item in orders:
            if float(ord_item.requested_volume) < 0 or float(ord_item.remaining_volume) < 0:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="NEGATIVE_ORDER_VOLUME",
                    severity="CRITICAL",
                    entity_type="Order",
                    entity_id=ord_item.id,
                    expected_value=">= 0",
                    actual_value=float(ord_item.remaining_volume),
                    details=f"Negative order volume detected on {ord_item.id}"
                ))

        for res_item in reservations:
            if float(res_item.reserved_stop_risk) < 0 or float(res_item.reserved_margin) < 0:
                discrepancies.append(DiscrepancyItem(
                    discrepancy_type="NEGATIVE_RESERVATION_AMOUNT",
                    severity="CRITICAL",
                    entity_type="RiskReservation",
                    entity_id=res_item.id,
                    expected_value=">= 0",
                    actual_value=float(res_item.reserved_stop_risk),
                    details=f"Negative reservation amount on {res_item.id}"
                ))

        # -------------------------------------------------------------
        # REPORT & DISCREPANCY PERSISTENCE
        # -------------------------------------------------------------
        is_clean = len(discrepancies) == 0

        stream_id = f"execution:{account_id}"

        if not is_clean:
            # Persist Discrepancy Record
            disc_report = ExecutionDiscrepancyReport(
                id=str(uuid.uuid4()),
                account_id=account_id,
                portfolio_id=portfolio_id,
                discrepancy_type=discrepancies[0].discrepancy_type,
                severity="CRITICAL",
                affected_order_ids=[d.entity_id for d in discrepancies if d.entity_type == "Order"],
                affected_fill_ids=[d.entity_id for d in discrepancies if d.entity_type == "Fill"],
                affected_position_ids=[d.entity_id for d in discrepancies if d.entity_type == "Position"],
                affected_ledger_event_ids=[d.entity_id for d in discrepancies if d.entity_type == "AccountLedgerEvent"],
                details={"discrepancies": [asdict(d) for d in discrepancies]},
                is_resolved=False,
                reported_at=now_utc,
            )
            session.add(disc_report)

            # Trip Platform Emergency Halt if configured
            if trip_halt_on_error:
                await PlatformRecoveryManager.trip_trigger(
                    session=session,
                    account_id=account_id,
                    portfolio_id=portfolio_id,
                    trigger_type="RECONCILIATION_DISCREPANCY_FAULT",
                    severity="HALT",
                    fault_domain=TriggerFaultDomain.ACCOUNTING_CORRUPTION.value,
                    reason=f"Authoritative reconciliation failed: {len(discrepancies)} discrepancy violations detected.",
                    is_administrative=True,
                )

            # Publish outbox discrepancy event
            await OutboxService.record_event(
                session=session,
                event_type="ledger.discrepancy_detected",
                stream_id=stream_id,
                payload={
                    "account_id": account_id,
                    "portfolio_id": portfolio_id,
                    "discrepancy_count": len(discrepancies),
                    "discrepancies": [asdict(d) for d in discrepancies[:10]],
                },
                correlation_id=f"rec_disc_{now_utc.timestamp()}",
                source="LOCAL_SIMULATION",
                source_type="RECONCILIATION_ENGINE",
            )
        else:
            # Publish outbox reconciled event
            await OutboxService.record_event(
                session=session,
                event_type="ledger.reconciled",
                stream_id=stream_id,
                payload={
                    "account_id": account_id,
                    "portfolio_id": portfolio_id,
                    "status": "RECONCILED_CLEAN",
                    "orders_checked": len(orders),
                    "fills_checked": len(fills),
                    "positions_checked": len(positions),
                    "settlements_checked": len(settlements),
                    "ledger_events_checked": len(ledger_events),
                },
                correlation_id=f"rec_clean_{now_utc.timestamp()}",
                source="LOCAL_SIMULATION",
                source_type="RECONCILIATION_ENGINE",
            )

        await session.flush()

        return ReconciliationReport(
            account_id=account_id,
            portfolio_id=portfolio_id,
            is_reconciled=is_clean,
            checked_at=now_utc.isoformat(),
            discrepancies=[asdict(d) for d in discrepancies],
            orders_checked=len(orders),
            fills_checked=len(fills),
            positions_checked=len(positions),
            settlements_checked=len(settlements),
            ledger_events_checked=len(ledger_events),
        )
