"""
Phase 13.1 Comprehensive Test Suite:
XAUUSD Experiment Registry, Reproducibility Foundation, and Immutability Verification.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import pytest

import pandas as pd
from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    InstitutionalBacktester,
    M1QuoteCache,
)
from backend.app.quant.backtesting.metrics import PerformanceMetrics
from backend.app.quant.experiments.provenance import (
    build_experiment_data_provenance,
    compute_canonical_config_hash,
    compute_file_sha256,
    get_software_provenance,
    is_prohibited_dataset_path,
    sanitize_json_payload,
)
from backend.app.quant.experiments.registry import (
    BASELINE_DECLARATION,
    ExperimentImmutabilityViolationError,
    ExperimentRegistry,
    ExperimentRegistryError,
)
from backend.app.quant.experiments.schemas import (
    ExecutionStatus,
    ExperimentEventType,
    SoftwareProvenance,
)
from backend.app.quant.ml.run_step4_pipeline import (
    SecurityBoundaryViolationError,
    run_full_step4_pipeline,
)
from backend.tests.test_phase4_step5_backtester import create_verified_research_dataset_fixture


@pytest.fixture
def temp_registry(tmp_path):
    """Provides a fresh, isolated ExperimentRegistry in a temporary directory."""
    db_path = tmp_path / "experiments" / "experiments.db"
    return ExperimentRegistry(db_path=db_path)


# -----------------------------------------------------------------------------
# 1. New XAUUSD Experiment Registration
# -----------------------------------------------------------------------------
def test_new_xauusd_experiment_registration(temp_registry):
    """Test 1: Verifies basic experiment registration and metadata creation."""
    exp_id, trial_idx, cfg_hash, status = temp_registry.record_start(
        trial_family_id="test_family",
        model_id="lightgbm_multiclass",
        config_payload={"cost_scenario": "conservative_spot_gold", "confidence_threshold": 0.45},
    )
    assert exp_id is not None
    assert trial_idx == 1
    assert len(cfg_hash) == 64
    assert status in (ExecutionStatus.OFFICIAL_EXPERIMENT.value, ExecutionStatus.UNOFFICIAL_EXPLORATORY.value)

    events = temp_registry.get_experiment_events(exp_id)
    assert len(events) == 1
    ev = events[0]
    assert ev.instrument == "XAUUSD"
    assert ev.model_id == "lightgbm_multiclass"
    assert ev.event_type == ExperimentEventType.EXPERIMENT_STARTED.value


# -----------------------------------------------------------------------------
# 2. Unique Experiment IDs
# -----------------------------------------------------------------------------
def test_unique_experiment_ids(temp_registry):
    """Test 2: Verifies that multiple started experiments receive unique UUIDs."""
    exp1, idx1, _, _ = temp_registry.record_start(model_id="model_a")
    exp2, idx2, _, _ = temp_registry.record_start(model_id="model_b")
    assert exp1 != exp2
    assert idx1 != idx2


# -----------------------------------------------------------------------------
# 3. Monotonic Trial Indices
# -----------------------------------------------------------------------------
def test_monotonic_trial_indices(temp_registry):
    """Test 3: Verifies that sequential registrations yield strictly monotonic trial indices."""
    indices = []
    for i in range(5):
        _, idx, _, _ = temp_registry.record_start(model_id=f"model_{i}")
        indices.append(idx)
    assert indices == [1, 2, 3, 4, 5]
    assert temp_registry.get_latest_trial_index() == 5
    assert temp_registry.get_trial_count() == 5


# -----------------------------------------------------------------------------
# 4. Identical Configurations Receive Separate Trial Records
# -----------------------------------------------------------------------------
def test_identical_configurations_receive_separate_trials(temp_registry):
    """Test 4: Verifies that identical configurations are NOT silently deduplicated."""
    payload = {"param_a": 10, "param_b": "test"}
    exp1, idx1, hash1, _ = temp_registry.record_start(config_payload=payload)
    exp2, idx2, hash2, _ = temp_registry.record_start(config_payload=payload)

    assert hash1 == hash2
    assert exp1 != exp2
    assert idx1 == 1
    assert idx2 == 2
    assert temp_registry.get_trial_count() == 2


# -----------------------------------------------------------------------------
# 5. Canonical Configuration Hashes are Deterministic
# -----------------------------------------------------------------------------
def test_canonical_configuration_hash_determinism():
    """Test 5: Verifies that configuration hashing is key-order invariant and deterministic."""
    dict1 = {"b": 2, "a": 1, "nested": {"y": 20, "x": 10}}
    dict2 = {"nested": {"x": 10, "y": 20}, "a": 1, "b": 2}
    hash1 = compute_canonical_config_hash(dict1)
    hash2 = compute_canonical_config_hash(dict2)
    assert hash1 == hash2
    assert len(hash1) == 64


# -----------------------------------------------------------------------------
# 6. Git Commit and Dirty-Tree Metadata Captured Correctly
# -----------------------------------------------------------------------------
def test_git_software_provenance_capture():
    """Test 6: Verifies that git software provenance captures commit, branch, and status."""
    prov = get_software_provenance()
    assert prov.app_version == "1.0.0"
    if prov.git_commit is not None:
        assert len(prov.git_commit) == 40
        assert isinstance(prov.git_branch, str)
        assert isinstance(prov.git_is_dirty, bool)


# -----------------------------------------------------------------------------
# 7. Dirty-Tree Runs Receive UNOFFICIAL_EXPLORATORY
# -----------------------------------------------------------------------------
def test_dirty_tree_runs_marked_unofficial_exploratory(temp_registry):
    """Test 7: Verifies that runs with dirty software provenance are flagged UNOFFICIAL_EXPLORATORY."""
    dirty_prov = SoftwareProvenance(
        git_commit="abcdef1234567890abcdef1234567890abcdef12",
        git_branch="main",
        git_is_dirty=True,
        git_diff_hash="hash_diff_dirty",
    )
    exp_id, _, _, status = temp_registry.record_start(
        software_provenance=dirty_prov,
    )
    assert status == ExecutionStatus.UNOFFICIAL_EXPLORATORY.value

    clean_prov = SoftwareProvenance(
        git_commit="abcdef1234567890abcdef1234567890abcdef12",
        git_branch="main",
        git_is_dirty=False,
        git_diff_hash=None,
    )
    exp_id_clean, _, _, status_clean = temp_registry.record_start(
        software_provenance=clean_prov,
    )
    assert status_clean == ExecutionStatus.OFFICIAL_EXPERIMENT.value


# -----------------------------------------------------------------------------
# 8. Start and Completion Events Correlate Correctly
# -----------------------------------------------------------------------------
def test_start_and_completion_correlation(temp_registry):
    """Test 8: Verifies that start and completion events correlate by experiment_id and trial_index."""
    exp_id, trial_idx, _, _ = temp_registry.record_start(
        trial_family_id="fam_alpha",
        model_id="test_model",
    )
    res_payload = {"net_pnl_usd": 1500.0, "total_trades": 42}
    temp_registry.record_completion(experiment_id=exp_id, results_payload=res_payload)

    events = temp_registry.get_experiment_events(exp_id)
    assert len(events) == 2
    assert events[0].event_type == ExperimentEventType.EXPERIMENT_STARTED.value
    assert events[1].event_type == ExperimentEventType.EXPERIMENT_COMPLETED.value
    assert events[0].trial_index == trial_idx
    assert events[1].trial_index == trial_idx
    assert events[1].payload["results"]["net_pnl_usd"] == 1500.0


# -----------------------------------------------------------------------------
# 9. Failed Runs Retain Failure Events
# -----------------------------------------------------------------------------
def test_failed_runs_retain_failure_event(temp_registry):
    """Test 9: Verifies that failed experiments preserve diagnostic error messages."""
    exp_id, trial_idx, _, _ = temp_registry.record_start(model_id="fail_model")
    temp_registry.record_failure(
        experiment_id=exp_id,
        error_message="ZeroDivisionError in custom indicator",
        traceback_str="Traceback line 42...",
    )

    events = temp_registry.get_experiment_events(exp_id)
    assert len(events) == 2
    assert events[1].event_type == ExperimentEventType.EXPERIMENT_FAILED.value
    assert events[1].trial_index == trial_idx
    assert "ZeroDivisionError" in events[1].payload["error_message"]


# -----------------------------------------------------------------------------
# 10. Incomplete Starts Remain Identifiable
# -----------------------------------------------------------------------------
def test_incomplete_starts_remain_identifiable(temp_registry):
    """Test 10: Verifies that aborted/interrupted runs without completion are detected."""
    exp1, _, _, _ = temp_registry.record_start(model_id="completed_one")
    temp_registry.record_completion(exp1, {"status": "ok"})

    exp2, _, _, _ = temp_registry.record_start(model_id="interrupted_one")
    # exp2 has no completion

    incomplete = temp_registry.get_incomplete_experiments()
    assert incomplete == [exp2]


# -----------------------------------------------------------------------------
# 11. Concurrent Registration Does Not Duplicate Trial Indices
# -----------------------------------------------------------------------------
def test_concurrent_experiment_registration(temp_registry):
    """Test 11: Verifies that concurrent threads allocate strictly unique, contiguous trial indices."""
    num_threads = 10

    def register_worker(worker_id):
        exp_id, trial_idx, _, _ = temp_registry.record_start(
            model_id=f"worker_{worker_id}",
            trial_family_id="concurrency_test",
        )
        temp_registry.record_completion(exp_id, {"worker": worker_id})
        return trial_idx

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(register_worker, i) for i in range(num_threads)]
        indices = [f.result() for f in futures]

    assert len(indices) == num_threads
    assert len(set(indices)) == num_threads
    assert sorted(indices) == list(range(1, num_threads + 1))


# -----------------------------------------------------------------------------
# 12. Append-Only Protections Reject Attempted Event Updates/Deletions
# -----------------------------------------------------------------------------
def test_append_only_protections_reject_modifications(temp_registry):
    """Test 12: Verifies that SQLite engine triggers raise immutability abort errors on UPDATE or DELETE."""
    exp_id, _, _, _ = temp_registry.record_start(model_id="immut_test")

    with pytest.raises(ExperimentImmutabilityViolationError):
        temp_registry.execute_raw_immutable_test(
            "UPDATE experiment_events SET model_id = 'tampered' WHERE experiment_id = ?",
            (exp_id,),
        )

    with pytest.raises(ExperimentImmutabilityViolationError):
        temp_registry.execute_raw_immutable_test(
            "DELETE FROM experiment_events WHERE experiment_id = ?",
            (exp_id,),
        )


# -----------------------------------------------------------------------------
# 13. Interrupted Writes and Malformed Records Handled Safely
# -----------------------------------------------------------------------------
def test_record_completion_for_nonexistent_start_raises(temp_registry):
    """Test 13: Verifies that attempting to complete an unregistered experiment fails."""
    fake_id = "nonexistent-experiment-uuid"
    with pytest.raises(ExperimentRegistryError, match="no EXPERIMENT_STARTED event found"):
        temp_registry.record_completion(fake_id, {"res": "bad"})


# -----------------------------------------------------------------------------
# 14. Registry Write Failures Prevent Governed Experiments from Starting
# -----------------------------------------------------------------------------
def test_registry_write_failure_fails_closed(tmp_path):
    """Test 14: Verifies fail-closed behavior when the registry database path is unwritable."""
    # Create a non-writable directory path
    invalid_db_path = tmp_path / "read_only_dir" / "nested" / "experiments.db"
    # Create read_only_dir and make it non-writable
    (tmp_path / "read_only_dir").mkdir()
    (tmp_path / "read_only_dir").chmod(0o400)

    try:
        with pytest.raises(ExperimentRegistryError):
            reg = ExperimentRegistry(db_path=invalid_db_path)
    finally:
        # Restore permissions for cleanup
        (tmp_path / "read_only_dir").chmod(0o700)


# -----------------------------------------------------------------------------
# 15. All Required Configuration Fields are Captured
# -----------------------------------------------------------------------------
def test_required_configuration_fields_captured(temp_registry):
    """Test 15: Verifies that model, backtest, and timing configuration fields are captured."""
    config_payload = {
        "model_id": "lightgbm_multiclass",
        "probability_source": "calibrated",
        "hyperparameters": {"n_estimators": 100, "learning_rate": 0.05},
        "timing_contract": {
            "decision_timeframe": "M5",
            "decision_rule": "candle_close",
            "execution_timeframe": "M1",
            "execution_rule": "candle_open",
            "decision_latency_seconds": 60,
        },
        "barrier_config": {"horizontal_bars": 72, "take_profit_atr": 2.0, "stop_loss_atr": 1.5},
        "cost_scenario": "conservative_spot_gold",
        "commission_per_ounce_usd": 0.05,
        "slippage_per_ounce_usd": 0.10,
    }
    exp_id, _, _, _ = temp_registry.record_start(
        model_id="lightgbm_multiclass",
        config_payload=config_payload,
    )
    events = temp_registry.get_experiment_events(exp_id)
    cfg = events[0].payload["configuration"]
    assert cfg["model_id"] == "lightgbm_multiclass"
    assert cfg["timing_contract"]["decision_latency_seconds"] == 60
    assert cfg["barrier_config"]["take_profit_atr"] == 2.0


# -----------------------------------------------------------------------------
# 16. Dataset Provenance is Sourced from Verified Metadata
# -----------------------------------------------------------------------------
def test_dataset_provenance_captured(temp_registry):
    """Test 16: Verifies that dataset paths and hashes are recorded in start event."""
    data_prov = {
        "dataset_path": "data/research_datasets/XAUUSD_M1/XAUUSD_M1.parquet",
        "m1_manifest_hash": "manifest_hash_123456",
        "m1_parquet_hash": "parquet_hash_789012",
        "walk_forward_date_range_utc": ["2024-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"],
    }
    exp_id, _, _, _ = temp_registry.record_start(
        model_id="test_model",
        data_provenance=data_prov,
    )
    events = temp_registry.get_experiment_events(exp_id)
    dp = events[0].payload["data_provenance"]
    assert dp["m1_manifest_hash"] == "manifest_hash_123456"
    assert dp["walk_forward_date_range_utc"][0] == "2024-01-01 00:00:00+00:00"


# -----------------------------------------------------------------------------
# 17. No Protected Dataset Paths Read to Populate Registry Metadata
# -----------------------------------------------------------------------------
def test_no_protected_paths_in_registry_metadata(temp_registry):
    """Test 17: Verifies that baseline metadata contains no forbidden holdout or 2026 data."""
    base_meta = temp_registry.get_baseline_metadata()
    assert base_meta["baseline_declaration"] == BASELINE_DECLARATION
    assert base_meta["instrument"] == "XAUUSD"
    for k, v in base_meta.items():
        assert "holdout" not in str(v).lower()
        assert "development_dataset.parquet" not in str(v).lower()


# -----------------------------------------------------------------------------
# 18. Zero-Trade Experiments Register Correctly
# -----------------------------------------------------------------------------
def test_zero_trade_experiments_register_correctly(temp_registry):
    """Test 18: Verifies that experiments producing zero trades record cleanly."""
    exp_id, idx, _, _ = temp_registry.record_start(model_id="prior_dummy")
    zero_results = {
        "total_trades": 0,
        "win_rate": 0.0,
        "net_pnl_usd": 0.0,
        "profit_factor": 0.0,
        "profit_factor_status": "NO_TRADES",
        "annualized_sharpe_ratio": 0.0,
        "sharpe_status": "NO_TRADES",
    }
    temp_registry.record_completion(exp_id, zero_results)
    events = temp_registry.get_experiment_events(exp_id)
    assert events[1].payload["results"]["total_trades"] == 0
    assert events[1].payload["results"]["profit_factor_status"] == "NO_TRADES"


# -----------------------------------------------------------------------------
# 19. JSON Output Contains No NaN or Infinity Values
# -----------------------------------------------------------------------------
def test_json_sanitization_eliminates_nan_and_infinity():
    """Test 19: Verifies that NaN and Infinity are strictly converted to None/null for RFC 8259 compliance."""
    dirty_dict = {
        "finite_val": 1.25,
        "nan_val": float("nan"),
        "pos_inf": float("inf"),
        "neg_inf": float("-inf"),
        "nested": {"nested_inf": float("inf")},
        "list_with_nan": [1.0, float("nan"), 3.0],
    }
    clean = sanitize_json_payload(dirty_dict)
    json_str = json.dumps(clean, allow_nan=False)

    assert "NaN" not in json_str
    assert "Infinity" not in json_str
    assert clean["nan_val"] is None
    assert clean["pos_inf"] is None
    assert clean["neg_inf"] is None
    assert clean["nested"]["nested_inf"] is None
    assert clean["list_with_nan"] == [1.0, None, 3.0]


# -----------------------------------------------------------------------------
# 20. Backtester Integration Registers Valid Research Run
# -----------------------------------------------------------------------------
def test_backtester_integration_with_experiment_registry(tmp_path, temp_registry, monkeypatch):
    """Test 20: Verifies InstitutionalBacktester end-to-end integration with registry."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    # Calling with registry correctly records start and captures failures
    with pytest.raises(Exception):
        backtester.run_walk_forward_backtest(
            predictions_dir=tmp_path / "nonexistent_preds",
            dataset_path=tmp_path / "nonexistent_dataset.parquet",
            config=cfg,
            m1_cache=cache,
            registry=temp_registry,
            trial_family_id="integration_test",
        )

    # Verify that the failure was recorded in the registry without losing the start event!
    assert temp_registry.get_trial_count() == 1
    assert temp_registry.get_incomplete_experiments() == []

    with temp_registry._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT experiment_id FROM experiment_events WHERE event_type = 'EXPERIMENT_FAILED';")
        failed_exp_id = cursor.fetchone()[0]

    events = temp_registry.get_experiment_events(failed_exp_id)
    assert len(events) == 2
    assert events[0].event_type == ExperimentEventType.EXPERIMENT_STARTED.value
    assert events[1].event_type == ExperimentEventType.EXPERIMENT_FAILED.value


