from datetime import datetime
from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict


class ModelRegistryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    model_version: str
    model_type: str
    dataset_version: str
    feature_version: str
    hyperparameters: Dict[str, Any]
    validation_metrics: Dict[str, Any]
    artifact_path: str
    is_active: bool
    is_champion: bool
    approval_status: str
    trained_at: datetime
    deployed_at: Optional[datetime] = None


class ModelPromotionRequest(BaseModel):
    model_version: str
    reason: str
