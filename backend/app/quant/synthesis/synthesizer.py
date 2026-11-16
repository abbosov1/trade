"""
Phase 5 Milestone 6: Authoritative Pre-Trade Decision Synthesizer.

Integrates:
1. Phase 4 Calibrated Model Predictions (P_BUY, P_SELL, P_WAIT).
2. Milestone 1 Three-Dimensional Market Regime (Trend, Volatility, Quality).
3. Milestone 1 Causal Multi-Timeframe Confirmation (M5, M15, H1, H4).
4. Milestone 2 Dynamic ATR Triple Barriers (Executable Bid/Ask, Anchored).
5. Milestone 3 Institutional Position Sizing & Margin Budgeting.
6. Milestone 4 Multi-Dimensional Risk Engine & Atomic Reservations.
7. Milestone 5 High-Impact News Blackout & Spread-Surge Restrictions.

Executes a strict, deterministic 14-step evaluation pipeline with zero reservation on rejection.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.risk_state import AccountSnapshot, PlatformRiskState
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.news.blackout_engine import BlackoutEvaluationResult
from backend.app.quant.news.spread_surge import SpreadSurgeEvaluationResult
from backend.app.quant.risk.order_lifecycle import OrderLifecycleService
from backend.app.quant.risk.position_sizer import PositionSizingOutput
from backend.app.quant.risk.risk_engine import (
    MultiDimensionalRiskEngine,
    RiskGateEvaluationResult,
    RiskRejectionCode,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.quant.signals.dynamic_barriers import DynamicBarrierOutput
from backend.app.quant.signals.mtf_confirmation import MTFConfirmationOutput, MTFConfirmationResult
from backend.app.quant.signals.regime_evaluator import (
    MarketQuality,
    RegimeEvaluationResult,
    TrendState,
    VolatilityState,
)
from backend.app.quant.synthesis.ev_engine import ExpectedValueEngine
from backend.app.quant.synthesis.models import (
    DecisionStatus,
    ExpectedValueResult,
    ModelPredictionPayload,
    PayoffDistribution,
    RejectionReasonCode,
    SynthesisPolicyConfig,
    TradeDecisionCandidate,
    TradeDirection,
)
from backend.app.quant.synthesis.prediction_validator import ModelPredictionValidator

logger = logging.getLogger("quant.synthesis")


class PreTradeDecisionSynthesizer:
    """
    Authoritative pre-trade decision synthesizer for XAU/USD.
    Executes a 14-step deterministic synthesis pipeline ensuring safety and complete provenance.
    """

    @classmethod
    def evaluate_candidate_pure(
        cls,
        decision_timestamp: datetime,
        symbol: str,
        spec: BrokerInstrumentSpecification,
        prediction: Optional[ModelPredictionPayload],
        regime_result: Optional[RegimeEvaluationResult],
        mtf_output: Optional[MTFConfirmationOutput],
        barrier_output: Optional[DynamicBarrierOutput],
        position_sizing: Optional[PositionSizingOutput],
        risk_state: PlatformRiskState,
        snapshot: AccountSnapshot,
        risk_policy: RiskPolicyConfig,
        synthesis_policy: SynthesisPolicyConfig,
        news_blackout_result: Optional[BlackoutEvaluationResult] = None,
        spread_surge_result: Optional[SpreadSurgeEvaluationResult] = None,
        payoff_distribution: Optional[PayoffDistribution] = None,
        expected_spec_fingerprint: Optional[str] = None,
        expected_model_version: Optional[str] = None,
        expected_calibration_version: Optional[str] = None,
        expected_feature_version: Optional[str] = None,
        fx_rate: float = 1.0,
    ) -> TradeDecisionCandidate:
        """
        Executes pure (non-database) 14-step candidate evaluation.
        Produces a complete TradeDecisionCandidate with decision status APPROVED, WAIT, or REJECTED.
        """
        rejections: List[str] = []
        decision_id = f"dec-{uuid.uuid4().hex[:12]}"
        candidate_direction: Optional[TradeDirection] = None

        # -------------------------------------------------------------
        # STEP 1: Validate Decision Timestamp and Runtime Configuration
        # -------------------------------------------------------------
        if decision_timestamp.tzinfo is None:
            rejections.append(f"{RejectionReasonCode.TIMESTAMP_NON_CAUSAL.value}: decision_timestamp must be timezone-aware UTC")
            return cls._build_candidate(
                decision_id=decision_id,
                symbol=symbol,
                decision_timestamp=decision_timestamp,
                status=DecisionStatus.REJECTED,
                direction=None,
                rejections=rejections,
                spec=spec,
                synthesis_policy=synthesis_policy,
            )

        if not synthesis_policy.is_production_approved:
            rejections.append(f"{RejectionReasonCode.UNAPPROVED_SYNTHESIS_POLICY.value}: synthesis policy is unapproved research hypothesis")
            return cls._build_candidate(
                decision_id=decision_id,
                symbol=symbol,
                decision_timestamp=decision_timestamp,
                status=DecisionStatus.REJECTED,
                direction=None,
                rejections=rejections,
                spec=spec,
                synthesis_policy=synthesis_policy,
            )

        # -------------------------------------------------------------
        # STEP 2: Validate Model Prediction Provenance and Probabilities
        # -------------------------------------------------------------
        is_pred_valid, pred_reasons = ModelPredictionValidator.validate_prediction(
            prediction=prediction,
            decision_timestamp=decision_timestamp,
            config=synthesis_policy,
            expected_model_version=expected_model_version,
            expected_calibration_version=expected_calibration_version,
            expected_feature_version=expected_feature_version,
        )
        if not is_pred_valid:
            rejections.extend(pred_reasons)
            return cls._build_candidate(
                decision_id=decision_id,
                symbol=symbol,
                decision_timestamp=decision_timestamp,
                status=DecisionStatus.REJECTED,
                direction=None,
                rejections=rejections,
                prediction=prediction,
                spec=spec,
                synthesis_policy=synthesis_policy,
            )

        # Determine Plurality Direction
        assert prediction is not None
        if prediction.p_buy > prediction.p_sell and prediction.p_buy > prediction.p_wait:
            candidate_direction = TradeDirection.BUY
        elif prediction.p_sell > prediction.p_buy and prediction.p_sell > prediction.p_wait:
            candidate_direction = TradeDirection.SELL
        else:
            candidate_direction = TradeDirection.WAIT
            rejections.append(
                f"{RejectionReasonCode.LABEL_SEMANTICS_UNMAPPED.value}: "
                f"Prediction does not indicate a clear directional advantage (P_BUY={prediction.p_buy:.3f}, "
                f"P_SELL={prediction.p_sell:.3f}, P_WAIT={prediction.p_wait:.3f})"
            )
            return cls._build_candidate(
                decision_id=decision_id,
                symbol=symbol,
                decision_timestamp=decision_timestamp,
                status=DecisionStatus.WAIT,
                direction=TradeDirection.WAIT,
                rejections=rejections,
                prediction=prediction,
                spec=spec,
                synthesis_policy=synthesis_policy,
            )

        # -------------------------------------------------------------
        # STEP 3: Validate Point-in-Time Market Observation Availability
        # -------------------------------------------------------------
        # (Verified via prediction timestamp and decision timestamp ordering)

        # -------------------------------------------------------------
        # STEP 4: Validate Market Regime and Market Quality
        # -------------------------------------------------------------
        if regime_result is None:
            rejections.append(f"{RejectionReasonCode.REGIME_INCOMPATIBLE.value}: Regime evaluation result is None")
        else:
            # Check Quality Flags
            quality_set = getattr(regime_result, "quality", getattr(regime_result, "market_quality", frozenset()))
            bad_quality_flags = {
                MarketQuality.INVALID_INPUT,
                MarketQuality.INSUFFICIENT_HISTORY,
                MarketQuality.STALE_DATA,
                MarketQuality.CONFLICTING,
                MarketQuality.CHOPPY,
                MarketQuality.ABNORMAL_SPREAD,
            }
            active_bad_quality = set(quality_set).intersection(bad_quality_flags)
            if active_bad_quality:
                rejections.append(
                    f"{RejectionReasonCode.MARKET_QUALITY_INSUFFICIENT.value}: "
                    f"Active adverse quality flags: {[f.value for f in active_bad_quality]}"
                )

            # Check Volatility State
            vol_str = regime_result.volatility.value
            if vol_str not in synthesis_policy.permitted_volatility_regimes:
                rejections.append(
                    f"{RejectionReasonCode.REGIME_INCOMPATIBLE.value}: "
                    f"Volatility regime '{vol_str}' not in permitted {synthesis_policy.permitted_volatility_regimes}"
                )
            if regime_result.volatility == VolatilityState.UNKNOWN:
                rejections.append(f"{RejectionReasonCode.REGIME_UNKNOWN.value}: Volatility state is UNKNOWN")

            # Check Directional Compatibility with Trend
            if candidate_direction == TradeDirection.BUY and regime_result.trend == TrendState.BEARISH:
                rejections.append(f"{RejectionReasonCode.REGIME_INCOMPATIBLE.value}: Proposed BUY opposes BEARISH trend")
            elif candidate_direction == TradeDirection.SELL and regime_result.trend == TrendState.BULLISH:
                rejections.append(f"{RejectionReasonCode.REGIME_INCOMPATIBLE.value}: Proposed SELL opposes BULLISH trend")

        # -------------------------------------------------------------
        # STEP 5: Validate Multi-Timeframe Confirmation
        # -------------------------------------------------------------
        if mtf_output is None:
            rejections.append(f"{RejectionReasonCode.MTF_TIMEFRAME_MISSING.value}: MTF confirmation output is None")
        else:
            if candidate_direction == TradeDirection.BUY:
                if mtf_output.result == MTFConfirmationResult.SELL:
                    rejections.append(f"{RejectionReasonCode.MTF_CONFLICT.value}: MTF confirmed SELL opposes proposed BUY")
                elif mtf_output.result == MTFConfirmationResult.WAIT:
                    rejections.append(f"{RejectionReasonCode.MTF_CONFLICT.value}: MTF status is WAIT ({mtf_output.rejection_reasons})")
            elif candidate_direction == TradeDirection.SELL:
                if mtf_output.result == MTFConfirmationResult.BUY:
                    rejections.append(f"{RejectionReasonCode.MTF_CONFLICT.value}: MTF confirmed BUY opposes proposed SELL")
                elif mtf_output.result == MTFConfirmationResult.WAIT:
                    rejections.append(f"{RejectionReasonCode.MTF_CONFLICT.value}: MTF status is WAIT ({mtf_output.rejection_reasons})")

        # -------------------------------------------------------------
        # STEP 6: Validate News Calendar and Blackout Status
        # -------------------------------------------------------------
        if news_blackout_result is not None:
            st = getattr(news_blackout_result.state, "value", str(news_blackout_result.state))
            if st == "CALENDAR_DATA_UNAVAILABLE":
                rejections.append(f"{RejectionReasonCode.NEWS_CALENDAR_UNAVAILABLE.value}: {news_blackout_result.reason}")
            elif st in ("PRE_EVENT_RESTRICTION", "POST_EVENT_COOLOFF"):
                rejections.append(f"{RejectionReasonCode.NEWS_BLACKOUT_ACTIVE.value}: {news_blackout_result.reason}")
            elif st == "IMMINENT_RELEASE_FREEZE":
                rejections.append(f"{RejectionReasonCode.NEWS_IMMINENT_FREEZE.value}: {news_blackout_result.reason}")
            elif getattr(news_blackout_result, "is_trading_blocked", False):
                rejections.append(f"{RejectionReasonCode.NEWS_BLACKOUT_ACTIVE.value}: {news_blackout_result.reason}")

        # -------------------------------------------------------------
        # STEP 7: Validate Spread Quality and Surge Restrictions
        # -------------------------------------------------------------
        if spread_surge_result is not None and spread_surge_result.is_surge_active:
            rejections.append(
                f"{RejectionReasonCode.SPREAD_SURGE_ACTIVE.value}: "
                f"Observed spread {spread_surge_result.current_spread:.3f} exceeds baseline "
                f"{spread_surge_result.baseline_spread:.3f} by {spread_surge_result.expansion_ratio:.2f}x"
            )

        # -------------------------------------------------------------
        # STEP 8: Validate Dynamic Barriers
        # -------------------------------------------------------------
        if barrier_output is None or not barrier_output.is_accepted:
            b_reasons = barrier_output.rejection_reasons if barrier_output else ["Barrier output is None"]
            rejections.append(f"{RejectionReasonCode.BARRIER_INVALID.value}: {b_reasons}")
        else:
            if barrier_output.direction != candidate_direction.value:
                rejections.append(
                    f"{RejectionReasonCode.BARRIER_INVALID.value}: "
                    f"Barrier direction '{barrier_output.direction}' does not match candidate '{candidate_direction.value}'"
                )

            # Inverted barrier check
            if candidate_direction == TradeDirection.BUY:
                if not (barrier_output.stop_loss_price < barrier_output.entry_reference_price < barrier_output.take_profit_price):
                    rejections.append(
                        f"{RejectionReasonCode.BARRIER_INVERTED.value}: "
                        f"BUY barrier inverted: SL={barrier_output.stop_loss_price}, Entry={barrier_output.entry_reference_price}, TP={barrier_output.take_profit_price}"
                    )
            elif candidate_direction == TradeDirection.SELL:
                if not (barrier_output.take_profit_price < barrier_output.entry_reference_price < barrier_output.stop_loss_price):
                    rejections.append(
                        f"{RejectionReasonCode.BARRIER_INVERTED.value}: "
                        f"SELL barrier inverted: TP={barrier_output.take_profit_price}, Entry={barrier_output.entry_reference_price}, SL={barrier_output.stop_loss_price}"
                    )

            # Staleness check
            b_ts = barrier_output.provenance.get("decision_timestamp") or getattr(barrier_output, "decision_timestamp", None)
            if isinstance(b_ts, str):
                b_ts = datetime.fromisoformat(b_ts)
            if b_ts is not None:
                b_age = (decision_timestamp - b_ts).total_seconds()
                if b_age > synthesis_policy.max_barrier_staleness_seconds:
                    rejections.append(
                        f"{RejectionReasonCode.BARRIER_STALE.value}: "
                        f"Barrier age {b_age:.1f}s exceeds limit {synthesis_policy.max_barrier_staleness_seconds:.1f}s"
                    )

        # -------------------------------------------------------------
        # STEP 9: Calculate Justified Direction-Specific Expected Value
        # -------------------------------------------------------------
        ev_result: Optional[ExpectedValueResult] = None
        if barrier_output is not None and barrier_output.is_accepted and candidate_direction in (TradeDirection.BUY, TradeDirection.SELL):
            eff_units = position_sizing.effective_units if position_sizing and position_sizing.is_accepted else 100.0
            ev_result = ExpectedValueEngine.calculate_expected_value(
                direction=candidate_direction,
                barrier=barrier_output,
                payoff_distribution=payoff_distribution,
                config=synthesis_policy,
                effective_units=eff_units,
                fx_rate=fx_rate,
            )
            if not ev_result.is_justified:
                rejections.append(ev_result.rejection_reason or RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value)
        else:
            rejections.append(f"{RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value}: Cannot compute EV without valid barriers")

        # -------------------------------------------------------------
        # STEP 10: Apply Probability and EV Thresholds
        # -------------------------------------------------------------
        if ev_result and ev_result.is_justified:
            if ev_result.ev_net_usd_per_oz < synthesis_policy.min_net_ev_usd_per_oz:
                rejections.append(
                    f"{RejectionReasonCode.EV_BELOW_THRESHOLD.value}: "
                    f"Net EV {ev_result.ev_net_usd_per_oz:.4f} USD/oz is below hurdle {synthesis_policy.min_net_ev_usd_per_oz:.4f}"
                )

        # Directional Probability & Margin Thresholds
        if candidate_direction == TradeDirection.BUY:
            if prediction.p_buy < synthesis_policy.min_directional_probability:
                rejections.append(
                    f"{RejectionReasonCode.PROBABILITY_BELOW_THRESHOLD.value}: "
                    f"P_BUY={prediction.p_buy:.3f} < {synthesis_policy.min_directional_probability:.3f}"
                )
            margin = prediction.p_buy - prediction.p_sell
            if margin < synthesis_policy.min_probability_margin:
                rejections.append(
                    f"{RejectionReasonCode.PROBABILITY_MARGIN_INSUFFICIENT.value}: "
                    f"Probability margin {margin:.3f} < {synthesis_policy.min_probability_margin:.3f}"
                )
        elif candidate_direction == TradeDirection.SELL:
            if prediction.p_sell < synthesis_policy.min_directional_probability:
                rejections.append(
                    f"{RejectionReasonCode.PROBABILITY_BELOW_THRESHOLD.value}: "
                    f"P_SELL={prediction.p_sell:.3f} < {synthesis_policy.min_directional_probability:.3f}"
                )
            margin = prediction.p_sell - prediction.p_buy
            if margin < synthesis_policy.min_probability_margin:
                rejections.append(
                    f"{RejectionReasonCode.PROBABILITY_MARGIN_INSUFFICIENT.value}: "
                    f"Probability margin {margin:.3f} < {synthesis_policy.min_probability_margin:.3f}"
                )

        # -------------------------------------------------------------
        # STEP 11: Validate Position-Sizing Result
        # -------------------------------------------------------------
        if position_sizing is None or not position_sizing.is_accepted:
            ps_reasons = position_sizing.rejection_reasons if position_sizing else ["Position sizing is None"]
            rejections.append(f"{RejectionReasonCode.POSITION_SIZING_REJECTED.value}: {ps_reasons}")
        else:
            if position_sizing.final_lots <= 0.0:
                rejections.append(f"{RejectionReasonCode.POSITION_VOLUME_ZERO.value}: Final quantized volume is 0.0 lots")

            if barrier_output and position_sizing.barrier_config_fingerprint != barrier_output.config_fingerprint:
                rejections.append(
                    f"{RejectionReasonCode.BARRIER_FINGERPRINT_MISMATCH.value}: "
                    f"Sizing barrier fingerprint '{position_sizing.barrier_config_fingerprint}' != barrier '{barrier_output.config_fingerprint}'"
                )

            if expected_spec_fingerprint and spec.fingerprint != expected_spec_fingerprint:
                rejections.append(
                    f"{RejectionReasonCode.SPECIFICATION_FINGERPRINT_MISMATCH.value}: "
                    f"spec changed from {expected_spec_fingerprint} to {spec.fingerprint}"
                )

        # -------------------------------------------------------------
        # STEP 12: Evaluate Milestone 4 Pre-Trade Risk Gates
        # -------------------------------------------------------------
        risk_result: Optional[RiskGateEvaluationResult] = None
        if len(rejections) == 0 and barrier_output and position_sizing:
            risk_result = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
                account_risk_state=risk_state,
                snapshot=snapshot,
                spec=spec,
                policy=risk_policy,
                proposed_volume_lots=position_sizing.final_lots,
                entry_price_target=barrier_output.entry_reference_price,
                stop_loss_price=barrier_output.stop_loss_price,
                side=candidate_direction.value,
                expected_spec_fingerprint=spec.fingerprint,
                news_blackout_result=news_blackout_result,
            )
            if not risk_result.is_accepted:
                rejections.extend(risk_result.rejection_reasons)

        # Determine Final Candidate Status
        if len(rejections) == 0:
            final_status = DecisionStatus.APPROVED
        elif any(
            code in r for r in rejections for code in [
                RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value,
                RejectionReasonCode.LABEL_SEMANTICS_UNMAPPED.value,
                RejectionReasonCode.PROBABILITY_MARGIN_INSUFFICIENT.value,
                RejectionReasonCode.MTF_CONFLICT.value,
            ]
        ):
            final_status = DecisionStatus.WAIT
        else:
            final_status = DecisionStatus.REJECTED

        return cls._build_candidate(
            decision_id=decision_id,
            symbol=symbol,
            decision_timestamp=decision_timestamp,
            status=final_status,
            direction=candidate_direction,
            rejections=rejections,
            prediction=prediction,
            regime_result=regime_result,
            mtf_output=mtf_output,
            news_blackout_result=news_blackout_result,
            spread_surge_result=spread_surge_result,
            barrier_output=barrier_output,
            ev_result=ev_result,
            position_sizing=position_sizing,
            risk_result=risk_result,
            spec=spec,
            synthesis_policy=synthesis_policy,
        )

    @classmethod
    async def synthesize_and_reserve(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        decision_timestamp: datetime,
        symbol: str,
        spec: BrokerInstrumentSpecification,
        prediction: Optional[ModelPredictionPayload],
        regime_result: Optional[RegimeEvaluationResult],
        mtf_output: Optional[MTFConfirmationOutput],
        barrier_output: Optional[DynamicBarrierOutput],
        position_sizing: Optional[PositionSizingOutput],
        risk_state: PlatformRiskState,
        snapshot: AccountSnapshot,
        risk_policy: RiskPolicyConfig,
        synthesis_policy: SynthesisPolicyConfig,
        news_blackout_result: Optional[BlackoutEvaluationResult] = None,
        spread_surge_result: Optional[SpreadSurgeEvaluationResult] = None,
        payoff_distribution: Optional[PayoffDistribution] = None,
        expected_spec_fingerprint: Optional[str] = None,
        expected_model_version: Optional[str] = None,
        expected_calibration_version: Optional[str] = None,
        expected_feature_version: Optional[str] = None,
        fx_rate: float = 1.0,
    ) -> TradeDecisionCandidate:
        """
        Executes complete 14-step candidate evaluation and, IF APPROVED, atomically creates
        a local risk reservation via OrderLifecycleService.
        Guarantees ZERO reservation on REJECTED or WAIT candidates.
        """
        candidate = cls.evaluate_candidate_pure(
            decision_timestamp=decision_timestamp,
            symbol=symbol,
            spec=spec,
            prediction=prediction,
            regime_result=regime_result,
            mtf_output=mtf_output,
            barrier_output=barrier_output,
            position_sizing=position_sizing,
            risk_state=risk_state,
            snapshot=snapshot,
            risk_policy=risk_policy,
            synthesis_policy=synthesis_policy,
            news_blackout_result=news_blackout_result,
            spread_surge_result=spread_surge_result,
            payoff_distribution=payoff_distribution,
            expected_spec_fingerprint=expected_spec_fingerprint,
            expected_model_version=expected_model_version,
            expected_calibration_version=expected_calibration_version,
            expected_feature_version=expected_feature_version,
            fx_rate=fx_rate,
        )

        if candidate.decision_status != DecisionStatus.APPROVED:
            return candidate

        # STEP 13: Atomically Create Local Risk Reservation via OrderLifecycleService
        assert barrier_output is not None
        assert position_sizing is not None
        assert candidate.direction is not None

        try:
            order, reservation = await OrderLifecycleService.create_order_with_reservation(
                session=session,
                account_id=account_id,
                portfolio_id=portfolio_id,
                symbol=symbol,
                side=candidate.direction.value,
                order_type="MARKET",
                requested_volume=position_sizing.final_lots,
                entry_price_target=barrier_output.entry_reference_price,
                stop_loss_price=barrier_output.stop_loss_price,
                take_profit_price=barrier_output.take_profit_price,
                reserved_stop_risk=position_sizing.actual_stop_loss_account,
                reserved_margin=position_sizing.required_margin_account,
                reserved_gross_units=position_sizing.effective_units,
                reserved_net_units=position_sizing.effective_units if candidate.direction == TradeDirection.BUY else -position_sizing.effective_units,
                spec_fingerprint=spec.fingerprint,
            )
            await session.flush()

            # Return updated candidate with reservation reference
            return cls._attach_reservation(candidate, reservation.id, order.id)

        except Exception as e:
            logger.error(f"Failed to create atomic reservation: {e}")
            rejections = list(candidate.rejection_reasons) + [f"{RejectionReasonCode.RESERVATION_FAILED.value}: {e}"]
            return cls._build_candidate(
                decision_id=candidate.decision_id,
                symbol=candidate.symbol,
                decision_timestamp=candidate.decision_timestamp,
                status=DecisionStatus.REJECTED,
                direction=candidate.direction,
                rejections=rejections,
                prediction=prediction,
                regime_result=regime_result,
                mtf_output=mtf_output,
                news_blackout_result=news_blackout_result,
                spread_surge_result=spread_surge_result,
                barrier_output=barrier_output,
                ev_result=ExpectedValueResult(**candidate.ev_calculation) if candidate.ev_calculation else None,
                position_sizing=position_sizing,
                risk_result=None,
                spec=spec,
                synthesis_policy=synthesis_policy,
            )

    @staticmethod
    def _build_candidate(
        decision_id: str,
        symbol: str,
        decision_timestamp: datetime,
        status: DecisionStatus,
        direction: Optional[TradeDirection],
        rejections: List[str],
        spec: BrokerInstrumentSpecification,
        synthesis_policy: SynthesisPolicyConfig,
        prediction: Optional[ModelPredictionPayload] = None,
        regime_result: Optional[RegimeEvaluationResult] = None,
        mtf_output: Optional[MTFConfirmationOutput] = None,
        news_blackout_result: Optional[BlackoutEvaluationResult] = None,
        spread_surge_result: Optional[SpreadSurgeResult] = None,
        barrier_output: Optional[DynamicBarrierOutput] = None,
        ev_result: Optional[ExpectedValueResult] = None,
        position_sizing: Optional[PositionSizingOutput] = None,
        risk_result: Optional[RiskGateEvaluationResult] = None,
        reservation_ref: Optional[str] = None,
        order_ref: Optional[str] = None,
    ) -> TradeDecisionCandidate:
        """
        Constructs immutable TradeDecisionCandidate with deterministic decision fingerprint.
        """
        prob_dict = {
            "p_buy": float(prediction.p_buy) if prediction else 0.0,
            "p_sell": float(prediction.p_sell) if prediction else 0.0,
            "p_wait": float(prediction.p_wait) if prediction else 0.0,
        }
        prov_dict = {
            "model_version": prediction.model_version if prediction else "UNKNOWN",
            "calibration_version": prediction.calibration_version if prediction else "UNKNOWN",
            "feature_version": prediction.feature_version if prediction else "UNKNOWN",
            "prediction_timestamp": prediction.prediction_timestamp.isoformat() if prediction else None,
            "row_id": prediction.row_id if prediction else None,
        }
        regime_dict = {
            "trend": regime_result.trend.value if regime_result else "UNKNOWN",
            "volatility": regime_result.volatility.value if regime_result else "UNKNOWN",
            "market_quality": [q.value for q in getattr(regime_result, "quality", getattr(regime_result, "market_quality", []))] if regime_result else [],
            "is_trade_eligible": getattr(regime_result, "is_tradeable", getattr(regime_result, "is_trade_eligible", False)) if regime_result else False,
        }
        mtf_dict = {
            "result": mtf_output.result.value if mtf_output else "UNKNOWN",
            "is_confirmed": mtf_output.is_confirmed if mtf_output else False,
            "rejections": mtf_output.rejection_reasons if mtf_output else [],
        }
        news_dict = {
            "state": getattr(news_blackout_result.state, "value", str(news_blackout_result.state)) if news_blackout_result else "UNKNOWN",
            "is_trading_blocked": getattr(news_blackout_result, "is_trading_blocked", False) if news_blackout_result else False,
            "reason": news_blackout_result.reason if news_blackout_result else "NONE",
        }
        spread_dict = {
            "is_surge_active": spread_surge_result.is_surge_active if spread_surge_result else False,
            "observed_spread": spread_surge_result.current_spread if spread_surge_result else 0.0,
            "rolling_median_spread": spread_surge_result.baseline_spread if spread_surge_result else 0.0,
            "spread_multiplier": spread_surge_result.expansion_ratio if spread_surge_result else 1.0,
        }
        barrier_dict = {
            "entry_reference_price": barrier_output.entry_reference_price if barrier_output else 0.0,
            "stop_loss_price": barrier_output.stop_loss_price if barrier_output else 0.0,
            "take_profit_price": barrier_output.take_profit_price if barrier_output else 0.0,
            "trade_stop_risk_price": barrier_output.trade_stop_risk_price if barrier_output else 0.0,
            "trade_target_reward_price": barrier_output.trade_target_reward_price if barrier_output else 0.0,
            "gross_reward_to_risk": barrier_output.gross_reward_to_risk if barrier_output else 0.0,
            "config_fingerprint": barrier_output.config_fingerprint if barrier_output else "NONE",
        }
        ev_dict = {
            "ev_net_usd_per_oz": ev_result.ev_net_usd_per_oz if ev_result else 0.0,
            "ev_net_account": ev_result.ev_net_account if ev_result else 0.0,
            "gross_tp_reward_usd_per_oz": ev_result.gross_tp_reward_usd_per_oz if ev_result else 0.0,
            "gross_sl_loss_usd_per_oz": ev_result.gross_sl_loss_usd_per_oz if ev_result else 0.0,
            "unembedded_costs_usd_per_oz": ev_result.unembedded_costs_usd_per_oz if ev_result else 0.0,
            "total_friction_account": ev_result.total_friction_account if ev_result else 0.0,
            "p_take_profit": ev_result.p_take_profit if ev_result else 0.0,
            "p_stop_loss": ev_result.p_stop_loss if ev_result else 0.0,
            "p_vertical_expiry": ev_result.p_vertical_expiry if ev_result else 0.0,
            "is_justified": ev_result.is_justified if ev_result else False,
            "rejection_reason": ev_result.rejection_reason if ev_result else None,
        }
        ps_dict = {
            "final_lots": position_sizing.final_lots if position_sizing else 0.0,
            "effective_units": position_sizing.effective_units if position_sizing else 0.0,
            "actual_stop_loss_account": position_sizing.actual_stop_loss_account if position_sizing else 0.0,
            "required_margin_account": position_sizing.required_margin_account if position_sizing else 0.0,
            "is_accepted": position_sizing.is_accepted if position_sizing else False,
        }
        risk_dict = {
            "is_accepted": risk_result.is_accepted if risk_result else False,
            "effective_risk_fraction": risk_result.effective_risk_fraction if risk_result else 0.0,
            "rejection_reasons": risk_result.rejection_reasons if risk_result else [],
        }

        # Compute Deterministic Decision Fingerprint
        canonical_audit = {
            "decision_timestamp": decision_timestamp.isoformat(),
            "symbol": symbol,
            "status": status.value,
            "direction": direction.value if direction else None,
            "probabilities": prob_dict,
            "regime": regime_dict,
            "barrier": barrier_dict,
            "sizing": ps_dict,
            "spec_fingerprint": spec.fingerprint,
            "synthesis_policy_fingerprint": synthesis_policy.config_fingerprint,
        }
        audit_json = json.dumps(canonical_audit, sort_keys=True, separators=(",", ":"))
        dec_fingerprint = hashlib.sha256(audit_json.encode("utf-8")).hexdigest()[:16]

        return TradeDecisionCandidate(
            decision_id=decision_id,
            symbol=symbol,
            decision_timestamp=decision_timestamp,
            decision_status=status,
            direction=direction,
            rejection_reasons=rejections,
            model_probabilities=prob_dict,
            model_provenance=prov_dict,
            regime_info=regime_dict,
            mtf_confirmation=mtf_dict,
            news_restriction_status=news_dict,
            spread_surge_status=spread_dict,
            barrier_details=barrier_dict,
            ev_calculation=ev_dict,
            position_sizing=ps_dict,
            risk_engine_result=risk_dict,
            instrument_fingerprint=spec.fingerprint,
            configuration_fingerprint=synthesis_policy.config_fingerprint,
            decision_fingerprint=dec_fingerprint,
            reservation_reference=reservation_ref,
            order_reference=order_ref,
        )

    @classmethod
    def _attach_reservation(
        cls,
        candidate: TradeDecisionCandidate,
        reservation_id: str,
        order_id: str,
    ) -> TradeDecisionCandidate:
        """Returns new candidate with updated reservation and order references."""
        return TradeDecisionCandidate(
            decision_id=candidate.decision_id,
            symbol=candidate.symbol,
            decision_timestamp=candidate.decision_timestamp,
            decision_status=candidate.decision_status,
            direction=candidate.direction,
            rejection_reasons=candidate.rejection_reasons,
            model_probabilities=candidate.model_probabilities,
            model_provenance=candidate.model_provenance,
            regime_info=candidate.regime_info,
            mtf_confirmation=candidate.mtf_confirmation,
            news_restriction_status=candidate.news_restriction_status,
            spread_surge_status=candidate.spread_surge_status,
            barrier_details=candidate.barrier_details,
            ev_calculation=candidate.ev_calculation,
            position_sizing=candidate.position_sizing,
            risk_engine_result=candidate.risk_engine_result,
            instrument_fingerprint=candidate.instrument_fingerprint,
            configuration_fingerprint=candidate.configuration_fingerprint,
            decision_fingerprint=candidate.decision_fingerprint,
            reservation_reference=reservation_id,
            order_reference=order_id,
        )
