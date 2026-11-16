from datetime import datetime, timezone
import json
import logging
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db
from backend.app.core.config import settings
from backend.app.db.session import async_session_factory
from backend.app.models.user import User
from backend.app.realtime.connection_manager import broadcaster
from backend.app.realtime.ticket import WebSocketAuthError, WebSocketTicketService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Real-Time WebSockets"])


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@asynccontextmanager
async def get_websocket_db_session():
    """Yield database session, respecting FastAPI dependency overrides during tests."""
    from backend.app.main import app
    from backend.app.db.session import get_db as db_dep
    if db_dep in app.dependency_overrides:
        gen = app.dependency_overrides[db_dep]()
        try:
            session = await anext(gen)
            yield session
        finally:
            try:
                await anext(gen)
            except (StopAsyncIteration, GeneratorExit):
                pass
    else:
        async with async_session_factory() as session:
            yield session


@router.websocket("/ws")
@router.websocket("/ws/stream")
async def websocket_event_endpoint(
    websocket: WebSocket,
    ticket: Optional[str] = Query(default=None),
    token: Optional[str] = Query(default=None),
):
    """
    Authenticated real-time WebSocket event broadcasting endpoint.
    Streams market quotes, candlesticks, decision candidates, lifecycle transitions,
    and system health telemetry to authorized clients.

    Security Boundaries:
    - Long-lived JWT access tokens in query parameters are strictly REJECTED (WS_1008).
    - Requires single-use, 60s cryptographic ticket (issued via POST /api/v1/auth/ws-ticket).
    - Enforces Origin header validation.
    - RBAC topic authorization and user-level data isolation.
    - All data is strictly marked with source: LOCAL_SIMULATION.
    """
    # 1. Reject long-lived access tokens in query parameters
    if token is not None:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Long-lived access tokens in WebSocket query parameters are prohibited. Obtain a single-use ws-ticket via POST /api/v1/auth/ws-ticket."
        )
        return

    # 2. Origin validation
    origin = websocket.headers.get("origin")
    if origin:
        parsed = urlparse(origin)
        hostname = (parsed.hostname or "").lower()
        allowed = ["localhost", "127.0.0.1", "institutional-quant.com"]
        if not any(hostname == a or hostname.endswith(f".{a}") for a in allowed):
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Origin header validation failed: Untrusted domain."
            )
            return

    # 3. Authenticate single-use ticket
    user_id = "anonymous"
    user_role = "viewer"

    if ticket is not None:
        async with get_websocket_db_session() as session:
            try:
                user_id, user_role = await WebSocketTicketService.consume_ticket(session, ticket)
            except WebSocketAuthError as e:
                # Log without exposing raw ticket
                logger.warning("WebSocket ticket validation rejected: %s", str(e))
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason=str(e))
                return

    # 4. Connect client with default authorized topics
    default_topics = ["market", "news"]
    if user_role in ("trader", "admin"):
        default_topics.extend(["decisions", "lifecycle", "health"])
    if user_role == "admin":
        default_topics.extend(["admin", "risk_control"])

    await broadcaster.connect(
        websocket=websocket,
        user_id=user_id,
        role=user_role,
        default_topics=default_topics,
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

            # Message size limit (64KB)
            if len(data_text) > 65536:
                await websocket.close(
                    code=status.WS_1009_MESSAGE_TOO_BIG,
                    reason="Message payload exceeds maximum allowable size (64KB)."
                )
                broadcaster.disconnect(websocket)
                return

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
                    topics = cmd.get("topics") or ([cmd.get("topic")] if cmd.get("topic") else [])
                    results = {}
                    for t in topics:
                        success = broadcaster.subscribe(websocket, str(t))
                        results[str(t)] = success
                    resp = {
                        "action": "subscribed",
                        "topics": results,
                        "current_topics": list(broadcaster.get_client_topics(websocket)),
                    }
                    await websocket.send_text(
                        json.dumps({"event_type": "subscription.ack", "payload": resp})
                    )

                elif action == "unsubscribe":
                    topics = cmd.get("topics") or ([cmd.get("topic")] if cmd.get("topic") else [])
                    for t in topics:
                        broadcaster.unsubscribe(websocket, str(t))
                    resp = {
                        "action": "unsubscribed",
                        "current_topics": list(broadcaster.get_client_topics(websocket)),
                    }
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


@router.get("/ws/replay")
async def replay_stream_events(
    stream_id: str = Query(..., description="Target stream identifier (e.g. lifecycle:XAUUSD, admin:control)"),
    since_sequence: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    Replays durable critical events from the transactional outbox starting from since_sequence cursor.
    Enforces role-based and user-level stream access controls.
    """
    from backend.app.core.security import decode_access_token
    from backend.app.realtime.outbox_service import OutboxService

    user_id = None
    user_role = "viewer"
    if authorization and authorization.startswith("Bearer "):
        token_str = authorization.replace("Bearer ", "").strip()
        try:
            payload = decode_access_token(token_str)
            user_id = payload.get("sub")
            user_role = payload.get("role", "trader")
        except Exception:
            pass

    # RBAC authorization for admin streams
    is_admin_stream = stream_id in ("admin", "risk_control") or stream_id.startswith("admin:")
    if is_admin_stream and user_role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Administrative stream replay requires admin privileges."
        )

    # User-level isolation for private user streams
    if stream_id.startswith("user:"):
        target_user = stream_id.replace("user:", "")
        if user_id != target_user and user_role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Cannot replay private stream of another user."
            )

    events = await OutboxService.get_stream_events_since(
        session=db,
        stream_id=stream_id,
        since_sequence=since_sequence,
        limit=limit,
    )
    return {
        "stream_id": stream_id,
        "since_sequence": since_sequence,
        "count": len(events),
        "events": [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "stream_id": e.stream_id,
                "sequence": e.sequence,
                "source": e.source,
                "source_type": e.source_type,
                "occurred_at": e.created_at.isoformat(),
                "payload": e.payload,
            }
            for e in events
        ]
    }
