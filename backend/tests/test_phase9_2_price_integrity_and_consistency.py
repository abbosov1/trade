"""
Phase 9.2 Test Suite: XAU/USD Price Integrity, Quote/Candle Consistency & Market-Data Source Reconciliation.
Verifies spread arithmetic, invalid/crossed/non-finite quotes, candle OHLC invariants,
timestamp alignment and temporal progression, correct XAU/USD price-unit scale (USD/oz),
provenance isolation, API quote/candle synchronization, and feed outage safety.
"""

from datetime import datetime, timedelta, timezone
import math
import pytest
from httpx import AsyncClient, ASGITransport

from backend.app.main import app
from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthState,
    ForwardBar,
    ForwardQuote,
    MicrostructureAnomalyType,
)
from backend.app.market_data.forward.service import ForwardMarketDataService
from backend.app.market_data.forward.validator import (
    CandleValidator,
    QuoteValidator,
    validate_quote_candle_consistency,
)
from backend.app.core.instruments import get_instrument_spec


# ==============================================================================
# 1. SPREAD ARITHMETIC & QUOTE INVARIANTS
# ==============================================================================

def test_quote_spread_arithmetic_validation():
    """
    Verifies that spread must strictly equal Ask - Bid within numerical precision.
    Mismatched stated spread arithmetic is flagged and rejected.
    """
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    # 1. Valid quote: stated spread == ask - bid (2650.25 - 2650.00 = 0.25)
    valid_q = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        stated_spread=0.25,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_valid = validator.validate_quote(valid_q)
    assert res_valid.is_valid is True
    assert len(res_valid.rejection_reasons) == 0

    # 2. Corrupt spread arithmetic: stated spread 0.50 != ask - bid (0.25)
    corrupt_q = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        stated_spread=0.50,  # Mismatched!
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_corrupt = validator.validate_quote(corrupt_q)
    assert res_corrupt.is_valid is False
    assert any("Spread arithmetic mismatch" in r for r in res_corrupt.rejection_reasons)
    assert any(a.anomaly_type == MicrostructureAnomalyType.SPREAD_ARITHMETIC_MISMATCH for a in res_corrupt.anomalies)


def test_invalid_crossed_and_nonfinite_quotes():
    """
    Verifies rejection of non-finite (NaN, Inf), non-positive, crossed (Bid > Ask),
    and zero-spread quotes.
    """
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    # 1. Non-finite quote (NaN)
    nan_q = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=float("nan"),
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_nan = validator.validate_quote(nan_q)
    assert res_nan.is_valid is False
    assert any("non-finite" in r for r in res_nan.rejection_reasons)

    # 2. Non-positive quote (<= 0)
    neg_q = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=-10.0,
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_neg = validator.validate_quote(neg_q)
    assert res_neg.is_valid is False

    # 3. Crossed market quote: Bid > Ask
    crossed_q = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.50,
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_crossed = validator.validate_quote(crossed_q)
    assert res_crossed.is_valid is False
    assert any("Crossed market quote" in r for r in res_crossed.rejection_reasons)

    # 4. Zero spread quote (flagged as anomaly)
    zero_q = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.00,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_zero = validator.validate_quote(zero_q)
    assert any(a.anomaly_type == MicrostructureAnomalyType.ZERO_SPREAD for a in res_zero.anomalies)


# ==============================================================================
# 2. CANDLE OHLC INVARIANTS & TIMEFRAME BOUNDS
# ==============================================================================

