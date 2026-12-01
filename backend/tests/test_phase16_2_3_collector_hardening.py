"""
Phase 16.2.3: Forward Collector Reliability Hardening Integration Test Suite.

Covers (strictly offline using synthetic local mocks/subprocesses — ZERO Exness API calls):
1. Explicit WebSocket lifecycle events (CONNECTING, CONNECTED, DISCONNECTED, RECONNECTING, RECONNECTED, TERMINATED).
2. Quote silence vs 15s APP_RECEIVE_TIMEOUT vs transport disconnection (never misclassifies open silent socket as disconnected).
3. Raw quote durability (PER_QUOTE_FLUSH prevents buffered loss on hard termination + periodic fdatasync/fsync).
4. Concurrent collection protection via flock, stale lock recovery without active-lock deletion, atomic session dir collision guard.
5. 14,400-second exact monotonic duration termination & completeness classification.
6. SIGINT, SIGTERM, simulated SIGKILL crash recovery, unresolved quarantine classification, and repeated reconnect failure handling.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any, Dict, List
from unittest.mock import patch
import pytest

from backend.app.market_data.forward.base_connector import BaseMarketDataConnector
from backend.app.market_data.forward.collector import (
    ConcurrentCollectionError,
    ForwardDataCollector,
    compute_file_sha256,
)
from backend.app.market_data.forward.exness_connector import ExnessWebSocketConnector
from backend.app.market_data.forward.models import DataProvenance, ForwardQuote


TEST_API_KEY = "exnsk-test-api-key-1234567890abcdef"
TEST_SECRET_HEX = "cf2c8619cdb8d45852b9f39f4a2fa3e3f56f07f8b2b5844370abe59af7539f91aa5ad930d81cc7b7846769cd9ab321e0b27a1a6881d125a4da588318bbddbf38"
TEST_ACCOUNT_ID = "17000732096"


class MockLocalFeedConnector(BaseMarketDataConnector):
    """Offline controllable feed connector supporting quote & lifecycle injection."""

    def __init__(self, symbol: str = "XAUUSD"):
        super().__init__(source_id="mock_offline_feed", provenance=DataProvenance.LIVE_SOURCE)
        self.symbol = symbol.upper()
        self._running = False

    def start(self) -> bool:
        self._connected = True
        self._running = True
        return True

    async def start_async(self) -> bool:
        self._connected = True
        self._running = True
        self._notify_connection_event("CONNECTED", timestamp=datetime.now(timezone.utc).isoformat(), is_reconnect=False)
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


def _quote(
    bid: float = 3865.10,
    ask: float = 3865.34,
    ts: datetime | None = None,
) -> ForwardQuote:
    t = ts or datetime.now(timezone.utc)
    return ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=bid,
        ask=ask,
        provider_timestamp=t,
        receipt_timestamp=t + timedelta(milliseconds=30),
        provider_sequence=1,
        source_id="mock_offline_feed",
        source_type="MOCK_WEBSOCKET",
        feed_session_id="mock_sess",
        provenance=DataProvenance.LIVE_SOURCE,
        execution_eligible=True,
        data_quality_status="VALID",
        stated_spread=round(ask - bid, 5),
    )


def _fwd_root(tmp_path: Path) -> Path:
    return tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"


# ==============================================================================
# 1. EXNESS WEBSOCKET LIFECYCLE & SILENCE DISTINCTION TESTS (OFFLINE MOCK)
# ==============================================================================


@pytest.mark.asyncio
async def test_ws_lifecycle_disconnect_reconnect_and_app_timeout_distinction():
    """
    Verifies explicit CONNECTING -> CONNECTED -> APP_RECEIVE_TIMEOUT -> DISCONNECTED ->
    RECONNECTING -> RECONNECTED -> TERMINATED telemetry without misclassifying receive timeouts.
    """
    connector = ExnessWebSocketConnector(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        max_reconnect_delay=0.05,
    )
    connector.app_receive_timeout_seconds = 0.03
    connector._cached_access_point = "https://ap-mock.example.invalid"

    events: List[tuple[str, Dict[str, Any]]] = []
    quotes_seen: List[ForwardQuote] = []
    connector.subscribe_connection_event(lambda name, payload: events.append((name, payload)))
    connector.subscribe(lambda q: quotes_seen.append(q))

    attempt_idx = {"n": 0}

    class FakeWS:
        def __init__(self, idx: int):
            self.idx = idx
            self.step = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def send(self, payload: str):
            return None

        async def recv(self) -> str:
            self.step += 1
            if self.idx == 1:
                if self.step == 1:
                    return json.dumps({"id": "ticks-xauusd", "code": 200})
                if self.step == 2:
                    # Trigger app_receive_timeout without dropping connection!
                    await asyncio.sleep(0.1)
                    return json.dumps({})
                if self.step == 3:
                    return json.dumps({
                        "instrument": "XAUUSD",
                        "bid": "3865.10",
                        "ask": "3865.34",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                raise ConnectionResetError("Simulated TCP reset")
            else:
                if self.step == 1:
                    return json.dumps({"id": "ticks-xauusd", "code": 200})
                if self.step == 2:
                    return json.dumps({
                        "instrument": "XAUUSD",
                        "bid": "3865.20",
                        "ask": "3865.44",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                connector._running = False
                await asyncio.sleep(0.01)
                raise asyncio.CancelledError()

    def fake_connect(*args, **kwargs):
        attempt_idx["n"] += 1
        return FakeWS(attempt_idx["n"])

    with patch("backend.app.market_data.forward.exness_connector.websockets.connect", side_effect=fake_connect):
        connector._running = True
        await connector._run_ws_lifecycle()

    names = [n for n, _ in events]
    assert "CONNECTING" in names
    assert "CONNECTED" in names
    assert "APP_RECEIVE_TIMEOUT" in names
    assert "DISCONNECTED" in names
    assert "RECONNECTING" in names
    assert "RECONNECTED" in names
    assert names[-1] == "TERMINATED"

    # Zero synthetic/fabricated ticks created during APP_RECEIVE_TIMEOUT -> strictly 2 genuine mocked ticks
    assert len(quotes_seen) == 2

    # Verify required metadata on RECONNECTED
    reconn_payload = next(p for n, p in events if n == "RECONNECTED")
    assert reconn_payload["attempt_number"] >= 2
    assert "ConnectionResetError" in reconn_payload["disconnect_reason"]
    assert reconn_payload["reconnect_delay_seconds"] >= 0.0
    assert reconn_payload["reconnected_at_utc"] is not None
    assert reconn_payload["endpoint"] == "ap-mock.example.invalid"

    # Exactly 1 disconnect before reconnect (APP_RECEIVE_TIMEOUT did NOT count as DISCONNECTED)
    assert names.count("DISCONNECTED") == 1


@pytest.mark.asyncio
async def test_ws_repeated_reconnect_failures_clean_termination():
    """Verifies repeated WebSocket connect errors back off cleanly and emit TERMINATED when halted."""
    connector = ExnessWebSocketConnector(
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        auto_reconnect=True,
        max_reconnect_delay=0.03,
    )
    connector._cached_access_point = "https://ap-mock.example.invalid"

    events: List[tuple[str, Dict[str, Any]]] = []
    connector.subscribe_connection_event(lambda n, p: events.append((n, p)))

    fail_count = {"n": 0}

    def always_fail(*args, **kwargs):
        fail_count["n"] += 1
        if fail_count["n"] >= 3:
            connector._running = False
        raise OSError("Simulated network unreachable")

    with patch("backend.app.market_data.forward.exness_connector.websockets.connect", side_effect=always_fail):
        connector._running = True
        await connector._run_ws_lifecycle()

    names = [n for n, _ in events]
    assert names.count("DISCONNECTED") == 3
    assert names.count("RECONNECTING") == 2
    assert names[-1] == "TERMINATED"


# ==============================================================================
# 2. COLLECTOR DURATION (14,400s), SIGNALS, SILENCE & COMPLETENESS TESTS
# ==============================================================================


@pytest.mark.asyncio
async def test_collector_exact_14400_second_duration_and_completeness(tmp_path):
    """
    Verifies exact 14,400-second bounded monotonic duration handling, clean bar flush,
    no accidental continuation, and COMPLETE_BOUNDED_SESSION classification.
    """
    storage_root = _fwd_root(tmp_path)
    connector = MockLocalFeedConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_p16_2_3_4h_duration_test",
        duration_seconds=14400.0,
        connector=connector,
    )

    real_mono = time.monotonic
    offset = {"sec": 0.0}

    def adv_mono() -> float:
        return real_mono() + offset["sec"]

    async def driver():
        await asyncio.sleep(0.05)
        t0 = datetime(2026, 12, 7, 13, 15, 0, tzinfo=timezone.utc)
        connector.emit_quote(_quote(3865.0, 3865.24, t0 + timedelta(seconds=10)))
        connector.emit_quote(_quote(3865.2, 3865.44, t0 + timedelta(seconds=70)))
        await asyncio.sleep(0.02)
        # Advance elapsed duration past 14,400.0s boundary cleanly while preserving real asyncio event loop clock
        collector._start_time = datetime.now(timezone.utc) - timedelta(seconds=14400.2)
        offset["sec"] = 14400.2

    with patch("backend.app.market_data.forward.collector.time.monotonic", side_effect=adv_mono):
        t_drv = asyncio.create_task(driver())
        report = await collector.run_async()
        await t_drv

    assert collector._stop_reason == "DURATION_REACHED"
    manifest = json.loads((collector.session_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["target_duration_seconds"] == 14400.0
    assert manifest["shutdown_reason"] == "DURATION_REACHED"
    assert manifest["actual_duration_seconds"] >= 14400.0
    assert manifest["session_completeness"]["classification"] == "COMPLETE_BOUNDED_SESSION"
    assert manifest["session_completeness"]["is_complete_bounded_session"] is True
    assert manifest["finalized_m1_bars"] >= 1


@pytest.mark.asyncio
async def test_collector_sigint_and_sigterm_graceful_incomplete_classification(tmp_path):
    """Verifies real OS SIGINT and SIGTERM interrupt early bounded runs cleanly with SHA-256 manifests."""
    storage_root = _fwd_root(tmp_path)

    for sig, expected_reason in ((signal.SIGINT, "SIGNAL_SIGINT"), (signal.SIGTERM, "SIGNAL_SIGTERM")):
        connector = MockLocalFeedConnector()
        collector = ForwardDataCollector(
            symbol="XAUUSD",
            storage_root=str(storage_root),
            session_id=f"fwd_sig_{expected_reason.lower()}",
            duration_seconds=14400.0,
            connector=connector,
        )

        async def send_sig():
            await asyncio.sleep(0.05)
            connector.emit_quote(_quote(3865.0, 3865.24))
            await asyncio.sleep(0.05)
            os.kill(os.getpid(), sig)

        t_sig = asyncio.create_task(send_sig())
        await collector.run_async()
        await t_sig

        assert collector._stop_reason == expected_reason
        manifest = json.loads((collector.session_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["shutdown_reason"] == expected_reason
        assert manifest["session_completeness"]["classification"] == "INCOMPLETE_EARLY_TERMINATION"
        assert manifest["session_completeness"]["is_complete_bounded_session"] is False
        assert manifest["data_files"][0]["sha256"] == compute_file_sha256(collector.session_dir / "quotes.jsonl")


@pytest.mark.asyncio
async def test_collector_quote_silence_without_disconnect_and_quarantine_shutdown(tmp_path):
    """
    Verifies silence (>15s) records INTERNAL_GAP without marking socket DISCONNECTED,
    and active unresolved quarantine on interruption forces INCOMPLETE_UNRESOLVED_QUARANTINE.
    """
    storage_root = _fwd_root(tmp_path)
    connector = MockLocalFeedConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_silence_and_quarantine",
        duration_seconds=14400.0,
        connector=connector,
        fsync_interval_ticks=2,
    )

    async def drive():
        await asyncio.sleep(0.04)
        base = datetime(2026, 12, 7, 10, 0, 0, tzinfo=timezone.utc)
        # Warm baseline quotes (with 25s quote silence gap in middle)
        for i in range(6):
            connector.emit_quote(_quote(3865.0 + 0.01 * i, 3865.24 + 0.01 * i, base + timedelta(seconds=i)))
        # Trigger APP_RECEIVE_TIMEOUT event without disconnecting socket
        connector._notify_connection_event(
            "APP_RECEIVE_TIMEOUT",
            timestamp=(base + timedelta(seconds=20)).isoformat(),
            attempt_number=1,
            session_id="mock_sess",
            endpoint="mock",
            note="Silence without socket failure",
        )
        # Next valid quote after 26s gap triggers INTERNAL_GAP in resampler
        connector.emit_quote(_quote(3865.05, 3865.29, base + timedelta(seconds=31)))
        # Emit >= 60 ticks baseline so validator locks std, then inject extreme spike (>5σ) into quarantine without recovery
        for k in range(32, 95):
            connector.emit_quote(_quote(3865.0 + (0.02 if k % 2 else -0.02), 3865.24 + (0.02 if k % 2 else -0.02), base + timedelta(seconds=k)))
        # Huge regime jump enters quarantine immediately before manual stop
        connector.emit_quote(_quote(3920.0, 3920.24, base + timedelta(seconds=96)))
        collector._stop_reason = "MANUAL_STOP"
        collector.stop()

    t_drv = asyncio.create_task(drive())
    report = await collector.run_async()
    await t_drv

    manifest = json.loads((collector.session_dir / "manifest.json").read_text(encoding="utf-8"))
    assert report.reliability.disconnect_count == 0
    assert report.reliability.app_receive_timeout_count == 1
    assert manifest["gap_summary"]["silence_gaps"] >= 1
    assert manifest["durability_policy"]["kernel_sync_count"] >= 1
    assert manifest["quarantine_resolution_summary"]["counts_by_type"]["UNRESOLVED_AT_SHUTDOWN"] >= 1
    assert manifest["session_completeness"]["classification"] == "INCOMPLETE_UNRESOLVED_QUARANTINE"


# ==============================================================================
# 3. CONCURRENT LOCK, SESSION COLLISION, STALE LOCK & SIGKILL DURABILITY TESTS
# ==============================================================================


@pytest.mark.asyncio
async def test_collector_concurrent_lock_and_session_collision(tmp_path):
    """Verifies active flock blocks duplicate concurrent collector without touching active lock or creating session dirs."""
    storage_root = _fwd_root(tmp_path)
    c1 = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_primary_active",
        duration_seconds=2.0,
        connector=MockLocalFeedConnector(),
    )
    c2 = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_duplicate_blocked",
        duration_seconds=2.0,
        connector=MockLocalFeedConnector(),
    )

    async def launch_c2_mid_run():
        await asyncio.sleep(0.08)
        with pytest.raises(ConcurrentCollectionError, match="CONCURRENT_COLLECTION_BLOCKED"):
            await c2.run_async()
        # Blocked session MUST NOT create directory or replacement directories
        assert not c2.session_dir.exists()
        c1.stop()

    t2 = asyncio.create_task(launch_c2_mid_run())
    await c1.run_async()
    await t2

    # Same session_id collision is refused after completion
    with pytest.raises(FileExistsError, match="already exists"):
        ForwardDataCollector(
            symbol="XAUUSD",
            storage_root=str(storage_root),
            session_id="fwd_primary_active",
            connector=MockLocalFeedConnector(),
        )


def test_collector_sigkill_durability_and_stale_lock_recovery(tmp_path):
    """
    Spawns an isolated local Python subprocess writing 7 quotes (< prior 10-tick threshold),
    terminates it with SIGKILL, and verifies:
    - All 7 quotes were ALREADY flushed line-by-line to quotes.jsonl on disk (zero userspace loss).
    - Leaving the lockfile marked LOCKED (stale) does NOT block subsequent acquisition via flock recovery.
    """
    storage_root = _fwd_root(tmp_path)
    child_code = f"""
