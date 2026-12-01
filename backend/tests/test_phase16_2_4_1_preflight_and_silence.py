"""
Phase 16.2.4.1: Standalone Preflight CLI & Quote-Silence Abort Policy Tests.

Strictly offline using local mocks and synthetic timelines — ZERO Exness API calls,
ZERO network WebSocket connections, and ZERO forward session launches.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch
import pytest

from backend.app.market_data.forward.base_connector import BaseMarketDataConnector
from backend.app.market_data.forward.collector import (
    DEFAULT_MAX_QUOTE_SILENCE_SECONDS,
    ForwardDataCollector,
    compute_file_sha256,
)
from backend.app.market_data.forward.models import DataProvenance, ForwardQuote
from backend.app.market_data.forward.quality_analyzer import evaluate_batch_acceptance
from backend.tests.test_phase16_2_3_collector_hardening import (
    MockLocalFeedConnector,
    TEST_ACCOUNT_ID,
    TEST_API_KEY,
    TEST_SECRET_HEX,
    _fwd_root,
    _quote,
)
from scripts.preflight_forward_collection import ForwardCollectionPreflight, PreflightReport


class MockPreflightConnector(BaseMarketDataConnector):
    """Offline mock WebSocket connector simulating bounded preflight quote streaming."""

    def __init__(self, quotes_to_emit: List[ForwardQuote], fail_handshake: bool = False):
        super().__init__(source_id="mock_preflight_ws", provenance=DataProvenance.LIVE_SOURCE)
        self.quotes_to_emit = quotes_to_emit
        self.fail_handshake = fail_handshake
        self._running = False
        self._task: asyncio.Task | None = None
        self._cached_access_point: str | None = None

    def start(self) -> bool:
        return True

    async def start_async(self) -> bool:
        self._running = True
        if self.fail_handshake:
            self._connected = False
            self._notify_connection_event(
                "DISCONNECTED",
                timestamp=datetime.now(timezone.utc).isoformat(),
                reason="Mocked WS 403/timeout",
            )
            return False

        self._connected = True
        self._notify_connection_event(
            "CONNECTED",
            timestamp=datetime.now(timezone.utc).isoformat(),
            attempt_number=1,
            endpoint="ap-mock.example.invalid",
            is_reconnect=False,
        )

        async def _emit():
            for q in self.quotes_to_emit:
                if not self._running:
                    break
                await asyncio.sleep(0.01)
                self._notify_subscribers(q)

        self._task = asyncio.create_task(_emit())
        return True

    def stop(self) -> None:
        self._running = False
        self._connected = False
        if self._task and not self._task.done():
            self._task.cancel()

    async def stop_async(self) -> None:
        self.stop()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def is_connected(self) -> bool:
        return self._connected and self._running

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> ForwardQuote | None:
        return self.quotes_to_emit[-1] if self.quotes_to_emit else None


def _mock_rest_client(
    *,
    is_demo: bool = True,
    ap_url: str = "https://ap-mock.exness-api.com",
    trade_mode: Any = "enabled",
    omit_trade_mode: bool = False,
    auth_error: Exception | None = None,
) -> MagicMock:
    rest = MagicMock()
    if auth_error is not None:
        rest.get_account_details.side_effect = auth_error
    else:
        rest.get_account_details.return_value = {
            "account_id": TEST_ACCOUNT_ID,
            "is_demo": is_demo,
        }
    rest.discover_access_point.return_value = ap_url
    cond: Dict[str, Any] = {
        "instrument": "XAUUSD",
        "contract_size": "100",
        "volume_min": "0.01",
    }
    if not omit_trade_mode:
        cond["trade_mode"] = trade_mode
    rest.get_instrument_conditions.return_value = cond
    return rest


def _valid_live_quotes(count: int = 3) -> List[ForwardQuote]:
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    out = []
    for i in range(count):
        pt = now + timedelta(milliseconds=150 * (i + 1))
        rt = pt + timedelta(milliseconds=25)
        out.append(
            ForwardQuote(
                instrument="XAUUSD",
                provider_symbol="XAUUSD",
                normalized_symbol="XAUUSD",
                bid=3865.10 + 0.01 * i,
                ask=3865.34 + 0.01 * i,
                provider_timestamp=pt,
                receipt_timestamp=rt,
                provider_sequence=i + 1,
                source_id="mock_preflight_ws",
                source_type="EXNESS_WEBSOCKET",
                feed_session_id="mock_preflight_sess",
                provenance=DataProvenance.LIVE_SOURCE,
                execution_eligible=True,
                data_quality_status="VALID",
                stated_spread=0.24,
            )
        )
    return out


# ==============================================================================
# 1. STANDALONE PREFLIGHT GATE TESTS (STRICTLY OFFLINE MOCKS)
# ==============================================================================


@pytest.mark.asyncio
async def test_preflight_all_gates_pass_with_zero_disk_side_effects(tmp_path):
    """
    Validates full PASS across all preflight gates, UTC timestamps, sanitized output
    without credentials, and ZERO session dirs / quotes / manifests created on disk.
    """
    storage_root = _fwd_root(tmp_path)
    rest = _mock_rest_client()
    conn = MockPreflightConnector(_valid_live_quotes(4))

    preflight = ForwardCollectionPreflight(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_exness_xauusd_p16_bA_s01",
        account_environment="demo",
        observation_seconds=2.0,
        min_quotes=3,
        max_spread_usd=2.50,
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        rest_client=rest,
        connector=conn,
    )

    with patch("scripts.preflight_forward_collection.settings") as mock_settings:
        mock_settings.LIVE_TRADING_ENABLED = False
        mock_settings.TRADING_MODE = "paper"
        report = await preflight.run_async()

    assert isinstance(report, PreflightReport)
    assert report.overall_passed is True
    assert report.failed_gate is None
    assert all(g.passed for g in report.gates)
    assert report.observed_quotes_summary["count"] >= 3

    # Verify UTC ISO-8601 timestamps on report & gates
    assert report.started_at_utc.endswith("+00:00") or report.started_at_utc.endswith("Z")
    for gate in report.gates:
        assert gate.checked_at_utc.endswith("+00:00") or gate.checked_at_utc.endswith("Z")

    # Verify strict output sanitization (no private key, no full API key, no full account ID)
    rendered = report.to_text() + json.dumps(report.to_dict())
    assert TEST_SECRET_HEX not in rendered
    assert TEST_API_KEY not in rendered
    assert TEST_ACCOUNT_ID not in rendered

    # Preflight MUST NOT create storage_root, sessions dirs, lock files, quotes, or manifests
    assert not storage_root.exists()
    assert not (storage_root / "sessions").exists()
    assert not (storage_root / ".collector_xauusd.lock").exists()

    # Dynamic AP discovery must be invoked with force_refresh=True
    rest.discover_access_point.assert_called_with(force_refresh=True)


@pytest.mark.asyncio
async def test_preflight_fails_when_trade_mode_not_enabled(tmp_path):
    """Requires explicit trade_mode=enabled; fails on disabled, close_only, or missing field."""
    storage_root = _fwd_root(tmp_path)

    for bad_kwargs in (
        {"trade_mode": "disabled"},
        {"trade_mode": "close_only"},
        {"omit_trade_mode": True},
    ):
        rest = _mock_rest_client(**bad_kwargs)
        preflight = ForwardCollectionPreflight(
            symbol="XAUUSD",
            storage_root=str(storage_root),
            observation_seconds=1.0,
            api_key=TEST_API_KEY,
            private_key=TEST_SECRET_HEX,
            account_id=TEST_ACCOUNT_ID,
            rest_client=rest,
            connector=MockPreflightConnector(_valid_live_quotes(3)),
        )
        with patch("scripts.preflight_forward_collection.settings") as mock_settings:
            mock_settings.LIVE_TRADING_ENABLED = False
            mock_settings.TRADING_MODE = "paper"
            report = await preflight.run_async()

        assert report.overall_passed is False
        assert report.failed_gate == "INSTRUMENT_CONDITIONS_AND_TRADE_MODE"
        assert not storage_root.exists()


@pytest.mark.asyncio
async def test_preflight_fails_on_safety_env_auth_nonmonotonic_and_bad_spreads(tmp_path):
    """Verifies fail-closed rejection on unsafe trading mode, 401 auth error, non-monotonic ts, and crossed spreads."""
    storage_root = _fwd_root(tmp_path)

    # 1. LIVE_TRADING_ENABLED=True rejected immediately
    preflight_unsafe = ForwardCollectionPreflight(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        observation_seconds=1.0,
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        rest_client=_mock_rest_client(),
        connector=MockPreflightConnector(_valid_live_quotes(3)),
    )
    with patch("scripts.preflight_forward_collection.settings") as mock_settings:
        mock_settings.LIVE_TRADING_ENABLED = True
        mock_settings.TRADING_MODE = "paper"
        rep = await preflight_unsafe.run_async()
    assert rep.overall_passed is False
    assert rep.failed_gate == "SAFETY_AND_HOST_ENVIRONMENT"

    # 2. HTTP 401 authentication rejected cleanly without leaking secret
    preflight_auth = ForwardCollectionPreflight(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        observation_seconds=1.0,
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        rest_client=_mock_rest_client(auth_error=PermissionError("HTTP 401 Unauthorized")),
        connector=MockPreflightConnector(_valid_live_quotes(3)),
    )
    with patch("scripts.preflight_forward_collection.settings") as mock_settings:
        mock_settings.LIVE_TRADING_ENABLED = False
        mock_settings.TRADING_MODE = "paper"
        rep = await preflight_auth.run_async()
    assert rep.overall_passed is False
    assert rep.failed_gate == "READ_ONLY_AUTH_AND_ACCOUNT"
    assert TEST_SECRET_HEX not in rep.to_text()

    # 3. Non-monotonic backward provider timestamp rejected
    now = datetime.now(timezone.utc)
    backward_quotes = [
        _quote(3865.10, 3865.34, now),
        _quote(3865.12, 3865.36, now - timedelta(seconds=2)),
        _quote(3865.14, 3865.38, now + timedelta(seconds=1)),
    ]
    preflight_mono = ForwardCollectionPreflight(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        observation_seconds=1.0,
        min_quotes=3,
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        rest_client=_mock_rest_client(),
        connector=MockPreflightConnector(backward_quotes),
    )
    with patch("scripts.preflight_forward_collection.settings") as mock_settings:
        mock_settings.LIVE_TRADING_ENABLED = False
        mock_settings.TRADING_MODE = "paper"
        rep = await preflight_mono.run_async()
    assert rep.overall_passed is False
    assert rep.failed_gate == "QUOTE_STREAM_AND_TIMESTAMPS"

    # 4. Crossed quote (bid > ask) rejected on SPREAD_VALIDATION
    crossed_quotes = _valid_live_quotes(2) + [_quote(3865.50, 3865.40, datetime.now(timezone.utc))]
    preflight_crossed = ForwardCollectionPreflight(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        observation_seconds=1.0,
        min_quotes=3,
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        rest_client=_mock_rest_client(),
        connector=MockPreflightConnector(crossed_quotes),
    )
    with patch("scripts.preflight_forward_collection.settings") as mock_settings:
        mock_settings.LIVE_TRADING_ENABLED = False
        mock_settings.TRADING_MODE = "paper"
        rep = await preflight_crossed.run_async()
    assert rep.overall_passed is False
    assert rep.failed_gate == "SPREAD_VALIDATION"


@pytest.mark.asyncio
async def test_preflight_blocks_insufficient_quotes_and_ws_timeout(tmp_path):
    """Rejects stalled stream receiving fewer than min_quotes within bounded observation window."""
    storage_root = _fwd_root(tmp_path)
    preflight = ForwardCollectionPreflight(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        observation_seconds=0.12,
        min_quotes=3,
        api_key=TEST_API_KEY,
        private_key=TEST_SECRET_HEX,
        account_id=TEST_ACCOUNT_ID,
        rest_client=_mock_rest_client(),
        connector=MockPreflightConnector(_valid_live_quotes(1)),
    )
    with patch("scripts.preflight_forward_collection.settings") as mock_settings:
        mock_settings.LIVE_TRADING_ENABLED = False
        mock_settings.TRADING_MODE = "paper"
        rep = await preflight.run_async()

    assert rep.overall_passed is False
    assert rep.failed_gate == "QUOTE_STREAM_AND_TIMESTAMPS"
    assert not storage_root.exists()


# ==============================================================================
# 2. QUOTE-SILENCE ABORT POLICY & TELEMETRY TESTS
# ==============================================================================


def test_default_quote_silence_threshold_is_300_seconds():
    """Approved threshold must be 300s (cleanly above 44.5s and 119.2s observed historical pauses)."""
    assert DEFAULT_MAX_QUOTE_SILENCE_SECONDS == 300.0


@pytest.mark.asyncio
async def test_collector_silence_below_threshold_preserves_session_and_records_interval(tmp_path):
    """
    A 44.5s (Nov 30) or 119.2s (Nov 20) silence while socket stays open (< 300s threshold)
    MUST emit explicit silence interval start/end, keep disconnect_count == 0, and NEVER abort.
    """
    storage_root = _fwd_root(tmp_path)
    connector = MockLocalFeedConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_silence_44_5s_no_false_abort",
        duration_seconds=14400.0,
        max_quote_silence_seconds=300.0,
        connector=connector,
    )

    real_mono = time.monotonic
    offset = {"sec": 0.0}

    def adv_mono() -> float:
        return real_mono() + offset["sec"]

    async def drive():
        await asyncio.sleep(0.03)
        t0 = datetime(2026, 12, 7, 13, 15, 0, tzinfo=timezone.utc)
        connector.emit_quote(_quote(3865.10, 3865.30, t0))
        connector.emit_quote(_quote(3865.12, 3865.32, t0 + timedelta(seconds=2)))
        # Simulate 44.5s quiet flow + 15s APP_RECEIVE_TIMEOUT (< 300s abort threshold)
        offset["sec"] = 44.5
        connector._notify_connection_event(
            "APP_RECEIVE_TIMEOUT",
            timestamp=(t0 + timedelta(seconds=17)).isoformat(),
            attempt_number=1,
            session_id="mock_sess",
            endpoint="ap-mock.example.invalid",
        )
        await asyncio.sleep(0.02)
        # Quotes resume cleanly
        connector.emit_quote(_quote(3865.15, 3865.35, t0 + timedelta(seconds=46.5)))
        connector.emit_quote(_quote(3865.18, 3865.38, t0 + timedelta(seconds=62.0)))
        await asyncio.sleep(0.02)
        # Advance to full 14,400s session end cleanly after final quote
        offset["sec"] = 14400.2
        collector._start_time = datetime.now(timezone.utc) - timedelta(seconds=14400.2)

    with patch("backend.app.market_data.forward.collector.time.monotonic", side_effect=adv_mono):
        t_drv = asyncio.create_task(drive())
        report = await collector.run_async()
        await t_drv

    manifest = json.loads((collector.session_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["shutdown_reason"] == "DURATION_REACHED"
    assert manifest["session_completeness"]["classification"] == "COMPLETE_BOUNDED_SESSION"
    assert report.reliability.disconnect_count == 0
    assert report.reliability.app_receive_timeout_count == 1
    assert manifest["silence_policy_summary"]["silence_abort_triggered"] is False
    assert manifest["silence_policy_summary"]["silence_interval_count"] >= 1
    iv0 = manifest["silence_policy_summary"]["silence_intervals"][0]
    assert iv0["start_utc"] is not None and iv0["end_utc"] is not None
    assert iv0["ended_by"] == "QUOTE_RESUMED"


@pytest.mark.asyncio
async def test_collector_silence_abort_exceeding_max_duration_preserves_data_without_fabrication(tmp_path):
    """
    When open-socket quote silence exceeds max_quote_silence_seconds (e.g., 300s),
    collector stops cleanly with MAX_QUOTE_SILENCE_EXCEEDED, classifies INCOMPLETE_QUOTE_SILENCE_ABORT,
    records silence start/end, preserves prior quotes, synthesizes ZERO quotes, leaves disconnect_count==0,
    and creates NO replacement session.
    """
    storage_root = _fwd_root(tmp_path)
    connector = MockLocalFeedConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_silence_abort_300s",
        duration_seconds=14400.0,
        max_quote_silence_seconds=300.0,
        connector=connector,
    )

    real_mono = time.monotonic
    offset = {"sec": 0.0}

    def adv_mono() -> float:
        return real_mono() + offset["sec"]

    async def drive():
        await asyncio.sleep(0.03)
        t0 = datetime(2026, 12, 7, 13, 15, 0, tzinfo=timezone.utc)
        for i in range(4):
            connector.emit_quote(_quote(3865.0 + 0.01 * i, 3865.24 + 0.01 * i, t0 + timedelta(seconds=i)))
        await asyncio.sleep(0.02)
        # Emit two 15s app timeouts (socket open!) then advance monotonic clock beyond 300s silence ceiling
        offset["sec"] = 20.0
        connector._notify_connection_event("APP_RECEIVE_TIMEOUT", timestamp=(t0 + timedelta(seconds=20)).isoformat())
        await asyncio.sleep(0.02)
        offset["sec"] = 305.0

    with patch("backend.app.market_data.forward.collector.time.monotonic", side_effect=adv_mono):
        t_drv = asyncio.create_task(drive())
        report = await collector.run_async()
        await t_drv

    manifest = json.loads((collector.session_dir / "manifest.json").read_text(encoding="utf-8"))
    assert collector._stop_reason == "MAX_QUOTE_SILENCE_EXCEEDED"
    assert manifest["shutdown_reason"] == "MAX_QUOTE_SILENCE_EXCEEDED"
    assert manifest["session_completeness"]["classification"] == "INCOMPLETE_QUOTE_SILENCE_ABORT"
    assert manifest["session_completeness"]["is_complete_bounded_session"] is False

    # Missing ticks alone MUST NOT fabricate disconnects or replacement quotes
    assert report.reliability.disconnect_count == 0
    assert report.reliability.app_receive_timeout_count == 1
    assert manifest["total_records"] == 4
    persisted = (collector.session_dir / "quotes.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(persisted) == 4
    assert manifest["data_files"][0]["sha256"] == compute_file_sha256(collector.session_dir / "quotes.jsonl")

    sps = manifest["silence_policy_summary"]
    assert sps["max_quote_silence_seconds"] == 300.0
    assert sps["silence_abort_triggered"] is True
    assert sps["silence_interval_count"] >= 1
    assert sps["silence_intervals"][-1]["ended_by"] == "MAX_QUOTE_SILENCE_EXCEEDED"
    assert sps["silence_intervals"][-1]["start_utc"] is not None
    assert sps["silence_intervals"][-1]["end_utc"] is not None

    # No auto-spawned replacement session directory exists
    session_dirs = sorted(p.name for p in (storage_root / "sessions").iterdir() if p.is_dir())
    assert session_dirs == ["fwd_silence_abort_300s"]


@pytest.mark.asyncio
async def test_collector_transport_disconnect_preserved_independently_of_quote_silence(tmp_path):
    """Explicit DISCONNECTED / RECONNECTED events are preserved cleanly and do not trigger silence abort during reconnect."""
    storage_root = _fwd_root(tmp_path)
    connector = MockLocalFeedConnector()
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(storage_root),
        session_id="fwd_disconnect_not_silence",
        duration_seconds=14400.0,
        max_quote_silence_seconds=300.0,
        connector=connector,
    )

    real_mono = time.monotonic
    offset = {"sec": 0.0}

    def adv_mono() -> float:
        return real_mono() + offset["sec"]

    async def drive():
        await asyncio.sleep(0.03)
        t0 = datetime(2026, 12, 7, 13, 15, 0, tzinfo=timezone.utc)
        connector.emit_quote(_quote(3865.10, 3865.34, t0))
        connector._notify_connection_event(
            "DISCONNECTED",
            timestamp=(t0 + timedelta(seconds=5)).isoformat(),
            reason="Simulated TCP drop",
        )
        # Even if disconnect recovery takes 320s (> silence limit), transport failure stays DISCONNECTED until reconnected
        offset["sec"] = 325.0
        await asyncio.sleep(0.02)
        connector._notify_connection_event(
            "RECONNECTED",
            timestamp=(t0 + timedelta(seconds=325)).isoformat(),
            disconnect_reason="Simulated TCP drop",
            reconnect_delay_seconds=5.0,
        )
        connector.emit_quote(_quote(3865.20, 3865.44, t0 + timedelta(seconds=326)))
        collector.stop()

    with patch("backend.app.market_data.forward.collector.time.monotonic", side_effect=adv_mono):
        t_drv = asyncio.create_task(drive())
        report = await collector.run_async()
        await t_drv

    manifest = json.loads((collector.session_dir / "manifest.json").read_text(encoding="utf-8"))
    assert report.reliability.disconnect_count == 1
    assert report.reliability.reconnect_count == 1
    assert manifest["shutdown_reason"] == "MANUAL_STOP"
    assert manifest["silence_policy_summary"]["silence_abort_triggered"] is False
    assert manifest["gap_summary"]["disconnect_gaps"] == 1


def test_preflight_cli_help_and_fail_closed_exit_code(tmp_path):
    """Verify CLI runs cleanly offline (--help and missing/unsafe env fail-closed exit code 1) with 0 side effects."""
    res_help = subprocess.run(
        [sys.executable, "scripts/preflight_forward_collection.py", "--help"],
        cwd="/home/abbosov/work/trade",
        env={"PYTHONPATH": ".", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_help.returncode == 0
    assert "--observation-seconds" in res_help.stdout

    storage_root = _fwd_root(tmp_path)
    res_fail = subprocess.run(
        [
            sys.executable,
            "scripts/preflight_forward_collection.py",
            "--storage-dir",
            str(storage_root),
            "--session-id",
            "fwd_exness_xauusd_p16_bA_s01",
            "--json",
        ],
        cwd="/home/abbosov/work/trade",
        env={
            "PYTHONPATH": ".",
            "LIVE_TRADING_ENABLED": "false",
            "TRADING_MODE": "paper",
            "EXN_API_KEY": "",
            "EXN_PRIVATE_KEY": "",
            "EXN_ACCOUNT_ID": "",
            "PATH": "/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fail.returncode == 1
    payload = json.loads(res_fail.stdout)
    assert payload["overall_passed"] is False
    assert payload["failed_gate"] == "SAFETY_AND_HOST_ENVIRONMENT"
    assert not storage_root.exists()


def test_batch_a_acceptance_gate_requires_both_session_count_and_aggregate_bars():
    """
    Verifies Batch A acceptance fails if 7/8 sessions pass DURATION_REACHED while aggregate
    eligible M1 (< 1,700) or M5 (< 330) fails, and passes only when all gates hold jointly.
    """
    def _manifest(m1: int, m5: int, complete: bool = True) -> Dict[str, Any]:
        return {
            "shutdown_reason": "DURATION_REACHED" if complete else "SIGNAL_SIGTERM",
            "session_completeness": {"is_complete_bounded_session": complete},
            "quality_classification_summary": {
                "research_eligible_m1_bars": m1,
                "research_eligible_m5_bars": m5,
            },
            "quarantine_resolution_summary": {"counts_by_type": {"UNRESOLVED_AT_SHUTDOWN": 0}},
            "validation_stats": {"crossed_quotes": 0},
        }

    # Case 1: 7 full idealized sessions (239 M1 / 47 M5) + 8th died immediately -> 1,673 M1 / 329 M5 -> MUST FAIL
    manifests_7_only = [_manifest(239, 47, True) for _ in range(7)] + [_manifest(0, 0, False)]
    r_fail = evaluate_batch_acceptance(manifests_7_only)
    assert r_fail["accepted"] is False
    assert r_fail["complete_sessions"] == 7
    assert r_fail["total_eligible_m1"] == 1673
    assert r_fail["total_eligible_m5"] == 329
    assert any("ELIGIBLE_M1_BARS" in g for g in r_fail["failed_gates"])
    assert any("ELIGIBLE_M5_BARS" in g for g in r_fail["failed_gates"])

    # Case 2: 7 realistic sessions (230 M1 / 45 M5) + 8th partial session contributing 95 M1 / 16 M5 -> 1,705 M1 / 331 M5 -> PASS
    manifests_with_8th_partial = [_manifest(230, 45, True) for _ in range(7)] + [_manifest(95, 16, False)]
    r_pass = evaluate_batch_acceptance(manifests_with_8th_partial)
    assert r_pass["accepted"] is True
    assert r_pass["complete_sessions"] == 7
    assert r_pass["total_eligible_m1"] == 1705
    assert r_pass["total_eligible_m5"] == 331
    assert r_pass["failed_gates"] == []

    # Case 3: Only 6 completed sessions even if M1/M5 inflated artificially -> MUST FAIL session completion gate
    manifests_6 = [_manifest(290, 60, True) for _ in range(6)] + [_manifest(10, 2, False), _manifest(10, 2, False)]
    r_fail_sess = evaluate_batch_acceptance(manifests_6)
    assert r_fail_sess["accepted"] is False
    assert any("COMPLETE_SESSIONS" in g for g in r_fail_sess["failed_gates"])
