"""
Phase 9.4: Native Exness WebSocket Forward Market Data Connector.
Strictly read-only live tick streaming connector for XAU/USD.
Inherits from BaseMarketDataConnector and preserves institutional security invariants.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import random
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import websockets

from backend.app.core.config import settings
from backend.app.market_data.forward.base_connector import (
    BaseMarketDataConnector,
    ReadOnlySecurityError,
)
from backend.app.market_data.forward.exness_auth import ExnessSigner
from backend.app.market_data.forward.exness_rest_client import ExnessReadOnlyRestClient
from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardQuote,
)

logger = logging.getLogger(__name__)


class ExnessWebSocketConnector(BaseMarketDataConnector):
    """
    Native Exness WebSocket market data connector for XAU/USD.
    Streams real-time sub-second Bid/Ask ticks using official Ed25519 authentication.
    Strictly read-only: order and execution operations are strictly prohibited.
    """
    is_read_only: bool = True

    def __init__(
        self,
        api_key: Optional[str] = None,
        private_key: Optional[str] = None,
        account_id: Optional[str] = None,
        discovery_base_url: Optional[str] = None,
        symbol: str = "XAUUSD",
        source_id: str = "exness_live_primary",
        auto_reconnect: bool = True,
        max_reconnect_delay: float = 30.0,
    ):
        super().__init__(source_id=source_id, provenance=DataProvenance.LIVE_SOURCE)
        self.symbol = symbol.upper()
        self.source_type = "EXNESS_WEBSOCKET"
        
        # Load from arguments or fallback to settings/environment
        self.api_key = (api_key or getattr(settings, "EXN_API_KEY", None) or "").strip()
        self.private_key = (private_key or getattr(settings, "EXN_PRIVATE_KEY", None) or "").strip()
        self.account_id = str(account_id or getattr(settings, "EXN_ACCOUNT_ID", None) or "").strip().lstrip("#")
        self.discovery_base_url = (
            discovery_base_url or getattr(settings, "EXN_DISCOVERY_BASE_URL", "https://api.exness-api.com")
        ).rstrip("/")
        
        self.auto_reconnect = auto_reconnect
        self.max_reconnect_delay = max_reconnect_delay

        self._signer: Optional[ExnessSigner] = None
        self._rest_client: Optional[ExnessReadOnlyRestClient] = None
        self._cached_access_point: Optional[str] = None
        
        self._running: bool = False
        self._ws_task: Optional[asyncio.Task] = None
        self._last_quote: Optional[ForwardQuote] = None
        self._last_tick_time: Optional[datetime] = None
        self._ticks_received_count: int = 0
        self._active_ws = None
        self.app_receive_timeout_seconds: float = 15.0
        self._connection_attempt: int = 0
        self._has_established_once: bool = False
        self._connection_confirmed_for_attempt: bool = False
        self._last_disconnect_reason: Optional[str] = None
        self._last_disconnect_time: Optional[datetime] = None
        self._last_reconnect_delay: float = 0.0
        self._active_ws_host: Optional[str] = None
        self._app_receive_timeouts: int = 0
        self._last_app_receive_timeout_utc: Optional[datetime] = None
        self._termination_reason: Optional[str] = None
        self.connection_lifecycle_log: List[Dict[str, Any]] = []

        if self.api_key and self.private_key and self.account_id:
            try:
                self._signer = ExnessSigner(api_key=self.api_key, private_key=self.private_key)
                self._rest_client = ExnessReadOnlyRestClient(
                    api_key=self.api_key,
                    private_key=self.private_key,
                    account_id=self.account_id,
                    discovery_base_url=self.discovery_base_url,
                )
            except Exception as e:
                logger.error(f"Failed to initialize Exness signer or REST client: {e}")

    @property
    def has_credentials(self) -> bool:
        """Returns True if required credentials are configured."""
        return bool(self.api_key and self.private_key and self.account_id and self._signer)

    def is_connected(self) -> bool:
        return self._connected and self._running

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> Optional[ForwardQuote]:
        """Return the latest verified point-in-time streaming quote."""
        if not self._connected or not self._last_quote:
            return None
        if self._last_quote.normalized_symbol == symbol.upper():
            return self._last_quote
        return None

    def start(self) -> bool:
        """Synchronously launch the WebSocket connection task on the running asyncio event loop."""
        if not self.has_credentials:
            logger.warning("Exness credentials not configured; connector remaining offline.")
            self._connected = False
            return False

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        if not self._running:
            self._running = True
            self._ws_task = loop.create_task(self._run_ws_lifecycle())
        return True

    async def start_async(self) -> bool:
        """Asynchronously start the WebSocket connection loop."""
        if not self.has_credentials:
            logger.warning("Exness credentials not configured; connector remaining offline.")
            self._connected = False
            return False

        if not self._running:
            self._running = True
            loop = asyncio.get_running_loop()
            self._ws_task = loop.create_task(self._run_ws_lifecycle())
        return True

    def stop(self) -> None:
        """Gracefully disconnect and release WebSocket resources."""
        self._running = False
        self._connected = False
        if self._ws_task and not self._ws_task.done():
            self._ws_task.cancel()
            self._ws_task = None
        logger.info("Exness WebSocket connector stopped.")

    async def stop_async(self) -> None:
        """Asynchronously stop and close the WebSocket connection."""
        self.stop()
        if self._active_ws:
            try:
                await self._active_ws.close()
            except Exception:
                pass
            self._active_ws = None

    async def _resolve_access_point(self, force_refresh: bool = False) -> str:
        """Resolve Access Point URL via Exness REST client."""
        if self._cached_access_point and not force_refresh:
            return self._cached_access_point

        if not self._rest_client:
            raise RuntimeError("Exness REST client not initialized.")

        # Run discovery in executor or async
        loop = asyncio.get_running_loop()
        ap = await loop.run_in_executor(None, self._rest_client.discover_access_point, force_refresh)
        self._cached_access_point = ap
        return ap

    def _emit_lifecycle_event(
        self,
        event_name: str,
        *,
        reason: Optional[str] = None,
        reconnect_delay: Optional[float] = None,
        endpoint: Optional[str] = None,
        note: Optional[str] = None,
    ) -> None:
        """Emit an explicit, non-fabricated WebSocket lifecycle event to subscribers."""
        now_utc = datetime.now(timezone.utc)
        delay_val = reconnect_delay if reconnect_delay is not None else self._last_reconnect_delay
        payload: Dict[str, Any] = {
            "event": event_name,
            "timestamp": now_utc.isoformat(),
            "attempt_number": self._connection_attempt,
            "disconnect_reason": reason if reason is not None else self._last_disconnect_reason,
            "reconnect_delay_seconds": round(float(delay_val), 3) if delay_val is not None else 0.0,
            "reconnected_at_utc": now_utc.isoformat() if event_name == "RECONNECTED" else None,
            "session_id": self.feed_session_id,
            "endpoint": endpoint or self._active_ws_host or self.discovery_base_url,
            "is_reconnect": event_name == "RECONNECTED",
        }
        if note:
            payload["note"] = note
        self.connection_lifecycle_log.append(payload)
        self._notify_connection_event(event_name, **payload)

    def _confirm_attempt_connected(self) -> None:
        """Emit CONNECTED (initial) or RECONNECTED (recovery) once per established attempt."""
        if self._connection_confirmed_for_attempt:
            return
        self._connection_confirmed_for_attempt = True
        self._connected = True
        if not self._has_established_once:
            self._has_established_once = True
            self._emit_lifecycle_event("CONNECTED", reason=None, reconnect_delay=0.0)
        else:
            self._emit_lifecycle_event(
                "RECONNECTED",
                reason=self._last_disconnect_reason,
                reconnect_delay=self._last_reconnect_delay,
            )
            self._last_disconnect_reason = None

    async def _run_ws_lifecycle(self) -> None:
        """Main WebSocket connection, authentication, subscription, and reconnection lifecycle."""
        reconnect_delay = 1.0
        self._termination_reason = None

        try:
            while self._running:
                self._connection_attempt += 1
                self._connection_confirmed_for_attempt = False
                try:
                    # 1. Discover and validate Access Point
                    access_point = await self._resolve_access_point()
                    parsed = urlparse(access_point)
                    ws_host = parsed.netloc
                    self._active_ws_host = ws_host
                    ws_path = f"/v1/server-events/accounts/{self.account_id}/ws/ticks"
                    ws_url = f"wss://{ws_host}{ws_path}"

                    # 2. Generate signed GET handshake headers
                    headers = self._signer.sign_request(method="GET", path_with_query=ws_path)

                    self._emit_lifecycle_event("CONNECTING", endpoint=ws_host)
                    logger.info(f"Connecting to Exness WebSocket at {ws_host} (attempt #{self._connection_attempt})...")

                    async with websockets.connect(
                        ws_url,
                        additional_headers=headers,
                        subprotocols=["exness-ws-protocol"],
                        ping_interval=20,
                        ping_timeout=10,
                        close_timeout=5,
                    ) as ws:
                        self._active_ws = ws
                        logger.info("Exness WebSocket connection established and authenticated.")

                        # 3. Send subscription message for XAUUSD
                        sub_payload = {
                            "id": f"ticks-{self.symbol.lower()}",
                            "subscribe": {
                                "event": "ticks",
                                "instruments": [self.symbol.upper()],
                            },
                        }
                        await ws.send(json.dumps(sub_payload))
                        logger.info(f"Subscribed to Exness ticks for {self.symbol}.")

                        # Update session identity cleanly before receiving stream frames
                        self.reset_session()
                        reconnect_delay = 1.0

                        # 4. Message ingestion loop
                        while self._running:
                            try:
                                msg = await asyncio.wait_for(ws.recv(), timeout=self.app_receive_timeout_seconds)
                                data = json.loads(msg)
                                self._handle_incoming_message(data)
                            except asyncio.TimeoutError:
                                # Application receive timeout indicates quiet market/quote silence,
                                # NOT a disconnected WebSocket (transport Ping/Pong stays active in background).
                                self._app_receive_timeouts += 1
                                self._last_app_receive_timeout_utc = datetime.now(timezone.utc)
                                self._emit_lifecycle_event(
                                    "APP_RECEIVE_TIMEOUT",
                                    endpoint=ws_host,
                                    note=f"ws.recv({self.app_receive_timeout_seconds}s) timed out; socket open, zero heartbeat fabricated.",
                                )
                                logger.debug("Exness WebSocket app receive timeout elapsed; socket remains open.")
                                continue

                except asyncio.CancelledError:
                    self._termination_reason = "CANCELLED"
                    logger.info("Exness WebSocket task cancelled.")
                    break
                except Exception as e:
                    self._connected = False
                    self._connection_confirmed_for_attempt = False
                    self._last_disconnect_reason = f"{type(e).__name__}: {e}"
                    self._last_disconnect_time = datetime.now(timezone.utc)
                    self._emit_lifecycle_event(
                        "DISCONNECTED",
                        reason=self._last_disconnect_reason,
                        endpoint=self._active_ws_host,
                    )
                    logger.warning(f"Exness WebSocket connection error: {self._last_disconnect_reason}")

                    if not self._running:
                        self._termination_reason = "STOP_REQUESTED"
                        break
                    if not self.auto_reconnect:
                        self._termination_reason = "AUTO_RECONNECT_DISABLED"
                        break

                    # Exponential backoff with random jitter
                    jitter = random.uniform(0.1, 0.5)
                    sleep_time = min(reconnect_delay + jitter, self.max_reconnect_delay)
                    self._last_reconnect_delay = round(float(sleep_time), 3)
                    self._emit_lifecycle_event(
                        "RECONNECTING",
                        reason=self._last_disconnect_reason,
                        reconnect_delay=self._last_reconnect_delay,
                        endpoint=self._active_ws_host,
                    )
                    logger.info(f"Reconnecting to Exness in {sleep_time:.2f}s...")
                    await asyncio.sleep(sleep_time)
                    reconnect_delay = min(reconnect_delay * 2.0, self.max_reconnect_delay)

                    # Force refresh access point after multiple connection failures
                    if reconnect_delay >= 4.0:
                        self._cached_access_point = None
        finally:
            self._connected = False
            self._active_ws = None
            term_reason = self._termination_reason or ("STOP_REQUESTED" if not self._running else "LIFECYCLE_EXITED")
            self._emit_lifecycle_event("TERMINATED", reason=term_reason, endpoint=self._active_ws_host)

    def _handle_incoming_message(self, data: Dict[str, Any]) -> None:
        """Parse, normalize, and dispatch incoming WebSocket messages."""
        # 1. Check for subscription acknowledgement
        if data.get("id", "").startswith("ticks-") and data.get("code") == 200:
            logger.info(f"Exness subscription confirmed: {data}")
            self._confirm_attempt_connected()
            return

        # 2. Check for tick message
        instrument = data.get("instrument")
        bid = data.get("bid")
        ask = data.get("ask")
        raw_ts = data.get("timestamp")

        if instrument and bid is not None and ask is not None:
            if instrument.upper() != self.symbol:
                return

            receipt_time = datetime.now(timezone.utc)
            
            # Parse provider timestamp
            try:
                if isinstance(raw_ts, str):
                    p_ts = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    if p_ts.tzinfo is None:
                        p_ts = p_ts.replace(tzinfo=timezone.utc)
                else:
                    p_ts = receipt_time
            except Exception:
                p_ts = receipt_time

            b = float(bid)
            a = float(ask)
            stated_spread = round(a - b, 5)

            quote = ForwardQuote(
                instrument=self.symbol,
                provider_symbol=instrument.upper(),
                normalized_symbol=self.symbol,
                bid=b,
                ask=a,
                provider_timestamp=p_ts,
                receipt_timestamp=receipt_time,
                provider_sequence=None,
                source_id=self.source_id,
                source_type="EXNESS_WEBSOCKET",
                feed_session_id=self.feed_session_id,
                provenance=DataProvenance.LIVE_SOURCE,
                execution_eligible=True,
                data_quality_status="VALID",
                stated_spread=stated_spread,
                audit_metadata={
                    "access_point": self._cached_access_point,
                    "account_id": self.account_id,
                },
            )

            self._confirm_attempt_connected()
            self._last_quote = quote
            self._last_tick_time = p_ts
            self._ticks_received_count += 1

            # Dispatch to registered listeners
            self._notify_subscribers(quote)
