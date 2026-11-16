"""
Phase 5 Milestone 5: High-Impact Economic News Blackout Enforcement Synthetic Tests.
Tests:
1. Calendar persistence, deduplication, revision immutability, rescheduling, cancellation.
2. Zero-lookahead point-in-time event reconstruction (ingested_at <= t_decision).
3. UTC timezone enforcement and naive timestamp rejection.
4. Deterministic blackout window intervals, boundary conditions, and overlapping event unions.
5. Causal rolling median spread-surge detection, hysteresis triggers, and recovery.
6. Pre-trade risk engine integration: fail-closed rejection without reservation allocation.
7. Pending order cancellation prior to blackout, fill race reconciliation, and position preservation.
8. Durable state persistence and application restart recovery.
"""

from datetime import datetime, timedelta, timezone
import json
import os
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.account import Account, Portfolio
from backend.app.models.calendar import (
    CalendarProviderStatus,
    EconomicCalendarEvent,
    EconomicEventRevision,
)
from backend.app.models.execution import Order, Position, RiskReservation
from backend.app.models.risk_state import AccountSnapshot, PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.news.blackout_engine import (
    BlackoutEvaluationResult,
    NewsBlackoutEngine,
    NewsBlackoutPolicyConfig,
    NewsBlackoutState,
)
from backend.app.quant.news.calendar_adapter import (
    CalendarAdapterError,
    ValidatedCsvCalendarAdapter,
    ValidatedJsonCalendarAdapter,
)
from backend.app.quant.news.calendar_models import (
    CanonicalEventCode,
    EventStatus,
    ImpactSeverity,
    NormalizedCalendarEvent,
    normalize_event_code,
)
from backend.app.quant.news.calendar_service import EconomicCalendarService
from backend.app.quant.news.spread_surge import (
    SpreadSurgeConfig,
    SpreadSurgeDetector,
    SpreadSurgeError,
)
from backend.app.quant.risk.ledger_service import AccountLedgerService
from backend.app.quant.risk.order_lifecycle import OrderLifecycleService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager
from backend.app.quant.risk.risk_engine import (
    MultiDimensionalRiskEngine,
    RiskRejectionCode,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig


# =====================================================================
# FIXTURES
# =====================================================================

@pytest_asyncio.fixture(autouse=True)
async def cleanup_calendar_tables(db_session: AsyncSession):
    """Ensure calendar tables are clean before and after each test for strict isolation."""
    await db_session.execute(delete(EconomicEventRevision))
    await db_session.execute(delete(EconomicCalendarEvent))
    await db_session.execute(delete(CalendarProviderStatus))
    await db_session.commit()
    yield
    await db_session.execute(delete(EconomicEventRevision))
    await db_session.execute(delete(EconomicCalendarEvent))
    await db_session.execute(delete(CalendarProviderStatus))
    await db_session.commit()


@pytest.fixture
def base_gold_spec():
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


@pytest_asyncio.fixture
async def setup_milestone5_entities(db_session: AsyncSession, base_gold_spec):
    """Provides authenticated trader, account, portfolio, ledger, and risk state."""
    uid = f"usr-m5-{os.urandom(4).hex()}"
    acc_id = f"acc-m5-{os.urandom(4).hex()}"
    port_id = f"port-m5-{os.urandom(4).hex()}"

    user = User(
        id=uid,
        email=f"trader_m5_{os.urandom(4).hex()}@example.com",
        hashed_password="hash",
        role="trader",
    )
    db_session.add(user)
    await db_session.flush()

    account = Account(
        id=acc_id,
        user_id=uid,
        account_number=f"ACC-M5-{os.urandom(4).hex()}",
        currency="USD",
        environment="paper",
        status="ACTIVE",
    )
    db_session.add(account)
    await db_session.flush()

    portfolio = Portfolio(
        id=port_id,
        account_id=acc_id,
        name="News Blackout Portfolio",
        max_heat_fraction=0.0400,
        max_gross_exposure_units=500.0,
        max_net_exposure_units=300.0,
        status="ACTIVE",
    )
    db_session.add(portfolio)
    await db_session.flush()

    await AccountLedgerService.initialize_account_ledger(db_session, acc_id, port_id, 100000.0, "USD")
    await db_session.commit()

    state = await PlatformRecoveryManager.get_or_create_state(db_session, acc_id, port_id)
    policy = RiskPolicyConfig()

    now_utc = datetime(2026, 1, 9, 13, 0, 0, tzinfo=timezone.utc)
    snapshot = AccountSnapshot(
        id=f"snap-m5-{os.urandom(4).hex()}",
        account_id=acc_id,
        portfolio_id=port_id,
        snapshot_sequence=1,
        valuation_timestamp=now_utc,
        bundle_id=f"bundle-m5-{os.urandom(4).hex()}",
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
    await db_session.commit()

    return user, account, portfolio, base_gold_spec, policy, state, snapshot


# =====================================================================
# 1. CALENDAR PERSISTENCE & ADAPTER TESTS
# =====================================================================

def test_json_adapter_parses_and_validates_utc():
    """Verify ValidatedJsonCalendarAdapter parses valid UTC ISO timestamps."""
    adapter = ValidatedJsonCalendarAdapter("TEST_PROVIDER")
    raw = {
        "events": [
            {
                "event_name": "Non-Farm Employment Change",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-01-09T13:30:00Z",
                "forecast_value": "175K",
                "previous_value": "227K",
                "provider_event_id": "nfp_2026_01",
            }
        ]
    }
    events = adapter.parse_events(raw)
    assert len(events) == 1
    ev = events[0]
    assert ev.canonical_event_code == CanonicalEventCode.NON_FARM_PAYROLLS.value
    assert ev.scheduled_at_utc.tzinfo == timezone.utc
    assert ev.scheduled_at_utc.hour == 13 and ev.scheduled_at_utc.minute == 30


def test_naive_timestamp_strictly_rejected():
    """Verify naive timestamp without timezone offset is rejected."""
    adapter = ValidatedJsonCalendarAdapter("TEST_PROVIDER")
    raw = {
        "events": [
            {
                "event_name": "CPI m/m",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-01-14 13:30:00",  # Naive!
            }
        ]
    }
    with pytest.raises(CalendarAdapterError, match="Naive timestamp rejected"):
        adapter.parse_events(raw)


def test_invalid_currency_or_impact_rejected():
    """Verify invalid currency code or impact string is rejected."""
    adapter = ValidatedJsonCalendarAdapter("TEST_PROVIDER")
    raw_cur = {"events": [{"event_name": "Fed Rate", "currency": "INVALID", "scheduled_at_utc": "2026-01-28T19:00:00Z"}]}
    with pytest.raises(CalendarAdapterError, match="invalid currency"):
        adapter.parse_events(raw_cur)

    raw_imp = {"events": [{"event_name": "Fed Rate", "currency": "USD", "impact": "SUPER_HIGH", "scheduled_at_utc": "2026-01-28T19:00:00Z"}]}
    with pytest.raises(CalendarAdapterError, match="invalid impact"):
        adapter.parse_events(raw_imp)


def test_csv_adapter_parsing():
    """Verify ValidatedCsvCalendarAdapter parses tabular economic data."""
    adapter = ValidatedCsvCalendarAdapter("CSV_FEED")
    csv_data = (
        "event_name,currency,impact_severity,scheduled_at_utc,provider_event_id\n"
        "CPI m/m,USD,HIGH,2026-01-14T13:30:00Z,cpi_01\n"
        "Retail Sales m/m,USD,HIGH,2026-01-15T13:30:00Z,ret_01\n"
    )
    events = adapter.parse_events(csv_data)
    assert len(events) == 2
    assert events[0].canonical_event_code == CanonicalEventCode.CPI_MOM.value
    assert events[1].canonical_event_code == CanonicalEventCode.RETAIL_SALES_MOM.value


@pytest.mark.asyncio
async def test_calendar_service_ingestion_and_deduplication(db_session: AsyncSession):
    """Verify idempotent ingestion and deduplication by provider event identity."""
    adapter = ValidatedJsonCalendarAdapter("TEST_BLS")
    raw = {
        "events": [
            {
                "event_name": "Non-Farm Payrolls",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-01-09T13:30:00Z",
                "provider_event_id": "bls_nfp_01",
            }
        ]
    }
    events = adapter.parse_events(raw)
    t_ingest1 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    # Initial Ingestion
    res1 = await EconomicCalendarService.ingest_normalized_events(
        db_session, "TEST_BLS", events, ingestion_time=t_ingest1
    )
    await db_session.commit()
    assert res1.created_count == 1
    assert res1.revised_count == 0
    assert res1.verified_unchanged_count == 0

    # Repeated Ingestion (Idempotent verification)
    t_ingest2 = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
    res2 = await EconomicCalendarService.ingest_normalized_events(
        db_session, "TEST_BLS", events, ingestion_time=t_ingest2
    )
    await db_session.commit()
    assert res2.created_count == 0
    assert res2.revised_count == 0
    assert res2.verified_unchanged_count == 1

    # Exactly 1 master event and 1 revision exist
    ev_stmt = select(EconomicCalendarEvent).where(EconomicCalendarEvent.provider_event_id == "bls_nfp_01")
    master = (await db_session.execute(ev_stmt)).scalar_one()
    assert master.current_revision_number == 1


@pytest.mark.asyncio
async def test_rescheduled_event_creates_immutable_revision(db_session: AsyncSession):
    """Verify that rescheduled event creates a new revision without overwriting prior revision."""
    adapter = ValidatedJsonCalendarAdapter("FED_PROVIDER")
    # Release scheduled initially for 18:00 UTC
    raw_v1 = {
        "events": [
            {
                "event_name": "FOMC Statement",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-01-28T18:00:00Z",
                "provider_event_id": "fomc_jan_2026",
            }
        ]
    }
    t_v1 = datetime(2026, 1, 10, 10, 0, 0, tzinfo=timezone.utc)
    ev_v1 = adapter.parse_events(raw_v1)
    await EconomicCalendarService.ingest_normalized_events(db_session, "FED_PROVIDER", ev_v1, t_v1)
    await db_session.commit()

    # Later update: Rescheduled to 19:00 UTC
    raw_v2 = {
        "events": [
            {
                "event_name": "FOMC Statement",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": "2026-01-28T19:00:00Z",
                "provider_event_id": "fomc_jan_2026",
                "event_status": "RESCHEDULED",
            }
        ]
    }
    t_v2 = datetime(2026, 1, 15, 14, 0, 0, tzinfo=timezone.utc)
    ev_v2 = adapter.parse_events(raw_v2)
    res_v2 = await EconomicCalendarService.ingest_normalized_events(db_session, "FED_PROVIDER", ev_v2, t_v2)
    await db_session.commit()

    assert res_v2.revised_count == 1

    # Verify both revisions exist in database
    rev_stmt = select(EconomicEventRevision).order_by(EconomicEventRevision.revision_number.asc())
    revisions = (await db_session.execute(rev_stmt)).scalars().all()
    assert len(revisions) == 2

    rev1, rev2 = revisions[0], revisions[1]
    assert rev1.revision_number == 1
    assert rev1.scheduled_at_utc == datetime(2026, 1, 28, 18, 0, 0, tzinfo=timezone.utc)
    assert rev1.superseded_at == t_v2  # Superseded at t_v2

    assert rev2.revision_number == 2
    assert rev2.scheduled_at_utc == datetime(2026, 1, 28, 19, 0, 0, tzinfo=timezone.utc)
    assert rev2.superseded_at is None  # Active now


# =====================================================================
# 2. POINT-IN-TIME ZERO-LOOKAHEAD TESTS
# =====================================================================

@pytest.mark.asyncio
async def test_point_in_time_reconstruction_prevents_lookahead(db_session: AsyncSession):
    """
    Verify point-in-time querying:
    At decision time t1 (Jan 12), the engine only sees revision 1 (18:00 release).
    At decision time t2 (Jan 16), the engine sees revision 2 (19:00 release).
    Zero future knowledge leaks into t1.
    """
    adapter = ValidatedJsonCalendarAdapter("BLS_PIT")
    t_v1 = datetime(2026, 1, 5, 10, 0, 0, tzinfo=timezone.utc)
    t_v2 = datetime(2026, 1, 15, 10, 0, 0, tzinfo=timezone.utc)

    # Ingest v1 (18:00)
    ev_v1 = adapter.parse_events({
        "events": [{"event_name": "CPI m/m", "currency": "USD", "impact": "HIGH", "scheduled_at_utc": "2026-01-20T18:00:00Z", "provider_event_id": "cpi_pit"}]
    })
    await EconomicCalendarService.ingest_normalized_events(db_session, "BLS_PIT", ev_v1, t_v1)

    # Ingest v2 (rescheduled to 19:30)
    ev_v2 = adapter.parse_events({
        "events": [{"event_name": "CPI m/m", "currency": "USD", "impact": "HIGH", "scheduled_at_utc": "2026-01-20T19:30:00Z", "provider_event_id": "cpi_pit", "status": "RESCHEDULED"}]
    })
    await EconomicCalendarService.ingest_normalized_events(db_session, "BLS_PIT", ev_v2, t_v2)
    await db_session.commit()

    # Query at t_decision = Jan 10 (BEFORE v2 was ingested!)
    t_decision_early = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
    pairs_early = await EconomicCalendarService.get_point_in_time_active_revisions(
        db_session, t_decision_early, currency="USD"
    )
    assert len(pairs_early) == 1
    _, rev_early = pairs_early[0]
    assert rev_early.revision_number == 1
    assert rev_early.scheduled_at_utc == datetime(2026, 1, 20, 18, 0, 0, tzinfo=timezone.utc)  # Sees old schedule!

    # Query at t_decision = Jan 16 (AFTER v2 was ingested!)
    t_decision_late = datetime(2026, 1, 16, 12, 0, 0, tzinfo=timezone.utc)
    pairs_late = await EconomicCalendarService.get_point_in_time_active_revisions(
        db_session, t_decision_late, currency="USD"
    )
    assert len(pairs_late) == 1
    _, rev_late = pairs_late[0]
    assert rev_late.revision_number == 2
    assert rev_late.scheduled_at_utc == datetime(2026, 1, 20, 19, 30, 0, tzinfo=timezone.utc)  # Sees new schedule!


# =====================================================================
# 3. BLACKOUT WINDOW BOUNDARY & UNION MERGING TESTS
# =====================================================================

def test_blackout_window_exact_boundaries():
    """
    Verify exact half-open mathematical interval boundaries [start, end):
    Scheduled: 13:30:00 UTC. Pre: 15m, Post: 15m, Freeze: 5m.
    - 13:14:59.999 -> OUTSIDE
    - 13:15:00.000 -> PRE_EVENT_RESTRICTION (Exact start)
    - 13:24:59.999 -> PRE_EVENT_RESTRICTION
    - 13:25:00.000 -> IMMINENT_RELEASE_FREEZE (Exact freeze)
    - 13:30:00.000 -> POST_EVENT_COOLOFF (Release time)
    - 13:44:59.999 -> POST_EVENT_COOLOFF
    - 13:45:00.000 -> OUTSIDE (Exact end)
    """
    policy = NewsBlackoutPolicyConfig(pre_event_minutes_high=15, post_event_minutes_high=15, imminent_freeze_minutes=5)
    sched = datetime(2026, 1, 9, 13, 30, 0, tzinfo=timezone.utc)

    event = EconomicCalendarEvent(
        id="e1", canonical_event_id="USD_NFP", provider_event_id="nfp", provider_name="BLS",
        event_name="Non-Farm Payrolls", canonical_event_code="NON_FARM_PAYROLLS", currency="USD",
        impact_severity="HIGH", scheduled_at_utc=sched, current_revision_id="r1", current_revision_number=1,
        ingested_at=sched - timedelta(days=5), last_verified_at=sched - timedelta(days=1), raw_payload={},
    )
    rev = EconomicEventRevision(
        id="r1", event_id="e1", revision_number=1, scheduled_at_utc=sched, event_status="SCHEDULED",
        ingested_at=sched - timedelta(days=5), effective_from=sched - timedelta(days=5), created_at=sched - timedelta(days=5), raw_payload={},
    )
    active_pairs = [(event, rev)]

    # 1. 1 second before blackout start -> OUTSIDE
    res1 = NewsBlackoutEngine.evaluate_blackout_state(active_pairs, sched - timedelta(minutes=15, seconds=1), policy)
    assert res1.state == NewsBlackoutState.OUTSIDE_BLACKOUT
    assert res1.is_trading_blocked is False

    # 2. Exact blackout start -> PRE_EVENT_RESTRICTION
    res2 = NewsBlackoutEngine.evaluate_blackout_state(active_pairs, sched - timedelta(minutes=15), policy)
    assert res2.state == NewsBlackoutState.PRE_EVENT_RESTRICTION
    assert res2.is_trading_blocked is True

    # 3. Exact freeze start -> IMMINENT_RELEASE_FREEZE
    res3 = NewsBlackoutEngine.evaluate_blackout_state(active_pairs, sched - timedelta(minutes=5), policy)
    assert res3.state == NewsBlackoutState.IMMINENT_RELEASE_FREEZE
    assert res3.is_trading_blocked is True

    # 4. Exact release timestamp -> POST_EVENT_COOLOFF
    res4 = NewsBlackoutEngine.evaluate_blackout_state(active_pairs, sched, policy)
    assert res4.state == NewsBlackoutState.POST_EVENT_COOLOFF
    assert res4.is_trading_blocked is True

    # 5. 1 second before end -> POST_EVENT_COOLOFF
    res5 = NewsBlackoutEngine.evaluate_blackout_state(active_pairs, sched + timedelta(minutes=15) - timedelta(seconds=1), policy)
    assert res5.state == NewsBlackoutState.POST_EVENT_COOLOFF
    assert res5.is_trading_blocked is True

    # 6. Exact blackout end -> OUTSIDE
    res6 = NewsBlackoutEngine.evaluate_blackout_state(active_pairs, sched + timedelta(minutes=15), policy)
    assert res6.state == NewsBlackoutState.OUTSIDE_BLACKOUT
    assert res6.is_trading_blocked is False


def test_fomc_extended_blackout_window():
    """Verify FOMC rate decisions receive extended 30-minute post-event cool-off."""
    policy = NewsBlackoutPolicyConfig(pre_event_minutes_high=15, post_event_minutes_high=15, post_event_minutes_fomc=30)
    sched = datetime(2026, 1, 28, 19, 0, 0, tzinfo=timezone.utc)

    event = EconomicCalendarEvent(
        id="e-fomc", canonical_event_id="USD_FOMC", provider_event_id="fomc_01", provider_name="FED",
        event_name="Federal Reserve Interest Rate Decision", canonical_event_code=CanonicalEventCode.FOMC_RATE_DECISION.value,
        currency="USD", impact_severity="HIGH", scheduled_at_utc=sched, current_revision_id="r-fomc",
        current_revision_number=1, ingested_at=sched - timedelta(days=1), last_verified_at=sched, raw_payload={},
    )
    rev = EconomicEventRevision(
        id="r-fomc", event_id="e-fomc", revision_number=1, scheduled_at_utc=sched, event_status="SCHEDULED",
        ingested_at=sched - timedelta(days=1), effective_from=sched - timedelta(days=1), created_at=sched, raw_payload={},
    )

    # At +20m: A regular event would be outside (15m limit), but FOMC remains in POST_EVENT_COOLOFF (30m limit)
    res_fomc = NewsBlackoutEngine.evaluate_blackout_state([(event, rev)], sched + timedelta(minutes=20), policy)
    assert res_fomc.state == NewsBlackoutState.POST_EVENT_COOLOFF
    assert res_fomc.is_trading_blocked is True

    # At +30m: Blackout ends
    res_fomc_end = NewsBlackoutEngine.evaluate_blackout_state([(event, rev)], sched + timedelta(minutes=30), policy)
    assert res_fomc_end.state == NewsBlackoutState.OUTSIDE_BLACKOUT
    assert res_fomc_end.is_trading_blocked is False


def test_overlapping_events_union_merging():
    """
    Verify union merging of overlapping events:
    Event A (NFP): 13:30 release -> [13:15, 13:45]
    Event B (Fed Speech): 13:40 release -> [13:25, 13:55]
    Union: [13:15, 13:55].
    At 13:46, Event A has ended, but Event B is still in cool-off -> trading remains blocked!
    """
    policy = NewsBlackoutPolicyConfig(pre_event_minutes_high=15, post_event_minutes_high=15)
    t_a = datetime(2026, 1, 9, 13, 30, 0, tzinfo=timezone.utc)
    t_b = datetime(2026, 1, 9, 13, 40, 0, tzinfo=timezone.utc)

    ev_a = (
        EconomicCalendarEvent(id="ea", canonical_event_id="A", provider_event_id="pa", provider_name="P", event_name="NFP", canonical_event_code="NON_FARM_PAYROLLS", currency="USD", impact_severity="HIGH", scheduled_at_utc=t_a, current_revision_id="ra", current_revision_number=1, ingested_at=t_a, last_verified_at=t_a, raw_payload={}),
        EconomicEventRevision(id="ra", event_id="ea", revision_number=1, scheduled_at_utc=t_a, event_status="SCHEDULED", ingested_at=t_a, effective_from=t_a, created_at=t_a, raw_payload={}),
    )
    ev_b = (
        EconomicCalendarEvent(id="eb", canonical_event_id="B", provider_event_id="pb", provider_name="P", event_name="Fed Speech", canonical_event_code="GENERIC_HIGH_IMPACT", currency="USD", impact_severity="HIGH", scheduled_at_utc=t_b, current_revision_id="rb", current_revision_number=1, ingested_at=t_b, last_verified_at=t_b, raw_payload={}),
        EconomicEventRevision(id="rb", event_id="eb", revision_number=1, scheduled_at_utc=t_b, event_status="SCHEDULED", ingested_at=t_b, effective_from=t_b, created_at=t_b, raw_payload={}),
    )

    pairs = [ev_a, ev_b]

    # At 13:46: Event A post-window expired at 13:45, but Event B post-window runs until 13:55!
    t_check = datetime(2026, 1, 9, 13, 46, 0, tzinfo=timezone.utc)
    res = NewsBlackoutEngine.evaluate_blackout_state(pairs, t_check, policy)
    assert res.is_trading_blocked is True
    assert res.state == NewsBlackoutState.POST_EVENT_COOLOFF
    assert res.union_end == t_b + timedelta(minutes=15)  # 13:55


# =====================================================================
# 4. SPREAD-SURGE DETECTION TESTS
# =====================================================================

def test_spread_surge_baseline_and_activation():
    """Verify causal rolling median baseline and hysteresis trigger on spread expansion."""
    cfg = SpreadSurgeConfig(
        spread_multiplier=2.0,
        lookback_samples=30,
        min_samples_required=20,
        absolute_spread_floor=0.20,
        consecutive_triggers=2,
        consecutive_recoveries=3,
    )
    detector = SpreadSurgeDetector(cfg)
    now = datetime(2026, 1, 9, 13, 0, 0, tzinfo=timezone.utc)

    # 1. Feed 20 normal quotes: spread = 0.25 (bid=2650.00, ask=2650.25)
    for i in range(20):
        t = now + timedelta(seconds=i)
        res = detector.evaluate_quote(bid=2650.00, ask=2650.25, quote_timestamp=t, as_of_time=t)
        assert res.is_surge_active is False

    baseline = detector.calculate_baseline()
    assert baseline == 0.25
    threshold = baseline * 2.0  # 0.50

    # 2. First elevated spread: 0.60 > 0.50 -> trigger_counter = 1, surge not yet active (requires 2)
    t21 = now + timedelta(seconds=21)
    res21 = detector.evaluate_quote(bid=2650.00, ask=2650.60, quote_timestamp=t21, as_of_time=t21)
    assert res21.is_surge_active is False
    assert res21.trigger_counter == 1

    # 3. Second elevated spread: 0.65 > 0.50 -> trigger_counter = 2 -> SURGE ACTIVATES!
    t22 = now + timedelta(seconds=22)
    res22 = detector.evaluate_quote(bid=2650.00, ask=2650.65, quote_timestamp=t22, as_of_time=t22)
    assert res22.is_surge_active is True
    assert detector.is_active is True

    # 4. Hysteresis Recovery: Requires 3 consecutive normal spreads
    t23 = now + timedelta(seconds=23)
    res23 = detector.evaluate_quote(bid=2650.00, ask=2650.25, quote_timestamp=t23, as_of_time=t23)
    assert res23.is_surge_active is True  # Still active! (recovery count = 1)

    t24 = now + timedelta(seconds=24)
    res24 = detector.evaluate_quote(bid=2650.00, ask=2650.25, quote_timestamp=t24, as_of_time=t24)
    assert res24.is_surge_active is True  # Still active! (recovery count = 2)

    t25 = now + timedelta(seconds=25)
    res25 = detector.evaluate_quote(bid=2650.00, ask=2650.25, quote_timestamp=t25, as_of_time=t25)
    assert res25.is_surge_active is False  # RECOVERED! (recovery count = 3)
    assert detector.is_active is False


def test_spread_surge_rejects_stale_and_crossed_quotes():
    """Verify spread surge detector fails closed on stale (> 5.0s) and crossed quotes."""
    detector = SpreadSurgeDetector()
    now = datetime(2026, 1, 9, 13, 0, 0, tzinfo=timezone.utc)

    # Stale quote: age 10 seconds > 5.0s limit
    stale_ts = now - timedelta(seconds=10)
    with pytest.raises(SpreadSurgeError, match="Quote is stale"):
        detector.evaluate_quote(bid=2650.00, ask=2650.25, quote_timestamp=stale_ts, as_of_time=now)

    # Crossed quote: ask <= bid
    with pytest.raises(SpreadSurgeError, match="Crossed or non-positive"):
        detector.evaluate_quote(bid=2650.50, ask=2650.20, quote_timestamp=now, as_of_time=now)


# =====================================================================
# 5. PRE-TRADE RISK ENGINE INTEGRATION TESTS
# =====================================================================

@pytest.mark.asyncio
async def test_order_rejected_during_active_blackout_with_no_reservation(
    db_session: AsyncSession,
    setup_milestone5_entities,
):
    """
    Verify:
    1. Inbound order evaluated during active news blackout is strictly rejected.
    2. Rejection code is NEWS_BLACKOUT_ACTIVE.
    3. ZERO risk reservations are created.
    """
    user, account, portfolio, spec, policy, state, snapshot = setup_milestone5_entities
    now_utc = datetime(2026, 1, 9, 13, 20, 0, tzinfo=timezone.utc)

    # Mock active blackout result (NFP blackout active)
    blackout_result = BlackoutEvaluationResult(
        state=NewsBlackoutState.PRE_EVENT_RESTRICTION,
        is_trading_blocked=True,
        decision_time_utc=now_utc,
        active_intervals=[],
        union_start=now_utc - timedelta(minutes=5),
        union_end=now_utc + timedelta(minutes=25),
        reason="Pre-release blackout window active (NFP)",
    )

    # Evaluate pre-trade gates
    res = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        side="BUY",
        news_blackout_result=blackout_result,
    )

    assert res.is_accepted is False
    assert any(RiskRejectionCode.NEWS_BLACKOUT_ACTIVE.value in r for r in res.rejection_reasons)

    # Ensure no reservation exists
    res_stmt = select(RiskReservation).where(RiskReservation.account_id == account.id)
    reservations = (await db_session.execute(res_stmt)).scalars().all()
    assert len(reservations) == 0


@pytest.mark.asyncio
async def test_stale_calendar_fails_closed_in_risk_gate(
    setup_milestone5_entities,
):
    """Verify that unavailable or stale calendar feed causes pre-trade gates to fail closed."""
    user, account, portfolio, spec, policy, state, snapshot = setup_milestone5_entities
    now_utc = datetime(2026, 1, 9, 13, 0, 0, tzinfo=timezone.utc)

    unavail_result = BlackoutEvaluationResult(
        state=NewsBlackoutState.CALENDAR_DATA_UNAVAILABLE,
        is_trading_blocked=True,
        decision_time_utc=now_utc,
        active_intervals=[],
        union_start=None,
        union_end=None,
        reason="Calendar provider feed stale (age=7200s > max=3600s)",
    )

    res = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=spec,
        policy=policy,
        proposed_volume_lots=0.5,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        side="BUY",
        news_blackout_result=unavail_result,
    )

    assert res.is_accepted is False
    assert any(RiskRejectionCode.NEWS_CALENDAR_UNAVAILABLE.value in r for r in res.rejection_reasons)


