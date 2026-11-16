"""
Phase 8: Realistic Local Paper Execution API.
Endpoints for simulated order dispatch, cancellation, fill inspection,
position management, mark-to-market valuation, reconciliation, and analytics.
All operations are strictly internal and local; live trading is completely disabled.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_current_active_user, get_db
from backend.app.core.config import settings
from backend.app.core.instruments import get_instrument_spec
from backend.app.execution.paper_broker import LocalPaperBroker, PaperBrokerAdmissionError, PaperBrokerSafetyError
from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.reconciliation import AuthoritativeReconciliationEngine
from backend.app.execution.schemas import (
    ClosePositionRequest,
    DispatchPaperOrderRequest,
    ExecutionAnalyticsResponse,
    FillTrancheResponse,
    PaperOrderResponse,
    ReconciliationResponse,
    SimulatedPositionResponse,
)
from backend.app.execution.service import PaperExecutionService
from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import (
    ExecutionDiscrepancyReport,
    Fill,
    Order,
    Position,
)
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.risk_policy import RiskPolicyConfig

router = APIRouter(prefix="/execution", tags=["Phase 8 Paper Execution & Ledger Reconciliation"])

# Default versioned execution policy singleton
DEFAULT_EXECUTION_POLICY = PaperExecutionPolicy()


def get_default_broker_spec(symbol: str = "XAUUSD") -> BrokerInstrumentSpecification:
    """Helper constructing authoritative instrument specification."""
    return BrokerInstrumentSpecification(
        symbol=symbol,
        broker_name="LocalPaperSimulator",
        server="PaperServer",
        retrieval_timestamp=datetime.now(timezone.utc),
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        contract_size=100.0,
        volume_min=0.01,
        volume_max=50.0,
        volume_step=0.01,
        stops_level=10,
        margin_initial=0.05,
    )


async def get_or_create_user_account_portfolio(
    session: AsyncSession,
    user: User
) -> Tuple[str, str]:
    """Ensures an authenticated user has an active paper Account and Portfolio."""
    stmt = select(Account).where(Account.user_id == user.id)
    acc = (await session.execute(stmt)).scalar_one_or_none()
    if not acc:
        acc_id = f"acc_{user.id[:8]}"
        acc = Account(
            id=acc_id,
            user_id=user.id,
            account_number=f"ACCT-{user.id[:8]}",
            currency="USD",
            environment="paper",
            status="ACTIVE",
        )
        session.add(acc)
        await session.flush()

    port_stmt = select(Portfolio).where(Portfolio.account_id == acc.id)
    port = (await session.execute(port_stmt)).scalar_one_or_none()
    if not port:
        port_id = f"port_{acc.id[:8]}"
        port = Portfolio(
            id=port_id,
            account_id=acc.id,
            name="Default Portfolio",
            status="ACTIVE",
        )
        session.add(port)
        await session.flush()

    return acc.id, port.id


@router.get("/policy", response_model=Dict[str, Any])
async def get_execution_policy(
    current_user: User = Depends(get_current_active_user)
):
    """Returns the active versioned paper execution policy and canonical fingerprint."""
    return {
        "version": DEFAULT_EXECUTION_POLICY.version,
        "status": DEFAULT_EXECUTION_POLICY.status,
        "fingerprint": DEFAULT_EXECUTION_POLICY.compute_fingerprint(),
        "is_production_approved": DEFAULT_EXECUTION_POLICY.is_production_approved,
        "min_latency_ms": DEFAULT_EXECUTION_POLICY.min_latency_ms,
        "max_latency_ms": DEFAULT_EXECUTION_POLICY.max_latency_ms,
        "default_latency_ms": DEFAULT_EXECUTION_POLICY.default_latency_ms,
        "fixed_slippage_points": DEFAULT_EXECUTION_POLICY.fixed_slippage_points,
        "commission_per_lot": DEFAULT_EXECUTION_POLICY.commission_per_lot,
        "max_quote_staleness_seconds": DEFAULT_EXECUTION_POLICY.max_quote_staleness_seconds,
        "execution_mode": "LOCAL_SIMULATION_ONLY",
    }


@router.post("/orders", response_model=PaperOrderResponse, status_code=status.HTTP_201_CREATED)
async def dispatch_paper_order(
    req: DispatchPaperOrderRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Submits a simulated paper order.
    Enforces local paper mode only, admission validations, and creates in-flight risk reservations.
    """
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    spec = get_default_broker_spec(req.symbol)
    now_utc = datetime.now(timezone.utc)

    correlation_id = f"manual_{acc_id}_{now_utc.timestamp()}"

    try:
        order, reservation, is_new = await LocalPaperBroker.dispatch_order_idempotent(
            session=db,
            account_id=acc_id,
            portfolio_id=port_id,
            symbol=req.symbol.upper(),
            side=req.side.upper(),
            order_type="MARKET",
            requested_volume=req.requested_volume,
            entry_price_target=req.entry_price_target,
            stop_loss_price=req.stop_loss_price,
            take_profit_price=req.take_profit_price,
            reserved_stop_risk=req.reserved_stop_risk,
            reserved_margin=req.reserved_margin,
            reserved_gross_units=req.requested_volume * float(spec.contract_size),
            reserved_net_units=req.requested_volume * float(spec.contract_size),
            policy=DEFAULT_EXECUTION_POLICY,
            spec=spec,
            correlation_id=correlation_id,
            quote_timestamp=now_utc,
        )
        await db.commit()
        await db.refresh(order)
        return order
    except (PaperBrokerAdmissionError, PaperBrokerSafetyError) as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)
        )


