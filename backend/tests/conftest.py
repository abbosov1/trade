import asyncio
from typing import AsyncGenerator
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine
)
from sqlalchemy.pool import StaticPool

from backend.app.core.config import settings
from backend.app.core.security import create_access_token, hash_password
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.models.user import User

# Use isolated in-memory SQLite for asynchronous tests
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

TestingSessionLocal = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)


@pytest_asyncio.fixture(scope="session", autouse=True)
async def prepare_database():
    """Create all schema tables and immutability triggers in test database once per session."""
    from sqlalchemy import text
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if test_engine.dialect.name == "sqlite":
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_lifecycle_events_no_update
                BEFORE UPDATE ON signal_lifecycle_events
                BEGIN
                    SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: signal_lifecycle_events is append-only. UPDATE is prohibited.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_lifecycle_events_no_delete
                BEFORE DELETE ON signal_lifecycle_events
                BEGIN
                    SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: signal_lifecycle_events is append-only. DELETE is prohibited.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_admin_audit_no_update
                BEFORE UPDATE ON admin_audit_logs
                BEGIN
                    SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: admin_audit_logs is append-only. UPDATE is prohibited.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_admin_audit_no_delete
                BEFORE DELETE ON admin_audit_logs
                BEGIN
                    SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: admin_audit_logs is append-only. DELETE is prohibited.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_exp_revisions_no_update
                BEFORE UPDATE ON research_experiment_revisions
                BEGIN
                    SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_exp_revisions_no_delete
                BEFORE DELETE ON research_experiment_revisions
                BEGIN
                    SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_research_experiments_locked_no_update
                BEFORE UPDATE ON research_experiments
                WHEN OLD.status IN ('COMPLETED', 'ARCHIVED') OR OLD.is_locked = 1
                BEGIN
                    SELECT RAISE(ABORT, 'IMMUTABILITY_VIOLATION: COMPLETED, ARCHIVED, or locked research_experiments records are immutable.');
                END;
            """))
            await conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_research_experiments_no_delete
                BEFORE DELETE ON research_experiments
                BEGIN
                    SELECT RAISE(ABORT, 'IMMUTABILITY_VIOLATION: DELETE on research_experiments is prohibited.');
                END;
            """))
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await test_engine.dispose()


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide database session for a single test."""
    async with TestingSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Provide AsyncClient wired with the test database session."""
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def test_trader(db_session: AsyncSession) -> User:
    """Idempotently fetch or create standard active trader user."""
    email = "trader@institutional-quant.com"
    stmt = select(User).where(User.email == email)
    res = await db_session.execute(stmt)
    existing = res.scalar_one_or_none()
    if existing:
        return existing

    user = User(
        email=email,
        hashed_password=hash_password("TraderPass123!"),
        role="trader",
        is_active=True,
        default_balance=25000.0,
        default_risk_pct=0.01
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_admin(db_session: AsyncSession) -> User:
    """Idempotently fetch or create administrator user."""
    email = "admin@institutional-quant.com"
    stmt = select(User).where(User.email == email)
    res = await db_session.execute(stmt)
    existing = res.scalar_one_or_none()
    if existing:
        return existing

    admin = User(
        email=email,
        hashed_password=hash_password("AdminPass123!"),
        role="admin",
        is_active=True,
        default_balance=100000.0,
        default_risk_pct=0.01
    )
    db_session.add(admin)
    await db_session.commit()
    await db_session.refresh(admin)
    return admin


@pytest_asyncio.fixture
def trader_auth_headers(test_trader: User) -> dict:
    """Authorization headers for test trader."""
    token = create_access_token(subject=test_trader.id, role=test_trader.role)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
def admin_auth_headers(test_admin: User) -> dict:
    """Authorization headers for test admin."""
    token = create_access_token(subject=test_admin.id, role=test_admin.role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def synthetic_phase14_manifests_when_absent(tmp_path, monkeypatch):
    """
    Provides an isolated temporary synthetic manifest directory when externally provisioned
    (.gitignore-excluded) data/research_datasets/*/manifest.json files are absent in a clean checkout.
    Leaves locally provisioned manifests unpatched whenever present on disk.
    """
    import hashlib
    import json
    from backend.app.quant.experiments import dataset_catalog as dc

    existing = dc.ResearchDatasetCatalog(load_phase14_manifests=True).list_entries()
    if len(existing) >= 6:
        return None

    specs = [
        ("data/research_datasets/XAUUSD/M5/manifest.json", "ds_xauusd_m5_syn_rev1", "1.0.0", "M5", 29),
        ("data/research_datasets/XAUUSD/M5/revision_2/manifest.json", "ds_xauusd_m5_syn_rev2", "2.0.0", "M5", 29),
        ("data/research_datasets/XAUUSD/M5/revision_3/manifest.json", "ds_xauusd_m5_6e4730a0eb7b99a2", "3.0.0", "M5", 34),
        ("data/research_datasets/XAUUSD/M1/manifest.json", "ds_xauusd_m1_syn_rev1", "1.0.0", "M1", 180),
        ("data/research_datasets/XAUUSD/M1/revision_2/manifest.json", "ds_xauusd_m1_syn_rev2", "2.0.0", "M1", 180),
        ("data/research_datasets/XAUUSD/M1/revision_3/manifest.json", "ds_xauusd_m1_syn_rev3", "3.0.0", "M1", 209),
    ]
    for rel_path, ds_id, ds_ver, tf, bars in specs:
        target = tmp_path / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "dataset_id": ds_id,
            "dataset_version": ds_ver,
            "dataset_sha256": hashlib.sha256(f"SYNTHETIC_MANIFEST_{ds_id}_{ds_ver}".encode()).hexdigest(),
            "symbol": "XAUUSD",
            "timeframe": tf,
            "start_interval_start_utc": "2026-11-17T11:00:00+00:00",
            "end_interval_end_utc": "2026-11-24T11:30:00+00:00",
            "research_classification": "INSUFFICIENT_FOR_MODEL_TRAINING",
            "confirmatory_evaluation_eligible": False,
            "eligible_bars_retained": bars,
            "build_source": "SYNTHETIC_TEST_FIXTURE",
        }
        target.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(dc, "find_repo_root", lambda: tmp_path)
    return tmp_path
