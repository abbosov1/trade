"""
Phase 16.2.4.2: Repository Governance & High-Priority Technical Debt Verification.

Covers:
1. Part 2A: Legacy unprotected POST /api/v1/trades fail-closed (410 GONE) while read-only GETs remain intact.
2. Part 2C: Cross-database experiment & revision immutability triggers (SQLite runtime + PostgreSQL DDL + fail-closed dialect guard + reversible migration f6a7b8c9d0e1).
3. Part 2D: Separation of conservative $5.00/lot research commission assumption from observed $0.00/lot Exness Demo Standard condition.
4. Part 2E: Honest synthetic disclosure on /api/v1/market/news-status and /api/v1/admin/system-health.
"""

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.experiment import ResearchExperiment, ResearchExperimentRevision
from backend.app.models.trade import Trade
from backend.app.quant.execution.cost_model import CommissionSchedule, DEFAULT_COST_MODEL


def _load_migration_f6():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "2026_12_02_1300-f6a7b8c9d0e1_phase16_2_4_2_experiment_immutability_hardening.py"
    )
    spec = importlib.util.spec_from_file_location("mig_f6a7b8c9d0e1", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_legacy_unprotected_post_trades_disabled_fail_closed(
    client: AsyncClient,
    trader_auth_headers: dict,
    db_session: AsyncSession,
):
    """Part 2A: POST /api/v1/trades must fail closed (410 GONE) and create no DB rows."""
    before_count = len((await db_session.execute(select(Trade))).scalars().all())

    res = await client.post(
        "/api/v1/trades",
        json={
            "symbol": "XAUUSD",
            "side": "BUY",
            "quantity_lots": 0.05,
            "entry_price": 2650.0,
            "sl_price": 2640.0,
            "tp_price": 2670.0,
            "execution_mode": "PAPER",
        },
        headers=trader_auth_headers,
    )
    assert res.status_code == 410
    detail = res.json()["detail"]
    assert detail["code"] == "LEGACY_UNPROTECTED_TRADE_ROUTE_DISABLED"
    assert detail["replacement_endpoint"] == "/api/v1/execution/orders"

    after_count = len((await db_session.execute(select(Trade))).scalars().all())
    assert after_count == before_count

    open_res = await client.get("/api/v1/trades/open", headers=trader_auth_headers)
    assert open_res.status_code == 200
    assert isinstance(open_res.json(), list)

    hist_res = await client.get("/api/v1/trades/history", headers=trader_auth_headers)
    assert hist_res.status_code == 200
    assert isinstance(hist_res.json(), list)


@pytest.mark.asyncio
async def test_experiment_and_revision_db_immutability_triggers_sqlite(db_session: AsyncSession):
    """Part 2C: SQLite DB triggers must block mutation of COMPLETED/ARCHIVED/locked experiments & DELETEs."""
    now = datetime.now(timezone.utc)
    exp_id = str(uuid.uuid4())
    exp_code = f"EXP_IMMUT_{uuid.uuid4().hex[:8]}"

    exp = ResearchExperiment(
        id=exp_id,
        experiment_code=exp_code,
        name="Phase 16.2.4.2 Immutability Test",
        status="DRAFT",
        instrument="XAUUSD",
        strategy_id="test_strat",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id="xauusd_forward_real",
        dataset_revision=1,
        dataset_sha256="a" * 64,
        sample_start_utc=now,
        sample_end_utc=now,
        data_quality_status="VERIFIED",
        eligibility_status="RESEARCH_ONLY",
        provenance_validation_status="PASSED",
        provenance_checks_json={},
        entry_config={"threshold": 0.5},
        exit_config={"tp_r": 2.0},
        risk_config={"risk_pct": 0.01},
        cost_model_id="conservative_spot_gold",
        cost_model_version="2.0.0",
        cost_model_fingerprint="b" * 64,
        stat_config={"n": 1},
        stat_config_fingerprint="c" * 64,
        annualization_config={"bars_per_year": 252},
        config_fingerprint="d" * 64,
        current_revision=1,
        is_locked=False,
        created_by="pytest",
        updated_by="pytest",
        created_at_utc=now,
        updated_at_utc=now,
    )
    rev = ResearchExperimentRevision(
        id=str(uuid.uuid4()),
        experiment_id=exp_id,
        revision_number=1,
        action="CREATED",
        previous_status=None,
        new_status="DRAFT",
        config_fingerprint="d" * 64,
        configuration_snapshot={"status": "DRAFT"},
        diff_summary=None,
        change_reason="Initial creation",
        actor="pytest",
        created_at_utc=now,
    )
    db_session.add(exp)
    db_session.add(rev)
    await db_session.commit()

    # DRAFT updates succeed and locking/completing succeeds once
    await db_session.execute(
        text("UPDATE research_experiments SET status = 'COMPLETED', is_locked = 1 WHERE id = :eid"),
        {"eid": exp_id},
    )
    await db_session.commit()

    # Direct UPDATE on COMPLETED / locked row is blocked at DB trigger level
    with pytest.raises((IntegrityError, OperationalError)) as exc_upd:
        await db_session.execute(
            text("UPDATE research_experiments SET name = 'TAMPERED' WHERE id = :eid"),
            {"eid": exp_id},
        )
    assert "IMMUTABILITY_VIOLATION" in str(exc_upd.value)
    await db_session.rollback()

    # Direct DELETE on research_experiments is blocked
    with pytest.raises((IntegrityError, OperationalError)) as exc_del:
        await db_session.execute(
            text("DELETE FROM research_experiments WHERE id = :eid"),
            {"eid": exp_id},
        )
    assert "IMMUTABILITY_VIOLATION" in str(exc_del.value)
    await db_session.rollback()

    # Direct UPDATE/DELETE on research_experiment_revisions is blocked
    with pytest.raises((IntegrityError, OperationalError)) as exc_rev:
        await db_session.execute(
            text("UPDATE research_experiment_revisions SET action = 'TAMPERED' WHERE experiment_id = :eid"),
            {"eid": exp_id},
        )
    assert "IMMUTABILITY VIOLATION" in str(exc_rev.value)
    await db_session.rollback()


def test_migration_f6_postgresql_ddl_and_unsupported_dialect_fail_loudly():
    """Part 2C: Verify PostgreSQL trigger SQL generation, unsupported dialect rejection, and SQLite install/remove."""
    mod = _load_migration_f6()

    class RecordingExecutor:
        def __init__(self):
            self.sqls = []

        def execute(self, stmt):
            self.sqls.append(str(stmt))

    pg_exec = RecordingExecutor()
    mod.install_immutability_triggers(pg_exec, "postgresql")
    joined = "\n".join(pg_exec.sqls)
    assert "prevent_research_experiment_revisions_mutation" in joined
    assert "prevent_research_experiments_mutation" in joined
    assert "BEFORE UPDATE OR DELETE ON research_experiment_revisions" in joined
    assert "BEFORE TRUNCATE ON research_experiments" in joined

    pg_down = RecordingExecutor()
    mod.remove_immutability_triggers(pg_down, "postgresql")
    assert any("DROP FUNCTION IF EXISTS prevent_research_experiments_mutation()" in s for s in pg_down.sqls)

    with pytest.raises(NotImplementedError) as exc_mysql:
        mod.install_immutability_triggers(pg_exec, "mysql")
    assert "UNSUPPORTED_DATABASE_DIALECT" in str(exc_mysql.value)

    with pytest.raises(NotImplementedError):
        mod.remove_immutability_triggers(pg_exec, "oracle")

    # Also test real sqlite3 trigger installation + downgrade removal on a throwaway connection
    with tempfile.NamedTemporaryFile(suffix=".db") as tf:
        conn = sqlite3.connect(tf.name)
        conn.execute(
            "CREATE TABLE research_experiments (id TEXT PRIMARY KEY, status TEXT NOT NULL, is_locked INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE research_experiment_revisions (id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL, action TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO research_experiments VALUES ('e1', 'ARCHIVED', 0)")
        conn.commit()

        class SqliteAdapter:
            def execute(self, stmt):
                conn.execute(str(stmt))

        mod.install_immutability_triggers(SqliteAdapter(), "sqlite")
        with pytest.raises(sqlite3.IntegrityError) as exc_arch:
            conn.execute("UPDATE research_experiments SET status = 'DRAFT' WHERE id = 'e1'")
        assert "IMMUTABILITY_VIOLATION" in str(exc_arch.value)

        mod.remove_immutability_triggers(SqliteAdapter(), "sqlite")
        conn.execute("UPDATE research_experiments SET status = 'DRAFT' WHERE id = 'e1'")
        conn.close()


@pytest.mark.asyncio
async def test_commission_assumption_honesty_and_risk_overview(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Part 2D: Separate $5/lot conservative research benchmark from $0/lot Exness Demo Standard."""
    assert CommissionSchedule().source == "CONSERVATIVE_RESEARCH_BENCHMARK"
    assert DEFAULT_COST_MODEL.commission_source == "CONSERVATIVE_RESEARCH_BENCHMARK"
    assert DEFAULT_COST_MODEL.commission_round_turn_usd == 0.05

    res = await client.get("/api/v1/risk/monitor", headers=trader_auth_headers)
    assert res.status_code == 200
    cm = res.json()["cost_model"]
    assert cm["commission_per_lot_usd"] == 5.0
    assert cm["commission_source"] == "CONSERVATIVE_RESEARCH_BENCHMARK"
    assert cm["broker_verified_commission_per_lot_usd"] == 0.0
    assert "Exness Demo Standard #17000732096" in cm["broker_verified_commission_account"]
    assert "research benchmark" in cm["commission_assumption_note"].lower()


@pytest.mark.asyncio
async def test_news_status_and_admin_health_synthetic_disclosure(
    client: AsyncClient,
    admin_auth_headers: dict,
):
    """Part 2E: /market/news-status and /admin/system-health must explicitly disclose synthetic demo calendar."""
    news_res = await client.get("/api/v1/market/news-status?symbol=XAUUSD")
    assert news_res.status_code == 200
    news = news_res.json()
    assert news["provider_name"] == "institutional_mock_calendar"
    assert news["provider_status"] == "UNAVAILABLE"
    assert news["calendar_freshness_seconds"] is None
    assert news["is_synthetic"] is True
    assert news["provenance"] == "SYNTHETIC_DEMO_CALENDAR"
    assert "SYNTHETIC_DEMO_CALENDAR" in (news.get("disclaimer") or "")
    assert all(ev["event_status"] == "SYNTHETIC_DEMO" for ev in news["upcoming_events"])

    health_res = await client.get("/api/v1/admin/system-health", headers=admin_auth_headers)
    assert health_res.status_code == 200
    nc = health_res.json()["news_calendar"]
    assert nc["status"] == "synthetic_demo"
    assert nc["is_synthetic"] is True
    assert nc["blackout_monitoring_active"] is False
    assert nc["provenance"] == "SYNTHETIC_DEMO_CALENDAR"
