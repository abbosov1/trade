"""
Phase 9.5.3: Isolated Genuine Chart Data Pipeline.
Provides verified historical Exness candles and finalized forward bars for chart visualization.
Guarantees strict data isolation: chart data never silently enters protected research,
Phase 4 backtesting, Phase 5 decisions, Phase 7 lifecycle, or Phase 8 execution.
Enforces non-negotiable OHLC invariants, timestamp ordering, and explicit provenance tagging.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Dict, List, Optional, Tuple

from backend.app.core.config import settings
from backend.app.market_data.forward.models import DataProvenance, ForwardBar
from backend.app.market_data.forward.validator import CandleValidator
from backend.app.schemas.market import CandleResponse

logger = logging.getLogger(__name__)


class ChartDataService:
    """
    Isolated Chart Data Service.
    Retrieves genuine historical Exness candles and finalized causal forward bars.
    Never fabricates missing history or falls back to synthetic mock prices
    unless demo mode is explicitly requested.
    """

    def __init__(self):
        # Isolated in-memory cache for historical candles: (symbol, timeframe) -> List[CandleResponse]
        self._historical_cache: Dict[Tuple[str, str], List[CandleResponse]] = {}

    def clear_cache(self) -> None:
        """Clear isolated in-memory historical candle cache."""
        self._historical_cache.clear()

    def store_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        candles: List[CandleResponse],
    ) -> None:
        """
        Store validated genuine historical candles in the isolated cache.
        Guarantees isolation from persistent execution and backtest tables.
        """
        key = (symbol.upper(), timeframe.upper())
        self._historical_cache[key] = candles

    def fetch_exness_historical_candles(
        self,
        symbol: str = "XAUUSD",
        timeframe: str = "M5",
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 150,
    ) -> List[CandleResponse]:
        """
        Fetch genuine historical candles from Exness Read-Only REST API when credentials are present.
        Validates OHLC bounds and timestamps. Never creates synthetic candles on failure.
        """
        api_key = getattr(settings, "EXN_API_KEY", None)
        private_key = getattr(settings, "EXN_PRIVATE_KEY", None)
        account_id = getattr(settings, "EXN_ACCOUNT_ID", None)

        if not (api_key and private_key and account_id):
            logger.debug("Exness API credentials not configured; historical REST retrieval skipped.")
            return []

        try:
            from backend.app.market_data.forward.exness_rest_client import ExnessReadOnlyRestClient
            client = ExnessReadOnlyRestClient(
                api_key=api_key,
                private_key=private_key,
                account_id=account_id,
                discovery_base_url=getattr(settings, "EXN_DISCOVERY_BASE_URL", "https://api.exness-api.com"),
            )
            raw_candles = client.get_candles(
                symbol=symbol.upper(),
                timeframe=timeframe.upper(),
                from_time=start_time,
                to_time=end_time,
                price_type="both",
            )
        except Exception as e:
            logger.warning(f"Failed to fetch Exness historical candles: {e}")
            return []

        validated: List[CandleResponse] = []
        for idx, item in enumerate(raw_candles):
            try:
                # Exness candle schema parsing
                ts_str = item.get("timestamp") or item.get("time")
                if not ts_str:
                    continue
                if isinstance(ts_str, (int, float)):
                    ts = datetime.fromtimestamp(ts_str, tz=timezone.utc)
                else:
                    ts = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))

                o = float(item["open"])
                h = float(item["high"])
                l = float(item["low"])
                c = float(item["close"])
                v = float(item.get("volume", item.get("tick_volume", 0.0)))
                bid = float(item.get("bid", c))
                ask = float(item.get("ask", c))
                spread = round(ask - bid, 2) if ask >= bid else 0.0

                # Validate finite positive values
                if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(l) and math.isfinite(c)):
                    continue
                if o <= 0 or h <= 0 or l <= 0 or c <= 0:
                    continue
                if h < max(o, c) - 1e-6 or l > min(o, c) + 1e-6:
                    continue

                candle = CandleResponse(
                    id=idx + 1,
                    symbol=symbol.upper(),
                    timeframe=timeframe.upper(),
                    timestamp=ts,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=v,
                    bid=bid,
                    ask=ask,
                    spread=spread,
                    data_source="EXNESS_REST",
                    provenance="HISTORICAL_GENUINE",
                    execution_eligible=False,
                )
                validated.append(candle)
            except (ValueError, KeyError, TypeError) as parse_err:
                logger.debug(f"Skipping malformed Exness candle record: {parse_err}")
                continue

        # Sort ascending by timestamp
        validated.sort(key=lambda x: x.timestamp)
        if validated:
            self.store_historical_candles(symbol, timeframe, validated)
        return validated[-limit:] if limit else validated

    def get_forward_bars_as_candles(
        self,
        timeframe: str = "M5",
        symbol: str = "XAUUSD",
    ) -> List[CandleResponse]:
        """
        Retrieve finalized causal forward bars from ForwardMarketDataService.
        Validates OHLC geometry via CandleValidator and maps to CandleResponse with LIVE_SOURCE provenance.
        """
        from backend.app.api.v1.market import forward_market_service

        raw_bars: List[ForwardBar] = forward_market_service.get_bars(timeframe=timeframe)
        if not raw_bars:
            return []

        candles: List[CandleResponse] = []
        for idx, bar in enumerate(raw_bars):
            # Only finalized bars are chart-eligible
            if not bar.is_finalized:
                continue

            # Validate bar invariants
            val_res = CandleValidator.validate_bar(bar)
            if not val_res.is_valid:
                logger.warning(
                    f"Forward bar {bar.interval_start} failed candle validation: {val_res.rejection_reasons}"
                )
                continue

            bid_close = bar.bid_close if bar.bid_close is not None else bar.close
            ask_close = bar.ask_close if bar.ask_close is not None else bar.close
            spread = round(ask_close - bid_close, 2) if ask_close >= bid_close else 0.0

            candle = CandleResponse(
                id=100000 + idx,
                symbol=bar.symbol.upper(),
                timeframe=bar.timeframe.upper(),
                timestamp=bar.interval_start,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=float(bar.tick_volume or bar.tick_count or 1),
                bid=bid_close,
                ask=ask_close,
                spread=spread,
                data_source="EXNESS_RESAMPLER",
                provenance=DataProvenance.LIVE_SOURCE.value,
                execution_eligible=False,
            )
            candles.append(candle)

        return candles

    def get_candles(
        self,
        symbol: str = "XAUUSD",
        timeframe: str = "M5",
        limit: int = 150,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        include_demo: bool = False,
    ) -> List[CandleResponse]:
        """
        Authoritative genuine chart candle retriever.
        1. Queries finalized live forward bars (LIVE_SOURCE).
        2. Queries isolated genuine historical Exness cache or REST client (HISTORICAL_GENUINE).
        3. Merges and deduplicates chronologically.
        4. If no genuine candles exist:
           - if include_demo=True: returns demonstration candles (DISPLAY_ONLY).
           - if include_demo=False: returns [] (empty list). Never fabricates mock prices.
        """
        symbol = symbol.upper()
        timeframe = timeframe.upper()

        # 1. Fetch finalized live forward bars
        live_candles = self.get_forward_bars_as_candles(timeframe=timeframe, symbol=symbol)

        # 2. Fetch genuine historical candles (cache or REST)
        key = (symbol, timeframe)
        hist_candles = self._historical_cache.get(key, [])
        if not hist_candles:
            hist_candles = self.fetch_exness_historical_candles(
                symbol=symbol,
                timeframe=timeframe,
                start_time=start_time,
                end_time=end_time,
                limit=limit,
            )

        # 3. Merge genuine sources without overwriting live forward bars
        merged: Dict[int, CandleResponse] = {}  # unix_second -> CandleResponse

        # Add historical first
        for c in hist_candles:
            sec = int(c.timestamp.timestamp())
            merged[sec] = c

        # Live bars take precedence for any overlapping interval
        for c in live_candles:
            sec = int(c.timestamp.timestamp())
            merged[sec] = c

        # Sort ascending by timestamp
        all_genuine = sorted(merged.values(), key=lambda x: x.timestamp)

        # Apply time filters if requested
        if start_time:
            st = start_time if start_time.tzinfo else start_time.replace(tzinfo=timezone.utc)
            all_genuine = [c for c in all_genuine if c.timestamp >= st]
        if end_time:
            et = end_time if end_time.tzinfo else end_time.replace(tzinfo=timezone.utc)
            all_genuine = [c for c in all_genuine if c.timestamp <= et]

        if all_genuine:
            return all_genuine[-limit:] if limit else all_genuine

        # 4. Fallback handling: Only provide mock candles if include_demo is explicitly enabled
        if include_demo:
            from backend.app.quant.adapters.mt5_mock import MT5MockAdapter
            adapter = MT5MockAdapter()
            end = end_time or datetime.now(timezone.utc)
            tf_minutes = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}.get(timeframe, 5)
            start = start_time or (end - timedelta(minutes=tf_minutes * limit))
            df = adapter.get_historical_candles(symbol, timeframe, start, end, limit=limit)
            if not df.empty:
                synthetic_candles = []
                for idx, (_, row) in enumerate(df.iterrows()):
                    candle = CandleResponse(
                        id=idx + 1,
                        symbol=str(row["symbol"]).upper(),
                        timeframe=timeframe,
                        timestamp=row["timestamp"],
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=float(row["volume"]),
                        bid=float(row["bid"]),
                        ask=float(row["ask"]),
                        spread=float(row["spread"]),
                        data_source="DISPLAY_ONLY",
                        provenance=DataProvenance.DISPLAY_ONLY.value,
                        execution_eligible=False,
                    )
                    synthetic_candles.append(candle)
                return synthetic_candles

        # Genuine mode with no data: return empty list
        return []


# Module singleton for chart data pipeline
chart_data_service = ChartDataService()
