"""
Institutional Orchestrator for Phase 4 Step 4:
Model Training, Walk-Forward Out-of-Fold Evaluation & Chronological Probability Calibration.
"""

import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from backend.app.quant.ml.calibrator import ChronologicalWalkForwardCalibrator
from backend.app.quant.ml.evaluator import WalkForwardEvaluator
from backend.app.quant.ml.model_trainer import (
    APPROVED_MODEL_CONFIGS,
    DEFAULT_MODELS_DIR,
    DEFAULT_PREDICTIONS_DIR,
    WalkForwardModelTrainer,
)
from backend.app.quant.ml.schemas import (
    CLASS_NAMES,
    FEATURE_ALLOWLIST,
    PROBABILITY_COLUMNS,
    TARGET_COLUMNS,
    compute_schema_hash,
    validate_feature_columns,
    validate_schema_separation,
)
from backend.app.quant.ml.walk_forward import PurgedWalkForwardSplitter
from backend.app.quant.experiments.provenance import compute_file_sha256, is_prohibited_dataset_path
from backend.app.quant.experiments.registry import ExperimentRegistry, ExperimentRegistryError

class SecurityBoundaryViolationError(RuntimeError):
    """Raised when an attempt is made to execute pipeline using prohibited datasets."""
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("quant.run_step4")

DEFAULT_DEV_DATASET_PATH = Path("data/datasets/XAUUSD/development_dataset.parquet")
DEFAULT_REPORTS_DIR = Path("reports/models")


