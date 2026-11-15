"""
Institutional Model Evaluation Engine for XAU/USD Gold Walk-Forward Validation.

Implements rigorous, leak-free classification and probability evaluation:
1. Multiclass log loss with numerical stability guards.
2. Multiclass Brier score strictly documented as Euclidean distance on probability simplex:
   Brier = (1/N) * sum_i sum_c (p_ic - y_ic)^2
3. Accuracy, balanced accuracy, and macro F1 score.
4. Per-class precision, recall, F1, and support for SELL (-1), WAIT (0), BUY (+1).
5. Full 3x3 confusion matrix and predicted class distribution.
6. Fold-by-fold stability analysis and pooled out-of-fold aggregate evaluation.
"""

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
    log_loss,
    precision_recall_fscore_support,
)

from backend.app.quant.ml.schemas import (
    CALIBRATED_PROBABILITY_COLUMNS,
    CLASS_NAMES,
    CLASS_ORDER_RAW,
    PROBABILITY_COLUMNS,
    RAW_TO_CLASS_NAME,
    RAW_TO_INDEX,
)

logger = logging.getLogger(__name__)


@dataclass
class ClassMetrics:
    """Detailed performance metrics for an individual directional class."""
    class_name: str
    class_label: int
    support: int
    precision: float
    recall: float
    f1: float
    mean_predicted_prob: float
    predicted_count: int
    predicted_share: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReliabilityBin:
    """Statistics for an individual calibration reliability bin."""
    bin_index: int
    bin_lower: float
    bin_upper: float
    sample_count: int
    mean_predicted_prob: float
    empirical_frequency: float
    calibration_error: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ClassCalibrationDiagnostics:
    """One-vs-Rest (OvR) calibration diagnostics for a single directional class."""
    class_name: str
    class_label: int
    support: int
    base_rate: float
    binary_brier_score: float
    ovr_ece: float
    bins: List[ReliabilityBin]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "class_name": self.class_name,
            "class_label": self.class_label,
            "support": self.support,
            "base_rate": self.base_rate,
            "binary_brier_score": self.binary_brier_score,
            "ovr_ece": self.ovr_ece,
            "bins": [b.to_dict() for b in self.bins],
        }


@dataclass
class EvaluationMetrics:
    """Comprehensive evaluation metrics for a validation fold or pooled dataset."""
    evaluation_id: str
    fold_id: str
    model_id: str
    sample_count: int
    log_loss: float
    brier_score: float
    accuracy: float
    balanced_accuracy: float
    macro_f1: float
    per_class_metrics: Dict[str, Dict[str, Any]]
    confusion_matrix: List[List[int]]
    confusion_matrix_labels: List[str]
    predicted_distribution: Dict[str, int]
    mean_predicted_probabilities: Dict[str, float]
    probability_source: str = "raw"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def calculate_binary_brier_score(
    y_true_binary: np.ndarray,
    probs_binary: np.ndarray,
) -> float:
    """
    Calculate standard binary Brier score for a single class vs. rest:
    Brier = (1/N) * sum_{i=1}^N (p_i - y_i)^2

    Bounded in [0, 1]. Lower is strictly better.
    """
    N = len(y_true_binary)
    if N == 0:
        return 0.0
    brier = float(np.mean((probs_binary - y_true_binary) ** 2))
    return round(brier, 6)


