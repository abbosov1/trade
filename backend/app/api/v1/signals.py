from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db
from backend.app.core.config import settings
from backend.app.models.signal import Signal
from backend.app.schemas.signal import PredictionHUDResponse, SignalResponse

router = APIRouter(prefix="/signals", tags=["AI Signals & Predictions"])


@router.get("/latest", response_model=PredictionHUDResponse)
async def get_latest_prediction(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
    timeframe: str = Query(default=settings.DEFAULT_TIMEFRAME),
    db: AsyncSession = Depends(get_db)
):
    """
    Fetch the latest point-in-time machine learning prediction and AI Signal HUD plan.
    Emits BUY, SELL, or WAIT with calibrated probabilities and execution boundaries.
    """
    stmt = (
        select(Signal)
        .where(
            Signal.symbol == symbol.upper(),
            Signal.timeframe == timeframe.upper()
        )
        .order_by(desc(Signal.timestamp))
        .limit(1)
    )
    result = await db.execute(stmt)
    latest_signal = result.scalar_one_or_none()

    if latest_signal:
        execution_plan = None
        if latest_signal.signal_type in ["BUY", "SELL"]:
            execution_plan = {
                "entry_price": latest_signal.entry_price,
                "sl_price": latest_signal.sl_price,
                "tp_price": latest_signal.tp_price,
                "sl_pips": latest_signal.sl_pips,
                "tp_pips": latest_signal.tp_pips,
                "rr_ratio": latest_signal.rr_ratio,
                "estimated_costs_pips": latest_signal.estimated_costs,
            }

        return PredictionHUDResponse(
            symbol=latest_signal.symbol,
            timeframe=latest_signal.timeframe,
            timestamp=latest_signal.timestamp,
            decision=latest_signal.signal_type,
            reason=latest_signal.reason,
            probabilities={
                "buy": round(latest_signal.p_buy, 4),
                "sell": round(latest_signal.p_sell, 4),
                "wait": round(latest_signal.p_wait, 4),
            },
            confidence=round(latest_signal.confidence, 4),
            expected_value_pips=latest_signal.expected_value,
            execution_plan=execution_plan,
            market_regime=latest_signal.market_regime,
            model_version=latest_signal.model_version,
            calibration_method="Platt_Scaling",
            is_actionable=latest_signal.signal_type in ["BUY", "SELL"]
        )

    # Clean default: in the absence of a trained candidate, default safely to WAIT
    now_utc = datetime.now(timezone.utc)
    return PredictionHUDResponse(
        symbol=symbol.upper(),
        timeframe=timeframe.upper(),
        timestamp=now_utc,
        decision="WAIT",
        reason="SYSTEM_INITIALIZING_WAITING_FOR_DATA_SYNC",
        probabilities={"buy": 0.3333, "wait": 0.3334, "sell": 0.3333},
        confidence=0.3334,
        expected_value_pips=0.0,
        execution_plan=None,
        market_regime="SIDEWAYS",
        model_version="baseline_v1",
        calibration_method="Platt_Scaling",
        is_actionable=False
    )


@router.get("/history", response_model=List[SignalResponse])
async def get_signal_history(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
    status: Optional[str] = None,
    limit: int = Query(default=50, le=500),
    db: AsyncSession = Depends(get_db)
):
    """Query chronological signal history with audited realized outcomes."""
    stmt = select(Signal).where(Signal.symbol == symbol.upper())
    if status:
        stmt = stmt.where(Signal.status == status.upper())
    stmt = stmt.order_by(desc(Signal.timestamp)).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())
