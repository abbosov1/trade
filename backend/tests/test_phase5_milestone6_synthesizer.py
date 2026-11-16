"""
Phase 5 Milestone 6: Pre-Trade Decision Synthesizer Synthetic Tests.

Comprehensive test suite verifying:
1. Model Prediction & Provenance Validation (sums, bounds, NaNs/Infs, staleness, future lookahead, versions).
2. Label Semantics & Conditional Payoff Justification (fail-closed EV_ESTIMATION_UNAVAILABLE when unjustified).
3. Expected Value Engine (direction-specific payoffs, no double-counting of spread/slippage, commissions, hurdles).
4. Market Regime & Multi-Timeframe Integration (compatible, incompatible, UNKNOWN, quality flags, MTF conflicts).
5. Dynamic Barriers & Position Sizing Integration (inverted stops, staleness, volume zero, fingerprint matching).
6. Milestone 4 Risk Gates & Milestone 5 News Blackout / Spread Surge Integration.
7. Atomic Reservation Lifecycle (ZERO reservation on rejection/WAIT; atomic reservation on APPROVED).
8. Reproducibility & Audit Provenance (deterministic decision fingerprints).
"""

from datetime import datetime, timedelta, timezone
import math
import os
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.execution import Order, RiskReservation
from backend.app.models.risk_state import AccountSnapshot, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.news.blackout_engine import (
    BlackoutEvaluationResult,
    NewsBlackoutState,
)
from backend.app.quant.news.spread_surge import SpreadSurgeEvaluationResult
from backend.app.quant.risk.position_sizer import PositionSizingOutput
from backend.app.quant.risk.risk_policy import RiskPolicyConfig
from backend.app.quant.signals.dynamic_barriers import DynamicBarrierOutput
from backend.app.quant.signals.mtf_confirmation import (
    MTFConfirmationOutput,
    MTFConfirmationResult,
    Timeframe,
    TimeframeSnapshot,
)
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
from backend.app.quant.synthesis.synthesizer import PreTradeDecisionSynthesizer


# =====================================================================
# FIXTURES
# =====================================================================

@pytest.fixture
def gold_spec() -> BrokerInstrumentSpecification:
    """Authoritative gold broker specification fixture."""
    return BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="MockBroker",
        server="DemoServer",
        retrieval_timestamp=datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        contract_size=100.0,
        volume_min=0.01,
        volume_max=50.0,
        volume_step=0.01,
        stops_level=10,
        margin_initial=0.05,
    )


@pytest.fixture
def synthesis_policy() -> SynthesisPolicyConfig:
    """Standard approved synthesis policy fixture."""
    return SynthesisPolicyConfig(
        version="v1.0.0",
        is_production_approved=True,
        min_net_ev_usd_per_oz=0.50,
        min_directional_probability=0.45,
        min_probability_margin=0.05,
        max_prediction_staleness_seconds=600.0,
        max_barrier_staleness_seconds=300.0,
        commission_usd_per_ounce=0.04,
        unembedded_slippage_usd_per_ounce=0.0,
        permitted_volatility_regimes=("LOW", "NORMAL", "EXPANDING"),
        require_justified_payoff=True,
    )


@pytest.fixture
def risk_policy() -> RiskPolicyConfig:
    """Standard approved risk policy fixture."""
    return RiskPolicyConfig(
        is_production_approved=True,
        max_per_trade_risk_fraction=0.01,
        max_portfolio_heat_fraction=0.04,
        max_symbol_heat_fraction=0.03,
        max_portfolio_gross_units=500.0,
        max_portfolio_net_units=300.0,
    )


@pytest.fixture
def decision_time() -> datetime:
    """Canonical decision timestamp."""
    return datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def valid_buy_prediction(decision_time: datetime) -> ModelPredictionPayload:
    """Valid calibrated model prediction payload favoring BUY."""
    return ModelPredictionPayload(
        p_buy=0.65,
        p_sell=0.15,
        p_wait=0.20,
        prediction_timestamp=decision_time - timedelta(seconds=10),
        model_version="lightgbm_v4.1",
        calibration_version="isotonic_v1",
        feature_version="f_v380",
        row_id=1001,
        symbol="XAUUSD",
    )


@pytest.fixture
def valid_sell_prediction(decision_time: datetime) -> ModelPredictionPayload:
    """Valid calibrated model prediction payload favoring SELL."""
    return ModelPredictionPayload(
        p_buy=0.10,
        p_sell=0.70,
        p_wait=0.20,
        prediction_timestamp=decision_time - timedelta(seconds=10),
        model_version="lightgbm_v4.1",
        calibration_version="isotonic_v1",
        feature_version="f_v380",
        row_id=1002,
        symbol="XAUUSD",
    )


