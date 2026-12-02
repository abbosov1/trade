"""
Phase 15.4.3: Comprehensive Test Suite for Institutional Quantitative Experiment Management.

Uses synthetic metadata fixtures explicitly labeled as synthetic (SYNTHETIC_FIXTURE_ONLY)
alongside read-only Phase 14 JSON manifest inspection (zero Parquet reads, zero holdout access).

Covers:
1. Canonical configuration fingerprinting (determinism & sensitivity).
2. Immutable COMPLETED & ARCHIVED experiment records + append-only revision SQLite triggers.
3. Version history & field-level configuration diffs.
4. Explicit dataset allowlist & provenance validation (revision, SHA-256, instrument, timeframe, date-range).
5. Unknown / unapproved dataset rejection (allowlist enforcement).
6. Protected / contaminated dataset rejection (holdout, development_dataset, XAUUSD_M1.parquet).
7. Side-by-side experiment comparison & strict comparability / ranking guards.
8. Standardized results schema & verified execution evidence gate for COMPLETED.
9. Experiment lifecycle state machine & cloning reproducibility.
10. API security (401 unauthenticated, 403 readonly role, 409 immutability, 422 validation).
"""

from datetime import datetime, timezone
import hashlib
from typing import Dict, Any
import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.security import create_access_token, hash_password
from backend.app.models.user import User
from backend.app.quant.experiments import (
    DatasetCatalogEntry,
    ExperimentImmutabilityViolationError,
    ExperimentManagementService,
    ExperimentStatus,
    ExperimentValidationError,
    ResearchDatasetCatalog,
    build_canonical_experiment_payload,
    compute_canonical_config_hash,
    get_default_dataset_catalog,
)
from backend.app.quant.experiments.provenance import DatasetSecurityError


SYNTHETIC_SHA256 = hashlib.sha256(b"SYNTHETIC_FIXTURE_ONLY_M5_XAUUSD_REV1").hexdigest()
SYNTHETIC_SHA256_REV2 = hashlib.sha256(b"SYNTHETIC_FIXTURE_ONLY_M5_XAUUSD_REV2").hexdigest()


def build_synthetic_catalog() -> ResearchDatasetCatalog:
    """Builds an isolated catalog containing only explicitly tagged synthetic fixtures."""
    cat = ResearchDatasetCatalog(load_phase14_manifests=False)
    cat.register_entry(
        DatasetCatalogEntry(
            dataset_id="syn_xauusd_m5_fixture_01",
            dataset_revision=1,
            dataset_version="1.0.0-synthetic",
            dataset_sha256=SYNTHETIC_SHA256,
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 15, 23, 55, tzinfo=timezone.utc),
            data_quality_status="SYNTHETIC_FIXTURE_ONLY",
            eligibility_status="SYNTHETIC_FIXTURE_ONLY",
            confirmatory_evaluation_eligible=False,
            eligible_bars_retained=500,
            manifest_source_path="synthetic://fixtures/syn_xauusd_m5_fixture_01.json",
            is_synthetic=True,
            provenance_notes="SYNTHETIC_FIXTURE_ONLY for unit tests",
        )
    )
    cat.register_entry(
        DatasetCatalogEntry(
            dataset_id="syn_xauusd_m5_fixture_01",
            dataset_revision=2,
            dataset_version="2.0.0-synthetic",
            dataset_sha256=SYNTHETIC_SHA256_REV2,
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 20, 23, 55, tzinfo=timezone.utc),
            data_quality_status="SYNTHETIC_FIXTURE_ONLY",
            eligibility_status="SYNTHETIC_FIXTURE_ONLY",
            confirmatory_evaluation_eligible=False,
            eligible_bars_retained=750,
            manifest_source_path="synthetic://fixtures/syn_xauusd_m5_fixture_01_rev2.json",
            is_synthetic=True,
            provenance_notes="SYNTHETIC_FIXTURE_ONLY rev 2",
        )
    )
    return cat