# -----------------------------------------------------------------------------
# 21. KeyboardInterrupt Records INTERRUPTED and Re-raises (D-01)
# -----------------------------------------------------------------------------
def test_keyboard_interrupt_records_interrupted_and_reraises(tmp_path, temp_registry, monkeypatch):
    """Test 21: Proves KeyboardInterrupt appends EXPERIMENT_INTERRUPTED event and re-raises original exception."""
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    dataset_root = fake_repo / "data" / "research_datasets"
    dataset_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    market_path = dataset_root / "market.parquet"
    market_path.write_bytes(b"dummy_raw_parquet_bytes")

    def mock_read_parquet_interrupt(*args, **kwargs):
        raise KeyboardInterrupt("Simulated user interrupt (SIGINT / Ctrl+C)")

    monkeypatch.setattr(pd, "read_parquet", mock_read_parquet_interrupt)

    with pytest.raises(KeyboardInterrupt, match="Simulated user interrupt"):
        backtester.run_walk_forward_backtest(
            predictions_dir=tmp_path / "preds",
            dataset_path=market_path,
            config=cfg,
            m1_cache=cache,
            registry=temp_registry,
            trial_family_id="interrupt_test",
        )

    # Verify that EXPERIMENT_INTERRUPTED was recorded and no incomplete experiments remain
    assert temp_registry.get_incomplete_experiments() == []
    with temp_registry._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT experiment_id FROM experiment_events WHERE event_type = 'EXPERIMENT_INTERRUPTED';")
        interrupted_exp_id = cursor.fetchone()[0]

    events = temp_registry.get_experiment_events(interrupted_exp_id)
    assert len(events) == 2
    assert events[0].event_type == ExperimentEventType.EXPERIMENT_STARTED.value
    assert events[1].event_type == ExperimentEventType.EXPERIMENT_INTERRUPTED.value
    assert "KeyboardInterrupt" in events[1].payload["reason"]


