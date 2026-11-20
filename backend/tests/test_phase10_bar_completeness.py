"""
Phase 10.1: Forward Bar Completeness and Partial-Candle Hardening Test Suite.
Validates:
1. Initial M1 partial interval detection and coverage calculation.
2. Initial M5 partial interval detection and coverage calculation.
3. Fully covered M1 interval completeness.
4. Fully covered M5 interval completeness.
5. Trailing partial M1 interval finalized at collector/resampler shutdown.
6. Trailing partial M5 interval finalized at collector/resampler shutdown.
7. Session beginning exactly on an interval boundary (complete bar).
8. Session ending exactly on an interval boundary (complete bar).
9. Complete interval with no quotes near its first or last second (not misclassified).
10. Completeness ratio validation bounds [0.0, 1.0].
11. ForwardBar serialization (to_dict) and backwards-compatible deserialization (from_dict).
12. No duplicated observations during shutdown flushing (idempotent flush).
13. Quarantined 5σ quotes strictly excluded from both normal and flushed trailing bars.
14. Causal watermark progression and late tick handling remain intact.
15. Resolution journaling and collector shutdown flushing coexist without interference.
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
    """Synthetic test connector emitting controllable quotes."""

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

    async def stop_async(self) -> bool:
        self.stop()

    def is_connected(self) -> bool:
        return self._connected

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> None:
        return None

    def emit_quote(self, quote: ForwardQuote) -> None:
        self._notify_subscribers(quote)


def make_quote(
    bid: float = 3700.0,
    ask: float = 3700.25,
    ts: Optional[datetime] = None,
    symbol: str = "XAUUSD",
    seq: int = 1,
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
        feed_session_id="session_test_phase10",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
        data_quality_status="VALID",
        stated_spread=round(ask - bid, 5),
    )


# ==============================================================================
# 1. INITIAL PARTIAL INTERVALS
# ==============================================================================

def test_initial_m1_partial_interval():
    """Verify that collection starting 35s into an M1 interval produces a partial bar."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Feed starts 35 seconds into interval [10:00:00, 10:01:00)
    t1 = datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc)
    q1 = make_quote(bid=3700.0, ask=3700.25, ts=t1)
    resampler.ingest_quote(q1)

    # Next quote crosses into next minute [10:01:00, 10:02:00)
    t2 = datetime(2026, 11, 20, 10, 1, 5, tzinfo=timezone.utc)
    q2 = make_quote(bid=3700.5, ask=3700.75, ts=t2)
    finalized = resampler.ingest_quote(q2)

    # First M1 bar finalized
    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is True
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == pytest.approx(25.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(25.0 / 60.0, abs=1e-3)


def test_initial_m5_partial_interval():
    """Verify that collection starting 2m35s into an M5 interval produces a partial M5 bar."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Feed starts at 10:02:35 (inside [10:00:00, 10:05:00))
    t1 = datetime(2026, 11, 20, 10, 2, 35, tzinfo=timezone.utc)
    resampler.ingest_quote(make_quote(bid=3700.0, ask=3700.25, ts=t1))

    # Quote crossing M5 boundary into [10:05:00, 10:10:00)
    t2 = datetime(2026, 11, 20, 10, 5, 1, tzinfo=timezone.utc)
    finalized = resampler.ingest_quote(make_quote(bid=3701.0, ask=3701.25, ts=t2))

    m5_bars = [b for b in finalized if b.timeframe == "M5"]
    assert len(m5_bars) == 1
    bar = m5_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is True
    assert bar.expected_duration_seconds == 300.0
    # Observed coverage: 10:05:00 - 10:02:35 = 145 seconds
    assert bar.observed_duration_seconds == pytest.approx(145.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(145.0 / 300.0, abs=1e-3)


# ==============================================================================
# 2. FULLY COVERED INTERVALS
# ==============================================================================

def test_fully_covered_m1_interval():
    """Verify that a normal subsequent interval is flagged complete (is_partial=False)."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Start feed earlier
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)))
    # Cross into minute 10:01
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 15, tzinfo=timezone.utc)))
    # Cross into minute 10:02 (finalizing 10:01)
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 2, 5, tzinfo=timezone.utc)))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0


