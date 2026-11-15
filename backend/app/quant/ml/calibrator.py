"""
Institutional Chronologically Safe Probability Calibration Engine for XAU/USD Gold.

Enforces strict out-of-sample, forward-chaining calibration protocols:
1. Strict Temporal Isolation:
   Calibrator for Fold k is fitted exclusively on eligible out-of-fold validation predictions
   from earlier folds (Folds 1 to k-1). It is NEVER fitted on Fold k data.
2. Uncalibrated Boundary Handling:
   Fold 1 (2024Q1) has no prior validation history and is left uncalibrated with documented reasoning.
3. Multiclass Temperature Scaling:
   Learns a single scalar temperature T > 0 minimizing negative log-likelihood on prior OOF predictions:
   p_ic(T) = exp(z_ic / T) / sum_j exp(z_ij / T)
   Preserves argmax class ranking while adjusting probability calibration.
4. Comprehensive Diagnostic Comparison:
   Compares raw vs. calibrated log loss, multiclass Brier score, and Expected Calibration Error (ECE).
"""

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar

from backend.app.quant.ml.evaluator import calculate_multiclass_brier_score
from backend.app.quant.ml.schemas import (
    CLASS_NAMES,
    CLASS_ORDER_RAW,
    PROBABILITY_COLUMNS,
    RAW_TO_CLASS_NAME,
    RAW_TO_INDEX,
)

logger = logging.getLogger(__name__)

DEFAULT_CALIBRATION_DIR = Path("data/predictions/walk_forward/calibrated")


@dataclass
class FoldCalibrationReport:
    """Detailed audit of a fold's chronological calibration."""
    fold_id: str
    model_id: str
    is_calibrated: bool
    uncalibrated_reason: Optional[str]
    calibrator_type: str
    calibration_train_sample_count: int
    calibration_train_folds: List[str]
    calibration_train_start_utc: Optional[str]
    calibration_train_end_utc: Optional[str]
    evaluation_sample_count: int
    optimal_temperature: Optional[float]
    raw_log_loss: float
    calibrated_log_loss: Optional[float]
    log_loss_delta: Optional[float]
    raw_brier_score: float
    calibrated_brier_score: Optional[float]
    brier_score_delta: Optional[float]
    raw_ece: float
    calibrated_ece: Optional[float]
    ece_delta: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def calculate_expected_calibration_error(
    y_true_raw: np.ndarray,
    probs: np.ndarray,
    n_bins: int = 10,
) -> float:
    """
    Calculate Expected Calibration Error (ECE) for multi-class predictions.

    ECE = sum_{m=1}^M (|B_m| / N) * |acc(B_m) - conf(B_m)|
    """
    N = len(y_true_raw)
    if N == 0:
        return 0.0

    confidences = np.max(probs, axis=1)
    pred_indices = np.argmax(probs, axis=1)
    true_indices = np.array([RAW_TO_INDEX[int(v)] for v in y_true_raw])
    accuracies = (pred_indices == true_indices).astype(float)

    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0

    for m in range(n_bins):
        bin_lower = bins[m]
        bin_upper = bins[m + 1]
        mask = (confidences > bin_lower) & (confidences <= bin_upper) if m > 0 else (confidences >= bin_lower) & (confidences <= bin_upper)
        bin_count = np.sum(mask)

        if bin_count > 0:
            bin_acc = np.mean(accuracies[mask])
            bin_conf = np.mean(confidences[mask])
            ece += (bin_count / N) * abs(bin_acc - bin_conf)

    return round(float(ece), 6)