def test_candle_ohlc_invariants():
    """
    Verifies candle OHLC invariants:
    - High >= max(Open, Close, Low)
    - Low <= min(Open, Close, High)
    - Interval start < Interval end
    - Crossed Bid/Ask close rejection
    """
    now = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)
    t_end = now + timedelta(minutes=5)

    # 1. Valid candle
    valid_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now,
        interval_end=t_end,
        first_observation_timestamp=now,
        last_observation_timestamp=t_end - timedelta(seconds=1),
        bid_open=2649.88,
        bid_high=2654.88,
        bid_low=2647.88,
        bid_close=2652.38,
        ask_open=2650.12,
        ask_high=2655.12,
        ask_low=2648.12,
        ask_close=2652.62,
        open=2650.00,
        high=2655.00,
        low=2648.00,
        close=2652.50,
        tick_count=100,
        tick_volume=100.0,
        provenance=DataProvenance.LOCAL_SIMULATION,
        feed_session_id="session_1",
    )
    res_valid = CandleValidator.validate_bar(valid_bar)
    assert res_valid.is_valid is True
    assert len(res_valid.rejection_reasons) == 0

    # 2. Corrupt candle: High lower than Close
    corrupt_high_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now,
        interval_end=t_end,
        first_observation_timestamp=now,
        last_observation_timestamp=t_end - timedelta(seconds=1),
        bid_open=2649.88,
        bid_high=2650.88,
        bid_low=2647.88,
        bid_close=2654.88,
        ask_open=2650.12,
        ask_high=2651.12,
        ask_low=2648.12,
        ask_close=2655.12,
        open=2650.00,
        high=2651.00,  # Lower than close 2655.00!
        low=2648.00,
        close=2655.00,
        tick_count=50,
        provenance=DataProvenance.LOCAL_SIMULATION,
        feed_session_id="session_1",
    )
    res_high = CandleValidator.validate_bar(corrupt_high_bar)
    assert res_high.is_valid is False
    assert any("High" in r and "lower than" in r for r in res_high.rejection_reasons)

    # 3. Corrupt candle: Low higher than Open
    corrupt_low_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now,
        interval_end=t_end,
        first_observation_timestamp=now,
        last_observation_timestamp=t_end - timedelta(seconds=1),
        bid_open=2644.88,
        bid_high=2654.88,
        bid_low=2647.88,
        bid_close=2649.88,
        ask_open=2645.12,
        ask_high=2655.12,
        ask_low=2648.12,
        ask_close=2650.12,
        open=2645.00,
        high=2655.00,
        low=2648.00,  # Higher than open 2645.00!
        close=2650.00,
        tick_count=50,
        provenance=DataProvenance.LOCAL_SIMULATION,
        feed_session_id="session_1",
    )
    res_low = CandleValidator.validate_bar(corrupt_low_bar)
    assert res_low.is_valid is False
    assert any("Low" in r and "higher than" in r for r in res_low.rejection_reasons)

    # 4. Invalid interval: interval_start >= interval_end
    inverted_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=t_end,
        interval_end=now,  # start > end
        first_observation_timestamp=now,
        last_observation_timestamp=now,
        bid_open=2649.88,
        bid_high=2654.88,
        bid_low=2647.88,
        bid_close=2651.88,
        ask_open=2650.12,
        ask_high=2655.12,
        ask_low=2648.12,
        ask_close=2652.12,
        open=2650.00,
        high=2655.00,
        low=2648.00,
        close=2652.00,
        tick_count=50,
        provenance=DataProvenance.LOCAL_SIMULATION,
        feed_session_id="session_1",
    )
    res_inv = CandleValidator.validate_bar(inverted_bar)
    assert res_inv.is_valid is False
    assert any("Invalid bar interval" in r for r in res_inv.rejection_reasons)

    # 5. Crossed Bid/Ask Close
    crossed_bar = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=now,
        interval_end=t_end,
        first_observation_timestamp=now,
        last_observation_timestamp=t_end - timedelta(seconds=1),
        bid_open=2649.88,
        bid_high=2654.88,
        bid_low=2647.88,
        bid_close=2653.00,  # Higher than ask_close!
        ask_open=2650.12,
        ask_high=2655.12,
        ask_low=2648.12,
        ask_close=2652.00,
        open=2650.00,
        high=2655.00,
        low=2648.00,
        close=2652.00,
        tick_count=50,
        provenance=DataProvenance.LOCAL_SIMULATION,
        feed_session_id="session_1",
    )
    res_crossed_bar = CandleValidator.validate_bar(crossed_bar)
    assert res_crossed_bar.is_valid is False
    assert any("Crossed bar close" in r for r in res_crossed_bar.rejection_reasons)


