"""
Phase 10.2 Corrective Implementation Test Suite:
Quote-Silence Detection & Legacy Coverage Safety Verification.

Tests 10 mandatory regression areas:
1. Default ForwardDataCollector detects quote silence > 15 seconds.
2. Detected interval is counted exactly once.
3. Overlapping quote-silence and disconnect gaps are not double-counted.
4. Quote-silence-affected bar cannot be research eligible.
5. Normal short quote interval below threshold does not create false gap.
6. Legacy LIVE_SOURCE record without coverage metadata is ineligible.
7. Phase 10.1 record with explicit valid completeness metadata remains compatible.
8. Phase 10.2 complete record with explicit quality/gap metadata remains compatible.
9. Missing and unknown provenance remain ineligible.
10. Serialization and deserialization preserve corrected semantics.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import pytest

from backend.app.market_data.forward.base_connector import BaseMarketDataConnector
from backend.app.market_data.forward.collector import (
    DEFAULT_QUOTE_GAP_THRESHOLD_SECONDS,
    ForwardDataCollector,
)
from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
    ForwardQuote,
    QuoteValidationStatus,
)
from backend.app.market_data.forward.resampler import CausalBarResampler, FeedGapRecord
from backend.app.market_data.forward.validator import QuoteValidator


# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------

class SyntheticStreamingConnector(BaseMarketDataConnector):
    """Synthetic test connector emitting controllable quotes and connection events."""

    def __init__(self, symbol: str = "XAUUSD"):
        super().__init__(source_id="synthetic_test_feed", provenance=DataProvenance.LIVE_SOURCE)
        self.symbol = symbol.upper()
        self._running = False
        self._connected = False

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
        self._notify_connection_event("CONNECTED", timestamp=t, reason="SIMULATED_TEST_RECONNECT")


def make_quote(
    bid: float,
    ask: float,
    ts: datetime,
    symbol: str = "XAUUSD",
    seq: int = 1,
    provenance: DataProvenance = DataProvenance.LIVE_SOURCE,
) -> ForwardQuote:
    """Helper to create a validated ForwardQuote."""
    return ForwardQuote(
        instrument=symbol,
        provider_symbol=symbol,
        normalized_symbol=symbol,
        bid=bid,
        ask=ask,
        provider_timestamp=ts,
        receipt_timestamp=ts + timedelta(milliseconds=20),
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
# 1. Default ForwardDataCollector detects quote silence > 15 seconds
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_1_default_collector_detects_quote_silence(tmp_path: Path):
    """Verify that default ForwardDataCollector configures 15s threshold and detects silence > 15s."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = SyntheticStreamingConnector()

    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=2,
        connector=connector,
    )

    # Verify default configuration
    assert collector.quote_gap_threshold_seconds == DEFAULT_QUOTE_GAP_THRESHOLD_SECONDS
    assert collector.quote_gap_threshold_seconds == 15.0
    assert collector.resampler._quote_gap_threshold_seconds == 15.0

    async def emit():
        await asyncio.sleep(0.02)
        # First quote at 10:00:05
        connector.emit_quote(make_quote(
            bid=3700.0, ask=3700.25,
            ts=datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc),
            seq=1,
        ))
        # Second quote at 10:00:25 (silence delta = 20s > 15s)
        connector.emit_quote(make_quote(
            bid=3700.1, ask=3700.35,
            ts=datetime(2026, 11, 20, 10, 0, 25, tzinfo=timezone.utc),
            seq=2,
        ))
        await asyncio.sleep(0.02)
        collector.stop()

    emitter = asyncio.create_task(emit())
    await collector.run_async()
    await emitter

    # Verify that a QUOTE_SILENCE gap was recorded by resampler
    gaps = collector.resampler.gap_records
    silence_gaps = [g for g in gaps if g.gap_type == "QUOTE_SILENCE"]
    assert len(silence_gaps) >= 1
    sg = silence_gaps[0]
    assert sg.duration_seconds == 20.0
    assert sg.start_time == datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc)
    assert sg.end_time == datetime(2026, 11, 20, 10, 0, 25, tzinfo=timezone.utc)
    assert "internal feed gap, cause uncertain" in sg.description


