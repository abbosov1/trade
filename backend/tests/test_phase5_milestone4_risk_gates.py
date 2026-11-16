"""
Phase 5 Milestone 4: Multi-Dimensional Risk Gates & Recovery State Synthetic Tests.
Tests:
- Per-trade risk budget, portfolio heat, symbol heat, margin headroom, gross and net exposure gates.
- Drawdown tiers (Tier 1, Tier 2, Tier 3 Halt).
- Volatility regime multipliers (ELEVATED, HIGH, EXTREME circuit breaker).
- Consecutive-loss cooldown and deadlock-free probationary recovery.
- Administrative halt persistence and audited recovery clearance.
- Fail-closed behavior on unapproved research policy configurations.
"""

from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.risk_state import AccountSnapshot, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, RiskStateEnum
from backend.app.quant.risk.risk_engine import (
    MultiDimensionalRiskEngine,
    RiskRejectionCode,
)
from backend.app.quant.risk.risk_policy import (
    RiskPolicyConfig,
    RiskPolicyConfigError,
)


@pytest_asyncio.fixture
async def setup_risk_engine_entities(db_session: AsyncSession):
    """Fixture creating user, account, portfolio, spec, policy, and snapshot."""
    user = User(
        email="risk_test@example.com",
        hashed_password="secret_pass_hash",
        role="trader",
        default_balance=100000.0,
        default_risk_pct=0.01,
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        user_id=user.id,
        account_number="ACC-RISK-001",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account)
    await db_session.flush()

    portfolio = Portfolio(
        account_id=account.id,
        name="Risk Engine Test Portfolio",
        max_heat_fraction=0.040000,
        max_gross_exposure_units=500.0,
        max_net_exposure_units=300.0,
        status="ACTIVE",
    )
    db_session.add(portfolio)
    await db_session.flush()

    spec = BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="MockBroker",
        server="DemoServer",
        retrieval_timestamp=datetime.now(timezone.utc),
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

    policy = RiskPolicyConfig()

    state = await PlatformRecoveryManager.get_or_create_state(
        db_session, account.id, portfolio.id
    )

    # Standard snapshot: Equity = 100,000 USD, Peak = 100,000 USD (0% DD), Headroom ample
    now_utc = datetime.now(timezone.utc)
    snapshot = AccountSnapshot(
        id="snap-test-01",
        account_id=account.id,
        portfolio_id=portfolio.id,
        snapshot_sequence=1,
        valuation_timestamp=now_utc,
        bundle_id="bundle-test-01",
        settled_balance=100000.0,
        unrealized_pnl=0.0,
        total_equity=100000.0,
        peak_equity=100000.0,
        current_drawdown_fraction=0.0000,
        committed_portfolio_heat=1000.0,  # 1.0% initial heat
        portfolio_heat_fraction=0.0100,
        total_margin_used=5000.0,
        available_margin=95000.0,
        margin_headroom=45000.0,          # 50% max = 50,000 - 5,000 = 45,000
        gross_exposure_units=100.0,
        net_exposure_units=100.0,
        open_positions_count=1,
        pending_orders_count=0,
        quote_symbol="XAUUSD",
        quote_bid=2650.00,
        quote_ask=2650.25,
        quote_timestamp=now_utc,
        fx_pair="USDUSD",
        fx_rate=1.0,
        fx_timestamp=now_utc,
        ledger_sequence_watermark=1,
        position_sequence_watermark=1,
    )
    db_session.add(snapshot)
    await db_session.flush()

    return user, account, portfolio, spec, policy, state, snapshot


@pytest.mark.asyncio
async def test_nominal_trade_risk_accepted(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """Verify nominal trade within budget, heat, margin, and exposure is accepted."""
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Proposed order: 0.5 lots, stop distance 10.0 USD (0.5 * 100 * 10 = 500 USD stop risk = 0.5% of 100k)
    res = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        side="BUY",
    )

    assert res.is_accepted is True
    assert len(res.rejection_reasons) == 0
    assert res.stop_risk_account == 500.00
    assert res.effective_risk_fraction == 0.0100


@pytest.mark.asyncio
async def test_per_trade_risk_budget_exceeded_rejected(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """Verify trade exceeding per-trade risk ceiling (1.0% = 1000 USD) is rejected."""
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Proposed order: 1.5 lots with 10.0 USD stop distance = 1500 USD stop risk (> 1000 budget)
    res = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=1.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        side="BUY",
    )

    assert res.is_accepted is False
    assert any(RiskRejectionCode.PER_TRADE_RISK_BUDGET_EXCEEDED.value in r for r in res.rejection_reasons)


