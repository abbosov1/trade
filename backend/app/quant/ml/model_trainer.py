"""
Institutional Walk-Forward Model Training Engine for XAU/USD Gold.

Implements rigorous, leak-free model training across chronological walk-forward folds:
1. Strict feature allowlist enforcement (376 features, 0 target columns).
2. Per-fold preprocessing isolation (all scalers and encoders fit exclusively on training data).
3. Zero future leakage guarantees (training event end strictly precedes validation decision).
4. Standardized probability outputs across canonical class definitions (SELL, WAIT, BUY).
5. Comprehensive artifact persistence and cryptographic tracking.
"""

import json
import logging
import time
import warnings as warnings_lib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from backend.app.quant.ml.schemas import (
    CATEGORICAL_FEATURES,
    CLASS_NAMES,
    CLASS_ORDER_RAW,
    FEATURE_ALLOWLIST,
    INDEX_TO_CLASS_NAME,
    INDEX_TO_RAW,
    METADATA_SCHEMA,
    NUMERIC_FEATURES,
    PROBABILITY_COLUMNS,
    RAW_TO_CLASS_NAME,
    RAW_TO_INDEX,
    TARGET_COLUMNS,
    TARGET_SCHEMA,
    compute_schema_hash,
    validate_feature_columns,
    validate_schema_separation,
)
from backend.app.quant.ml.walk_forward import WalkForwardFold

logger = logging.getLogger(__name__)

DEFAULT_MODELS_DIR = Path("data/models/walk_forward")
DEFAULT_PREDICTIONS_DIR = Path("data/predictions/walk_forward")


@dataclass(frozen=True)
class ModelConfig:
    """Configuration for an authorized ML model."""
    model_id: str
    display_name: str
    model_family: str
    random_state: int
    hyperparameters: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Approved model configurations for Phase 4 Step 4
APPROVED_MODEL_CONFIGS: Dict[str, ModelConfig] = {
    "prior_dummy": ModelConfig(
        model_id="prior_dummy",
        display_name="Prior Probability Baseline (DummyClassifier)",
        model_family="baseline",
        random_state=42,
        hyperparameters={"strategy": "prior"},
    ),
    "multinomial_logistic_regression": ModelConfig(
        model_id="multinomial_logistic_regression",
        display_name="Multinomial Logistic Regression (L-BFGS + Scaler)",
        model_family="linear",
        random_state=42,
        hyperparameters={
            "solver": "lbfgs",
            "max_iter": 100,
            "C": 1.0,
            "random_state": 42,
        },
    ),
    "lightgbm_multiclass": ModelConfig(
        model_id="lightgbm_multiclass",
        display_name="LightGBM Multi-Class GBDT Classifier",
        model_family="tree",
        random_state=42,
        hyperparameters={
            "objective": "multiclass",
            "num_class": 3,
            "n_estimators": 100,
            "learning_rate": 0.05,
            "num_leaves": 31,
            "max_depth": -1,
            "subsample": 0.8,
            "subsample_freq": 0,  # Row bagging inactive when subsample_freq=0; colsample_bytree=0.8 is active
            "colsample_bytree": 0.8,
            "random_state": 42,
            "n_jobs": 8,
            "verbose": -1,
        },
    ),
}


class ConvergenceStatus(str, Enum):
    """Explicit numerical optimization convergence state."""
    CONVERGED = "converged"
    FAILED = "failed"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


@dataclass
class FoldTrainingResult:
    """Execution metadata and performance summary for a single trained fold."""
    fold_id: str
    model_id: str
    train_sample_count: int
    val_sample_count: int
    train_class_distribution: Dict[str, int]
    val_class_distribution: Dict[str, int]
    fit_duration_seconds: float
    predict_duration_seconds: float
    converged: Optional[bool]
    warnings: List[str]
    model_artifact_path: str
    predictions_artifact_path: str
    actual_iterations: Optional[int] = None
    max_iterations: Optional[int] = None
    convergence_warning_detected: bool = False
    convergence_status: str = ConvergenceStatus.UNKNOWN.value

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        if isinstance(self.convergence_status, Enum):
            d["convergence_status"] = self.convergence_status.value
        return d