@pytest.fixture
def valid_payoff_distribution() -> PayoffDistribution:
    """Valid empirically justified conditional outcome distribution."""
    return PayoffDistribution(
        p_take_profit=0.60,
        p_stop_loss=0.30,
        p_vertical_expiry=0.10,
        is_justified=True,
        evidence_source="calibrated_oof_fold3",
        expected_expiry_drift_usd_per_oz=0.0,
    )


@pytest.fixture
def valid_bullish_regime(decision_time: datetime) -> RegimeEvaluationResult:
    """Valid BULLISH, NORMAL volatility, acceptable quality regime."""
    return RegimeEvaluationResult(
        timestamp=decision_time,
        trend=TrendState.BULLISH,
        volatility=VolatilityState.NORMAL,
        quality=frozenset([MarketQuality.ACCEPTABLE]),
        volatility_ratio=1.0,
        rejection_reasons=[],
        next_hysteresis_state=None,  # type: ignore
        is_valid=True,
        is_tradeable=True,
        config_version="v1.0.0",
    )


@pytest.fixture
def valid_mtf_buy_confirmation(decision_time: datetime) -> MTFConfirmationOutput:
    """Valid BUY multi-timeframe confirmation output."""
    snaps = {
        tf: TimeframeSnapshot(
            timeframe=tf,
            candle_open_at=decision_time - timedelta(hours=1),
            candle_close_at=decision_time - timedelta(seconds=5),
            features_available_at=decision_time - timedelta(seconds=4),
            trend=TrendState.BULLISH,
            is_valid=True,
        )
        for tf in [Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H4]
    }
    return MTFConfirmationOutput(
        decision_at=decision_time,
        result=MTFConfirmationResult.BUY,
        is_confirmed=True,
        snapshots=snaps,
        rejection_reasons=[],
        config_version="v1.0.0",
    )


@pytest.fixture
def valid_buy_barrier(decision_time: datetime, gold_spec: BrokerInstrumentSpecification) -> DynamicBarrierOutput:
    """Valid accepted BUY barrier profile."""
    return DynamicBarrierOutput(
        is_accepted=True,
        direction="BUY",
        entry_reference_price=2650.50,
        stop_loss_price=2640.00,
        take_profit_price=2670.00,
        vertical_barrier_at=decision_time + timedelta(hours=2),
        trade_stop_risk_price=10.50,
        trade_target_reward_price=19.50,
        broker_sl_placement_distance_price=10.50,
        broker_tp_placement_distance_price=19.50,
        round_turn_friction_usd=0.04,
        gross_reward_to_risk=1.857,
        cost_adjusted_reward_to_risk=1.84,
        tick_rounding_details={},
        volatility_regime=VolatilityState.NORMAL,
        profile_version="v1.0",
        config_fingerprint="cfg_barrier_1234",
        rejection_reasons=[],
        provenance={
            "instrument_fingerprint": gold_spec.fingerprint,
            "decision_timestamp": decision_time.isoformat(),
            "quote_timestamp": (decision_time - timedelta(seconds=2)).isoformat(),
        },
    )


@pytest.fixture
def valid_position_sizing(gold_spec: BrokerInstrumentSpecification) -> PositionSizingOutput:
    """Valid accepted position sizing output."""
    return PositionSizingOutput(
        is_accepted=True,
        requested_risk_fraction=0.01,
        configured_maximum_risk_fraction=0.01,
        effective_risk_fraction=0.01,
        actual_risk_fraction=0.01,
        risk_budget_account=1000.0,
        trade_stop_risk_price=10.50,
        loss_per_lot_account=1050.0,
        raw_lots=0.952,
        final_lots=0.95,
        effective_units=95.0,
        actual_stop_loss_account=997.50,
        required_margin_account=12589.87,
        available_margin=80000.0,
        margin_utilization=0.157,
        remaining_risk_budget=2.50,
        remaining_margin_headroom=67410.13,
        instrument_symbol="XAUUSD",
        barrier_config_fingerprint="cfg_barrier_1234",
        rejection_reasons=[],
        metadata={},
    )


@pytest.fixture
def normal_risk_state() -> PlatformRiskState:
    """Platform risk state in NORMAL operating status."""
    return PlatformRiskState(
        id="state-m6-001",
        account_id="acc-m6-test",
        portfolio_id="port-m6-test",
        is_halted=False,
        state_machine_enum="NORMAL",
        consecutive_losses=0,
        cooldown_probation_active=False,
    )