def calculate_ovr_calibration_diagnostics(
    y_true_raw: np.ndarray,
    probs: np.ndarray,
    n_bins: int = 10,
) -> Dict[str, ClassCalibrationDiagnostics]:
    """
    Compute One-vs-Rest (OvR) calibration diagnostics across all canonical classes:
    SELL (-1), WAIT (0), BUY (+1).

    Uses 10 uniform probability bins:
    Bin 0: [0.0, 0.1]
    Bin m (m > 0): (m/10, (m+1)/10]
    """
    N = len(y_true_raw)
    if N == 0:
        raise ValueError("Cannot calculate calibration diagnostics on empty array.")

    bins = np.linspace(0.0, 1.0, n_bins + 1)
    diagnostics: Dict[str, ClassCalibrationDiagnostics] = {}

    for class_idx, (class_name, class_label) in enumerate(zip(CLASS_NAMES, CLASS_ORDER_RAW)):
        p_c = probs[:, class_idx]
        y_c = (y_true_raw == class_label).astype(float)
        support = int(np.sum(y_c))
        base_rate = round(float(support / N), 6)

        # Binary Brier Score for class c vs Rest
        bin_brier = calculate_binary_brier_score(y_c, p_c)

        # Bins & OvR ECE
        rel_bins: List[ReliabilityBin] = []
        ovr_ece = 0.0

        for m in range(n_bins):
            b_low = round(float(bins[m]), 4)
            b_high = round(float(bins[m + 1]), 4)
            mask = (p_c > b_low) & (p_c <= b_high) if m > 0 else (p_c >= b_low) & (p_c <= b_high)
            cnt = int(np.sum(mask))

            if cnt > 0:
                mean_p = float(np.mean(p_c[mask]))
                emp_f = float(np.mean(y_c[mask]))
                cal_err = float(abs(emp_f - mean_p))
                ovr_ece += (cnt / N) * cal_err
            else:
                mean_p = float((b_low + b_high) / 2.0)
                emp_f = 0.0
                cal_err = 0.0

            rel_bins.append(
                ReliabilityBin(
                    bin_index=m,
                    bin_lower=b_low,
                    bin_upper=b_high,
                    sample_count=cnt,
                    mean_predicted_prob=round(mean_p, 6),
                    empirical_frequency=round(emp_f, 6),
                    calibration_error=round(cal_err, 6),
                )
            )

        diagnostics[class_name] = ClassCalibrationDiagnostics(
            class_name=class_name,
            class_label=class_label,
            support=support,
            base_rate=base_rate,
            binary_brier_score=bin_brier,
            ovr_ece=round(float(ovr_ece), 6),
            bins=rel_bins,
        )

    return diagnostics


def calculate_multiclass_brier_score(
    y_true_raw: np.ndarray,
    probs: np.ndarray,
) -> float:
    """
    Calculate standard multiclass Brier score:
    Brier = (1/N) * sum_{i=1}^N sum_{c=1}^C (p_{ic} - y_{ic})^2

    Where:
    - N is the number of observations
    - C is the number of classes (C = 3: SELL, WAIT, BUY)
    - p_{ic} is the predicted probability for observation i and class c
    - y_{ic} is the one-hot indicator: 1 if observation i has actual class c, else 0

    Bounded in [0, 2]. Lower is strictly better.
    """
    N = len(y_true_raw)
    if N == 0:
        return 0.0

    # Build one-hot encoding for classes [-1, 0, 1]
    y_one_hot = np.zeros_like(probs, dtype=np.float64)
    for i, val in enumerate(y_true_raw):
        col_idx = RAW_TO_INDEX[int(val)]
        y_one_hot[i, col_idx] = 1.0

    brier = float(np.mean(np.sum((probs - y_one_hot) ** 2, axis=1)))
    return round(brier, 6)


