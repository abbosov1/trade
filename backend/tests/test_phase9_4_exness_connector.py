"""
Phase 9.4: Native Exness Read-Only Market Data Connector Verification Suite.
Validates:
1. Ed25519 Request Signing & Authentication.
2. Strictly Read-Only REST Client with Path Allowlisting & Dynamic Discovery.
3. Native WebSocket Tick Connector & Quote Normalization.
4. Pipeline Integration (QuoteValidator, Deduplicator, Resampler).
5. Absolute Safety Invariants: No Mutating Methods, Zero Broker Orders, LIVE_TRADING_ENABLED=false.
"""

import asyncio
from datetime import datetime, timezone, timedelta
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.app.core.config import settings
from backend.app.market_data.forward.base_connector import ReadOnlySecurityError
from backend.app.market_data.forward.exness_auth import (
    ExnessSigner,
    ExnessAuthenticationError,
    EMPTY_BODY_HASH,
    base64url_encode,
)
from backend.app.market_data.forward.exness_rest_client import ExnessReadOnlyRestClient
from backend.app.market_data.forward.exness_connector import ExnessWebSocketConnector
from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthState,
    ForwardQuote,
)
from backend.app.market_data.forward.service import ForwardMarketDataService

# Test key vector (RFC 8032 validated Ed25519 key)
TEST_API_KEY = "exnsk-test-api-key-1234567890abcdef"
TEST_SECRET_HEX = "cf2c8619cdb8d45852b9f39f4a2fa3e3f56f07f8b2b5844370abe59af7539f91aa5ad930d81cc7b7846769cd9ab321e0b27a1a6881d125a4da588318bbddbf38"
TEST_ACCOUNT_ID = "17000732096"
TEST_GATEWAY = "https://api.exness-api.com"
TEST_ACCESS_POINT = "https://ap-58ee8e27.exness-api.com"


# ==============================================================================
# 1. AUTHENTICATION & SIGNING TESTS
# ==============================================================================

def test_exness_signer_initialization_and_key_validation():
    """Verify Ed25519 signer loads 128-hex key, verifies public key consistency, and rejects invalid keys."""
    # Valid 128-hex key
    signer = ExnessSigner(api_key=TEST_API_KEY, private_key=TEST_SECRET_HEX)
    assert signer.api_key == TEST_API_KEY
    assert "exnsk-te..." in repr(signer)
    assert TEST_SECRET_HEX not in repr(signer)
    assert TEST_SECRET_HEX not in str(signer)

    # Empty API key rejected
    with pytest.raises(ExnessAuthenticationError, match="EXN_API_KEY must be a non-empty string"):
        ExnessSigner(api_key="", private_key=TEST_SECRET_HEX)

    # Corrupt hex key rejected
    with pytest.raises(ExnessAuthenticationError):
        ExnessSigner(api_key=TEST_API_KEY, private_key="not-a-valid-hex-key")

    # Inconsistent key rejected (seed does not derive public key)
    corrupted_pub = TEST_SECRET_HEX[:64] + "0" * 64
    with pytest.raises(ExnessAuthenticationError, match="consistency validation failed"):
        ExnessSigner(api_key=TEST_API_KEY, private_key=corrupted_pub)


def test_exness_signer_empty_body_hash_and_signature_structure():
    """Verify empty-body hash equals official Exness constant and signed headers are properly formatted."""
    signer = ExnessSigner(api_key=TEST_API_KEY, private_key=TEST_SECRET_HEX)
    
    # Empty body hash check
    assert signer.compute_body_hash(b"") == EMPTY_BODY_HASH
    assert signer.compute_body_hash("") == EMPTY_BODY_HASH
    assert signer.compute_body_hash(None) == EMPTY_BODY_HASH

    path = f"/v1/trading/access-point?account_id={TEST_ACCOUNT_ID}"
    fixed_ts = 1773656070123
    headers = signer.sign_request(method="GET", path_with_query=path, timestamp=fixed_ts)

    # Required Exness headers
    assert headers["EXN-API-KEY"] == TEST_API_KEY
    assert headers["EXN-IDEMPOTENCY-KEY"] == ""
    assert headers["EXN-TIMESTAMP"] == str(fixed_ts)
    assert headers["EXN-SIGN-VERSION"] == "1"
    assert "EXN-DATA" in headers
    assert "EXN-SIGN" in headers

    # Unpadded base64url check
    assert "=" not in headers["EXN-DATA"]
    assert "=" not in headers["EXN-SIGN"]