# ---------------------------------------------------------------------------
# 2. Detected interval is counted exactly once
# ---------------------------------------------------------------------------
def test_2_silence_gap_counted_exactly_once():
    """Verify that a silence gap in a bar interval is measured without duplication."""
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        quote_gap_threshold_seconds=15.0,
    )

    # Quote 1 at 10:00:05
    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=datetime(2026, 11, 20, 10, 0, 5, tzinfo=timezone.utc),
        seq=1,
    ))
    # Quote 2 at 10:00:30 (delta = 25s > 15s threshold)
    resampler.ingest_quote(make_quote(
        bid=3700.1, ask=3700.35,
        ts=datetime(2026, 11, 20, 10, 0, 30, tzinfo=timezone.utc),
        seq=2,
    ))
    # Quote 3 at 10:00:45 (delta = 15s <= 15s)
    resampler.ingest_quote(make_quote(
        bid=3700.2, ask=3700.45,
        ts=datetime(2026, 11, 20, 10, 0, 45, tzinfo=timezone.utc),
        seq=3,
    ))
    # Quote 4 at 10:00:55 (delta = 10s <= 15s)
    resampler.ingest_quote(make_quote(
        bid=3700.25, ask=3700.50,
        ts=datetime(2026, 11, 20, 10, 0, 55, tzinfo=timezone.utc),
        seq=4,
    ))
    # Quote 5 at 10:01:02 to cross M1 boundary (delta = 7s <= 15s)
    finalized = resampler.ingest_quote(make_quote(
        bid=3700.3, ask=3700.55,
        ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc),
        seq=5,
    ))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    # Expected: silence gap was [10:00:05, 10:00:30], exactly 25.0s
    assert bar.gap_count == 1
    assert bar.uncovered_gap_seconds == 25.0
    assert bar.expected_duration_seconds == 60.0
    assert bar.observed_duration_seconds == 35.0  # 60.0 - 25.0
    assert bar.completeness_ratio == round(35.0 / 60.0, 6)


# ---------------------------------------------------------------------------
# 3. Overlapping quote-silence and disconnect gaps are not double-counted
# ---------------------------------------------------------------------------
def test_3_overlapping_silence_and_disconnect_deduplicated():
    """Verify that overlapping quote-silence and disconnect intervals merge properly."""
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        quote_gap_threshold_seconds=15.0,
    )

    # Initial quote at 10:00:00
    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        seq=1,
    ))
    # Quote at 10:00:10
    resampler.ingest_quote(make_quote(
        bid=3700.05, ask=3700.30,
        ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc),
        seq=2,
    ))
    # Silence gap: Next quote at 10:00:35 (delta = 25s > 15s) -> silence gap [10:00:10, 10:00:35] (25s)
    resampler.ingest_quote(make_quote(
        bid=3700.10, ask=3700.35,
        ts=datetime(2026, 11, 20, 10, 0, 35, tzinfo=timezone.utc),
        seq=3,
    ))

    # Overlapping disconnect gap registered from 10:00:20 to 10:00:45 (25s)
    resampler.register_gap(
        start_time=datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 20, 10, 0, 45, tzinfo=timezone.utc),
        gap_type="DISCONNECT",
        description="Overlapping disconnect gap",
    )

    # Regular quotes to finish the bar without creating extra silence gaps
    resampler.ingest_quote(make_quote(
        bid=3700.15, ask=3700.40,
        ts=datetime(2026, 11, 20, 10, 0, 50, tzinfo=timezone.utc),
        seq=4,
    ))
    resampler.ingest_quote(make_quote(
        bid=3700.20, ask=3700.45,
        ts=datetime(2026, 11, 20, 10, 0, 58, tzinfo=timezone.utc),
        seq=5,
    ))
    # Boundary crossing quote to finalize M1 bar (delta = 4s <= 15s)
    finalized = resampler.ingest_quote(make_quote(
        bid=3700.25, ask=3700.50,
        ts=datetime(2026, 11, 20, 10, 1, 2, tzinfo=timezone.utc),
        seq=6,
    ))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    # Gap intervals: [10:00:10, 10:00:35] (25s) and [10:00:20, 10:00:45] (25s)
    # Merged union is [10:00:10, 10:00:45], exactly 35.0s, NOT 25 + 25 = 50.0s!
    assert bar.uncovered_gap_seconds == 35.0
    assert bar.observed_duration_seconds == 25.0  # 60.0 - 35.0
    assert bar.gap_count == 2