@pytest.mark.asyncio
async def test_portfolio_heat_exceeded_rejected(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """Verify trade pushing total portfolio heat above 4.0% (4,000 USD) is rejected."""
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Set existing committed heat to 3,500 USD (3.5%)
    snapshot.committed_portfolio_heat = 3500.0
    snapshot.portfolio_heat_fraction = 0.0350

    # Proposed trade: 800 USD stop risk -> projected heat = 3500 + 800 = 4300 USD (4.3% > 4.0%)
    res = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.8,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        side="BUY",
    )

    assert res.is_accepted is False
    assert any(RiskRejectionCode.PORTFOLIO_HEAT_EXCEEDED.value in r for r in res.rejection_reasons)


@pytest.mark.asyncio
async def test_gross_and_net_exposure_headroom_gates(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """Verify gross (> 500 oz) and directional net (> 300 oz) exposure gates fail closed."""
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Current net exposure: 250 oz BUY
    snapshot.net_exposure_units = 250.0
    snapshot.gross_exposure_units = 250.0

    # Candidate BUY: 1.0 lot = 100 oz -> projected net = 350 oz (> 300 oz net ceiling)
    res_net = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=1.0,
        entry_price_target=2650.00,
        stop_loss_price=2645.00,
        side="BUY",
    )
    assert res_net.is_accepted is False
    assert any(RiskRejectionCode.NET_EXPOSURE_LIMIT_EXCEEDED.value in r for r in res_net.rejection_reasons)

    # Candidate SELL: 1.0 lot = 100 oz -> projected net = 250 - 100 = 150 oz (ok for net),
    # but test gross: current gross = 450 oz + 100 oz = 550 oz (> 500 oz gross ceiling)
    snapshot.gross_exposure_units = 450.0
    res_gross = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=1.0,
        entry_price_target=2650.00,
        stop_loss_price=2655.00,
        side="SELL",
    )
    assert res_gross.is_accepted is False
    assert any(RiskRejectionCode.GROSS_EXPOSURE_LIMIT_EXCEEDED.value in r for r in res_gross.rejection_reasons)