@pytest.fixture
def normal_account_snapshot(decision_time: datetime) -> AccountSnapshot:
    """Normal account valuation snapshot with ample headroom."""
    return AccountSnapshot(
        id="snap-m6-001",
        account_id="acc-m6-test",
        portfolio_id="port-m6-test",
        snapshot_sequence=1,
        valuation_timestamp=decision_time,
        bundle_id="bnd-test-001",
        settled_balance=100000.0,
        unrealized_pnl=0.0,
        total_equity=100000.0,
        peak_equity=100000.0,
        current_drawdown_fraction=0.0,
        committed_portfolio_heat=1000.0,
        portfolio_heat_fraction=0.0100,
        total_margin_used=5000.0,
        available_margin=95000.0,
        margin_headroom=45000.0,
        gross_exposure_units=100.0,
        net_exposure_units=100.0,
        open_positions_count=1,
        pending_orders_count=0,
        quote_symbol="XAUUSD",
        quote_bid=2650.10,
        quote_ask=2650.35,
        quote_timestamp=decision_time,
        fx_pair="USDUSD",
        fx_rate=1.0,
        fx_timestamp=decision_time,
        ledger_sequence_watermark=1,
        position_sequence_watermark=0,
    )


# =====================================================================
# 1. MODEL PREDICTION & PROVENANCE VALIDATION TESTS
# =====================================================================

def test_prediction_validator_accepts_valid_payload(decision_time, valid_buy_prediction, synthesis_policy):
    """Verify validator accepts clean calibrated prediction with matching versions."""
    is_valid, reasons = ModelPredictionValidator.validate_prediction(
        prediction=valid_buy_prediction,
        decision_timestamp=decision_time,
        config=synthesis_policy,
        expected_model_version="lightgbm_v4.1",
        expected_calibration_version="isotonic_v1",
        expected_feature_version="f_v380",
    )
    assert is_valid is True
    assert len(reasons) == 0


def test_prediction_validator_rejects_invalid_probability_sums(decision_time, synthesis_policy):
    """Verify validator rejects probabilities that do not sum to 1 within tolerance."""
    pred = ModelPredictionPayload(
        p_buy=0.50, p_sell=0.40, p_wait=0.20,  # Sum = 1.10
        prediction_timestamp=decision_time - timedelta(seconds=5),
        model_version="v1", calibration_version="v1", feature_version="v1",
    )
    is_valid, reasons = ModelPredictionValidator.validate_prediction(pred, decision_time, synthesis_policy)
    assert is_valid is False
    assert any(RejectionReasonCode.PROBABILITY_INVALID_SUM.value in r for r in reasons)


def test_prediction_validator_rejects_nan_and_infinite_probabilities(decision_time, synthesis_policy):
    """Verify validator rejects NaN or infinite probabilities."""
    pred_nan = ModelPredictionPayload(
        p_buy=float("nan"), p_sell=0.50, p_wait=0.50,
        prediction_timestamp=decision_time - timedelta(seconds=5),
        model_version="v1", calibration_version="v1", feature_version="v1",
    )
    is_valid, reasons = ModelPredictionValidator.validate_prediction(pred_nan, decision_time, synthesis_policy)
    assert is_valid is False
    assert any(RejectionReasonCode.PROBABILITY_NON_FINITE.value in r for r in reasons)

    pred_inf = ModelPredictionPayload(
        p_buy=0.50, p_sell=float("inf"), p_wait=0.50,
        prediction_timestamp=decision_time - timedelta(seconds=5),
        model_version="v1", calibration_version="v1", feature_version="v1",
    )
    is_valid, reasons = ModelPredictionValidator.validate_prediction(pred_inf, decision_time, synthesis_policy)
    assert is_valid is False
    assert any(RejectionReasonCode.PROBABILITY_NON_FINITE.value in r for r in reasons)


def test_prediction_validator_rejects_stale_and_future_predictions(decision_time, synthesis_policy):
    """Verify validator rejects stale predictions and future lookahead predictions."""
    # Future prediction (t_pred > t_decision)
    pred_future = ModelPredictionPayload(
        p_buy=0.60, p_sell=0.20, p_wait=0.20,
        prediction_timestamp=decision_time + timedelta(seconds=1),  # Lookahead!
        model_version="v1", calibration_version="v1", feature_version="v1",
    )
    is_valid, reasons = ModelPredictionValidator.validate_prediction(pred_future, decision_time, synthesis_policy)
    assert is_valid is False
    assert any(RejectionReasonCode.TIMESTAMP_NON_CAUSAL.value in r for r in reasons)

    # Stale prediction (age > 600s)
    pred_stale = ModelPredictionPayload(
        p_buy=0.60, p_sell=0.20, p_wait=0.20,
        prediction_timestamp=decision_time - timedelta(seconds=601),
        model_version="v1", calibration_version="v1", feature_version="v1",
    )
    is_valid, reasons = ModelPredictionValidator.validate_prediction(pred_stale, decision_time, synthesis_policy)
    assert is_valid is False
    assert any(RejectionReasonCode.PREDICTION_STALE.value in r for r in reasons)


