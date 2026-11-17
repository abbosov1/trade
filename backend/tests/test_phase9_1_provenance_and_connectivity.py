"""
Phase 9.1 Test Suite: Local Runtime Connectivity & Forward-Data Provenance Gate Verification.
Tests strict execution gate provenance enforcement (LIVE_SOURCE vs LOCAL_SIMULATION vs HISTORICAL vs DISPLAY_ONLY),
verified provider identity requirements, feed outage safety, candle display-only fallback schema,
and WebSocket ticket authentication invariants.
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
# 1. CRITICAL EXECUTION GATE PROVENANCE ENFORCEMENT
# ==============================================================================

@pytest.mark.asyncio
async def test_forward_execution_gate_rejects_non_live_provenances():
    """
    CRITICAL INVARIANT: The verified forward-market execution path must strictly reject
    LOCAL_SIMULATION, HISTORICAL, and DISPLAY_ONLY observations.
    Only genuine LIVE_SOURCE observations can receive is_verified_forward_eligible = True.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    service.feed_monitor.set_connected(True)
    # Bring feed to HEALTHY
    now = datetime.now(timezone.utc)
    for i in range(3):
        t = now + timedelta(milliseconds=i * 100)
        q_init = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, t, t)
        service.feed_monitor.record_valid_quote(q_init)

    assert service.get_feed_health().state == FeedHealthState.HEALTHY

    # 1. LOCAL_SIMULATION: rejected from verified forward path
    q_sim = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.0,
        ask=2650.25,
        provider_timestamp=now + timedelta(seconds=1),
        receipt_timestamp=now + timedelta(seconds=1),
        source_id="verified_mt5_bridge",
        feed_session_id="verified_session_99",
        provenance=DataProvenance.LOCAL_SIMULATION,
        execution_eligible=True,
    )
    res_sim = await service.ingest_quote(q_sim)
    assert res_sim.is_verified_forward_eligible is False
    assert "Non-live provenance 'LOCAL_SIMULATION' rejected" in (res_sim.forward_rejection_reason or "")
    # However, it is admitted to the separate local simulation path
    assert res_sim.is_simulation_eligible is True

    # 2. HISTORICAL: rejected from forward execution
    q_hist = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.0,
        ask=2650.25,
        provider_timestamp=now + timedelta(seconds=2),
        receipt_timestamp=now + timedelta(seconds=2),
        source_id="verified_mt5_bridge",
        feed_session_id="verified_session_99",
        provenance=DataProvenance.HISTORICAL,
        execution_eligible=True,
    )
    res_hist = await service.ingest_quote(q_hist)
    assert res_hist.is_verified_forward_eligible is False
    assert res_hist.is_simulation_eligible is False
    assert res_hist.execution_eligible is False
    assert "Non-live provenance 'HISTORICAL' rejected" in (res_hist.forward_rejection_reason or "")

    # 3. DISPLAY_ONLY: strictly forbidden from all execution
    q_display = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.0,
        ask=2650.25,
        provider_timestamp=now + timedelta(seconds=3),
        receipt_timestamp=now + timedelta(seconds=3),
        source_id="verified_mt5_bridge",
        feed_session_id="verified_session_99",
        provenance=DataProvenance.DISPLAY_ONLY,
        execution_eligible=False,
    )
    res_display = await service.ingest_quote(q_display)
    assert res_display.is_verified_forward_eligible is False
    assert res_display.is_simulation_eligible is False
    assert res_display.execution_eligible is False


