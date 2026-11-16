import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_current_active_user, get_db
from backend.app.models.drawing import UserDrawing
from backend.app.models.user import User
from backend.app.schemas.drawing import (
    DrawingCollectionResponse,
    DrawingItem,
    DrawingSaveRequest,
)

router = APIRouter(prefix="/drawings", tags=["Persistent Chart Annotations"])


@router.get("", response_model=DrawingCollectionResponse)
async def get_user_drawings(
    symbol: str = Query(default="XAUUSD", description="Asset symbol"),
    timeframe: str = Query(default="M5", description="Chart timeframe"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieve user technical analysis drawings for a specific symbol and timeframe.
    Strictly isolated to current authenticated user.
    """
    stmt = select(UserDrawing).where(
        UserDrawing.user_id == current_user.id,
        UserDrawing.symbol == symbol.upper(),
        UserDrawing.timeframe == timeframe.upper(),
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()

    if not record:
        # Return empty collection structure if not yet saved
        return DrawingCollectionResponse(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            drawings=[],
            created_at=current_user.created_at,
            updated_at=current_user.updated_at or current_user.created_at,
        )

    raw_drawings = record.drawing_data.get("items", []) if isinstance(record.drawing_data, dict) else []
    drawing_items = [DrawingItem(**item) for item in raw_drawings]

    return DrawingCollectionResponse(
        id=record.id,
        user_id=record.user_id,
        symbol=record.symbol,
        timeframe=record.timeframe,
        drawings=drawing_items,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.post("", response_model=DrawingCollectionResponse)
async def save_user_drawings(
    req: DrawingSaveRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Save or replace user chart annotations for a specific symbol and timeframe.
    Coordinates and types are validated by the DrawingItem schema.
    """
    stmt = select(UserDrawing).where(
        UserDrawing.user_id == current_user.id,
        UserDrawing.symbol == req.symbol.upper(),
        UserDrawing.timeframe == req.timeframe.upper(),
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()

    serialized_items = [item.model_dump(mode="json") for item in req.drawings]
    drawing_payload = {"items": serialized_items}

    if record:
        record.drawing_data = drawing_payload
    else:
        record = UserDrawing(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            symbol=req.symbol.upper(),
            timeframe=req.timeframe.upper(),
            drawing_data=drawing_payload,
        )
        db.add(record)

    await db.flush()
    await db.refresh(record)

    drawing_items = [DrawingItem(**item) for item in record.drawing_data.get("items", [])]

    return DrawingCollectionResponse(
        id=record.id,
        user_id=record.user_id,
        symbol=record.symbol,
        timeframe=record.timeframe,
        drawings=drawing_items,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_user_drawings(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M5"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Delete all chart annotations for the authenticated user for a given symbol and timeframe.
    """
    stmt = delete(UserDrawing).where(
        UserDrawing.user_id == current_user.id,
        UserDrawing.symbol == symbol.upper(),
        UserDrawing.timeframe == timeframe.upper(),
    )
    await db.execute(stmt)
    await db.flush()
    return None