def test_exness_signer_preserves_exact_path_and_query():
    """Verify signer preserves exact query order without normalizing or corrupting parameters."""
    signer = ExnessSigner(api_key=TEST_API_KEY, private_key=TEST_SECRET_HEX)
    
    path_with_query = "/v1/market-data/accounts/123/candles?instrument=XAUUSD&timeframe=M1&price_type=both"
    headers = signer.sign_request(method="GET", path_with_query=path_with_query, timestamp=1700000000000)

    # Decode EXN-DATA payload
    # Add padding back for base64url decode test
    raw_b64 = headers["EXN-DATA"]
    padding = "=" * ((4 - len(raw_b64) % 4) % 4)
    import base64
    payload_json = json.loads(base64.urlsafe_b64decode(raw_b64 + padding).decode("utf-8"))

    assert payload_json["path"] == path_with_query
    assert payload_json["method"] == "GET"
    assert payload_json["body_hash"] == EMPTY_BODY_HASH
    assert payload_json["sign_version"] == 1


# ==============================================================================
# 2. READ-ONLY REST CLIENT & PATH ALLOWLIST TESTS
# ==============================================================================

def test_exness_rest_client_path_allowlist_enforcement():
    """Verify REST client strictly permits allowlisted endpoints and blocks forbidden mutation paths."""
    client = ExnessReadOnlyRestClient(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
    )

    # Permitted paths should not raise security error during validation
    client._validate_path_security(f"/v1/trading/access-point?account_id={TEST_ACCOUNT_ID}")
    client._validate_path_security(f"/v1/configuration/accounts/{TEST_ACCOUNT_ID}/account")
    client._validate_path_security(f"/v1/configuration/accounts/{TEST_ACCOUNT_ID}/instruments")
    client._validate_path_security(f"/v1/configuration/accounts/{TEST_ACCOUNT_ID}/limits")
    client._validate_path_security(f"/v1/configuration/accounts/{TEST_ACCOUNT_ID}/instruments/XAUUSD/conditions")
    client._validate_path_security(f"/v1/market-data/accounts/{TEST_ACCOUNT_ID}/candles?instrument=XAUUSD&timeframe=M1")

    # Forbidden execution paths MUST raise ReadOnlySecurityError
    with pytest.raises(ReadOnlySecurityError, match="strictly forbidden"):
        client._validate_path_security(f"/v1/trading/accounts/{TEST_ACCOUNT_ID}/orders")

    with pytest.raises(ReadOnlySecurityError, match="strictly forbidden"):
        client._validate_path_security(f"/v1/trading/accounts/{TEST_ACCOUNT_ID}/positions")

    with pytest.raises(ReadOnlySecurityError, match="strictly forbidden"):
        client._validate_path_security(f"/v1/trading/accounts/{TEST_ACCOUNT_ID}/transfers")

    # Arbitrary unlisted paths MUST raise ReadOnlySecurityError
    with pytest.raises(ReadOnlySecurityError, match="not in the explicit Exness read-only allowlist"):
        client._validate_path_security("/v1/admin/debug/secret")


def test_exness_rest_client_mutating_methods_prohibited():
    """Verify HTTP POST, PUT, PATCH, DELETE are unconditionally blocked on REST client."""
    client = ExnessReadOnlyRestClient(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
    )

    with pytest.raises(ReadOnlySecurityError, match="HTTP POST is strictly prohibited"):
        client.post("/v1/trading/accounts/123/orders", json={})

    with pytest.raises(ReadOnlySecurityError, match="HTTP PUT is strictly prohibited"):
        client.put("/v1/trading/accounts/123/orders", json={})

    with pytest.raises(ReadOnlySecurityError, match="HTTP PATCH is strictly prohibited"):
        client.patch("/v1/trading/accounts/123/orders/1", json={})

    with pytest.raises(ReadOnlySecurityError, match="HTTP DELETE is strictly prohibited"):
        client.delete("/v1/trading/accounts/123/orders/1")


