import json
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.core.security import create_access_token
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.models.user import User
from backend.app.realtime.connection_manager import broadcaster
from backend.app.realtime.events import RealtimeEventEnvelope
from backend.app.realtime.ticket import WebSocketTicketService


@pytest.mark.asyncio
async def test_websocket_anonymous_and_authenticated_connection(db_session: AsyncSession, test_trader: User):
    """Verify WebSocket handshake connection, welcome message, ticket authentication, and ping-pong heartbeat."""
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    try:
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

        # 2. Passing long-lived JWT token directly in query parameter is strictly rejected (WS_1008)
        raw_jwt = create_access_token(subject=test_trader.id, role=test_trader.role)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/v1/ws?token={raw_jwt}"):
                pass
        assert exc_info.value.code == 1008

        # 3. Authenticate using single-use ticket
        ticket_str = await WebSocketTicketService.create_ticket(db_session, user_id=test_trader.id, role=test_trader.role)
        with client.websocket_connect(f"/api/v1/ws?ticket={ticket_str}") as websocket:
            msg = websocket.receive_text()
            data = json.loads(msg)
            assert data["event_type"] == "connection.ack"
            assert data["payload"]["user_id"] == test_trader.id
            assert data["payload"]["role"] == "trader"

        # 4. Ticket replay must be rejected (single-use)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/v1/ws?ticket={ticket_str}"):
                pass
        assert exc_info.value.code == 1008

    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_websocket_rbac_topic_subscription(db_session: AsyncSession, test_trader: User, test_admin: User):
    """Verify RBAC prevents non-admin users from subscribing to admin-only topics."""
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    try:
        # Trader attempts to subscribe to admin-only topic using valid single-use ticket
        trader_ticket = await WebSocketTicketService.create_ticket(db_session, user_id=test_trader.id, role=test_trader.role)
        with client.websocket_connect(f"/api/v1/ws?ticket={trader_ticket}") as websocket:
            websocket.receive_text()  # connection.ack

            # Trader subscribes to admin topic -> rejected
            websocket.send_text(json.dumps({"action": "subscribe", "topic": "admin"}))
            sub_resp = json.loads(websocket.receive_text())
            assert sub_resp["payload"]["topics"]["admin"] is False

            # Trader subscribes to market topic -> accepted
            websocket.send_text(json.dumps({"action": "subscribe", "topic": "market"}))
            market_resp = json.loads(websocket.receive_text())
            assert market_resp["payload"]["topics"]["market"] is True

    finally:
        app.dependency_overrides.clear()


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
