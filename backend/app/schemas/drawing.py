from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class DrawingItem(BaseModel):
    """Individual chart annotation item persisted with canonical UTC timestamps and XAUUSD price precision."""
    id: str = Field(..., description="Unique client-generated or server-assigned drawing ID")
    type: Literal[
        "horizontal_line",
        "vertical_line",
        "trendline",
        "ray",
        "rectangle",
        "fibonacci",
        "price_range",
        "time_range",
        "text_note",
    ] = Field(..., description="Type of annotation or measurement tool")
    coordinates: Dict[str, Any] = Field(
        ...,
        description="Canonical UTC timestamp & price coordinates dictionary"
    )
    style: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Visual styling (color, lineWidth, lineStyle, fillOpacity)")
    text: Optional[str] = Field(default=None, description="Optional text label or note")
    locked: Optional[bool] = Field(default=False, description="Whether drawing editing/dragging is locked")
    visible: Optional[bool] = Field(default=True, description="Whether drawing is visible on chart")
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class DrawingCollectionResponse(BaseModel):
    """Collection of drawings for a user, symbol, and timeframe."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    symbol: str
    timeframe: str
    drawings: List[DrawingItem]
    created_at: datetime
    updated_at: datetime


class DrawingSaveRequest(BaseModel):
    """Request payload to save drawings for a user, symbol, and timeframe."""
    symbol: str = Field(..., max_length=20)
    timeframe: str = Field(..., max_length=10)
    drawings: List[DrawingItem] = Field(default_factory=list)