@patch("httpx.Client.get")
def test_exness_rest_client_mocked_discovery_and_endpoints(mock_get):
    """Test dynamic Access Point discovery, account details, conditions, limits, and candle fetching with mocks."""
    client = ExnessReadOnlyRestClient(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        discovery_base_url=TEST_GATEWAY,
    )

    # 1. Mock Access Point discovery response
    mock_resp_disc = MagicMock()
    mock_resp_disc.status_code = 200
    mock_resp_disc.json.return_value = {"access_point": TEST_ACCESS_POINT, "account_id": TEST_ACCOUNT_ID}
    mock_get.return_value = mock_resp_disc

    ap = client.discover_access_point()
    assert ap == TEST_ACCESS_POINT
    assert client._cached_access_point == TEST_ACCESS_POINT

    # 2. Mock Account details
    mock_resp_acc = MagicMock()
    mock_resp_acc.status_code = 200
    mock_resp_acc.json.return_value = {"account_id": TEST_ACCOUNT_ID, "is_demo": True, "account_name": "Works"}
    mock_get.return_value = mock_resp_acc

    acc = client.get_account_details()
    assert acc["account_id"] == TEST_ACCOUNT_ID
    assert acc["is_demo"] is True

    # 3. Mock Instrument conditions
    mock_resp_cond = MagicMock()
    mock_resp_cond.status_code = 200
    mock_resp_cond.json.return_value = {
        "instrument": "XAUUSD",
        "contract_size": "100",
        "volume_min": "0.01",
        "volume_max": "200",
        "volume_step": "0.01",
        "point_digits": 3,
        "calc_mode": "forex",
    }
    mock_get.return_value = mock_resp_cond

    cond = client.get_instrument_conditions("XAUUSD")
    assert cond["instrument"] == "XAUUSD"
    assert cond["contract_size"] == "100"
    assert cond["volume_min"] == "0.01"

    # 4. Mock Candles
    mock_resp_candles = MagicMock()
    mock_resp_candles.status_code = 200
    mock_resp_candles.json.return_value = [
        {
            "time": "2026-11-17T08:00:00Z",
            "bid": {"open": 3865.0, "high": 3866.0, "low": 3864.5, "close": 3865.5},
            "ask": {"open": 3865.25, "high": 3866.25, "low": 3864.75, "close": 3865.75},
            "volume": 50,
        }
    ]
    mock_get.return_value = mock_resp_candles

    candles = client.get_candles(
        symbol="XAUUSD",
        timeframe="M1",
        from_time=datetime(2026, 11, 17, 8, 0, tzinfo=timezone.utc),
        to_time=datetime(2026, 11, 17, 8, 5, tzinfo=timezone.utc),
    )
    assert len(candles) == 1
    assert candles[0]["bid"]["close"] == 3865.5


# ==============================================================================
# 3. WEBSOCKET CONNECTOR & TICK INGESTION TESTS
# ==============================================================================

def test_exness_connector_read_only_guards():
    """Verify ExnessWebSocketConnector strictly forbids broker execution methods."""
    connector = ExnessWebSocketConnector(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
    )
    assert connector.is_read_only is True
    assert connector.provenance == DataProvenance.LIVE_SOURCE
    assert connector.source_type == "EXNESS_WEBSOCKET"

    with pytest.raises(ReadOnlySecurityError):
        connector.order_send()

    with pytest.raises(ReadOnlySecurityError):
        connector.order_modify()

    with pytest.raises(ReadOnlySecurityError):
        connector.order_close()


def test_exness_connector_message_handling_and_quote_normalization():
    """Verify incoming raw Exness WebSocket tick messages are correctly parsed into ForwardQuote."""
    connector = ExnessWebSocketConnector(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        symbol="XAUUSD",
    )
    connector._cached_access_point = TEST_ACCESS_POINT

    received_quotes = []
    connector.subscribe(lambda q: received_quotes.append(q))

    # 1. Subscription ACK message
    ack_msg = {"id": "ticks-xauusd", "code": 200}
    connector._handle_incoming_message(ack_msg)
    assert connector.is_connected() is False  # becomes connected upon successful subscription ACK and running flag
    connector._running = True
    connector._handle_incoming_message(ack_msg)
    assert connector.is_connected() is True

    # 2. Tick message
    tick_msg = {
        "instrument": "XAUUSD",
        "bid": 3863.125,
        "ask": 3863.365,
        "timestamp": "2026-11-17T08:15:30.123Z",
    }
    connector._handle_incoming_message(tick_msg)

    assert len(received_quotes) == 1
    q = received_quotes[0]

    assert q.instrument == "XAUUSD"
    assert q.normalized_symbol == "XAUUSD"
    assert q.bid == 3863.125
    assert q.ask == 3863.365
    assert q.spread == 0.24
    assert q.mid_price == 3863.245
    assert q.provenance == DataProvenance.LIVE_SOURCE
    assert q.execution_eligible is True
    assert q.data_quality_status == "VALID"
    assert q.source_id == "exness_live_primary"
    assert q.source_type == "EXNESS_WEBSOCKET"
    assert q.provider_timestamp.tzinfo is not None

    # Latest quote cache check
    latest = connector.fetch_latest_quote("XAUUSD")
    assert latest is not None
    assert latest.bid == 3863.125