def test_fully_covered_m5_interval():
    """Verify that a full 5-minute interval is flagged complete."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Start feed at 10:00:00
    resampler.feed_start_time = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)))
    # Cross into M5 interval 10:05
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 5, 10, tzinfo=timezone.utc)))
    # Cross into M5 interval 10:10 (finalizing 10:05)
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 10, 1, tzinfo=timezone.utc)))

    m5_bars = [b for b in finalized if b.timeframe == "M5"]
    assert len(m5_bars) == 1
    bar = m5_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 10, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 300.0
    assert bar.observed_duration_seconds == 300.0
    assert bar.completeness_ratio == 1.0


# ==============================================================================
# 3. TRAILING PARTIAL INTERVALS & SHUTDOWN FLUSHING
# ==============================================================================

def test_trailing_partial_m1_interval_at_shutdown():
    """Verify that resampler.flush() finalizes trailing open provisional M1 bar as partial."""
    resampler = CausalBarResampler(symbol="XAUUSD")
    resampler.feed_start_time = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    # Ingest quote in interval [10:02:00, 10:03:00)
    t = datetime(2026, 11, 20, 10, 2, 15, tzinfo=timezone.utc)
    resampler.ingest_quote(make_quote(bid=3702.0, ask=3702.25, ts=t))

    # Shutdown occurs at 10:02:33 (33 seconds into interval)
    shutdown_time = datetime(2026, 11, 20, 10, 2, 33, tzinfo=timezone.utc)
    flushed = resampler.flush(feed_end_time=shutdown_time)

    m1_flushed = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_flushed) == 1
    bar = m1_flushed[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 3, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is True
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == pytest.approx(33.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(33.0 / 60.0, abs=1e-3)


def test_trailing_partial_m5_interval_at_shutdown():
    """Verify that resampler.flush() finalizes trailing open provisional M5 bar as partial."""
    resampler = CausalBarResampler(symbol="XAUUSD")
    resampler.feed_start_time = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    # Quote at 10:02:15 inside M5 interval [10:00:00, 10:05:00)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 2, 15, tzinfo=timezone.utc)))

    # Shutdown at 10:02:33
    shutdown_time = datetime(2026, 11, 20, 10, 2, 33, tzinfo=timezone.utc)
    flushed = resampler.flush(feed_end_time=shutdown_time)

    m5_flushed = [b for b in flushed if b.timeframe == "M5"]
    assert len(m5_flushed) == 1
    bar = m5_flushed[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    assert bar.interval_end == datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)
    assert bar.is_finalized is True
    assert bar.is_partial is True
    assert bar.expected_duration_seconds == 300.0
    assert bar.observed_duration_seconds == pytest.approx(153.0, abs=1e-3)
    assert bar.completeness_ratio == pytest.approx(153.0 / 300.0, abs=1e-3)


# ==============================================================================
# 4. EXACT BOUNDARY SESSIONS
# ==============================================================================

def test_session_begins_exactly_on_interval_boundary():
    """Verify that a session starting at XX:XX:00.000 produces a complete (non-partial) bar."""
    resampler = CausalBarResampler(symbol="XAUUSD")
    start_ts = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    resampler.feed_start_time = start_ts

    # First quote at 10:00:10
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)))
    # Cross boundary
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 5, tzinfo=timezone.utc)))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0


def test_session_ends_exactly_on_interval_boundary():
    """Verify that a session flushed exactly at interval_end produces a complete bar."""
    resampler = CausalBarResampler(symbol="XAUUSD")
    resampler.feed_start_time = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    # Ingest quote in 10:00:00 - 10:01:00
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 45, tzinfo=timezone.utc)))

    # Session ends exactly at 10:01:00.000
    boundary_end = datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)
    flushed = resampler.flush(feed_end_time=boundary_end)

    m1_flushed = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_flushed) == 1
    bar = m1_flushed[0]

    assert bar.is_partial is False
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0


# ==============================================================================
# 5. BOUNDARY SILENCE & VALUE BOUNDS
# ==============================================================================

def test_complete_interval_with_no_quotes_near_boundaries():
    """
    Verify that an interval with no ticks in its first 20s or last 20s
    is NOT falsely classified as partial when collection covered the entire interval.
    """
    resampler = CausalBarResampler(symbol="XAUUSD")
    resampler.feed_start_time = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    # Prior bar to establish continuous feed
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 50, tzinfo=timezone.utc)))

    # In interval 10:01:00 - 10:02:00:
    # First quote at 10:01:20 (20s silent at start)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 20, tzinfo=timezone.utc)))
    # Last quote at 10:01:40 (20s silent at end)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 40, tzinfo=timezone.utc)))

    # Next quote crosses into 10:02:05
    finalized = resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 2, 5, tzinfo=timezone.utc)))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.interval_start == datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)
    # Observation spread was only 20 seconds (10:01:40 - 10:01:20),
    # BUT feed coverage was full 60 seconds:
    assert bar.is_partial is False
    assert bar.observed_duration_seconds == 60.0
    assert bar.completeness_ratio == 1.0
    assert bar.first_observation_timestamp == datetime(2026, 11, 20, 10, 1, 20, tzinfo=timezone.utc)
    assert bar.last_observation_timestamp == datetime(2026, 11, 20, 10, 1, 40, tzinfo=timezone.utc)


def test_completeness_ratio_bounds_and_validation():
    """Verify that ForwardBar enforces completeness_ratio within [0.0, 1.0]."""
    start = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)

    # Valid bounds
    bar_zero = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=start, interval_end=end,
        first_observation_timestamp=start, last_observation_timestamp=start,
        bid_open=3700.0, bid_high=3700.0, bid_low=3700.0, bid_close=3700.0,
        ask_open=3700.25, ask_high=3700.25, ask_low=3700.25, ask_close=3700.25,
        open=3700.125, high=3700.125, low=3700.125, close=3700.125,
        tick_count=1, completeness_ratio=0.0, observed_duration_seconds=0.0, is_partial=True
    )
    assert bar_zero.completeness_ratio == 0.0

    bar_one = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=start, interval_end=end,
        first_observation_timestamp=start, last_observation_timestamp=end,
        bid_open=3700.0, bid_high=3700.0, bid_low=3700.0, bid_close=3700.0,
        ask_open=3700.25, ask_high=3700.25, ask_low=3700.25, ask_close=3700.25,
        open=3700.125, high=3700.125, low=3700.125, close=3700.125,
        tick_count=1, completeness_ratio=1.0, observed_duration_seconds=60.0, is_partial=False
    )
    assert bar_one.completeness_ratio == 1.0

    # Negative ratio must raise ValueError
    with pytest.raises(ValueError, match="completeness_ratio must be in"):
        ForwardBar(
            symbol="XAUUSD", timeframe="M1", interval_start=start, interval_end=end,
            first_observation_timestamp=start, last_observation_timestamp=start,
            bid_open=3700.0, bid_high=3700.0, bid_low=3700.0, bid_close=3700.0,
            ask_open=3700.25, ask_high=3700.25, ask_low=3700.25, ask_close=3700.25,
            open=3700.125, high=3700.125, low=3700.125, close=3700.125,
            tick_count=1, completeness_ratio=-0.1
        )

    # Ratio > 1.0 must raise ValueError
    with pytest.raises(ValueError, match="completeness_ratio must be in"):
        ForwardBar(
            symbol="XAUUSD", timeframe="M1", interval_start=start, interval_end=end,
            first_observation_timestamp=start, last_observation_timestamp=start,
            bid_open=3700.0, bid_high=3700.0, bid_low=3700.0, bid_close=3700.0,
            ask_open=3700.25, ask_high=3700.25, ask_low=3700.25, ask_close=3700.25,
            open=3700.125, high=3700.125, low=3700.125, close=3700.125,
            tick_count=1, completeness_ratio=1.05
        )

    # NaN ratio must raise ValueError
    with pytest.raises(ValueError, match="completeness_ratio must be in"):
        ForwardBar(
            symbol="XAUUSD", timeframe="M1", interval_start=start, interval_end=end,
            first_observation_timestamp=start, last_observation_timestamp=start,
            bid_open=3700.0, bid_high=3700.0, bid_low=3700.0, bid_close=3700.0,
            ask_open=3700.25, ask_high=3700.25, ask_low=3700.25, ask_close=3700.25,
            open=3700.125, high=3700.125, low=3700.125, close=3700.125,
            tick_count=1, completeness_ratio=float("nan")
        )


# ==============================================================================
# 6. SERIALIZATION & COMPATIBILITY
# ==============================================================================

def test_serialization_and_deserialization_compatibility():
    """Verify to_dict outputs new fields and from_dict safely handles both new and legacy formats."""
    start = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)

    bar = ForwardBar(
        symbol="XAUUSD", timeframe="M1", interval_start=start, interval_end=end,
        first_observation_timestamp=start + timedelta(seconds=15),
        last_observation_timestamp=start + timedelta(seconds=55),
        bid_open=3700.0, bid_high=3702.0, bid_low=3699.0, bid_close=3701.5,
        ask_open=3700.25, ask_high=3702.25, ask_low=3699.25, ask_close=3701.75,
        open=3700.125, high=3702.125, low=3699.125, close=3701.625,
        tick_count=42, tick_volume=42.0, is_finalized=True,
        finalized_at=end + timedelta(milliseconds=10),
        is_partial=True, expected_duration_seconds=60.0, observed_duration_seconds=45.0,
        completeness_ratio=0.75,
    )

    d = bar.to_dict()
    assert d["is_partial"] is True
    assert d["expected_duration_seconds"] == 60.0
    assert d["observed_duration_seconds"] == 45.0
    assert d["completeness_ratio"] == 0.75

    # Reconstruct via from_dict
    reconstructed = ForwardBar.from_dict(d)
    assert reconstructed.is_partial is True
    assert reconstructed.completeness_ratio == 0.75
    assert reconstructed.observed_duration_seconds == 45.0
    assert reconstructed.symbol == "XAUUSD"
    assert reconstructed.bid_close == 3701.5

    # Test legacy format missing the new fields
    legacy_dict = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-19T14:27:00+00:00",
        "interval_end": "2026-11-19T14:28:00+00:00",
        "first_observation_timestamp": "2026-11-19T14:27:35.212000+00:00",
        "last_observation_timestamp": "2026-11-19T14:27:58.764000+00:00",
        "bid_open": 3706.877, "bid_high": 3707.091, "bid_low": 3706.188, "bid_close": 3706.681,
        "ask_open": 3707.117, "ask_high": 3707.331, "ask_low": 3706.428, "ask_close": 3706.921,
        "open": 3706.997, "high": 3707.211, "low": 3706.308, "close": 3706.801,
        "tick_count": 37, "tick_volume": 1.0,
        "provenance": "LIVE_SOURCE", "feed_session_id": "session_legacy",
        "is_finalized": True, "finalized_at": "2026-11-19T14:28:00.377594+00:00",
    }
    legacy_bar = ForwardBar.from_dict(legacy_dict)
    assert legacy_bar.symbol == "XAUUSD"
    assert legacy_bar.is_finalized is True
    assert legacy_bar.is_partial is True  # Phase 10.2: unmeasured legacy records cannot claim complete coverage
    assert legacy_bar.expected_duration_seconds == 60.0
    assert legacy_bar.observed_duration_seconds == 0.0
    assert legacy_bar.completeness_ratio == 0.0
    assert legacy_bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert legacy_bar.is_research_eligible is False


# ==============================================================================
# 7. FLUSHING IDEMPOTENCY & COLLECTOR INTEGRATION
# ==============================================================================

def test_no_duplicated_observations_during_shutdown_flushing():
    """Verify flush() is strictly idempotent and does not duplicate observations."""
    resampler = CausalBarResampler(symbol="XAUUSD")
    resampler.feed_start_time = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    # Ingest 3 quotes in minute 10:00
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)))
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc)))
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 30, tzinfo=timezone.utc)))

    # First flush
    flushed_1 = resampler.flush(feed_end_time=datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc))
    assert len(flushed_1) == 2  # One M1, one M5
    assert flushed_1[0].tick_count == 3

    # Second flush immediately after
    flushed_2 = resampler.flush(feed_end_time=datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc))
    assert len(flushed_2) == 0  # Zero duplicates emitted


@pytest.mark.asyncio
async def test_quarantined_quotes_remain_excluded_from_bars(tmp_path):
    """Verify that quarantined 5σ spike quotes are excluded from both normal and flushed trailing bars."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = SyntheticStreamingConnector()
    validator = QuoteValidator(min_spike_samples=3)

    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=8,
        connector=connector,
        validator=validator,
    )

    async def emit():
        await asyncio.sleep(0.05)
        # Establish stable baseline around 3700.0 (5 ticks)
        for i in range(5):
            connector.emit_quote(make_quote(
                bid=3700.0 + (i * 0.01), ask=3700.25 + (i * 0.01),
                ts=datetime(2026, 11, 20, 10, 0, i * 2, tzinfo=timezone.utc),
                seq=i + 1,
            ))

        # Emit 2 extreme spikes (> 5σ)
        connector.emit_quote(make_quote(
            bid=3750.0, ask=3750.25,
            ts=datetime(2026, 11, 20, 10, 0, 15, tzinfo=timezone.utc),
            seq=6,
        ))
        connector.emit_quote(make_quote(
            bid=3752.0, ask=3752.25,
            ts=datetime(2026, 11, 20, 10, 0, 16, tzinfo=timezone.utc),
            seq=7,
        ))

        # Emit valid quote back at baseline
        connector.emit_quote(make_quote(
            bid=3700.05, ask=3700.30,
            ts=datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc),
            seq=8,
        ))
        await asyncio.sleep(0.05)
        collector.stop()

    emitter = asyncio.create_task(emit())
    await collector.run_async()
    await emitter

    # Verify that the flushed bar excludes the spike prices
    bars_m1_path = collector.session_dir / "bars_m1.jsonl"
    assert bars_m1_path.exists()
    with open(bars_m1_path, "r", encoding="utf-8") as f:
        bars = [json.loads(line) for line in f if line.strip()]

    assert len(bars) >= 1
    trailing_bar = bars[0]
    # The 2 spikes (3750.0) must NOT appear in high
    assert trailing_bar["high"] < 3710.0
    # Tick count reflects only valid quotes (6 valid, 2 quarantined)
    assert trailing_bar["tick_count"] == 6
    assert trailing_bar["is_partial"] is True