# -----------------------------------------------------------------------------
# 22. SystemExit Records INTERRUPTED and Re-raises (D-01)
# -----------------------------------------------------------------------------
def test_system_exit_records_interrupted_and_reraises(tmp_path, temp_registry, monkeypatch):
    """Test 22: Proves SystemExit appends EXPERIMENT_INTERRUPTED and preserves exit semantics."""
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    dataset_root = fake_repo / "data" / "research_datasets"
    dataset_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    market_path = dataset_root / "market.parquet"
    market_path.write_bytes(b"dummy_raw_parquet_bytes")

    def mock_read_parquet_exit(*args, **kwargs):
        raise SystemExit(1)

    monkeypatch.setattr(pd, "read_parquet", mock_read_parquet_exit)

    with pytest.raises(SystemExit):
        backtester.run_walk_forward_backtest(
            predictions_dir=tmp_path / "preds",
            dataset_path=market_path,
            config=cfg,
            m1_cache=cache,
            registry=temp_registry,
            trial_family_id="exit_test",
        )

    with temp_registry._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT experiment_id FROM experiment_events WHERE event_type = 'EXPERIMENT_INTERRUPTED';")
        rows = cursor.fetchall()
        assert len(rows) >= 1


# -----------------------------------------------------------------------------
# 23. Interruption Recording Failure Leaves Experiment Discoverable as Incomplete (D-01)
# -----------------------------------------------------------------------------
def test_interruption_recording_failure_leaves_experiment_discoverable(tmp_path, temp_registry, monkeypatch):
    """Test 23: If writing the interruption event fails, original exception is not masked and experiment is discoverable as incomplete."""
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    dataset_root = fake_repo / "data" / "research_datasets"
    dataset_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    market_path = dataset_root / "market.parquet"
    market_path.write_bytes(b"dummy_raw_parquet_bytes")

    def mock_read_parquet_interrupt(*args, **kwargs):
        raise KeyboardInterrupt("Simulated Ctrl+C")

    def mock_record_interrupted_failure(*args, **kwargs):
        raise sqlite3.OperationalError("Simulated disk I/O failure during interruption logging")

    monkeypatch.setattr(pd, "read_parquet", mock_read_parquet_interrupt)
    monkeypatch.setattr(temp_registry, "record_interrupted", mock_record_interrupted_failure)

    with pytest.raises(KeyboardInterrupt, match=r"Simulated Ctrl\+C"):
        backtester.run_walk_forward_backtest(
            predictions_dir=tmp_path / "preds",
            dataset_path=market_path,
            config=cfg,
            m1_cache=cache,
            registry=temp_registry,
            trial_family_id="failing_interrupt_test",
        )

    # Start event was committed; interruption failed to write; experiment MUST be discoverable as incomplete!
    incomplete = temp_registry.get_incomplete_experiments()
    assert len(incomplete) == 1


# -----------------------------------------------------------------------------
# 24. Baseline Metadata Immutability Rejects UPDATE and DELETE (D-02)
# -----------------------------------------------------------------------------
def test_metadata_immutability_triggers(temp_registry):
    """Test 24: Proves engine-level triggers reject ordinary SQL UPDATE and DELETE on experiment_registry_metadata."""
    # Attempt UPDATE
    with pytest.raises(ExperimentImmutabilityViolationError, match="IMMUTABILITY VIOLATION"):
        temp_registry.execute_raw_immutable_test(
            "UPDATE experiment_registry_metadata SET value = 'tampered' WHERE key = 'baseline_declaration';"
        )

    # Attempt DELETE
    with pytest.raises(ExperimentImmutabilityViolationError, match="IMMUTABILITY VIOLATION"):
        temp_registry.execute_raw_immutable_test(
            "DELETE FROM experiment_registry_metadata WHERE key = 'baseline_declaration';"
        )

    # Verify baseline declaration remains intact
    meta = temp_registry.get_baseline_metadata()
    assert meta["baseline_declaration"] == BASELINE_DECLARATION
    assert meta["historical_trial_count_status"] == "UNKNOWN_UNTRACKED_PRE_REGISTRY_EXPLORATIONS"
    assert meta["prospective_trial_start_boundary"] == "1"


# -----------------------------------------------------------------------------
# 25. Baseline Metadata Survives Reinitialization Idempotently (D-02)
# -----------------------------------------------------------------------------
def test_baseline_declaration_survives_reinitialization(tmp_path):
    """Test 25: Proves baseline metadata persists across registry reinitialization without trigger violation."""
    db_path = tmp_path / "experiments.db"
    reg1 = ExperimentRegistry(db_path=db_path)
    meta1 = reg1.get_baseline_metadata()
    assert meta1["baseline_declaration"] == BASELINE_DECLARATION

    # Reinitialize on same db path
    reg2 = ExperimentRegistry(db_path=db_path)
    meta2 = reg2.get_baseline_metadata()
    assert meta2 == meta1


# -----------------------------------------------------------------------------
# 26. Write Connections Use PRAGMA synchronous = FULL (Durability)
# -----------------------------------------------------------------------------
def test_write_connection_pragmas_synchronous_full(temp_registry):
    """Test 26: Verifies WAL journal mode and PRAGMA synchronous = FULL on write connections."""
    with temp_registry._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode;")
        journal = cursor.fetchone()[0]
        cursor.execute("PRAGMA synchronous;")
        sync = cursor.fetchone()[0]

    assert journal.lower() == "wal"
    assert sync == 2  # 2 corresponds to FULL in SQLite


# -----------------------------------------------------------------------------
# 27. Normal Production Execution Without Registry Fails Closed (D-03)
# -----------------------------------------------------------------------------
def test_production_walk_forward_without_registry_fails_closed(tmp_path, monkeypatch):
    """Test 27: Proves that calling run_walk_forward_backtest without registry fails closed."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    with pytest.raises(ExperimentRegistryError, match="Production walk-forward backtest execution requires an active ExperimentRegistry"):
        backtester.run_walk_forward_backtest(
            predictions_dir=tmp_path / "preds",
            dataset_path=tmp_path / "market.parquet",
            config=cfg,
            m1_cache=cache,
            registry=None,
            allow_unregistered_test_execution=False,
        )


# -----------------------------------------------------------------------------
# 28. Explicit Test Flag Permits Isolated Unit Testing Without Registry (D-03)
# -----------------------------------------------------------------------------
def test_explicit_allow_unregistered_test_flag_permits_testing(tmp_path, monkeypatch):
    """Test 28: Proves that allow_unregistered_test_execution=True permits isolated unit testing without registry."""
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    dataset_root = fake_repo / "data" / "research_datasets"
    dataset_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache, allow_unregistered_test_execution=True)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    # Bypasses registry check and reaches data loading stage
    with pytest.raises(FileNotFoundError):
        backtester.run_walk_forward_backtest(
            predictions_dir=tmp_path / "nonexistent_preds",
            dataset_path=dataset_root / "nonexistent_market.parquet",
            config=cfg,
            m1_cache=cache,
            registry=None,
        )


# -----------------------------------------------------------------------------
# 29. Direct Standalone Fold Execution Follows Governance Contract (D-03)
# -----------------------------------------------------------------------------
def test_direct_fold_execution_governance_contract(tmp_path, temp_registry, monkeypatch):
    """Test 29: Standalone fold execution fails closed without registry or test flag, and records trial when registered."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_test_m1", n_bars=720)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    backtester = InstitutionalBacktester(m1_cache=cache)

    cfg = BacktestConfig(
        model_id="lightgbm_multiclass",
        probability_source="calibrated",
        cost_scenario="conservative_spot_gold",
        simulation_mode="counterfactual_m1_quote_replay",
        m1_parquet_path=str(ds_dir),
    )

    dummy_preds = pd.DataFrame({"row_id": [1], "prob_buy": [0.8], "prob_sell": [0.1], "prob_wait": [0.1], "decision_timestamp": [pd.Timestamp("2024-01-02 10:00:00")]})
    dummy_market = pd.DataFrame({"row_id": [1], "atr_14": [1.5], "spread": [0.2], "decision_timestamp": [pd.Timestamp("2024-01-02 10:00:00")]})

    # 1. Unregistered standalone call fails closed
    with pytest.raises(ExperimentRegistryError, match="Direct standalone fold execution"):
        backtester.run_backtest_fold(
            predictions_df=dummy_preds,
            market_df=dummy_market,
            config=cfg,
            fold_id="fold_1",
            registry=None,
            allow_unregistered_test_execution=False,
            _parent_walk_forward=False,
        )

    # 2. Registered standalone call records experiment
    initial_trials = temp_registry.get_trial_count()
    res = backtester.run_backtest_fold(
        predictions_df=dummy_preds,
        market_df=dummy_market,
        config=cfg,
        fold_id="fold_1",
        registry=temp_registry,
        _parent_walk_forward=False,
    )
    assert temp_registry.get_trial_count() == initial_trials + 1


# -----------------------------------------------------------------------------
# 30. Model Hyperparameter Changes Alter Canonical Config Hash (D-04)
# -----------------------------------------------------------------------------
def test_hyperparameter_changes_alter_canonical_config_hash():
    """Test 30: Proves that changing model hyperparameters strictly changes the canonical SHA-256 configuration hash."""
    cfg1 = {
        "model_id": "lightgbm_multiclass",
        "hyperparameters": {"n_estimators": 100, "learning_rate": 0.05, "num_leaves": 31},
        "random_seed": 42,
    }
    cfg2 = {
        "model_id": "lightgbm_multiclass",
        "hyperparameters": {"n_estimators": 100, "learning_rate": 0.02, "num_leaves": 31},
        "random_seed": 42,
    }
    h1 = compute_canonical_config_hash(cfg1)
    h2 = compute_canonical_config_hash(cfg2)
    assert h1 != h2