# ---------------------------------------------------------------------------
# 4. Quote-silence-affected bar cannot be research eligible
# ---------------------------------------------------------------------------
def test_4_quote_silence_affected_bar_ineligible():
    """Verify that any bar experiencing quote silence is classified as INTERNAL_GAP and ineligible."""
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        quote_gap_threshold_seconds=15.0,
    )

    # Ingest quotes with a 16s silence gap (just over 15s threshold)
    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=datetime(2026, 11, 20, 10, 0, 10, tzinfo=timezone.utc),
        seq=1,
    ))
    resampler.ingest_quote(make_quote(
        bid=3700.1, ask=3700.35,
        ts=datetime(2026, 11, 20, 10, 0, 26, tzinfo=timezone.utc),  # 16s delta
        seq=2,
    ))
    # Keep remaining ticks closely spaced (delta <= 12s) to avoid extra silence gaps
    resampler.ingest_quote(make_quote(
        bid=3700.15, ask=3700.40,
        ts=datetime(2026, 11, 20, 10, 0, 38, tzinfo=timezone.utc),
        seq=3,
    ))
    resampler.ingest_quote(make_quote(
        bid=3700.20, ask=3700.45,
        ts=datetime(2026, 11, 20, 10, 0, 50, tzinfo=timezone.utc),
        seq=4,
    ))
    resampler.ingest_quote(make_quote(
        bid=3700.25, ask=3700.50,
        ts=datetime(2026, 11, 20, 10, 0, 58, tzinfo=timezone.utc),
        seq=5,
    ))
    # Close out bar
    finalized = resampler.ingest_quote(make_quote(
        bid=3700.30, ask=3700.55,
        ts=datetime(2026, 11, 20, 10, 1, 1, tzinfo=timezone.utc),
        seq=6,
    ))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.quality_classification == BarQualityClassification.INTERNAL_GAP
    assert bar.is_research_eligible is False
    assert bar.gap_count == 1
    assert bar.uncovered_gap_seconds == 16.0


# ---------------------------------------------------------------------------
# 5. Normal short quote interval below threshold does not create false gap
# ---------------------------------------------------------------------------
def test_5_normal_short_quote_interval_no_false_gap():
    """Verify that quotes arriving <= threshold (e.g. 5s, 10s, 14s) do not trigger gaps."""
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
        quote_gap_threshold_seconds=15.0,
    )

    # Quotes arriving at 0s, 10s, 22s (delta 12s), 35s (delta 13s), 49s (delta 14s), 59s (delta 10s)
    timestamps = [
        datetime(2026, 11, 20, 10, 0, s, tzinfo=timezone.utc)
        for s in (0, 10, 22, 35, 49, 59)
    ]
    for i, ts in enumerate(timestamps):
        resampler.ingest_quote(make_quote(
            bid=3700.0 + (i * 0.05),
            ask=3700.25 + (i * 0.05),
            ts=ts,
            seq=i + 1,
        ))

    # Cross boundary
    finalized = resampler.ingest_quote(make_quote(
        bid=3700.5, ask=3700.75,
        ts=datetime(2026, 11, 20, 10, 1, 1, tzinfo=timezone.utc),
        seq=7,
    ))

    m1_bars = [b for b in finalized if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert bar.quality_classification == BarQualityClassification.COMPLETE
    assert bar.is_research_eligible is True
    assert bar.is_partial is False
    assert bar.completeness_ratio == 1.0
    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0


# ---------------------------------------------------------------------------
# 6. Legacy LIVE_SOURCE record without coverage metadata is ineligible
# ---------------------------------------------------------------------------
def test_6_legacy_live_source_record_ineligible():
    """Verify that legacy forward bars without coverage metadata cannot claim coverage or eligibility."""
    legacy_dict = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-19T14:27:00+00:00",
        "interval_end": "2026-11-19T14:28:00+00:00",
        "first_observation_timestamp": "2026-11-19T14:27:01+00:00",
        "last_observation_timestamp": "2026-11-19T14:27:59+00:00",
        "bid_open": 3700.0, "bid_high": 3702.0, "bid_low": 3699.0, "bid_close": 3701.0,
        "ask_open": 3700.25, "ask_high": 3702.25, "ask_low": 3699.25, "ask_close": 3701.25,
        "open": 3700.125, "high": 3702.125, "low": 3699.125, "close": 3701.125,
        "tick_count": 50,
        "tick_volume": 50.0,
        "provenance": "LIVE_SOURCE",
        "feed_session_id": "session_legacy_pre_phase10",
        "is_finalized": True,
        "finalized_at": "2026-11-19T14:28:01+00:00",
        # Explicitly NO completeness_ratio, is_partial, observed_duration_seconds, or quality_classification
    }

    bar = ForwardBar.from_dict(legacy_dict)

    # Safety Invariant: unmeasured legacy data must NOT be marked complete or research eligible
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False

    # Historical market data fields preserved faithfully
    assert bar.symbol == "XAUUSD"
    assert bar.provenance == DataProvenance.LIVE_SOURCE
    assert bar.open == 3700.125
    assert bar.close == 3701.125
    assert bar.tick_count == 50