def test_causal_watermark_and_interval_boundary_behavior_intact():
    """Verify that watermark advances monotonically and late ticks do not alter finalized bars."""
    resampler = CausalBarResampler(symbol="XAUUSD")

    # Ingest quote in 10:00
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)))
    assert resampler.watermark == datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc)

    # Ingest quote in 10:01 (finalizes 10:00)
    resampler.ingest_quote(make_quote(ts=datetime(2026, 11, 20, 10, 1, 15, tzinfo=timezone.utc)))
    assert resampler.watermark == datetime(2026, 11, 20, 10, 1, 15, tzinfo=timezone.utc)

    # Ingest a late tick arriving with timestamp 10:00:50 (belongs to past finalized bar)
    late_quote = make_quote(bid=3999.0, ask=3999.25, ts=datetime(2026, 11, 20, 10, 0, 50, tzinfo=timezone.utc))
    resampler.ingest_quote(late_quote)

    # Watermark did not regress
    assert resampler.watermark == datetime(2026, 11, 20, 10, 1, 15, tzinfo=timezone.utc)

    # Finalized bar for 10:00 was NOT modified by late quote
    finalized_m1 = resampler.get_finalized_bars("M1")
    assert len(finalized_m1) == 1
    assert finalized_m1[0].high < 3800.0