def test_canonical_configuration_fingerprints_deterministic_and_sensitive():
    """Verify canonical serialization produces identical SHA-256 for identical inputs and shifts on any material change."""
    base_kwargs: Dict[str, Any] = {
        "instrument": "XAUUSD",
        "strategy_id": "mean_reversion_v1",
        "strategy_version": "1.0.0",
        "timeframe": "M5",
        "dataset_id": "syn_xauusd_m5_fixture_01",
        "dataset_revision": 1,
        "dataset_sha256": SYNTHETIC_SHA256,
        "sample_start_utc": datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
        "sample_end_utc": datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc),
        "entry_config": {"z_entry": 2.0, "ema_fast": 9, "ema_slow": 21},
        "exit_config": {"tp_atr": 2.2, "sl_atr": 1.2, "max_bars": 16},
        "risk_config": {"risk_per_trade": 0.01, "max_daily_dd": 0.03},
        "cost_model_id": "conservative_spot_gold",
        "cost_model_version": "2.0.0",
        "cost_model_fingerprint": "abc123costfp",
        "stat_config": {"confidence_level": 0.95, "bootstrap_replications": 1000},
        "annualization_config": {"mode": "DAILY_252", "periods_per_year": 252.0},
        "random_seed": 42,
        "software_git_commit": "deadbeef123456",
    }

    # Identical payload with shuffled key insertion order inside nested dicts
    reordered_kwargs = dict(base_kwargs)
    reordered_kwargs["entry_config"] = {"ema_slow": 21, "ema_fast": 9, "z_entry": 2.0}
    reordered_kwargs["exit_config"] = {"max_bars": 16, "sl_atr": 1.2, "tp_atr": 2.2}

    h1 = compute_canonical_config_hash(build_canonical_experiment_payload(**base_kwargs))
    h2 = compute_canonical_config_hash(build_canonical_experiment_payload(**reordered_kwargs))
    assert len(h1) == 64
    assert h1 == h2

    # Changing any material parameter changes fingerprint
    for field_name, new_val in [
        ("strategy_version", "1.0.1"),
        ("random_seed", 43),
        ("cost_model_id", "baseline_ecn"),
        ("entry_config", {"z_entry": 2.1, "ema_fast": 9, "ema_slow": 21}),
        ("risk_config", {"risk_per_trade": 0.005, "max_daily_dd": 0.03}),
    ]:
        mutated = dict(base_kwargs)
        mutated[field_name] = new_val
        h_mut = compute_canonical_config_hash(build_canonical_experiment_payload(**mutated))
        assert h_mut != h1, f"Fingerprint did not change when '{field_name}' changed!"


