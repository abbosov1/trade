from datetime import datetime, timedelta, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db
from backend.app.core.config import settings
from backend.app.core.instruments import get_instrument_spec
from backend.app.models.candle import Candle
from backend.app.market_data.chart_service import chart_data_service
from backend.app.schemas.market import (
    CandleResponse,
    QuoteResponse,
    ForwardFeedHealthResponse,
    ForwardQuoteResponse,
    ForwardBarResponse,
)
from backend.app.schemas.synthesis import (
    NewsStatusResponse,
    UpcomingEconomicEventItem,
)
from backend.app.market_data.forward import (
    ForwardMarketDataService,
    ForwardQuote,
    DataProvenance,
)

router = APIRouter(prefix="/market", tags=["Market Data"])
forward_market_service = ForwardMarketDataService(symbol=settings.PRIMARY_SYMBOL)


def determine_market_session(dt: datetime, symbol: str = "XAUUSD") -> str:
    """Classify current UTC hour into global market sessions including Gold daily maintenance breaks."""
    hour = dt.hour
    weekday = dt.weekday()  # 0=Monday, 6=Sunday

    # Gold market closure on weekends: Friday 22:00 UTC to Sunday 23:00 UTC
    if weekday == 5 or (weekday == 4 and hour >= 22) or (weekday == 6 and hour < 23):
        return "Weekend Market Closure"

    # Daily Gold rollover & maintenance break (22:00 to 23:00 UTC)
    if hour == 22:
        return "Daily Maintenance Break (22:00-23:00 UTC)"

    if 0 <= hour < 7:
        return "Asian Session (Tokyo / Hong Kong / Shanghai Physical)"
    elif 7 <= hour < 12:
        return "London Session (European Core & LBMA Fixing 10:30 UTC)"
    elif 12 <= hour < 16:
        return "London / New York Overlap (Peak Liquidity & LBMA Fixing 15:00 UTC)"
    elif 16 <= hour < 21:
        return "New York Session (US Afternoon & COMEX Settlement)"
    else:
        return "Pre-Rollover Consolidation"


@router.get("/candles", response_model=List[CandleResponse])
async def get_candles(
    response: Response,
    symbol: str = Query(default=settings.PRIMARY_SYMBOL, description="Asset symbol (e.g. XAUUSD)"),
    timeframe: str = Query(default=settings.DEFAULT_TIMEFRAME, description="Candle timeframe e.g. M5, H1"),
    limit: int = Query(default=100, le=1000, description="Max observations to return"),
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    include_demo: bool = Query(default=False, description="Explicitly allow synthetic demonstration candles (tagged DISPLAY_ONLY)"),
    db: AsyncSession = Depends(get_db)
):
    """
    Retrieve normalized chronological candlesticks.
    In genuine market mode (include_demo=False), returns verified historical Exness
    or live forward bars. Returns an explicit empty state when genuine market data is unavailable.
    Never automatically falls back to synthetic mock prices.
    """
    # 1. Fetch from isolated genuine chart data service
    candles = chart_data_service.get_candles(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        start_time=start_time,
        end_time=end_time,
        include_demo=include_demo,
    )

    # 2. Handle status response headers
    if not candles:
        response.headers["X-Market-Data-Status"] = "AWAITING_GENUINE_FEED"
        response.headers["X-Market-Data-Provenance"] = "UNAVAILABLE"
        return []

    if include_demo and any(c.provenance == "DISPLAY_ONLY" for c in candles):
        response.headers["X-Market-Data-Status"] = "DEMO_MODE"
        response.headers["X-Market-Data-Provenance"] = "DISPLAY_ONLY"
    else:
        response.headers["X-Market-Data-Status"] = "OK"
        response.headers["X-Market-Data-Provenance"] = candles[-1].provenance

    return candles


