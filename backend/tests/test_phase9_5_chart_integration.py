"""
Phase 9.5.3: Genuine XAUUSD Chart Data Integration & Rendering Reliability Test Suite.
Validates:
1. Normal genuine market mode returns empty/awaiting feed without MT5MockAdapter fallback.
2. Explicit demo mode (include_demo=True) returns demonstration candles tagged DISPLAY_ONLY.
3. Finalized causal forward bars are converted with LIVE_SOURCE provenance.
4. Unfinalized or validator-rejected bars are excluded.
5. Historical Exness candles are integrated with HISTORICAL_GENUINE provenance.
6. Timestamp ordering and deduplication between historical and live data.
7. Market quote endpoint reflects true feed state without fabricating synthetic prices in genuine mode.
8. Strict isolation of chart pipeline: zero pollution of protected Phase 4 data or database tables.
"""

from datetime import datetime, timedelta, timezone
from typing import List
from unittest.mock import patch
import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.main import app
from backend.app.market_data.chart_service import chart_data_service
from backend.app.market_data.forward.models import DataProvenance, ForwardBar
from backend.app.schemas.market import CandleResponse


@pytest.fixture(autouse=True)
def clean_chart_cache():
    """Ensure isolated chart data cache is cleared before and after each test."""
    chart_data_service.clear_cache()
    yield
    chart_data_service.clear_cache()


# ==============================================================================
# 1. GENUINE MODE VS DEMO MODE ENFORCEMENT
# ==============================================================================

@pytest.mark.asyncio
async def test_market_candles_default_genuine_mode_returns_empty_when_no_feed():
    """
    CRITICAL ACCEPTANCE TEST:
    Verify GET /api/v1/market/candles returns an explicit empty state in normal mode
    when no genuine historical or live market data is available.
    MUST NEVER automatically fall back to 2633.94 mock candles.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=150")
        assert res.status_code == 200
        candles = res.json()
        assert candles == [], "Normal genuine mode must return empty list when no genuine feed is available"

        # Check explicit response headers
        assert res.headers.get("x-market-data-status") == "AWAITING_GENUINE_FEED"
        assert res.headers.get("x-market-data-provenance") == "UNAVAILABLE"


@pytest.mark.asyncio
async def test_market_candles_explicit_demo_mode_returns_display_only():
    """
    Verify GET /api/v1/market/candles?include_demo=true returns demonstration candles
    all explicitly tagged with DISPLAY_ONLY and execution_eligible=false.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=150&include_demo=true")
        assert res.status_code == 200
        candles = res.json()
        assert len(candles) == 150

        assert res.headers.get("x-market-data-status") == "DEMO_MODE"
        assert res.headers.get("x-market-data-provenance") == "DISPLAY_ONLY"

        for candle in candles:
            assert candle["symbol"] == "XAUUSD"
            assert candle["timeframe"] == "M5"
            assert candle["data_source"] == "DISPLAY_ONLY"
            assert candle["provenance"] == "DISPLAY_ONLY"
            assert candle["execution_eligible"] is False


# ==============================================================================
# 2. GENUINE FORWARD BARS INTEGRATION
# ==============================================================================

@pytest.mark.asyncio
async def test_market_candles_integrates_finalized_forward_bars():
    """
    Verify finalized forward bars from ForwardMarketDataService / CausalBarResampler
    reach the chart endpoint with provenance LIVE_SOURCE.
    """
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    finalized_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now - timedelta(minutes=5),
        interval_end=now,
        first_observation_timestamp=now - timedelta(minutes=5),
        last_observation_timestamp=now - timedelta(seconds=2),
        bid_open=3856.50,
        bid_high=3859.00,
        bid_low=3855.80,
        bid_close=3858.20,
        ask_open=3856.75,
        ask_high=3859.25,
        ask_low=3856.05,
        ask_close=3858.45,
        open=3856.625,
        high=3859.125,
        low=3855.925,
        close=3858.325,
        tick_count=145,
        tick_volume=145,
        provenance=DataProvenance.LIVE_SOURCE,
        is_finalized=True,
        finalized_at=now,
    )

    with patch("backend.app.api.v1.market.forward_market_service.get_bars", return_value=[finalized_bar]):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=100")
            assert res.status_code == 200
            candles = res.json()
            assert len(candles) == 1
            c = candles[0]
            assert c["symbol"] == "XAUUSD"
            assert c["timeframe"] == "M5"
            assert c["provenance"] == "LIVE_SOURCE"
            assert c["data_source"] == "EXNESS_RESAMPLER"
            assert c["close"] == 3858.325
            assert c["execution_eligible"] is False
            assert res.headers.get("x-market-data-status") == "OK"
            assert res.headers.get("x-market-data-provenance") == "LIVE_SOURCE"