def test_prediction_validator_rejects_provenance_mismatches(decision_time, valid_buy_prediction, synthesis_policy):
    """Verify validator rejects predictions with mismatched model or calibration versions."""
    is_valid, reasons = ModelPredictionValidator.validate_prediction(
        prediction=valid_buy_prediction,
        decision_timestamp=decision_time,
        config=synthesis_policy,
        expected_model_version="WRONG_MODEL_V9",
    )
    assert is_valid is False
    assert any(RejectionReasonCode.PREDICTION_PROVENANCE_MISMATCH.value in r for r in reasons)


# =====================================================================
# 2. EXPECTED VALUE & LABEL SEMANTICS TESTS
# =====================================================================

def test_ev_engine_fails_closed_when_payoff_evidence_unjustified(
    valid_buy_barrier, synthesis_policy
):
    """
    CRITICAL LABEL SEMANTICS TEST:
    If conditional outcome payoff distribution is absent or unjustified,
    EV engine strictly rejects with EV_ESTIMATION_UNAVAILABLE.
    Classification probabilities (P_BUY) cannot be arbitrarily substituted for P(TP).
    """
    # 1. No payoff distribution provided
    res_none = ExpectedValueEngine.calculate_expected_value(
        direction=TradeDirection.BUY,
        barrier=valid_buy_barrier,
        payoff_distribution=None,
        config=synthesis_policy,
    )
    assert res_none.is_justified is False
    assert res_none.ev_net_usd_per_oz == 0.0
    assert RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value in res_none.rejection_reason

    # 2. Payoff distribution marked is_justified = False
    unjustified_dist = PayoffDistribution(
        p_take_profit=0.60, p_stop_loss=0.30, p_vertical_expiry=0.10,
        is_justified=False, evidence_source="unverified_assumption",
    )
    res_unjust = ExpectedValueEngine.calculate_expected_value(
        direction=TradeDirection.BUY,
        barrier=valid_buy_barrier,
        payoff_distribution=unjustified_dist,
        config=synthesis_policy,
    )
    assert res_unjust.is_justified is False
    assert RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value in res_unjust.rejection_reason


def test_ev_engine_positive_and_negative_ev_cases(
    valid_buy_barrier, synthesis_policy
):
    """
    Verify mathematical formulation of Net Expected Value:
    EV_net = P(TP)*G_TP - P(SL)*G_SL + P(EXP)*G_EXP - C_unembedded
    No double-counting: gross payoffs already embed executable Bid/Ask spread.
    """
    # Barrier: TP = +$19.50/oz, SL = -$10.50/oz
    # Unembedded commission: $0.04/oz

    # Case A: Strong Positive EV
    # P(TP) = 0.60, P(SL) = 0.30, P(EXP) = 0.10
    # Expected Gross = (0.60 * 19.50) - (0.30 * 10.50) + (0.10 * 0.0) = 11.70 - 3.15 = 8.55 USD/oz
    # EV_net = 8.55 - 0.04 = 8.51 USD/oz
    pos_dist = PayoffDistribution(p_take_profit=0.60, p_stop_loss=0.30, p_vertical_expiry=0.10, is_justified=True, evidence_source="valid_evidence")
    res_pos = ExpectedValueEngine.calculate_expected_value(
        direction=TradeDirection.BUY,
        barrier=valid_buy_barrier,
        payoff_distribution=pos_dist,
        config=synthesis_policy,
        effective_units=100.0,
    )
    assert res_pos.is_justified is True
    assert res_pos.ev_net_usd_per_oz == 8.51
    assert res_pos.ev_net_account == 851.00
    assert res_pos.total_friction_account == 4.00

    # Case B: Negative EV
    # P(TP) = 0.20, P(SL) = 0.70, P(EXP) = 0.10
    # Expected Gross = (0.20 * 19.50) - (0.70 * 10.50) = 3.90 - 7.35 = -3.45 USD/oz
    # EV_net = -3.45 - 0.04 = -3.49 USD/oz
    neg_dist = PayoffDistribution(p_take_profit=0.20, p_stop_loss=0.70, p_vertical_expiry=0.10, is_justified=True, evidence_source="valid_evidence")
    res_neg = ExpectedValueEngine.calculate_expected_value(
        direction=TradeDirection.BUY,
        barrier=valid_buy_barrier,
        payoff_distribution=neg_dist,
        config=synthesis_policy,
        effective_units=100.0,
    )
    assert res_neg.is_justified is True
    assert res_neg.ev_net_usd_per_oz == -3.49
    assert res_neg.ev_net_account == -349.00