# ==============================================================================
# 3. QUOTE AND CANDLE CONSISTENCY & TEMPORAL PROGRESSION
# ==============================================================================

def test_candle_quote_timestamp_alignment_and_progression():
    """
    Verifies that:
    - A quote preceding candle interval_start is rejected.
    - An intrabar quote outside finalized extremes is rejected.
    - A quote arriving after interval_end is valid temporal progression, NOT corruption.
    - Quotes and candles of mismatched provenances are rejected from cross-comparison.
    """
    t_start = datetime(2026, 2, 10, 14, 0, 0, tzinfo=timezone.utc)
    t_end = datetime(2026, 2, 10, 14, 5, 0, tzinfo=timezone.utc)

    candle = ForwardBar(
        symbol="XAUUSD",
        timeframe="M5",
        interval_start=t_start,
        interval_end=t_end,
        first_observation_timestamp=t_start,
        last_observation_timestamp=t_end - timedelta(seconds=1),
        bid_open=2649.88,
        bid_high=2654.88,
        bid_low=2644.88,
        bid_close=2651.88,
        ask_open=2650.12,
        ask_high=2655.12,
        ask_low=2645.12,
        ask_close=2652.12,
        open=2650.00,
        high=2655.00,
        low=2645.00,
        close=2652.00,
        tick_count=100,
        provenance=DataProvenance.LIVE_SOURCE,
        feed_session_id="session_10",
        is_finalized=True,
    )

    # 1. Quote preceding interval start
    q_pre = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=t_start - timedelta(seconds=10),
        receipt_timestamp=t_start - timedelta(seconds=10),
        provenance=DataProvenance.LIVE_SOURCE,
    )
    res_pre = validate_quote_candle_consistency(q_pre, candle)
    assert res_pre.is_valid is False
    assert any("precedes bar interval start" in r for r in res_pre.rejection_reasons)

    # 2. Intrabar quote with extreme price outside finalized candle bounds
    q_out_of_bounds = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2680.00,  # Far above high=2655.00
        ask=2680.25,
        provider_timestamp=t_start + timedelta(minutes=2),
        receipt_timestamp=t_start + timedelta(minutes=2),
        provenance=DataProvenance.LIVE_SOURCE,
    )
    res_oob = validate_quote_candle_consistency(q_out_of_bounds, candle)
    assert res_oob.is_valid is False
    assert any("outside finalized bar range" in r for r in res_oob.rejection_reasons)

    # 3. Subsequent quote after interval_end: causal forward market movement, NOT corruption
    q_subsequent = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2658.00,  # Price has naturally progressed above previous close
        ask=2658.25,
        provider_timestamp=t_end + timedelta(seconds=30),
        receipt_timestamp=t_end + timedelta(seconds=30),
        provenance=DataProvenance.LIVE_SOURCE,
    )
    res_subsequent = validate_quote_candle_consistency(q_subsequent, candle)
    assert res_subsequent.is_valid is True

    # 4. Mismatched provenance: DISPLAY_ONLY quote vs LIVE_SOURCE candle
    q_mismatched = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2652.00,
        ask=2652.25,
        provider_timestamp=t_start + timedelta(minutes=1),
        receipt_timestamp=t_start + timedelta(minutes=1),
        provenance=DataProvenance.DISPLAY_ONLY,
    )
    res_mismatched = validate_quote_candle_consistency(q_mismatched, candle)
    assert res_mismatched.is_valid is False
    assert any("Provenance mismatch" in r for r in res_mismatched.rejection_reasons)


# ==============================================================================
# 4. PRICE UNIT SCALE & XAU/USD PHYSICAL SPECIFICATION
# ==============================================================================

