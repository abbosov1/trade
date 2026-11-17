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

    async def _run_ws_lifecycle(self) -> None:
        """Main WebSocket connection, authentication, subscription, and reconnection lifecycle."""
        reconnect_delay = 1.0

        while self._running:
            try:
                # 1. Discover and validate Access Point
                access_point = await self._resolve_access_point()
                parsed = urlparse(access_point)
                ws_host = parsed.netloc
                ws_path = f"/v1/server-events/accounts/{self.account_id}/ws/ticks"
                ws_url = f"wss://{ws_host}{ws_path}"

                # 2. Generate signed GET handshake headers
                headers = self._signer.sign_request(method="GET", path_with_query=ws_path)

                logger.info(f"Connecting to Exness WebSocket at {ws_host}...")
                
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

                    # Update session identity
                    self.reset_session()
                    reconnect_delay = 1.0  # Reset backoff on successful connect

                    # 4. Message ingestion loop
                    while self._running:
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=15.0)
                            data = json.loads(msg)
                            self._handle_incoming_message(data)
                        except asyncio.TimeoutError:
                            # Periodic heartbeat check
                            logger.debug("Exness WebSocket keepalive interval elapsed; connection active.")
                            continue

            except asyncio.CancelledError:
                logger.info("Exness WebSocket task cancelled.")
                break
            except Exception as e:
                self._connected = False
                logger.warning(f"Exness WebSocket connection error: {type(e).__name__}: {e}")

                if not self._running or not self.auto_reconnect:
                    break

                # Exponential backoff with random jitter
                jitter = random.uniform(0.1, 0.5)
                sleep_time = min(reconnect_delay + jitter, self.max_reconnect_delay)
                logger.info(f"Reconnecting to Exness in {sleep_time:.2f}s...")
                await asyncio.sleep(sleep_time)
                reconnect_delay = min(reconnect_delay * 2.0, self.max_reconnect_delay)

                # Force refresh access point after multiple connection failures
                if reconnect_delay >= 4.0:
                    self._cached_access_point = None

        self._connected = False
        self._active_ws = None

    def _handle_incoming_message(self, data: Dict[str, Any]) -> None:
        """Parse, normalize, and dispatch incoming WebSocket messages."""
        # 1. Check for subscription acknowledgement
        if data.get("id", "").startswith("ticks-") and data.get("code") == 200:
            logger.info(f"Exness subscription confirmed: {data}")
            self._connected = True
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

            self._connected = True
            self._last_quote = quote
            self._last_tick_time = p_ts
            self._ticks_received_count += 1

            # Dispatch to registered listeners
            self._notify_subscribers(quote)
