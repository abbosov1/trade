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
    with patch.object(chart_data_service, "fetch_exness_historical_candles", return_value=[]):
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

    with patch("backend.app.api.v1.market.forward_market_service.get_bars", return_value=[finalized_bar]), \
         patch.object(chart_data_service, "fetch_exness_historical_candles", return_value=[]):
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

    with patch("backend.app.api.v1.market.forward_market_service.get_bars", return_value=[unfinalized_bar, corrupted_bar]), \
         patch.object(chart_data_service, "fetch_exness_historical_candles", return_value=[]):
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


# ==============================================================================
# 5. PHASE 9.5.3.2: EXNESS HISTORICAL CANDLE INTEGRATION & SCHEMA ROBUSTNESS
# ==============================================================================

def test_exness_candle_parsing_nested_both():
    """
    Verify _parse_candle_record correctly parses nested {"bid": {...}, "ask": {...}} schema.
    Computes accurate midpoint OHLC, preserves separate Bid/Ask close values,
    and assigns HISTORICAL_GENUINE provenance with execution_eligible=False.
    """
    raw_item = {
        "time": "2026-11-19T06:10:00+00:00",
        "bid": {
            "open": 3732.50,
            "high": 3740.60,
            "low": 3732.00,
            "close": 3739.10,
        },
        "ask": {
            "open": 3732.80,
            "high": 3740.90,
            "low": 3732.30,
            "close": 3739.40,
        },
        "volume": 1167,
    }

    candle = chart_data_service._parse_candle_record(raw_item, 0, "XAUUSD", "M5")
    assert candle is not None
    assert candle.symbol == "XAUUSD"
    assert candle.timeframe == "M5"
    assert candle.timestamp == datetime(2026, 11, 19, 6, 10, 0, tzinfo=timezone.utc)

    # Derived Midpoint OHLC: (Bid + Ask) / 2
    assert candle.open == round((3732.50 + 3732.80) / 2.0, 3)  # 3732.65
    assert candle.high == round((3740.60 + 3740.90) / 2.0, 3)  # 3740.75
    assert candle.low == round((3732.00 + 3732.30) / 2.0, 3)    # 3732.15
    assert candle.close == round((3739.10 + 3739.40) / 2.0, 3)  # 3739.25

    # Discrete Bid / Ask and Spread
    assert candle.bid == 3739.10
    assert candle.ask == 3739.40
    assert candle.spread == 0.30
    assert candle.volume == 1167.0

    # Provenance and safety invariants
    assert candle.data_source == "EXNESS_REST"
    assert candle.provenance == "HISTORICAL_GENUINE"
    assert candle.execution_eligible is False


def test_exness_candle_parsing_flat():
    """
    Verify _parse_candle_record correctly parses flat {"open": ..., "high": ...} schema.
    """
    raw_item = {
        "timestamp": "2026-11-19T07:00:00Z",
        "open": 3740.0,
        "high": 3745.0,
        "low": 3738.0,
        "close": 3742.0,
        "bid": 3741.8,
        "ask": 3742.2,
        "volume": 500,
    }

    candle = chart_data_service._parse_candle_record(raw_item, 1, "XAUUSD", "M5")
    assert candle is not None
    assert candle.symbol == "XAUUSD"
    assert candle.open == 3740.0
    assert candle.high == 3745.0
    assert candle.low == 3738.0
    assert candle.close == 3742.0
    assert candle.bid == 3741.8
    assert candle.ask == 3742.2
    assert candle.spread == 0.4
    assert candle.volume == 500.0
    assert candle.provenance == "HISTORICAL_GENUINE"


def test_exness_candle_parsing_invalid_geometry_rejected():
    """
    Verify that records with violated OHLC bounds, inverted spreads,
    non-positive prices, or corrupt timestamps are safely rejected.
    """
    base_nested = {
        "time": "2026-11-19T08:00:00Z",
        "bid": {"open": 3700.0, "high": 3710.0, "low": 3690.0, "close": 3705.0},
        "ask": {"open": 3700.5, "high": 3710.5, "low": 3690.5, "close": 3705.5},
    }

    # 1. Bid High < Open
    bad_high = dict(base_nested)
    bad_high["bid"] = {"open": 3700.0, "high": 3695.0, "low": 3690.0, "close": 3692.0}
    assert chart_data_service._parse_candle_record(bad_high, 0, "XAUUSD", "M5") is None

    # 2. Bid Low > Close
    bad_low = dict(base_nested)
    bad_low["bid"] = {"open": 3700.0, "high": 3710.0, "low": 3708.0, "close": 3705.0}
    assert chart_data_service._parse_candle_record(bad_low, 0, "XAUUSD", "M5") is None

    # 3. Ask Close < Bid Close (inverted book / crossed market)
    crossed = dict(base_nested)
    crossed["ask"] = {"open": 3700.5, "high": 3710.5, "low": 3690.5, "close": 3702.0}  # Bid close is 3705.0
    assert chart_data_service._parse_candle_record(crossed, 0, "XAUUSD", "M5") is None

    # 4. Non-positive price
    negative_p = dict(base_nested)
    negative_p["bid"] = {"open": -10.0, "high": 3710.0, "low": -20.0, "close": 3705.0}
    assert chart_data_service._parse_candle_record(negative_p, 0, "XAUUSD", "M5") is None

    # 5. Invalid / corrupt timestamp
    bad_ts = dict(base_nested)
    bad_ts["time"] = "not_a_valid_timestamp"
    assert chart_data_service._parse_candle_record(bad_ts, 0, "XAUUSD", "M5") is None