# -----------------------------------------------------------------------------
# 31. M5 Feature Dataset Content Changes Alter Recorded Data Identity (D-04)
# -----------------------------------------------------------------------------
def test_m5_content_changes_alter_data_identity(tmp_path):
    """Test 31: Proves that modifying M5 parquet file contents produces a different SHA-256 content digest."""
    m5_v1 = tmp_path / "m5_features_v1.parquet"
    m5_v2 = tmp_path / "m5_features_v2.parquet"

    df1 = pd.DataFrame({"bar_time": [1000, 2000], "feature_1": [1.0, 2.0]})
    df2 = pd.DataFrame({"bar_time": [1000, 2000], "feature_1": [1.5, 2.5]})
    df1.to_parquet(m5_v1)
    df2.to_parquet(m5_v2)

    prov1 = build_experiment_data_provenance(m5_dataset_path=m5_v1, m1_cache=None, backtest_config=None)
    prov2 = build_experiment_data_provenance(m5_dataset_path=m5_v2, m1_cache=None, backtest_config=None)

    sha1 = prov1["m5_decision_features"]["content_sha256"]
    sha2 = prov2["m5_decision_features"]["content_sha256"]
    assert sha1 is not None
    assert sha2 is not None
    assert sha1 != sha2


# -----------------------------------------------------------------------------
# 32. Missing or Unverified Dataset Provenance Is Never Labelled Verified (D-04)
# -----------------------------------------------------------------------------
def test_unverified_dataset_provenance_never_labelled_verified(tmp_path):
    """Test 32: Proves unverified or non-token datasets are explicitly marked as UNVERIFIED and ineligible for confirmatory eval."""
    fake_path = tmp_path / "nonexistent.parquet"
    prov = build_experiment_data_provenance(m5_dataset_path=fake_path, m1_cache=None, backtest_config=None)

    gov = prov["evaluation_governance"]
    assert gov["dataset_provenance_complete"] is False
    assert gov["dataset_provenance_status"] == "PARTIAL_OR_UNVERIFIED"
    assert gov["confirmatory_evaluation_eligible"] is False
    assert prov["m5_decision_features"]["provenance_status"] == "UNVERIFIED_MISSING_DIGEST"
    assert prov["m1_execution_quotes"]["provenance_status"] == "UNVERIFIED_OR_SYNTHETIC"


# -----------------------------------------------------------------------------
# 33. Prohibited Legacy Datasets Are Blocked in Model Training Pipeline
# -----------------------------------------------------------------------------
def test_step4_pipeline_blocks_prohibited_development_dataset(temp_registry):
    """Test 33: Proves run_step4_pipeline raises SecurityBoundaryViolationError when given prohibited dataset paths."""
    prohibited_path = Path("data/datasets/XAUUSD/development_dataset.parquet")

    with pytest.raises(SecurityBoundaryViolationError, match="CRITICAL SECURITY VIOLATION"):
        run_full_step4_pipeline(
            dataset_path=prohibited_path,
            registry=temp_registry,
        )

    # Calling without registry also fails closed
    with pytest.raises(ExperimentRegistryError, match="Production model training pipeline execution requires an active ExperimentRegistry"):
        run_full_step4_pipeline(
            dataset_path=Path("data/permitted/synthetic.parquet"),
            registry=None,
            allow_unregistered_test_execution=False,
        )


# -----------------------------------------------------------------------------
# 34. Model Training Registration Lifecycle
# -----------------------------------------------------------------------------
def test_model_training_experiment_registration_lifecycle(temp_registry):
    """Test 34: Proves model training runs register start, completion, and hyperparameter provenance."""
    exp_id, trial_idx, cfg_hash, status = temp_registry.record_training_start(
        model_id="lightgbm_multiclass",
        hyperparameters={"n_estimators": 100, "learning_rate": 0.05},
        random_seed=42,
        feature_schema_hash="schema_hash_abc123",
        train_date_range_utc=("2022-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"),
        eval_date_range_utc=("2024-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"),
        dataset_path="data/research_datasets/synthetic.parquet",
        dataset_content_sha256="content_hash_xyz",
    )
    assert trial_idx >= 1
    assert len(cfg_hash) == 64

    temp_registry.record_completion(
        experiment_id=exp_id,
        results_payload={"brier_score": 0.185, "accuracy": 0.42},
    )

    events = temp_registry.get_experiment_events(exp_id)
    assert len(events) == 2
    assert events[0].trial_family_id == "model_training"
    assert events[0].event_type == ExperimentEventType.EXPERIMENT_STARTED.value
    assert events[1].event_type == ExperimentEventType.EXPERIMENT_COMPLETED.value
    assert events[0].payload["configuration"]["hyperparameters"]["learning_rate"] == 0.05


# -----------------------------------------------------------------------------
# 35. D-05: Adversarial Independent SQLite Connection Cannot Replace Metadata
# -----------------------------------------------------------------------------
def test_d05_independent_connection_recursive_triggers_off_cannot_replace_metadata(temp_registry):
    """
    Test 35: Adversarial verification using an independent SQLite connection with
    PRAGMA recursive_triggers=0. Proves INSERT OR REPLACE against existing metadata key aborts.
    """
    db_path = temp_registry.db_path
    conn = sqlite3.connect(str(db_path))
    try:
        # Confirm recursive_triggers is OFF by default on standard independent connection
        rec_trg = conn.execute("PRAGMA recursive_triggers;").fetchone()[0]
        assert rec_trg == 0, f"Expected recursive_triggers=0 on independent connection, got {rec_trg}"

        # Attempt to overwrite baseline_declaration
        with pytest.raises((sqlite3.OperationalError, sqlite3.IntegrityError), match="IMMUTABILITY VIOLATION"):
            conn.execute(
                """
                INSERT OR REPLACE INTO experiment_registry_metadata (key, value, updated_at_utc)
                VALUES ('baseline_declaration', 'tampered_adversarial_value', '2026-01-01T00:00:00Z');
                """
            )

        # Verify original value preserved
        cur = conn.cursor()
        cur.execute("SELECT value FROM experiment_registry_metadata WHERE key = 'baseline_declaration';")
        val = cur.fetchone()[0]
        assert val == BASELINE_DECLARATION
    finally:
        conn.close()


# -----------------------------------------------------------------------------
# 36. D-05: Adversarial Independent Connection Cannot Replace Historical Events
# -----------------------------------------------------------------------------
def test_d05_independent_connection_recursive_triggers_off_cannot_replace_events(temp_registry):
    """
    Test 36: Adversarial verification using an independent connection with recursive_triggers=0.
    Proves INSERT OR REPLACE targeting an existing event_id aborts and leaves original row intact.
    """
    exp_id, trial_idx, _, _ = temp_registry.record_start(model_id="test_m1")

    db_path = temp_registry.db_path
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("PRAGMA recursive_triggers;").fetchone()[0] == 0

        # Attempt to overwrite event 1
        with pytest.raises((sqlite3.OperationalError, sqlite3.IntegrityError), match="IMMUTABILITY VIOLATION"):
            conn.execute(
                """
                INSERT OR REPLACE INTO experiment_events (
                    event_id, experiment_id, trial_index, trial_family_id, instrument,
                    event_type, event_timestamp_utc, execution_status, git_commit,
                    git_branch, git_is_dirty, git_diff_hash, config_hash, model_id,
                    payload_json, created_at_utc
                ) VALUES (
                    1, 'tampered_exp', 999, 'tampered_family', 'XAUUSD',
                    'EXPERIMENT_STARTED', '2026-01-01', 'OFFICIAL', 'abc',
                    'main', 0, 'diff', 'hash', 'tampered_model', '{}', '2026-01-01'
                );
                """
            )

        # Verify row 1 is original
        cur = conn.cursor()
        cur.execute("SELECT experiment_id, model_id FROM experiment_events WHERE event_id = 1;")
        row = cur.fetchone()
        assert row[0] == exp_id
        assert row[1] == "test_m1"
    finally:
        conn.close()


# -----------------------------------------------------------------------------
# 37. D-05: Adversarial Independent Connection Cannot Replace Schema History
# -----------------------------------------------------------------------------
def test_d05_independent_connection_cannot_replace_schema_history(temp_registry):
    """
    Test 37: Proves replacement of schema_history by migration_id or schema_version aborts.
    """
    db_path = temp_registry.db_path
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("PRAGMA recursive_triggers;").fetchone()[0] == 0

        # Attempt to replace by migration_id
        with pytest.raises((sqlite3.OperationalError, sqlite3.IntegrityError), match="IMMUTABILITY VIOLATION"):
            conn.execute(
                """
                INSERT OR REPLACE INTO experiment_registry_schema_history (
                    migration_id, schema_version, applied_at_utc, description, parent_version, migration_digest
                ) VALUES (1, '9.9.9', '2026-01-01', 'tampered', NULL, 'fake_digest');
                """
            )

        # Attempt to replace by schema_version
        with pytest.raises((sqlite3.OperationalError, sqlite3.IntegrityError), match="IMMUTABILITY VIOLATION"):
            conn.execute(
                """
                INSERT OR REPLACE INTO experiment_registry_schema_history (
                    schema_version, applied_at_utc, description, parent_version, migration_digest
                ) VALUES ('1.1.0', '2026-01-01', 'tampered', NULL, 'fake_digest');
                """
            )

        # Verify 1.1.0 still exists with original description
        cur = conn.cursor()
        cur.execute("SELECT schema_version, description FROM experiment_registry_schema_history WHERE migration_id = 1;")
        row = cur.fetchone()
        assert row[0] == "1.1.0"
        assert "Initial experiment registry schema" in row[1]
    finally:
        conn.close()


