from datetime import datetime
from typing import Any, Dict, List, Optional
import httpx
import pandas as pd
from backend.app.quant.adapters.mt5_base import MT5BrokerAdapterBase
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification


class MT5BridgeClient(MT5BrokerAdapterBase):
    """
    HTTP/REST Client connecting the Linux backend to a trusted Windows-hosted MT5 bridge service.
    Enforces strict read-only operation and error diagnostics.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8001",
        api_token: Optional[str] = None,
        timeout_seconds: float = 10.0
    ):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.timeout = timeout_seconds
        self._connected = False

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    def initialize(self, credentials: Optional[Dict[str, Any]] = None) -> bool:
        """Verify connectivity to the Windows MT5 Bridge service."""
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.get(f"{self.base_url}/health", headers=self._headers())
                if res.status_code == 200 and res.json().get("status") == "healthy":
                    self._connected = True
                    return True
        except Exception:
            self._connected = False
        return False

    def shutdown(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def get_terminal_info(self) -> Dict[str, Any]:
        if not self._connected:
            return {"connected": False, "error": "MT5 Bridge not connected"}
        with httpx.Client(timeout=self.timeout) as client:
            res = client.get(f"{self.base_url}/terminal-info", headers=self._headers())
            res.raise_for_status()
            return res.json()

    def discover_gold_symbols(self) -> List[str]:
        if not self._connected:
            return []
        with httpx.Client(timeout=self.timeout) as client:
            res = client.get(f"{self.base_url}/symbols/gold", headers=self._headers())
            res.raise_for_status()
            return res.json().get("symbols", [])

    def get_symbol_info(self, symbol: str) -> Optional[BrokerInstrumentSpecification]:
        if not self._connected:
            return None
        with httpx.Client(timeout=self.timeout) as client:
            res = client.get(f"{self.base_url}/symbols/{symbol}/spec", headers=self._headers())
            if res.status_code == 404:
                return None
            res.raise_for_status()
            return BrokerInstrumentSpecification.from_dict(res.json())

    def get_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 1000
    ) -> pd.DataFrame:
        if not self._connected:
            return pd.DataFrame()
        params = {
            "symbol": symbol,
            "timeframe": timeframe,
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "limit": limit
        }
        with httpx.Client(timeout=self.timeout) as client:
            res = client.get(f"{self.base_url}/candles", params=params, headers=self._headers())
            res.raise_for_status()
            data = res.json()
            if not data:
                return pd.DataFrame()
            df = pd.DataFrame(data)
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df["data_source"] = "mt5_bridge"
            return df

    def get_historical_ticks(
        self,
        symbol: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 10000
    ) -> pd.DataFrame:
        if not self._connected:
            return pd.DataFrame()
        params = {
            "symbol": symbol,
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "limit": limit
        }
        with httpx.Client(timeout=self.timeout) as client:
            res = client.get(f"{self.base_url}/ticks", params=params, headers=self._headers())
            res.raise_for_status()
            data = res.json()
            if not data:
                return pd.DataFrame()
            df = pd.DataFrame(data)
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df["data_source"] = "mt5_bridge"
            return df

    def get_current_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        if not self._connected:
            return None
        with httpx.Client(timeout=self.timeout) as client:
            res = client.get(f"{self.base_url}/quote/{symbol}", headers=self._headers())
            if res.status_code == 404:
                return None
            res.raise_for_status()
            return res.json()

    def calc_margin(self, symbol: str, side: str, volume: float, price: float) -> Optional[float]:
        spec = self.get_symbol_info(symbol)
        if not spec:
            return None
        return spec.calculate_margin(volume_lots=volume, entry_price=price)

    def calc_profit(
        self,
        symbol: str,
        side: str,
        volume: float,
        open_price: float,
        close_price: float
    ) -> Optional[float]:
        spec = self.get_symbol_info(symbol)
        if not spec:
            return None
        return spec.calculate_profit(side=side, volume_lots=volume, open_price=open_price, close_price=close_price)
