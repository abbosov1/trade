"""
Phase 9 Ingestion Test Suite: Connector, Validation, Microstructure Anomalies, and Deduplication.
Tests read-only security enforcement, quote validation rules, crossed quote rejection,
zero-spread anomalies, extreme price spike detection, clock skew, and observation deduplication.
"""

from datetime import datetime, timedelta, timezone
import math
import pytest

from backend.app.market_data.forward.base_connector import (
    BaseMarketDataConnector,
    MT5BridgeConnector,
    SyntheticForwardConnector,
    ReadOnlySecurityError,
)
from backend.app.market_data.forward.deduplicator import ObservationDeduplicator
from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardQuote,
    MicrostructureAnomalyType,
)
from backend.app.market_data.forward.validator import QuoteValidator


# ==============================================================================
# 1. READ-ONLY CONNECTOR SECURITY TESTS
# ==============================================================================

def test_connector_read_only_security_invariants():
    """Verify market data connectors strictly prohibit broker execution methods."""
    connector = SyntheticForwardConnector()
    assert connector.is_read_only is True

    with pytest.raises(ReadOnlySecurityError, match="order_send is strictly prohibited"):
        connector.order_send(symbol="XAUUSD", volume=1.0)

    with pytest.raises(ReadOnlySecurityError, match="order_modify is strictly prohibited"):
        connector.order_modify(order_id="123")

    with pytest.raises(ReadOnlySecurityError, match="order_close is strictly prohibited"):
        connector.order_close(order_id="123")


def test_mt5_bridge_connector_offline_behavior():
    """Verify MT5 bridge connector safely handles offline/unreachable bridge."""
    connector = MT5BridgeConnector(base_url="http://127.0.0.1:9999", timeout_seconds=0.1)
    connected = connector.start()
    assert connected is False
    assert connector.is_connected() is False
    quote = connector.fetch_latest_quote("XAUUSD")
    assert quote is None


def test_synthetic_connector_quote_generation():
    """Verify synthetic connector produces valid forward quotes with LOCAL_SIMULATION provenance."""
    connector = SyntheticForwardConnector(initial_price=2650.0, typical_spread=0.25)
    quote = connector.generate_quote("XAUUSD")

    assert quote.normalized_symbol == "XAUUSD"
    assert quote.bid == 2649.88 or round(quote.bid, 2) == 2649.88
    assert quote.ask == 2650.12 or round(quote.ask, 2) == 2650.13
    assert quote.spread > 0.0
    assert quote.provenance == DataProvenance.LOCAL_SIMULATION
    assert quote.provider_sequence == 1
    assert quote.provider_timestamp.tzinfo is not None
    assert quote.receipt_timestamp.tzinfo is not None

    # Next quote increments sequence
    quote2 = connector.generate_quote("XAUUSD")
    assert quote2.provider_sequence == 2


# ==============================================================================
# 2. QUOTE VALIDATOR & MICROSTRUCTURE ANOMALY TESTS
# ==============================================================================

def test_quote_validator_accepts_valid_quote():
    """Valid quote passes validation with zero rejections."""
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)
    quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=now,
        receipt_timestamp=now + timedelta(milliseconds=50),
        provider_sequence=1,
    )
    result = validator.validate_quote(quote)
    assert result.is_valid is True
    assert len(result.rejection_reasons) == 0


def test_quote_validator_rejects_non_positive_and_non_finite():
    """Rejects zero, negative, and NaN/inf Bid and Ask."""
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    # Zero bid
    q_zero = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 0.0, 2650.25, now, now)
    assert validator.validate_quote(q_zero).is_valid is False

    # Negative ask
    q_neg = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, -10.0, now, now)
    assert validator.validate_quote(q_neg).is_valid is False

    # NaN / Inf
    q_nan = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", float("nan"), 2650.00, now, now)
    assert validator.validate_quote(q_nan).is_valid is False

    q_inf = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, float("inf"), now, now)
    assert validator.validate_quote(q_inf).is_valid is False


def test_quote_validator_crossed_quote_fatal_rejection():
    """Crossed quote (Bid > Ask) must be rejected immediately without midpoint repair."""
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    crossed_quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.50,
        ask=2650.20,  # Crossed! Bid > Ask
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    result = validator.validate_quote(crossed_quote)
    assert result.is_valid is False
    assert any("Crossed market quote" in r for r in result.rejection_reasons)
    assert any(a.anomaly_type == MicrostructureAnomalyType.CROSSED_QUOTE for a in result.anomalies)


def test_quote_validator_zero_spread_flagged():
    """Zero spread is detected and flagged as a microstructure anomaly."""
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    zero_spread_quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.00,  # Zero spread
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    result = validator.validate_quote(zero_spread_quote)
    # Zero spread is flagged as anomaly
    assert any(a.anomaly_type == MicrostructureAnomalyType.ZERO_SPREAD for a in result.anomalies)


def test_quote_validator_clock_skew_flagged():
    """Excessive clock skew between provider and receipt timestamps is detected."""
    validator = QuoteValidator(max_clock_skew_seconds=5.0)
    now = datetime.now(timezone.utc)

    skewed_quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=now - timedelta(seconds=12),  # 12s skew
        receipt_timestamp=now,
    )
    result = validator.validate_quote(skewed_quote)
    assert any(a.anomaly_type == MicrostructureAnomalyType.CLOCK_SKEW for a in result.anomalies)


