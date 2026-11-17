"""
Phase 9 Test Suite: Feed Health State Machine, Phase 8 Execution Gate, and Chart Fallback Isolation.
Tests feed health states (HEALTHY, DEGRADED, STALE, DISCONNECTED), hysteresis recovery,
execution gating, safety during feed outages, and DISPLAY_ONLY chart fallback isolation.
"""

from datetime import datetime, timedelta, timezone
import pytest
from httpx import AsyncClient, ASGITransport

from backend.app.main import app
from backend.app.market_data.forward.base_connector import SyntheticForwardConnector
from backend.app.market_data.forward.feed_monitor import FeedHealthMonitor
from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthState,
    ForwardQuote,
)
from backend.app.market_data.forward.service import ForwardMarketDataService


# ==============================================================================
# 1. FEED HEALTH MONITOR STATE MACHINE TESTS
# ==============================================================================

def test_feed_health_state_machine_transitions():
    """
    Verify complete feed health lifecycle:
    DISCONNECTED -> DEGRADED -> HEALTHY -> STALE -> Recovery to HEALTHY -> DISCONNECTED.
    """
    transitions = []

    def on_change(old_s, new_s, reason):
        transitions.append((old_s, new_s, reason))

    monitor = FeedHealthMonitor(
        stale_threshold_seconds=10.0,
        recovery_consecutive_quotes=3,
        on_state_change=on_change,
    )
    assert monitor.state == FeedHealthState.DISCONNECTED

    # 1. Connect
    monitor.set_connected(True)
    assert monitor.state == FeedHealthState.DEGRADED

    # 2. Quote 1 & Quote 2 (Awaiting 3 quotes for recovery)
    now = datetime.now(timezone.utc)
    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, now, now)
    monitor.record_valid_quote(q1)
    assert monitor.state == FeedHealthState.DEGRADED

    q2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.05, 2650.30, now + timedelta(milliseconds=100), now + timedelta(milliseconds=100))
    monitor.record_valid_quote(q2)
    assert monitor.state == FeedHealthState.DEGRADED

    # 3. Quote 3 completes recovery to HEALTHY
    q3 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.10, 2650.35, now + timedelta(milliseconds=200), now + timedelta(milliseconds=200))
    monitor.record_valid_quote(q3)
    assert monitor.state == FeedHealthState.HEALTHY

    # 4. Advance time past 10s staleness threshold without quotes
    monitor.check_staleness(current_time=now + timedelta(seconds=15))
    assert monitor.state == FeedHealthState.STALE

    # 5. Recovery from STALE: requires 3 consecutive fresh quotes
    q_rec1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, now + timedelta(seconds=16), now + timedelta(seconds=16))
    monitor.record_valid_quote(q_rec1)
    assert monitor.state == FeedHealthState.STALE  # Still STALE after 1 quote

    q_rec2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, now + timedelta(seconds=16, milliseconds=100), now + timedelta(seconds=16, milliseconds=100))
    monitor.record_valid_quote(q_rec2)
    assert monitor.state == FeedHealthState.STALE  # Still STALE after 2 quotes

    q_rec3 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, now + timedelta(seconds=16, milliseconds=200), now + timedelta(seconds=16, milliseconds=200))
    monitor.record_valid_quote(q_rec3)
    assert monitor.state == FeedHealthState.HEALTHY  # Recovered to HEALTHY after 3 quotes!

    # 6. Disconnect transport
    monitor.set_connected(False)
    assert monitor.state == FeedHealthState.DISCONNECTED


def test_feed_health_degraded_on_anomalies_and_gaps():
    """Verify state transitions to DEGRADED when sequence gaps or invalid quotes arrive."""
    monitor = FeedHealthMonitor(recovery_consecutive_quotes=1)
    monitor.set_connected(True)
    now = datetime.now(timezone.utc)

    # Bring to HEALTHY
    q = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, now, now)
    monitor.record_valid_quote(q)
    assert monitor.state == FeedHealthState.HEALTHY

    # Incur an invalid quote
    monitor.record_invalid_quote("Non-positive bid")
    assert monitor.state == FeedHealthState.DEGRADED

    # Recover to HEALTHY
    monitor.record_valid_quote(q)
    assert monitor.state == FeedHealthState.HEALTHY

    # Sequence gap
    monitor.record_sequence_gap(expected=5, observed=10)
    assert monitor.state == FeedHealthState.DEGRADED