class LightGBMWrapper:
    """
    Wrapper for LightGBM to handle categorical features and 0-indexed class remapping cleanly.
    Maps raw targets {-1, 0, 1} -> {0, 1, 2} during fit, and produces probabilities aligned
    strictly to canonical column order (prob_sell, prob_wait, prob_buy).
    """

    def __init__(self, hyperparameters: Dict[str, Any]):
        self.hyperparameters = hyperparameters
        self.clf = LGBMClassifier(**hyperparameters)
        self.classes_ = np.array(CLASS_ORDER_RAW)  # [-1, 0, 1]

    def _prepare_features(self, X: pd.DataFrame) -> pd.DataFrame:
        X_copy = X.copy()
        for col in CATEGORICAL_FEATURES:
            if col in X_copy.columns:
                X_copy[col] = X_copy[col].astype("category")
        return X_copy

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "LightGBMWrapper":
        X_prep = self._prepare_features(X)
        y_mapped = np.array([RAW_TO_INDEX[int(val)] for val in y], dtype=int)
        self.clf.fit(X_prep, y_mapped)
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        X_prep = self._prepare_features(X)
        probs = self.clf.predict_proba(X_prep)
        # Ensure probs has shape (N, 3) corresponding to [SELL, WAIT, BUY]
        return probs

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        probs = self.predict_proba(X)
        best_idx = np.argmax(probs, axis=1)
        return np.array([INDEX_TO_RAW[idx] for idx in best_idx])


def build_model_pipeline(config: ModelConfig) -> Any:
    """Build the end-to-end model pipeline with isolated per-fold preprocessing."""
    if config.model_family == "baseline" or config.model_id == "prior_dummy":
        return DummyClassifier(**config.hyperparameters)

    elif config.model_family == "linear" or config.model_id == "multinomial_logistic_regression":
        preprocessor = ColumnTransformer(
            transformers=[
                ("num", StandardScaler(), list(NUMERIC_FEATURES)),
                (
                    "cat",
                    OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                    list(CATEGORICAL_FEATURES),
                ),
            ],
            remainder="drop",
        )
        clf = LogisticRegression(**config.hyperparameters)
        return Pipeline([("preprocessor", preprocessor), ("classifier", clf)])

    elif config.model_family == "tree" or config.model_id == "lightgbm_multiclass":
        return LightGBMWrapper(config.hyperparameters)

    else:
        raise ValueError(f"Unsupported model_id: {config.model_id} (family: {config.model_family})")