class MulticlassTemperatureScaler:
    """
    Multiclass Temperature Scaling Calibrator.
    Learns scalar T > 0 on earlier out-of-fold predictions to optimize cross-entropy.
    """

    def __init__(self, eps: float = 1e-15):
        self.eps = eps
        self.temperature: float = 1.0
        self.is_fitted: bool = False

    def _probs_to_logits(self, probs: np.ndarray) -> np.ndarray:
        clipped = np.clip(probs, self.eps, 1.0 - self.eps)
        log_probs = np.log(clipped)
        # Center logits for numerical stability: z_i - mean(z_i)
        return log_probs - np.mean(log_probs, axis=1, keepdims=True)

    def _logits_to_probs(self, logits: np.ndarray, T: float) -> np.ndarray:
        scaled = logits / max(T, 1e-4)
        scaled_max = np.max(scaled, axis=1, keepdims=True)
        exp_scaled = np.exp(scaled - scaled_max)
        return exp_scaled / np.sum(exp_scaled, axis=1, keepdims=True)

    def fit(self, probs_train: np.ndarray, y_train_raw: np.ndarray) -> "MulticlassTemperatureScaler":
        logits = self._probs_to_logits(probs_train)
        N = len(y_train_raw)

        # One-hot encoding of targets
        y_one_hot = np.zeros_like(probs_train, dtype=np.float64)
        for i, val in enumerate(y_train_raw):
            y_one_hot[i, RAW_TO_INDEX[int(val)]] = 1.0

        def nll_objective(T_val: float) -> float:
            scaled_p = self._logits_to_probs(logits, T_val)
            clipped_p = np.clip(scaled_p, self.eps, 1.0 - self.eps)
            loss = -np.mean(np.sum(y_one_hot * np.log(clipped_p), axis=1))
            return float(loss)

        res = minimize_scalar(nll_objective, bounds=(0.05, 10.0), method="bounded")
        self.temperature = round(float(res.x), 4)
        self.is_fitted = True
        return self

    def predict_proba(self, probs: np.ndarray) -> np.ndarray:
        if not self.is_fitted:
            raise RuntimeError("Calibrator must be fitted before predict_proba.")
        logits = self._probs_to_logits(probs)
        return self._logits_to_probs(logits, self.temperature)


