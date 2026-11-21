"""
Test suite for Phase 4 Step 4.3: Corrective Fixes & Research Pipeline Hardening.

Verifies:
1. Logistic Regression convergence and optimizer warning reporting.
2. Safe walk-forward splitter manifest handling (no production writes by default).
3. Explicit probability source selection ('raw' vs 'calibrated') in WalkForwardEvaluator.
4. Per-class One-vs-Rest (OvR) calibration diagnostics with analytically known synthetic values.
5. Explicit LightGBM hyperparameters configuration (subsample_freq=0).
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.ml.evaluator import (
    WalkForwardEvaluator,
    calculate_binary_brier_score,
    calculate_ovr_calibration_diagnostics,
)
from backend.app.quant.ml.model_trainer import (
    APPROVED_MODEL_CONFIGS,
    ConvergenceStatus,
    ModelConfig,
    WalkForwardModelTrainer,
)
from backend.app.quant.ml.schemas import (
    CALIBRATED_PROBABILITY_COLUMNS,
    CLASS_ORDER_RAW,
    FEATURE_ALLOWLIST,
    METADATA_SCHEMA,
    PROBABILITY_COLUMNS,
    TARGET_COLUMNS,
    TARGET_SCHEMA,
)
from backend.app.quant.ml.walk_forward import (
    DEFAULT_MANIFEST_DIR,
    PurgedWalkForwardSplitter,
    WalkForwardFoldConfig,
)


@pytest.fixture
def synthetic_dev_df() -> pd.DataFrame:
    """Creates a deterministic synthetic development dataframe for isolated testing."""
    np.random.seed(42)
    n_rows = 300
    timestamps = pd.date_range("2024-01-01 00:00:00", periods=n_rows, freq="5min", tz="UTC")

    data = {
        METADATA_SCHEMA.row_id: np.arange(n_rows),
        METADATA_SCHEMA.decision_timestamp: timestamps,
        TARGET_SCHEMA.event_end_timestamp: timestamps + pd.Timedelta(minutes=30),
        TARGET_SCHEMA.label_available_at: timestamps + pd.Timedelta(minutes=30),
        TARGET_SCHEMA.directional_target: np.random.choice([-1, 0, 1], size=n_rows, p=[0.3, 0.4, 0.3]),
    }

    from backend.app.quant.ml.schemas import CATEGORICAL_FEATURES
    for col in FEATURE_ALLOWLIST:
        if col in CATEGORICAL_FEATURES:
            data[col] = np.random.choice(["LONDON_CORE", "ASIAN_CORE"], size=n_rows)
        else:
            data[col] = np.random.randn(n_rows).astype(np.float64)

    for col in TARGET_COLUMNS:
        if col not in data:
            data[col] = 0

    return pd.DataFrame(data)


class CustomEstimatorWithoutIterationMetadata:
    """Estimator that lacks n_iter_ and best_iteration_ metadata."""
    def __init__(self):
        self.classes_ = np.array([-1, 0, 1])

    def fit(self, X, y):
        return self

    def predict_proba(self, X):
        N = len(X)
        return np.ones((N, 3)) / 3.0


# =========================================================================
# 1. Logistic Regression Convergence Reporting Tests
# =========================================================================

def test_logistic_regression_convergence_failure_reporting(synthetic_dev_df, tmp_path):
    """
    Verifies that when LogisticRegression fails to converge (max_iter=1),
    converged=False is accurately reported, actual iterations are captured,
    and ConvergenceWarning is preserved in warnings.
    """
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_1",
        val_name="test_val",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=4,
        bar_duration_minutes=5,
        folds_config=[fold_cfg],
        manifest_dir=tmp_path / "manifests",
    )
    splits = splitter.generate_splits(synthetic_dev_df)
    assert len(splits) == 1
    fold = splits[0]

    # Configure Logistic Regression with max_iter=1 to force non-convergence
    config = ModelConfig(
        model_id="test_lr_non_converged",
        display_name="Test LR Non-Converged",
        model_family="linear",
        random_state=42,
        hyperparameters={
            "solver": "lbfgs",
            "max_iter": 1,
            "C": 1.0,
            "random_state": 42,
        },
    )

    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )

    _, _, result = trainer.train_fold(synthetic_dev_df, fold, config)

    # Invariants verification
    assert result.converged is False, "Model must not be reported as converged when max_iter=1 is reached"
    assert result.convergence_status == ConvergenceStatus.FAILED.value
    assert result.convergence_warning_detected is True, "ConvergenceWarning must be detected"
    assert result.actual_iterations == 1, "Actual iterations must be recorded as 1"
    assert result.max_iterations == 1, "Configured max iterations must be recorded as 1"
    assert len(result.warnings) > 0, "Warnings list must not be empty"
    assert any("ConvergenceWarning" in w for w in result.warnings), "ConvergenceWarning text must be preserved"


def test_logistic_regression_converged_reporting(synthetic_dev_df, tmp_path):
    """
    Verifies that when LogisticRegression converges within max_iter,
    converged=True is accurately reported and convergence_warning_detected=False.
    """
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_1",
        val_name="test_val",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=4,
        bar_duration_minutes=5,
        folds_config=[fold_cfg],
        manifest_dir=tmp_path / "manifests",
    )
    splits = splitter.generate_splits(synthetic_dev_df)
    fold = splits[0]

    # Use a large max_iter and higher tolerance on small dataset to guarantee convergence
    config = ModelConfig(
        model_id="test_lr_converged",
        display_name="Test LR Converged",
        model_family="linear",
        random_state=42,
        hyperparameters={
            "solver": "lbfgs",
            "max_iter": 500,
            "tol": 1e-1,
            "C": 0.01,
            "random_state": 42,
        },
    )

    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )

    _, _, result = trainer.train_fold(synthetic_dev_df, fold, config)

    # Invariants verification
    assert result.converged is True, "Model must report converged=True when optimizer converges"
    assert result.convergence_status == ConvergenceStatus.CONVERGED.value
    assert result.convergence_warning_detected is False, "No ConvergenceWarning should be detected"
    assert result.actual_iterations is not None
    assert result.actual_iterations < 500, "Actual iterations must be strictly less than max_iter"
    assert result.max_iterations == 500


def test_convergence_iteration_limit_reached(synthetic_dev_df, tmp_path):
    """
    Verifies that when actual_iterations >= max_iterations, converged=False and
    convergence_status='failed' are reported.
    """
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_limit",
        val_name="test_val_limit",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=4,
        bar_duration_minutes=5,
        folds_config=[fold_cfg],
        manifest_dir=tmp_path / "manifests",
    )
    splits = splitter.generate_splits(synthetic_dev_df)
    fold = splits[0]

    config = ModelConfig(
        model_id="test_lr_limit",
        display_name="Test LR Limit",
        model_family="linear",
        random_state=42,
        hyperparameters={
            "solver": "lbfgs",
            "max_iter": 5,
            "tol": 1e-15,
            "C": 1.0,
            "random_state": 42,
        },
    )

    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )

    _, _, result = trainer.train_fold(synthetic_dev_df, fold, config)

    assert result.converged is False
    assert result.convergence_status == ConvergenceStatus.FAILED.value
    assert result.actual_iterations is not None
    assert result.max_iterations is not None
    assert result.actual_iterations >= result.max_iterations


def test_missing_iteration_metadata_without_warning(synthetic_dev_df, tmp_path, monkeypatch):
    """
    Verifies that when an estimator lacks iteration metadata (n_iter_) and emits no warning,
    converged=None and convergence_status='unknown' are reported (NOT True).
    """
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_unknown",
        val_name="test_val_unknown",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=4,
        bar_duration_minutes=5,
        folds_config=[fold_cfg],
        manifest_dir=tmp_path / "manifests",
    )
    splits = splitter.generate_splits(synthetic_dev_df)
    fold = splits[0]

    config = ModelConfig(
        model_id="test_custom_unknown",
        display_name="Test Custom Unknown",
        model_family="custom_iterative",
        random_state=42,
        hyperparameters={},
    )

    monkeypatch.setattr(
        "backend.app.quant.ml.model_trainer.build_model_pipeline",
        lambda cfg: CustomEstimatorWithoutIterationMetadata(),
    )

    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )

    _, _, result = trainer.train_fold(synthetic_dev_df, fold, config)

    # Missing iteration evidence must produce explicit unknown state, NOT True
    assert result.converged is None, "Missing metadata without warning must NOT be reported as converged=True"
    assert result.convergence_status == ConvergenceStatus.UNKNOWN.value
    assert result.actual_iterations is None
    assert result.convergence_warning_detected is False


def test_baseline_model_convergence_behavior(synthetic_dev_df, tmp_path):
    """
    Verifies that baseline models (DummyClassifier) are explicitly identified as not applicable
    (converged=None, convergence_status='not_applicable') rather than numerically converged.
    """
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_baseline",
        val_name="test_val_baseline",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=4,
        bar_duration_minutes=5,
        folds_config=[fold_cfg],
        manifest_dir=tmp_path / "manifests",
    )
    splits = splitter.generate_splits(synthetic_dev_df)
    fold = splits[0]

    config = APPROVED_MODEL_CONFIGS["prior_dummy"]

    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )

    _, _, result = trainer.train_fold(synthetic_dev_df, fold, config)

    assert result.converged is None, "Baseline model must not be described as numerically converged"
    assert result.convergence_status == ConvergenceStatus.NOT_APPLICABLE.value
    assert result.convergence_warning_detected is False


def test_tree_estimator_numerical_convergence_not_applicable(synthetic_dev_df, tmp_path):
    """
    Verifies that estimators for which numerical convergence is not applicable (e.g. LightGBM GBDT)
    report converged=None and convergence_status='not_applicable'.
    """
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_tree",
        val_name="test_val_tree",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=4,
        bar_duration_minutes=5,
        folds_config=[fold_cfg],
        manifest_dir=tmp_path / "manifests",
    )
    splits = splitter.generate_splits(synthetic_dev_df)
    fold = splits[0]

    config = ModelConfig(
        model_id="test_lgb_tree",
        display_name="Test LGB Tree",
        model_family="tree",
        random_state=42,
        hyperparameters={
            "objective": "multiclass",
            "num_class": 3,
            "n_estimators": 5,
            "learning_rate": 0.1,
            "random_state": 42,
            "verbose": -1,
            "n_jobs": 1,
        },
    )

    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )

    _, _, result = trainer.train_fold(synthetic_dev_df, fold, config)

    assert result.converged is None, "Tree boosting without early stopping is not numerically converged"
    assert result.convergence_status == ConvergenceStatus.NOT_APPLICABLE.value
    assert result.convergence_warning_detected is False


# =========================================================================
# 2. Safe Walk-Forward Splitter Manifest Tests
# =========================================================================

def test_splitter_default_no_writes_to_production(synthetic_dev_df):
    """
    Verifies that invoking PurgedWalkForwardSplitter without manifest_dir
    defaults to in-memory manifests (manifest_dir=None) and does NOT write
    or modify files in the production manifest directory.
    """
    prod_dir = DEFAULT_MANIFEST_DIR
    assert prod_dir.exists(), f"Production manifest directory {prod_dir} must exist"

    # Capture state of production files before test
    files_before = {p: p.stat().st_mtime_ns for p in prod_dir.glob("*.json")}
    assert len(files_before) > 0, "Production manifests must be present"

    # Verify default constructor has manifest_dir is None
    default_splitter = PurgedWalkForwardSplitter()
    assert default_splitter.manifest_dir is None, "manifest_dir must default to None"

    # Single-fold test with default manifest_dir=None
    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_safe",
        val_name="test_val_safe",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(folds_config=[fold_cfg])
    assert splitter.manifest_dir is None

    splits = splitter.generate_splits(synthetic_dev_df)
    assert len(splits) == 1

    # Verify that in-memory manifests were generated properly
    for fold in splits:
        assert fold.manifest is not None
        assert fold.manifest.is_leak_free is True

    # Verify that production files are completely untouched
    files_after = {p: p.stat().st_mtime_ns for p in prod_dir.glob("*.json")}
    assert files_before == files_after, "Production manifests must not be modified or created by default splitter"


def test_splitter_explicit_manifest_output(synthetic_dev_df, tmp_path):
    """
    Verifies that when an explicit manifest_dir is provided, fold manifests
    and the consolidated walk-forward manifest are written to that directory.
    """
    target_dir = tmp_path / "custom_manifests"
    assert not target_dir.exists()

    fold_cfg = WalkForwardFoldConfig(
        fold_id="test_fold_explicit",
        val_name="test_val_explicit",
        val_start_utc="2024-01-01 12:00:00+00:00",
        val_end_utc="2024-01-01 23:55:00+00:00",
    )
    splitter = PurgedWalkForwardSplitter(folds_config=[fold_cfg], manifest_dir=target_dir)
    assert splitter.manifest_dir == target_dir

    splits = splitter.generate_splits(synthetic_dev_df)
    assert len(splits) == 1

    assert target_dir.exists()
    assert (target_dir / "walk_forward_manifest.json").exists()
    assert (target_dir / "test_fold_explicit_manifest.json").exists()


# =========================================================================
# 3. Explicit Probability Source Selection in Evaluator
# =========================================================================

def test_evaluator_probability_source_selection():
    """
    Verifies that evaluate_predictions strictly selects between raw and
    calibrated probabilities and does not silently fall back.
    """
    evaluator = WalkForwardEvaluator()

    # Synthetic prediction dataset where raw and calibrated probabilities differ
    df = pd.DataFrame(
        {
            "actual_label": [-1, 0, 1, 0],
            "predicted_label": [-1, 0, 1, 0],
            "prob_sell": [0.70, 0.10, 0.10, 0.10],
            "prob_wait": [0.20, 0.80, 0.10, 0.80],
            "prob_buy": [0.10, 0.10, 0.80, 0.10],
            "cal_prob_sell": [0.40, 0.30, 0.30, 0.30],
            "cal_prob_wait": [0.30, 0.40, 0.30, 0.40],
            "cal_prob_buy": [0.30, 0.30, 0.40, 0.30],
        }
    )

    eval_raw = evaluator.evaluate_predictions(df, evaluation_id="eval_raw", probability_source="raw")
    eval_cal = evaluator.evaluate_predictions(df, evaluation_id="eval_cal", probability_source="calibrated")

    # Invariants verification
    assert eval_raw.probability_source == "raw"
    assert eval_cal.probability_source == "calibrated"

    # Confident raw probabilities yield much lower log loss than softened calibrated probabilities on this synthetic set
    assert eval_raw.log_loss < eval_cal.log_loss
    assert eval_raw.brier_score != eval_cal.brier_score
    assert eval_raw.mean_predicted_probabilities["SELL"] == pytest.approx(0.25, abs=1e-4)
    assert eval_cal.mean_predicted_probabilities["SELL"] == pytest.approx(0.325, abs=1e-4)


def test_evaluator_calibrated_mode_missing_columns_failure():
    """
    Verifies that evaluate_predictions raises KeyError when calibrated evaluation
    is requested on a dataframe lacking cal_prob_* columns.
    """
    evaluator = WalkForwardEvaluator()
    df = pd.DataFrame(
        {
            "actual_label": [-1, 0, 1],
            "predicted_label": [-1, 0, 1],
            "prob_sell": [0.6, 0.2, 0.2],
            "prob_wait": [0.2, 0.6, 0.2],
            "prob_buy": [0.2, 0.2, 0.6],
        }
    )

    with pytest.raises(KeyError, match="Calibrated probability evaluation requested, but missing column"):
        evaluator.evaluate_predictions(df, evaluation_id="eval_fail", probability_source="calibrated")

    with pytest.raises(ValueError, match="Unsupported probability_source"):
        evaluator.evaluate_predictions(df, evaluation_id="eval_fail", probability_source="invalid_source")


# =========================================================================
# 4. Per-Class One-vs-Rest Calibration Diagnostics Tests
# =========================================================================

def test_ovr_calibration_diagnostics_deterministic():
    """
    Verifies that calculate_binary_brier_score and calculate_ovr_calibration_diagnostics
    produce analytically exact results on a small known synthetic array.

    Test scenario:
      N = 4 observations
      y_true_raw = [-1, 0, 1, -1]
      y_sell = [1, 0, 0, 1]
      p_sell = [0.85, 0.15, 0.25, 0.75]

      Analytic Binary Brier for SELL:
        ((0.85-1)^2 + (0.15-0)^2 + (0.25-0)^2 + (0.75-1)^2) / 4
        = (0.0225 + 0.0225 + 0.0625 + 0.0625) / 4 = 0.1700 / 4 = 0.042500

      Analytic 10-bin OvR ECE for SELL:
        Bin 1 (0.1, 0.2]: p=0.15, y=0.0 -> err = |0 - 0.15| * (1/4) = 0.0375
        Bin 2 (0.2, 0.3]: p=0.25, y=0.0 -> err = |0 - 0.25| * (1/4) = 0.0625
        Bin 7 (0.7, 0.8]: p=0.75, y=1.0 -> err = |1 - 0.75| * (1/4) = 0.0625
        Bin 8 (0.8, 0.9]: p=0.85, y=1.0 -> err = |1 - 0.85| * (1/4) = 0.0375
        Total ECE = 0.0375 + 0.0625 + 0.0625 + 0.0375 = 0.200000
    """
    y_true_raw = np.array([-1, 0, 1, -1], dtype=int)
    probs = np.array(
        [
            [0.85, 0.10, 0.05],  # obs 0: true = -1 (SELL)
            [0.15, 0.80, 0.05],  # obs 1: true = 0 (WAIT)
            [0.25, 0.15, 0.60],  # obs 2: true = +1 (BUY)
            [0.75, 0.15, 0.10],  # obs 3: true = -1 (SELL)
        ],
        dtype=np.float64,
    )

    y_sell_binary = (y_true_raw == -1).astype(float)
    p_sell = probs[:, 0]

    # 1. Test binary Brier score helper
    brier_sell = calculate_binary_brier_score(y_sell_binary, p_sell)
    assert brier_sell == 0.0425, f"Expected binary Brier 0.0425, got {brier_sell}"

    # 2. Test OvR diagnostics
    diag = calculate_ovr_calibration_diagnostics(y_true_raw, probs, n_bins=10)

    assert "SELL" in diag
    assert "WAIT" in diag
    assert "BUY" in diag

    sell_diag = diag["SELL"]
    assert sell_diag.support == 2
    assert sell_diag.base_rate == 0.5
    assert sell_diag.binary_brier_score == 0.0425
    assert sell_diag.ovr_ece == 0.200000

    # Check bin details for SELL
    non_empty_bins = [b for b in sell_diag.bins if b.sample_count > 0]
    assert len(non_empty_bins) == 4
    bin_indices = [b.bin_index for b in non_empty_bins]
    assert bin_indices == [1, 2, 7, 8]


def test_evaluator_compute_calibration_diagnostics_integration():
    """Verifies evaluator.compute_calibration_diagnostics on DataFrame inputs."""
    evaluator = WalkForwardEvaluator()
    df = pd.DataFrame(
        {
            "actual_label": [-1, 0, 1, -1],
            "prob_sell": [0.85, 0.15, 0.25, 0.75],
            "prob_wait": [0.10, 0.80, 0.15, 0.15],
            "prob_buy": [0.05, 0.05, 0.60, 0.10],
            "cal_prob_sell": [0.80, 0.20, 0.30, 0.70],
            "cal_prob_wait": [0.10, 0.70, 0.20, 0.20],
            "cal_prob_buy": [0.10, 0.10, 0.50, 0.10],
        }
    )

    res_raw = evaluator.compute_calibration_diagnostics(df, probability_source="raw")
    assert res_raw["probability_source"] == "raw"
    assert res_raw["sample_count"] == 4
    assert res_raw["diagnostics"]["SELL"]["ovr_ece"] == 0.200000

    res_cal = evaluator.compute_calibration_diagnostics(df, probability_source="calibrated")
    assert res_cal["probability_source"] == "calibrated"
    assert res_cal["sample_count"] == 4


# =========================================================================
# 5. Effective LightGBM Configuration Documented
# =========================================================================

def test_lightgbm_hyperparameters_explicit_subsample_freq():
    """
    Verifies that APPROVED_MODEL_CONFIGS for LightGBM explicitly sets
    subsample_freq=0 so row bagging is explicitly documented as inactive,
    while feature subsampling colsample_bytree=0.8 is active.
    """
    lgb_config = APPROVED_MODEL_CONFIGS["lightgbm_multiclass"]
    params = lgb_config.hyperparameters

    assert params.get("subsample_freq") == 0, "subsample_freq must be explicitly 0"
    assert params.get("subsample") == 0.8, "subsample must be 0.8"
    assert params.get("colsample_bytree") == 0.8, "colsample_bytree must be 0.8"