def run_full_step4_pipeline(
    dataset_path: Optional[Path] = None,
    reports_dir: Path = DEFAULT_REPORTS_DIR,
    registry: Optional[ExperimentRegistry] = None,
    allow_unregistered_test_execution: bool = False,
    dataset_manifest_hash: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute complete Phase 4 Step 4 workflow across all approved models.
    Enforces experiment registry recording and blocks prohibited datasets.
    """
    if dataset_path is None or is_prohibited_dataset_path(dataset_path):
        raise SecurityBoundaryViolationError(
            f"CRITICAL SECURITY VIOLATION: Execution with dataset '{dataset_path}' is strictly blocked under "
            "incident classification ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED. "
            "Model training requires a verified, uncompromised research dataset."
        )

    if registry is None and not allow_unregistered_test_execution:
        raise ExperimentRegistryError(
            "CRITICAL: Production model training pipeline execution requires an active ExperimentRegistry. "
            "Unregistered execution is prohibited unless running in isolated test mode with "
            "allow_unregistered_test_execution=True."
        )

    t0_pipeline = time.time()
    reports_dir.mkdir(parents=True, exist_ok=True)

    logger.info("=" * 70)
    logger.info("STARTING PHASE 4 STEP 4: WALK-FORWARD MODEL TRAINING & EVALUATION")
    logger.info("=" * 70)

    # 1. Load Development Dataset
    logger.info(f"Loading development dataset from {dataset_path}...")
    df = pd.read_parquet(dataset_path)
    logger.info(f"Development dataset loaded: {df.shape[0]} rows, {df.shape[1]} columns.")

    # Validate Schemas and Separation
    feature_df = df[list(FEATURE_ALLOWLIST)]
    target_df = df[list(TARGET_COLUMNS)]
    validate_schema_separation(feature_df, target_df)
    logger.info("Feature allowlist and target separation verified.")

    # 2. Generate Walk-Forward Splits
    splitter = PurgedWalkForwardSplitter()
    splits = splitter.generate_splits(df)
    logger.info(f"Generated {len(splits)} walk-forward splits.")

    trainer = WalkForwardModelTrainer()
    evaluator = WalkForwardEvaluator()
    calibrator = ChronologicalWalkForwardCalibrator()

    pipeline_results: Dict[str, Any] = {
        "dataset_path": str(dataset_path),
        "total_development_rows": len(df),
        "total_folds": len(splits),
        "models": {},
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    # 3. Process Each Authorized Model
    model_ids = ["prior_dummy", "multinomial_logistic_regression", "lightgbm_multiclass"]

    for model_id in model_ids:
        t0_model = time.time()
        config = APPROVED_MODEL_CONFIGS[model_id]
        logger.info("-" * 70)
        logger.info(f"PROCESSING MODEL: {config.display_name} ({model_id})")
        logger.info("-" * 70)

        exp_id: Optional[str] = None
        if registry is not None:
            exp_id, _, _, _ = registry.record_training_start(
                model_id=model_id,
                hyperparameters=config.hyperparameters,
                random_seed=config.random_state,
                feature_schema_hash=compute_schema_hash(),
                train_date_range_utc=("2022-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"),
                eval_date_range_utc=("2024-01-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"),
                dataset_path=str(dataset_path),
                dataset_content_sha256=compute_file_sha256(dataset_path),
                dataset_manifest_hash=dataset_manifest_hash,
                calibration_config={"calibrator": "ChronologicalWalkForwardCalibrator", "methods": ["sigmoid", "isotonic"]},
            )
            # Record INPUTS_BOUND event binding exact dataset bytes and schema
            registry.record_inputs_bound(
                experiment_id=exp_id,
                data_provenance={
                    "dataset_path": str(dataset_path),
                    "dataset_content_sha256": compute_file_sha256(dataset_path),
                    "dataset_manifest_hash": dataset_manifest_hash,
                    "feature_schema_hash": compute_schema_hash(),
                    "row_count": len(df),
                },
            )

        try:
            # A. Walk-Forward Model Training
            pooled_preds_df, fold_training_results = trainer.train_all_folds(
                df=df,
                folds=splits,
                config=config,
                registry=registry,
                experiment_id=exp_id,
                allow_unregistered_test_execution=allow_unregistered_test_execution,
            )

            # B. Walk-Forward Evaluation (Per-Fold & Pooled OOF)
            eval_report = evaluator.evaluate_model_walk_forward(
                predictions_dir=DEFAULT_PREDICTIONS_DIR,
                model_id=model_id,
                output_dir=reports_dir,
            )

            # C. Chronologically Safe Probability Calibration
            preds_by_fold = {
                f.manifest.fold_id: pooled_preds_df[pooled_preds_df["fold_id"] == f.manifest.fold_id].copy()
                for f in splits
            }
            pooled_cal_df, calibration_reports = calibrator.calibrate_walk_forward_model(
                predictions_by_fold=preds_by_fold,
                model_id=model_id,
            )

            # D. Evaluate Calibrated Predictions (for calibrated folds 2-8)
            cal_eval_df = pooled_cal_df[pooled_cal_df["is_calibrated"] == True].copy()
            raw_eval_subset_df = pooled_cal_df[pooled_cal_df["is_calibrated"] == True].copy()
            raw_eval_subset_df["prob_sell"] = raw_eval_subset_df["prob_sell"]
            raw_eval_subset_df["prob_wait"] = raw_eval_subset_df["prob_wait"]
            raw_eval_subset_df["prob_buy"] = raw_eval_subset_df["prob_buy"]

            # Form calibrated evaluation DataFrame with probability columns matching evaluator expectations
            cal_eval_formatted = cal_eval_df.copy()
            cal_eval_formatted["prob_sell"] = cal_eval_formatted["cal_prob_sell"]
            cal_eval_formatted["prob_wait"] = cal_eval_formatted["cal_prob_wait"]
            cal_eval_formatted["prob_buy"] = cal_eval_formatted["cal_prob_buy"]

            cal_pooled_metrics = evaluator.evaluate_predictions(
                preds_df=cal_eval_formatted,
                evaluation_id=f"{model_id}_calibrated_folds2_8",
                fold_id="calibrated_folds_2_to_8",
                model_id=model_id,
            )
            raw_subset_metrics = evaluator.evaluate_predictions(
                preds_df=raw_eval_subset_df,
                evaluation_id=f"{model_id}_raw_folds2_8",
                fold_id="raw_folds_2_to_8",
                model_id=model_id,
            )

            model_duration = time.time() - t0_model
            logger.info(
                f"Model {model_id} completed in {model_duration:.1f}s | "
                f"Pooled OOF Log Loss: {eval_report['pooled_oof_metrics']['log_loss']:.5f} | "
                f"Brier: {eval_report['pooled_oof_metrics']['brier_score']:.5f} | "
                f"Acc: {eval_report['pooled_oof_metrics']['accuracy']:.4f} | "
                f"BalAcc: {eval_report['pooled_oof_metrics']['balanced_accuracy']:.4f}"
            )

            pipeline_results["models"][model_id] = {
                "config": config.to_dict(),
                "execution_duration_seconds": round(model_duration, 2),
                "fold_training_results": [r.to_dict() for r in fold_training_results],
                "evaluation_report": eval_report,
                "calibration_reports": [c.to_dict() for c in calibration_reports],
                "calibrated_comparison_folds_2_to_8": {
                    "raw_metrics": raw_subset_metrics.to_dict(),
                    "calibrated_metrics": cal_pooled_metrics.to_dict(),
                },
            }

            if registry is not None and exp_id is not None:
                registry.record_completion(
                    experiment_id=exp_id,
                    results_payload={
                        "evaluation_report": eval_report,
                        "execution_duration_seconds": round(model_duration, 2),
                    },
                )
        except (KeyboardInterrupt, SystemExit) as e:
            if registry is not None and exp_id is not None:
                try:
                    registry.record_interrupted(experiment_id=exp_id, reason=f"{type(e).__name__}: {e}")
                except Exception:
                    pass
            raise
        except Exception as e:
            if registry is not None and exp_id is not None:
                try:
                    registry.record_failure(
                        experiment_id=exp_id,
                        error_message=str(e),
                        traceback_str=traceback.format_exc(),
                    )
                except Exception:
                    pass
            raise

    pipeline_duration = time.time() - t0_pipeline
    pipeline_results["total_pipeline_duration_seconds"] = round(pipeline_duration, 2)

    # Save consolidated summary manifest
    summary_path = reports_dir / "step4_execution_summary.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(pipeline_results, f, indent=2)

    logger.info("=" * 70)
    logger.info(f"PHASE 4 STEP 4 COMPLETED SUCCESSFULLY in {pipeline_duration:.1f}s")
    logger.info(f"Summary manifest saved to: {summary_path}")
    logger.info("=" * 70)

    return pipeline_results


if __name__ == "__main__":
    logger.error(
        "CRITICAL: Direct execution of run_step4_pipeline with default legacy datasets is blocked. "
        "A verified dataset path and active ExperimentRegistry are required."
    )
    sys.exit(1)