class ChronologicalWalkForwardCalibrator:
    """
    Orchestrates strictly forward-chaining probability calibration across walk-forward folds.
    """

    def __init__(self, output_dir: Optional[Path] = None):
        self.output_dir = Path(output_dir or DEFAULT_CALIBRATION_DIR)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def calibrate_walk_forward_model(
        self,
        predictions_by_fold: Dict[str, pd.DataFrame],
        model_id: str,
    ) -> Tuple[pd.DataFrame, List[FoldCalibrationReport]]:
        """
        Execute forward-chaining calibration for a model across all walk-forward folds.

        Args:
            predictions_by_fold: Dictionary mapping fold_id -> raw predictions DataFrame
            model_id: Identifier of the evaluated model

        Returns:
            Tuple[pd.DataFrame, List[FoldCalibrationReport]]: (Calibrated pooled predictions, Fold reports)
        """
        logger.info(f"Executing chronologically safe probability calibration for {model_id}...")
        fold_reports: List[FoldCalibrationReport] = []
        calibrated_dfs: List[pd.DataFrame] = []

        fold_keys = list(predictions_by_fold.keys())

        for idx, current_fold_id in enumerate(fold_keys):
            current_df = predictions_by_fold[current_fold_id].copy()
            N_curr = len(current_df)
            y_curr = current_df["actual_label"].to_numpy().astype(int)
            raw_probs_curr = current_df[list(PROBABILITY_COLUMNS)].to_numpy(dtype=np.float64)

            # Raw metrics on current fold
            y_one_hot_curr = np.zeros_like(raw_probs_curr)
            for i, val in enumerate(y_curr):
                y_one_hot_curr[i, RAW_TO_INDEX[int(val)]] = 1.0

            raw_loss = float(
                -np.mean(np.sum(y_one_hot_curr * np.log(np.clip(raw_probs_curr, 1e-15, 1.0 - 1e-15)), axis=1))
            )
            raw_brier = calculate_multiclass_brier_score(y_curr, raw_probs_curr)
            raw_ece = calculate_expected_calibration_error(y_curr, raw_probs_curr)

            # Rule 6 check: If fold has no earlier out-of-fold data, leave uncalibrated
            if idx == 0:
                report = FoldCalibrationReport(
                    fold_id=current_fold_id,
                    model_id=model_id,
                    is_calibrated=False,
                    uncalibrated_reason="First walk-forward fold: Zero prior out-of-fold validation periods exist.",
                    calibrator_type="none",
                    calibration_train_sample_count=0,
                    calibration_train_folds=[],
                    calibration_train_start_utc=None,
                    calibration_train_end_utc=None,
                    evaluation_sample_count=N_curr,
                    optimal_temperature=None,
                    raw_log_loss=round(raw_loss, 6),
                    calibrated_log_loss=None,
                    log_loss_delta=None,
                    raw_brier_score=round(raw_brier, 6),
                    calibrated_brier_score=None,
                    brier_score_delta=None,
                    raw_ece=round(raw_ece, 6),
                    calibrated_ece=None,
                    ece_delta=None,
                )
                fold_reports.append(report)

                # Set calibrated probabilities equal to raw probabilities for Fold 1
                current_df["cal_prob_sell"] = current_df["prob_sell"]
                current_df["cal_prob_wait"] = current_df["prob_wait"]
                current_df["cal_prob_buy"] = current_df["prob_buy"]
                current_df["is_calibrated"] = False
                calibrated_dfs.append(current_df)
                continue

            # Prior out-of-fold predictions available: Folds 0 to idx - 1
            prior_folds = fold_keys[:idx]
            prior_dfs = [predictions_by_fold[f] for f in prior_folds]
            cal_train_df = pd.concat(prior_dfs, ignore_index=True)

            N_cal = len(cal_train_df)
            y_cal_train = cal_train_df["actual_label"].to_numpy().astype(int)
            probs_cal_train = cal_train_df[list(PROBABILITY_COLUMNS)].to_numpy(dtype=np.float64)

            # Fit Temperature Scaler strictly on prior OOF predictions
            scaler = MulticlassTemperatureScaler()
            scaler.fit(probs_cal_train, y_cal_train)
            opt_T = scaler.temperature

            # Apply calibrator to current validation fold
            cal_probs_curr = scaler.predict_proba(raw_probs_curr)

            # Compute calibrated metrics on current fold
            cal_loss = float(
                -np.mean(np.sum(y_one_hot_curr * np.log(np.clip(cal_probs_curr, 1e-15, 1.0 - 1e-15)), axis=1))
            )
            cal_brier = calculate_multiclass_brier_score(y_curr, cal_probs_curr)
            cal_ece = calculate_expected_calibration_error(y_curr, cal_probs_curr)

            report = FoldCalibrationReport(
                fold_id=current_fold_id,
                model_id=model_id,
                is_calibrated=True,
                uncalibrated_reason=None,
                calibrator_type="multiclass_temperature_scaling",
                calibration_train_sample_count=N_cal,
                calibration_train_folds=prior_folds,
                calibration_train_start_utc=str(cal_train_df["decision_timestamp"].min()),
                calibration_train_end_utc=str(cal_train_df["decision_timestamp"].max()),
                evaluation_sample_count=N_curr,
                optimal_temperature=opt_T,
                raw_log_loss=round(raw_loss, 6),
                calibrated_log_loss=round(cal_loss, 6),
                log_loss_delta=round(cal_loss - raw_loss, 6),
                raw_brier_score=round(raw_brier, 6),
                calibrated_brier_score=round(cal_brier, 6),
                brier_score_delta=round(cal_brier - raw_brier, 6),
                raw_ece=round(raw_ece, 6),
                calibrated_ece=round(cal_ece, 6),
                ece_delta=round(cal_ece - raw_ece, 6),
            )
            fold_reports.append(report)

            # Record calibrated probabilities
            current_df["cal_prob_sell"] = cal_probs_curr[:, 0]
            current_df["cal_prob_wait"] = cal_probs_curr[:, 1]
            current_df["cal_prob_buy"] = cal_probs_curr[:, 2]
            current_df["is_calibrated"] = True
            calibrated_dfs.append(current_df)

        # Concatenate pooled calibrated predictions
        pooled_cal_df = pd.concat(calibrated_dfs, ignore_index=True)

        # Save artifacts
        model_out_dir = self.output_dir / model_id
        model_out_dir.mkdir(parents=True, exist_ok=True)

        cal_pooled_path = model_out_dir / "oof_predictions_calibrated_pooled.parquet"
        pooled_cal_df.to_parquet(cal_pooled_path, index=False)

        manifest = {
            "model_id": model_id,
            "calibrator_type": "multiclass_temperature_scaling",
            "total_folds": len(fold_keys),
            "calibrated_folds_count": len([r for r in fold_reports if r.is_calibrated]),
            "uncalibrated_folds_count": len([r for r in fold_reports if not r.is_calibrated]),
            "fold_reports": [r.to_dict() for r in fold_reports],
            "calibrated_pooled_path": str(cal_pooled_path),
        }
        manifest_path = model_out_dir / "calibration_manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        return pooled_cal_df, fold_reports
