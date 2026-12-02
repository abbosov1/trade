from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_current_active_user, get_db
from backend.app.core.config import settings
from backend.app.models.trade import Trade
from backend.app.models.user import User
from backend.app.schemas.trade import TradeCreate, TradeResponse

router = APIRouter(prefix="/trades", tags=["Simulated & Paper Execution"])


@router.post(
    "",
    response_model=TradeResponse,
    status_code=status.HTTP_410_GONE,
    deprecated=True,
)
async def submit_paper_trade(
    trade_in: TradeCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Legacy unprotected paper-trade endpoint disabled in Phase 16.2.4.2.
    All simulated paper execution must route through /api/v1/execution/orders
    with full DailyRiskMonitorService validation and double-entry ledger immutability.
    """
    if settings.LIVE_TRADING_ENABLED or settings.TRADING_MODE != "paper":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "LIVE_TRADING_PROHIBITED",
                "message": "Trading is restricted to verified paper mode only.",
            },
        )

    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail={
            "code": "LEGACY_UNPROTECTED_TRADE_ROUTE_DISABLED",
            "message": (
                "Legacy POST /api/v1/trades bypassed risk-limit validation and "
                "double-entry ledger controls and has been permanently disabled. "
                "Use POST /api/v1/execution/orders instead."
            ),
            "replacement_endpoint": "/api/v1/execution/orders",
        },
    )


@router.get("/open", response_model=List[TradeResponse])
async def get_open_positions(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """List currently active open simulated positions for user."""
    stmt = (
        select(Trade)
        .where(
            Trade.user_id == current_user.id,
            Trade.execution_status == "OPEN"
        )
        .order_by(desc(Trade.opened_at))
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/history", response_model=List[TradeResponse])
async def get_trade_history(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """List realized trade execution history for user."""
    stmt = (
        select(Trade)
        .where(
            Trade.user_id == current_user.id,
            Trade.execution_status != "OPEN"
        )
        .order_by(desc(Trade.opened_at))
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())