def test_quote_validator_staleness_rejected():
    """Stale quote exceeding max staleness threshold is rejected."""
    validator = QuoteValidator(max_staleness_seconds=10.0)
    now = datetime.now(timezone.utc)

    stale_quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=now - timedelta(seconds=35),  # 35s age > 10s limit
        receipt_timestamp=now,
    )
    result = validator.validate_quote(stale_quote)
    assert result.is_valid is False
    assert any("staleness limit" in r for r in result.rejection_reasons)
    assert any(a.anomaly_type == MicrostructureAnomalyType.STALE_QUOTE for a in result.anomalies)


def test_quote_validator_extreme_price_spike_detection():
    """
    Price spike exceeding 5σ from strictly trailing point-in-time baseline is rejected.
    Baseline updates causally without future lookahead.
    """
    validator = QuoteValidator(
        spike_sigma_threshold=5.0,
        min_spike_samples=15,
        spike_window_size=50,
    )
    now = datetime.now(timezone.utc)

    # Seed trailing baseline around 2650.00 with small normal fluctuations (+- 0.20)
    for i in range(25):
        t = now - timedelta(seconds=30 - i)
        price_offset = (i % 5 - 2) * 0.05
        q = ForwardQuote(
            instrument="XAUUSD",
            provider_symbol="XAUUSD",
            normalized_symbol="XAUUSD",
            bid=2650.00 + price_offset - 0.12,
            ask=2650.00 + price_offset + 0.12,
            provider_timestamp=t,
            receipt_timestamp=t,
        )
        res = validator.validate_quote(q)
        assert res.is_valid is True

    # Now inject an extreme price spike: $2750.00 (+100/oz above trailing ~2650.00)
    spike_quote = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2749.80,
        ask=2750.20,
        provider_timestamp=now,
        receipt_timestamp=now,
    )
    res_spike = validator.validate_quote(spike_quote)
    assert res_spike.is_valid is False
    assert any("Extreme price spike" in r for r in res_spike.rejection_reasons)
    assert any(a.anomaly_type == MicrostructureAnomalyType.PRICE_SPIKE for a in res_spike.anomalies)


def test_quote_validator_phase5_spread_surge_integration():
    """Phase 5 spread-surge detector triggers SPREAD_SURGE anomaly when spread expands."""
    validator = QuoteValidator()
    now = datetime.now(timezone.utc)

    # Feed normal quotes with 0.25 spread to establish baseline
    for i in range(30):
        t = now - timedelta(seconds=35 - i)
        q = ForwardQuote(
            instrument="XAUUSD",
            provider_symbol="XAUUSD",
            normalized_symbol="XAUUSD",
            bid=2650.00,
            ask=2650.25,
            provider_timestamp=t,
            receipt_timestamp=t,
        )
        validator.validate_quote(q)

    # Inject 2 consecutive elevated spreads (e.g. 1.20 spread > 2x baseline)
    q_surge1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2649.50, 2650.70, now - timedelta(seconds=1), now)
    validator.validate_quote(q_surge1)

    q_surge2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2649.50, 2650.70, now, now)
    res_surge2 = validator.validate_quote(q_surge2)

    assert any(a.anomaly_type == MicrostructureAnomalyType.SPREAD_SURGE for a in res_surge2.anomalies)


# ==============================================================================
# 3. OBSERVATION DEDUPLICATOR & SEQUENCE TRACKER TESTS
# ==============================================================================

def test_deduplicator_content_fingerprint_protection():
    """Identical content fingerprint is dropped as duplicate."""
    dedup = ObservationDeduplicator()
    now = datetime.now(timezone.utc)

    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.25, now, now)
    r1 = dedup.process_observation(q1)
    assert r1.is_duplicate is False

    # Second identical quote
    q2 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.25, now, now)
    r2 = dedup.process_observation(q2)
    assert r2.is_duplicate is True
    assert "fingerprint" in (r2.reason or "")


def test_deduplicator_sequence_duplicate_and_gaps():
    """Detects sequence duplicates (seq <= last) and sequence gaps (seq > last + 1)."""
    dedup = ObservationDeduplicator()
    now = datetime.now(timezone.utc)

    # Seq 1
    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.25, now, now, provider_sequence=1)
    assert dedup.process_observation(q1).is_duplicate is False

    # Seq 1 again (duplicate sequence)
    q1_dup = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.05, 2650.30, now + timedelta(milliseconds=10), now, provider_sequence=1)
    res_dup = dedup.process_observation(q1_dup)
    assert res_dup.is_duplicate is True
    assert res_dup.observed_sequence == 1

    # Seq 4 (gap: expected 2, observed 4)
    q4 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.10, 2650.35, now + timedelta(milliseconds=20), now, provider_sequence=4)
    res_gap = dedup.process_observation(q4)
    assert res_gap.is_duplicate is False
    assert res_gap.is_sequence_gap is True
    assert res_gap.expected_sequence == 2
    assert res_gap.observed_sequence == 4


def test_deduplicator_out_of_order_provider_timestamp():
    """Rejects quote whose provider timestamp precedes the last observed timestamp in the same session."""
    dedup = ObservationDeduplicator()
    now = datetime.now(timezone.utc)

    q1 = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2650.00, 2650.25, now, now)
    assert dedup.process_observation(q1).is_duplicate is False

    # Out of order quote (arrived with past timestamp on same session)
    q_past = ForwardQuote("XAUUSD", "XAUUSD", "XAUUSD", 2649.90, 2650.15, now - timedelta(seconds=2), now)
    res_past = dedup.process_observation(q_past)
    assert res_past.is_out_of_order is True
    assert res_past.is_duplicate is False
