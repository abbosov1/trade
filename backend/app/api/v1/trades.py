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


@router.post("", response_model=TradeResponse, status_code=status.HTTP_201_CREATED)
async def submit_paper_trade(
    trade_in: TradeCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submit a paper / simulated order.
    Enforces that live trading is strictly disabled and validates trade boundaries.
    """
    if settings.LIVE_TRADING_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Live trading is strictly prohibited."
        )

    # Basic trade boundary validation
    if trade_in.side == "BUY" and trade_in.sl_price >= trade_in.entry_price:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Stop loss must be below entry price for BUY orders."
        )
    if trade_in.side == "SELL" and trade_in.sl_price <= trade_in.entry_price:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Stop loss must be above entry price for SELL orders."
        )

    now_utc = datetime.now(timezone.utc)
    new_trade = Trade(
        user_id=current_user.id,
        signal_id=trade_in.signal_id,
        symbol=trade_in.symbol.upper(),
        side=trade_in.side.upper(),
        quantity_lots=trade_in.quantity_lots,
        entry_price=trade_in.entry_price,
        sl_price=trade_in.sl_price,
        tp_price=trade_in.tp_price,
        execution_status="OPEN",
        execution_mode=trade_in.execution_mode.upper(),
        opened_at=now_utc
    )
    db.add(new_trade)
    await db.flush()
    await db.refresh(new_trade)
    return new_trade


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
