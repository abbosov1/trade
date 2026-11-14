from fastapi import APIRouter, status
from backend.app.core.config import settings
from backend.app.db.session import check_database_health

router = APIRouter(tags=["Health & Diagnostics"])


@router.get("/health", status_code=status.HTTP_200_OK)
async def health_check():
    """General platform health status."""
    return {
        "status": "online",
        "app_name": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "trading_mode": settings.TRADING_MODE,
        "zero_budget_enforced": not settings.ALLOW_PAID_DATA and not settings.LIVE_TRADING_ENABLED
    }


@router.get("/health/live", status_code=status.HTTP_200_OK)
async def liveness_probe():
    """Kubernetes / Docker liveness probe."""
    return {"status": "alive"}


@router.get("/health/ready", status_code=status.HTTP_200_OK)
async def readiness_probe():
    """Comprehensive readiness probe verifying database connectivity."""
    db_health = await check_database_health()
    is_ready = db_health.get("status") == "healthy"
    
    return {
        "status": "ready" if is_ready else "not_ready",
        "database": db_health,
        "primary_symbol": settings.PRIMARY_SYMBOL,
        "supported_timeframes": settings.supported_timeframes_list
    }