@router.get("/quote", response_model=QuoteResponse)
async def get_latest_quote(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
    include_demo: bool = Query(default=False, description="Allow fallback to demonstration quote when offline"),
    db: AsyncSession = Depends(get_db)
):
    """
    Fetch the latest available bid/ask quote, spread, and market session for Gold or supported assets.
    In genuine mode, reports feed state accurately without fabricating synthetic prices.
    """
    spec = get_instrument_spec(symbol)
    now_utc = datetime.now(timezone.utc)
    session = determine_market_session(now_utc, spec.symbol)

    # 1. First priority: Streaming forward market data service (genuine feed)
    fwd_quote = forward_market_service.get_latest_quote()
    feed_health = forward_market_service.get_feed_health()
    if fwd_quote and (
        feed_health.is_connected
        or feed_health.state in ("HEALTHY", "DEGRADED")
        or fwd_quote.provenance == DataProvenance.LIVE_SOURCE
    ):
        return QuoteResponse(
            symbol=spec.symbol,
            timestamp=fwd_quote.provider_timestamp,
            bid=fwd_quote.bid,
            ask=fwd_quote.ask,
            spread=fwd_quote.spread,
            last_price=fwd_quote.mid_price,
            session=session,
            provenance=fwd_quote.provenance.value,
            execution_eligible=fwd_quote.execution_eligible,
            feed_state=feed_health.state.value,
            latency_ms=feed_health.receipt_latency_ms,
            is_live=(fwd_quote.provenance == DataProvenance.LIVE_SOURCE),
            is_available=True,
        )

    # 2. Second priority: Query latest persistent database candle with genuine provenance
    stmt = (
        select(Candle)
        .where(
            Candle.symbol == spec.symbol,
            Candle.data_source.in_(["exness", "live"]),
        )
        .order_by(desc(Candle.timestamp))
        .limit(1)
    )
    result = await db.execute(stmt)
    latest_candle = result.scalar_one_or_none()

    if latest_candle and latest_candle.bid and latest_candle.ask:
        bid = latest_candle.bid
        ask = latest_candle.ask
        spread = latest_candle.spread or round(ask - bid, spec.price_precision)
        last_price = latest_candle.close
        timestamp = latest_candle.timestamp
        candle_prov = getattr(latest_candle, "provenance", "HISTORICAL_GENUINE") or "HISTORICAL_GENUINE"
        return QuoteResponse(
            symbol=spec.symbol,
            timestamp=timestamp,
            bid=bid,
            ask=ask,
            spread=spread,
            last_price=last_price,
            session=session,
            provenance=candle_prov,
            execution_eligible=False,
            feed_state="HISTORICAL",
            latency_ms=0.0,
            is_live=False,
            is_available=True,
        )

    # 3. Third priority: Empty-database fallback synchronized with demonstration candles (ONLY if include_demo=True)
    if include_demo:
        from backend.app.quant.adapters.mt5_mock import MT5MockAdapter
        adapter = MT5MockAdapter()
        tf_minutes = 5
        start = now_utc - timedelta(minutes=tf_minutes * 150)
        df = adapter.get_historical_candles(symbol, "M5", start, now_utc, limit=150)
        if not df.empty:
            last_row = df.iloc[-1]
            last_price = float(last_row["close"])
            bid = float(last_row["bid"])
            ask = float(last_row["ask"])
            spread = float(last_row["spread"])
            timestamp = last_row["timestamp"]
        else:
            last_price = 2650.00 if spec.product_type == "SPOT_METAL" else 1.08500
            spread = spec.typical_spread_usd
            bid = round(last_price - spread / 2, spec.price_precision)
            ask = round(last_price + spread / 2, spec.price_precision)
            timestamp = now_utc

        return QuoteResponse(
            symbol=spec.symbol,
            timestamp=timestamp,
            bid=bid,
            ask=ask,
            spread=spread,
            last_price=last_price,
            session=session,
            provenance="DISPLAY_ONLY",
            execution_eligible=False,
            feed_state="DISCONNECTED",
            latency_ms=0.0,
            is_live=False,
            is_available=False,
        )

    # Default genuine mode when disconnected: do not invent synthetic prices
    return QuoteResponse(
        symbol=spec.symbol,
        timestamp=now_utc,
        bid=0.0,
        ask=0.0,
        spread=0.0,
        last_price=0.0,
        session=session,
        provenance="UNAVAILABLE",
        execution_eligible=False,
        feed_state="DISCONNECTED",
        latency_ms=0.0,
        is_live=False,
        is_available=False,
    )


