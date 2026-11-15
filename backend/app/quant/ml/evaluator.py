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

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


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
    ) -> EvaluationMetrics:
        """
        Compute institutional classification and probability metrics from a standardized predictions DataFrame.
        """
        N = len(preds_df)
        if N == 0:
            raise ValueError("Cannot evaluate empty predictions DataFrame.")

        y_true = preds_df["actual_label"].to_numpy().astype(int)
        y_pred = preds_df["predicted_label"].to_numpy().astype(int)

        # Extract probability matrix in canonical order: [prob_sell, prob_wait, prob_buy]
        probs = preds_df[list(PROBABILITY_COLUMNS)].to_numpy(dtype=np.float64)

        # Numerical bounds check
        probs = np.clip(probs, 1e-15, 1.0 - 1e-15)
        probs = probs / np.sum(probs, axis=1, keepdims=True)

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
        )

    def evaluate_model_walk_forward(
        self,
        predictions_dir: Path,
        model_id: str,
        output_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate all 8 individual folds and the pooled out-of-fold dataset for a given model.
        """
        model_pred_dir = predictions_dir / model_id
        if not model_pred_dir.exists():
            raise FileNotFoundError(f"Predictions directory not found for {model_id}: {model_pred_dir}")

        # Load pooled out-of-fold predictions
        pooled_file = model_pred_dir / "oof_predictions_pooled.parquet"
        if not pooled_file.exists():
            raise FileNotFoundError(f"Pooled predictions file not found: {pooled_file}")

        pooled_df = pd.read_parquet(pooled_file)
        pooled_metrics = self.evaluate_predictions(
            preds_df=pooled_df,
            evaluation_id=f"{model_id}_pooled_oof",
            fold_id="pooled_oof",
            model_id=model_id,
        )

        # Evaluate individual folds
        fold_metrics: List[EvaluationMetrics] = []
        unique_folds = list(pooled_df["fold_id"].unique())
        for f_id in unique_folds:
            f_df = pooled_df[pooled_df["fold_id"] == f_id]
            f_eval = self.evaluate_predictions(
                preds_df=f_df,
                evaluation_id=f"{model_id}_{f_id}",
                fold_id=f_id,
                model_id=model_id,
            )
            fold_metrics.append(f_eval)

        report = {
            "model_id": model_id,
            "pooled_oof_metrics": pooled_metrics.to_dict(),
            "fold_metrics": [f.to_dict() for f in fold_metrics],
        }

        if output_dir:
            output_dir.mkdir(parents=True, exist_ok=True)
            report_file = output_dir / f"{model_id}_evaluation_report.json"
            with open(report_file, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)

        return report