# ---------------------------------------------------------------------------
# 7. Phase 10.1 record with explicit valid completeness metadata remains compatible
# ---------------------------------------------------------------------------
def test_7_phase10_1_record_compatibility():
    """Verify that Phase 10.1 records with explicit completeness deserialize accurately."""
    # Complete Phase 10.1 record
    complete_dict = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00",
        "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:00+00:00",
        "last_observation_timestamp": "2026-11-20T10:00:59+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0,
        "provenance": "LIVE_SOURCE",
        "feed_session_id": "session_p10_1",
        "is_finalized": True,
        "finalized_at": "2026-11-20T10:01:01+00:00",
        "is_partial": False,
        "expected_duration_seconds": 60.0,
        "observed_duration_seconds": 60.0,
        "completeness_ratio": 1.0,
    }

    bar_complete = ForwardBar.from_dict(complete_dict)
    assert bar_complete.is_partial is False
    assert bar_complete.completeness_ratio == 1.0
    assert bar_complete.quality_classification == BarQualityClassification.COMPLETE
    assert bar_complete.is_research_eligible is True

    # Partial Phase 10.1 record
    partial_dict = dict(complete_dict)
    partial_dict["is_partial"] = True
    partial_dict["completeness_ratio"] = 0.5
    partial_dict["observed_duration_seconds"] = 30.0

    bar_partial = ForwardBar.from_dict(partial_dict)
    assert bar_partial.is_partial is True
    assert bar_partial.completeness_ratio == 0.5
    assert bar_partial.quality_classification == BarQualityClassification.INITIAL_PARTIAL
    assert bar_partial.is_research_eligible is False


# ---------------------------------------------------------------------------
# 8. Phase 10.2 complete record with explicit quality/gap metadata remains compatible
# ---------------------------------------------------------------------------
def test_8_phase10_2_complete_record_compatibility():
    """Verify that full Phase 10.2 record round-trips with all quality metrics."""
    data = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00",
        "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:00+00:00",
        "last_observation_timestamp": "2026-11-20T10:00:59+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0,
        "provenance": "LIVE_SOURCE",
        "feed_session_id": "session_p10_2",
        "is_finalized": True,
        "finalized_at": "2026-11-20T10:01:01+00:00",
        "is_partial": False,
        "expected_duration_seconds": 60.0,
        "observed_duration_seconds": 60.0,
        "completeness_ratio": 1.0,
        "quality_classification": "COMPLETE",
        "is_research_eligible": True,
        "gap_count": 0,
        "uncovered_gap_seconds": 0.0,
    }

    bar = ForwardBar.from_dict(data)
    assert bar.quality_classification == BarQualityClassification.COMPLETE
    assert bar.is_research_eligible is True
    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0