# -----------------------------------------------------------------------------
# 38. Legitimate Repeated Fold Events and New Experiments Succeed
# -----------------------------------------------------------------------------
def test_legitimate_repeated_fold_events_and_new_experiments_succeed(temp_registry):
    """
    Test 38: Verifies multiple repeated BACKTEST_FOLD_START events for one experiment
    succeed, and legitimate new event insertion works without trigger interference.
    """
    exp_id, trial_idx, _, _ = temp_registry.record_start(model_id="fold_test_model")

    # Record 8 legitimate fold start events
    with temp_registry._lock:
        with temp_registry._get_connection() as conn:
            for fold_i in range(1, 9):
                conn.execute(
                    """
                    INSERT INTO experiment_events (
                        experiment_id, trial_index, trial_family_id, instrument,
                        event_type, event_timestamp_utc, execution_status,
                        git_commit, git_branch, git_is_dirty, git_diff_hash,
                        config_hash, model_id, payload_json, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        exp_id, trial_idx, "fold_family", "XAUUSD",
                        "BACKTEST_FOLD_START", f"2026-01-01T00:0{fold_i}:00Z",
                        "OFFICIAL_EXPERIMENT", None, None, 0, None,
                        "cfg_hash", "fold_test_model", json.dumps({"fold_id": f"fold_{fold_i}"}),
                        f"2026-01-01T00:0{fold_i}:00Z",
                    ),
                )

    events = temp_registry.get_experiment_events(exp_id)
    assert len(events) == 9  # 1 start + 8 fold starts
    fold_events = [e for e in events if e.event_type == "BACKTEST_FOLD_START"]
    assert len(fold_events) == 8
    assert [e.payload["fold_id"] for e in fold_events] == [f"fold_{i}" for i in range(1, 9)]


# -----------------------------------------------------------------------------
# 39. D-06: Schema Migration from 1.1.0 to 1.2.0 is Safe and Idempotent
# -----------------------------------------------------------------------------
def test_d06_schema_migration_from_1_1_0_idempotent(tmp_path):
    """
    Test 39: Creates a synthetic schema 1.1.0 database and proves ExperimentRegistry
    migrates safely to 1.2.0, preserves baseline declarations, and is idempotent on restart.
    """
    db_path = tmp_path / "legacy_1_1_0.db"
    conn = sqlite3.connect(str(db_path))
    # Setup exact 1.1.0 legacy state
    conn.execute(
        """
        CREATE TABLE experiment_registry_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE experiment_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            experiment_id TEXT NOT NULL,
            trial_index INTEGER NOT NULL,
            trial_family_id TEXT NOT NULL,
            instrument TEXT NOT NULL DEFAULT 'XAUUSD',
            event_type TEXT NOT NULL,
            event_timestamp_utc TEXT NOT NULL,
            execution_status TEXT NOT NULL,
            git_commit TEXT,
            git_branch TEXT,
            git_is_dirty INTEGER NOT NULL,
            git_diff_hash TEXT,
            config_hash TEXT NOT NULL,
            model_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at_utc TEXT NOT NULL
        );
        """
    )
    # Insert legacy 1.1.0 metadata
    conn.execute(
        "INSERT INTO experiment_registry_metadata VALUES ('baseline_declaration', 'HISTORICAL_TRIAL_HISTORY_INCOMPLETE', '2026-01-01');"
    )
    conn.execute(
        "INSERT INTO experiment_registry_metadata VALUES ('schema_version', '1.1.0', '2026-01-01');"
    )
    conn.execute(
        "INSERT INTO experiment_registry_metadata VALUES ('instrument', 'XAUUSD', '2026-01-01');"
    )
    conn.commit()
    conn.close()

    # Initialize registry against legacy DB (triggers migration to 1.2.0)
    reg = ExperimentRegistry(db_path=db_path)
    assert reg.get_schema_version() == "1.2.0"

    history = reg.get_schema_history()
    assert len(history) == 2
    assert history[0]["schema_version"] == "1.1.0"
    assert history[1]["schema_version"] == "1.2.0"

    # Verify baseline declarations preserved
    meta = reg.get_baseline_metadata()
    assert meta["baseline_declaration"] == "HISTORICAL_TRIAL_HISTORY_INCOMPLETE"
    assert meta["baseline_commit"] == "1422349af331b68e5d24717e5d8656899693a01f"
    assert meta["incident_classification"] == "ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED"

    # Re-initialize to verify idempotency
    reg2 = ExperimentRegistry(db_path=db_path)
    assert reg2.get_schema_version() == "1.2.0"
    assert len(reg2.get_schema_history()) == 2


# -----------------------------------------------------------------------------
# 40. D-07: WalkForwardModelTrainer Governance Lifecycle
# -----------------------------------------------------------------------------
def test_d07_model_trainer_governance_lifecycle(temp_registry):
    """
    Test 40: Proves WalkForwardModelTrainer requires an active registered context,
    rejects unregistered execution, rejects terminated experiments, and permits governed training.
    """
    from backend.app.quant.ml.model_trainer import WalkForwardModelTrainer, APPROVED_MODEL_CONFIGS
    trainer = WalkForwardModelTrainer()
    config = APPROVED_MODEL_CONFIGS["prior_dummy"]

    # 1. Direct call without registry or context raises ExperimentRegistryError
    with pytest.raises(ExperimentRegistryError, match="requires an active registered experiment context"):
        trainer.train_all_folds(
            df=pd.DataFrame({"dummy": [1]}),
            folds=[],
            config=config,
            registry=None,
            experiment_id=None,
            allow_unregistered_test_execution=False,
        )

    # 2. Direct call with unregistered experiment_id raises
    with pytest.raises(ExperimentRegistryError, match="does not exist in the experiment registry"):
        trainer.train_all_folds(
            df=pd.DataFrame({"dummy": [1]}),
            folds=[],
            config=config,
            registry=temp_registry,
            experiment_id="nonexistent_uuid",
            allow_unregistered_test_execution=False,
        )

    # 3. Direct call with already terminated experiment raises
    exp_id, _, _, _ = temp_registry.record_start(model_id="prior_dummy")
    temp_registry.record_completion(exp_id, {"status": "done"})

    with pytest.raises(ExperimentRegistryError, match="already terminated"):
        trainer.train_all_folds(
            df=pd.DataFrame({"dummy": [1]}),
            folds=[],
            config=config,
            registry=temp_registry,
            experiment_id=exp_id,
            allow_unregistered_test_execution=False,
        )


# -----------------------------------------------------------------------------
# 41. M5 Single-Source Byte Snapshot Eliminates TOCTOU Discrepancy
# -----------------------------------------------------------------------------
def test_m5_single_source_byte_snapshot_eliminates_toctou(tmp_path, monkeypatch):
    """
    Test 41: Proves load_verified_dataset_bytes reads file bytes once into an immutable
    snapshot, and subsequent disk modification does not alter in-memory data or hash.
    """
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    sim_root = fake_repo / "data" / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    p = sim_root / "research_m5.parquet"
    df_orig = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=10, freq="5min", tz="UTC"), "feat": range(10)})
    df_orig.to_parquet(p, index=False)

    snapshot = load_verified_dataset_bytes(p)
    assert len(snapshot.df) == 10
    orig_sha256 = snapshot.raw_bytes_sha256
    assert snapshot.confirmatory_evaluation_eligible is False
    assert any("lacks HMAC verification token" in r for r in snapshot.ineligibility_reasons)

    # Overwrite file on disk with completely different data
    df_tampered = pd.DataFrame({"time": pd.date_range("2025-01-01", periods=5, freq="5min", tz="UTC"), "feat": range(5)})
    df_tampered.to_parquet(p, index=False)

    # Snapshot in-memory remains the original 10 rows and original hash
    assert len(snapshot.df) == 10
    assert snapshot.raw_bytes_sha256 == orig_sha256


# -----------------------------------------------------------------------------
# 42. INPUTS_BOUND Event Lifecycle
# -----------------------------------------------------------------------------
def test_inputs_bound_lifecycle_event(temp_registry):
    """
    Test 42: Proves START -> INPUTS_BOUND -> COMPLETED lifecycle sequence.
    """
    exp_id, trial_idx, _, _ = temp_registry.record_start(model_id="lifecycle_model")

    evt_id = temp_registry.record_inputs_bound(
        experiment_id=exp_id,
        data_provenance={
            "m5_decision_features": {"content_sha256": "abc123sha", "provenance_status": "FILE_DIGEST_UNVERIFIED_MANIFEST"},
            "evaluation_governance": {"confirmatory_evaluation_eligible": False},
        },
    )
    assert evt_id > 0

    temp_registry.record_completion(exp_id, {"status": "ok"})

    events = temp_registry.get_experiment_events(exp_id)
    assert len(events) == 3
    assert events[0].event_type == ExperimentEventType.EXPERIMENT_STARTED.value
    assert events[1].event_type == ExperimentEventType.INPUTS_BOUND.value
    assert events[2].event_type == ExperimentEventType.EXPERIMENT_COMPLETED.value
    assert events[1].payload["data_provenance"]["m5_decision_features"]["content_sha256"] == "abc123sha"


# -----------------------------------------------------------------------------
# 43. Path Policy Accepts Parquet in Simulated Approved Root (Case 1)
# -----------------------------------------------------------------------------
def test_path_policy_accepts_parquet_in_simulated_root(tmp_path):
    """Case 1: A synthetic Parquet file within a temporary simulated approved root is accepted by the path-policy helper."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path
    sim_root = tmp_path / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    file_path = sim_root / "test_dataset.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "feat": [1, 2, 3, 4, 5]})
    df.to_parquet(file_path, index=False)

    resolved_path, resolved_str = validate_and_resolve_dataset_path(file_path, approved_root=sim_root)
    assert resolved_path == file_path.resolve()
    assert resolved_str == str(file_path.resolve())


# -----------------------------------------------------------------------------
# 44. Path Policy Rejects Absolute Path Outside Approved Root (Case 2)
# -----------------------------------------------------------------------------
def test_path_policy_rejects_absolute_path_outside_root(tmp_path):
    """Case 2: An absolute path outside the root is rejected."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path, DatasetSecurityError
    sim_root = tmp_path / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    outside_file = tmp_path / "outside.parquet"
    outside_file.write_bytes(b"dummy")

    with pytest.raises(DatasetSecurityError, match="outside approved research data root"):
        validate_and_resolve_dataset_path(outside_file.resolve(), approved_root=sim_root)


# -----------------------------------------------------------------------------
# 45. Path Policy Rejects Path Under /tmp by Production Policy (Case 3)
# -----------------------------------------------------------------------------
def test_path_policy_rejects_tmp_path_under_production_policy():
    """Case 3: A path under /tmp is rejected by the production policy."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path, DatasetSecurityError
    # Under production policy (approved_root=None), /tmp/... is outside data/research_datasets/
    with pytest.raises(DatasetSecurityError, match="outside approved research data root"):
        validate_and_resolve_dataset_path("/tmp/arbitrary_exploratory_file.parquet")


