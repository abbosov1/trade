from datetime import datetime, timedelta, timezone
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.models.lifecycle import SignalLifecycle, SignalLifecycleEvent
from backend.app.models.user import User
from backend.app.quant.lifecycle.models import LifecycleState, ResolutionMethod
from backend.app.quant.lifecycle.service import SignalLifecycleService
from backend.app.quant.synthesis.models import (
    DecisionStatus,
    TradeDecisionCandidate,
    TradeDirection,
)


def create_sample_candidate(
    status: DecisionStatus = DecisionStatus.APPROVED,
    direction: TradeDirection = TradeDirection.BUY,
    entry: float = 2650.0,
    tp: float = 2665.0,
    sl: float = 2640.0,
) -> TradeDecisionCandidate:
    now = datetime(2026, 2, 10, 14, 0, tzinfo=timezone.utc)
    return TradeDecisionCandidate(
        decision_id="dec_sample_123",
        symbol="XAUUSD",
        decision_timestamp=now,
        decision_status=status,
        direction=direction,
        rejection_reasons=[],
        model_probabilities={"p_buy": 0.65, "p_sell": 0.15, "p_wait": 0.20},
        model_provenance={"model_version": "lightgbm_v4.1", "calibration_version": "isotonic_v1"},
        regime_info={"trend": "BULLISH", "volatility": "NORMAL"},
        mtf_confirmation={"result": "BUY"},
        news_restriction_status={"state": "OUTSIDE_BLACKOUT", "is_trading_blocked": False},
        spread_surge_status={"is_surge_active": False},
        barrier_details={
            "entry_reference_price": entry,
            "take_profit_price": tp,
            "stop_loss_price": sl,
            "cost_adjusted_reward_to_risk": 1.5,
            "fingerprint": "barrier_fp_123",
        },
        ev_calculation={"net_ev_usd_per_oz": 1.50, "is_justified": True},
        position_sizing={"volume_lots": 1.0},
        risk_engine_result={"is_halted": False},
        instrument_fingerprint="inst_fp_123",
        configuration_fingerprint="cfg_fp_123",
        decision_fingerprint="dec_fp_12345678",
        reservation_reference="res_mock_123",
    )


@pytest.mark.asyncio
async def test_lifecycle_pending_creation_and_wait_rejection(db_session: AsyncSession):
    """Verify lifecycle record is created in PENDING state for APPROVED candidate, rejected for WAIT."""
    approved_cand = create_sample_candidate(status=DecisionStatus.APPROVED, direction=TradeDirection.BUY)
    lifecycle = await SignalLifecycleService.create_lifecycle_from_candidate(db_session, approved_cand)

    assert lifecycle.state == LifecycleState.PENDING.value
    assert lifecycle.symbol == "XAUUSD"
    assert lifecycle.direction == "BUY"
    assert lifecycle.entry_reference_price == 2650.0
    assert lifecycle.take_profit_price == 2665.0
    assert lifecycle.stop_loss_price == 2640.0
    assert lifecycle.reservation_id == "res_mock_123"

    # Verify WAIT candidate is rejected
    wait_cand = create_sample_candidate(status=DecisionStatus.WAIT, direction=TradeDirection.WAIT)
    with pytest.raises(ValueError, match="Only APPROVED candidates are admitted"):
        await SignalLifecycleService.create_lifecycle_from_candidate(db_session, wait_cand)


@pytest.mark.asyncio
async def test_buy_lifecycle_activation_and_hit_tp(db_session: AsyncSession):
    """Verify BUY lifecycle activates at Ask and reaches HIT_TP on executable Bid."""
    cand = create_sample_candidate(status=DecisionStatus.APPROVED, direction=TradeDirection.BUY, entry=2650.0, tp=2665.0, sl=2640.0)
    lf = await SignalLifecycleService.create_lifecycle_from_candidate(db_session, cand)

    t1 = datetime(2026, 2, 10, 14, 1, tzinfo=timezone.utc)
    # Simulated BUY entry activates at Ask
    lf = await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2649.80, ask=2650.05, observation_time=t1)
    assert lf.state == LifecycleState.ACTIVE.value
    assert lf.activation_price == 2650.05
    assert lf.activated_at == t1

    # Quote reaches TP on Bid side (Bid >= 2665.0)
    t2 = datetime(2026, 2, 10, 14, 5, tzinfo=timezone.utc)
    lf = await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2665.20, ask=2665.45, observation_time=t2)
    assert lf.state == LifecycleState.HIT_TP.value
    assert lf.exit_price == 2665.20
    assert lf.resolution_method == ResolutionMethod.EXACT_QUOTE.value

    # Idempotent: subsequent observations do not alter terminal state
    t3 = datetime(2026, 2, 10, 14, 6, tzinfo=timezone.utc)
    lf_idem = await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2635.0, ask=2635.25, observation_time=t3)
    assert lf_idem.state == LifecycleState.HIT_TP.value
    assert lf_idem.exit_price == 2665.20


