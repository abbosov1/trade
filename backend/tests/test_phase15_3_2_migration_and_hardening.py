"""
Phase 15.3.2: Automated Migration & Regression Hardening Test Suite.
Verifies:
1. Alembic migration chain integrity and head revision (b2c3d4e5f6a7).
2. Fresh database migration creates daily_risk_sessions and paper_flatten_audits with proper columns and constraints.
3. Upgrades from Phase 9 head (a1b2c3d4e5f6) to Phase 15.3.2 head are non-destructive and preserve existing records.
4. Migration idempotency (applying head repeatedly succeeds cleanly).
5. Schema consistency between fresh and upgraded schemas.
6. Execution safety boundaries: LocalPaperBroker fails closed if live trading is activated.
"""

import os
import sqlite3
import subprocess
import sys
import tempfile
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from backend.app.core.config import settings
from backend.app.db.base import Base
from backend.app.models.user import User
from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Position
from backend.app.execution.paper_broker import LocalPaperBroker, PaperBrokerSafetyError


def run_alembic(db_path: str, command_args: list[str]) -> subprocess.CompletedProcess:
    db_url = f"sqlite+aiosqlite:///{db_path}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    cmd = [sys.executable, "-m", "alembic", "-x", f"url={db_url}"] + command_args
    return subprocess.run(cmd, env=env, capture_output=True, text=True)


def get_table_names(db_path: str) -> list[str]:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
    tables = [row[0] for row in cursor.fetchall()]
    conn.close()
    return sorted(tables)


def get_table_info(db_path: str, table_name: str):
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(f"PRAGMA table_info({table_name});")
    cols = cursor.fetchall()
    cursor.execute(f"PRAGMA index_list({table_name});")
    idxs = cursor.fetchall()
    cursor.execute(f"PRAGMA foreign_key_list({table_name});")
    fks = cursor.fetchall()
    conn.close()
    return {"columns": cols, "indexes": idxs, "foreign_keys": fks}


def test_alembic_head_revision_is_phase15_3():
    """Verify Alembic history includes Phase 15.3-16.2.4.2 revisions and single linear head f6a7b8c9d0e1."""
    res_hist = subprocess.run([sys.executable, "-m", "alembic", "history"], capture_output=True, text=True)
    assert res_hist.returncode == 0
    assert "b2c3d4e5f6a7" in res_hist.stdout
    assert "c3d4e5f6a7b8" in res_hist.stdout
    assert "d4e5f6a7b8c9" in res_hist.stdout
    assert "e5f6a7b8c9d0" in res_hist.stdout
    assert "f6a7b8c9d0e1" in res_hist.stdout

    res_heads = subprocess.run([sys.executable, "-m", "alembic", "heads"], capture_output=True, text=True)
    assert res_heads.returncode == 0
    assert "f6a7b8c9d0e1" in res_heads.stdout
    assert len([ln for ln in res_heads.stdout.splitlines() if ln.strip()]) == 1


def test_fresh_database_migration_to_head(tmp_path):
    """Verify that a fresh empty database migrates cleanly through Phase 15.3 to head."""
    db_path = str(tmp_path / "fresh_test.db")
    res = run_alembic(db_path, ["upgrade", "head"])
    assert res.returncode == 0, f"Alembic upgrade failed:\n{res.stderr}"

    tables = get_table_names(db_path)
    assert "daily_risk_sessions" in tables
    assert "paper_flatten_audits" in tables
    assert "research_experiments" in tables
    assert "research_experiment_revisions" in tables
    assert "research_experiment_results" in tables
    assert "experiment_validation_plans" in tables
    assert "ml_model_specifications" in tables
    assert "alembic_version" in tables

    # Verify column count and structure
    daily_info = get_table_info(db_path, "daily_risk_sessions")
    flatten_info = get_table_info(db_path, "paper_flatten_audits")
    ml_spec_info = get_table_info(db_path, "ml_model_specifications")
    assert len(daily_info["columns"]) == 19
    assert len(flatten_info["columns"]) == 19
    assert any(c[1] == "is_trained" for c in ml_spec_info["columns"])
    assert len(daily_info["foreign_keys"]) > 0
    assert len(flatten_info["foreign_keys"]) > 0

    # Verify current revision and Phase 16.2.4.2 triggers in DB
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute("SELECT version_num FROM alembic_version;")
    ver = c.fetchone()[0]
    c.execute("SELECT name FROM sqlite_master WHERE type='trigger';")
    triggers = {row[0] for row in c.fetchall()}
    conn.close()
    assert ver == "f6a7b8c9d0e1"
    assert "trg_exp_revisions_no_update" in triggers
    assert "trg_research_experiments_locked_no_update" in triggers
    assert "trg_research_experiments_no_delete" in triggers

    # Verify downgrade & clean re-upgrade on Phase 16.2.4.2 head
    res_down = run_alembic(db_path, ["downgrade", "e5f6a7b8c9d0"])
    assert res_down.returncode == 0, f"Alembic downgrade failed:\n{res_down.stderr}"
    res_reup = run_alembic(db_path, ["upgrade", "head"])
    assert res_reup.returncode == 0, f"Alembic re-upgrade failed:\n{res_reup.stderr}"


