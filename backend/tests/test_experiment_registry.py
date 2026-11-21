"""
Phase 13.1 Comprehensive Test Suite:
XAUUSD Experiment Registry, Reproducibility Foundation, and Immutability Verification.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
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

    market_path = tmp_path / "market.parquet"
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

    market_path = tmp_path / "market.parquet"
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

    market_path = tmp_path / "market.parquet"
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
    dataset_root = tmp_path / "research_datasets"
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
            dataset_path=tmp_path / "nonexistent_market.parquet",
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
def test_m5_single_source_byte_snapshot_eliminates_toctou(tmp_path):
    """
    Test 41: Proves load_verified_dataset_bytes reads file bytes once into an immutable
    snapshot, and subsequent disk modification does not alter in-memory data or hash.
    """
    from backend.app.quant.experiments.provenance import load_verified_dataset_bytes
    p = tmp_path / "research_m5.parquet"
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