# ---------------------------------------------------------------------------
# 9. Missing and unknown provenance remain ineligible
# ---------------------------------------------------------------------------
def test_9_missing_and_unknown_provenance_ineligible():
    """Verify that unknown, missing, demo, or simulated provenance cannot be research eligible."""
    base_dict = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00",
        "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:00+00:00",
        "last_observation_timestamp": "2026-11-20T10:00:59+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0,
        "feed_session_id": "session_prov_test",
        "is_finalized": True,
        "is_partial": False,
        "expected_duration_seconds": 60.0,
        "observed_duration_seconds": 60.0,
        "completeness_ratio": 1.0,
        "quality_classification": "COMPLETE",
        "is_research_eligible": True,
        "gap_count": 0,
        "uncovered_gap_seconds": 0.0,
    }

    # Case A: Missing provenance key
    d_no_prov = dict(base_dict)
    bar_no_prov = ForwardBar.from_dict(d_no_prov)
    assert bar_no_prov.provenance == DataProvenance.LOCAL_SIMULATION
    assert bar_no_prov.is_research_eligible is False

    # Case B: Unknown provenance string
    d_unknown = dict(base_dict, provenance="UNKNOWN_PROVIDER_XYZ")
    bar_unknown = ForwardBar.from_dict(d_unknown)
    assert bar_unknown.provenance == DataProvenance.LOCAL_SIMULATION
    assert bar_unknown.is_research_eligible is False

    # Case C: DISPLAY_ONLY provenance
    d_display = dict(base_dict, provenance="DISPLAY_ONLY")
    bar_display = ForwardBar.from_dict(d_display)
    assert bar_display.provenance == DataProvenance.DISPLAY_ONLY
    assert bar_display.is_research_eligible is False

    # Case D: LOCAL_SIMULATION provenance
    d_sim = dict(base_dict, provenance="LOCAL_SIMULATION")
    bar_sim = ForwardBar.from_dict(d_sim)
    assert bar_sim.provenance == DataProvenance.LOCAL_SIMULATION
    assert bar_sim.is_research_eligible is False


# ---------------------------------------------------------------------------
# 10. Serialization and deserialization preserve corrected semantics
# ---------------------------------------------------------------------------
def test_10_serialization_round_trip():
    """Verify that serialization to_dict and deserialization from_dict round-trip flawlessly."""
    classifications = [
        BarQualityClassification.COMPLETE,
        BarQualityClassification.INTERNAL_GAP,
        BarQualityClassification.DISCONNECTED,
        BarQualityClassification.INITIAL_PARTIAL,
        BarQualityClassification.TRAILING_PARTIAL,
        BarQualityClassification.INSUFFICIENT_COVERAGE,
    ]

    for qc in classifications:
        is_complete = (qc == BarQualityClassification.COMPLETE)
        bar = ForwardBar(
            symbol="XAUUSD",
            timeframe="M1",
            interval_start=datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc),
            interval_end=datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc),
            first_observation_timestamp=datetime(2026, 11, 20, 10, 0, 1, tzinfo=timezone.utc),
            last_observation_timestamp=datetime(2026, 11, 20, 10, 0, 58, tzinfo=timezone.utc),
            bid_open=3700.0, bid_high=3701.0, bid_low=3699.5, bid_close=3700.5,
            ask_open=3700.25, ask_high=3701.25, ask_low=3699.75, ask_close=3700.75,
            open=3700.125, high=3701.125, low=3699.625, close=3700.625,
            tick_count=45, tick_volume=45.0,
            provenance=DataProvenance.LIVE_SOURCE,
            feed_session_id="session_round_trip",
            is_finalized=True,
            finalized_at=datetime(2026, 11, 20, 10, 1, 1, tzinfo=timezone.utc),
            is_partial=not is_complete,
            expected_duration_seconds=60.0,
            observed_duration_seconds=60.0 if is_complete else 40.0,
            completeness_ratio=1.0 if is_complete else round(40.0 / 60.0, 6),
            quality_classification=qc,
            is_research_eligible=is_complete,
            gap_count=0 if is_complete else 1,
            uncovered_gap_seconds=0.0 if is_complete else 20.0,
        )

        d = bar.to_dict()
        reconstructed = ForwardBar.from_dict(d)

        assert reconstructed.symbol == bar.symbol
        assert reconstructed.timeframe == bar.timeframe
        assert reconstructed.interval_start == bar.interval_start
        assert reconstructed.interval_end == bar.interval_end
        assert reconstructed.quality_classification == bar.quality_classification
        assert reconstructed.is_research_eligible == bar.is_research_eligible
        assert reconstructed.gap_count == bar.gap_count
        assert reconstructed.uncovered_gap_seconds == bar.uncovered_gap_seconds
        assert reconstructed.is_partial == bar.is_partial
        assert reconstructed.completeness_ratio == bar.completeness_ratio
        assert reconstructed.observed_duration_seconds == bar.observed_duration_seconds
        assert reconstructed.provenance == bar.provenance