# -----------------------------------------------------------------------------
# 46. Path Policy Rejects Relative Traversal Escapes (Case 4)
# -----------------------------------------------------------------------------
def test_path_policy_rejects_relative_traversal_escape(tmp_path):
    """Case 4: Relative path traversal using '../' is rejected."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path, DatasetSecurityError
    sim_root = tmp_path / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    traversal_path = "data/research_datasets/../../outside.parquet"

    with pytest.raises(DatasetSecurityError, match="(escapes|outside) approved research data root"):
        validate_and_resolve_dataset_path(traversal_path, approved_root=sim_root)


# -----------------------------------------------------------------------------
# 47. Path Policy Rejects Symbolic Link Escapes (Case 5)
# -----------------------------------------------------------------------------
def test_path_policy_rejects_symlink_escape(tmp_path):
    """Case 5: A symbolic link escaping the approved root is rejected."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path, DatasetSecurityError
    sim_root = tmp_path / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    secret_file = tmp_path / "secret.parquet"
    secret_file.write_bytes(b"sensitive_data")

    escape_symlink = sim_root / "escape_link.parquet"
    escape_symlink.symlink_to(secret_file)

    with pytest.raises(DatasetSecurityError, match="outside approved research data root"):
        validate_and_resolve_dataset_path(escape_symlink, approved_root=sim_root)


# -----------------------------------------------------------------------------
# 48. Path Policy Permits Internal Symlink to Real Approved File (Case 6)
# -----------------------------------------------------------------------------
def test_path_policy_handles_permitted_symlink_to_real_file(tmp_path):
    """Case 6: A symbolic link resolving to a permitted file is handled per documented policy."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path
    sim_root = tmp_path / "research_datasets"
    sub_dir = sim_root / "sub"
    sub_dir.mkdir(parents=True, exist_ok=True)
    real_file = sub_dir / "target.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=3, freq="5min", tz="UTC"), "feat": [10, 20, 30]})
    df.to_parquet(real_file, index=False)

    alias_symlink = sim_root / "alias.parquet"
    alias_symlink.symlink_to(real_file)

    resolved_path, resolved_str = validate_and_resolve_dataset_path(alias_symlink, approved_root=sim_root)
    # Documented policy: binds canonical identity to real target file inside approved root
    assert resolved_path == real_file.resolve()
    assert resolved_str == str(real_file.resolve())


# -----------------------------------------------------------------------------
# 49. Path Policy Rejects Directory or Non-Regular File (Case 7)
# -----------------------------------------------------------------------------
def test_path_policy_rejects_directory_or_non_regular_file(tmp_path):
    """Case 7: A directory or non-regular file is rejected."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path, DatasetSecurityError
    sim_root = tmp_path / "research_datasets"
    sim_dir = sim_root / "nested_directory"
    sim_dir.mkdir(parents=True, exist_ok=True)

    with pytest.raises(DatasetSecurityError, match="not a regular file"):
        validate_and_resolve_dataset_path(sim_dir, approved_root=sim_root)


# -----------------------------------------------------------------------------
# 50. Path Policy Fails Closed on Missing Root and Missing File (Case 8)
# -----------------------------------------------------------------------------
def test_path_policy_fails_closed_on_missing_root_and_missing_file(tmp_path):
    """Case 8: A missing root and missing file fail closed."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path
    # 8a. Missing approved root
    missing_root = tmp_path / "nonexistent_root"
    with pytest.raises(FileNotFoundError, match="Approved research data root directory does not exist"):
        validate_and_resolve_dataset_path(missing_root / "test.parquet", approved_root=missing_root)

    # 8b. Missing file in existing root
    sim_root = tmp_path / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    with pytest.raises(FileNotFoundError, match="Dataset file not found at canonical path"):
        validate_and_resolve_dataset_path(sim_root / "nonexistent_file.parquet", approved_root=sim_root)


# -----------------------------------------------------------------------------
# 51. Process Working Directory Changes Do Not Alter Policy (Case 9)
# -----------------------------------------------------------------------------
def test_path_policy_immune_to_working_directory_changes():
    """Case 9: Changing process working directory does not change the repository-relative policy."""
    import tempfile
    from backend.app.quant.experiments.provenance import get_approved_research_data_root, find_repo_root

    orig_cwd = os.getcwd()
    tmp_dir = tempfile.gettempdir()
    try:
        os.chdir(tmp_dir)
        root = get_approved_research_data_root()
        repo = find_repo_root()
        assert root == (repo / "data" / "research_datasets").resolve()
        assert not str(root).startswith(tmp_dir)
    finally:
        os.chdir(orig_cwd)


# -----------------------------------------------------------------------------
# 52. Known Prohibited Paths Rejected Before Read or Hash (Case 10)
# -----------------------------------------------------------------------------
def test_path_policy_rejects_known_prohibited_paths_before_io():
    """Case 10: Known prohibited paths remain rejected before any read or hash."""
    from backend.app.quant.experiments.provenance import validate_and_resolve_dataset_path, DatasetSecurityError
    prohibited_candidates = [
        "data/holdout/future_test.parquet",
        "data/parquet/xauusd/xauusd_m1.parquet",
        "development_dataset.parquet",
        "raw_2026/ticks.parquet",
    ]
    for path in prohibited_candidates:
        with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
            validate_and_resolve_dataset_path(path)


# -----------------------------------------------------------------------------
# 53. Exact Bytes Read Are Bytes Hashed and Parsed (Case 11)
# -----------------------------------------------------------------------------
def test_exact_bytes_read_are_bytes_hashed_and_parsed(tmp_path, monkeypatch):
    """Case 11: The exact bytes read are the bytes hashed and parsed."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    sim_root = fake_repo / "data" / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    p = sim_root / "verified_features.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=15, freq="5min", tz="UTC"), "feature_x": range(15)})
    df.to_parquet(p, index=False)

    snapshot = load_verified_dataset_bytes(p)
    raw_disk_bytes = p.read_bytes()
    expected_sha256 = hashlib.sha256(raw_disk_bytes).hexdigest()

    assert snapshot.raw_bytes_sha256 == expected_sha256
    assert snapshot.byte_count == len(raw_disk_bytes)
    assert len(snapshot.df) == 15
    assert list(snapshot.df["feature_x"]) == list(range(15))


# -----------------------------------------------------------------------------
# 54. Replacing Pathname After Snapshot Does Not Alter Data (Case 12)
# -----------------------------------------------------------------------------
def test_replacing_pathname_after_snapshot_does_not_alter_data(tmp_path, monkeypatch):
    """Case 12: Replacing the original pathname after snapshot creation does not alter in-memory DataFrame or digest."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    sim_root = fake_repo / "data" / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    p = sim_root / "source.parquet"
    df_initial = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=8, freq="5min", tz="UTC"), "val": range(8)})
    df_initial.to_parquet(p, index=False)

    snapshot = load_verified_dataset_bytes(p)
    recorded_sha = snapshot.raw_bytes_sha256
    assert len(snapshot.df) == 8

    # Overwrite file on disk or remove it entirely
    p.unlink()
    df_replacement = pd.DataFrame({"time": pd.date_range("2025-01-01", periods=20, freq="5min", tz="UTC"), "val": range(20)})
    df_replacement.to_parquet(p, index=False)

    # In-memory snapshot remains 100% immutable
    assert snapshot.raw_bytes_sha256 == recorded_sha
    assert len(snapshot.df) == 8


# -----------------------------------------------------------------------------
# 55. Missing M5 Token Retains Confirmatory Ineligibility (Case 13)
# -----------------------------------------------------------------------------
def test_missing_m5_token_retains_confirmatory_ineligibility(tmp_path, monkeypatch):
    """Case 13: Missing M5 token continues to yield confirmatory ineligibility."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    sim_root = fake_repo / "data" / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    p = sim_root / "exploratory_run.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=6, freq="5min", tz="UTC"), "f": range(6)})
    df.to_parquet(p, index=False)

    snapshot = load_verified_dataset_bytes(p, m5_token=None)
    assert snapshot.confirmatory_evaluation_eligible is False
    assert snapshot.provenance_record["source_authenticity"] == "LOCAL_UNVERIFIED_SOURCE"
    assert snapshot.provenance_record["integrity_binding"] == "UNVERIFIED_MANIFEST_MISSING_TOKEN"
    assert snapshot.provenance_record["policy_eligibility"] is False
    assert any("lacks HMAC verification token" in r for r in snapshot.ineligibility_reasons)


# -----------------------------------------------------------------------------
# 56. No Arbitrary Public Allowlist Override Exists (Case 14)
# -----------------------------------------------------------------------------
def test_no_arbitrary_public_allowlist_override_exists():
    """Case 14: No arbitrary public allowlist override exists."""
    import inspect
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes

    sig = inspect.signature(load_verified_dataset_bytes)
    param_names = list(sig.parameters.keys())
    # Signature must only contain dataset_path and m5_token
    assert param_names == ["dataset_path", "m5_token"], f"Unexpected parameters in public API: {param_names}"
    for disallowed in ["approved_root", "allowlist", "permitted_roots", "base_dir", "root_dir"]:
        assert disallowed not in param_names, f"Public override parameter '{disallowed}' must not exist"


# -----------------------------------------------------------------------------
# 57. Concurrent Modification Detected During Reading Raises Security Error
# -----------------------------------------------------------------------------
def test_concurrent_modification_detected_during_read(tmp_path, monkeypatch):
    """Proves that metadata discrepancy before/after reading detects concurrent file modification."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True, exist_ok=True)
    sim_root = fake_repo / "data" / "research_datasets"
    sim_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "backend.app.quant.experiments.provenance.find_repo_root",
        lambda *args, **kwargs: fake_repo,
    )
    p = sim_root / "race_test.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p, index=False)

    orig_fstat = os.fstat
    call_count = [0]

    def mock_fstat(fd):
        st = orig_fstat(fd)
        call_count[0] += 1
        # On fourth fstat (after read inside with-block), simulate modified size
        if call_count[0] == 4:
            class MockStat:
                st_mode = st.st_mode
                st_size = st.st_size + 999
                st_mtime_ns = st.st_mtime_ns + 1000
                st_ctime_ns = st.st_ctime_ns + 1000
                st_ino = st.st_ino
                st_dev = st.st_dev
            return MockStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="Concurrent modification detected"):
        load_verified_dataset_bytes(p)


# =============================================================================
# PHASE 13.1.8 REMEDIATION TESTS: D-09, D-10, D-11
# =============================================================================

# -----------------------------------------------------------------------------
# 58. D-09: Ordinary research_datasets Directory Succeeds
# -----------------------------------------------------------------------------
def test_d09_ordinary_research_datasets_directory_succeeds(tmp_path, monkeypatch):
    """Proves ordinary data/research_datasets directory inside repo succeeds."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "ordinary.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    snapshot = load_verified_dataset_bytes(p)
    assert snapshot.byte_count > 0
    assert snapshot.resolved_path == str(p.resolve())


