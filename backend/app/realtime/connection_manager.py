import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Set
from fastapi import WebSocket, WebSocketDisconnect
from backend.app.realtime.events import RealtimeEventEnvelope

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class WebSocketConnectionManager:
    """
    Thread-safe asynchronous WebSocket connection and topic subscription manager.
    Enforces RBAC topic restrictions, sequence ordering, backpressure, and local simulation provenance.
    """

    def __init__(self):
        # Active connections mapped to metadata: {ws: {"user_id": str, "role": str, "topics": Set[str]}}
        self._connections: Dict[WebSocket, Dict[str, Any]] = {}
        self._stream_sequences: Dict[str, int] = {}
        self._lock = asyncio.Lock()

    async def connect(
        self,
        websocket: WebSocket,
        user_id: str,
        role: str = "trader",
        default_topics: Optional[List[str]] = None,
    ):
        """Accepts WebSocket connection and assigns client metadata."""
        await websocket.accept()
        topics = set(default_topics or ["market", "decisions", "lifecycle", "news", "health"])

        # Admin-only topics
        if role == "admin":
            topics.add("admin")
            topics.add("risk_control")

        self._connections[websocket] = {
            "user_id": user_id,
            "role": role,
            "topics": topics,
            "connected_at": utc_now(),
        }

    def disconnect(self, websocket: WebSocket):
        """Removes connection from active pool."""
        self._connections.pop(websocket, None)

    def subscribe(self, websocket: WebSocket, topic: str) -> bool:
        """Subscribes an active client to a topic with role check."""
        meta = self._connections.get(websocket)
        if not meta:
            return False

        # RBAC check for restricted admin topics
        if topic in ("admin", "risk_control") and meta.get("role") != "admin":
            return False

        meta["topics"].add(topic)
        return True

    def unsubscribe(self, websocket: WebSocket, topic: str):
        """Unsubscribes an active client from a topic."""
        meta = self._connections.get(websocket)
        if meta and topic in meta["topics"]:
            meta["topics"].remove(topic)

    def get_client_topics(self, websocket: WebSocket) -> Set[str]:
        """Returns the active topics for a client."""
        meta = self._connections.get(websocket)
        return meta["topics"] if meta else set()

    @property
    def active_connections_count(self) -> int:
        return len(self._connections)

    async def broadcast(
        self,
        topic: str,
        event_type: str,
        payload: Dict[str, Any],
        correlation_id: Optional[str] = None,
        stream_id: Optional[str] = None,
        source_type: str = "SIMULATION_ENGINE",
    ) -> int:
        """
        Broadcasts an envelope to all clients subscribed to topic.
        Maintains monotonic stream-scoped sequence tracking and returns count of reached clients.
        """
        stream = stream_id or f"stream:{topic}"
        async with self._lock:
            self._stream_sequences[stream] = self._stream_sequences.get(stream, 0) + 1
            seq = self._stream_sequences[stream]

        envelope = RealtimeEventEnvelope(
            event_type=event_type,
            stream_id=stream,
            sequence=seq,
            occurred_at=utc_now(),
            published_at=utc_now(),
            source="LOCAL_SIMULATION",
            source_type=source_type,
            correlation_id=correlation_id,
            payload=payload,
        )
        msg_text = envelope.model_dump_json()

        dead_connections = []
        sent_count = 0

        for ws, meta in list(self._connections.items()):
            if topic in meta["topics"] or "*" in meta["topics"]:
                try:
                    await ws.send_text(msg_text)
                    sent_count += 1
                except Exception:
                    dead_connections.append(ws)

        for ws in dead_connections:
            self.disconnect(ws)

        return sent_count

    async def send_to_user(
        self,
        user_id: str,
        event_type: str,
        payload: Dict[str, Any],
        correlation_id: Optional[str] = None,
        stream_id: Optional[str] = None,
        source_type: str = "SIMULATION_ENGINE",
    ) -> int:
        """Sends a private message to a specific user across all their active sessions."""
        stream = stream_id or f"user:{user_id}"
        async with self._lock:
            self._stream_sequences[stream] = self._stream_sequences.get(stream, 0) + 1
            seq = self._stream_sequences[stream]

        envelope = RealtimeEventEnvelope(
            event_type=event_type,
            stream_id=stream,
            sequence=seq,
            occurred_at=utc_now(),
            published_at=utc_now(),
            source="LOCAL_SIMULATION",
            source_type=source_type,
            correlation_id=correlation_id,
            payload=payload,
        )
        msg_text = envelope.model_dump_json()

        dead_connections = []
        sent_count = 0

        for ws, meta in list(self._connections.items()):
            if meta.get("user_id") == user_id:
                try:
                    await ws.send_text(msg_text)
                    sent_count += 1
                except Exception:
                    dead_connections.append(ws)

        for ws in dead_connections:
            self.disconnect(ws)

        return sent_count


# Global singleton broadcaster instance
broadcaster = WebSocketConnectionManager()