import asyncio, os, sys
from pathlib import Path
from backend.app.market_data.forward.collector import ForwardDataCollector
from backend.tests.test_phase16_2_3_collector_hardening import MockLocalFeedConnector, _quote

async def main():
    c = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root={repr(str(storage_root))},
        session_id="fwd_sigkill_victim",
        duration_seconds=120.0,
        connector=MockLocalFeedConnector(),
    )
    async def emit_seven():
        await asyncio.sleep(0.05)
        for _ in range(7):
            c.connector.emit_quote(_quote())
        print("EMITTED_7", flush=True)
        await asyncio.sleep(60.0)
    t = asyncio.create_task(emit_seven())
    await c.run_async()

asyncio.run(main())
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code],
        cwd="/home/abbosov/work/trade",
        env={**os.environ, "PYTHONPATH": "."},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # Wait cleanly until subprocess prints EMITTED_7
        line = proc.stdout.readline() if proc.stdout else ""
        assert "EMITTED_7" in line
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()

    # 1. Verify all 7 quotes persisted cleanly prior to SIGKILL (never lost in userspace buffer, never manufactured)
    victim_quotes = storage_root / "sessions" / "fwd_sigkill_victim" / "quotes.jsonl"
    assert victim_quotes.is_file()
    persisted = [json.loads(l) for l in victim_quotes.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(persisted) == 7

    # 2. Verify lockfile still reads stale LOCKED status from dead process
    lock_file = storage_root / ".collector_xauusd.lock"
    assert lock_file.is_file()
    assert json.loads(lock_file.read_text(encoding="utf-8"))["status"] == "LOCKED"

    # 3. Verify subsequent collector recovers stale flock safely without failure
    c_next = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_post_crash_recovery",
        max_ticks=2,
        connector=MockLocalFeedConnector(),
    )

    async def run_next():
        async def emit2():
            await asyncio.sleep(0.04)
            c_next.connector.emit_quote(_quote())
            c_next.connector.emit_quote(_quote())
        t = asyncio.create_task(emit2())
        await c_next.run_async()
        await t

    asyncio.run(run_next())
    manifest_next = json.loads((c_next.session_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_next["process_lock_info"]["stale_lock_recovered"] is True
    assert manifest_next["session_completeness"]["classification"] == "COMPLETE_BOUNDED_SESSION"
    assert json.loads(lock_file.read_text(encoding="utf-8"))["status"] == "RELEASED"