class WalkForwardEvaluator:
    """
    Evaluates predictions across individual folds and pooled out-of-fold data.
    """

    def evaluate_predictions(
        self,
        preds_df: pd.DataFrame,
        evaluation_id: str,
        fold_id: str = "pooled_oof",
        model_id: str = "unknown",
        probability_source: str = "raw",
    ) -> EvaluationMetrics:
        """
        Compute institutional classification and probability metrics from a standardized predictions DataFrame.

        Args:
            preds_df: DataFrame containing actual_label and probability columns.
            evaluation_id: Unique identifier for this evaluation run.
            fold_id: Fold identifier or 'pooled_oof'.
            model_id: Model identifier.
            probability_source: 'raw' (uses prob_sell, prob_wait, prob_buy) or
                                'calibrated' (uses cal_prob_sell, cal_prob_wait, cal_prob_buy).
        """
        N = len(preds_df)
        if N == 0:
            raise ValueError("Cannot evaluate empty predictions DataFrame.")

        if probability_source == "raw":
            prob_cols = list(PROBABILITY_COLUMNS)
            missing = [c for c in prob_cols if c not in preds_df.columns]
            if missing:
                raise KeyError(
                    f"Raw probability evaluation requested, but missing column(s): {missing}. "
                    f"Available columns: {list(preds_df.columns)}"
                )
        elif probability_source == "calibrated":
            prob_cols = list(CALIBRATED_PROBABILITY_COLUMNS)
            missing = [c for c in prob_cols if c not in preds_df.columns]
            if missing:
                raise KeyError(
                    f"Calibrated probability evaluation requested, but missing column(s): {missing}. "
                    f"Available columns: {list(preds_df.columns)}"
                )
        else:
            raise ValueError(
                f"Unsupported probability_source: '{probability_source}'. Must be 'raw' or 'calibrated'."
            )

        y_true = preds_df["actual_label"].to_numpy().astype(int)

        # Extract probability matrix in canonical order: [prob_sell, prob_wait, prob_buy]
        probs = preds_df[prob_cols].to_numpy(dtype=np.float64)

        # Numerical bounds check
        probs = np.clip(probs, 1e-15, 1.0 - 1e-15)
        probs = probs / np.sum(probs, axis=1, keepdims=True)

        # Derive argmax prediction labels directly from evaluated probabilities
        best_col_idx = np.argmax(probs, axis=1)
        y_pred = np.array([CLASS_ORDER_RAW[idx] for idx in best_col_idx], dtype=int)

        # 1. Log Loss
        # sklearn log_loss with explicit labels=[-1, 0, 1]
        loss = float(log_loss(y_true, probs, labels=list(CLASS_ORDER_RAW)))

        # 2. Multiclass Brier Score
        brier = calculate_multiclass_brier_score(y_true, probs)

        # 3. Accuracy & Balanced Accuracy
        acc = float(accuracy_score(y_true, y_pred))
        bal_acc = float(balanced_accuracy_score(y_true, y_pred))

        # 4. Macro F1
        macro_f1 = float(f1_score(y_true, y_pred, labels=list(CLASS_ORDER_RAW), average="macro", zero_division=0))

        # 5. Per-class Precision, Recall, F1, Support
        prec, rec, f1, supp = precision_recall_fscore_support(
            y_true,
            y_pred,
            labels=list(CLASS_ORDER_RAW),
            zero_division=0,
        )

        per_class_dict = {}
        mean_probs_dict = {}
        pred_dist_dict = {}

        pred_series = pd.Series(y_pred)
        pred_counts = pred_series.value_counts().to_dict()

        for idx, raw_val in enumerate(CLASS_ORDER_RAW):
            c_name = RAW_TO_CLASS_NAME[raw_val]
            c_support = int(supp[idx])
            c_prec = float(prec[idx])
            c_rec = float(rec[idx])
            c_f1 = float(f1[idx])
            c_mean_prob = float(np.mean(probs[:, idx]))
            c_pred_cnt = int(pred_counts.get(raw_val, 0))
            c_pred_share = float(c_pred_cnt / N)

            cm_obj = ClassMetrics(
                class_name=c_name,
                class_label=raw_val,
                support=c_support,
                precision=round(c_prec, 6),
                recall=round(c_rec, 6),
                f1=round(c_f1, 6),
                mean_predicted_prob=round(c_mean_prob, 6),
                predicted_count=c_pred_cnt,
                predicted_share=round(c_pred_share, 6),
            )
            per_class_dict[c_name] = cm_obj.to_dict()
            mean_probs_dict[c_name] = round(c_mean_prob, 6)
            pred_dist_dict[c_name] = c_pred_cnt

        # 6. Confusion Matrix (rows = true [-1, 0, 1], cols = pred [-1, 0, 1])
        cm = confusion_matrix(y_true, y_pred, labels=list(CLASS_ORDER_RAW))
        cm_list = cm.tolist()

        return EvaluationMetrics(
            evaluation_id=evaluation_id,
            fold_id=fold_id,
            model_id=model_id,
            sample_count=N,
            log_loss=round(loss, 6),
            brier_score=round(brier, 6),
            accuracy=round(acc, 6),
            balanced_accuracy=round(bal_acc, 6),
            macro_f1=round(macro_f1, 6),
            per_class_metrics=per_class_dict,
            confusion_matrix=cm_list,
            confusion_matrix_labels=list(CLASS_NAMES),
            predicted_distribution=pred_dist_dict,
            mean_predicted_probabilities=mean_probs_dict,
            probability_source=probability_source,
        )

    def evaluate_model_walk_forward(
        self,
        predictions_dir: Path,
        model_id: str,
        output_dir: Optional[Path] = None,
        probability_source: str = "raw",
    ) -> Dict[str, Any]:
        """
        Evaluate all 8 individual folds and the pooled out-of-fold dataset for a given model.
        """
        if probability_source == "raw":
            model_pred_dir = predictions_dir / model_id
            pooled_file = model_pred_dir / "oof_predictions_pooled.parquet"
        elif probability_source == "calibrated":
            cal_dir = predictions_dir / "calibrated" / model_id
            if (cal_dir / "oof_predictions_calibrated_pooled.parquet").exists():
                model_pred_dir = cal_dir
                pooled_file = cal_dir / "oof_predictions_calibrated_pooled.parquet"
            else:
                model_pred_dir = predictions_dir / model_id
                pooled_file = model_pred_dir / "oof_predictions_calibrated_pooled.parquet"
        else:
            raise ValueError(f"Unsupported probability_source: '{probability_source}'. Must be 'raw' or 'calibrated'.")

        if not model_pred_dir.exists():
            raise FileNotFoundError(f"Predictions directory not found for {model_id}: {model_pred_dir}")
        if not pooled_file.exists():
            raise FileNotFoundError(f"Pooled predictions file not found: {pooled_file}")

        pooled_df = pd.read_parquet(pooled_file)
        pooled_metrics = self.evaluate_predictions(
            preds_df=pooled_df,
            evaluation_id=f"{model_id}_pooled_oof_{probability_source}",
            fold_id="pooled_oof",
            model_id=model_id,
            probability_source=probability_source,
        )

        # Evaluate individual folds
        fold_metrics: List[EvaluationMetrics] = []
        unique_folds = list(pooled_df["fold_id"].unique())
        for f_id in unique_folds:
            f_df = pooled_df[pooled_df["fold_id"] == f_id]
            f_eval = self.evaluate_predictions(
                preds_df=f_df,
                evaluation_id=f"{model_id}_{f_id}_{probability_source}",
                fold_id=f_id,
                model_id=model_id,
                probability_source=probability_source,
            )
            fold_metrics.append(f_eval)

        report = {
            "model_id": model_id,
            "probability_source": probability_source,
            "pooled_oof_metrics": pooled_metrics.to_dict(),
            "fold_metrics": [f.to_dict() for f in fold_metrics],
        }

        if output_dir:
            output_dir.mkdir(parents=True, exist_ok=True)
            report_file = output_dir / f"{model_id}_evaluation_report_{probability_source}.json"
            with open(report_file, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)

        return report

    def compute_calibration_diagnostics(
        self,
        preds_df: pd.DataFrame,
        probability_source: str = "raw",
        n_bins: int = 10,
    ) -> Dict[str, Any]:
        """
        Calculate per-class OvR reliability diagnostics from a predictions DataFrame.

        Args:
            preds_df: Standardized predictions DataFrame.
            probability_source: 'raw' or 'calibrated'.
            n_bins: Number of probability bins (default: 10).
        """
        if probability_source == "raw":
            prob_cols = list(PROBABILITY_COLUMNS)
            missing = [c for c in prob_cols if c not in preds_df.columns]
            if missing:
                raise KeyError(f"Raw probability diagnostics requested, but missing column(s): {missing}")
        elif probability_source == "calibrated":
            prob_cols = list(CALIBRATED_PROBABILITY_COLUMNS)
            missing = [c for c in prob_cols if c not in preds_df.columns]
            if missing:
                raise KeyError(f"Calibrated probability diagnostics requested, but missing column(s): {missing}")
        else:
            raise ValueError(f"Unsupported probability_source: '{probability_source}'. Must be 'raw' or 'calibrated'.")

        y_true = preds_df["actual_label"].to_numpy().astype(int)
        probs = preds_df[prob_cols].to_numpy(dtype=np.float64)
        probs = np.clip(probs, 1e-15, 1.0 - 1e-15)
        probs = probs / np.sum(probs, axis=1, keepdims=True)

        diag = calculate_ovr_calibration_diagnostics(y_true, probs, n_bins=n_bins)
        return {
            "probability_source": probability_source,
            "sample_count": len(preds_df),
            "diagnostics": {k: v.to_dict() for k, v in diag.items()},
        }