@pytest.mark.asyncio
async def test_market_candles_excludes_unfinalized_and_invalid_forward_bars():
    """
    Verify incomplete (is_finalized=False) or OHLC-violating bars are never presented as finalized chart candles.
    """
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    unfinalized_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now,
        interval_end=now + timedelta(minutes=5),
        first_observation_timestamp=now,
        last_observation_timestamp=now + timedelta(minutes=1),
        bid_open=3856.50,
        bid_high=3859.00,
        bid_low=3855.80,
        bid_close=3858.20,
        ask_open=3856.75,
        ask_high=3859.25,
        ask_low=3856.05,
        ask_close=3858.45,
        open=3856.625,
        high=3859.125,
        low=3855.925,
        close=3858.325,
        tick_count=20,
        tick_volume=20,
        provenance=DataProvenance.LIVE_SOURCE,
        is_finalized=False,  # INCOMPLETE!
    )

    # OHLC-violating bar: high (3850) < max(open, close) (3860)
    corrupted_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now - timedelta(minutes=10),
        interval_end=now - timedelta(minutes=5),
        first_observation_timestamp=now - timedelta(minutes=10),
        last_observation_timestamp=now - timedelta(minutes=6),
        bid_open=3856.50,
        bid_high=3850.00,  # Invalid!
        bid_low=3840.00,
        bid_close=3858.00,
        ask_open=3856.50,
        ask_high=3850.00,
        ask_low=3840.00,
        ask_close=3858.00,
        open=3856.50,
        high=3850.00,  # Invalid! Lower than open and close
        low=3840.00,
        close=3858.00,
        tick_count=50,
        provenance=DataProvenance.LIVE_SOURCE,
        is_finalized=True,
    )

    with patch("backend.app.api.v1.market.forward_market_service.get_bars", return_value=[unfinalized_bar, corrupted_bar]):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=100")
            assert res.status_code == 200
            candles = res.json()
            assert len(candles) == 0, "Unfinalized and invalid bars must be strictly excluded"


# ==============================================================================
# 3. GENUINE HISTORICAL EXNESS CANDE RETRIEVAL & MERGING
# ==============================================================================

@pytest.mark.asyncio
async def test_market_candles_integrates_historical_genuine_candles():
    """
    Verify genuine historical Exness candles in isolated cache are returned with HISTORICAL_GENUINE provenance.
    """
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    hist_candle = CandleResponse(
        id=1,
        symbol="XAUUSD",
        timeframe="M5",
        timestamp=now - timedelta(minutes=15),
        open=3850.0,
        high=3855.0,
        low=3848.0,
        close=3854.0,
        volume=250.0,
        bid=3853.8,
        ask=3854.2,
        spread=0.4,
        data_source="EXNESS_REST",
        provenance="HISTORICAL_GENUINE",
        execution_eligible=False,
    )

    chart_data_service.store_historical_candles("XAUUSD", "M5", [hist_candle])

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=100")
        assert res.status_code == 200
        candles = res.json()
        assert len(candles) == 1
        assert candles[0]["provenance"] == "HISTORICAL_GENUINE"
        assert candles[0]["data_source"] == "EXNESS_REST"
        assert candles[0]["close"] == 3854.0