# ==============================================================================
# 2. PHASE 8 EXECUTION GATE & FEED OUTAGE SAFETY TESTS
# ==============================================================================

@pytest.mark.asyncio
async def test_service_execution_gate_and_provenance_isolation():
    """
    Verify ForwardMarketDataService execution gate:
    1. Valid quotes in healthy feed -> execution_eligible = True.
    2. Quotes with DISPLAY_ONLY provenance -> execution_eligible = False.
    3. Quotes in STALE or DISCONNECTED feed -> execution_eligible = False.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    service.feed_monitor.set_connected(True)
    now = datetime.now(timezone.utc)

    # 1. Bring feed to HEALTHY
    for i in range(3):
        t = now + timedelta(milliseconds=i * 100)
        q = ForwardQuote(
            "XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, t, t,
            provenance=DataProvenance.LOCAL_SIMULATION,
            execution_eligible=True,
        )
        res = await service.ingest_quote(q)

    assert service.get_feed_health().state == FeedHealthState.HEALTHY
    assert res.execution_eligible is True

    # 2. Ingest quote with DISPLAY_ONLY provenance -> must be blocked from execution!
    q_display = ForwardQuote(
        "XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25,
        now + timedelta(seconds=1), now + timedelta(seconds=1),
        provenance=DataProvenance.DISPLAY_ONLY,
        execution_eligible=False,
    )
    res_display = await service.ingest_quote(q_display)
    assert res_display.execution_eligible is False

    # 3. Simulate feed staleness -> execution gate must block quotes
    service.feed_monitor.check_staleness(current_time=now + timedelta(seconds=60))
    assert service.feed_monitor.state == FeedHealthState.STALE

    q_fresh_during_stale = ForwardQuote(
        "XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25,
        now + timedelta(seconds=61), now + timedelta(seconds=61),
        provenance=DataProvenance.LOCAL_SIMULATION,
        execution_eligible=True,
    )
    # When feed is still recovering from STALE, execution_eligible must be False
    res_stale = await service.ingest_quote(q_fresh_during_stale)
    assert res_stale.execution_eligible is False


# ==============================================================================
# 3. CRITICAL CHART FALLBACK ISOLATION API TESTS
# ==============================================================================

@pytest.mark.asyncio
async def test_chart_fallback_explicit_display_only_provenance():
    """
    Verify GET /api/v1/market/candles returns candles explicitly tagged as DISPLAY_ONLY
    with execution_eligible=False when the database is empty.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=10&include_demo=true")
        assert res.status_code == 200
        candles = res.json()
        assert len(candles) > 0

        # Check every candle has explicit DISPLAY_ONLY provenance and non-execution eligibility
        for c in candles:
            assert c["data_source"] == "DISPLAY_ONLY"
            assert c["provenance"] == "DISPLAY_ONLY"
            assert c["execution_eligible"] is False


@pytest.mark.asyncio
async def test_forward_market_endpoints_rest():
    """
    Verify REST endpoints:
    1. GET /api/v1/market/forward/health
    2. GET /api/v1/market/forward/quote
    3. GET /api/v1/market/forward/bars
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Health
        res_h = await client.get("/api/v1/market/forward/health")
        assert res_h.status_code == 200
        health = res_h.json()
        assert "state" in health
        assert "receipt_latency_ms" in health
        assert "provenance" in health

        # 2. Forward Quote
        res_q = await client.get("/api/v1/market/forward/quote?symbol=XAUUSD")
        assert res_q.status_code == 200
        quote = res_q.json()
        assert quote["symbol"] == "XAUUSD"
        assert quote["bid"] > 0
        assert quote["ask"] >= quote["bid"]
        assert "provenance" in quote

        # 3. Forward Bars
        res_b = await client.get("/api/v1/market/forward/bars?timeframe=M1&symbol=XAUUSD")
        assert res_b.status_code == 200
        assert isinstance(res_b.json(), list)