# ==============================================================================
# 11. DEFECT A: STRICT DESERIALIZATION ADVERSARIAL TESTS
# ==============================================================================

def test_adversarial_only_completeness_ratio():
    """Verify that a record containing only completeness_ratio is rejected as unmeasured."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_1", "is_finalized": True,
        "completeness_ratio": 1.0,  # Missing is_partial and observed_duration_seconds
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_only_quality_classification():
    """Verify that a record containing only quality_classification is rejected as unmeasured."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_2", "is_finalized": True,
        "quality_classification": "COMPLETE",  # Missing complete coverage tuple
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_only_is_partial_false():
    """Verify that a record containing only is_partial=False is rejected as unmeasured."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_3", "is_finalized": True,
        "is_partial": False,  # Missing completeness_ratio and observed_duration_seconds
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_only_observed_duration():
    """Verify that a record containing only observed_duration_seconds is rejected as unmeasured."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_4", "is_finalized": True,
        "observed_duration_seconds": 20.0,  # Missing completeness_ratio and is_partial
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_ratio_duration_inconsistency():
    """Verify that contradictory completeness_ratio=1.0 and observed_duration=20s on a 60s bar is rejected."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_5", "is_finalized": True,
        "is_partial": False,
        "expected_duration_seconds": 60.0,
        "observed_duration_seconds": 20.0,
        "completeness_ratio": 1.0,  # Inconsistent: 20/60 != 1.0!
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_invalid_interval_boundaries():
    """Verify that missing or inverted interval boundaries fail coverage validation."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:01:00+00:00",  # Inverted! start > end
        "interval_end": "2026-11-20T10:00:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_6", "is_finalized": True,
        "is_partial": False, "observed_duration_seconds": 60.0, "completeness_ratio": 1.0,
        # missing expected_duration_seconds and invalid interval boundaries
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_contradictory_partial_and_complete():
    """Verify that is_partial=True with quality_classification=COMPLETE resolves contradiction."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:35+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_7", "is_finalized": True,
        "is_partial": True,
        "expected_duration_seconds": 60.0,
        "observed_duration_seconds": 30.0,
        "completeness_ratio": 0.5,
        "quality_classification": "COMPLETE",  # Contradiction: partial bar cannot be COMPLETE
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


def test_adversarial_serialized_research_eligible_true_untrusted():
    """Verify that serialized is_research_eligible=True without coverage metadata is rejected."""
    d = {
        "symbol": "XAUUSD", "timeframe": "M1",
        "interval_start": "2026-11-20T10:00:00+00:00", "interval_end": "2026-11-20T10:01:00+00:00",
        "first_observation_timestamp": "2026-11-20T10:00:05+00:00", "last_observation_timestamp": "2026-11-20T10:00:55+00:00",
        "bid_open": 3700.0, "bid_high": 3701.0, "bid_low": 3699.5, "bid_close": 3700.5,
        "ask_open": 3700.25, "ask_high": 3701.25, "ask_low": 3699.75, "ask_close": 3700.75,
        "open": 3700.125, "high": 3701.125, "low": 3699.625, "close": 3700.625,
        "tick_count": 40, "tick_volume": 40.0, "provenance": "LIVE_SOURCE",
        "feed_session_id": "test_adv_8", "is_finalized": True,
        "is_research_eligible": True,  # Untrusted without measured coverage tuple
    }
    bar = ForwardBar.from_dict(d)
    assert bar.is_partial is True
    assert bar.completeness_ratio == 0.0
    assert bar.observed_duration_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.is_research_eligible is False


# ==============================================================================
# 12. DEFECT B: SHUTDOWN TRAILING QUOTE-SILENCE REGRESSION TESTS
# ==============================================================================

def test_shutdown_silence_full_minute_boundary():
    """
    Test 1: Full-minute boundary trailing silence.
    First quote at 10:00:01. No further quotes. Collection ends at 10:01:00 (59s silence > 15s).
    Verify that 59s trailing silence is recorded and resulting M1 bar is not COMPLETE and ineligible.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=t0,
        quote_gap_threshold_seconds=15.0,
    )

    # First quote at 10:00:01
    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=t0 + timedelta(seconds=1),
        seq=1,
    ))

    # Collection shuts down at 10:01:00 (exactly at the 60s boundary)
    flushed = resampler.flush(feed_end_time=t0 + timedelta(seconds=60))
    m1_bars = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    # Verify trailing silence was recorded
    assert len(resampler.gap_records) == 1
    gap = resampler.gap_records[0]
    assert gap.gap_type == "QUOTE_SILENCE"
    assert gap.start_time == t0 + timedelta(seconds=1)
    assert gap.end_time == t0 + timedelta(seconds=60)
    assert gap.duration_seconds == 59.0
    assert "internal feed gap, cause uncertain" in gap.description

    # Verify bar is not COMPLETE and not research-eligible
    assert bar.quality_classification == BarQualityClassification.INTERNAL_GAP
    assert bar.is_research_eligible is False
    assert bar.gap_count == 1
    assert bar.uncovered_gap_seconds == 59.0
    assert bar.observed_duration_seconds == 1.0