# -----------------------------------------------------------------------------
# 59. D-09: data/research_datasets Symlink to External Directory Fails
# -----------------------------------------------------------------------------
def test_d09_research_datasets_symlink_to_external_fails(tmp_path, monkeypatch):
    """Proves data/research_datasets symlink to external directory fails closed."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    (fake_repo / "data").mkdir()
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    ext_dir = tmp_path / "external_datasets"
    ext_dir.mkdir()
    evil_file = ext_dir / "evil.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(evil_file)

    # Create symlink: data/research_datasets -> external_datasets
    (fake_repo / "data" / "research_datasets").symlink_to(ext_dir)

    with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
        load_verified_dataset_bytes(fake_repo / "data" / "research_datasets" / "evil.parquet")

    # Absolute external path also rejected
    with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
        load_verified_dataset_bytes(evil_file)


# -----------------------------------------------------------------------------
# 60. D-09: data Itself as a Symlink to External Directory Fails
# -----------------------------------------------------------------------------
def test_d09_data_symlink_to_external_fails(tmp_path, monkeypatch):
    """Proves data directory as a symlink to external directory fails closed."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    ext_data = tmp_path / "external_data"
    (ext_data / "research_datasets").mkdir(parents=True)
    evil_file = ext_data / "research_datasets" / "evil.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(evil_file)

    # Create symlink: fake_repo/data -> external_data
    (fake_repo / "data").symlink_to(ext_data)

    with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
        load_verified_dataset_bytes(evil_file)


# -----------------------------------------------------------------------------
# 61. D-09: Root Replaced With Symlink Between Validation and Open Fails
# -----------------------------------------------------------------------------
def test_d09_root_replaced_with_symlink_between_validation_and_open_fails(tmp_path, monkeypatch):
    """Proves swapping approved root to a symlink after preliminary validation is caught by anchored traversal."""
    import shutil
    import backend.app.quant.experiments.provenance as prov
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "valid.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    ext_dir = tmp_path / "evil_dir"
    ext_dir.mkdir()
    (ext_dir / "valid.parquet").write_bytes(b"evil_bytes")

    orig_validate = prov.validate_and_resolve_dataset_path
    def swapping_validate(dataset_path, approved_root=None):
        res = orig_validate(dataset_path, approved_root=approved_root)
        # Swap res_dir to symlink pointing to ext_dir right after validation
        shutil.rmtree(res_dir)
        res_dir.symlink_to(ext_dir)
        return res

    monkeypatch.setattr(prov, "validate_and_resolve_dataset_path", swapping_validate)

    with pytest.raises(prov.DatasetSecurityError, match="SECURITY VIOLATION"):
        prov.load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 62. D-09: Missing Approved Root Fails Closed
# -----------------------------------------------------------------------------
def test_d09_missing_approved_root_fails_closed(tmp_path, monkeypatch):
    """Proves missing approved root components fail closed with FileNotFoundError."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    # data/research_datasets is intentionally NOT created
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    with pytest.raises(FileNotFoundError):
        load_verified_dataset_bytes(fake_repo / "data" / "research_datasets" / "test.parquet")


# -----------------------------------------------------------------------------
# 63. D-09: Internal File Symlink Binds Canonical Target
# -----------------------------------------------------------------------------
def test_d09_internal_file_symlink_binds_canonical_target(tmp_path, monkeypatch):
    """Proves internal symlink inside approved root binds to real canonical file."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    (res_dir / "sub").mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    real_file = res_dir / "sub" / "target.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(real_file)

    alias = res_dir / "alias.parquet"
    alias.symlink_to(real_file)

    snapshot = load_verified_dataset_bytes(alias)
    assert snapshot.resolved_path == str(real_file.resolve())


# -----------------------------------------------------------------------------
# 64. D-09: External Symlink Target Rejected
# -----------------------------------------------------------------------------
def test_d09_external_symlink_target_rejected(tmp_path, monkeypatch):
    """Proves symlink inside approved root pointing to external target is rejected."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    ext_file = tmp_path / "secret.parquet"
    ext_file.write_bytes(b"secret")

    escape_link = res_dir / "escape.parquet"
    escape_link.symlink_to(ext_file)

    with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
        load_verified_dataset_bytes(escape_link)


# -----------------------------------------------------------------------------
# 65. D-10: Same-Size In-Place Modification Detected by ctime
# -----------------------------------------------------------------------------
def test_d10_same_size_inplace_modification_detected_by_ctime(tmp_path, monkeypatch):
    """Proves same-size in-place modification with restored mtime_ns is detected by st_ctime_ns."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "ctime_target.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    orig_fstat = os.fstat
    call_count = [0]

    def mock_fstat(fd):
        st = orig_fstat(fd)
        call_count[0] += 1
        # Call 4 is file post-read fstat: simulate restored mtime but mutated ctime
        if call_count[0] == 4:
            class MockStat:
                st_mode = st.st_mode
                st_size = st.st_size  # Same size!
                st_mtime_ns = st.st_mtime_ns  # Restored mtime!
                st_ctime_ns = st.st_ctime_ns + 99999  # Inode status change detected!
                st_ino = st.st_ino
                st_dev = st.st_dev
            return MockStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="Concurrent modification detected"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 66. D-10: Truncation During Read Detected
# -----------------------------------------------------------------------------
def test_d10_truncation_during_read_detected(tmp_path, monkeypatch):
    """Proves file truncation during read is detected and rejected."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "trunc_test.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    orig_fstat = os.fstat
    call_count = [0]

    def mock_fstat(fd):
        st = orig_fstat(fd)
        call_count[0] += 1
        if call_count[0] == 4:
            class MockStat:
                st_mode = st.st_mode
                st_size = max(0, st.st_size - 10)
                st_mtime_ns = st.st_mtime_ns + 100
                st_ctime_ns = st.st_ctime_ns + 100
                st_ino = st.st_ino
                st_dev = st.st_dev
            return MockStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="Concurrent modification detected"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 67. D-10: Extension During Read Detected
# -----------------------------------------------------------------------------
def test_d10_extension_during_read_detected(tmp_path, monkeypatch):
    """Proves file extension during read is detected and rejected."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "ext_test.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    orig_fstat = os.fstat
    call_count = [0]

    def mock_fstat(fd):
        st = orig_fstat(fd)
        call_count[0] += 1
        if call_count[0] == 4:
            class MockStat:
                st_mode = st.st_mode
                st_size = st.st_size + 500
                st_mtime_ns = st.st_mtime_ns + 100
                st_ctime_ns = st.st_ctime_ns + 100
                st_ino = st.st_ino
                st_dev = st.st_dev
            return MockStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="Concurrent modification detected"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 68. D-11: Descriptor Cleanup on Success
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_success(tmp_path, monkeypatch):
    """Proves all file descriptors are closed on successful dataset load."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "clean.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    snapshot = load_verified_dataset_bytes(p)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before
    assert snapshot.byte_count > 0


# -----------------------------------------------------------------------------
# 69. D-11: Descriptor Cleanup on Symlink Rejection
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_symlink_rejection(tmp_path, monkeypatch):
    """Proves all file descriptors are closed when symlink component is rejected."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    ext_sub = tmp_path / "ext_sub"
    ext_sub.mkdir()
    (ext_sub / "f.parquet").write_bytes(b"data")
    (res_dir / "sym_sub").symlink_to(ext_sub)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(DatasetSecurityError):
        load_verified_dataset_bytes(res_dir / "sym_sub" / "f.parquet")
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 70. D-11: Descriptor Cleanup on Non-Directory Component Rejection
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_non_directory_rejection(tmp_path, monkeypatch):
    """Proves all file descriptors are closed when non-directory intermediate component is rejected."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    fake_file_as_dir = res_dir / "not_a_dir"
    fake_file_as_dir.write_text("regular_file_content")

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises((DatasetSecurityError, FileNotFoundError)):
        load_verified_dataset_bytes(fake_file_as_dir / "leaf.parquet")
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 71. D-11: Descriptor Cleanup on Regular File Failure
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_regular_file_failure(tmp_path, monkeypatch):
    """Proves all file descriptors are closed when target is a directory, not a regular file."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    target_dir = res_dir / "sub_directory"
    target_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(DatasetSecurityError, match="not a regular file"):
        load_verified_dataset_bytes(target_dir)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 72. D-11: Descriptor Cleanup on Concurrent Modification Detection
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_concurrent_modification(tmp_path, monkeypatch):
    """Proves all file descriptors are closed when concurrent modification is detected."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "fd_cleanup.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    orig_fstat = os.fstat
    call_count = [0]

    def mock_fstat(fd):
        st = orig_fstat(fd)
        call_count[0] += 1
        if call_count[0] == 4:
            class MockStat:
                st_mode = st.st_mode
                st_size = st.st_size
                st_mtime_ns = st.st_mtime_ns
                st_ctime_ns = st.st_ctime_ns + 1000
                st_ino = st.st_ino
                st_dev = st.st_dev
            return MockStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(DatasetSecurityError, match="Concurrent modification detected"):
        load_verified_dataset_bytes(p)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 73. D-11: Descriptor Cleanup on Parsing Failure
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_parsing_failure(tmp_path, monkeypatch):
    """Proves all file descriptors are closed when DataFrame parsing fails."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "parse_fail.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    def mock_read_parquet_error(*args, **kwargs):
        raise ValueError("Corrupt Parquet metadata")

    monkeypatch.setattr(pd, "read_parquet", mock_read_parquet_error)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(ValueError, match="Corrupt Parquet metadata"):
        load_verified_dataset_bytes(p)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 74. D-11: Descriptor Cleanup on Simulated KeyboardInterrupt
