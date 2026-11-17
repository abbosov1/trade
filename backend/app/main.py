from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from backend.app.api.v1.router import api_router
from backend.app.core.config import settings
from backend.app.core.exceptions import InstitutionalQuantException
from backend.app.core.security import hash_password
from backend.app.db.base import Base
from backend.app.db.session import async_session_factory, engine
from backend.app.models.user import User


async def bootstrap_initial_admin() -> None:
    """Bootstrap default administrator account if none exists."""
    async with async_session_factory() as session:
        stmt = select(User).where(User.email == settings.ADMIN_EMAIL)
        result = await session.execute(stmt)
        admin = result.scalar_one_or_none()
        if not admin:
            admin_user = User(
                email=settings.ADMIN_EMAIL,
                hashed_password=hash_password(settings.ADMIN_PASSWORD),
                role="admin",
                is_active=True,
                default_balance=100000.0,
                default_risk_pct=0.01
            )
            session.add(admin_user)
            await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan manager for startup table creation, admin bootstrap, and shutdown."""
    settings.ensure_storage_directories()
    
    # Initialize relational schema
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Bootstrap default administrator
    await bootstrap_initial_admin()

    # Start forward market data connector if configured
    from backend.app.api.v1.market import forward_market_service
    if forward_market_service.connector and hasattr(forward_market_service.connector, "start_async"):
        await forward_market_service.connector.start_async()
    elif forward_market_service.connector:
        forward_market_service.connector.start()
    
    yield

    # Gracefully stop forward market connector
    if forward_market_service.connector:
        if hasattr(forward_market_service.connector, "stop_async"):
            await forward_market_service.connector.stop_async()
        else:
            forward_market_service.connector.stop()
    
    # Graceful shutdown of database engine connections
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Institutional-Grade AI Quantitative Trading, Prediction & Risk Platform",
    lifespan=lifespan
)

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(InstitutionalQuantException)
async def quant_exception_handler(request: Request, exc: InstitutionalQuantException):
    """Unified handler for domain-specific quant exceptions."""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"error": exc.__class__.__name__, "message": exc.message, "details": exc.details}
    )


# Root redirect / status
@app.get("/", tags=["System"])
async def root():
    return {
        "platform": settings.APP_NAME,
        "status": "operational",
        "docs": "/docs",
        "v1_api": settings.API_V1_STR
    }


# Include API v1 Routes
app.include_router(api_router, prefix=settings.API_V1_STR)
