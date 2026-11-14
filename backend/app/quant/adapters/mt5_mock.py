from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
from backend.app.quant.adapters.mt5_base import MT5BrokerAdapterBase
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification


class MT5MockAdapter(MT5BrokerAdapterBase):
    """
    Mock implementation of MetaTrader 5 broker adapter for Linux CI and local testing.
    Faithfully simulates real MT5 broker responses, symbol discovery, and tick/candle streaming.
    """

    def __init__(self, broker_name: str = "MockMetaQuotes_ECN", server: str = "MetaQuotes-Demo"):
        self.broker_name = broker_name
        self.server = server
        self._connected = False
        self._symbol_registry: Dict[str, BrokerInstrumentSpecification] = {}
        self._seed_default_symbols()

    def _seed_default_symbols(self) -> None:
        """Seed realistic broker Gold variants and specifications."""
        now = datetime.now(timezone.utc)
        
        # 1. Standard Institutional Spot Gold (100 oz, 2 digits)
        self._symbol_registry["XAUUSD"] = BrokerInstrumentSpecification(
            symbol="XAUUSD",
            broker_name=self.broker_name,
            server=self.server,
            retrieval_timestamp=now,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=1.00,  # $1.00 per point for 100 oz
            contract_size=100.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            stops_level=30,   # 30 points = $0.30/oz minimum stop
            margin_initial=0.05,  # 5% (1:20 leverage)
            margin_maintenance=0.05,
            margin_currency="USD",
            profit_currency="USD",
            swap_long=-12.50,
            swap_short=4.20,
            swap_mode=1,
            swap_rollover3days=3,
            trade_mode=2,
            is_trading_allowed=True
        )

        # 2. Alternative Broker Symbol 'GOLD' (3 digits, 100 oz)
        self._symbol_registry["GOLD"] = BrokerInstrumentSpecification(
            symbol="GOLD",
            broker_name=self.broker_name,
            server=self.server,
            retrieval_timestamp=now,
            digits=3,
            point=0.001,
            tick_size=0.001,
            tick_value=0.10,
            contract_size=100.0,
            volume_min=0.01,
            volume_max=50.0,
            volume_step=0.01,
            stops_level=50,   # 50 points = $0.05/oz minimum stop
            margin_initial=0.05,
            margin_maintenance=0.05,
            margin_currency="USD",
            profit_currency="USD",
            swap_long=-14.00,
            swap_short=5.10,
            swap_mode=1,
            swap_rollover3days=3,
            trade_mode=2,
            is_trading_allowed=True
        )

        # 3. Mini Gold Contract 'XAUUSDm' (10 oz contract size!)
        self._symbol_registry["XAUUSDm"] = BrokerInstrumentSpecification(
            symbol="XAUUSDm",
            broker_name=self.broker_name,
            server=self.server,
            retrieval_timestamp=now,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.10,  # $0.10 per point for 10 oz
            contract_size=10.0,  # Mini lot = 10 troy ounces!
            volume_min=0.1,
            volume_max=200.0,
            volume_step=0.1,
            stops_level=40,
            margin_initial=0.02, # 1:50 leverage on mini
            margin_maintenance=0.02,
            margin_currency="USD",
            profit_currency="USD",
            swap_long=-1.20,
            swap_short=0.40,
            swap_mode=1,
            swap_rollover3days=3,
            trade_mode=2,
            is_trading_allowed=True
        )

    def initialize(self, credentials: Optional[Dict[str, Any]] = None) -> bool:
        self._connected = True
        return True

    def shutdown(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def get_terminal_info(self) -> Dict[str, Any]:
        return {
            "connected": self._connected,
            "broker_name": self.broker_name,
            "server": self.server,
            "terminal_build": 4350,
            "account_id": 987654321,
            "trade_allowed": True,
            "platform": "MetaTrader 5 (Mock/Simulation)"
        }

    def discover_gold_symbols(self) -> List[str]:
        return [spec.symbol for spec in self._symbol_registry.values()]

    def get_symbol_info(self, symbol: str) -> Optional[BrokerInstrumentSpecification]:
        clean = symbol.upper()
        for s_key, spec in self._symbol_registry.items():
            if s_key.upper() == clean or spec.symbol.upper() == clean:
                spec.retrieval_timestamp = datetime.now(timezone.utc)
                return spec
        return None

    def get_current_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        spec = self.get_symbol_info(symbol)
        if not spec:
            return None

        now = datetime.now(timezone.utc)
        base_price = 2650.00
        spread = 0.25
        bid = round(base_price - spread / 2, spec.digits)
        ask = round(base_price + spread / 2, spec.digits)

        return {
            "symbol": spec.symbol,
            "timestamp": now.isoformat(),
            "bid": bid,
            "ask": ask,
            "spread": spread,
            "last": base_price,
            "volume": 150
        }

    def get_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 1000
    ) -> pd.DataFrame:
        spec = self.get_symbol_info(symbol)
        if not spec:
            return pd.DataFrame()

        # Step delta according to timeframe
        tf_minutes = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}.get(timeframe.upper(), 5)
        
        # Generate timestamps
        timestamps = []
        curr = start_time
        while curr <= end_time and len(timestamps) < limit:
            timestamps.append(curr)
            curr += timedelta(minutes=tf_minutes)

        if not timestamps:
            return pd.DataFrame()

        # Generate realistic random walk prices for Gold around $2650
        np.random.seed(42)
        n = len(timestamps)
        returns = np.random.normal(0, 0.0005, n)
        prices = 2650.0 * np.cumprod(1 + returns)

        opens = np.round(prices, spec.digits)
        highs = np.round(prices * (1 + np.abs(np.random.normal(0, 0.0008, n))), spec.digits)
        lows = np.round(prices * (1 - np.abs(np.random.normal(0, 0.0008, n))), spec.digits)
        closes = np.round(prices * (1 + np.random.normal(0, 0.0003, n)), spec.digits)

        spread = 0.25
        bids = np.round(closes - spread / 2, spec.digits)
        asks = np.round(closes + spread / 2, spec.digits)
        volumes = np.round(np.random.uniform(50, 500, n), 1)

        return pd.DataFrame({
            "timestamp": timestamps,
            "symbol": spec.symbol,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
            "bid": bids,
            "ask": asks,
            "spread": spread,
            "data_source": "mt5_mock"
        })

    def get_historical_ticks(
        self,
        symbol: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 10000
    ) -> pd.DataFrame:
        spec = self.get_symbol_info(symbol)
        if not spec:
            return pd.DataFrame()

        timestamps = [start_time + timedelta(seconds=i) for i in range(min(limit, 100))]
        n = len(timestamps)
        base_bid = 2650.00
        spreads = np.random.uniform(0.15, 0.35, n)
        bids = np.round(base_bid + np.random.normal(0, 0.20, n), spec.digits)
        asks = np.round(bids + spreads, spec.digits)

        return pd.DataFrame({
            "timestamp": timestamps,
            "symbol": spec.symbol,
            "bid": bids,
            "ask": asks,
            "spread": np.round(asks - bids, spec.digits),
            "volume": np.random.randint(1, 10, n),
            "flags": 6  # TICK_FLAG_BID | TICK_FLAG_ASK
        })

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