def test_dataset_allowlist_provenance_and_protected_data_rejection(
    synthetic_phase14_manifests_when_absent,
):
    """Verify explicit allowlist enforcement, Phase 14 manifest metadata compatibility, and protected path rejection."""
    # 1. Default catalog loads Phase 14 metadata cleanly without Parquet access
    real_cat = get_default_dataset_catalog()
    entries = real_cat.list_entries()
    assert len(entries) >= 6  # M1 & M5 rev 1, 2, 3
    m5_rev3 = real_cat.get_entry("ds_xauusd_m5_6e4730a0eb7b99a2", 3)
    assert m5_rev3 is not None
    assert m5_rev3.instrument == "XAUUSD"
    assert m5_rev3.timeframe == "M5"
    assert m5_rev3.confirmatory_evaluation_eligible is False

    # 2. Protected / contaminated inputs raise DatasetSecurityError immediately
    syn_cat = build_synthetic_catalog()
    for bad_id in ["xauusd_holdout_2026", "raw_2026_test", "development_dataset_v1", "XAUUSD_M1.parquet"]:
        with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
            syn_cat.validate_dataset_provenance(
                dataset_id=bad_id,
                dataset_revision=1,
                dataset_sha256=SYNTHETIC_SHA256,
                instrument="XAUUSD",
                timeframe="M5",
                sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
                sample_end_utc=datetime(2026, 11, 5, tzinfo=timezone.utc),
            )

    with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
        syn_cat.validate_dataset_provenance(
            dataset_id="syn_xauusd_m5_fixture_01",
            dataset_revision=1,
            dataset_sha256=SYNTHETIC_SHA256,
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 5, tzinfo=timezone.utc),
            dataset_path_hint="data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet",
        )

    # 3. Unknown dataset (not in allowlist) is rejected even with clean name
    res_unknown = syn_cat.validate_dataset_provenance(
        dataset_id="clean_sounding_unapproved_dataset",
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        instrument="XAUUSD",
        timeframe="M5",
        sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )
    assert res_unknown.is_valid is False
    assert res_unknown.checks["allowlist_match"] is False

    # 4. SHA-256 mismatch rejected
    res_sha = syn_cat.validate_dataset_provenance(
        dataset_id="syn_xauusd_m5_fixture_01",
        dataset_revision=1,
        dataset_sha256="0" * 64,
        instrument="XAUUSD",
        timeframe="M5",
        sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )
    assert res_sha.is_valid is False
    assert res_sha.checks["sha256_match"] is False

    # 5. Instrument & Timeframe & Date range mismatches rejected
    res_tf = syn_cat.validate_dataset_provenance(
        dataset_id="syn_xauusd_m5_fixture_01",
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        instrument="EURUSD",
        timeframe="H1",
        sample_start_utc=datetime(2026, 10, 1, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )
    assert res_tf.is_valid is False
    assert res_tf.checks["instrument_match"] is False
    assert res_tf.checks["timeframe_match"] is False
    assert res_tf.checks["date_range_valid"] is False

    # 6. Valid synthetic provenance passes
    res_ok = syn_cat.validate_dataset_provenance(
        dataset_id="syn_xauusd_m5_fixture_01",
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        instrument="XAUUSD",
        timeframe="M5",
        sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 10, tzinfo=timezone.utc),
    )
    assert res_ok.is_valid is True
    assert res_ok.validation_status == "PASSED"