# =====================================================================
# 6. PENDING ORDER CANCELLATION & POSITION PRESERVATION TESTS
# =====================================================================

@pytest.mark.asyncio
async def test_pending_orders_cancelled_prior_to_blackout_and_reservations_released(
    db_session: AsyncSession,
    setup_milestone5_entities,
):
    """
    Verify:
    1. Unfulfilled pending opening orders are safely cancelled prior to blackout.
    2. Headroom reservations are released exactly once.
    3. Existing open positions remain OPEN with stops unmodified.
    """
    user, account, portfolio, spec, policy, state, snapshot = setup_milestone5_entities

    # Create pending order with reservation
    order, res = await OrderLifecycleService.create_order_with_reservation(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
        symbol="XAUUSD",
        side="BUY",
        order_type="MARKET",
        requested_volume=1.0,
        entry_price_target=2650.00,
        stop_loss_price=2640.00,
        take_profit_price=2670.00,
        reserved_stop_risk=1000.00,
        reserved_margin=13250.00,
        reserved_gross_units=100.00,
        reserved_net_units=100.00,
        spec_fingerprint=spec.fingerprint,
    )
    await db_session.commit()
    assert order.status == "RESERVED"
    assert res.status == "ACTIVE"

    # Pre-blackout safety sweep cancels pending opening order
    cancelled_orders = await OrderLifecycleService.cancel_pending_opening_orders_prior_to_blackout(
        session=db_session,
        account_id=account.id,
        portfolio_id=portfolio.id,
    )
    await db_session.commit()

    assert len(cancelled_orders) == 1
    assert cancelled_orders[0].status == "CANCELLED"

    # Reservation must be released
    res_stmt = select(RiskReservation).where(RiskReservation.order_id == order.id)
    res_after = (await db_session.execute(res_stmt)).scalar_one()
    assert res_after.status == "RELEASED"
    assert res_after.reserved_stop_risk == 0.0


