"""
Phase 15.4.4: Comprehensive Test Suite for Institutional Walk-Forward Validation
and Data Leakage Prevention.

All fixtures are strictly synthetic (SYNTHETIC_VALIDATION_FIXTURE_ONLY).
Tests:
1. Random shuffling strictly prohibited.
2. Independent reference verification of Expanding, Rolling, and Fixed-duration splits.
3. Exact boundary purging (label_end & information_available_utc overlap).
4. Disabled purging triggers BLOCKED fold integrity violation.
5. Post-boundary embargo (TIME_BASED, OBSERVATION_BASED, LABEL_HORIZON_AWARE) & fingerprints.
6. Missing / timezone-naive timestamps detection.
7. Duplicate & out-of-order chronological timestamps detection.
8. Future feature timestamps & lookahead causal perturbation probe.
9. Target leakage & near-unit collinearity detection.
10. Preprocessing & normalization leakage detection.
11. Deterministic fold & SHA-256 fingerprint reproducibility.
12. Experiment Management API integration, BLOCKED status gate, COMPLETED evidence gate, and RBAC.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import uuid
import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.quant.validation import (
    EmbargoConfig,
    EmbargoMode,
    InstitutionalValidationEngine,
    ObservationTimestampRecord,
    PreprocessorProvenance,
    PurgeConfig,
    SplitConfiguration,
    SplitMethod,
    generate_synthetic_timeline,
)


SYNTHETIC_DS_ID = "syn_xauusd_m5_validation_fixture"
SYNTHETIC_SHA = hashlib.sha256(b"SYNTHETIC_VALIDATION_FIXTURE_ONLY").hexdigest()


def test_random_shuffling_strictly_prohibited():
    """Requirement 2: Time-series validation must fail closed if shuffle=True."""
    with pytest.raises(ValueError, match="CHRONOLOGICAL_VIOLATION.*shuffle=True"):
        SplitConfiguration(
            split_method=SplitMethod.EXPANDING_WINDOW,
            train_window_seconds=3600.0,
            validation_window_seconds=1800.0,
            shuffle=True,
        )


def test_expanding_rolling_fixed_splits_against_reference():
    """
    Requirement 2 & 10: Independent reference calculation for Expanding, Rolling, and Fixed-duration boundaries.
    Timeline: 100 observations spaced every 300s (5m), starting 2026-11-01 00:00 UTC.
    Total span = 99 * 300 = 29,700s (8h 15m).
    Zero label overlap (horizon = 60s < 300s step) and zero embargo isolate pure split window math.
    """
    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    records = generate_synthetic_timeline(
        start_utc=t0,
        num_observations=100,
        step_seconds=300.0,
        label_horizon_seconds=60.0,
        info_latency_seconds=0.1,
    )

    no_purge = PurgeConfig(enabled=True, safety_margin_seconds=0.0)
    zero_emb = EmbargoConfig(mode=EmbargoMode.TIME_BASED, embargo_duration_seconds=0.0)

    # 1. EXPANDING WINDOW: train=3600s (12 obs), val=1800s (6 obs), test=1800s (6 obs), step=1800s
    cfg_exp = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        test_window_seconds=1800.0,
        step_seconds=1800.0,
        purge_config=no_purge,
        embargo_config=zero_emb,
    )
    rep_exp = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=cfg_exp,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_exp.overall_status == "READY"
    assert rep_exp.is_leak_free is True
    assert len(rep_exp.folds) >= 3

    # Independent reference check for Fold 0 & Fold 1:
    # Fold 0: Train=[0..11] (12 obs), Val=[12..17] (6 obs), Test=[18..23] (6 obs)
    f0 = rep_exp.folds[0]
    assert f0.train_count == 12
    assert f0.validation_count == 6
    assert f0.test_count == 6
    # Fold 1: Train expands by step=1800s (6 obs) -> [0..17] (18 obs), Val=[18..23] (6 obs), Test=[24..29] (6 obs)
    f1 = rep_exp.folds[1]
    assert f1.train_count == 18
    assert f1.validation_count == 6
    assert f1.test_count == 6

    # 2. ROLLING WINDOW: fixed 12-obs training window sliding forward by 6 obs
    cfg_roll = SplitConfiguration(
        split_method=SplitMethod.ROLLING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        test_window_seconds=1800.0,
        step_seconds=1800.0,
        purge_config=no_purge,
        embargo_config=zero_emb,
    )
    rep_roll = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=cfg_roll,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_roll.overall_status == "READY"
    assert rep_roll.folds[0].train_count == 12
    assert rep_roll.folds[1].train_count == 12
    assert rep_roll.folds[1].train_indices[0] == 6  # slid forward by 6 observations

    # 3. FIXED DURATION DISJOINT SPLITS with explicit train_val_gap=300s
    cfg_fix = SplitConfiguration(
        split_method=SplitMethod.FIXED_DURATION,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        train_val_gap_seconds=300.0,
        purge_config=no_purge,
        embargo_config=zero_emb,
    )
    rep_fix = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=cfg_fix,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_fix.overall_status == "READY"
    # Fold 0 train [0..11], gap at idx 12 (3600..3900), val [13..18]
    assert rep_fix.folds[0].train_count == 12
    assert rep_fix.folds[0].validation_indices[0] == 13


def test_label_interval_purging_exact_boundary():
    """
    Requirement 3 & 10: Label intervals overlapping val_start must be purged.
    Timeline: 30 observations every 300s (5m). Train=3600s (indices 0..11, val_start = 3600s).
    Label horizon = 900s (15m) + 0.1s latency -> labels at idx 9 (2700+900=3600.1 >= 3600),
    idx 10, idx 11 ALL overlap val_start=3600s!
    Idx 8 ends at 2400+900.1 = 3300.1 < 3600 -> kept!
    Exact purged count = 3 (indices 9, 10, 11).
    """
    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    records = generate_synthetic_timeline(
        start_utc=t0,
        num_observations=30,
        step_seconds=300.0,
        label_horizon_seconds=900.0,
        info_latency_seconds=0.1,
    )

    cfg = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        purge_config=PurgeConfig(enabled=True, purge_on_label_overlap=True, purge_on_info_availability=True),
        embargo_config=EmbargoConfig(mode=EmbargoMode.TIME_BASED, embargo_duration_seconds=0.0),
    )
    rep = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=cfg,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep.overall_status == "READY"
    assert rep.folds[0].raw_train_count == 12
    assert rep.folds[0].purged_count == 3
    assert rep.folds[0].purged_indices == [9, 10, 11]
    assert rep.folds[0].train_count == 9

    # Now disable purging -> boundary check MUST catch overlap and mark plan BLOCKED
    cfg_no_purge = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        purge_config=PurgeConfig(enabled=False),
        embargo_config=EmbargoConfig(mode=EmbargoMode.TIME_BASED, embargo_duration_seconds=0.0),
    )
    rep_blocked = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=cfg_no_purge,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_blocked.overall_status == "BLOCKED"
    assert rep_blocked.is_leak_free is False
    assert any(f.check_code == "DATA_CROSSING_PARTITION_BOUNDARIES" for f in rep_blocked.folds[0].leakage_findings)


def test_embargo_modes_time_observation_and_horizon_aware():
    """Requirement 4: Verify TIME_BASED, OBSERVATION_BASED, and LABEL_HORIZON_AWARE embargoes."""
    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    records = generate_synthetic_timeline(
        start_utc=t0,
        num_observations=40,
        step_seconds=300.0,
        label_horizon_seconds=600.0,  # 10m horizon
    )

    # 1. TIME_BASED: 600s embargo after Val (idx 12..17) removes first 2 Test obs (idx 18, 19)
    cfg_time = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        test_window_seconds=1800.0,
        embargo_config=EmbargoConfig(mode=EmbargoMode.TIME_BASED, embargo_duration_seconds=600.0),
    )
    rep_time = InstitutionalValidationEngine.build_validation_plan(
        records=records, split_config=cfg_time,
        dataset_id=SYNTHETIC_DS_ID, dataset_revision=1, dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_time.folds[0].embargoed_count == 2
    assert rep_time.folds[0].test_count == 4

    # 2. OBSERVATION_BASED: requires justification and removes exact N observations
    with pytest.raises(ValueError, match="justification"):
        EmbargoConfig(mode=EmbargoMode.OBSERVATION_BASED, embargo_observations=3, justification="too short")

    cfg_obs = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        test_window_seconds=1800.0,
        embargo_config=EmbargoConfig(
            mode=EmbargoMode.OBSERVATION_BASED,
            embargo_observations=3,
            justification="Account for 15-minute M5 autocorrelation memory across post-val boundary.",
        ),
    )
    rep_obs = InstitutionalValidationEngine.build_validation_plan(
        records=records, split_config=cfg_obs,
        dataset_id=SYNTHETIC_DS_ID, dataset_revision=1, dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_obs.folds[0].embargoed_count == 3
    assert rep_obs.folds[0].test_count == 3

    # 3. LABEL_HORIZON_AWARE: max horizon = 600s * 1.5 = 900s (3 bars)
    cfg_lh = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        test_window_seconds=1800.0,
        embargo_config=EmbargoConfig(mode=EmbargoMode.LABEL_HORIZON_AWARE, label_horizon_multiplier=1.5),
    )
    rep_lh = InstitutionalValidationEngine.build_validation_plan(
        records=records, split_config=cfg_lh,
        dataset_id=SYNTHETIC_DS_ID, dataset_revision=1, dataset_sha256=SYNTHETIC_SHA,
    )
    assert rep_lh.folds[0].embargoed_count == 3
    assert len(rep_lh.embargo_fingerprint) == 64


def test_leakage_detection_missing_duplicate_unordered_future_and_preprocessing():
    """Requirement 5 & 10: Detect and BLOCK missing/naive timestamps, duplicates, ordering, future features, target & preprocessing leakage."""
    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    base_records = generate_synthetic_timeline(start_utc=t0, num_observations=30, step_seconds=300.0)
    cfg = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
    )

    # 1. Missing information availability timestamp
    bad_missing = list(base_records)
    bad_missing[5] = ObservationTimestampRecord(
        index=5,
        observation_timestamp_utc=bad_missing[5].observation_timestamp_utc,
        label_start_timestamp_utc=bad_missing[5].label_start_timestamp_utc,
        label_end_timestamp_utc=bad_missing[5].label_end_timestamp_utc,
        information_available_utc=None,
    )
    r1 = InstitutionalValidationEngine.build_validation_plan(
        records=bad_missing, split_config=cfg, dataset_id=SYNTHETIC_DS_ID, dataset_revision=1, dataset_sha256=SYNTHETIC_SHA
    )
    assert r1.overall_status == "BLOCKED"
    assert any(f.check_code == "MISSING_INFO_AVAILABILITY_TIMESTAMPS" for f in r1.global_leakage_findings)

    # 2. Duplicate timestamp
    bad_dup = list(base_records)
    bad_dup[6] = ObservationTimestampRecord(
        index=6,
        observation_timestamp_utc=bad_dup[5].observation_timestamp_utc,
        label_start_timestamp_utc=bad_dup[5].label_start_timestamp_utc,
        label_end_timestamp_utc=bad_dup[5].label_end_timestamp_utc,
        information_available_utc=bad_dup[5].information_available_utc,
    )
    r2 = InstitutionalValidationEngine.build_validation_plan(
        records=bad_dup, split_config=cfg, dataset_id=SYNTHETIC_DS_ID, dataset_revision=1, dataset_sha256=SYNTHETIC_SHA
    )
    assert r2.overall_status == "BLOCKED"
    assert any(f.check_code == "DUPLICATE_OR_OVERLAPPING_LABELS" for f in r2.global_leakage_findings)

    # 3. Non-chronological out-of-order timestamps
    bad_order = list(base_records)
    bad_order[4], bad_order[5] = bad_order[5], bad_order[4]
    r3 = InstitutionalValidationEngine.build_validation_plan(
        records=bad_order, split_config=cfg, dataset_id=SYNTHETIC_DS_ID, dataset_revision=1, dataset_sha256=SYNTHETIC_SHA
    )
    assert r3.overall_status == "BLOCKED"
    assert any(f.check_code == "INVALID_CHRONOLOGICAL_ORDERING" for f in r3.global_leakage_findings)

    # 4. Future timestamps in features + lookahead causal perturbation probe
    feat_ts = [r.observation_timestamp_utc for r in base_records]
    feat_ts[10] = feat_ts[10] + timedelta(minutes=10)  # type: ignore

    def non_causal_centered_ma(arr: np.ndarray) -> np.ndarray:
        # Uses centered future values: t + 1 alters t
        out = arr.copy()
        out[:-1] = (arr[:-1] + arr[1:]) / 2.0
        return out

    r4 = InstitutionalValidationEngine.build_validation_plan(
        records=base_records,
        split_config=cfg,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
        feature_source_timestamps=feat_ts,
        feature_generator_probe=non_causal_centered_ma,
        probe_raw_inputs=np.arange(20, dtype=np.float64),
    )
    assert r4.overall_status == "BLOCKED"
    codes4 = {f.check_code for f in r4.global_leakage_findings}
    assert "FUTURE_TIMESTAMPS_IN_FEATURES" in codes4
    assert "FUTURE_OBSERVATIONS_FEATURE_LOOKAHEAD" in codes4

    # 5. Target leakage (forbidden target col + near-unit collinearity)
    rng = np.random.RandomState(42)
    y = rng.normal(0, 1, size=len(base_records))
    X = np.column_stack([rng.normal(0, 1, size=len(base_records)), y * 2.0 + 1.0])
    r5 = InstitutionalValidationEngine.build_validation_plan(
        records=base_records,
        split_config=cfg,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
        feature_columns=["close", "label"],
        feature_matrix=X,
        target_values=y,
    )
    assert r5.overall_status == "BLOCKED"
    assert any(f.check_code == "TARGET_LEAKAGE" for f in r5.global_leakage_findings)

    # 6. Preprocessing fitted outside training (FULL_DATASET normalization leakage)
    r6 = InstitutionalValidationEngine.build_validation_plan(
        records=base_records,
        split_config=cfg,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
        preprocessor_provenance=PreprocessorProvenance(fitted_on_partition="FULL_DATASET"),
    )
    assert r6.overall_status == "BLOCKED"
    codes6 = {f.check_code for f in r6.global_leakage_findings}
    assert "PREPROCESSING_OUTSIDE_TRAINING" in codes6
    assert "NORMALIZATION_LEAKAGE" in codes6


def test_deterministic_folds_and_fingerprint_reproducibility():
    """Requirement 6 & 10: Identical inputs generate bitwise identical fold counts and SHA-256 fingerprints."""
    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    records = generate_synthetic_timeline(start_utc=t0, num_observations=40, step_seconds=300.0)
    cfg = SplitConfiguration(
        split_method=SplitMethod.ROLLING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        random_seed=123,
    )
    r1 = InstitutionalValidationEngine.build_validation_plan(
        records=records, split_config=cfg, dataset_id=SYNTHETIC_DS_ID, dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA, software_git_commit_override="abc123",
    )
    r2 = InstitutionalValidationEngine.build_validation_plan(
        records=records, split_config=cfg, dataset_id=SYNTHETIC_DS_ID, dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA, software_git_commit_override="abc123",
    )
    assert r1.split_config_fingerprint == r2.split_config_fingerprint
    assert r1.embargo_fingerprint == r2.embargo_fingerprint
    assert [f.train_indices for f in r1.folds] == [f.train_indices for f in r2.folds]


@pytest.mark.asyncio
async def test_validation_api_experiment_integration_and_gates(
    client: AsyncClient,
    trader_auth_headers: dict,
    synthetic_phase14_manifests_when_absent,
):
    """Requirement 7 & 10: Verify Phase 15.4.3 experiment binding, BLOCKED gating, COMPLETED evidence gate, and API security."""
    # 1. Fetch allowlisted Phase 14 manifest (Rev 3 M1 has 209 bars across ~7 days)
    ds_res = await client.get("/api/v1/experiments/catalog/datasets")
    assert ds_res.status_code == 200
    m5_ds = next(d for d in ds_res.json() if d["dataset_id"] == "ds_xauusd_m5_6e4730a0eb7b99a2")

    # 2. Register Phase 15.4.3 Experiment
    exp_res = await client.post(
        "/api/v1/experiments",
        headers=trader_auth_headers,
        json={
            "name": "Phase 15.4.4 Bound Validation Experiment",
            "instrument": "XAUUSD",
            "strategy_id": "wf_test_strat",
            "strategy_version": "1.0.0",
            "timeframe": m5_ds["timeframe"],
            "dataset_id": m5_ds["dataset_id"],
            "dataset_revision": m5_ds["dataset_revision"],
            "dataset_sha256": m5_ds["dataset_sha256"],
            "sample_start_utc": m5_ds["sample_start_utc"],
            "sample_end_utc": m5_ds["sample_end_utc"],
            "cost_model_id": "conservative_spot_gold",
            "random_seed": 42,
        },
    )
    assert exp_res.status_code == 201
    exp_id = exp_res.json()["id"]

    # 3. Unauthenticated creation blocked (401)
    unauth = await client.post(
        "/api/v1/validation/plans",
        json={
            "experiment_id": exp_id,
            "train_window_seconds": 86400.0,
            "validation_window_seconds": 43200.0,
        },
    )
    assert unauth.status_code == 401

    # 4. Creating a plan with FULL_DATASET preprocessing marks status=BLOCKED and cannot be completed
    blocked_res = await client.post(
        "/api/v1/validation/plans",
        headers=trader_auth_headers,
        json={
            "experiment_id": exp_id,
            "split_method": "EXPANDING_WINDOW",
            "train_window_seconds": 86400.0,
            "validation_window_seconds": 43200.0,
            "preprocessor_scope": "FULL_DATASET",
        },
    )
    assert blocked_res.status_code == 201
    blocked_plan = blocked_res.json()
    assert blocked_plan["status"] == "BLOCKED"
    assert blocked_plan["is_leak_free"] is False

    # Cannot complete a BLOCKED validation plan (409)
    comp_blocked = await client.post(
        f"/api/v1/validation/plans/{blocked_plan['id']}/complete",
        headers=trader_auth_headers,
        json={
            "execution_evidence": {
                "runner_id": "test",
                "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "execution_evidence_hash": "a" * 32,
            }
        },
    )
    assert comp_blocked.status_code == 409

    # 5. Clean validation plan gets status=READY and stores fingerprints & folds
    ready_res = await client.post(
        "/api/v1/validation/plans",
        headers=trader_auth_headers,
        json={
            "experiment_id": exp_id,
            "split_method": "ROLLING_WINDOW",
            "train_window_seconds": 86400.0,
            "validation_window_seconds": 43200.0,
            "test_window_seconds": 43200.0,
            "preprocessor_scope": "TRAIN_ONLY",
            "random_seed": 42,
        },
    )
    assert ready_res.status_code == 201
    ready_plan = ready_res.json()
    assert ready_plan["status"] == "READY"
    assert ready_plan["is_leak_free"] is True
    assert ready_plan["total_folds"] >= 1
    assert ready_plan["experiment_id"] == exp_id
    assert len(ready_plan["config_fingerprint"]) == 64

    # 6. Cannot complete READY plan without verified execution evidence (422)
    comp_missing_ev = await client.post(
        f"/api/v1/validation/plans/{ready_plan['id']}/complete",
        headers=trader_auth_headers,
        json={"execution_evidence": {}},
    )
    assert comp_missing_ev.status_code == 422

    # 7. Synthetic preview endpoint rejects shuffle=True (422) and works read-only
    bad_prev = await client.post(
        "/api/v1/validation/plans/preview-synthetic",
        json={
            "sample_start_utc": m5_ds["sample_start_utc"],
            "sample_end_utc": m5_ds["sample_end_utc"],
            "train_window_seconds": 86400.0,
            "validation_window_seconds": 43200.0,
            "shuffle": True,
        },
    )
    assert bad_prev.status_code == 422

    ok_prev = await client.post(
        "/api/v1/validation/plans/preview-synthetic",
        json={
            "sample_start_utc": m5_ds["sample_start_utc"],
            "sample_end_utc": m5_ds["sample_end_utc"],
            "train_window_seconds": 86400.0,
            "validation_window_seconds": 43200.0,
            "test_window_seconds": 43200.0,
        },
    )
    assert ok_prev.status_code == 200
    assert ok_prev.json()["is_synthetic_schedule_preview"] is True
    assert ok_prev.json()["overall_status"] == "READY"
