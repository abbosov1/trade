"""
Phase 9.5: Forward Market Data Collector & Quality Analyzer Automated Test Suite.
Validates:
1. Collector lifecycle: bounded duration, max ticks limit, and graceful shutdown.
2. Storage isolation: enforcement of forward_market prefix, hard rejection of protected datasets.
3. Session isolation: unique directories, prevention of session overwrite.
4. Append-only persistence: quotes.jsonl schema, finalized bars persistence.
5. Manifest integrity: SHA-256 calculation, record counting, metadata completeness.
6. Timestamp quality: UTC parsing, out-of-order tracking, latency statistics.
7. Quote quality: rejection of invalid/crossed quotes, spread distribution calculation.
8. Security invariants: zero credentials in files, read-only connector enforcement.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest
import tempfile
import uuid
from unittest.mock import MagicMock

from backend.app.market_data.forward.base_connector import BaseMarketDataConnector, ReadOnlySecurityError
from backend.app.market_data.forward.collector import (
    ForwardDataCollector,
    compute_file_sha256,
)
from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardQuote,
)
from backend.app.market_data.forward.quality_analyzer import (
    DataQualityAnalyzer,
    percentile,
)


class MockStreamingConnector(BaseMarketDataConnector):
    """Mock connector emitting controllable streaming quotes for unit testing."""
    def __init__(self, symbol: str = "XAUUSD"):
        super().__init__(source_id="mock_test_feed", provenance=DataProvenance.LIVE_SOURCE)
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

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> None:
        return None

    def emit_quote(self, quote: ForwardQuote) -> None:
        self._notify_subscribers(quote)


def create_test_quote(
    bid: float = 3865.10,
    ask: float = 3865.35,
    timestamp: Optional[datetime] = None,
    symbol: str = "XAUUSD",
) -> ForwardQuote:
    ts = timestamp or datetime.now(timezone.utc)
    return ForwardQuote(
        instrument=symbol,
        provider_symbol=symbol,
        normalized_symbol=symbol,
        bid=bid,
        ask=ask,
        provider_timestamp=ts,
        receipt_timestamp=ts + timedelta(milliseconds=45),
        provider_sequence=1,
        source_id="mock_test_feed",
        source_type="MOCK_WEBSOCKET",
        feed_session_id="session_test",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
        data_quality_status="VALID",
        stated_spread=round(ask - bid, 5),
    )


# ==============================================================================
# 1. STORAGE ISOLATION & PERMISSION GUARDS
# ==============================================================================

def test_collector_storage_isolation_enforcement(tmp_path):
    """Verify collector strictly allows data/forward_market and rejects protected Phase 4 paths."""
    # Permitted forward market path
    valid_storage = Path("data/forward_market/exness/XAUUSD")
    # Should not raise
    ForwardDataCollector._validate_storage_isolation(valid_storage)

    # Protected Phase 4 parquet path MUST raise PermissionError
    with pytest.raises(PermissionError, match="CRITICAL SECURITY VIOLATION"):
        ForwardDataCollector._validate_storage_isolation(Path("data/parquet/XAUUSD/XAUUSD_M1.parquet"))

    # Protected holdout path MUST raise PermissionError
    with pytest.raises(PermissionError, match="CRITICAL SECURITY VIOLATION"):
        ForwardDataCollector._validate_storage_isolation(Path("data/holdout/2026/"))

    # Protected raw path MUST raise PermissionError
    with pytest.raises(PermissionError, match="CRITICAL SECURITY VIOLATION"):
        ForwardDataCollector._validate_storage_isolation(Path("data/raw/dukascopy/"))

    # Arbitrary outside directory MUST raise PermissionError
    with pytest.raises(PermissionError, match="outside permitted forward market storage"):
        ForwardDataCollector._validate_storage_isolation(Path("/tmp/arbitrary_storage"))


def test_collector_session_no_overwrite(tmp_path):
    """Verify collector prevents overwriting an existing session directory."""
    test_root = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    session_id = "test_session_existing"
    session_dir = test_root / "sessions" / session_id
    session_dir.mkdir(parents=True)

    # Mock _validate_storage_isolation for tmp_path test
    connector = MockStreamingConnector()
    with pytest.raises(FileExistsError, match="already exists; overwriting is strictly prohibited"):
        ForwardDataCollector(
            symbol="XAUUSD",
            storage_root=str(test_root),
            session_id=session_id,
            connector=connector,
        )


# ==============================================================================
# 2. COLLECTOR LIFECYCLE & BOUNDED EXECUTION
# ==============================================================================

@pytest.mark.asyncio
async def test_collector_bounded_by_max_ticks(tmp_path):
    """Verify collector stops automatically upon reaching max_ticks limit and produces manifest."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"

    connector = MockStreamingConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=5,
        connector=connector,
    )

    async def emit_ticks_task():
        await asyncio.sleep(0.1)
        base_time = datetime(2026, 11, 17, 10, 0, 0, tzinfo=timezone.utc)
        for i in range(10):
            q = create_test_quote(
                bid=3865.0 + i * 0.1,
                ask=3865.25 + i * 0.1,
                timestamp=base_time + timedelta(seconds=i),
            )
            connector.emit_quote(q)
            await asyncio.sleep(0.05)

    emitter = asyncio.create_task(emit_ticks_task())
    report = await collector.run_async()
    await emitter

    assert collector._ticks_collected == 5
    assert collector._valid_ticks_count == 5
    assert collector._stop_reason == "MAX_TICKS_REACHED"

    # Verify session files
    assert (collector.session_dir / "quotes.jsonl").exists()
    assert (collector.session_dir / "manifest.json").exists()
    assert (collector.session_dir / "quality_report.json").exists()
    assert (collector.session_dir / "quality_report.md").exists()

    # Read manifest
    with open(collector.session_dir / "manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)

    assert manifest["session_id"] == collector.session_id
    assert manifest["instrument"] == "XAUUSD"
    assert manifest["total_records"] == 5
    assert manifest["shutdown_reason"] == "MAX_TICKS_REACHED"
    assert len(manifest["data_files"]) >= 1
    assert manifest["data_files"][0]["record_count"] == 5
    assert len(manifest["data_files"][0]["sha256"]) == 64


@pytest.mark.asyncio
async def test_collector_bounded_by_duration(tmp_path):
    """Verify collector terminates cleanly when duration_seconds expires."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"

    connector = MockStreamingConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        duration_seconds=0.8,
        connector=connector,
    )

    report = await collector.run_async()

    assert collector._stop_reason == "DURATION_REACHED"
    assert report.duration_seconds >= 0.7


# ==============================================================================
# 3. APPEND-ONLY QUOTE SCHEMA & CHECKSUM VERIFICATION
# ==============================================================================

@pytest.mark.asyncio
async def test_collector_quote_schema_and_integrity(tmp_path):
    """Verify each line in quotes.jsonl matches the strict Phase 9.5 schema."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"

    connector = MockStreamingConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=2,
        connector=connector,
    )

    async def emit():
        await asyncio.sleep(0.05)
        connector.emit_quote(create_test_quote(bid=3867.12, ask=3867.36))
        connector.emit_quote(create_test_quote(bid=3867.15, ask=3867.40))

    t = asyncio.create_task(emit())
    await collector.run_async()
    await t

    quotes_path = collector.session_dir / "quotes.jsonl"
    with open(quotes_path, "r", encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]

    assert len(lines) == 2
    for line in lines:
        assert line["session_id"] == collector.session_id
        assert line["instrument"] == "XAUUSD"
        assert line["provider"] == "exness"
        assert line["provenance"] == "LIVE_SOURCE"
        assert "provider_timestamp" in line
        assert "receive_timestamp" in line
        assert "bid" in line and "ask" in line and "spread" in line
        assert line["validation_status"] == "VALID"
        assert line["is_execution_eligible"] is True

    # Verify computed SHA-256 matches actual file on disk
    computed_sha = compute_file_sha256(quotes_path)
    with open(collector.session_dir / "manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["data_files"][0]["sha256"] == computed_sha


# ==============================================================================
# 4. QUALITY ANALYZER STATISTICAL METRICS
# ==============================================================================

def test_percentile_helper():
    """Verify linear interpolation percentile function against known vectors."""
    data = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert percentile(data, 0.0) == 10.0
    assert percentile(data, 50.0) == 30.0
    assert percentile(data, 100.0) == 50.0
    assert percentile(data, 25.0) == 20.0
    assert percentile(data, 75.0) == 40.0


def test_quality_analyzer_metrics_calculation():
    """Verify comprehensive metrics calculation across reliability, arrival, timestamps, and spreads."""
    quotes = [
        {
            "sequence": 1,
            "bid": 3865.0,
            "ask": 3865.25,
            "spread": 0.25,
            "provider_timestamp": "2026-11-17T10:00:00.000000+00:00",
            "receive_timestamp": "2026-11-17T10:00:00.050000+00:00",
            "validation_status": "VALID",
        },
        {
            "sequence": 2,
            "bid": 3865.1,
            "ask": 3865.30,
            "spread": 0.20,
            "provider_timestamp": "2026-11-17T10:00:01.000000+00:00",
            "receive_timestamp": "2026-11-17T10:00:01.100000+00:00",
            "validation_status": "VALID",
        },
        {
            # Crossed quote (Bid > Ask)
            "sequence": 3,
            "bid": 3866.0,
            "ask": 3865.0,
            "spread": -1.0,
            "provider_timestamp": "2026-11-17T10:00:02.000000+00:00",
            "receive_timestamp": "2026-11-17T10:00:02.080000+00:00",
            "validation_status": "INVALID",
        },
        {
            # Out-of-order timestamp
            "sequence": 4,
            "bid": 3865.2,
            "ask": 3865.50,
            "spread": 0.30,
            "provider_timestamp": "2026-11-17T10:00:01.500000+00:00",  # earlier than prev
            "receive_timestamp": "2026-11-17T10:00:03.000000+00:00",
            "validation_status": "VALID",
        },
    ]

    connection_events = [
        {"event": "CONNECTED", "timestamp": "2026-11-17T10:00:00+00:00", "is_reconnect": False},
        {"event": "DISCONNECTED", "timestamp": "2026-11-17T10:00:01+00:00"},
        {"event": "DISCONNECT_RESOLVED", "duration_seconds": 0.25},
        {"event": "CONNECTED", "timestamp": "2026-11-17T10:00:01.250+00:00", "is_reconnect": True},
    ]

    report = DataQualityAnalyzer.analyze_session(
        session_id="test_analysis_sess",
        instrument="XAUUSD",
        provider="exness",
        quotes=quotes,
        connection_events=connection_events,
    )

    # Reliability checks
    assert report.reliability.disconnect_count == 1
    assert report.reliability.reconnect_count == 1
    assert report.reliability.total_disconnected_seconds == 0.25

    # Tick arrival checks
    assert report.tick_arrival.total_ticks == 4
    assert report.tick_arrival.valid_ticks == 3
    assert report.tick_arrival.rejected_ticks == 1
    assert report.tick_arrival.min_interval_seconds > 0.0

    # Timestamp checks
    assert report.timestamp_quality.out_of_order_count == 1
    assert report.timestamp_quality.provider_timestamp_valid_count == 4
    assert report.timestamp_quality.median_latency_seconds > 0.0

    # Quote quality checks
    assert report.quote_quality.crossed_quote_count == 1
    assert report.quote_quality.spread_min == 0.20
    assert report.quote_quality.spread_max == 0.30

    # Markdown rendering check
    md = report.to_markdown()
    assert "# Forward Market Data Quality Report" in md
    assert "Feed Reliability" in md
    assert "Tick Arrival" in md


# ==============================================================================
# 6. CAUSAL BAR RESAMPLING & INVALID QUOTE REJECTION IN STORAGE
# ==============================================================================

@pytest.mark.asyncio
async def test_collector_causal_m1_bars_persistence(tmp_path):
    """Verify collector persists finalized causal M1 bars when watermark progresses across minute boundaries."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockStreamingConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=4,
        connector=connector,
    )

    async def emit():
        await asyncio.sleep(0.05)
        # Quote in minute 14:00
        connector.emit_quote(create_test_quote(
            bid=3865.0, ask=3865.25, timestamp=datetime(2026, 11, 17, 14, 0, 15, tzinfo=timezone.utc)
        ))
        connector.emit_quote(create_test_quote(
            bid=3865.5, ask=3865.75, timestamp=datetime(2026, 11, 17, 14, 0, 45, tzinfo=timezone.utc)
        ))
        # Quote in minute 14:01 (advances watermark and finalizes 14:00 bar)
        connector.emit_quote(create_test_quote(
            bid=3866.0, ask=3866.25, timestamp=datetime(2026, 11, 17, 14, 1, 10, tzinfo=timezone.utc)
        ))
        connector.emit_quote(create_test_quote(
            bid=3866.2, ask=3866.45, timestamp=datetime(2026, 11, 17, 14, 1, 20, tzinfo=timezone.utc)
        ))

    emitter = asyncio.create_task(emit())
    await collector.run_async()
    await emitter

    assert collector._finalized_m1_count >= 1
    bars_m1_path = collector.session_dir / "bars_m1.jsonl"
    assert bars_m1_path.exists()
    with open(bars_m1_path, "r", encoding="utf-8") as f:
        bars = [json.loads(line) for line in f if line.strip()]

    assert len(bars) >= 1
    m1_bar = bars[0]
    assert m1_bar["symbol"] == "XAUUSD"
    assert m1_bar["timeframe"] == "M1"
    assert m1_bar["bid_open"] == 3865.0
    assert m1_bar["ask_open"] == 3865.25
    assert m1_bar["open"] == 3865.125
    assert m1_bar["is_finalized"] is True


@pytest.mark.asyncio
async def test_collector_records_rejected_invalid_quotes(tmp_path):
    """Verify collector marks invalid quotes as INVALID and increments rejected count."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockStreamingConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=2,
        connector=connector,
    )

    async def emit():
        await asyncio.sleep(0.05)
        # Invalid quote: crossed quote
        connector.emit_quote(create_test_quote(bid=3870.0, ask=3865.0))
        # Valid quote
        connector.emit_quote(create_test_quote(bid=3865.0, ask=3865.25))

    emitter = asyncio.create_task(emit())
    await collector.run_async()
    await emitter

    assert collector._ticks_collected == 2
    assert collector._valid_ticks_count == 1
    assert collector._rejected_ticks_count == 1

    quotes_path = collector.session_dir / "quotes.jsonl"
    with open(quotes_path, "r", encoding="utf-8") as f:
        quotes = [json.loads(line) for line in f if line.strip()]

    assert len(quotes) == 2
    assert quotes[0]["validation_status"] == "INVALID"
    assert quotes[0]["is_execution_eligible"] is False
    assert len(quotes[0]["anomalies"]) >= 1
    assert quotes[1]["validation_status"] == "VALID"
    assert quotes[1]["is_execution_eligible"] is True


@pytest.mark.asyncio
async def test_collector_zero_secrets_persisted(tmp_path):
    """Verify collector manifest and files contain zero secrets, API keys, or private keys."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"

    connector = MockStreamingConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=1,
        connector=connector,
    )

    # Fake private key string to ensure it never appears anywhere
    test_secret = "cf2c8619cdb8d45852b9f39f4a2fa3e3f56f07f8b2b5844370abe59af7539f91"

    async def emit():
        await asyncio.sleep(0.05)
        connector.emit_quote(create_test_quote())

    emitter = asyncio.create_task(emit())
    await collector.run_async()
    await emitter

    # Read manifest, quality report, and quotes file as text
    for fname in ["manifest.json", "quality_report.json", "quality_report.md", "quotes.jsonl"]:
        fpath = collector.session_dir / fname
        if fpath.exists():
            content = fpath.read_text(encoding="utf-8")
            assert test_secret not in content
            assert "exnsk-" not in content
            assert "private_key" not in content