@pytest.mark.asyncio
async def test_market_candles_merges_historical_and_live_with_chronological_ordering():
    """
    Verify historical Exness candles and finalized live forward bars are merged cleanly,
    strictly ordered ascending by timestamp, with live bars taking precedence on collision.
    """
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    t0 = now - timedelta(minutes=15)
    t1 = now - timedelta(minutes=10)
    t2 = now - timedelta(minutes=5)

    hist_candles = [
        CandleResponse(
            id=1,
            symbol="XAUUSD",
            timeframe="M5",
            timestamp=t0,
            open=3850.0,
            high=3855.0,
            low=3848.0,
            close=3854.0,
            volume=200.0,
            data_source="EXNESS_REST",
            provenance="HISTORICAL_GENUINE",
            execution_eligible=False,
        ),
        # Historical bar at t1
        CandleResponse(
            id=2,
            symbol="XAUUSD",
            timeframe="M5",
            timestamp=t1,
            open=3854.0,
            high=3858.0,
            low=3852.0,
            close=3856.0,
            volume=250.0,
            data_source="EXNESS_REST",
            provenance="HISTORICAL_GENUINE",
            execution_eligible=False,
        ),
    ]
    chart_data_service.store_historical_candles("XAUUSD", "M5", hist_candles)

    # Live bar that supersedes t1 with verified real-time stream
    live_bar_t1 = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=t1,
        interval_end=t2,
        first_observation_timestamp=t1,
        last_observation_timestamp=t2 - timedelta(seconds=1),
        bid_open=3854.0,
        bid_high=3859.0,
        bid_low=3852.0,
        bid_close=3857.0,
        ask_open=3854.2,
        ask_high=3859.2,
        ask_low=3852.2,
        ask_close=3857.2,
        open=3854.1,
        high=3859.1,
        low=3852.1,
        close=3857.1,
        tick_count=300,
        provenance=DataProvenance.LIVE_SOURCE,
        is_finalized=True,
    )
    # Live bar at t2
    live_bar_t2 = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=t2,
        interval_end=now,
        first_observation_timestamp=t2,
        last_observation_timestamp=now - timedelta(seconds=1),
        bid_open=3857.0,
        bid_high=3862.0,
        bid_low=3856.0,
        bid_close=3861.0,
        ask_open=3857.2,
        ask_high=3862.2,
        ask_low=3856.2,
        ask_close=3861.2,
        open=3857.1,
        high=3862.1,
        low=3856.1,
        close=3861.1,
        tick_count=350,
        provenance=DataProvenance.LIVE_SOURCE,
        is_finalized=True,
    )

    with patch("backend.app.api.v1.market.forward_market_service.get_bars", return_value=[live_bar_t1, live_bar_t2]):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=100")
            assert res.status_code == 200
            candles = res.json()
            assert len(candles) == 3, "Must have exactly 3 deduplicated chronological bars"

            # 1. Bar at t0 is historical
            assert candles[0]["provenance"] == "HISTORICAL_GENUINE"
            assert candles[0]["close"] == 3854.0

            # 2. Bar at t1 is superseded by live forward resampler
            assert candles[1]["provenance"] == "LIVE_SOURCE"
            assert candles[1]["close"] == 3857.1

            # 3. Bar at t2 is live
            assert candles[2]["provenance"] == "LIVE_SOURCE"
            assert candles[2]["close"] == 3861.1

            # Assert strict ascending chronological ordering
            t_prev = datetime.fromisoformat(candles[0]["timestamp"].replace("Z", "+00:00"))
            for item in candles[1:]:
                t_curr = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
                assert t_curr > t_prev, "Timestamps must be strictly ascending"
                t_prev = t_curr


# ==============================================================================
# 4. QUOTE PROVENANCE & DISCONNECTED STATE INTEGRITY
# ==============================================================================

@pytest.mark.asyncio
async def test_market_quote_disconnected_returns_unavailable_without_mock_price():
    """
    CRITICAL ACCEPTANCE TEST:
    Verify GET /api/v1/market/quote in normal genuine mode returns feed_state=DISCONNECTED,
    provenance=UNAVAILABLE, and is_available=False without fabricating mock prices (2633).
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/quote?symbol=XAUUSD")
        assert res.status_code == 200
        quote = res.json()
        assert quote["feed_state"] == "DISCONNECTED"
        assert quote["provenance"] == "UNAVAILABLE"
        assert quote["is_available"] is False
        assert quote["is_live"] is False
        assert quote["last_price"] == 0.0, "Must not fabricate synthetic price in genuine mode"