@pytest.mark.asyncio
async def test_experiment_lifecycle_revisions_cloning_and_immutability(db_session: AsyncSession):
    """Verify creation, draft edits with diff history, cloning, COMPLETED evidence gate, and strict immutability."""
    syn_cat = build_synthetic_catalog()

    exp = await ExperimentManagementService.create_experiment(
        db_session,
        name="Synthetic XAUUSD MeanRev Baseline",
        strategy_id="syn_mr_v1",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id="syn_xauusd_m5_fixture_01",
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 10, tzinfo=timezone.utc),
        entry_config={"z_threshold": 2.0},
        exit_config={"tp_atr": 2.2, "sl_atr": 1.2},
        risk_config={"risk_pct": 0.01},
        cost_model_id="conservative_spot_gold",
        random_seed=42,
        actor="researcher@test",
        catalog=syn_cat,
    )
    assert exp.status == ExperimentStatus.DRAFT.value
    assert exp.current_revision == 1
    assert len(exp.revisions) == 1
    orig_fp = exp.config_fingerprint

    # Edit draft -> updates fingerprint & appends revision 2 with diff_summary
    edited = await ExperimentManagementService.update_experiment(
        db_session,
        exp.id,
        updates={"entry_config": {"z_threshold": 2.5}, "cost_model_id": "baseline_ecn"},
        actor="researcher@test",
        change_reason="Tightened Z-score entry & switched to baseline_ecn",
        catalog=syn_cat,
    )
    assert edited.current_revision == 2
    assert len(edited.revisions) == 2
    assert edited.config_fingerprint != orig_fp
    assert "entry_config" in edited.revisions[1].diff_summary
    assert "cost_model_id" in edited.revisions[1].diff_summary

    # Transition DRAFT -> READY
    ready_exp = await ExperimentManagementService.transition_experiment(
        db_session,
        exp.id,
        target_status=ExperimentStatus.READY.value,
        actor="researcher@test",
        reason="Provenance and cost specs validated",
        catalog=syn_cat,
    )
    assert ready_exp.status == ExperimentStatus.READY.value

    # Cannot transition to COMPLETED without verified execution evidence
    with pytest.raises(ExperimentValidationError, match="COMPLETED_REQUIRES_VERIFIED_EVIDENCE"):
        await ExperimentManagementService.transition_experiment(
            db_session,
            exp.id,
            target_status=ExperimentStatus.COMPLETED.value,
            actor="researcher@test",
            execution_evidence=None,
            result_data=None,
        )

    # Cannot transition to COMPLETED with mismatched cost_model_fingerprint
    with pytest.raises(ExperimentValidationError, match="FINGERPRINT_MISMATCH"):
        await ExperimentManagementService.transition_experiment(
            db_session,
            exp.id,
            target_status=ExperimentStatus.COMPLETED.value,
            actor="researcher@test",
            execution_evidence={
                "runner_id": "synthetic_verifier",
                "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "execution_evidence_hash": "a" * 32,
                "verified_trade_count": 40,
            },
            result_data={
                "trade_count": 40,
                "financing_cost_completeness": "COMPLETE",
                "cost_model_fingerprint": "wrong_fingerprint",
                "statistical_model_fingerprint": ready_exp.stat_config_fingerprint,
            },
        )

    # Valid verified execution evidence allows COMPLETED & locks record
    completed = await ExperimentManagementService.transition_experiment(
        db_session,
        exp.id,
        target_status=ExperimentStatus.COMPLETED.value,
        actor="researcher@test",
        reason="Verified synthetic benchmark result attached",
        execution_evidence={
            "runner_id": "synthetic_verifier_v1",
            "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "execution_evidence_hash": "b" * 32,
            "verified_trade_count": 40,
        },
        result_data={
            "gross_pnl_usd": 420.0,
            "net_pnl_usd": 310.0,
            "expectancy_usd": 7.75,
            "profit_factor": 1.35,
            "profit_factor_status": "DEFINED",
            "win_rate": 0.525,
            "max_drawdown_usd": 120.0,
            "max_drawdown_pct": 1.2,
            "sharpe_ratio": 1.15,
            "sortino_ratio": 1.60,
            "calmar_ratio": 2.40,
            "confidence_intervals_json": {"hac_ci_95": [-1.2, 16.7]},
            "effective_sample_size": 34.5,
            "trade_count": 40,
            "total_transaction_costs_usd": 110.0,
            "financing_cost_completeness": "COMPLETE",
            "validation_status": "VERIFIED",
            "cost_model_fingerprint": ready_exp.cost_model_fingerprint,
            "statistical_model_fingerprint": ready_exp.stat_config_fingerprint,
        },
    )
    assert completed.status == ExperimentStatus.COMPLETED.value
    assert completed.is_locked is True
    assert completed.result is not None
    assert completed.result.cost_model_fingerprint == completed.cost_model_fingerprint

    # Immutable COMPLETED record rejects edits & transitions
    with pytest.raises(ExperimentImmutabilityViolationError, match="IMMUTABILITY_VIOLATION"):
        await ExperimentManagementService.update_experiment(
            db_session,
            completed.id,
            updates={"name": "Tampered Name"},
            actor="researcher@test",
            catalog=syn_cat,
        )

    with pytest.raises(ExperimentImmutabilityViolationError, match="IMMUTABILITY_VIOLATION"):
        await ExperimentManagementService.transition_experiment(
            db_session,
            completed.id,
            target_status=ExperimentStatus.DRAFT.value,
            actor="researcher@test",
        )

    completed_id = completed.id
    completed_fp = completed.config_fingerprint
    await db_session.commit()

    # DB-level trigger blocks direct UPDATE/DELETE on research_experiment_revisions
    with pytest.raises((IntegrityError, OperationalError)):
        await db_session.execute(
            text("UPDATE research_experiment_revisions SET action = 'TAMPERED' WHERE experiment_id = :eid"),
            {"eid": completed_id},
        )
    await db_session.rollback()

    with pytest.raises((IntegrityError, OperationalError)):
        await db_session.execute(
            text("DELETE FROM research_experiment_revisions WHERE experiment_id = :eid"),
            {"eid": completed_id},
        )
    await db_session.rollback()

    # Clone completed experiment -> new DRAFT preserving exact configuration fingerprint
    cloned = await ExperimentManagementService.clone_experiment(
        db_session,
        completed_id,
        new_name="Cloned MeanRev Check",
        actor="researcher@test",
        catalog=syn_cat,
    )
    assert cloned.id != completed_id
    assert cloned.status == ExperimentStatus.DRAFT.value
    assert cloned.is_locked is False
    assert cloned.parent_experiment_id == completed_id
    assert cloned.config_fingerprint == completed_fp


