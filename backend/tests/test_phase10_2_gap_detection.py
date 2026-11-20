"""
Phase 10.2: Market Data Gap Detection and Quality Classification Test Suite.
Validates:
1. Normal uninterrupted M1 coverage (COMPLETE, research eligible).
2. Normal uninterrupted M5 coverage (COMPLETE, research eligible).
3. Initial partial interval (INITIAL_PARTIAL, ineligible).
4. Trailing partial interval (TRAILING_PARTIAL, ineligible).
5. Confirmed internal WebSocket disconnect (DISCONNECTED, ineligible).
6. Reconnection during an open M1 interval (DISCONNECTED, ineligible).
7. Reconnection during an open M5 interval (DISCONNECTED, ineligible).
8. Multiple overlapping gap events (deduplicated duration subtraction, no double counting).
9. Long quote silence without a disconnect event (INTERNAL_GAP, ineligible).
10. No false outage classification during ordinary quiet periods (COMPLETE, research eligible).
11. Gap-adjusted completeness calculations (Observed = Raw - Uncovered Gaps).
12. Research eligibility classification logic (conservative safety invariants).
13. Quarantined quote exclusion (anomalous quotes strictly excluded from bars).
14. Shutdown persistence and manifest inclusion (gap_summary & quality_classification_summary).
15. Backward compatibility with Phase 10.1 serialized records.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import pytest

from backend.app.market_data.forward.base_connector import BaseMarketDataConnector
from backend.app.market_data.forward.collector import ForwardDataCollector
from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
    ForwardQuote,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.validator import QuoteValidator


class SyntheticStreamingConnector(BaseMarketDataConnector):
    """Synthetic test connector emitting controllable quotes and connection events."""

    def __init__(self, symbol: str = "XAUUSD"):
        super().__init__(source_id="synthetic_test_feed", provenance=DataProvenance.LIVE_SOURCE)
        self.symbol = symbol.upper()
        self._running = False

    def start(self) -> bool:
        self._connected = True
        self._running = True
        return True

    async def start_async(self) -> bool:
        self._connected = True
        self._running = True
        return True

    def stop(self) -> None:
        self._connected = False
        self._running = False

    async def stop_async(self) -> None:
        self.stop()

    def is_connected(self) -> bool:
        return self._connected

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> Optional[ForwardQuote]:
        return None

    def emit_quote(self, quote: ForwardQuote) -> None:
        self._notify_subscribers(quote)

    def trigger_disconnect(self, ts: Optional[datetime] = None) -> None:
        self._connected = False
        t = ts or datetime.now(timezone.utc)
        self._notify_connection_event("DISCONNECTED", timestamp=t, reason="SIMULATED_TEST_DISCONNECT")

    def trigger_reconnect(self, ts: Optional[datetime] = None) -> None:
        self._connected = True
        t = ts or datetime.now(timezone.utc)
        self._notify_connection_event("CONNECTED", timestamp=t)


def make_quote(
    bid: float = 3700.0,
    ask: float = 3700.25,
    ts: Optional[datetime] = None,
    symbol: str = "XAUUSD",
    seq: int = 1,
    provenance: DataProvenance = DataProvenance.LIVE_SOURCE,
) -> ForwardQuote:
    t = ts or datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    return ForwardQuote(
        instrument=symbol,
        provider_symbol=symbol,
        normalized_symbol=symbol,
        bid=bid,
        ask=ask,
        provider_timestamp=t,
        receipt_timestamp=t + timedelta(milliseconds=20),
        provider_sequence=seq,
        source_id="synthetic_test_feed",
        source_type="TEST_CONNECTOR",
        feed_session_id="session_test_phase10_2",
        provenance=provenance,
        execution_eligible=True,
        data_quality_status="VALID",
        stated_spread=round(ask - bid, 5),
    )


# ---------------------------------------------------------------------------
# Test 1: Normal uninterrupted M1 coverage
# ---------------------------------------------------------------------------
def test_normal_uninterrupted_m1_coverage():
    """Verify that a full 1-minute interval without disconnects or gaps is COMPLETE and research eligible."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    # Emit quotes regularly throughout interval [10:00:00, 10:01:00)
    for sec in (0, 10, 20, 30, 40, 50, 58):
        t = datetime(2026, 11, 20, 10, 0, sec, tzinfo=timezone.utc)
        resampler.ingest_quote(make_quote(bid=3700.0, ask=3700.25, ts=t, provenance=DataProvenance.LIVE_SOURCE))

    # Cross into next minute [10:01:00, 10:02:00)
    t_cross = datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)
    finalized = resampler.ingest_quote(make_quote(bid=3700.5, ask=3700.75, ts=t_cross, provenance=DataProvenance.LIVE_SOURCE))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0
    assert bar.quality_classification == BarQualityClassification.COMPLETE
    assert bar.is_research_eligible is True
    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0


