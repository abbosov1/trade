from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class DrawingItem(BaseModel):
    """Individual chart annotation item (horizontal line, trendline, text note)."""
    id: str = Field(..., description="Unique client-generated or server-assigned drawing ID")
    type: Literal["horizontal_line", "trendline", "text_note"] = Field(..., description="Type of annotation")
    coordinates: Dict[str, Any] = Field(
        ...,
        description="Coordinates dictionary: e.g. {'price': float} or {'time1': str|int, 'price1': float, 'time2': str|int, 'price2': float} or {'time': str|int, 'price': float, 'text': str}"
    )
    style: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Visual styling (color, lineWidth, lineStyle)")
    text: Optional[str] = Field(default=None, description="Optional text content for notes")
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
