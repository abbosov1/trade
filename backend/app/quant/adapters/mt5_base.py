from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional
import pandas as pd
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification


class MT5BrokerAdapterBase(ABC):
    """
    Abstract Base Class for MetaTrader 5 Market Data and Broker Specification Adapters.
    
    STRICT READ-ONLY SAFETY INVARIANT:
    This adapter is strictly restricted to market data ingestion, instrument specification inspection,
    and read-only margin/profit modeling. Order execution methods are strictly blocked.
    """

    @abstractmethod
    def initialize(self, credentials: Optional[Dict[str, Any]] = None) -> bool:
        """Initialize connection to MetaTrader 5 terminal or bridge service."""
        pass

    @abstractmethod
    def shutdown(self) -> None:
        """Gracefully terminate connection to terminal or bridge."""
        pass

    @abstractmethod
    def is_connected(self) -> bool:
        """Verify active health status of connection."""
        pass

    @abstractmethod
    def get_terminal_info(self) -> Dict[str, Any]:
        """Retrieve broker, server, terminal build version, and account ID (read-only)."""
        pass

    @abstractmethod
    def discover_gold_symbols(self) -> List[str]:
        """Automatically scan available broker symbols and discover Gold variants (e.g. XAUUSD, GOLD, XAUUSDm)."""
        pass

    @abstractmethod
    def get_symbol_info(self, symbol: str) -> Optional[BrokerInstrumentSpecification]:
        """Retrieve detailed point-in-time instrument specifications for the given symbol."""
        pass

    @abstractmethod
    def get_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 1000
    ) -> pd.DataFrame:
        """
        Retrieve normalized chronological candlestick data from broker history.
        Must return columns: timestamp (UTC), symbol, open, high, low, close, volume, bid, ask, spread, data_source='mt5'.
        """
        pass

    @abstractmethod
    def get_historical_ticks(
        self,
        symbol: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 10000
    ) -> pd.DataFrame:
        """
        Retrieve granular historical tick data.
        Must return columns: timestamp (UTC), symbol, bid, ask, spread, volume, flags.
        """
        pass

    @abstractmethod
    def get_current_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Retrieve real-time executable bid, ask, and spread for the specified symbol."""
        pass

    @abstractmethod
    def calc_margin(self, symbol: str, side: str, volume: float, price: float) -> Optional[float]:
        """Read-only calculation of required margin using broker specification."""
        pass

    @abstractmethod
    def calc_profit(
        self,
        symbol: str,
        side: str,
        volume: float,
        open_price: float,
        close_price: float
    ) -> Optional[float]:
        """Read-only calculation of expected gross profit/loss in account deposit currency."""
        pass

    # =========================================================================
    # HARD READ-ONLY SAFETY GUARD: EXECUTION PROHIBITION
    # =========================================================================
    def order_send(self, *args, **kwargs) -> Any:
        raise PermissionError(
            "CRITICAL SAFETY VIOLATION: order_send() is strictly forbidden! "
            "The platform operates strictly as a paper/read-only system."
        )

    def order_modify(self, *args, **kwargs) -> Any:
        raise PermissionError(
            "CRITICAL SAFETY VIOLATION: order_modify() is strictly forbidden in read-only mode."
        )

    def order_close(self, *args, **kwargs) -> Any:
        raise PermissionError(
            "CRITICAL SAFETY VIOLATION: order_close() is strictly forbidden in read-only mode."
        )