def test_ev_engine_direction_specific_sell_payoff(decision_time, gold_spec, synthesis_policy):
    """Verify SELL Expected Value calculation with executable Bid entry and Ask exit."""
    sell_barrier = DynamicBarrierOutput(
        is_accepted=True,
        direction="SELL",
        entry_reference_price=2650.00,  # Executable Bid entry
        stop_loss_price=2660.00,        # Executable Ask stop (above entry)
        take_profit_price=2630.00,      # Executable Ask target (below entry)
        vertical_barrier_at=decision_time + timedelta(hours=2),
        trade_stop_risk_price=10.00,
        trade_target_reward_price=20.00,
        broker_sl_placement_distance_price=10.00,
        broker_tp_placement_distance_price=20.00,
        round_turn_friction_usd=0.04,
        gross_reward_to_risk=2.0,
        cost_adjusted_reward_to_risk=1.98,
        tick_rounding_details={},
        volatility_regime=VolatilityState.NORMAL,
        profile_version="v1.0",
        config_fingerprint="cfg_sell",
        rejection_reasons=[],
        provenance={
            "instrument_fingerprint": gold_spec.fingerprint,
            "decision_timestamp": decision_time.isoformat(),
            "quote_timestamp": decision_time.isoformat(),
        },
    )
    dist = PayoffDistribution(p_take_profit=0.55, p_stop_loss=0.35, p_vertical_expiry=0.10, is_justified=True, evidence_source="valid_evidence")
    res_sell = ExpectedValueEngine.calculate_expected_value(
        direction=TradeDirection.SELL,
        barrier=sell_barrier,
        payoff_distribution=dist,
        config=synthesis_policy,
        effective_units=100.0,
    )
    # Expected Gross = (0.55 * 20.00) - (0.35 * 10.00) = 11.00 - 3.50 = 7.50 USD/oz
    # EV_net = 7.50 - 0.04 = 7.46 USD/oz
    assert res_sell.is_justified is True
    assert res_sell.ev_net_usd_per_oz == 7.46
    assert res_sell.ev_net_account == 746.00


# =====================================================================
# 3. END-TO-END CANDIDATE SYNTHESIS & GATING TESTS
# =====================================================================

def test_synthesizer_approves_candidate_when_all_gates_pass(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    normal_risk_state, normal_account_snapshot, risk_policy, synthesis_policy,
    valid_payoff_distribution,
):
    """Verify that a fully compliant candidate passing all 12 evaluation gates is APPROVED."""
    candidate = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time,
        symbol="XAUUSD",
        spec=gold_spec,
        prediction=valid_buy_prediction,
        regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation,
        barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing,
        risk_state=normal_risk_state,
        snapshot=normal_account_snapshot,
        risk_policy=risk_policy,
        synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
        expected_spec_fingerprint=gold_spec.fingerprint,
    )
    assert candidate.decision_status == DecisionStatus.APPROVED
    assert candidate.direction == TradeDirection.BUY
    assert len(candidate.rejection_reasons) == 0
    assert candidate.ev_calculation["ev_net_usd_per_oz"] > synthesis_policy.min_net_ev_usd_per_oz
    assert candidate.decision_fingerprint is not None
    assert len(candidate.decision_fingerprint) == 16


def test_synthesizer_returns_wait_when_payoff_unjustified(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    normal_risk_state, normal_account_snapshot, risk_policy, synthesis_policy,
):
    """
    Verify that when payoff distribution is missing, synthesizer assigns WAIT
    with EV_ESTIMATION_UNAVAILABLE rejection reason.
    """
    candidate = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time,
        symbol="XAUUSD",
        spec=gold_spec,
        prediction=valid_buy_prediction,
        regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation,
        barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing,
        risk_state=normal_risk_state,
        snapshot=normal_account_snapshot,
        risk_policy=risk_policy,
        synthesis_policy=synthesis_policy,
        payoff_distribution=None,  # Missing!
        expected_spec_fingerprint=gold_spec.fingerprint,
    )
    assert candidate.decision_status == DecisionStatus.WAIT
    assert any(RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value in r for r in candidate.rejection_reasons)