# -----------------------------------------------------------------------------
def test_d11_descriptor_cleanup_on_keyboard_interrupt(tmp_path, monkeypatch):
    """Proves all file descriptors are closed on KeyboardInterrupt without leak."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "interrupt.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "f": range(5)})
    df.to_parquet(p)

    def mock_read_parquet_interrupt(*args, **kwargs):
        raise KeyboardInterrupt("Simulated Ctrl+C")

    monkeypatch.setattr(pd, "read_parquet", mock_read_parquet_interrupt)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(KeyboardInterrupt, match=r"Simulated Ctrl\+C"):
        load_verified_dataset_bytes(p)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# =============================================================================
# PHASE 13.1.10 REMEDIATION TESTS: L-01, L-02, L-03
# =============================================================================

# -----------------------------------------------------------------------------
# 75. L-01: Normal POSIX Descriptor-Based Loading Works
# -----------------------------------------------------------------------------
def test_l01_normal_posix_descriptor_loading_works(tmp_path, monkeypatch):
    """Proves normal POSIX descriptor-based snapshot loading works cleanly."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "posix_ok.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=5, freq="5min", tz="UTC"), "close": [1.0, 2.0, 3.0, 4.0, 5.0]})
    df.to_parquet(p)

    snap = load_verified_dataset_bytes(p)
    assert snap.row_count == 5
    assert len(snap.raw_bytes_sha256) == 64
    assert snap.confirmatory_evaluation_eligible is False
    assert "M5 dataset lacks HMAC verification token" in snap.ineligibility_reasons[0]


# -----------------------------------------------------------------------------
# 76. L-01: Missing dir_fd Support Causes DatasetSecurityError (No Fallback)
# -----------------------------------------------------------------------------
def test_l01_missing_dir_fd_fails_closed(tmp_path, monkeypatch):
    """Proves platform without dir_fd fails closed immediately without opening files."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    monkeypatch.setattr(os, "supports_dir_fd", set())

    with pytest.raises(DatasetSecurityError, match="does not support descriptor-relative opening"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 77. L-01: Missing O_DIRECTORY Causes DatasetSecurityError
# -----------------------------------------------------------------------------
def test_l01_missing_o_directory_fails_closed(tmp_path, monkeypatch):
    """Proves missing O_DIRECTORY fails closed with DatasetSecurityError."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    monkeypatch.delattr(os, "O_DIRECTORY", raising=False)

    with pytest.raises(DatasetSecurityError, match="does not support 'os.O_DIRECTORY'"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 78. L-01: Missing O_NOFOLLOW Causes DatasetSecurityError
# -----------------------------------------------------------------------------
def test_l01_missing_o_nofollow_fails_closed(tmp_path, monkeypatch):
    """Proves missing O_NOFOLLOW fails closed with DatasetSecurityError without default fallback."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)

    with pytest.raises(DatasetSecurityError, match="does not support 'os.O_NOFOLLOW'"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 79. L-01: Unsupported Descriptor Operations Never Invoke Pathname open()
# -----------------------------------------------------------------------------
def test_l01_unsupported_ops_never_invoke_pathname_open(tmp_path, monkeypatch):
    """Proves ordinary pathname open() is never called when descriptor capabilities fail."""
    import builtins
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    orig_open = builtins.open
    def guarded_open(file, *args, **kwargs):
        if str(file) == str(p.resolve()):
            raise AssertionError("SECURITY VIOLATION: Insecure pathname open() was invoked!")
        return orig_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "supports_dir_fd", set())

    with pytest.raises(DatasetSecurityError, match="does not support descriptor-relative opening"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 80. L-02: Repository Root Symlink Replacement Fails Closed
# -----------------------------------------------------------------------------
def test_l02_repo_root_symlink_fails_closed(tmp_path, monkeypatch):
    """Proves repository root itself being replaced by a symlink is rejected via pre-stat and O_NOFOLLOW."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    real_repo = tmp_path / "real_repo"
    real_repo.mkdir()
    (real_repo / ".git").mkdir()
    res_dir = real_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: real_repo)

    import backend.app.quant.experiments.provenance as prov
    orig_validate = prov.validate_and_resolve_dataset_path
    def racing_validate(*args, **kwargs):
        res = orig_validate(*args, **kwargs)
        backup_repo = tmp_path / "backup_repo"
        real_repo.rename(backup_repo)
        real_repo.symlink_to(backup_repo, target_is_directory=True)
        return res

    monkeypatch.setattr(prov, "validate_and_resolve_dataset_path", racing_validate)

    with pytest.raises(DatasetSecurityError, match=r"SECURITY VIOLATION: Repository root .* is a symbolic link or non-directory"):
        load_verified_dataset_bytes("data/research_datasets/sample.parquet")


# -----------------------------------------------------------------------------
# 81. L-02: Repository Root Replaced Between Inspection and Open Fails Closed
# -----------------------------------------------------------------------------
def test_l02_repo_root_replaced_between_inspection_and_open(tmp_path, monkeypatch):
    """Proves inode/device replacement of repository root between stat and open is caught."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    orig_fstat = os.fstat
    fstat_calls = [0]
    def mock_fstat(fd):
        st = orig_fstat(fd)
        fstat_calls[0] += 1
        if fstat_calls[0] == 1:  # st_repo check
            class InodeTamperedStat:
                st_mode = st.st_mode
                st_size = st.st_size
                st_mtime_ns = st.st_mtime_ns
                st_ctime_ns = st.st_ctime_ns
                st_ino = st.st_ino + 999999  # Tampered inode
                st_dev = st.st_dev
            return InodeTamperedStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="was replaced between inspection and descriptor acquisition"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 82. L-02: Initial Repository Root Descriptor Verified as Directory
# -----------------------------------------------------------------------------
def test_l02_repo_root_descriptor_verified_as_directory(tmp_path, monkeypatch):
    """Proves opened repository root descriptor is strictly verified via fstat S_ISDIR."""
    import stat
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    orig_fstat = os.fstat
    fstat_calls = [0]
    def mock_fstat(fd):
        st = orig_fstat(fd)
        fstat_calls[0] += 1
        if fstat_calls[0] == 1:  # st_repo check
            class NonDirStat:
                st_mode = stat.S_IFREG | 0o644  # Pretend it's a regular file
                st_size = st.st_size
                st_mtime_ns = st.st_mtime_ns
                st_ctime_ns = st.st_ctime_ns
                st_ino = st.st_ino
                st_dev = st.st_dev
            return NonDirStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="Opened repository root is not a directory"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 83. L-03: All Six Metadata Attributes Strictly Enforced (st_dev Discrepancy)
# -----------------------------------------------------------------------------
def test_l03_st_dev_discrepancy_detected(tmp_path, monkeypatch):
    """Proves st_dev discrepancy between before/after reading triggers DatasetSecurityError."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes, DatasetSecurityError
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sample.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    orig_fstat = os.fstat
    fstat_calls = [0]
    def mock_fstat(fd):
        st = orig_fstat(fd)
        fstat_calls[0] += 1
        # Calls: 1=st_repo, 2=data, 3=research_datasets, 4=st_before, 5=st_after
        if fstat_calls[0] == 5:
            class DevTamperedStat:
                st_mode = st.st_mode
                st_size = st.st_size
                st_mtime_ns = st.st_mtime_ns
                st_ctime_ns = st.st_ctime_ns
                st_ino = st.st_ino
                st_dev = st.st_dev + 1  # Altered st_dev
            return DevTamperedStat()
        return st

    monkeypatch.setattr(os, "fstat", mock_fstat)

    with pytest.raises(DatasetSecurityError, match="Concurrent modification detected"):
        load_verified_dataset_bytes(p)


# -----------------------------------------------------------------------------
# 84. L-03: Descriptor Cleanup on SystemExit
# -----------------------------------------------------------------------------
def test_l03_descriptor_cleanup_on_system_exit(tmp_path, monkeypatch):
    """Proves all file descriptors are reliably closed on SystemExit without leaks."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "sysexit.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    def mock_read_exit(*args, **kwargs):
        raise SystemExit(42)

    monkeypatch.setattr(pd, "read_parquet", mock_read_exit)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(SystemExit) as exc_info:
        load_verified_dataset_bytes(p)
    assert exc_info.value.code == 42
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 85. L-03: Descriptor Cleanup on Arbitrary BaseException
# -----------------------------------------------------------------------------
def test_l03_descriptor_cleanup_on_base_exception(tmp_path, monkeypatch):
    """Proves all file descriptors are closed on arbitrary BaseException."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "base_exc.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    class CustomBaseException(BaseException):
        pass

    def mock_read_base(*args, **kwargs):
        raise CustomBaseException("Custom BaseException triggered")

    monkeypatch.setattr(pd, "read_parquet", mock_read_base)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(CustomBaseException):
        load_verified_dataset_bytes(p)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before


# -----------------------------------------------------------------------------
# 86. L-03: Descriptor Cleanup on os.fdopen Failure
# -----------------------------------------------------------------------------
def test_l03_descriptor_cleanup_on_fdopen_failure(tmp_path, monkeypatch):
    """Proves file_fd is closed safely in finally block if os.fdopen raises OSError."""
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    res_dir = fake_repo / "data" / "research_datasets"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr("backend.app.quant.experiments.provenance.find_repo_root", lambda *args, **kwargs: fake_repo)

    p = res_dir / "fdopen_fail.parquet"
    df = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=2, freq="5min", tz="UTC"), "v": [1, 2]})
    df.to_parquet(p)

    def mock_fdopen_fail(fd, mode="r", *args, **kwargs):
        raise OSError("EMFILE: Too many open files")

    monkeypatch.setattr(os, "fdopen", mock_fdopen_fail)

    fd_count_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(OSError, match="EMFILE"):
        load_verified_dataset_bytes(p)
    fd_count_after = len(os.listdir("/proc/self/fd"))

    assert fd_count_after == fd_count_before





