"""
Phase 9: Provider-Independent Forward Market Data Connectors.
Provides strictly read-only abstract base connector, MT5 Bridge HTTP connector,
and Synthetic/Local streaming feed adapters for testing and replay.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import logging
from typing import Any, Callable, Dict, List, Optional
import uuid

import httpx

from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthSnapshot,
    FeedHealthState,
    ForwardQuote,
)

logger = logging.getLogger(__name__)


class ReadOnlySecurityError(PermissionError):
    """Raised if an illegal execution or order-sending operation is attempted on a read-only connector."""
    pass


class BaseMarketDataConnector(ABC):
    """
    Abstract base class for all forward market data connectors.
    Guarantees strict read-only operation: execution methods are explicitly prohibited.
    """
    is_read_only: bool = True

    def __init__(self, source_id: str, provenance: DataProvenance):
        self.source_id = source_id
        self.provenance = provenance
        self.feed_session_id = f"session_{uuid.uuid4().hex[:8]}"
        self._connected: bool = False
        self._reconnect_count: int = 0
        self._subscribers: List[Callable[[ForwardQuote], Any]] = []
        self._connection_subscribers: List[Callable[[str, Dict[str, Any]], Any]] = []

    # STRICT READ-ONLY SECURITY GUARDS: Broker execution is impossible
    def order_send(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("order_send is strictly prohibited on MarketDataConnector.")

    def order_modify(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("order_modify is strictly prohibited on MarketDataConnector.")

    def order_close(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("order_close is strictly prohibited on MarketDataConnector.")

    @abstractmethod
    def start(self) -> bool:
        """Initialize connection to the forward market data provider."""
        pass

    @abstractmethod
    def stop(self) -> None:
        """Gracefully disconnect and release network resources."""
        pass

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if connection is alive and verified."""
        pass

    @abstractmethod
    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> Optional[ForwardQuote]:
        """Fetch or return the latest available point-in-time quote."""
        pass

    def subscribe(self, callback: Callable[[ForwardQuote], Any]) -> None:
        """Register a consumer callback for streaming observations."""
        self._subscribers.append(callback)

    def _notify_subscribers(self, quote: ForwardQuote) -> None:
        for subscriber in self._subscribers:
            try:
                subscriber(quote)
            except Exception as e:
                logger.error(f"Error in forward quote subscriber {subscriber}: {e}")

    def subscribe_connection_event(self, callback: Callable[[str, Dict[str, Any]], Any]) -> None:
        """Register a callback for transport connection state events."""
        self._connection_subscribers.append(callback)

    def _notify_connection_event(self, event_name: str, **kwargs: Any) -> None:
        for subscriber in self._connection_subscribers:
            try:
                subscriber(event_name, kwargs)
            except Exception as e:
                logger.error(f"Error in connection event subscriber {subscriber}: {e}")

    def reset_session(self) -> str:
        """Reset feed session upon reconnect, updating session identity."""
        self.feed_session_id = f"session_{uuid.uuid4().hex[:8]}"
        self._reconnect_count += 1
        return self.feed_session_id