@pytest.mark.asyncio
async def test_drawdown_throttling_tiers(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """Verify drawdown multipliers: Tier 1 (0.50x), Tier 2 (0.25x), Tier 3 Halt (0.00x)."""
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Tier 0 (< 4% DD): Multiplier 1.00
    m0, t0 = MultiDimensionalRiskEngine.calculate_drawdown_multiplier(0.02, policy)
    assert m0 == 1.00 and t0 == 0

    # Tier 1 (5% DD): Multiplier 0.50
    m1, t1 = MultiDimensionalRiskEngine.calculate_drawdown_multiplier(0.05, policy)
    assert m1 == 0.50 and t1 == 1

    # Tier 2 (7% DD): Multiplier 0.25
    m2, t2 = MultiDimensionalRiskEngine.calculate_drawdown_multiplier(0.07, policy)
    assert m2 == 0.25 and t2 == 2

    # Tier 3 (8.5% DD): Multiplier 0.00 (Halt)
    m3, t3 = MultiDimensionalRiskEngine.calculate_drawdown_multiplier(0.085, policy)
    assert m3 == 0.00 and t3 == 3


@pytest.mark.asyncio
async def test_volatility_regime_multipliers():
    """Verify volatility multipliers: LOW (1.00), NORMAL (1.00), ELEVATED (0.75x), HIGH (0.50x), EXTREME (0.00x), and fail-closed on invalid/unknown."""
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("LOW") == 1.00
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("NORMAL") == 1.00
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("ELEVATED") == 0.75
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("HIGH") == 0.50
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("EXTREME") == 0.00
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("UNKNOWN") == 0.00
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("") == 0.00
    assert MultiDimensionalRiskEngine.calculate_volatility_multiplier("INVALID_REGIME") == 0.00


@pytest.mark.asyncio
async def test_streak_deadlock_resolution_and_probation_recovery(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """
    Verify complete deadlock-free streak recovery lifecycle:
    1. 3 consecutive losses -> COOLDOWN (m_streak = 0.00)
    2. Cooldown timer expires -> PROBATIONARY_RECOVERY with cooldown_probation_active=True (m_streak = 0.50)
    3. Probation trade evaluates positive risk budget (no deadlock!)
    4. Winning trade during probation advances clearance towards NORMAL
    """
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Record 3 consecutive losses
    await PlatformRecoveryManager.record_loss_streak_increment(db_session, account.id, portfolio.id, policy)
    await PlatformRecoveryManager.record_loss_streak_increment(db_session, account.id, portfolio.id, policy)
    await PlatformRecoveryManager.record_loss_streak_increment(db_session, account.id, portfolio.id, policy)

    assert state.state_machine_enum == RiskStateEnum.COOLDOWN.value
    assert state.consecutive_losses == 3
    assert state.cooldown_probation_active is False

    # During cooldown, streak multiplier is 0.00 -> trade rejected
    m_cooldown = MultiDimensionalRiskEngine.calculate_streak_multiplier(
        consecutive_losses=state.consecutive_losses,
        cooldown_probation_active=state.cooldown_probation_active,
        policy=policy,
    )
    assert m_cooldown == 0.00

    # Advance clock past 6-hour cooldown
    future_time = datetime.now(timezone.utc) + timedelta(hours=6, minutes=1)
    await PlatformRecoveryManager.evaluate_cooldown_expiration(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        current_time=future_time,
    )

    assert state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value
    assert state.cooldown_probation_active is True

    # In probationary recovery, streak multiplier evaluates to 0.50 (DEADLOCK RESOLVED!)
    m_probation = MultiDimensionalRiskEngine.calculate_streak_multiplier(
        consecutive_losses=state.consecutive_losses,
        cooldown_probation_active=state.cooldown_probation_active,
        policy=policy,
    )
    assert m_probation == 0.50

    # When no other positions are open, probationary trade can now evaluate successfully at 0.5% risk
    snapshot.open_positions_count = 0
    snapshot.committed_portfolio_heat = 0.0
    res_prob = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        side="BUY",
    )
    assert res_prob.is_accepted is True
    assert res_prob.effective_risk_fraction == 0.0050  # 0.5% risk ceiling in probation

    # Simulate 3 clean bars and 2 winning trades
    await PlatformRecoveryManager.record_clean_bar(db_session, account.id, portfolio.id, policy)
    await PlatformRecoveryManager.record_clean_bar(db_session, account.id, portfolio.id, policy)
    await PlatformRecoveryManager.record_clean_bar(db_session, account.id, portfolio.id, policy)

    await PlatformRecoveryManager.record_winning_trade(db_session, account.id, portfolio.id, policy)
    await PlatformRecoveryManager.record_winning_trade(db_session, account.id, portfolio.id, policy)

    # Full recovery to NORMAL
    assert state.state_machine_enum == RiskStateEnum.NORMAL.value
    assert state.consecutive_losses == 0
    assert state.cooldown_probation_active is False


@pytest.mark.asyncio
async def test_unapproved_research_hypotheses_fail_closed():
    """Verify that enabling unapproved research configurations raises RiskPolicyConfigError."""
    # 1. Unapproved adaptive volatility
    p1 = RiskPolicyConfig(enable_adaptive_intraday_volatility=True)
    with pytest.raises(RiskPolicyConfigError, match="Unapproved research hypothesis active"):
        p1.validate()

    # 2. Unapproved cross-pair correlation offset
    p2 = RiskPolicyConfig(enable_cross_pair_correlation_offset=True)
    with pytest.raises(RiskPolicyConfigError, match="Unapproved research hypothesis active"):
        p2.validate()

    # 3. Unapproved dynamic spread prediction
    p3 = RiskPolicyConfig(enable_dynamic_spread_prediction=True)
    with pytest.raises(RiskPolicyConfigError, match="Unapproved research hypothesis active"):
        p3.validate()


@pytest.mark.asyncio
async def test_administrative_halt_clearance_audit(
    db_session: AsyncSession,
    setup_risk_engine_entities,
):
    """Verify that permanent administrative halt can only be cleared with signed admin user and audit."""
    user, account, portfolio, spec, policy, state, snapshot = setup_risk_engine_entities

    # Trip administrative halt
    await PlatformRecoveryManager.trip_trigger(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        trigger_type="DAILY_ACCOUNTING_UNRECONCILED",
        severity="HALT",
        fault_domain="ACCOUNTING_CORRUPTION",
        reason="Daily balance discrepancy detected",
        is_administrative=True,
    )

    assert state.is_halted is True
    assert state.state_machine_enum == "HALTED"

    # Admin clearance
    cleared_state = await PlatformRecoveryManager.administrative_clear_halt(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        admin_username="chief_risk_officer",
        audit_reason="Reconciliation completed and signed off.",
    )

    assert cleared_state.is_halted is False
    assert cleared_state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value
    assert cleared_state.cooldown_probation_active is True
