from datetime import datetime, timezone
import json
import logging
from typing import Optional
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select
from backend.app.core.security import decode_access_token
from backend.app.db.session import async_session_factory
from backend.app.models.user import User
from backend.app.realtime.connection_manager import broadcaster

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Real-Time WebSockets"])


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@router.websocket("/ws")
@router.websocket("/ws/stream")
async def websocket_event_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
):
    """
    Authenticated real-time WebSocket event broadcasting endpoint.
    Streams market quotes, candlesticks, decision candidates, lifecycle transitions,
    and system health telemetry to authorized frontend clients.
    All data is strictly marked with source: LOCAL_SIMULATION.
    """
    user_id = "anonymous"
    user_role = "viewer"

    # Authenticate token if provided
    if token:
        try:
            payload = decode_access_token(token)
            sub = payload.get("sub")
            role = payload.get("role", "trader")
            if sub:
                user_id = str(sub)
                user_role = str(role)
        except Exception as e:
            # Reject invalid token
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid authentication token.")
            return

    # Connect client
    await broadcaster.connect(
        websocket=websocket,
        user_id=user_id,
        role=user_role,
        default_topics=["market", "decisions", "lifecycle", "news", "health"],
    )

    try:
        # Send initial welcome envelope
        welcome_payload = {
            "action": "connected",
            "user_id": user_id,
            "role": user_role,
            "subscribed_topics": list(broadcaster.get_client_topics(websocket)),
            "provenance": "LOCAL_SIMULATION",
            "server_time": utc_now().isoformat(),
        }
        await websocket.send_text(
            json.dumps({"event_type": "connection.ack", "payload": welcome_payload})
        )

        while True:
            data_text = await websocket.receive_text()
            try:
                cmd = json.loads(data_text)
                action = cmd.get("action")

                if action == "ping":
                    pong = {
                        "action": "pong",
                        "timestamp": utc_now().isoformat(),
                        "echo": cmd.get("data"),
                    }
                    await websocket.send_text(
                        json.dumps({"event_type": "heartbeat.pong", "payload": pong})
                    )

                elif action == "subscribe":
                    topic = cmd.get("topic")
                    if topic:
                        success = broadcaster.subscribe(websocket, str(topic))
                        resp = {
                            "action": "subscribed",
                            "topic": topic,
                            "success": success,
                            "reason": None if success else "RBAC_REJECTED_UNAUTHORIZED_TOPIC",
                        }
                        await websocket.send_text(
                            json.dumps({"event_type": "subscription.ack", "payload": resp})
                        )

                elif action == "unsubscribe":
                    topic = cmd.get("topic")
                    if topic:
                        broadcaster.unsubscribe(websocket, str(topic))
                        resp = {"action": "unsubscribed", "topic": topic, "success": True}
                        await websocket.send_text(
                            json.dumps({"event_type": "subscription.ack", "payload": resp})
                        )

            except json.JSONDecodeError:
                await websocket.send_text(
                    json.dumps({
                        "event_type": "error",
                        "payload": {"detail": "Invalid JSON text message received."},
                    })
                )

    except WebSocketDisconnect:
        broadcaster.disconnect(websocket)
    except Exception as e:
        broadcaster.disconnect(websocket)