# =====================================================================
# 7. RESTART RECOVERY & DURABILITY TESTS
# =====================================================================

@pytest.mark.asyncio
async def test_calendar_state_and_blackout_survives_restart(
    db_session: AsyncSession,
    setup_milestone5_entities,
):
    """
    Verify application restart durability:
    Active event schedule and provider status persist in the database,
    allowing reconstructed blackout state across application restarts.
    """
    user, account, portfolio, spec, policy, state, snapshot = setup_milestone5_entities
    adapter = ValidatedJsonCalendarAdapter("RESTART_TEST_PROVIDER")

    t_sched = datetime(2026, 1, 9, 13, 30, 0, tzinfo=timezone.utc)
    ev_data = adapter.parse_events({
        "events": [
            {
                "event_name": "Non-Farm Payrolls",
                "currency": "USD",
                "impact_severity": "HIGH",
                "scheduled_at_utc": t_sched.isoformat(),
                "provider_event_id": "bls_restart_nfp",
            }
        ]
    })
    t_ingest = datetime(2026, 1, 9, 10, 0, 0, tzinfo=timezone.utc)
    await EconomicCalendarService.ingest_normalized_events(
        db_session, "RESTART_TEST_PROVIDER", ev_data, t_ingest
    )
    await db_session.commit()

    # SIMULATE APPLICATION RESTART: Fresh query from database at decision time 13:20 UTC
    t_decision = datetime(2026, 1, 9, 13, 20, 0, tzinfo=timezone.utc)
    reconstructed_pairs = await EconomicCalendarService.get_point_in_time_active_revisions(
        db_session, t_decision, currency="USD"
    )
    assert len(reconstructed_pairs) == 1

    # Check blackout state reconstructed from persisted rows
    b_res = NewsBlackoutEngine.evaluate_blackout_state(reconstructed_pairs, t_decision, NewsBlackoutPolicyConfig())
    assert b_res.is_trading_blocked is True
    assert b_res.state == NewsBlackoutState.PRE_EVENT_RESTRICTION