@pytest.mark.asyncio
async def test_experiment_comparison_and_comparability_guards(db_session: AsyncSession):
    """Verify comparison reports diffs cleanly and blocks ranking when experiments are unexecuted or mismatched."""
    syn_cat = build_synthetic_catalog()

    e1 = await ExperimentManagementService.create_experiment(
        db_session,
        name="Compare Draft A",
        strategy_id="syn_cmp",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id="syn_xauusd_m5_fixture_01",
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 10, tzinfo=timezone.utc),
        entry_config={"z": 2.0},
        exit_config={"tp": 2.0},
        risk_config={"risk": 0.01},
        cost_model_id="conservative_spot_gold",
        actor="researcher@test",
        catalog=syn_cat,
    )
    e2 = await ExperimentManagementService.create_experiment(
        db_session,
        name="Compare Draft B (Rev 2 + Extreme Cost)",
        strategy_id="syn_cmp",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id="syn_xauusd_m5_fixture_01",
        dataset_revision=2,
        dataset_sha256=SYNTHETIC_SHA256_REV2,
        sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 18, tzinfo=timezone.utc),
        entry_config={"z": 2.5},
        exit_config={"tp": 2.0},
        risk_config={"risk": 0.01},
        cost_model_id="stress_test_extreme",
        actor="researcher@test",
        catalog=syn_cat,
    )

    cmp_res = await ExperimentManagementService.compare_experiments(db_session, [e1.id, e2.id])
    assert cmp_res["is_comparable"] is False
    assert cmp_res["ranking_permitted"] is False
    assert cmp_res["cost_models_differ"] is True
    reasons = " ".join(cmp_res["incomparability_reasons"])
    assert "MISMATCHED_DATASET_PROVENANCE" in reasons
    assert "MISMATCHED_SAMPLE_WINDOWS" in reasons
    assert "NO_VERIFIED_RESULTS" in reasons
    assert "cost_model_id" in cmp_res["experiments"][1]["diff_vs_baseline"]


