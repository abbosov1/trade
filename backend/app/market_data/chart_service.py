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
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.app.core.config import settings
from backend.app.market_data.forward.models import DataProvenance, ForwardBar
from backend.app.market_data.forward.validator import CandleValidator
from backend.app.schemas.market import CandleResponse

logger = logging.getLogger(__name__)

# Exness REST natively supported timeframes
SUPPORTED_EXNESS_TIMEFRAMES: Set[str] = {"M1", "M5", "M15", "H1", "H4", "D1"}


class ChartDataService:
    """
    Isolated Chart Data Service.
    Retrieves genuine historical Exness candles and finalized causal forward bars.
    Never fabricates missing history or falls back to synthetic mock prices
    unless demo mode is explicitly requested.
    """

    DEFAULT_CACHE_TTL_SECONDS: float = 60.0

    def __init__(self, cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS):
        # Isolated in-memory cache for historical candles: (symbol, timeframe) -> List[CandleResponse]
        self._historical_cache: Dict[Tuple[str, str], List[CandleResponse]] = {}
        # Timestamp when cache entry was last updated: (symbol, timeframe) -> unix_timestamp
        self._cache_timestamps: Dict[Tuple[str, str], float] = {}
        self.cache_ttl_seconds = cache_ttl_seconds
        self._exness_client: Optional[Any] = None
        self._exness_client_key: Optional[Tuple[str, str, str]] = None

    def clear_cache(self) -> None:
        """Clear isolated in-memory historical candle cache and timestamps."""
        self._historical_cache.clear()
        self._cache_timestamps.clear()
        self._exness_client = None
        self._exness_client_key = None

    def _get_exness_client(self, api_key: str, private_key: str, account_id: str) -> Any:
        """Reuse authenticated read-only client so access-point discovery is cached across fetches."""
        from backend.app.market_data.forward.exness_rest_client import ExnessReadOnlyRestClient
        discovery_url = getattr(settings, "EXN_DISCOVERY_BASE_URL", "https://api.exness-api.com")
        client_key = (api_key, account_id, discovery_url)
        if self._exness_client is None or self._exness_client_key != client_key:
            self._exness_client = ExnessReadOnlyRestClient(
                api_key=api_key,
                private_key=private_key,
                account_id=account_id,
                discovery_base_url=discovery_url,
            )
            self._exness_client_key = client_key
        return self._exness_client

    @staticmethod
    def _aggregate_candles(
        source_candles: List[CandleResponse],
        target_timeframe: str,
        target_minutes: int,
    ) -> List[CandleResponse]:
        """
        Causally aggregate finer-grained genuine candles (e.g. M15) into higher timeframes (e.g. M30).
        Preserves exact OHLC geometry, volume sums, latest bid/ask/spread, and source provenance.
        """
        if not source_candles or target_minutes <= 0:
            return []

        bucket_seconds = target_minutes * 60
        buckets: Dict[int, List[CandleResponse]] = {}
        for c in sorted(source_candles, key=lambda x: x.timestamp):
            ts_sec = int(c.timestamp.timestamp())
            bucket_start = (ts_sec // bucket_seconds) * bucket_seconds
            buckets.setdefault(bucket_start, []).append(c)

        aggregated: List[CandleResponse] = []
        for idx, bucket_start in enumerate(sorted(buckets.keys())):
            group = buckets[bucket_start]
            first = group[0]
            last = group[-1]
            o = first.open
            h = max(c.high for c in group)
            l = min(c.low for c in group)
            cl = last.close
            vol = sum(c.volume for c in group)
            bid = last.bid
            ask = last.ask
            spread = last.spread if last.spread is not None else (
                round(ask - bid, 5) if (bid is not None and ask is not None and ask >= bid) else None
            )
            # Provenance: LIVE_SOURCE only if all constituent bars are LIVE_SOURCE; else HISTORICAL_GENUINE
            prov = (
                DataProvenance.LIVE_SOURCE.value
                if all(c.provenance == DataProvenance.LIVE_SOURCE.value for c in group)
                else "HISTORICAL_GENUINE"
            )
            aggregated.append(
                CandleResponse(
                    id=200000 + idx,
                    symbol=first.symbol,
                    timeframe=target_timeframe.upper(),
                    timestamp=datetime.fromtimestamp(bucket_start, tz=timezone.utc),
                    open=round(o, 5),
                    high=round(h, 5),
                    low=round(l, 5),
                    close=round(cl, 5),
                    volume=vol,
                    bid=bid,
                    ask=ask,
                    spread=spread,
                    data_source=first.data_source,
                    provenance=prov,
                    execution_eligible=False,
                )
            )
        return aggregated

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
        self._cache_timestamps[key] = datetime.now(timezone.utc).timestamp()

    def is_cache_valid(self, symbol: str, timeframe: str) -> bool:
        """Check whether the cached historical candles are still within TTL."""
        key = (symbol.upper(), timeframe.upper())
        if key not in self._historical_cache or not self._historical_cache[key]:
            return False
        stored_at = self._cache_timestamps.get(key, 0.0)
        return (datetime.now(timezone.utc).timestamp() - stored_at) < self.cache_ttl_seconds

    def _parse_candle_record(
        self,
        item: Dict[str, Any],
        idx: int,
        symbol: str,
        timeframe: str,
    ) -> Optional[CandleResponse]:
        """
        Parse and validate an individual candle dictionary from Exness REST API.
        Supports both:
        1. Nested schema (`price_type="both"`):
           {"time": "...", "bid": {"open": ..., "high": ..., "low": ..., "close": ...},
            "ask": {"open": ..., "high": ..., "low": ..., "close": ...}, "volume": ...}
        2. Flat schema (`price_type="bid"` or flat dict):
           {"time": "...", "open": ..., "high": ..., "low": ..., "close": ..., "volume": ...}

        Enforces finite positive values, Bid/Ask geometry, Ask >= Bid, and derives midpoint OHLC.
        """
        if not isinstance(item, dict):
            return None

        # 1. Exact Timestamp Parsing
        ts_str = item.get("timestamp") or item.get("time")
        if not ts_str:
            return None
        try:
            if isinstance(ts_str, (int, float)):
                ts = datetime.fromtimestamp(ts_str, tz=timezone.utc)
            else:
                ts = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                else:
                    ts = ts.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            return None

        # 2. Nested vs Flat Schema Handling
        bid_data = item.get("bid")
        ask_data = item.get("ask")

        if isinstance(bid_data, dict) and isinstance(ask_data, dict):
            # Nested Bid / Ask Schema
            try:
                bid_o = float(bid_data["open"])
                bid_h = float(bid_data["high"])
                bid_l = float(bid_data["low"])
                bid_c = float(bid_data["close"])

                ask_o = float(ask_data["open"])
                ask_h = float(ask_data["high"])
                ask_l = float(ask_data["low"])
                ask_c = float(ask_data["close"])
            except (KeyError, ValueError, TypeError):
                return None

            # All 8 values must be finite positive numbers
            bid_ask_vals = (bid_o, bid_h, bid_l, bid_c, ask_o, ask_h, ask_l, ask_c)
            if not all(math.isfinite(v) and v > 0 for v in bid_ask_vals):
                return None

            # Geometry invariants for Bid
            if bid_h < max(bid_o, bid_c) - 1e-6 or bid_l > min(bid_o, bid_c) + 1e-6:
                return None

            # Geometry invariants for Ask
            if ask_h < max(ask_o, ask_c) - 1e-6 or ask_l > min(ask_o, ask_c) + 1e-6:
                return None

            # Non-negative spread condition (Ask >= Bid)
            if ask_c < bid_c - 1e-6 or ask_o < bid_o - 1e-6:
                return None

            # Mathematically derived Midpoint OHLC
            o = round((bid_o + ask_o) / 2.0, 3)
            h = round((bid_h + ask_h) / 2.0, 3)
            l = round((bid_l + ask_l) / 2.0, 3)
            c = round((bid_c + ask_c) / 2.0, 3)

            # Invariant safety: midpoint High >= max(Open, Close) and Low <= min(Open, Close)
            h = max(h, o, c)
            l = min(l, o, c)

            bid = round(bid_c, 3)
            ask = round(ask_c, 3)
            spread = round(ask - bid, 3) if ask >= bid else 0.0

            raw_vol = item.get("volume", item.get("tick_volume", 0.0))
            try:
                volume = float(raw_vol) if raw_vol is not None and math.isfinite(float(raw_vol)) else 0.0
            except (ValueError, TypeError):
                volume = 0.0

        else:
            # Flat Schema (e.g. price_type="bid" or direct OHLC)
            try:
                o = float(item["open"])
                h = float(item["high"])
                l = float(item["low"])
                c = float(item["close"])
            except (KeyError, ValueError, TypeError):
                return None

            ohlc_vals = (o, h, l, c)
            if not all(math.isfinite(v) and v > 0 for v in ohlc_vals):
                return None

            if h < max(o, c) - 1e-6 or l > min(o, c) + 1e-6:
                return None

            h = max(h, o, c)
            l = min(l, o, c)

            bid_val = item.get("bid", c)
            ask_val = item.get("ask", c)
            try:
                bid = float(bid_val) if bid_val is not None and math.isfinite(float(bid_val)) else c
            except (ValueError, TypeError):
                bid = c
            try:
                ask = float(ask_val) if ask_val is not None and math.isfinite(float(ask_val)) else c
            except (ValueError, TypeError):
                ask = c

            spread = round(ask - bid, 3) if ask >= bid else 0.0

            raw_vol = item.get("volume", item.get("tick_volume", 0.0))
            try:
                volume = float(raw_vol) if raw_vol is not None and math.isfinite(float(raw_vol)) else 0.0
            except (ValueError, TypeError):
                volume = 0.0

        return CandleResponse(
            id=idx + 1,
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            timestamp=ts,
            open=round(o, 3),
            high=round(h, 3),
            low=round(l, 3),
            close=round(c, 3),
            volume=round(volume, 2),
            bid=round(bid, 3),
            ask=round(ask, 3),
            spread=round(spread, 3),
            data_source="EXNESS_REST",
            provenance="HISTORICAL_GENUINE",
            execution_eligible=False,
        )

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
        symbol_upper = symbol.upper()
        timeframe_upper = timeframe.upper()

        # Causal aggregation for derived timeframes not natively exposed by Exness REST (e.g., M30 from M15)
        if timeframe_upper == "M30":
            m15_key = (symbol_upper, "M15")
            if self.is_cache_valid(symbol_upper, "M15") and start_time is None and end_time is None:
                m15_candles = self._historical_cache[m15_key]
            else:
                m15_candles = self.fetch_exness_historical_candles(
                    symbol=symbol_upper,
                    timeframe="M15",
                    start_time=start_time,
                    end_time=end_time,
                    limit=max((limit or 150) * 2 + 4, 200),
                )
            if not m15_candles:
                return []
            aggregated = self._aggregate_candles(m15_candles, "M30", 30)
            if aggregated:
                self.store_historical_candles(symbol_upper, "M30", aggregated)
            return aggregated[-limit:] if limit else aggregated

        if timeframe_upper not in SUPPORTED_EXNESS_TIMEFRAMES:
            logger.warning(
                f"Timeframe '{timeframe}' is not natively supported by Exness REST API. "
                f"Supported: {sorted(SUPPORTED_EXNESS_TIMEFRAMES)}"
            )
            return []

        api_key = getattr(settings, "EXN_API_KEY", None)
        private_key = getattr(settings, "EXN_PRIVATE_KEY", None)
        account_id = getattr(settings, "EXN_ACCOUNT_ID", None)

        if not (api_key and private_key and account_id):
            logger.debug("Exness API credentials not configured; historical REST retrieval skipped.")
            return []

        # Exness REST API strictly requires from and to parameters.
        now = datetime.now(timezone.utc)
        effective_end = end_time or now
        if effective_end.tzinfo is None:
            effective_end = effective_end.replace(tzinfo=timezone.utc)

        if start_time is None:
            tf_minutes = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}.get(timeframe_upper, 5)
            # Fetch a sufficient window (with 2x safety margin for market pauses/weekends)
            fetch_limit = max(limit, 100)
            window_minutes = max(fetch_limit * tf_minutes * 2, tf_minutes * 10)
            effective_start = effective_end - timedelta(minutes=window_minutes)
        else:
            effective_start = start_time
            if effective_start.tzinfo is None:
                effective_start = effective_start.replace(tzinfo=timezone.utc)

        raw_candles: List[Dict[str, Any]] = []
        client = self._get_exness_client(api_key=api_key, private_key=private_key, account_id=account_id)
        for attempt in range(3):
            try:
                raw_candles = client.get_candles(
                    symbol=symbol_upper,
                    timeframe=timeframe_upper,
                    from_time=effective_start,
                    to_time=effective_end,
                    price_type="both",
                )
                break
            except RuntimeError as e:
                if "429" in str(e) and attempt < 2:
                    delay = 1.2 * (attempt + 1)
                    logger.warning(f"Exness 429 rate-limit for {symbol_upper} {timeframe_upper}; retrying in {delay:.1f}s")
                    time.sleep(delay)
                    continue
                logger.warning(f"Failed to fetch Exness historical candles: {type(e).__name__}: {e}")
                return []
            except Exception as e:
                logger.warning(f"Failed to fetch Exness historical candles: {type(e).__name__}: {e}")
                return []

        validated: List[CandleResponse] = []
        for idx, item in enumerate(raw_candles):
            candle = self._parse_candle_record(item, idx, symbol_upper, timeframe_upper)
            if candle is not None:
                validated.append(candle)

        # Sort ascending by timestamp
        validated.sort(key=lambda x: x.timestamp)
        if validated:
            self.store_historical_candles(symbol_upper, timeframe_upper, validated)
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
        force_refresh: bool = False,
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

        # 1. If explicit demo mode is requested, return demonstration candles
        if include_demo:
            from backend.app.quant.adapters.mt5_mock import MT5MockAdapter
            adapter = MT5MockAdapter()
            end = end_time or datetime.now(timezone.utc)
            tf_minutes = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}.get(timeframe, 5)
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
            return []

        # 2. Fetch finalized live forward bars
        live_candles = self.get_forward_bars_as_candles(timeframe=timeframe, symbol=symbol)

        # 3. Fetch genuine historical candles (cache or REST)
        key = (symbol, timeframe)
        if not force_refresh and self.is_cache_valid(symbol, timeframe) and start_time is None and end_time is None:
            hist_candles = self._historical_cache[key]
        else:
            hist_candles = self.fetch_exness_historical_candles(
                symbol=symbol,
                timeframe=timeframe,
                start_time=start_time,
                end_time=end_time,
                limit=limit,
            )
            # If REST returned empty (or errored) but we already had cached items, retain them
            if not hist_candles and key in self._historical_cache:
                hist_candles = self._historical_cache[key]

        # 4. Merge genuine sources without overwriting live forward bars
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

        # Genuine mode with no data: return empty list (never fabricate synthetic mock prices)
        return []


# Module singleton for chart data pipeline
chart_data_service = ChartDataService()
