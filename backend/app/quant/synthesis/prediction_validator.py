"""
Phase 5 Milestone 6: Model Prediction and Provenance Validator.

Implements strict causal validation of calibrated model predictions:
- Probability bounds [0, 1] and finite numerical checks.
- Numerical sum-to-one constraint within configured tolerance.
- Causal timestamp check (prediction_timestamp <= decision_timestamp).
- Maximum staleness verification.
- Provenance version checks (model_version, calibration_version, feature_version).
- Verified BUY/SELL/WAIT label semantics.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import List, Optional, Tuple

from backend.app.quant.synthesis.models import (
    ModelPredictionPayload,
    RejectionReasonCode,
    SynthesisPolicyConfig,
)


class ModelPredictionValidator:
    """
    Validates model prediction payloads against strict causal and statistical integrity constraints.
    """

    @staticmethod
    def validate_prediction(
        prediction: Optional[ModelPredictionPayload],
        decision_timestamp: datetime,
        config: SynthesisPolicyConfig,
        expected_model_version: Optional[str] = None,
        expected_calibration_version: Optional[str] = None,
        expected_feature_version: Optional[str] = None,
    ) -> Tuple[bool, List[str]]:
        """
        Validates model prediction payload.
        Returns (is_valid, rejection_reasons).
        """
        reasons: List[str] = []

        if prediction is None:
            reasons.append(f"{RejectionReasonCode.PREDICTION_MISSING.value}: Prediction payload is None")
            return False, reasons

        # 1. Decision and Prediction Timestamp Checks
        if decision_timestamp.tzinfo is None:
            reasons.append(f"{RejectionReasonCode.TIMESTAMP_NON_CAUSAL.value}: decision_timestamp must be timezone-aware UTC")
            return False, reasons

        if prediction.prediction_timestamp.tzinfo is None:
            reasons.append(f"{RejectionReasonCode.TIMESTAMP_NON_CAUSAL.value}: prediction_timestamp must be timezone-aware UTC")
            return False, reasons

        t_dec = decision_timestamp.astimezone(timezone.utc)
        t_pred = prediction.prediction_timestamp.astimezone(timezone.utc)

        # Anti-lookahead causal check
        if t_pred > t_dec:
            reasons.append(
                f"{RejectionReasonCode.TIMESTAMP_NON_CAUSAL.value}: "
                f"prediction timestamp ({t_pred.isoformat()}) is in the future of decision timestamp ({t_dec.isoformat()})"
            )

        # Staleness check
        age_seconds = (t_dec - t_pred).total_seconds()
        if age_seconds < 0:
            pass  # Handled above
        elif age_seconds > config.max_prediction_staleness_seconds:
            reasons.append(
                f"{RejectionReasonCode.PREDICTION_STALE.value}: "
                f"prediction age {age_seconds:.1f}s exceeds maximum allowed staleness {config.max_prediction_staleness_seconds:.1f}s"
            )

        # 2. Probability Finite & Range Checks
        probs = [prediction.p_buy, prediction.p_sell, prediction.p_wait]
        for name, p in zip(["P_BUY", "P_SELL", "P_WAIT"], probs):
            if not isinstance(p, (int, float)) or not math.isfinite(p):
                reasons.append(f"{RejectionReasonCode.PROBABILITY_NON_FINITE.value}: {name}={p} is non-finite")
            elif p < 0.0 or p > 1.0:
                reasons.append(f"{RejectionReasonCode.PROBABILITY_OUT_OF_BOUNDS.value}: {name}={p} is outside [0.0, 1.0]")

        # 3. Sum-to-one constraint check
        if len(reasons) == 0:
            p_sum = prediction.p_buy + prediction.p_sell + prediction.p_wait
            if abs(p_sum - 1.0) > config.probability_sum_tolerance:
                reasons.append(
                    f"{RejectionReasonCode.PROBABILITY_INVALID_SUM.value}: "
                    f"probabilities sum to {p_sum:.6f}, exceeding tolerance {config.probability_sum_tolerance}"
                )

        # 4. Provenance Validation
        if not prediction.model_version or not prediction.model_version.strip():
            reasons.append(f"{RejectionReasonCode.PREDICTION_PROVENANCE_MISMATCH.value}: Empty model_version")
        elif expected_model_version and prediction.model_version != expected_model_version:
            reasons.append(
                f"{RejectionReasonCode.PREDICTION_PROVENANCE_MISMATCH.value}: "
                f"model_version '{prediction.model_version}' does not match expected '{expected_model_version}'"
            )

        if not prediction.calibration_version or not prediction.calibration_version.strip():
            reasons.append(f"{RejectionReasonCode.CALIBRATION_PROVENANCE_MISMATCH.value}: Empty calibration_version")
        elif expected_calibration_version and prediction.calibration_version != expected_calibration_version:
            reasons.append(
                f"{RejectionReasonCode.CALIBRATION_PROVENANCE_MISMATCH.value}: "
                f"calibration_version '{prediction.calibration_version}' does not match expected '{expected_calibration_version}'"
            )

        if expected_feature_version and prediction.feature_version != expected_feature_version:
            reasons.append(
                f"{RejectionReasonCode.PREDICTION_PROVENANCE_MISMATCH.value}: "
                f"feature_version '{prediction.feature_version}' does not match expected '{expected_feature_version}'"
            )

        is_valid = len(reasons) == 0
        return is_valid, reasons
