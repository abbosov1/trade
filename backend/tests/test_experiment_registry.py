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

from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    InstitutionalBacktester,
    M1QuoteCache,
)
from backend.app.quant.backtesting.metrics import PerformanceMetrics
from backend.app.quant.experiments.provenance import (
    compute_canonical_config_hash,
    get_software_provenance,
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