class MT5BridgeConnector(BaseMarketDataConnector):
    """
    Strictly read-only HTTP connector to Windows-hosted MetaTrader 5 Bridge Service.
    Connects to /health and /quote/{symbol} endpoints.
    Requires Bearer token authentication.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8001",
        api_token: Optional[str] = None,
        source_id: str = "mt5_bridge_primary",
        timeout_seconds: float = 5.0,
    ):
        super().__init__(source_id=source_id, provenance=DataProvenance.LIVE_SOURCE)
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token or "local_secure_bridge_token_987654321"
        self.timeout = timeout_seconds
        self._last_quote_time: Optional[datetime] = None

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    def start(self) -> bool:
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.get(f"{self.base_url}/health", headers=self._headers())
                if res.status_code == 200:
                    data = res.json()
                    # Verify both MT5 installed and connected
                    if data.get("mt5_installed") and data.get("mt5_connected"):
                        self._connected = True
                        return True
        except Exception as e:
            logger.debug(f"MT5 Bridge connection probe failed: {e}")
        self._connected = False
        return False

    def stop(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> Optional[ForwardQuote]:
        if not self._connected:
            return None

        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.get(f"{self.base_url}/quote/{symbol.upper()}", headers=self._headers())
                receipt_time = datetime.now(timezone.utc)
                if res.status_code == 200:
                    data = res.json()
                    raw_ts = data.get("timestamp")
                    if isinstance(raw_ts, str):
                        provider_ts = datetime.fromisoformat(raw_ts)
                        if provider_ts.tzinfo is None:
                            provider_ts = provider_ts.replace(tzinfo=timezone.utc)
                    else:
                        provider_ts = receipt_time

                    self._last_quote_time = provider_ts
                    quote = ForwardQuote(
                        instrument=symbol.upper(),
                        provider_symbol=data.get("symbol", symbol.upper()),
                        normalized_symbol=symbol.upper(),
                        bid=float(data["bid"]),
                        ask=float(data["ask"]),
                        provider_timestamp=provider_ts,
                        receipt_timestamp=receipt_time,
                        provider_sequence=None,
                        source_id=self.source_id,
                        source_type="MT5_BRIDGE_HTTP",
                        feed_session_id=self.feed_session_id,
                        provenance=DataProvenance.LIVE_SOURCE,
                        execution_eligible=True,
                        data_quality_status="VALID",
                        audit_metadata={"bridge_url": self.base_url},
                    )
                    self._notify_subscribers(quote)
                    return quote
        except Exception as e:
            logger.error(f"Error fetching quote from MT5 bridge: {e}")
            self._connected = False

        return None


class SyntheticForwardConnector(BaseMarketDataConnector):
    """
    Deterministic streaming quote generator and test harness.
    Used for unit testing, CI pipelines, local simulation, and edge case reproduction.
    All emitted quotes are strictly tagged with DataProvenance.LOCAL_SIMULATION.
    """

    def __init__(
        self,
        source_id: str = "synthetic_local_stream",
        initial_price: float = 2650.00,
        typical_spread: float = 0.25,
        sequence_start: int = 1,
    ):
        super().__init__(source_id=source_id, provenance=DataProvenance.LOCAL_SIMULATION)
        self.current_price = initial_price
        self.typical_spread = typical_spread
        self.current_sequence = sequence_start
        self._connected = True

    def start(self) -> bool:
        self._connected = True
        return True

    def stop(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def generate_quote(
        self,
        symbol: str = "XAUUSD",
        bid: Optional[float] = None,
        ask: Optional[float] = None,
        provider_timestamp: Optional[datetime] = None,
        receipt_timestamp: Optional[datetime] = None,
        sequence: Optional[int] = None,
        execution_eligible: bool = True,
        data_quality_status: str = "VALID",
        audit_metadata: Optional[Dict[str, Any]] = None,
    ) -> ForwardQuote:
        """Generate a controlled point-in-time forward quote."""
        now = datetime.now(timezone.utc)
        p_ts = provider_timestamp or now
        r_ts = receipt_timestamp or now
        if p_ts.tzinfo is None:
            p_ts = p_ts.replace(tzinfo=timezone.utc)
        if r_ts.tzinfo is None:
            r_ts = r_ts.replace(tzinfo=timezone.utc)

        seq = sequence if sequence is not None else self.current_sequence
        self.current_sequence = seq + 1

        b = bid if bid is not None else round(self.current_price - self.typical_spread / 2.0, 2)
        a = ask if ask is not None else round(self.current_price + self.typical_spread / 2.0, 2)

        quote = ForwardQuote(
            instrument=symbol.upper(),
            provider_symbol=symbol.upper(),
            normalized_symbol=symbol.upper(),
            bid=b,
            ask=a,
            provider_timestamp=p_ts,
            receipt_timestamp=r_ts,
            provider_sequence=seq,
            source_id=self.source_id,
            source_type="SYNTHETIC_TEST_ADAPTER",
            feed_session_id=self.feed_session_id,
            provenance=DataProvenance.LOCAL_SIMULATION,
            execution_eligible=execution_eligible,
            data_quality_status=data_quality_status,
            audit_metadata=audit_metadata or {},
        )
        self._notify_subscribers(quote)
        return quote

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> Optional[ForwardQuote]:
        if not self._connected:
            return None
        return self.generate_quote(symbol=symbol)