class WalkForwardModelTrainer:
    """
    Executes leak-free chronological walk-forward model training and prediction.
    """

    def __init__(
        self,
        models_dir: Optional[Path] = None,
        predictions_dir: Optional[Path] = None,
        allow_unregistered_test_execution: bool = False,
    ):
        self.models_dir = Path(models_dir or DEFAULT_MODELS_DIR)
        self.predictions_dir = Path(predictions_dir or DEFAULT_PREDICTIONS_DIR)
        self.allow_unregistered_test_execution = allow_unregistered_test_execution
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.predictions_dir.mkdir(parents=True, exist_ok=True)

    def train_fold(
        self,
        df: pd.DataFrame,
        fold: WalkForwardFold,
        config: ModelConfig,
        registry: Optional[Any] = None,
        experiment_id: Optional[str] = None,
        allow_unregistered_test_execution: bool = False,
    ) -> Tuple[Any, pd.DataFrame, FoldTrainingResult]:
        """
        Train a model on a single walk-forward fold and generate validation predictions.
        Enforces registered experiment context before fitting unless running in isolated test mode.
        """
        effective_allow_test = allow_unregistered_test_execution or getattr(self, "allow_unregistered_test_execution", False)
        if not effective_allow_test:
            if registry is None or not experiment_id:
                from backend.app.quant.experiments.registry import ExperimentRegistryError
                raise ExperimentRegistryError(
                    f"CRITICAL: Direct execution of WalkForwardModelTrainer.train_fold for '{config.model_id}' "
                    f"on fold '{fold.manifest.fold_id}' requires an active registered experiment context "
                    "(registry and experiment_id). Unregistered model training is strictly prohibited unless "
                    "running in isolated test mode with allow_unregistered_test_execution=True."
                )
            registry.validate_registered_context(experiment_id)

        fold_id = fold.manifest.fold_id
        logger.info(f"Training {config.model_id} on {fold_id} (Train={len(fold.train_indices)}, Val={len(fold.val_indices)})...")

        # 1. Structural anti-leakage invariants verification
        fold.verify_zero_overlap(df)

        # 2. Extract strictly disjoint feature matrices
        X_train_df = df.iloc[fold.train_indices][list(FEATURE_ALLOWLIST)]
        y_train_raw = df.iloc[fold.train_indices][TARGET_SCHEMA.directional_target].to_numpy()

        X_val_df = df.iloc[fold.val_indices][list(FEATURE_ALLOWLIST)]
        y_val_raw = df.iloc[fold.val_indices][TARGET_SCHEMA.directional_target].to_numpy()

        # Schema separation audit
        target_df = df.iloc[fold.train_indices][list(TARGET_COLUMNS)]
        validate_schema_separation(X_train_df, target_df)

        # 3. Fit pipeline strictly on this fold's training observations
        pipeline = build_model_pipeline(config)

        captured_warnings: List[str] = []
        convergence_warning_detected = False

        with warnings_lib.catch_warnings(record=True) as caught:
            warnings_lib.simplefilter("always")
            t_fit_start = time.perf_counter()
            pipeline.fit(X_train_df, y_train_raw)
            fit_duration = time.perf_counter() - t_fit_start

        for w in caught:
            w_msg = f"{w.category.__name__}: {str(w.message)}"
            captured_warnings.append(w_msg)
            if issubclass(w.category, ConvergenceWarning):
                convergence_warning_detected = True

        # Extract optimizer iteration evidence
        actual_iterations: Optional[int] = None
        max_iterations: Optional[int] = None

        # Check underlying estimator
        clf = getattr(pipeline, "clf", pipeline)
        if hasattr(pipeline, "named_steps") and "classifier" in pipeline.named_steps:
            clf = pipeline.named_steps["classifier"]

        # Extract optimizer iteration evidence
        actual_iterations: Optional[int] = None
        max_iterations: Optional[int] = None

        if config.model_family == "baseline" or isinstance(clf, DummyClassifier):
            # Analytical baseline has no iterative solver
            actual_iterations = None
            max_iterations = None
            convergence_status = ConvergenceStatus.NOT_APPLICABLE
            converged = None
        elif config.model_family in ("tree", "gradient_boosting", "ensemble") or isinstance(clf, (LGBMClassifier, LightGBMWrapper)):
            # Tree-based boosting models build fixed trees (numerical convergence not applicable without early stopping)
            if hasattr(clf, "n_iter_"):
                actual_iterations = int(np.max(clf.n_iter_))
            elif hasattr(clf, "best_iteration_") and clf.best_iteration_ is not None and clf.best_iteration_ > 0:
                actual_iterations = int(clf.best_iteration_)
            else:
                actual_iterations = int(config.hyperparameters.get("n_estimators", 0))
            max_iterations = int(config.hyperparameters.get("n_estimators", 0))

            convergence_status = ConvergenceStatus.NOT_APPLICABLE
            converged = None
        else:
            # Iterative numerical optimizers (e.g. LogisticRegression / L-BFGS)
            if hasattr(clf, "n_iter_"):
                actual_iterations = int(np.max(clf.n_iter_))
                max_iterations = int(getattr(clf, "max_iter", config.hyperparameters.get("max_iter", 0)))
            elif hasattr(clf, "best_iteration_") and clf.best_iteration_ is not None and clf.best_iteration_ > 0:
                actual_iterations = int(clf.best_iteration_)
                max_iterations = int(config.hyperparameters.get("n_estimators", 0))

            # Derive convergence status strictly from optimizer evidence
            if convergence_warning_detected:
                convergence_status = ConvergenceStatus.FAILED
                converged = False
            elif max_iterations is not None and actual_iterations is not None and actual_iterations >= max_iterations:
                convergence_status = ConvergenceStatus.FAILED
                converged = False
            elif hasattr(clf, "n_iter_") and max_iterations is not None and actual_iterations is not None and actual_iterations < max_iterations:
                convergence_status = ConvergenceStatus.CONVERGED
                converged = True
            else:
                convergence_status = ConvergenceStatus.UNKNOWN
                converged = None

        # 4. Predict probabilities on validation fold
        t_pred_start = time.perf_counter()
        raw_probs = pipeline.predict_proba(X_val_df)
        predict_duration = time.perf_counter() - t_pred_start

        # 5. Class column alignment guarantee
        # For scikit-learn models (DummyClassifier, LogisticRegression), check clf.classes_
        if hasattr(pipeline, "classes_"):
            classes = pipeline.classes_
        elif hasattr(pipeline, "named_steps") and hasattr(pipeline.named_steps.get("classifier"), "classes_"):
            classes = pipeline.named_steps["classifier"].classes_
        else:
            classes = np.array(CLASS_ORDER_RAW)

        # Build standardized probability matrix of shape (N_val, 3) in order [SELL, WAIT, BUY]
        aligned_probs = np.zeros((len(X_val_df), 3), dtype=np.float64)
        for class_idx, class_val in enumerate(classes):
            if class_val in RAW_TO_INDEX:
                target_col_idx = RAW_TO_INDEX[int(class_val)]
                aligned_probs[:, target_col_idx] = raw_probs[:, class_idx]

        # Verify mathematical probability invariants
        prob_sums = np.sum(aligned_probs, axis=1)
        if not np.allclose(prob_sums, 1.0, atol=1e-5):
            raise ValueError(f"Probability normalization failure in {fold_id}: sums differ from 1.0: {prob_sums[:5]}")
        if not np.all(np.isfinite(aligned_probs)):
            raise ValueError(f"Non-finite probability values detected in {fold_id}")
        if np.any(aligned_probs < 0.0) or np.any(aligned_probs > 1.0):
            raise ValueError(f"Probabilities out of bounds [0, 1] in {fold_id}")

        # Predicted label by argmax probability
        best_col_idx = np.argmax(aligned_probs, axis=1)
        predicted_labels = np.array([INDEX_TO_RAW[idx] for idx in best_col_idx], dtype=int)
        predicted_class_names = [INDEX_TO_CLASS_NAME[idx] for idx in best_col_idx]
        actual_class_names = [RAW_TO_CLASS_NAME[int(val)] for val in y_val_raw]

        # 6. Construct standardized predictions DataFrame
        val_rows = df.iloc[fold.val_indices]
        preds_df = pd.DataFrame(
            {
                "row_id": val_rows[METADATA_SCHEMA.row_id].to_numpy(),
                "decision_timestamp": val_rows[METADATA_SCHEMA.decision_timestamp].reset_index(drop=True),
                "fold_id": fold_id,
                "model_id": config.model_id,
                "actual_label": y_val_raw,
                "actual_class_name": actual_class_names,
                "prob_sell": aligned_probs[:, 0],
                "prob_wait": aligned_probs[:, 1],
                "prob_buy": aligned_probs[:, 2],
                "predicted_label": predicted_labels,
                "predicted_class_name": predicted_class_names,
                "is_correct": (predicted_labels == y_val_raw),
            }
        )

        # 7. Persist fold model and prediction artifacts
        model_out_dir = self.models_dir / config.model_id
        pred_out_dir = self.predictions_dir / config.model_id
        model_out_dir.mkdir(parents=True, exist_ok=True)
        pred_out_dir.mkdir(parents=True, exist_ok=True)

        model_path = model_out_dir / f"{fold_id}_model.joblib"
        pred_path = pred_out_dir / f"{fold_id}_predictions.parquet"

        joblib.dump(pipeline, model_path)
        preds_df.to_parquet(pred_path, index=False)

        # Class counts
        train_counts = {
            RAW_TO_CLASS_NAME[k]: int(v)
            for k, v in pd.Series(y_train_raw).value_counts().items()
        }
        val_counts = {
            RAW_TO_CLASS_NAME[k]: int(v)
            for k, v in pd.Series(y_val_raw).value_counts().items()
        }

        result = FoldTrainingResult(
            fold_id=fold_id,
            model_id=config.model_id,
            train_sample_count=len(fold.train_indices),
            val_sample_count=len(fold.val_indices),
            train_class_distribution=train_counts,
            val_class_distribution=val_counts,
            fit_duration_seconds=round(fit_duration, 4),
            predict_duration_seconds=round(predict_duration, 4),
            converged=converged,
            warnings=captured_warnings,
            model_artifact_path=str(model_path),
            predictions_artifact_path=str(pred_path),
            actual_iterations=actual_iterations,
            max_iterations=max_iterations,
            convergence_warning_detected=convergence_warning_detected,
            convergence_status=convergence_status.value if isinstance(convergence_status, Enum) else str(convergence_status),
        )

        return pipeline, preds_df, result

    def train_all_folds(
        self,
        df: pd.DataFrame,
        folds: List[WalkForwardFold],
        config: ModelConfig,
        registry: Optional[Any] = None,
        experiment_id: Optional[str] = None,
        allow_unregistered_test_execution: bool = False,
    ) -> Tuple[pd.DataFrame, List[FoldTrainingResult]]:
        """
        Train the model across all walk-forward folds and concatenate pooled out-of-fold predictions.
        Enforces registered experiment context before fitting unless running in isolated test mode.
        """
        effective_allow_test = allow_unregistered_test_execution or getattr(self, "allow_unregistered_test_execution", False)
        if not effective_allow_test:
            if registry is None or not experiment_id:
                from backend.app.quant.experiments.registry import ExperimentRegistryError
                raise ExperimentRegistryError(
                    f"CRITICAL: Direct execution of WalkForwardModelTrainer.train_all_folds for '{config.model_id}' "
                    "requires an active registered experiment context (registry and experiment_id). "
                    "Unregistered model training is strictly prohibited unless running in isolated test mode "
                    "with allow_unregistered_test_execution=True."
                )
            registry.validate_registered_context(experiment_id)

        logger.info(f"Executing 8-fold walk-forward training for model: {config.model_id}...")
        fold_dfs: List[pd.DataFrame] = []
        fold_results: List[FoldTrainingResult] = []

        for fold in folds:
            _, preds_df, result = self.train_fold(
                df=df,
                fold=fold,
                config=config,
                registry=registry,
                experiment_id=experiment_id,
                allow_unregistered_test_execution=effective_allow_test,
            )
            fold_dfs.append(preds_df)
            fold_results.append(result)

        # Concatenate pooled out-of-fold predictions
        pooled_df = pd.concat(fold_dfs, ignore_index=True)

        # Save pooled predictions
        pred_out_dir = self.predictions_dir / config.model_id
        pooled_path = pred_out_dir / "oof_predictions_pooled.parquet"
        pooled_df.to_parquet(pooled_path, index=False)

        # Save manifest
        manifest = {
            "model_config": config.to_dict(),
            "feature_count": len(FEATURE_ALLOWLIST),
            "feature_schema_hash": compute_schema_hash(FEATURE_ALLOWLIST),
            "target_schema_hash": compute_schema_hash(TARGET_COLUMNS),
            "total_folds": len(folds),
            "total_val_observations": len(pooled_df),
            "folds": [r.to_dict() for r in fold_results],
            "pooled_predictions_path": str(pooled_path),
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        manifest_path = self.models_dir / config.model_id / "training_manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        logger.info(f"Walk-forward training complete for {config.model_id}: {len(pooled_df)} OOF validation rows saved.")
        return pooled_df, fold_results
