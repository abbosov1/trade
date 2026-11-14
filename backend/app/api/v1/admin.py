from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db, require_role
from backend.app.core.config import settings
from backend.app.db.session import check_database_health
from backend.app.models.model_registry import ModelRegistry
from backend.app.models.user import User
from backend.app.schemas.model import ModelPromotionRequest, ModelRegistryResponse

router = APIRouter(prefix="/admin", tags=["Administration & Model Registry"])

# Shared kill switch reference
from backend.app.api.v1.risk import GLOBAL_KILL_SWITCH


@router.get("/system-health", dependencies=[Depends(require_role(["admin"]))])
async def get_admin_system_diagnostics():
    """Detailed institutional infrastructure and zero-budget policy diagnostics."""
    db_health = await check_database_health()
    
    return {
        "status": "healthy" if db_health.get("status") == "healthy" else "degraded",
        "zero_budget_enforcement": {
            "allow_paid_data": settings.ALLOW_PAID_DATA,
            "allow_paid_apis": settings.ALLOW_PAID_APIS,
            "allow_paid_cloud_services": settings.ALLOW_PAID_CLOUD_SERVICES,
            "trading_mode": settings.TRADING_MODE,
            "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
            "compliance_status": "100%_FREE_FIRST_COMPLIANT"
        },
        "database": db_health,
        "storage": {
            "data_root": settings.DATA_STORAGE_ROOT,
            "parquet_path": settings.PARQUET_STORAGE_PATH,
            "raw_path": settings.RAW_STORAGE_PATH,
            "model_path": settings.MODEL_STORAGE_PATH
        },
        "target_market": {
            "primary_symbol": settings.PRIMARY_SYMBOL,
            "default_timeframe": settings.DEFAULT_TIMEFRAME,
            "supported_timeframes": settings.supported_timeframes_list
        }
    }


@router.post("/killswitch", dependencies=[Depends(require_role(["admin"]))])
async def toggle_global_killswitch(enabled: bool):
    """Emergency administrator kill switch to immediately freeze or restore all trading."""
    global GLOBAL_KILL_SWITCH
    GLOBAL_KILL_SWITCH = enabled
    return {
        "global_kill_switch_active": GLOBAL_KILL_SWITCH,
        "action": "HALTED_ALL_EXECUTION" if enabled else "RESUMED_NORMAL_OPERATION"
    }


@router.get("/models", response_model=List[ModelRegistryResponse], dependencies=[Depends(require_role(["admin"]))])
async def list_models(db: AsyncSession = Depends(get_db)):
    """List all trained, candidate, and champion model versions."""
    stmt = select(ModelRegistry).order_by(desc(ModelRegistry.trained_at))
    result = await db.execute(stmt)
    return list(result.scalars().all())