# ---------------------------------------------------------------------------
# Test 2: Normal uninterrupted M5 coverage
# ---------------------------------------------------------------------------
def test_normal_uninterrupted_m5_coverage():
    """Verify that a full 5-minute interval without disconnects or gaps is COMPLETE and research eligible."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    # Emit quotes across [10:00:00, 10:05:00)
    for minute in range(5):
        for sec in (10, 30, 50):
            t = datetime(2026, 11, 20, 10, minute, sec, tzinfo=timezone.utc)
            resampler.ingest_quote(make_quote(bid=3700.0 + minute * 0.1, ask=3700.25 + minute * 0.1, ts=t, provenance=DataProvenance.LIVE_SOURCE))

    # Advance watermark to cross M5 boundary
    t_cross = datetime(2026, 11, 20, 10, 5, 2, tzinfo=timezone.utc)
    finalized = resampler.ingest_quote(make_quote(bid=3701.0, ask=3701.25, ts=t_cross, provenance=DataProvenance.LIVE_SOURCE))

    m5_bars = [b for b in finalized if b.timeframe == "M5"]
    assert len(m5_bars) == 1
    bar = m5_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 300.0
    assert bar.observed_duration_seconds == 300.0
    assert bar.completeness_ratio == 1.0
    assert bar.quality_classification == BarQualityClassification.COMPLETE
    assert bar.is_research_eligible is True
    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0


# ---------------------------------------------------------------------------
# Test 3: Initial partial interval
# ---------------------------------------------------------------------------
def test_initial_partial_interval():
    """Verify that collection starting mid-interval produces INITIAL_PARTIAL and is research ineligible."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Feed starts 20s into interval [10:00:00, 10:01:00)
    t_start = datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc)
    resampler.ingest_quote(make_quote(ts=t_start, provenance=DataProvenance.LIVE_SOURCE))

    for sec in (30, 45, 55):
        t = datetime(2026, 11, 20, 10, 0, sec, tzinfo=timezone.utc)
        resampler.ingest_quote(make_quote(ts=t, provenance=DataProvenance.LIVE_SOURCE))

    # Finalize at crossing
    t_cross = datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)
    finalized = resampler.ingest_quote(make_quote(ts=t_cross, provenance=DataProvenance.LIVE_SOURCE))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.is_partial is True
    assert bar.observed_duration_seconds == pytest.approx(40.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(40.0 / 60.0, abs=1e-4)
    assert bar.quality_classification == BarQualityClassification.INITIAL_PARTIAL
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 4: Trailing partial interval
# ---------------------------------------------------------------------------
def test_trailing_partial_interval():
    """Verify that collection stopping mid-interval at shutdown produces TRAILING_PARTIAL and is research ineligible."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    # Feed runs for 35 seconds of [10:00:00, 10:01:00)
    for sec in (5, 15, 25, 35):
        t = datetime(2026, 11, 20, 10, 0, sec, tzinfo=timezone.utc)
        resampler.ingest_quote(make_quote(ts=t, provenance=DataProvenance.LIVE_SOURCE))

    # Shutdown flush at 10:00:35
    flushed = resampler.flush(feed_end_time=datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc))
    m1_bars = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.is_partial is True
    assert bar.observed_duration_seconds == pytest.approx(35.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(35.0 / 60.0, abs=1e-4)
    assert bar.quality_classification == BarQualityClassification.TRAILING_PARTIAL
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 5: A confirmed internal WebSocket disconnect
# ---------------------------------------------------------------------------
def test_confirmed_internal_websocket_disconnect():
    """Verify that an internal WebSocket disconnect interval reduces observed duration and marks bar DISCONNECTED."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    # Quotes before disconnect
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc)))
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 15, tzinfo=timezone.utc)))

    # Disconnect for 20 seconds from 10:00:15 to 10:00:35
    resampler.register_disconnect(datetime(2026, 11, 20, 10, 0, 15, tzinfo=timezone.utc), reason="SOCKET_DROPPED")
    resampler.register_reconnect(datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc))

    # Quotes resume after reconnect
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 40, tzinfo=timezone.utc)))
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 55, tzinfo=timezone.utc)))

    # Finalize at next minute
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)))
    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.gap_count == 1
    assert bar.uncovered_gap_seconds == pytest.approx(20.0, abs=1e-3)
    assert bar.observed_duration_seconds == pytest.approx(40.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(40.0 / 60.0, abs=1e-4)
    assert bar.quality_classification == BarQualityClassification.DISCONNECTED
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 6: Reconnection during an open M1 interval
# ---------------------------------------------------------------------------
def test_reconnection_during_open_m1_interval():
    """Verify that reconnect occurring during an open provisional M1 bar correctly resolves the gap."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    # Quote opens M1 provisional bar
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc)))

    # Disconnect at 10:00:10 while M1 is open
    resampler.register_disconnect(datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc))

    # Reconnection happens at 10:00:30 while M1 is still open
    reconnect_gap = resampler.register_reconnect(datetime(2026, 11, 20, 10, 0, 30, tzinfo=timezone.utc))
    assert reconnect_gap is not None
    assert reconnect_gap.duration_seconds == 20.0

    # Quotes resume and close the bar
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc)))
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.quality_classification == BarQualityClassification.DISCONNECTED
    assert bar.uncovered_gap_seconds == 20.0
    assert bar.observed_duration_seconds == 40.0
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 7: Reconnection during an open M5 interval
# ---------------------------------------------------------------------------
def test_reconnection_during_open_m5_interval():
    """Verify that reconnect occurring during an open M5 bar resolves gap and preserves M5 completeness."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    # Start M5 bar [10:00:00, 10:05:00)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)))

    # Disconnect at 10:01:00, reconnect at 10:02:30 (90 seconds outage)
    resampler.register_disconnect(datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc))
    resampler.register_reconnect(datetime(2026, 11, 20, 10, 2, 30, tzinfo=timezone.utc))

    # Progress through rest of M5
    for minute in (2, 3, 4):
        t = datetime(2026, 11, 20, 10, minute, 45, tzinfo=timezone.utc)
        resampler.ingest_quote(make_quote(ts=t))

    # Cross M5 boundary
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 5, 2, tzinfo=timezone.utc)))
    m5_bars = [b for b in finalized if b.timeframe == "M5"]
    assert len(m5_bars) == 1
    bar = m5_bars[0]

    assert bar.gap_count == 1
    assert bar.uncovered_gap_seconds == pytest.approx(90.0, abs=1e-3)
    assert bar.observed_duration_seconds == pytest.approx(210.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(210.0 / 300.0, abs=1e-4)
    assert bar.quality_classification == BarQualityClassification.DISCONNECTED
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 8: Multiple overlapping gap events (deduplicated duration subtraction)
# ---------------------------------------------------------------------------
def test_multiple_overlapping_gap_events():
    """Verify that multiple overlapping gap events are merged so that duration is NOT double-counted."""
    resampler = CausalBarResampler(symbol="XAUUSD", feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc))

    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc)))

    # Gap 1: [10:00:10, 10:00:30] (20 seconds)
    resampler.register_gap(
        datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 30, tzinfo=timezone.utc),
        gap_type="DISCONNECT",
    )
    # Gap 2: [10:00:20, 10:00:45] (25 seconds) - overlaps Gap 1 by 10s
    resampler.register_gap(
        datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 45, tzinfo=timezone.utc),
        gap_type="INTERNAL_GAP",
    )

    # Union is [10:00:10, 10:00:45] = exactly 35.0 seconds
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 50, tzinfo=timezone.utc)))
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.gap_count == 2
    assert bar.uncovered_gap_seconds == pytest.approx(35.0, abs=1e-3)
    assert bar.observed_duration_seconds == pytest.approx(25.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(25.0 / 60.0, abs=1e-4)
    # Disconnect takes priority in classification
    assert bar.quality_classification == BarQualityClassification.DISCONNECTED
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 9: Long quote silence without a disconnect event
# ---------------------------------------------------------------------------
def test_long_quote_silence_without_disconnect():
    """Verify that quote arrival silence exceeding documented threshold is classified as INTERNAL_GAP."""
    # Configured with threshold 15.0 seconds
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        quote_gap_threshold_seconds=15.0,
    )

    # Quote 1 at 10:00:05
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc)))

    # Quote 2 at 10:00:45 (silence of 40.0s > 15.0s threshold)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 45, tzinfo=timezone.utc)))

    # Quote 3 at 10:00:55 (delta 10s <= 15s, no gap)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 55, tzinfo=timezone.utc)))

    # Cross minute boundary at 10:01:02 (delta 7s <= 15s, no gap)
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)))
    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.gap_count >= 1
    assert bar.uncovered_gap_seconds == pytest.approx(40.0, abs=1e-3)
    assert bar.observed_duration_seconds == pytest.approx(20.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(20.0 / 60.0, abs=1e-4)
    assert bar.quality_classification == BarQualityClassification.INTERNAL_GAP
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 10: No false outage classification during ordinary quiet periods
# ---------------------------------------------------------------------------
def test_no_false_outage_classification_during_ordinary_quiet_periods():
    """Verify that inter-quote silence below threshold is NOT falsely classified as an outage."""
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        quote_gap_threshold_seconds=15.0,
    )

    # Quotes with intervals: 5s, 8s, 10s, 7s, 9s, 8s (all <= 15.0s threshold)
    timestamps = [
        datetime(2026, 11, 20, 10, 0, 2, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 7, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 15, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 25, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 32, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 41, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 49, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 58, tzinfo=timezone.utc),
    ]
    for t in timestamps:
        resampler.ingest_quote(make_quote(ts=t, provenance=DataProvenance.LIVE_SOURCE))

    # Cross minute boundary
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc), provenance=DataProvenance.LIVE_SOURCE))
    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0
    assert bar.is_partial is False
    assert bar.quality_classification == BarQualityClassification.COMPLETE
    assert bar.is_research_eligible is True