@router.get("/orders", response_model=List[PaperOrderResponse])
async def list_paper_orders(
    symbol: Optional[str] = Query(default=None),
    order_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, le=200),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Lists chronological paper orders for the active user."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)

    stmt = select(Order).where(
        Order.account_id == acc_id,
        Order.portfolio_id == port_id
    )
    if symbol:
        stmt = stmt.where(Order.symbol == symbol.upper())
    if order_status:
        stmt = stmt.where(Order.status == order_status.upper())

    stmt = stmt.order_by(desc(Order.created_at)).limit(limit)
    orders = list((await db.execute(stmt)).scalars().all())
    return orders


@router.get("/orders/{order_id}", response_model=PaperOrderResponse)
async def get_paper_order(
    order_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetches details of a specific paper order."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    stmt = select(Order).where(
        Order.id == order_id,
        Order.account_id == acc_id,
        Order.portfolio_id == port_id
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order '{order_id}' not found."
        )
    return order


@router.get("/orders/{order_id}/fills", response_model=List[FillTrancheResponse])
async def get_order_fills(
    order_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetches all fill tranches executed for a specific order."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    stmt = select(Fill).where(
        Fill.order_id == order_id,
        Fill.account_id == acc_id,
        Fill.portfolio_id == port_id
    ).order_by(Fill.tranche_index.asc())
    fills = list((await db.execute(stmt)).scalars().all())
    return fills


@router.post("/orders/{order_id}/cancel", response_model=PaperOrderResponse)
async def cancel_paper_order(
    order_id: str,
    reason: str = Query(default="CANCELLED"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancels a pending paper order and releases associated risk reservations."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    try:
        cancelled = await PaperExecutionService.cancel_order(
            session=db,
            order_id=order_id,
            reason=reason,
        )
        await db.commit()
        await db.refresh(cancelled)
        return cancelled
    except Exception as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)
        )


@router.get("/positions", response_model=List[SimulatedPositionResponse])
async def list_simulated_positions(
    symbol: Optional[str] = Query(default=None),
    position_status: Optional[str] = Query(default="OPEN", alias="status"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Lists simulated paper positions."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    stmt = select(Position).where(
        Position.account_id == acc_id,
        Position.portfolio_id == port_id
    )
    if symbol:
        stmt = stmt.where(Position.symbol == symbol.upper())
    if position_status:
        stmt = stmt.where(Position.status == position_status.upper())

    stmt = stmt.order_by(desc(Position.opened_at))
    positions = list((await db.execute(stmt)).scalars().all())
    return positions


@router.get("/positions/{position_id}", response_model=SimulatedPositionResponse)
async def get_simulated_position(
    position_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetches details of a specific simulated position."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    stmt = select(Position).where(
        Position.id == position_id,
        Position.account_id == acc_id,
        Position.portfolio_id == port_id
    )
    position = (await db.execute(stmt)).scalar_one_or_none()
    if not position:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Position '{position_id}' not found."
        )
    return position