@router.get("/news-status", response_model=NewsStatusResponse)
async def get_news_and_market_quality_status(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
    db: AsyncSession = Depends(get_db)
):
    """
    Exposes Phase 5 Milestone 5 Economic Calendar health, blackout intervals,
    and causal spread-surge monitoring status.
    """
    spec = get_instrument_spec(symbol)
    now_utc = datetime.now(timezone.utc)

    # Sample upcoming macroeconomic schedule (or PIT query from db)
    upcoming = [
        UpcomingEconomicEventItem(
            event_id="USD_NFP_SCHEDULED",
            event_name="US Non-Farm Payrolls",
            canonical_event_code="USD_NON_FARM_PAYROLLS",
            currency="USD",
            scheduled_at_utc=now_utc + timedelta(hours=14, minutes=30),
            impact_severity="HIGH",
            event_status="SYNTHETIC_DEMO",
        ),
        UpcomingEconomicEventItem(
            event_id="USD_CPI_SCHEDULED",
            event_name="US Consumer Price Index (YoY)",
            canonical_event_code="USD_CPI_YOY",
            currency="USD",
            scheduled_at_utc=now_utc + timedelta(days=2, hours=13, minutes=30),
            impact_severity="HIGH",
            event_status="SYNTHETIC_DEMO",
        ),
        UpcomingEconomicEventItem(
            event_id="USD_FOMC_SCHEDULED",
            event_name="FOMC Interest Rate Decision",
            canonical_event_code="USD_FOMC_RATE_DECISION",
            currency="USD",
            scheduled_at_utc=now_utc + timedelta(days=5, hours=19, minutes=0),
            impact_severity="HIGH",
            event_status="SYNTHETIC_DEMO",
        ),
    ]

    return NewsStatusResponse(
        provider_name="institutional_mock_calendar",
        provider_status="UNAVAILABLE",
        calendar_freshness_seconds=None,
        is_synthetic=True,
        provenance="SYNTHETIC_DEMO_CALENDAR",
        disclaimer=(
            "SYNTHETIC_DEMO_CALENDAR: Displayed timestamps are relative mock reference fixtures; "
            "no live economic calendar provider is connected."
        ),
        blackout_state="OUTSIDE_BLACKOUT",
        is_trading_blocked=False,
        blackout_reason=None,
        is_spread_surge_active=False,
        current_spread=spec.typical_spread_usd,
        baseline_spread=spec.typical_spread_usd,
        expansion_ratio=1.0,
        upcoming_events=upcoming,
    )


@router.get("/forward/health", response_model=ForwardFeedHealthResponse)
async def get_forward_feed_health():
    """Returns real-time feed health state, latency, clock skew, sequence gaps, and provenance."""
    health = forward_market_service.get_feed_health()
    return ForwardFeedHealthResponse(
        state=health.state.value,
        source_id=health.source_id,
        feed_session_id=health.feed_session_id,
        is_connected=health.is_connected,
        data_age_seconds=health.data_age_seconds,
        receipt_latency_ms=health.receipt_latency_ms,
        clock_skew_ms=health.clock_skew_ms,
        current_sequence=health.current_sequence,
        sequence_gaps=health.sequence_gaps,
        reconnect_count=health.reconnect_count,
        invalid_quote_count=health.invalid_quote_count,
        dropped_duplicates_count=health.dropped_duplicates_count,
        out_of_order_count=health.out_of_order_count,
        spread_status=health.spread_status,
        surge_active=health.surge_active,
        spike_anomaly_active=health.spike_anomaly_active,
        provenance=health.provenance.value,
        details=health.details,
    )