@pytest.mark.asyncio
async def test_forward_execution_gate_accepts_verified_live_source():
    """
    CRITICAL INVARIANT: LIVE_SOURCE passes only when provider identity, session,
    timestamps, quote validity, freshness, and feed health all pass verification.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    service.feed_monitor.set_connected(True)
    now = datetime.now(timezone.utc)

    # Bring feed to HEALTHY
    for i in range(3):
        t = now + timedelta(milliseconds=i * 100)
        q_init = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, t, t)
        service.feed_monitor.record_valid_quote(q_init)

    # Valid LIVE_SOURCE quote from verified bridge
    q_live = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.10,
        ask=2650.35,
        provider_timestamp=now + timedelta(seconds=1),
        receipt_timestamp=now + timedelta(seconds=1),
        source_id="mt5_bridge_host_101",
        feed_session_id="session_live_auth_882",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
    )
    res_live = await service.ingest_quote(q_live)
    assert res_live.is_verified_forward_eligible is True
    assert res_live.execution_eligible is True
    assert res_live.forward_rejection_reason is None


@pytest.mark.asyncio
async def test_forward_execution_gate_rejects_unverified_identities():
    """Rejects LIVE_SOURCE quote if provider source_id or feed_session_id is unverified or default."""
    service = ForwardMarketDataService(symbol="XAUUSD")
    service.feed_monitor.set_connected(True)
    now = datetime.now(timezone.utc)
    for i in range(3):
        service.feed_monitor.record_valid_quote(ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.0, 2650.25, now, now))

    # Default unknown_source
    q_unknown = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.0,
        ask=2650.25,
        provider_timestamp=now + timedelta(seconds=1),
        receipt_timestamp=now + timedelta(seconds=1),
        source_id="unknown_source",  # Unverified!
        feed_session_id="session_live_auth_882",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
    )
    res_unknown = await service.ingest_quote(q_unknown)
    assert res_unknown.is_verified_forward_eligible is False
    assert "Unverified or default provider source_id" in (res_unknown.forward_rejection_reason or "")


@pytest.mark.asyncio
async def test_forward_execution_gate_blocks_on_feed_outages():
    """
    Feed in STALE or DISCONNECTED state blocks LIVE_SOURCE quotes from execution.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    now = datetime.now(timezone.utc)

    # Disconnected feed
    service.feed_monitor.set_connected(False)
    assert service.feed_monitor.state == FeedHealthState.DISCONNECTED

    q_live = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.0,
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
        source_id="mt5_bridge_host_101",
        feed_session_id="session_live_auth_882",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
    )
    res_disc = await service.ingest_quote(q_live)
    assert res_disc.is_verified_forward_eligible is False
    assert "blocks execution" in (res_disc.forward_rejection_reason or "")


# ==============================================================================
# 2. RUNTIME CONNECTIVITY & REST ENDPOINTS
# ==============================================================================

@pytest.mark.asyncio
async def test_market_candles_fallback_endpoint_returns_display_only():
    """
    Verify GET /api/v1/market/candles returns HTTP 200 with 150 demonstration candles
    all explicitly tagged with data_source='DISPLAY_ONLY' and execution_eligible=false.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=150&include_demo=true")
        assert res.status_code == 200
        candles = res.json()
        assert len(candles) == 150

        for candle in candles:
            assert candle["symbol"] == "XAUUSD"
            assert candle["timeframe"] == "M5"
            assert candle["data_source"] == "DISPLAY_ONLY"
            assert candle["provenance"] == "DISPLAY_ONLY"
            assert candle["execution_eligible"] is False
            assert candle["open"] > 0
            assert candle["high"] >= candle["low"]


@pytest.mark.asyncio
async def test_forward_health_endpoint_accurately_reports_disconnected():
    """
    Verify GET /api/v1/market/forward/health accurately reports DISCONNECTED state
    when no live MT5 bridge is active. Never shows LIVE_SOURCE.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/forward/health")
        assert res.status_code == 200
        health = res.json()
        assert health["state"] == "DISCONNECTED"
        assert health["is_connected"] is False
        assert health["provenance"] != "LIVE_SOURCE"


@pytest.mark.asyncio
async def test_websocket_ticket_endpoint_requires_auth():
    """
    Verify WebSocket ticket mechanism preserves single-use authentication requirements.
    Unauthenticated request to POST /api/v1/auth/ws-ticket must be rejected with 401 Unauthorized.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/auth/ws-ticket")
        assert res.status_code == 401