def test_shutdown_silence_mid_interval():
    """
    Test 2: Mid-interval shutdown trailing silence.
    First quote at 10:00:05. Collection stops 25s later at 10:00:30 (before boundary).
    Verify that trailing silence is recorded before partial bar is finalized.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=t0,
        quote_gap_threshold_seconds=15.0,
    )

    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=t0 + timedelta(seconds=5),
        seq=1,
    ))

    # Stop collection mid-interval at 10:00:30 (25s silence > 15s)
    flushed = resampler.flush(feed_end_time=t0 + timedelta(seconds=30))
    m1_bars = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert len(resampler.gap_records) == 1
    gap = resampler.gap_records[0]
    assert gap.gap_type == "QUOTE_SILENCE"
    assert gap.duration_seconds == 25.0

    assert bar.is_partial is True
    assert bar.quality_classification == BarQualityClassification.INTERNAL_GAP
    assert bar.is_research_eligible is False
    assert bar.gap_count == 1
    assert bar.uncovered_gap_seconds == 25.0
    assert bar.observed_duration_seconds == 5.0  # 30s nominal elapsed - 25s gap = 5s


def test_shutdown_silence_short_silence_no_false_gap():
    """
    Test 3: Short trailing silence below threshold.
    Final quote at 10:00:20 followed by shutdown at 10:00:30 (delta 10s <= 15s).
    Verify that no quote-silence gap is falsely registered.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=t0,
        quote_gap_threshold_seconds=15.0,
    )

    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=t0 + timedelta(seconds=20),
        seq=1,
    ))

    # Shutdown 10s later (<= 15s)
    flushed = resampler.flush(feed_end_time=t0 + timedelta(seconds=30))
    m1_bars = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    assert len(resampler.gap_records) == 0
    assert bar.gap_count == 0
    assert bar.uncovered_gap_seconds == 0.0
    assert bar.quality_classification == BarQualityClassification.TRAILING_PARTIAL


