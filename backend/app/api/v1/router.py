from fastapi import APIRouter
from backend.app.api.v1.auth import router as auth_router
from backend.app.api.v1.health import router as health_router
from backend.app.api.v1.market import router as market_router
from backend.app.api.v1.signals import router as signals_router
from backend.app.api.v1.risk import router as risk_router
from backend.app.api.v1.trades import router as trades_router
from backend.app.api.v1.admin import router as admin_router
from backend.app.api.v1.drawings import router as drawings_router
from backend.app.api.v1.lifecycle import router as lifecycle_router
from backend.app.api.v1.websocket import router as websocket_router
from backend.app.api.v1.execution import router as execution_router
from backend.app.api.v1.experiments import router as experiments_router
from backend.app.api.v1.validation import router as validation_router
from backend.app.api.v1.ml_research import router as ml_research_router

api_router = APIRouter()

api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(market_router)
api_router.include_router(signals_router)
api_router.include_router(risk_router)
api_router.include_router(trades_router)
api_router.include_router(admin_router)
api_router.include_router(drawings_router)
api_router.include_router(lifecycle_router)
api_router.include_router(websocket_router)
api_router.include_router(execution_router)
api_router.include_router(experiments_router)
api_router.include_router(validation_router)
api_router.include_router(ml_research_router)