# ==============================================================================
# 4. PIPELINE INTEGRATION & FORWARD GATING TESTS
# ==============================================================================

def test_exness_quote_through_forward_market_service_pipeline():
    """Verify Exness ForwardQuote passes through service deduplication, validation, resampling, and gating."""
    connector = ExnessWebSocketConnector(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        symbol="XAUUSD",
    )
    service = ForwardMarketDataService(symbol="XAUUSD", connector=connector)
    connector._connected = True
    connector._running = True
    service.feed_monitor.set_connected(True)

    now = datetime.now(timezone.utc)
    quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=3862.50,
        ask=3862.75,
        provider_timestamp=now,
        receipt_timestamp=now,
        provider_sequence=1,
        source_id="exness_live_primary",
        source_type="EXNESS_WEBSOCKET",
        feed_session_id=connector.feed_session_id,
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
        data_quality_status="VALID",
        stated_spread=0.25,
    )

    # Ingest synchronous quotes (3 consecutive valid quotes trigger transition to HEALTHY)
    result = service.ingest_quote_sync(quote)
    assert result.status == "ACCEPTED"
    assert result.is_valid is True
    assert result.is_verified_forward_eligible is True
    assert result.execution_eligible is True
    assert service.get_latest_quote() == quote

    # Quotes 2 and 3 with progressive timestamps and sequence
    for seq in (2, 3):
        q_next = ForwardQuote(
            instrument="XAUUSD",
            provider_symbol="XAUUSD",
            normalized_symbol="XAUUSD",
            bid=3862.50 + seq * 0.1,
            ask=3862.75 + seq * 0.1,
            provider_timestamp=now + timedelta(seconds=seq),
            receipt_timestamp=now + timedelta(seconds=seq),
            provider_sequence=seq,
            source_id="exness_live_primary",
            source_type="EXNESS_WEBSOCKET",
            feed_session_id=connector.feed_session_id,
            provenance=DataProvenance.LIVE_SOURCE,
            execution_eligible=True,
            data_quality_status="VALID",
            stated_spread=0.25,
        )
        service.ingest_quote_sync(q_next)

    # Check feed health snapshot after 3 consecutive valid quotes
    health = service.get_feed_health()
    assert health.is_connected is True
    assert health.state == FeedHealthState.HEALTHY
    assert health.provenance == DataProvenance.LIVE_SOURCE


# ==============================================================================
# 5. ABSOLUTE SAFETY & INVARIANT TESTS
# ==============================================================================

def test_live_trading_remains_strictly_disabled():
    """Verify LIVE_TRADING_ENABLED cannot be toggled to True."""
    assert settings.LIVE_TRADING_ENABLED is False
    assert settings.TRADING_MODE in ("paper", "simulated", "backtest")

    with pytest.raises(ValueError, match="CRITICAL RISK VIOLATION: LIVE_TRADING_ENABLED is strictly prohibited"):
        settings.enforce_zero_budget_no_live(True, None)


def test_display_only_cannot_enter_forward_execution_gate():
    """Verify DISPLAY_ONLY demo quotes are strictly rejected by the verified forward execution gate."""
    service = ForwardMarketDataService(symbol="XAUUSD")
    now = datetime.now(timezone.utc)
    demo_quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=3860.0,
        ask=3860.25,
        provider_timestamp=now,
        receipt_timestamp=now,
        provenance=DataProvenance.DISPLAY_ONLY,
        execution_eligible=False,
    )

    eligible, reason = service.verify_forward_execution_gate(demo_quote)
    assert eligible is False
    assert "rejected" in reason.lower()
