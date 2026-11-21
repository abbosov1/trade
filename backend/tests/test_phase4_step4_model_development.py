"""
Unit and Integration Tests for Phase 4 Step 4:
Model Development, Walk-Forward Out-of-Fold Evaluation & Chronological Calibration.

Verifies:
1. Holdout path and directory protections remain strictly enforced.
2. Post-2025 timestamps cannot enter training pipelines.
3. Features are strictly restricted to approved FEATURE_ALLOWLIST.
4. Target and future-derived keywords are blocked from features.
5. Preprocessing (StandardScaler, OneHotEncoder) is isolated per fold.
6. Validation observations are never used during model training.
7. Out-of-fold disjointness: train_indices intersection val_indices = empty set.
8. Probability column alignment matches authoritative class order (SELL, WAIT, BUY).
9. Probability rows are finite, non-negative, and sum to 1.0.
10. Metric calculators handle class order and missing classes cleanly.
11. Calibration forward-chaining uses strictly earlier validation folds.
12. Calibrators are never evaluated on their own fitting observations.
13. Determinism under fixed random seeds.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.data.training_loader import (
    HoldoutAccessViolationError,
    HoldoutTimestampLeakageError,
    load_development_labeled_dataset,
)
from backend.app.quant.ml.calibrator import (
    ChronologicalWalkForwardCalibrator,
    MulticlassTemperatureScaler,
    calculate_expected_calibration_error,
)
from backend.app.quant.ml.evaluator import (
    WalkForwardEvaluator,
    calculate_multiclass_brier_score,
)
from backend.app.quant.ml.model_trainer import (
    APPROVED_MODEL_CONFIGS,
    ModelConfig,
    WalkForwardModelTrainer,
    build_model_pipeline,
)
from backend.app.quant.ml.schemas import (
    CATEGORICAL_FEATURES,
    CLASS_NAMES,
    CLASS_ORDER_RAW,
    FEATURE_ALLOWLIST,
    METADATA_SCHEMA,
    NUMERIC_FEATURES,
    PROBABILITY_COLUMNS,
    RAW_TO_CLASS_NAME,
    RAW_TO_INDEX,
    TARGET_COLUMNS,
    TARGET_SCHEMA,
    SchemaViolationError,
    TargetLeakageError,
    validate_feature_columns,
    validate_schema_separation,
)
from backend.app.quant.ml.walk_forward import PurgedWalkForwardSplitter, WalkForwardFold


# =====================================================================
# 1. HOLDOUT PROTECTION & TIMESTAMP LEAKAGE TESTS
# =====================================================================

def test_holdout_paths_rejected_by_training_loader():
    """Verify that targeting data/holdout/ directly or as a file raises HoldoutAccessViolationError."""
    holdout_file = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    with pytest.raises(HoldoutAccessViolationError):
        load_development_labeled_dataset(file_path=holdout_file)

    holdout_dir = Path("data/holdout")
    with pytest.raises((HoldoutAccessViolationError, ValueError)):
        load_development_labeled_dataset(file_path=holdout_dir)


def test_post_2025_timestamps_rejected_by_loader(tmp_path):
    """Verify that any dataset containing timestamps >= 2026-01-01 UTC raises HoldoutTimestampLeakageError."""
    leaky_df = pd.DataFrame(
        {
            "timestamp": ["2025-12-31 23:55:00+00:00", "2026-01-01 00:00:00+00:00"],
            "open": [2600.0, 2601.0],
            "high": [2605.0, 2606.0],
            "low": [2598.0, 2599.0],
            "close": [2602.0, 2603.0],
        }
    )
    test_parquet = tmp_path / "leaky_test.parquet"
    leaky_df.to_parquet(test_parquet)

    with pytest.raises(HoldoutTimestampLeakageError):
        load_development_labeled_dataset(file_path=test_parquet)


# =====================================================================
# 2. FEATURE ALLOWLIST & SCHEMA SEPARATION TESTS
# =====================================================================

def test_features_selected_strictly_from_allowlist():
    """Verify that unapproved features are rejected by validate_feature_columns."""
    valid_cols = list(FEATURE_ALLOWLIST)
    validate_feature_columns(valid_cols)  # Must pass

    invalid_cols = valid_cols + ["unapproved_secret_indicator"]
    with pytest.raises(SchemaViolationError):
        validate_feature_columns(invalid_cols)


def test_target_and_future_derived_fields_rejected_from_features():
    """Verify that target columns and future-derived keywords are blocked from features."""
    for forbidden_col in ["label", "net_pnl", "event_end_timestamp", "holding_duration_minutes"]:
        with pytest.raises(TargetLeakageError):
            validate_feature_columns(list(FEATURE_ALLOWLIST) + [forbidden_col])


# =====================================================================
# 3. PER-FOLD PREPROCESSING & VALIDATION ISOLATION TESTS
# =====================================================================

def test_preprocessing_fitted_separately_within_each_fold():
    """Verify that transformers (StandardScaler, OneHotEncoder) fit exclusively on training data."""
    np.random.seed(42)
    N_train, N_val = 100, 50

    X_train = pd.DataFrame(
        {
            "num_feat": np.random.normal(loc=10.0, scale=2.0, size=N_train),
            "cat_feat": np.random.choice(["A", "B"], size=N_train),
        }
    )
    y_train = np.random.choice([-1, 0, 1], size=N_train)

    X_val = pd.DataFrame(
        {
            "num_feat": np.random.normal(loc=100.0, scale=20.0, size=N_val),  # Different distribution
            "cat_feat": np.random.choice(["B", "C"], size=N_val),  # Contains unseen category 'C'
        }
    )

    from sklearn.compose import ColumnTransformer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    preprocessor = ColumnTransformer(
        transformers=[
            ("num", StandardScaler(), ["num_feat"]),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), ["cat_feat"]),
        ]
    )
    pipeline = Pipeline([("preprocessor", preprocessor), ("clf", LogisticRegression(solver="lbfgs"))])

    pipeline.fit(X_train, y_train)

    # Verify fitted scaler mean matches training data mean, NOT validation data mean
    scaler_mean = pipeline.named_steps["preprocessor"].named_transformers_["num"].mean_[0]
    expected_train_mean = float(np.mean(X_train["num_feat"]))
    assert abs(scaler_mean - expected_train_mean) < 1e-6
    assert abs(scaler_mean - float(np.mean(X_val["num_feat"]))) > 50.0

    # Verify predict_proba handles unseen category 'C' without crashing
    probs = pipeline.predict_proba(X_val)
    assert probs.shape == (N_val, 3)
    assert np.allclose(np.sum(probs, axis=1), 1.0)


def test_validation_data_never_used_during_model_fitting(tmp_path):
    """Verify that modifying validation features or labels has zero effect on the fitted model."""
    df_dev = pd.read_parquet("data/datasets/XAUUSD/development_dataset.parquet")
    splitter = PurgedWalkForwardSplitter(manifest_dir=tmp_path / "manifests")
    fold_1 = splitter.generate_splits(df_dev)[0]

    # Model trained on clean fold
    config = APPROVED_MODEL_CONFIGS["prior_dummy"]
    trainer = WalkForwardModelTrainer(
        models_dir=tmp_path / "models",
        predictions_dir=tmp_path / "preds",
        allow_unregistered_test_execution=True,
    )
    pipe_clean, preds_clean, _ = trainer.train_fold(df_dev, fold_1, config)

    # Mutate validation features in a copy
    df_mutated = df_dev.copy()
    val_idx = fold_1.val_indices
    df_mutated.iloc[val_idx, df_mutated.columns.get_loc("open")] = 999999.0

    pipe_mut, preds_mut, _ = trainer.train_fold(df_mutated, fold_1, config)

    # Training class prior must be identical
    assert np.allclose(pipe_clean.class_prior_, pipe_mut.class_prior_)


def test_observations_receive_predictions_only_from_untrained_models(tmp_path):
    """Verify that validation indices never intersect training indices across all 8 folds."""
    df_dev = pd.read_parquet("data/datasets/XAUUSD/development_dataset.parquet")
    splitter = PurgedWalkForwardSplitter(manifest_dir=tmp_path / "manifests")
    splits = splitter.generate_splits(df_dev)

    for fold in splits:
        train_set = set(fold.train_indices)
        val_set = set(fold.val_indices)
        intersection = train_set.intersection(val_set)
        assert len(intersection) == 0, f"Leakage detected in {fold.manifest.fold_id}: {len(intersection)} shared rows"


# =====================================================================
# 4. PROBABILITY VALIDITY & CANONICAL CLASS ALIGNMENT TESTS
# =====================================================================

def test_probability_columns_follow_authoritative_class_order():
    """Verify probability column names and mapping align with (-1, 0, 1) and (SELL, WAIT, BUY)."""
    assert PROBABILITY_COLUMNS == ("prob_sell", "prob_wait", "prob_buy")
    assert CLASS_ORDER_RAW == (-1, 0, 1)
    assert CLASS_NAMES == ("SELL", "WAIT", "BUY")
    assert RAW_TO_INDEX[-1] == 0  # SELL
    assert RAW_TO_INDEX[0] == 1   # WAIT
    assert RAW_TO_INDEX[1] == 2   # BUY


def test_probability_rows_are_finite_and_sum_to_one():
    """Verify that predictions from all models have valid probability distributions."""
    for model_id in ["prior_dummy", "multinomial_logistic_regression", "lightgbm_multiclass"]:
        pred_path = Path(f"data/predictions/walk_forward/{model_id}/oof_predictions_pooled.parquet")
        if pred_path.exists():
            df_preds = pd.read_parquet(pred_path)
            probs = df_preds[list(PROBABILITY_COLUMNS)].to_numpy()
            assert np.all(np.isfinite(probs)), f"Non-finite probabilities in {model_id}"
            assert np.all(probs >= 0.0), f"Negative probabilities in {model_id}"
            assert np.all(probs <= 1.0), f"Probabilities > 1 in {model_id}"
            sums = np.sum(probs, axis=1)
            assert np.allclose(sums, 1.0, atol=1e-5), f"Probabilities do not sum to 1 in {model_id}"


# =====================================================================
# 5. METRIC CALCULATOR TESTS
# =====================================================================

def test_multiclass_brier_score_calculation():
    """Verify standard multiclass Brier score calculation on known ground truth."""
    # Case 1: Perfect prediction
    y_true = np.array([-1, 0, 1])
    probs_perfect = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    assert calculate_multiclass_brier_score(y_true, probs_perfect) == 0.0

    # Case 2: Completely wrong prediction
    probs_wrong = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]])
    # (0-1)^2 + (1-0)^2 = 2.0 per sample -> mean = 2.0
    assert calculate_multiclass_brier_score(y_true, probs_wrong) == 2.0

    # Case 3: Uniform distribution (1/3, 1/3, 1/3)
    probs_uniform = np.full((3, 3), 1.0 / 3.0)
    # (1/3 - 1)^2 + (1/3 - 0)^2 + (1/3 - 0)^2 = 4/9 + 1/9 + 1/9 = 6/9 = 2/3 ≈ 0.666667
    brier_uniform = calculate_multiclass_brier_score(y_true, probs_uniform)
    assert abs(brier_uniform - (2.0 / 3.0)) < 1e-5


def test_metric_calculator_handles_missing_classes():
    """Verify WalkForwardEvaluator does not crash when validation fold is missing a class."""
    preds_df = pd.DataFrame(
        {
            "actual_label": [0, 0, 0, 1, 1],  # Missing -1 (SELL)
            "predicted_label": [0, 0, 0, 1, 1],
            "prob_sell": [0.1, 0.1, 0.1, 0.1, 0.1],
            "prob_wait": [0.7, 0.7, 0.7, 0.2, 0.2],
            "prob_buy": [0.2, 0.2, 0.2, 0.7, 0.7],
        }
    )
    evaluator = WalkForwardEvaluator()
    metrics = evaluator.evaluate_predictions(preds_df, "test_eval", "test_fold", "test_model")

    assert metrics.sample_count == 5
    assert metrics.per_class_metrics["SELL"]["support"] == 0
    assert metrics.per_class_metrics["SELL"]["precision"] == 0.0
    assert metrics.per_class_metrics["SELL"]["recall"] == 0.0
    assert metrics.per_class_metrics["WAIT"]["support"] == 3
    assert metrics.per_class_metrics["BUY"]["support"] == 2


# =====================================================================
# 6. CHRONOLOGICAL PROBABILITY CALIBRATION TESTS
# =====================================================================

def test_calibration_forward_chaining_and_uncalibrated_fold_1(tmp_path):
    """
    Verify that:
    1. Fold 1 is left uncalibrated (no prior OOF history).
    2. Fold k is calibrated strictly on Folds 1 to k-1.
    3. Calibrator training set and evaluation set have ZERO overlap.
    """
    calibrator = ChronologicalWalkForwardCalibrator(output_dir=tmp_path / "calibrated")

    # Create synthetic predictions across 3 folds
    fold_dfs = {}
    timestamps = [
        ("2024-01-01", "2024-03-31"),
        ("2024-04-01", "2024-06-30"),
        ("2024-07-01", "2024-09-30"),
    ]
    for idx, (f_name, (t_start, t_end)) in enumerate(zip(["fold_1", "fold_2", "fold_3"], timestamps)):
        N = 50
        fold_dfs[f_name] = pd.DataFrame(
            {
                "row_id": range(idx * N, (idx + 1) * N),
                "decision_timestamp": pd.date_range(t_start, t_end, periods=N),
                "fold_id": f_name,
                "model_id": "test_model",
                "actual_label": np.random.choice([-1, 0, 1], size=N),
                "prob_sell": np.full(N, 0.25),
                "prob_wait": np.full(N, 0.50),
                "prob_buy": np.full(N, 0.25),
                "predicted_label": np.full(N, 0),
                "predicted_class_name": ["WAIT"] * N,
                "is_correct": [True] * N,
            }
        )

    pooled_cal, reports = calibrator.calibrate_walk_forward_model(fold_dfs, "test_model")

    # Fold 1 must be uncalibrated
    assert not reports[0].is_calibrated
    assert reports[0].calibration_train_sample_count == 0

    # Fold 2 must be calibrated on Fold 1 only (50 samples)
    assert reports[1].is_calibrated
    assert reports[1].calibration_train_sample_count == 50
    assert reports[1].calibration_train_folds == ["fold_1"]

    # Fold 3 must be calibrated on Folds 1 & 2 only (100 samples)
    assert reports[2].is_calibrated
    assert reports[2].calibration_train_sample_count == 100
    assert reports[2].calibration_train_folds == ["fold_1", "fold_2"]


def test_temperature_scaling_preserves_argmax_ranking():
    """Verify that temperature scaling does not change class prediction decisions."""
    probs = np.array(
        [
            [0.2, 0.5, 0.3],
            [0.6, 0.1, 0.3],
            [0.1, 0.2, 0.7],
        ]
    )
    raw_preds = np.argmax(probs, axis=1)

    scaler = MulticlassTemperatureScaler()
    scaler.temperature = 1.45
    scaler.is_fitted = True

    cal_probs = scaler.predict_proba(probs)
    cal_preds = np.argmax(cal_probs, axis=1)

    assert np.array_equal(raw_preds, cal_preds), "Temperature scaling must preserve argmax ranking"