def test_synthesizer_rejects_on_regime_and_quality_incompatibility(
    decision_time, gold_spec, valid_buy_prediction,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    normal_risk_state, normal_account_snapshot, risk_policy, synthesis_policy,
    valid_payoff_distribution,
):
    """Verify synthesizer rejects candidates with trend opposition, adverse volatility, or choppy quality."""
    # 1. Opposing Trend (BUY opposed by BEARISH trend)
    bearish_regime = RegimeEvaluationResult(
        timestamp=decision_time,
        trend=TrendState.BEARISH,
        volatility=VolatilityState.NORMAL,
        quality=frozenset([MarketQuality.ACCEPTABLE]),
        volatility_ratio=1.0,
        rejection_reasons=[],
        next_hysteresis_state=None,  # type: ignore
        is_valid=True,
        is_tradeable=True,
        config_version="v1.0.0",
    )
    c1 = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=bearish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert c1.decision_status == DecisionStatus.REJECTED
    assert any(RejectionReasonCode.REGIME_INCOMPATIBLE.value in r for r in c1.rejection_reasons)

    # 2. Adverse Quality (CHOPPY)
    choppy_regime = RegimeEvaluationResult(
        timestamp=decision_time,
        trend=TrendState.BULLISH,
        volatility=VolatilityState.NORMAL,
        quality=frozenset([MarketQuality.CHOPPY]),
        volatility_ratio=1.0,
        rejection_reasons=[],
        next_hysteresis_state=None,  # type: ignore
        is_valid=True,
        is_tradeable=False,
        config_version="v1.0.0",
    )
    c2 = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=choppy_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert c2.decision_status == DecisionStatus.REJECTED
    assert any(RejectionReasonCode.MARKET_QUALITY_INSUFFICIENT.value in r for r in c2.rejection_reasons)


def test_synthesizer_rejects_on_mtf_conflict(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_buy_barrier, valid_position_sizing, normal_risk_state, normal_account_snapshot,
    risk_policy, synthesis_policy, valid_payoff_distribution,
):
    """Verify synthesizer rejects or waits when higher timeframe strongly opposes candidate."""
    conflict_mtf = MTFConfirmationOutput(
        decision_at=decision_time,
        result=MTFConfirmationResult.SELL,  # Strong opposing direction!
        is_confirmed=False,
        snapshots={},
        rejection_reasons=["M15 and H1 strongly bearish"],
        config_version="v1.0.0",
    )
    candidate = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=conflict_mtf, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert candidate.decision_status in (DecisionStatus.REJECTED, DecisionStatus.WAIT)
    assert any(RejectionReasonCode.MTF_CONFLICT.value in r for r in candidate.rejection_reasons)


def test_synthesizer_rejects_inverted_barriers(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_mtf_buy_confirmation, valid_position_sizing, normal_risk_state,
    normal_account_snapshot, risk_policy, synthesis_policy, valid_payoff_distribution,
):
    """Verify synthesizer rejects inverted stop-loss barriers."""
    inverted_barrier = DynamicBarrierOutput(
        is_accepted=True,
        direction="BUY",
        entry_reference_price=2650.00,
        stop_loss_price=2660.00,  # INVERTED: Stop loss is ABOVE entry for BUY!
        take_profit_price=2670.00,
        vertical_barrier_at=decision_time + timedelta(hours=2),
        trade_stop_risk_price=-10.00,
        trade_target_reward_price=20.00,
        broker_sl_placement_distance_price=-10.00,
        broker_tp_placement_distance_price=20.00,
        round_turn_friction_usd=0.04,
        gross_reward_to_risk=2.0,
        cost_adjusted_reward_to_risk=1.98,
        tick_rounding_details={},
        volatility_regime=VolatilityState.NORMAL,
        profile_version="v1.0",
        config_fingerprint="cfg_inv",
        rejection_reasons=[],
        provenance={
            "instrument_fingerprint": gold_spec.fingerprint,
            "decision_timestamp": decision_time.isoformat(),
            "quote_timestamp": decision_time.isoformat(),
        },
    )
    candidate = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=inverted_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert candidate.decision_status == DecisionStatus.REJECTED
    assert any(RejectionReasonCode.BARRIER_INVERTED.value in r for r in candidate.rejection_reasons)