def test_shutdown_silence_disconnect_overlap_union():
    """
    Test 4: Disconnect overlap and flush idempotency.
    Final quote silence overlaps an already registered disconnect.
    Verify that uncovered duration is calculated as interval union, not sum of durations.
    Verify that repeated flushes do not duplicate records.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    resampler = CausalBarResampler(
        symbol="XAUUSD",
        feed_start_time=t0,
        quote_gap_threshold_seconds=15.0,
    )

    # Quote 1 at 10:00:10
    resampler.ingest_quote(make_quote(
        bid=3700.0, ask=3700.25,
        ts=t0 + timedelta(seconds=10),
        seq=1,
    ))

    # Disconnect registered from 10:00:20 to 10:00:40 (20s)
    resampler.register_gap(
        start_time=t0 + timedelta(seconds=20),
        end_time=t0 + timedelta(seconds=40),
        gap_type="DISCONNECT",
        description="WS network drop",
    )

    # Shutdown at 10:00:45 (trailing silence from 10:00:10 to 10:00:45 = 35s)
    flushed = resampler.flush(feed_end_time=t0 + timedelta(seconds=45))
    m1_bars = [b for b in flushed if b.timeframe == "M1"]
    assert len(m1_bars) == 1
    bar = m1_bars[0]

    # Two gap records exist in audit journal: 1 disconnect (20s) + 1 silence (35s)
    assert len(resampler.gap_records) == 2

    # Uncovered gap seconds is the interval union: [10:00:10, 10:00:45] = 35.0s, NOT 20 + 35 = 55.0s!
    assert bar.uncovered_gap_seconds == 35.0
    assert bar.gap_count == 2
    assert bar.observed_duration_seconds == 10.0  # 45s - 35s = 10s
    assert bar.quality_classification == BarQualityClassification.DISCONNECTED
    assert bar.is_research_eligible is False

    # Verify idempotency: repeated flush call returns empty and does NOT duplicate gaps
    flushed_again = resampler.flush(feed_end_time=t0 + timedelta(seconds=45))
    assert len(flushed_again) == 0
    assert len(resampler.gap_records) == 2


def test_shutdown_silence_configuration_matrix():
    """
    Test 5: Configuration matrix for shutdown quote silence detection.
    Tests default 15s threshold, explicit custom threshold, explicit None disabling,
    and preconfigured resampler retention.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)

    # 1. Explicit custom threshold (5.0s)
    r_custom = CausalBarResampler(symbol="XAUUSD", feed_start_time=t0, quote_gap_threshold_seconds=5.0)
    r_custom.ingest_quote(make_quote(bid=3700.0, ask=3700.25, ts=t0 + timedelta(seconds=2), seq=1))
    r_custom.flush(feed_end_time=t0 + timedelta(seconds=10))  # 8s delta > 5s
    assert len(r_custom.gap_records) == 1
    assert r_custom.gap_records[0].duration_seconds == 8.0

    # 2. Explicit None disabling
    r_disabled = CausalBarResampler(symbol="XAUUSD", feed_start_time=t0, quote_gap_threshold_seconds=None)
    r_disabled.ingest_quote(make_quote(bid=3700.0, ask=3700.25, ts=t0 + timedelta(seconds=2), seq=1))
    r_disabled.flush(feed_end_time=t0 + timedelta(seconds=50))  # 48s delta, but disabled
    assert len(r_disabled.gap_records) == 0

    # 3. Default collector threshold (15.0s) via ForwardDataCollector
    collector_default = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root="data/forward_market/exness/XAUUSD",
        session_id="test_cfg_default",
    )
    assert collector_default.quote_gap_threshold_seconds == 15.0
    assert collector_default.resampler._quote_gap_threshold_seconds == 15.0

    # 4. Collector retaining preconfigured resampler
    r_pre = CausalBarResampler(symbol="XAUUSD", quote_gap_threshold_seconds=7.5)
    collector_pre = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root="data/forward_market/exness/XAUUSD",
        session_id="test_cfg_pre",
        resampler=r_pre,
    )
    assert collector_pre.quote_gap_threshold_seconds == 7.5
    assert collector_pre.resampler._quote_gap_threshold_seconds == 7.5