@pytest.mark.asyncio
async def test_sell_lifecycle_activation_and_hit_sl(db_session: AsyncSession):
    """Verify SELL lifecycle activates at Bid and reaches HIT_SL on executable Ask."""
    cand = create_sample_candidate(status=DecisionStatus.APPROVED, direction=TradeDirection.SELL, entry=2650.0, tp=2635.0, sl=2660.0)
    lf = await SignalLifecycleService.create_lifecycle_from_candidate(db_session, cand)

    t1 = datetime(2026, 2, 10, 14, 1, tzinfo=timezone.utc)
    # SELL activates at Bid
    lf = await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2649.90, ask=2650.15, observation_time=t1)
    assert lf.state == LifecycleState.ACTIVE.value
    assert lf.activation_price == 2649.90

    # SELL stop touched when Ask >= 2660.0
    t2 = datetime(2026, 2, 10, 14, 8, tzinfo=timezone.utc)
    lf = await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2659.80, ask=2660.10, observation_time=t2)
    assert lf.state == LifecycleState.HIT_SL.value
    assert lf.exit_price == 2660.10


@pytest.mark.asyncio
async def test_ambiguous_bar_resolves_conservative_stop_first(db_session: AsyncSession):
    """
    Verify ambiguous bar where both TP and SL are touched resolves conservatively
    to HIT_SL. Never assumes the profitable outcome.
    """
    cand = create_sample_candidate(status=DecisionStatus.APPROVED, direction=TradeDirection.BUY, entry=2650.0, tp=2665.0, sl=2640.0)
    lf = await SignalLifecycleService.create_lifecycle_from_candidate(db_session, cand)

    t1 = datetime(2026, 2, 10, 14, 1, tzinfo=timezone.utc)
    lf = await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2649.9, ask=2650.1, observation_time=t1)
    assert lf.state == LifecycleState.ACTIVE.value

    # Bar touches both TP (High 2670 >= 2665) and SL (Low 2635 <= 2640)
    t2 = datetime(2026, 2, 10, 14, 5, tzinfo=timezone.utc)
    lf_ambig = await SignalLifecycleService.process_bar_observation(
        db_session,
        lf.id,
        high=2670.0,
        low=2635.0,
        close=2660.0,
        observation_time=t2,
    )
    assert lf_ambig.state == LifecycleState.HIT_SL.value
    assert lf_ambig.resolution_method == ResolutionMethod.BAR_CONSERVATIVE_STOP_FIRST.value
    assert "Ambiguous same-bar touch" in lf_ambig.terminal_reason


@pytest.mark.asyncio
async def test_vertical_horizon_expiry(db_session: AsyncSession):
    """Verify active lifecycle transitions to EXPIRED when vertical time horizon is reached."""
    cand = create_sample_candidate(status=DecisionStatus.APPROVED, direction=TradeDirection.BUY)
    lf = await SignalLifecycleService.create_lifecycle_from_candidate(db_session, cand)

    t1 = datetime(2026, 2, 10, 14, 1, tzinfo=timezone.utc)
    await SignalLifecycleService.process_quote_observation(db_session, lf.id, bid=2649.9, ask=2650.1, observation_time=t1)

    t2 = datetime(2026, 2, 10, 15, 0, tzinfo=timezone.utc)
    lf_exp = await SignalLifecycleService.process_bar_observation(
        db_session,
        lf.id,
        high=2655.0,
        low=2645.0,
        close=2652.0,
        observation_time=t2,
        is_expired=True,
    )
    assert lf_exp.state == LifecycleState.EXPIRED.value
    assert lf_exp.exit_price == 2652.0
    assert lf_exp.resolution_method == ResolutionMethod.VERTICAL_HORIZON_EXPIRY.value


@pytest.mark.asyncio
async def test_lifecycle_rest_api_endpoints(client: AsyncClient, trader_auth_headers: dict, db_session: AsyncSession):
    """Verify lifecycle query endpoints with filters and event transition history."""
    cand = create_sample_candidate(status=DecisionStatus.APPROVED, direction=TradeDirection.BUY)
    lf = await SignalLifecycleService.create_lifecycle_from_candidate(db_session, cand)

    # 1. Unauthenticated request rejected (401)
    unauth_res = await client.get("/api/v1/lifecycle")
    assert unauth_res.status_code == 401

    # 2. List lifecycles
    res = await client.get("/api/v1/lifecycle?symbol=XAUUSD", headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert len(data) >= 1
    assert data[0]["symbol"] == "XAUUSD"
    assert data[0]["is_simulation"] is True

    # 3. Get single lifecycle
    res_single = await client.get(f"/api/v1/lifecycle/{lf.id}", headers=trader_auth_headers)
    assert res_single.status_code == 200
    assert res_single.json()["id"] == lf.id

    # 4. Get events history
    res_events = await client.get(f"/api/v1/lifecycle/{lf.id}/events", headers=trader_auth_headers)
    assert res_events.status_code == 200
    events = res_events.json()
    assert len(events) >= 1
    assert events[0]["event_type"] == "LIFECYCLE_CREATED"