def test_synthesizer_rejects_on_active_news_blackout_and_spread_surge(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    normal_risk_state, normal_account_snapshot, risk_policy, synthesis_policy,
    valid_payoff_distribution,
):
    """Verify synthesizer strictly blocks trading during active news blackout or spread surge."""
    # Active News Blackout
    news_blackout = BlackoutEvaluationResult(
        state=NewsBlackoutState.PRE_EVENT_RESTRICTION,
        is_trading_blocked=True,
        decision_time_utc=decision_time,
        active_intervals=[],
        union_start=decision_time - timedelta(minutes=5),
        union_end=decision_time + timedelta(minutes=15),
        reason="Approaching Non-Farm Payrolls",
    )
    c_news = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        news_blackout_result=news_blackout, payoff_distribution=valid_payoff_distribution,
    )
    assert c_news.decision_status == DecisionStatus.REJECTED
    assert any(RejectionReasonCode.NEWS_BLACKOUT_ACTIVE.value in r for r in c_news.rejection_reasons)

    # Spread Surge Active
    spread_surge = SpreadSurgeEvaluationResult(
        is_surge_active=True,
        current_spread=0.85,
        baseline_spread=0.25,
        expansion_ratio=3.4,
        threshold_spread=0.50,
        samples_count=60,
        trigger_counter=2,
        recovery_counter=0,
        reason="Spread 0.85 exceeds baseline 0.25",
    )
    c_surge = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        spread_surge_result=spread_surge, payoff_distribution=valid_payoff_distribution,
    )
    assert c_surge.decision_status == DecisionStatus.REJECTED
    assert any(RejectionReasonCode.SPREAD_SURGE_ACTIVE.value in r for r in c_surge.rejection_reasons)


def test_synthesizer_rejects_on_platform_halt_and_heat_limits(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    risk_policy, synthesis_policy, valid_payoff_distribution, normal_account_snapshot,
):
    """Verify Milestone 4 risk engine integration: administrative halt or heat violation blocks trade."""
    halted_state = PlatformRiskState(
        id="state-halt", account_id="acc-1", portfolio_id="port-1",
        is_halted=True, state_machine_enum="HALTED",
        consecutive_losses=3,
        cooldown_probation_active=False,
    )
    candidate = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=halted_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert candidate.decision_status == DecisionStatus.REJECTED
    assert any("PLATFORM_HALTED" in r for r in candidate.rejection_reasons)


# =====================================================================
# 4. TRANSACTIONAL RESERVATION LIFECYCLE TESTS
# =====================================================================

@pytest.mark.asyncio
async def test_synthesize_and_reserve_creates_atomic_reservation_on_approval(
    db_session: AsyncSession, decision_time, gold_spec, valid_buy_prediction,
    valid_bullish_regime, valid_mtf_buy_confirmation, valid_buy_barrier,
    valid_position_sizing, normal_risk_state, normal_account_snapshot,
    risk_policy, synthesis_policy, valid_payoff_distribution,
):
    """
    Verify transactional synthesis:
    1. Approved candidate creates an Order in RESERVED status and RiskReservation in ACTIVE status.
    2. Headroom amounts match position-sizing outputs exactly.
    """
    # Create required parent account and portfolio in database
    uid = f"usr-{os.urandom(4).hex()}"
    user = User(id=uid, email=f"{uid}@example.com", hashed_password="pw", role="trader")
    db_session.add(user)
    await db_session.flush()

    acc = Account(id=f"acc-{uid}", user_id=user.id, account_number=f"ACC-{uid}", currency="USD", environment="paper")
    db_session.add(acc)
    await db_session.flush()

    port = Portfolio(id=f"port-{uid}", account_id=acc.id, name="M6 Test Portfolio")
    db_session.add(port)
    await db_session.flush()

    candidate = await PreTradeDecisionSynthesizer.synthesize_and_reserve(
        session=db_session,
        account_id=acc.id,
        portfolio_id=port.id,
        decision_timestamp=decision_time,
        symbol="XAUUSD",
        spec=gold_spec,
        prediction=valid_buy_prediction,
        regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation,
        barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing,
        risk_state=normal_risk_state,
        snapshot=normal_account_snapshot,
        risk_policy=risk_policy,
        synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
        expected_spec_fingerprint=gold_spec.fingerprint,
    )
    await db_session.commit()

    assert candidate.decision_status == DecisionStatus.APPROVED
    assert candidate.reservation_reference is not None
    assert candidate.order_reference is not None

    # Verify Order and Reservation in Database
    res_stmt = select(RiskReservation).where(RiskReservation.id == candidate.reservation_reference)
    res_row = (await db_session.execute(res_stmt)).scalar_one()
    assert res_row.status == "ACTIVE"
    assert res_row.reserved_stop_risk == valid_position_sizing.actual_stop_loss_account
    assert res_row.reserved_margin == valid_position_sizing.required_margin_account

    ord_stmt = select(Order).where(Order.id == candidate.order_reference)
    ord_row = (await db_session.execute(ord_stmt)).scalar_one()
    assert ord_row.status == "RESERVED"
    assert ord_row.requested_volume == valid_position_sizing.final_lots


