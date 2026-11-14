from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db
from backend.app.core.config import settings
from backend.app.models.candle import Candle
from backend.app.schemas.market import CandleResponse, QuoteResponse

router = APIRouter(prefix="/market", tags=["Market Data"])


def determine_market_session(dt: datetime) -> str:
    """Classify current UTC hour into global Forex trading sessions."""
    hour = dt.hour
    if 0 <= hour < 7:
        return "Asian (Tokyo / Sydney)"
    elif 7 <= hour < 12:
        return "London (European Core)"
    elif 12 <= hour < 16:
        return "London / New York Overlap"
    elif 16 <= hour < 21:
        return "New York (US Afternoon)"
    else:
        return "Pacific Consolidation"


@router.get("/candles", response_model=List[CandleResponse])
async def get_candles(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL, description="Asset symbol"),
    timeframe: str = Query(default=settings.DEFAULT_TIMEFRAME, description="Candle timeframe e.g. M5, H1"),
    limit: int = Query(default=100, le=1000, description="Max observations to return"),
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    db: AsyncSession = Depends(get_db)
):
    """Retrieve normalized chronological candlesticks with point-in-time bid/ask quotes."""
    stmt = select(Candle).where(
        Candle.symbol == symbol.upper(),
        Candle.timeframe == timeframe.upper()
    )
    if start_time:
        stmt = stmt.where(Candle.timestamp >= start_time)
    if end_time:
        stmt = stmt.where(Candle.timestamp <= end_time)

    stmt = stmt.order_by(desc(Candle.timestamp)).limit(limit)
    result = await db.execute(stmt)
    candles = list(result.scalars().all())
    # Return in ascending chronological order for charts
    candles.reverse()
    return candles


@router.get("/quote", response_model=QuoteResponse)
async def get_latest_quote(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
    db: AsyncSession = Depends(get_db)
):
    """Fetch the latest available bid/ask quote, spread, and market session."""
    stmt = (
        select(Candle)
        .where(Candle.symbol == symbol.upper())
        .order_by(desc(Candle.timestamp))
        .limit(1)
    )
    result = await db.execute(stmt)
    latest_candle = result.scalar_one_or_none()

    now_utc = datetime.now(timezone.utc)
    session = determine_market_session(now_utc)

    if latest_candle and latest_candle.bid and latest_candle.ask:
        bid = latest_candle.bid
        ask = latest_candle.ask
        spread = latest_candle.spread or round(ask - bid, 5)
        last_price = latest_candle.close
        timestamp = latest_candle.timestamp
    else:
        # Default fallback baseline quote if DB is empty
        last_price = 1.08500
        spread = 0.00010  # 1.0 pip
        bid = round(last_price - spread / 2, 5)
        ask = round(last_price + spread / 2, 5)
        timestamp = now_utc

    return QuoteResponse(
        symbol=symbol.upper(),
        timestamp=timestamp,
        bid=bid,
        ask=ask,
        spread=spread,
        last_price=last_price,
        session=session
    )
