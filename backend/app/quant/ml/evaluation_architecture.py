"""
Phase 16.0: Unified ML Research Evaluation Architecture Interfaces.

Provides canonical contracts and deterministic evaluation helpers (without training
models or running historical backtests) covering:
1. Classification metrics (accuracy, balanced accuracy, macro F1, log loss, Brier score).
2. Regression metrics (MAE, RMSE, R^2, directional sign accuracy, residual diagnostics).
3. Probability calibration (ECE, reliability bins, OvR Brier diagnostics reusing calibrator/evaluator).
4. Permutation feature importance interface & schema.
5. Fold-to-fold stability diagnostics.
6. Out-of-sample signal evaluation adjusted by Phase 15.4.1 Transaction Cost Engine
   and analyzed with Phase 15.4.2 Institutional Statistical Engine.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import numpy as np
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    f1_score,
    log_loss,
    mean_absolute_error,
    mean_squared_error,
    r2_score,
    roc_auc_score,
)

from backend.app.quant.execution.cost_model import (
    FinancingStatus,
    InstitutionalTransactionCostEngine,
    TradeCostInput,
)
from backend.app.quant.experiments.provenance import compute_canonical_config_hash, sanitize_json_payload
from backend.app.quant.ml.calibrator import calculate_expected_calibration_error
from backend.app.quant.ml.evaluator import (
    calculate_binary_brier_score,
    calculate_multiclass_brier_score,
    calculate_ovr_calibration_diagnostics,
)
from backend.app.quant.stats import (
    AnnualizationConfig,
    InstitutionalStatisticalEngine,
    ResearchProvenance,
    StatisticalAnalysisReport,
    StatisticalInferenceConfig,
    TradeRecord,
)


@dataclass(frozen=True)
class EvaluationConfiguration:
    """Versioned evaluation configuration defining target metrics, cost model, and stats engine."""
    eval_config_id: str = "xauusd_standard_eval"
    version: str = "1.0.0"
    calibration_bins: int = 10
    cost_model_id: str = "conservative_spot_gold"
    compute_feature_importance: bool = True
    importance_permutations: int = 10
    random_seed: int = 42

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload(asdict(self))

    def compute_fingerprint(self) -> str:
        return compute_canonical_config_hash(self.to_dict())


_PREDICTIVE_DISCLOSURES: Tuple[str, ...] = (
    "Predictive accuracy, log-loss, Brier score, and R^2 do NOT imply positive net trading P&L after transaction costs.",
    "Financial time-series observations exhibit serial dependence; out-of-sample fold stability and block-bootstrap inference are required before economic significance claims.",
)


@dataclass
class ClassificationEvaluationReport:
    sample_count: int
    accuracy: float
    balanced_accuracy: float
    macro_f1: float
    log_loss_value: float
    brier_score: float
    roc_auc_binary: Optional[float]
    methodology_disclosures: List[str] = field(default_factory=lambda: list(_PREDICTIVE_DISCLOSURES))

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload(asdict(self))


@dataclass
class RegressionEvaluationReport:
    sample_count: int
    mae: float
    rmse: float
    r2: float
    directional_accuracy: float
    residual_mean: float
    residual_std: float
    methodology_disclosures: List[str] = field(default_factory=lambda: list(_PREDICTIVE_DISCLOSURES))

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload(asdict(self))


@dataclass
class CalibrationSummaryReport:
    sample_count: int
    ece: float
    brier_score: float
    ovr_diagnostics: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload(asdict(self))


@dataclass
class FeatureImportanceEntry:
    feature_name: str
    mean_importance_delta: float
    std_importance_delta: float
    rank: int

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload(asdict(self))


@dataclass
class FoldStabilityReport:
    fold_count: int
    metric_name: str
    mean_value: float
    std_value: float
    min_value: float
    max_value: float
    coefficient_of_variation: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload(asdict(self))


class InstitutionalEvaluationSuite:
    """Reusable mathematical evaluation suite linking ML diagnostics to Phase 15.4.1 & 15.4.2."""

    @staticmethod
    def evaluate_classification(
        y_true: np.ndarray,
        probs: np.ndarray,
        *,
        labels: Optional[Sequence[int]] = None,
    ) -> ClassificationEvaluationReport:
        if len(y_true) == 0 or len(y_true) != len(probs):
            raise ValueError("y_true and probs must be non-empty and have matching lengths.")

        y_arr = np.asarray(y_true)
        raw_probs = np.asarray(probs, dtype=np.float64)
        if raw_probs.ndim != 2 or raw_probs.shape[1] < 2:
            raise ValueError("probs must be a 2D array with shape (N, K >= 2).")
        if not np.isfinite(y_arr).all() or not np.isfinite(raw_probs).all():
            raise ValueError("Non-finite NaN/Inf values rejected in evaluate_classification.")
        if (raw_probs < 0.0).any() or (raw_probs.sum(axis=1) <= 0.0).any():
            raise ValueError("Probabilities must be non-negative with positive row sums.")

        p_arr = np.clip(raw_probs, 1e-12, 1.0)
        p_arr = p_arr / p_arr.sum(axis=1, keepdims=True)

        class_labels = list(labels) if labels is not None else sorted(np.unique(y_arr).tolist())
        if len(class_labels) == 2 and p_arr.shape[1] == 2:
            y_pred = np.where(p_arr[:, 1] >= 0.5, class_labels[1], class_labels[0])
            brier = calculate_binary_brier_score((y_arr == class_labels[1]).astype(float), p_arr[:, 1])
            roc = float(roc_auc_score((y_arr == class_labels[1]).astype(int), p_arr[:, 1])) if len(np.unique(y_arr)) == 2 else None
        else:
            class_labels = [-1, 0, 1] if p_arr.shape[1] == 3 else class_labels
            y_pred = np.array([class_labels[int(idx)] for idx in np.argmax(p_arr, axis=1)])
            brier = calculate_multiclass_brier_score(y_arr, p_arr) if p_arr.shape[1] == 3 else float(np.mean(np.sum((p_arr - np.eye(p_arr.shape[1])[np.searchsorted(class_labels, y_arr)]) ** 2, axis=1)))
            roc = None

        ll = float(log_loss(y_arr, p_arr, labels=class_labels))
        return ClassificationEvaluationReport(
            sample_count=int(len(y_arr)),
            accuracy=round(float(accuracy_score(y_arr, y_pred)), 6),
            balanced_accuracy=round(float(balanced_accuracy_score(y_arr, y_pred)), 6),
            macro_f1=round(float(f1_score(y_arr, y_pred, average="macro", zero_division=0)), 6),
            log_loss_value=round(ll, 6),
            brier_score=round(float(brier), 6),
            roc_auc_binary=round(roc, 6) if roc is not None else None,
        )

    @staticmethod
    def evaluate_regression(y_true: np.ndarray, y_pred: np.ndarray) -> RegressionEvaluationReport:
        if len(y_true) == 0 or len(y_true) != len(y_pred):
            raise ValueError("y_true and y_pred must be non-empty with equal length.")
        yt = np.asarray(y_true, dtype=np.float64)
        yp = np.asarray(y_pred, dtype=np.float64)
        if not np.isfinite(yt).all() or not np.isfinite(yp).all():
            raise ValueError("Non-finite NaN/Inf values rejected in evaluate_regression.")
        resid = yt - yp
        dir_acc = float(np.mean((yt >= 0) == (yp >= 0)))
        r2 = float(r2_score(yt, yp)) if np.var(yt) > 1e-12 else 0.0
        return RegressionEvaluationReport(
            sample_count=int(len(yt)),
            mae=round(float(mean_absolute_error(yt, yp)), 6),
            rmse=round(float(np.sqrt(mean_squared_error(yt, yp))), 6),
            r2=round(r2, 6),
            directional_accuracy=round(dir_acc, 6),
            residual_mean=round(float(np.mean(resid)), 6),
            residual_std=round(float(np.std(resid, ddof=1)) if len(resid) > 1 else 0.0, 6),
        )

    @staticmethod
    def evaluate_calibration(
        y_true_raw: np.ndarray,
        probs: np.ndarray,
        *,
        n_bins: int = 10,
    ) -> CalibrationSummaryReport:
        if n_bins < 2:
            raise ValueError("n_bins must be >= 2.")
        p_arr = np.asarray(probs, dtype=np.float64)
        y_raw_arr = np.asarray(y_true_raw)
        if len(y_raw_arr) == 0 or len(y_raw_arr) != len(p_arr):
            raise ValueError("y_true_raw and probs must be non-empty and have matching lengths.")
        if not np.isfinite(y_raw_arr).all() or not np.isfinite(p_arr).all():
            raise ValueError("Non-finite NaN/Inf values rejected in evaluate_calibration.")
        if p_arr.shape[1] == 3:
            ece = calculate_expected_calibration_error(y_true_raw, p_arr, n_bins=n_bins)
            brier = calculate_multiclass_brier_score(y_true_raw, p_arr)
            ovr = {k: v.to_dict() for k, v in calculate_ovr_calibration_diagnostics(y_true_raw, p_arr, n_bins=n_bins).items()}
            return CalibrationSummaryReport(
                sample_count=int(len(y_true_raw)),
                ece=round(float(ece), 6),
                brier_score=round(float(brier), 6),
                ovr_diagnostics=ovr,
            )
        # Binary calibration fallback
        p1 = p_arr[:, 1]
        y_bin = (np.asarray(y_true_raw) == 1).astype(float)
        brier = calculate_binary_brier_score(y_bin, p1)
        bins = np.linspace(0.0, 1.0, n_bins + 1)
        ece = 0.0
        for m in range(n_bins):
            mask = (p1 > bins[m]) & (p1 <= bins[m + 1]) if m > 0 else (p1 >= bins[m]) & (p1 <= bins[m + 1])
            cnt = int(np.sum(mask))
            if cnt > 0:
                ece += (cnt / len(y_bin)) * abs(float(np.mean(y_bin[mask])) - float(np.mean(p1[mask])))
        return CalibrationSummaryReport(
            sample_count=int(len(y_bin)),
            ece=round(float(ece), 6),
            brier_score=round(float(brier), 6),
            ovr_diagnostics=None,
        )

    @staticmethod
    def compute_permutation_importance(
        predict_fn: Callable[[np.ndarray], np.ndarray],
        score_fn: Callable[[np.ndarray, np.ndarray], float],
        X_val: np.ndarray,
        y_val: np.ndarray,
        feature_names: Sequence[str],
        *,
        n_repeats: int = 5,
        random_seed: int = 42,
    ) -> List[FeatureImportanceEntry]:
        """
        Model-agnostic out-of-sample permutation importance strictly applied on validation/test partitions.
        Higher delta = higher baseline score drop when feature j is permuted.
        """
        if X_val.shape[1] != len(feature_names):
            raise ValueError("feature_names length must match X_val column count.")
        rng = np.random.default_rng(random_seed)
        baseline = float(score_fn(y_val, predict_fn(X_val)))
        raw_entries: List[FeatureImportanceEntry] = []

        for col_idx, fname in enumerate(feature_names):
            deltas: List[float] = []
            for _ in range(max(1, n_repeats)):
                X_perm = X_val.copy()
                rng.shuffle(X_perm[:, col_idx])
                perm_score = float(score_fn(y_val, predict_fn(X_perm)))
                deltas.append(baseline - perm_score)
            raw_entries.append(
                FeatureImportanceEntry(
                    feature_name=fname,
                    mean_importance_delta=round(float(np.mean(deltas)), 6),
                    std_importance_delta=round(float(np.std(deltas, ddof=1)) if len(deltas) > 1 else 0.0, 6),
                    rank=0,
                )
            )

        sorted_entries = sorted(raw_entries, key=lambda e: e.mean_importance_delta, reverse=True)
        return [
            FeatureImportanceEntry(
                feature_name=e.feature_name,
                mean_importance_delta=e.mean_importance_delta,
                std_importance_delta=e.std_importance_delta,
                rank=idx + 1,
            )
            for idx, e in enumerate(sorted_entries)
        ]

    @staticmethod
    def compute_fold_stability(metric_values: Sequence[float], metric_name: str) -> FoldStabilityReport:
        if not metric_values:
            raise ValueError("metric_values cannot be empty.")
        arr = np.asarray(metric_values, dtype=np.float64)
        mean_v = float(np.mean(arr))
        std_v = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
        cov = round(abs(std_v / mean_v), 6) if abs(mean_v) > 1e-9 else None
        return FoldStabilityReport(
            fold_count=int(len(arr)),
            metric_name=metric_name,
            mean_value=round(mean_v, 6),
            std_value=round(std_v, 6),
            min_value=round(float(np.min(arr)), 6),
            max_value=round(float(np.max(arr)), 6),
            coefficient_of_variation=cov,
        )

    @staticmethod
    def evaluate_cost_adjusted_oos_trades(
        trade_inputs: Sequence[TradeCostInput],
        *,
        cost_engine: InstitutionalTransactionCostEngine,
        statistical_engine: Optional[InstitutionalStatisticalEngine] = None,
        provenance: Optional[ResearchProvenance] = None,
        annualization_config: Optional[AnnualizationConfig] = None,
        inference_config: Optional[StatisticalInferenceConfig] = None,
        initial_capital: float = 100_000.0,
    ) -> StatisticalAnalysisReport:
        """
        Reuses Phase 15.4.1 InstitutionalTransactionCostEngine and Phase 15.4.2
        InstitutionalStatisticalEngine to produce cost-complete (or fail-closed withheld)
        out-of-sample strategy diagnostics from pre-supplied simulated OOS trades.
        """
        trade_records: List[TradeRecord] = []
        for idx, tin in enumerate(trade_inputs):
            cb = cost_engine.calculate_trade_costs(tin)
            entry_exec = cb.entry_ask if tin.side.upper() in ("BUY", "LONG") else cb.entry_bid
            exit_exec = cb.exit_bid if tin.side.upper() in ("BUY", "LONG") else cb.exit_ask
            trade_records.append(
                TradeRecord(
                    trade_id=f"OOS_TRD_{idx:04d}",
                    side="BUY" if tin.side.upper() in ("BUY", "LONG") else "SELL",
                    volume_lots=tin.volume_lots,
                    contract_size=tin.contract_size,
                    entry_time_utc=tin.entry_time_utc,
                    exit_time_utc=tin.exit_time_utc,
                    holding_duration_seconds=max(0.0, (tin.exit_time_utc - tin.entry_time_utc).total_seconds()),
                    entry_price=entry_exec,
                    exit_price=exit_exec,
                    gross_pnl_usd=cb.gross_realized_pnl_usd,
                    spread_cost_usd=cb.total_spread_cost_usd,
                    commission_usd=cb.commission_total_usd,
                    slippage_usd=cb.slippage_total_usd,
                    financing_cost_usd=cb.financing_cost_usd,
                    financing_status=cb.financing_status.value,
                    net_pnl_usd=cb.net_realized_pnl_usd,
                )
            )
        st_eng = statistical_engine or InstitutionalStatisticalEngine()
        return st_eng.analyze_trades(
            trades=trade_records,
            provenance=provenance,
            annualization_config=annualization_config,
            inference_config=inference_config,
            initial_capital=initial_capital,
        )