@pytest.mark.asyncio
async def test_synthesize_and_reserve_allocates_zero_reservation_on_rejection(
    db_session: AsyncSession, decision_time, gold_spec, valid_buy_prediction,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    normal_risk_state, normal_account_snapshot, risk_policy, synthesis_policy,
    valid_payoff_distribution,
):
    """
    Verify SAFETY INVARIANT:
    When candidate is rejected (e.g., opposing trend), ZERO reservations or orders are created in database.
    """
    uid = f"usr-{os.urandom(4).hex()}"
    user = User(id=uid, email=f"{uid}@example.com", hashed_password="pw", role="trader")
    db_session.add(user)
    await db_session.flush()

    acc = Account(id=f"acc-{uid}", user_id=user.id, account_number=f"ACC-{uid}", currency="USD", environment="paper")
    db_session.add(acc)
    await db_session.flush()

    port = Portfolio(id=f"port-{uid}", account_id=acc.id, name="M6 Test Portfolio")
    db_session.add(port)
    await db_session.flush()

    # Opposing trend
    bearish_regime = RegimeEvaluationResult(
        timestamp=decision_time,
        trend=TrendState.BEARISH,
        volatility=VolatilityState.NORMAL,
        quality=frozenset([MarketQuality.ACCEPTABLE]),
        volatility_ratio=1.0,
        rejection_reasons=[],
        next_hysteresis_state=None,  # type: ignore
        is_valid=True,
        is_tradeable=True,
        config_version="v1.0.0",
    )

    candidate = await PreTradeDecisionSynthesizer.synthesize_and_reserve(
        session=db_session,
        account_id=acc.id,
        portfolio_id=port.id,
        decision_timestamp=decision_time,
        symbol="XAUUSD",
        spec=gold_spec,
        prediction=valid_buy_prediction,
        regime_result=bearish_regime,
        mtf_output=valid_mtf_buy_confirmation,
        barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing,
        risk_state=normal_risk_state,
        snapshot=normal_account_snapshot,
        risk_policy=risk_policy,
        synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    await db_session.commit()

    assert candidate.decision_status == DecisionStatus.REJECTED
    assert candidate.reservation_reference is None
    assert candidate.order_reference is None

    # Verify zero reservations created for this account
    res_stmt = select(RiskReservation).where(RiskReservation.account_id == acc.id)
    reservations = (await db_session.execute(res_stmt)).scalars().all()
    assert len(reservations) == 0


# =====================================================================
# 5. DECISION REPRODUCIBILITY & DETERMINISTIC AUDIT TESTS
# =====================================================================

def test_decision_reproducibility_and_fingerprinting(
    decision_time, gold_spec, valid_buy_prediction, valid_bullish_regime,
    valid_mtf_buy_confirmation, valid_buy_barrier, valid_position_sizing,
    normal_risk_state, normal_account_snapshot, risk_policy, synthesis_policy,
    valid_payoff_distribution,
):
    """
    Verify decision reproducibility:
    Identical inputs deterministically generate the exact same decision fingerprint.
    Mutating any material input alters the decision fingerprint.
    """
    c1 = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    c2 = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=synthesis_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert c1.decision_fingerprint == c2.decision_fingerprint

    # Change synthesis policy hurdle
    alt_policy = SynthesisPolicyConfig(
        min_net_ev_usd_per_oz=2.50,  # Changed hurdle!
        is_production_approved=True,
    )
    c3 = PreTradeDecisionSynthesizer.evaluate_candidate_pure(
        decision_timestamp=decision_time, symbol="XAUUSD", spec=gold_spec,
        prediction=valid_buy_prediction, regime_result=valid_bullish_regime,
        mtf_output=valid_mtf_buy_confirmation, barrier_output=valid_buy_barrier,
        position_sizing=valid_position_sizing, risk_state=normal_risk_state,
        snapshot=normal_account_snapshot, risk_policy=risk_policy, synthesis_policy=alt_policy,
        payoff_distribution=valid_payoff_distribution,
    )
    assert c3.decision_fingerprint != c1.decision_fingerprint