@router.post("/positions/{position_id}/close", response_model=Dict[str, Any])
async def close_simulated_position(
    position_id: str,
    req: ClosePositionRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Closes an open position at executable liquidation price and records ledger settlement."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    spec = get_default_broker_spec()
    risk_policy = RiskPolicyConfig()

    try:
        settlement = await PaperExecutionService.close_position_simulated(
            session=db,
            position_id=position_id,
            bid=req.bid,
            ask=req.ask,
            spec=spec,
            risk_policy=risk_policy,
            exec_policy=DEFAULT_EXECUTION_POLICY,
            volume_to_close=req.volume_to_close,
            is_gap=req.is_gap,
            gap_opening_quote=req.gap_opening_quote,
        )
        await db.commit()
        return {
            "settlement_id": settlement.id,
            "position_id": position_id,
            "closing_price": float(settlement.closing_price),
            "closed_volume": float(settlement.closed_volume),
            "gross_realized_pnl": float(settlement.gross_realized_pnl),
            "net_realized_pnl": float(settlement.net_realized_pnl),
            "commission_paid": float(settlement.total_commission),
            "ledger_event_id": settlement.ledger_event_id,
            "settled_at": settlement.settled_at.isoformat(),
        }
    except Exception as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)
        )


@router.post("/reconcile", response_model=ReconciliationResponse)
async def trigger_reconciliation(
    trip_halt_on_error: bool = Query(default=True),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Executes authoritative multi-way reconciliation across orders, fills, positions, reservations, and ledger events.
    """
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    report = await AuthoritativeReconciliationEngine.reconcile_portfolio(
        session=db,
        account_id=acc_id,
        portfolio_id=port_id,
        trip_halt_on_error=trip_halt_on_error,
    )
    await db.commit()
    return ReconciliationResponse(
        account_id=report.account_id,
        portfolio_id=report.portfolio_id,
        is_reconciled=report.is_reconciled,
        checked_at=report.checked_at,
        discrepancies=report.discrepancies,
        orders_checked=report.orders_checked,
        fills_checked=report.fills_checked,
        positions_checked=report.positions_checked,
        settlements_checked=report.settlements_checked,
        ledger_events_checked=report.ledger_events_checked,
    )


@router.get("/analytics", response_model=ExecutionAnalyticsResponse)
async def get_execution_analytics(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Computes execution quality, latency distribution, fill ratio, and PnL analytics."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    metrics = await PaperExecutionService.get_execution_analytics(
        session=db,
        account_id=acc_id,
        portfolio_id=port_id,
    )
    return ExecutionAnalyticsResponse(**metrics)


@router.get("/discrepancies", response_model=List[Dict[str, Any]])
async def list_discrepancy_reports(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Lists persistent reconciliation discrepancy audit logs."""
    acc_id, port_id = await get_or_create_user_account_portfolio(db, current_user)
    stmt = select(ExecutionDiscrepancyReport).where(
        ExecutionDiscrepancyReport.account_id == acc_id,
        ExecutionDiscrepancyReport.portfolio_id == port_id
    ).order_by(desc(ExecutionDiscrepancyReport.reported_at))
    reports = list((await db.execute(stmt)).scalars().all())

    return [
        {
            "id": r.id,
            "discrepancy_type": r.discrepancy_type,
            "severity": r.severity,
            "affected_orders": r.affected_order_ids,
            "affected_fills": r.affected_fill_ids,
            "affected_positions": r.affected_position_ids,
            "details": r.details,
            "is_resolved": r.is_resolved,
            "reported_at": r.reported_at.isoformat(),
        }
        for r in reports
    ]