@router.get("/forward/quote", response_model=ForwardQuoteResponse)
async def get_forward_quote(
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
    db: AsyncSession = Depends(get_db)
):
    """Returns the latest validated forward point-in-time market quote."""
    latest = forward_market_service.get_latest_quote()
    if latest:
        return ForwardQuoteResponse(
            instrument=latest.instrument,
            symbol=latest.normalized_symbol,
            bid=latest.bid,
            ask=latest.ask,
            spread=latest.spread,
            mid_price=latest.mid_price,
            provider_timestamp=latest.provider_timestamp,
            receipt_timestamp=latest.receipt_timestamp,
            provider_sequence=latest.provider_sequence,
            source_id=latest.source_id,
            source_type=latest.source_type,
            feed_session_id=latest.feed_session_id,
            provenance=latest.provenance.value,
            execution_eligible=latest.execution_eligible,
            data_quality_status=latest.data_quality_status,
        )

    # If no forward quote has arrived yet, generate fallback synchronized with demonstration candles
    now = datetime.now(timezone.utc)
    spec = get_instrument_spec(symbol)
    from backend.app.quant.adapters.mt5_mock import MT5MockAdapter
    adapter = MT5MockAdapter()
    tf_minutes = 5
    start = now - timedelta(minutes=tf_minutes * 150)
    df = adapter.get_historical_candles(symbol, "M5", start, now, limit=150)
    if not df.empty:
        last_row = df.iloc[-1]
        last_price = float(last_row["close"])
        bid = float(last_row["bid"])
        ask = float(last_row["ask"])
        spread = float(last_row["spread"])
        ts = last_row["timestamp"]
    else:
        last_price = 2650.00 if spec.product_type == "SPOT_METAL" else 1.08500
        spread = spec.typical_spread_usd
        bid = round(last_price - spread / 2, spec.price_precision)
        ask = round(last_price + spread / 2, spec.price_precision)
        ts = now

    return ForwardQuoteResponse(
        instrument=spec.symbol,
        symbol=spec.symbol,
        bid=bid,
        ask=ask,
        spread=spread,
        mid_price=last_price,
        provider_timestamp=ts,
        receipt_timestamp=ts,
        provider_sequence=None,
        source_id="display_fallback",
        source_type="DISPLAY_ONLY",
        feed_session_id="none",
        provenance=DataProvenance.DISPLAY_ONLY.value,
        execution_eligible=False,
        data_quality_status="UNAVAILABLE",
    )


@router.get("/forward/bars", response_model=List[ForwardBarResponse])
async def get_forward_bars(
    timeframe: str = Query(default="M1", pattern="^(M1|M5)$"),
    symbol: str = Query(default=settings.PRIMARY_SYMBOL),
):
    """Returns causal streaming forward bars (M1 or M5) with separate Bid and Ask OHLC."""
    bars = forward_market_service.get_bars(timeframe=timeframe)
    return [
        ForwardBarResponse(
            symbol=b.symbol,
            timeframe=b.timeframe,
            interval_start=b.interval_start,
            interval_end=b.interval_end,
            bid_open=b.bid_open,
            bid_high=b.bid_high,
            bid_low=b.bid_low,
            bid_close=b.bid_close,
            ask_open=b.ask_open,
            ask_high=b.ask_high,
            ask_low=b.ask_low,
            ask_close=b.ask_close,
            open=b.open,
            high=b.high,
            low=b.low,
            close=b.close,
            tick_count=b.tick_count,
            tick_volume=b.tick_volume,
            provenance=b.provenance.value,
            is_finalized=b.is_finalized,
            finalized_at=b.finalized_at,
        )
        for b in bars
    ]