@pytest.mark.asyncio
async def test_experiments_api_security_and_end_to_end_flows(
    client: AsyncClient,
    db_session: AsyncSession,
    trader_auth_headers: dict,
    synthetic_phase14_manifests_when_absent,
):
    """Verify API authentication/RBAC (401 unauth, 403 readonly), allowlist catalog, protected rejection, and CRUD."""
    # Create readonly user
    readonly_email = f"readonly_{uuid.uuid4().hex[:6]}@institutional-quant.com"
    ro_user = User(
        email=readonly_email,
        hashed_password=hash_password("ReadOnly123!"),
        role="readonly",
        is_active=True,
    )
    db_session.add(ro_user)
    await db_session.flush()
    ro_token = create_access_token(subject=ro_user.id, role="readonly")
    ro_headers = {"Authorization": f"Bearer {ro_token}"}

    # 1. Public/read catalogs return approved Phase 14 manifests & Phase 15.4.1 cost models
    ds_res = await client.get("/api/v1/experiments/catalog/datasets")
    assert ds_res.status_code == 200
    datasets = ds_res.json()
    assert len(datasets) >= 6
    target_ds = next(d for d in datasets if d["dataset_id"] == "ds_xauusd_m5_6e4730a0eb7b99a2")

    cm_res = await client.get("/api/v1/experiments/catalog/cost-models")
    assert cm_res.status_code == 200
    cost_models = cm_res.json()
    assert any(c["cost_model_id"] == "conservative_spot_gold" for c in cost_models)

    payload = {
        "name": "API Governance Verification Draft",
        "description": "Metadata registration over Phase 14 Rev 3 manifest (no execution)",
        "instrument": "XAUUSD",
        "strategy_id": "regime_trend_v1",
        "strategy_version": "1.0.0",
        "timeframe": target_ds["timeframe"],
        "dataset_id": target_ds["dataset_id"],
        "dataset_revision": target_ds["dataset_revision"],
        "dataset_sha256": target_ds["dataset_sha256"],
        "sample_start_utc": target_ds["sample_start_utc"],
        "sample_end_utc": target_ds["sample_end_utc"],
        "entry_config": {"ema_fast": 9, "ema_slow": 21},
        "exit_config": {"tp_atr": 2.2, "sl_atr": 1.2},
        "risk_config": {"risk_per_trade": 0.01},
        "cost_model_id": "conservative_spot_gold",
        "random_seed": 42,
    }

    # 2. Unauthenticated mutation rejected with 401
    unauth = await client.post("/api/v1/experiments", json=payload)
    assert unauth.status_code == 401

    # 3. Readonly role mutation rejected with 403
    ro_resp = await client.post("/api/v1/experiments", headers=ro_headers, json=payload)
    assert ro_resp.status_code == 403

    # 4. Protected dataset reference rejected with 403 Security Violation
    bad_payload = dict(payload)
    bad_payload["dataset_id"] = "xauusd_holdout_2026_leak"
    sec_resp = await client.post("/api/v1/experiments", headers=trader_auth_headers, json=bad_payload)
    assert sec_resp.status_code == 403

    # 5. Valid creation succeeds (201)
    create_resp = await client.post("/api/v1/experiments", headers=trader_auth_headers, json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["status"] == "DRAFT"
    assert len(created["config_fingerprint"]) == 64

    # 6. Edit draft succeeds
    patch_resp = await client.patch(
        f"/api/v1/experiments/{created['id']}",
        headers=trader_auth_headers,
        json={"name": "API Governance Verification Updated", "random_seed": 99},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["current_revision"] == 2
    assert patch_resp.json()["config_fingerprint"] != created["config_fingerprint"]

    # 7. History endpoint returns 2 revisions
    hist_resp = await client.get(f"/api/v1/experiments/{created['id']}/history")
    assert hist_resp.status_code == 200
    assert len(hist_resp.json()) == 2

    # 8. Clone endpoint creates linked DRAFT
    clone_resp = await client.post(
        f"/api/v1/experiments/{created['id']}/clone",
        headers=trader_auth_headers,
        json={"new_name": "Cloned API Governance"},
    )
    assert clone_resp.status_code == 201
    cloned = clone_resp.json()
    assert cloned["parent_experiment_id"] == created["id"]

    # 9. Compare endpoint blocks ranking for unexecuted drafts
    cmp_resp = await client.post(
        "/api/v1/experiments/compare",
        json={"experiment_ids": [created["id"], cloned["id"]]},
    )
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert cmp_data["ranking_permitted"] is False

    # 10. Transition to COMPLETED without evidence rejected (422)
    bad_comp = await client.post(
        f"/api/v1/experiments/{created['id']}/transition",
        headers=trader_auth_headers,
        json={"target_status": "COMPLETED"},
    )
    assert bad_comp.status_code == 422

    # 11. Archive works and locks future edits (409)
    arch_resp = await client.post(
        f"/api/v1/experiments/{created['id']}/archive",
        headers=trader_auth_headers,
        json={"reason": "Test complete"},
    )
    assert arch_resp.status_code == 200
    assert arch_resp.json()["status"] == "ARCHIVED"

    locked_edit = await client.patch(
        f"/api/v1/experiments/{created['id']}",
        headers=trader_auth_headers,
        json={"name": "Should Fail"},
    )
    assert locked_edit.status_code == 409