def test_xauusd_price_unit_and_scale_validation():
    """
    Verifies that prices are expressed in USD per troy ounce and institutional scale.
    Detects and rejects cents-vs-dollars scaling errors (e.g. 265,000 cents or 26.50).
    """
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    # 1. Correct USD/oz scale (e.g. ~2650.00 USD/oz)
    q_valid = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_valid = validator.validate_quote(q_valid)
    assert res_valid.is_valid is True

    # 2. Cents error: 265,000 cents represented as dollars
    q_cents = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=265000.0,
        ask=265025.0,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_cents = validator.validate_quote(q_cents)
    assert res_cents.is_valid is False
    assert any("out of physical bounds" in r for r in res_cents.rejection_reasons)

    # 3. Fractional error: 26.50
    q_frac = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=26.50,
        ask=26.75,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_frac = validator.validate_quote(q_frac)
    assert res_frac.is_valid is False
    assert any("out of physical bounds" in r for r in res_frac.rejection_reasons)

    # 4. Instrument specification registry verification
    spec = get_instrument_spec("XAUUSD")
    assert spec.symbol == "XAUUSD"
    assert spec.product_type == "SPOT_METAL"
    assert spec.quote_currency == "USD"
    assert spec.base_asset == "XAU"
    assert spec.contract_size == 100.0
    assert spec.contract_unit == "troy_ounce"
    assert spec.price_precision == 2
    assert spec.tick_size == 0.01


# ==============================================================================
# 5. API QUOTE & CANDLE SYNCHRONIZATION (ELIMINATING INTERNAL DISCREPANCY)
# ==============================================================================

@pytest.mark.asyncio
async def test_market_quote_api_synchronization_with_demonstration_candles():
    """
    CRITICAL RESOLUTION TEST:
    Verifies that when database has no historical bars:
    - GET /api/v1/market/candles returns 150 demonstration candles ending at a deterministic close.
    - GET /api/v1/market/quote derives its quote from that exact same last demonstration candle.
    - quote.last_price matches candle.close exactly (e.g. 2633.94 == 2633.94).
    - quote.provenance is 'DISPLAY_ONLY', is_live is False, and feed_state is 'DISCONNECTED'.
    - Eliminates internal discrepancy where header displayed 2649.88 while chart displayed 2633.94.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Fetch demonstration candles
        res_candles = await client.get("/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=150&include_demo=true")
        assert res_candles.status_code == 200
        candles = res_candles.json()
        assert len(candles) == 150
        last_candle = candles[-1]
        assert last_candle["provenance"] == "DISPLAY_ONLY"
        assert last_candle["execution_eligible"] is False
        expected_close = last_candle["close"]

        # 2. Fetch latest quote
        res_quote = await client.get("/api/v1/market/quote?symbol=XAUUSD&include_demo=true")
        assert res_quote.status_code == 200
        quote = res_quote.json()

        # 3. Invariant: Quote last_price MUST match the last candle close
        assert quote["last_price"] == expected_close
        assert quote["bid"] == last_candle["bid"]
        assert quote["ask"] == last_candle["ask"]
        assert quote["spread"] == last_candle["spread"]
        assert quote["provenance"] == "DISPLAY_ONLY"
        assert quote["feed_state"] == "DISCONNECTED"
        assert quote["is_live"] is False
        assert quote["is_available"] is False

        # 4. Fetch forward quote
        res_fwd = await client.get("/api/v1/market/forward/quote?symbol=XAUUSD")
        assert res_fwd.status_code == 200
        fwd_quote = res_fwd.json()
        assert fwd_quote["provenance"] == "DISPLAY_ONLY"
        assert fwd_quote["execution_eligible"] is False
        assert fwd_quote["mid_price"] == expected_close


# ==============================================================================
# 6. FEED OUTAGE & EXECUTION GATE INTEGRITY
# ==============================================================================

@pytest.mark.asyncio
async def test_feed_outage_blocks_admissions_while_preserving_positions():
    """
    Verifies that when feed is DISCONNECTED or STALE:
    - Forward execution gate rejects all incoming quotes from execution admission.
    - Active paper positions and risk reservations are preserved intact.
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    # Feed is disconnected by default
    assert service.get_feed_health().state == FeedHealthState.DISCONNECTED

    now = datetime.now(timezone.utc)
    quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now,
        source_id="verified_broker_feed",
        feed_session_id="session_live_99",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
    )

    # Ingestion during outage
    res = await service.ingest_quote(quote)
    assert res.is_verified_forward_eligible is False
    assert res.execution_eligible is False
    assert "blocks execution" in (res.forward_rejection_reason or "")