# ---------------------------------------------------------------------------
# Test 11: Gap-adjusted completeness calculations
# ---------------------------------------------------------------------------
def test_gap_adjusted_completeness_calculations():
    """Verify combined boundary partiality and internal gap duration arithmetic."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Feed starts 10s into interval [10:00:00, 10:01:00) -> eff_start = 10:00:10
    t_start = datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)
    resampler.ingest_quote(make_quote(ts=t_start))

    # Internal gap from 10:00:25 to 10:00:40 (15 seconds)
    resampler.register_gap(
        datetime(2026, 11, 20, 10, 0, 25, tzinfo=timezone.utc),
        datetime(2026, 11, 20, 10, 0, 40, tzinfo=timezone.utc),
        gap_type="INTERNAL_GAP",
    )

    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 45, tzinfo=timezone.utc)))
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc)))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    # Expected: 60s
    # Raw collection duration: 10:01:00 - 10:00:10 = 50.0s
    # Uncovered gap inside window: 15.0s
    # Observed duration: 50.0 - 15.0 = 35.0s
    assert bar.expected_duration_seconds == 60.0
    assert bar.uncovered_gap_seconds == pytest.approx(15.0, abs=1e-3)
    assert bar.observed_duration_seconds == pytest.approx(35.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(35.0 / 60.0, abs=1e-4)
    assert bar.quality_classification == BarQualityClassification.INTERNAL_GAP
    assert bar.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 12: Research eligibility classification logic
# ---------------------------------------------------------------------------
def test_research_eligibility_classification_logic():
    """Verify conservative research eligibility rules across all categories and conditions."""
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)

    # 1. Complete live bar -> eligible
    b_complete = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=t0, interval_end=t1,
        first_observation_timestamp=t0, last_observation_timestamp=t1,
        bid_open=3700.0, bid_high=3700.5, bid_low=3699.5, bid_close=3700.2,
        ask_open=3700.25, ask_high=3700.75, ask_low=3699.75, ask_close=3700.45,
        open=3700.125, high=3700.625, low=3699.625, close=3700.325,
        tick_count=50, provenance=DataProvenance.LIVE_SOURCE, is_finalized=True,
        is_partial=False, completeness_ratio=1.0, quality_classification=BarQualityClassification.COMPLETE,
        is_research_eligible=True, gap_count=0, uncovered_gap_seconds=0.0,
    )
    assert b_complete.is_research_eligible is True

    # 2. Synthetic/demo provenance -> strictly ineligible even if marked complete
    b_synthetic = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=t0, interval_end=t1,
        first_observation_timestamp=t0, last_observation_timestamp=t1,
        bid_open=3700.0, bid_high=3700.5, bid_low=3699.5, bid_close=3700.2,
        ask_open=3700.25, ask_high=3700.75, ask_low=3699.75, ask_close=3700.45,
        open=3700.125, high=3700.625, low=3699.625, close=3700.325,
        tick_count=50, provenance=DataProvenance.LOCAL_SIMULATION, is_finalized=True,
        is_partial=False, completeness_ratio=1.0, quality_classification=BarQualityClassification.COMPLETE,
        is_research_eligible=True, gap_count=0, uncovered_gap_seconds=0.0,
    )
    assert b_synthetic.is_research_eligible is False

    # 3. Disconnected bar -> strictly ineligible
    b_disc = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=t0, interval_end=t1,
        first_observation_timestamp=t0, last_observation_timestamp=t1,
        bid_open=3700.0, bid_high=3700.5, bid_low=3699.5, bid_close=3700.2,
        ask_open=3700.25, ask_high=3700.75, ask_low=3699.75, ask_close=3700.45,
        open=3700.125, high=3700.625, low=3699.625, close=3700.325,
        tick_count=30, provenance=DataProvenance.LIVE_SOURCE, is_finalized=True,
        is_partial=True, completeness_ratio=0.8, quality_classification=BarQualityClassification.DISCONNECTED,
        is_research_eligible=True, gap_count=1, uncovered_gap_seconds=12.0,
    )
    assert b_disc.is_research_eligible is False

    # 4. Initial partial bar -> strictly ineligible
    b_init = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=t0, interval_end=t1,
        first_observation_timestamp=t0, last_observation_timestamp=t1,
        bid_open=3700.0, bid_high=3700.5, bid_low=3699.5, bid_close=3700.2,
        ask_open=3700.25, ask_high=3700.75, ask_low=3699.75, ask_close=3700.45,
        open=3700.125, high=3700.625, low=3699.625, close=3700.325,
        tick_count=20, provenance=DataProvenance.LIVE_SOURCE, is_finalized=True,
        is_partial=True, completeness_ratio=0.7, quality_classification=BarQualityClassification.INITIAL_PARTIAL,
        is_research_eligible=True, gap_count=0, uncovered_gap_seconds=0.0,
    )
    assert b_init.is_research_eligible is False

    # 5. Trailing partial bar -> strictly ineligible
    b_trail = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=t0, interval_end=t1,
        first_observation_timestamp=t0, last_observation_timestamp=t1,
        bid_open=3700.0, bid_high=3700.5, bid_low=3699.5, bid_close=3700.2,
        ask_open=3700.25, ask_high=3700.75, ask_low=3699.75, ask_close=3700.45,
        open=3700.125, high=3700.625, low=3699.625, close=3700.325,
        tick_count=25, provenance=DataProvenance.LIVE_SOURCE, is_finalized=True,
        is_partial=True, completeness_ratio=0.6, quality_classification=BarQualityClassification.TRAILING_PARTIAL,
        is_research_eligible=True, gap_count=0, uncovered_gap_seconds=0.0,
    )
    assert b_trail.is_research_eligible is False


# ---------------------------------------------------------------------------
# Test 13: Quarantined quote exclusion
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_quarantined_quote_exclusion(tmp_path: Path):
    """Verify that quarantined 5σ anomaly quotes are rejected and excluded from bar construction."""
    storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = SyntheticStreamingConnector(symbol="XAUUSD")
    validator = QuoteValidator(min_spike_samples=3)
    resampler = CausalBarResampler(symbol="XAUUSD")

    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage),
        connector=connector,
        validator=validator,
        resampler=resampler,
        max_ticks=8,
    )

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        # Emit 3 baseline quotes
        for i in range(3):
            connector.emit_quote(make_quote(bid=3700.0, ask=3700.25, ts=t0 + timedelta(seconds=i * 2), seq=i + 1))
            await asyncio.sleep(0.01)

        # Emit an extreme 5σ price spike (quarantined)
        connector.emit_quote(make_quote(bid=4500.0, ask=4500.25, ts=t0 + timedelta(seconds=7), seq=4))
        await asyncio.sleep(0.01)

        # Emit more normal quotes to cross boundary
        for j in range(4):
            connector.emit_quote(make_quote(bid=3700.5, ask=3700.75, ts=t0 + timedelta(seconds=10 + j * 2), seq=5 + j))
            await asyncio.sleep(0.01)

        collector.stop()

    asyncio.create_task(emit())
    await collector.run_async()

    # Verify bars do NOT include the spike price 4500.0
    m1_file = collector.session_dir / "bars_m1.jsonl"
    if m1_file.exists() and m1_file.stat().st_size > 0:
        with open(m1_file, "r") as f:
            for line in f:
                b = json.loads(line)
                assert b["high"] < 4000.0
                assert b["ask_high"] < 4000.0


# ---------------------------------------------------------------------------
# Test 14: Shutdown persistence and manifest inclusion
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_shutdown_persistence_and_manifest(tmp_path: Path):
    """Verify that gap_summary and quality_classification_summary are persisted in session manifest."""
    storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = SyntheticStreamingConnector(symbol="XAUUSD")
    resampler = CausalBarResampler(symbol="XAUUSD")

    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage),
        connector=connector,
        resampler=resampler,
        max_ticks=6,
    )

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        # Quote 1
        connector.emit_quote(make_quote(bid=3700.0, ask=3700.25, ts=t0 + timedelta(seconds=2), seq=1))
        # Disconnect
        collector.record_disconnect(t0 + timedelta(seconds=5), reason="TEST_DISCONNECT")
        # Reconnect
        collector.record_reconnect(t0 + timedelta(seconds=15))
        # Quotes 2-6
        for i in range(5):
            connector.emit_quote(make_quote(bid=3700.1, ask=3700.35, ts=t0 + timedelta(seconds=18 + i * 2), seq=2 + i))
            await asyncio.sleep(0.01)
        collector.stop()

    asyncio.create_task(emit())
    report = await collector.run_async()

    # Inspect manifest.json
    manifest_file = collector.session_dir / "manifest.json"
    assert manifest_file.exists()
    with open(manifest_file, "r") as f:
        manifest = json.load(f)

    assert "quality_classification_summary" in manifest
    qc_summary = manifest["quality_classification_summary"]
    assert "m1_bars" in qc_summary
    assert "m5_bars" in qc_summary
    assert "research_eligible_m1_bars" in qc_summary
    assert "research_eligible_m5_bars" in qc_summary

    assert "gap_summary" in manifest
    gap_sum = manifest["gap_summary"]
    assert gap_sum["total_gaps_detected"] >= 1
    assert gap_sum["disconnect_gaps"] >= 1
    assert gap_sum["total_gap_duration_seconds"] == pytest.approx(10.0, abs=1e-3)


# ---------------------------------------------------------------------------
# Test 15: Backward compatibility with Phase 10.1 serialized records
# ---------------------------------------------------------------------------
def test_backward_compatibility_with_phase10_1_records():
    """Verify that ForwardBar.from_dict successfully deserializes Phase 10.1 records without Phase 10.2 fields."""
    legacy_data: Dict[str, Any] = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00",
        "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00",
        "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0,
        "bid_high": 3701.0,
        "bid_low": 3699.5,
        "bid_close": 3700.5,
        "ask_open": 3700.25,
        "ask_high": 3701.25,
        "ask_low": 3699.75,
        "ask_close": 3700.75,
        "open": 3700.125,
        "high": 3701.125,
        "low": 3699.625,
        "close": 3700.625,
        "tick_count": 42,
        "tick_volume": 42.0,
        "provenance": "LIVE_SOURCE",
        "feed_session_id": "session_legacy_phase10_1",
        "is_finalized": True,
        "finalized_at": "2026-11-20T10:01:01+00:00",
        "is_partial": False,
        "expected_duration_seconds": 60.0,
        "observed_duration_seconds": 60.0,
        "completeness_ratio": 1.0,
        # Intentionally omitting: quality_classification, is_research_eligible, gap_count, uncovered_gap_seconds
    }

    bar = ForwardBar.from_dict(legacy_data)
    assert bar.symbol == "XAUUSD"
    assert bar.timeframe == "M1"
    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0
    # Backward compatibility defaults
    assert bar.quality_classification == BarQualityClassification.COMPLETE
    assert bar.is_research_eligible is True
    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0

    # Also test legacy partial record
    legacy_partial_data = dict(legacy_data)
    legacy_partial_data["is_partial"] = True
    legacy_partial_data["completeness_ratio"] = 0.5
    legacy_partial_data["observed_duration_seconds"] = 30.0

    bar_partial = ForwardBar.from_dict(legacy_partial_data)
    assert bar_partial.is_partial is True
    assert bar_partial.quality_classification == BarQualityClassification.INITIAL_PARTIAL
    assert bar_partial.is_research_eligible is False
