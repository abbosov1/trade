from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_current_active_user, get_db
from backend.app.models.lifecycle import SignalLifecycle, SignalLifecycleEvent
from backend.app.models.user import User
from backend.app.quant.lifecycle.models import (
    LifecycleEventResponse,
    SignalLifecycleResponse,
)

router = APIRouter(prefix="/lifecycle", tags=["Signal Lifecycle Monitor"])


@router.get("", response_model=List[SignalLifecycleResponse])
async def list_signal_lifecycles(
    symbol: Optional[str] = Query(default=None, description="Filter by instrument symbol"),
    state: Optional[str] = Query(default=None, description="Filter by state (PENDING, ACTIVE, HIT_TP, etc.)"),
    direction: Optional[str] = Query(default=None, description="Filter by direction (BUY, SELL)"),
    limit: int = Query(default=50, le=200),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List chronological simulated signal lifecycles with state and barrier outcomes.
    SIMULATION ONLY — Tracks local pre-trade candidates through simulated market execution.
    """
    stmt = select(SignalLifecycle)

    if symbol:
        stmt = stmt.where(SignalLifecycle.symbol == symbol.upper())
    if state:
        stmt = stmt.where(SignalLifecycle.state == state.upper())
    if direction:
        stmt = stmt.where(SignalLifecycle.direction == direction.upper())

    stmt = stmt.order_by(desc(SignalLifecycle.decision_timestamp)).limit(limit)
    result = await db.execute(stmt)
    records = list(result.scalars().all())

    # Map to response with explicit is_simulation: True
    response = []
    for r in records:
        resp_item = SignalLifecycleResponse.model_validate(r)
        response.append(resp_item)
    return response


@router.get("/{lifecycle_id}", response_model=SignalLifecycleResponse)
async def get_signal_lifecycle(
    lifecycle_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch details of a specific simulated signal lifecycle."""
    stmt = select(SignalLifecycle).where(SignalLifecycle.id == lifecycle_id)
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()

    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Signal lifecycle '{lifecycle_id}' not found."
        )

    return SignalLifecycleResponse.model_validate(record)


@router.get("/{lifecycle_id}/events", response_model=List[LifecycleEventResponse])
async def get_signal_lifecycle_events(
    lifecycle_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch immutable append-only event transition history for a lifecycle."""
    # Ensure lifecycle exists
    stmt_check = select(SignalLifecycle.id).where(SignalLifecycle.id == lifecycle_id)
    if not (await db.execute(stmt_check)).scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Signal lifecycle '{lifecycle_id}' not found."
        )

    stmt = (
        select(SignalLifecycleEvent)
        .where(SignalLifecycleEvent.lifecycle_id == lifecycle_id)
        .order_by(SignalLifecycleEvent.event_timestamp)
    )
    result = await db.execute(stmt)
    events = list(result.scalars().all())
    return [LifecycleEventResponse.model_validate(e) for e in events]