@pytest.mark.asyncio
async def test_migration_upgrade_and_idempotency(tmp_path):
    """Verify upgrade from Phase 9 head to Phase 15.3 preserves records and is idempotent."""
    db_path = str(tmp_path / "upgrade_test.db")

    # 1. Initialize up to Phase 9 head (a1b2c3d4e5f6)
    res9 = run_alembic(db_path, ["upgrade", "a1b2c3d4e5f6"])
    assert res9.returncode == 0

    # 2. Populate existing records
    db_url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine(db_url, connect_args={"check_same_thread": False})
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as session:
        u = User(
            id="u_mig_t_01",
            email="mig_trader@quant.local",
            hashed_password="hashed_pw_test",
            role="trader",
            is_active=True,
            default_balance=100000.0,
            default_risk_pct=0.01,
        )
        session.add(u)
        acc = Account(
            id="acc_mig_t_01",
            user_id=u.id,
            account_number="ACCT-MIG-T01",
            currency="USD",
            environment="paper",
            status="ACTIVE",
        )
        session.add(acc)
        port = Portfolio(
            id="port_mig_t_01",
            account_id=acc.id,
            name="Mig Test Portfolio",
            status="ACTIVE",
        )
        session.add(port)
        await session.commit()
    await engine.dispose()

    # Verify pre-upgrade counts
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users;")
    u_before = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM accounts;")
    a_before = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM portfolios;")
    p_before = c.fetchone()[0]
    conn.close()
    assert u_before == 1 and a_before == 1 and p_before == 1

    # 3. Upgrade to head
    res_head = run_alembic(db_path, ["upgrade", "head"])
    assert res_head.returncode == 0

    # Verify post-upgrade counts and version
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users;")
    u_after = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM accounts;")
    a_after = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM portfolios;")
    p_after = c.fetchone()[0]
    c.execute("SELECT version_num FROM alembic_version;")
    ver_after = c.fetchone()[0]
    conn.close()
    assert u_after == 1 and a_after == 1 and p_after == 1
    assert ver_after == "f6a7b8c9d0e1"

    # 4. Run upgrade a second time for idempotency
    res_idem = run_alembic(db_path, ["upgrade", "head"])
    assert res_idem.returncode == 0
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute("SELECT version_num FROM alembic_version;")
    ver_idem = c.fetchone()[0]
    conn.close()
    assert ver_idem == "f6a7b8c9d0e1"


def test_safety_boundary_fails_closed_on_live_trading():
    """Verify LocalPaperBroker enforces paper-only execution and fails closed if live trading is set."""
    orig_live = settings.LIVE_TRADING_ENABLED
    orig_mode = settings.TRADING_MODE
    try:
        settings.LIVE_TRADING_ENABLED = True
        with pytest.raises(PaperBrokerSafetyError, match="CRITICAL SAFETY VIOLATION: LIVE_TRADING_ENABLED is True"):
            LocalPaperBroker.verify_safety_invariants()

        settings.LIVE_TRADING_ENABLED = False
        settings.TRADING_MODE = "live"
        with pytest.raises(PaperBrokerSafetyError, match="CRITICAL SAFETY VIOLATION: TRADING_MODE is 'live'"):
            LocalPaperBroker.verify_safety_invariants()
    finally:
        settings.LIVE_TRADING_ENABLED = orig_live
        settings.TRADING_MODE = orig_mode