@pytest.mark.asyncio
async def test_resolution_journal_and_shutdown_flushing_coexistence(tmp_path):
    """Verify that collector shutdown flushes trailing bars AND persists quarantine resolutions correctly."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = SyntheticStreamingConnector()
    validator = QuoteValidator(min_spike_samples=3)

    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=6,
        connector=connector,
        validator=validator,
    )

    async def emit():
        await asyncio.sleep(0.05)
        # 3 baseline ticks
        for i in range(3):
            connector.emit_quote(make_quote(
                bid=3700.0, ask=3700.25,
                ts=datetime(2026, 11, 20, 10, 0, i * 5, tzinfo=timezone.utc)
            ))
        # 2 spike ticks quarantined
        connector.emit_quote(make_quote(
            bid=3750.0, ask=3750.25,
            ts=datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc)
        ))
        connector.emit_quote(make_quote(
            bid=3750.0, ask=3750.25,
            ts=datetime(2026, 11, 20, 10, 0, 25, tzinfo=timezone.utc)
        ))
        # 1 tick reverting back to baseline
        connector.emit_quote(make_quote(
            bid=3700.0, ask=3700.25,
            ts=datetime(2026, 11, 20, 10, 0, 30, tzinfo=timezone.utc),
            seq=6,
        ))
        await asyncio.sleep(0.05)
        collector.stop()

    emitter = asyncio.create_task(emit())
    await collector.run_async()
    await emitter

    # Check manifest
    manifest_path = collector.session_dir / "manifest.json"
    assert manifest_path.exists()
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    # Both quarantine resolution and flushed trailing bars exist
    assert manifest["quarantine_resolution_summary"]["record_count"] >= 1
    assert manifest["finalized_m1_bars"] >= 1
    assert manifest["finalized_m5_bars"] >= 1

    # Check trailing M1 bar
    bars_m1_path = collector.session_dir / "bars_m1.jsonl"
    with open(bars_m1_path, "r", encoding="utf-8") as f:
        bars = [json.loads(line) for line in f if line.strip()]

    assert len(bars) >= 1
    assert bars[0]["is_partial"] is True
    assert "completeness_ratio" in bars[0]