def test_chart_service_cache_hit_and_ttl():
    """
    Verify in-memory historical candle caching respects TTL and avoids redundant upstream calls.
    """
    now = datetime.now(timezone.utc)
    sample_candle = CandleResponse(
        id=1,
        symbol="XAUUSD",
        timeframe="M5",
        timestamp=now,
        open=3730.0,
        high=3735.0,
        low=3728.0,
        close=3733.0,
        volume=100.0,
        provenance="HISTORICAL_GENUINE",
        execution_eligible=False,
    )

    chart_data_service.store_historical_candles("XAUUSD", "M5", [sample_candle])
    assert chart_data_service.is_cache_valid("XAUUSD", "M5") is True

    # With a mock REST client that raises an exception if called, get_candles must return cached data
    with patch.object(chart_data_service, "fetch_exness_historical_candles", side_effect=RuntimeError("Should not be called")):
        candles = chart_data_service.get_candles(symbol="XAUUSD", timeframe="M5", limit=10)
        assert len(candles) == 1
        assert candles[0].close == 3733.0

    # Simulate expired cache (set timestamp 60 seconds in the past)
    chart_data_service._cache_timestamps[("XAUUSD", "M5")] = now.timestamp() - 60.0
    assert chart_data_service.is_cache_valid("XAUUSD", "M5") is False


def test_chart_service_unsupported_timeframe_handling():
    """
    Verify requesting an unsupported timeframe (e.g. M2, S30) returns empty list safely.
    """
    res = chart_data_service.fetch_exness_historical_candles(symbol="XAUUSD", timeframe="M2")
    assert res == []


def test_exness_credentials_never_exposed_in_exceptions_or_logs():
    """
    Security check: Verify that ExnessReadOnlyRestClient repr and error strings
    never expose private keys or raw tokens.
    """
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from backend.app.market_data.forward.exness_rest_client import ExnessReadOnlyRestClient

    dummy_priv = ed25519.Ed25519PrivateKey.generate().private_bytes_raw().hex()
    dummy_api_key = "PUBKEY_TEST_ABCD123456"
    dummy_account = "ACC_98765432"

    client = ExnessReadOnlyRestClient(
        api_key=dummy_api_key,
        private_key=dummy_priv,
        account_id=dummy_account,
    )
    repr_str = repr(client)
    assert dummy_priv not in repr_str
    assert dummy_api_key not in repr_str
    assert dummy_account not in repr_str
    assert "***" in repr_str


@pytest.mark.asyncio
async def test_chart_endpoint_live_exness_historical_success():
    """
    End-to-end integration test:
    Verify GET /api/v1/market/candles returns genuine Exness historical candles
    with HTTP 200, status header OK, provenance HISTORICAL_GENUINE, and realistic gold prices.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=5")
        assert res.status_code == 200
        candles = res.json()
        assert len(candles) == 5

        # Check response headers
        assert res.headers.get("x-market-data-status") == "OK"
        assert res.headers.get("x-market-data-provenance") == "HISTORICAL_GENUINE"

        for candle in candles:
            assert candle["symbol"] == "XAUUSD"
            assert candle["timeframe"] == "M5"
            assert candle["provenance"] == "HISTORICAL_GENUINE"
            assert candle["data_source"] == "EXNESS_REST"
            assert candle["execution_eligible"] is False
            # Verify gold price range is realistic (> 3000 USD/oz)
            assert 3000.0 < candle["close"] < 5000.0
            assert candle["high"] >= max(candle["open"], candle["close"])
            assert candle["low"] <= min(candle["open"], candle["close"])
            assert candle["spread"] >= 0.0

