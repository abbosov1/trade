import json
import pytest
from starlette.testclient import TestClient
from backend.app.core.security import create_access_token
from backend.app.main import app
from backend.app.models.user import User
from backend.app.realtime.connection_manager import broadcaster
from backend.app.realtime.events import RealtimeEventEnvelope


def test_websocket_anonymous_and_authenticated_connection(test_trader: User):
    """Verify WebSocket handshake connection, welcome message, and ping-pong heartbeat."""
    client = TestClient(app)

    # 1. Anonymous connection allowed with default topics
    with client.websocket_connect("/api/v1/ws") as websocket:
        msg = websocket.receive_text()
        data = json.loads(msg)
        assert data["event_type"] == "connection.ack"
        assert data["payload"]["provenance"] == "LOCAL_SIMULATION"
        assert "market" in data["payload"]["subscribed_topics"]

        # Ping-pong heartbeat
        websocket.send_text(json.dumps({"action": "ping", "data": "ping123"}))
        pong_msg = websocket.receive_text()
        pong_data = json.loads(pong_msg)
        assert pong_data["event_type"] == "heartbeat.pong"
        assert pong_data["payload"]["echo"] == "ping123"

    # 2. Authenticated trader connection with valid JWT
    token = create_access_token(subject=test_trader.id, role=test_trader.role)
    with client.websocket_connect(f"/api/v1/ws?token={token}") as websocket:
        msg = websocket.receive_text()
        data = json.loads(msg)
        assert data["event_type"] == "connection.ack"
        assert data["payload"]["user_id"] == test_trader.id
        assert data["payload"]["role"] == "trader"


def test_websocket_rbac_topic_subscription(test_trader: User, test_admin: User):
    """Verify RBAC prevents non-admin users from subscribing to admin-only topics."""
    client = TestClient(app)

    # Trader attempts to subscribe to admin-only topic
    trader_token = create_access_token(subject=test_trader.id, role=test_trader.role)
    with client.websocket_connect(f"/api/v1/ws?token={trader_token}") as websocket:
        websocket.receive_text()  # connection.ack

        # Trader subscribes to admin topic -> rejected
        websocket.send_text(json.dumps({"action": "subscribe", "topic": "admin"}))
        sub_resp = json.loads(websocket.receive_text())
        assert sub_resp["payload"]["success"] is False
        assert sub_resp["payload"]["reason"] == "RBAC_REJECTED_UNAUTHORIZED_TOPIC"

        # Trader subscribes to market topic -> accepted
        websocket.send_text(json.dumps({"action": "subscribe", "topic": "market"}))
        market_resp = json.loads(websocket.receive_text())
        assert market_resp["payload"]["success"] is True


@pytest.mark.asyncio
async def test_websocket_envelope_and_broadcast_manager():
    """Verify RealtimeEventEnvelope preserves schema version, sequence, and LOCAL_SIMULATION provenance."""
    envelope = RealtimeEventEnvelope(
        event_type="market.quote",
        sequence=42,
        payload={"symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.25},
    )

    assert envelope.schema_version == "v1.0"
    assert envelope.source == "LOCAL_SIMULATION"
    assert envelope.sequence == 42
    assert envelope.event_type == "market.quote"
    assert envelope.payload["bid"] == 2650.0
