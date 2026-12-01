"""
Phase 9.5: Supervised Forward Market Data Collector.
Collects, validates, resamples, and persists genuine live forward market observations
into isolated, session-partitioned, append-only storage with cryptographic manifests.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import errno
try:
    import fcntl
except ImportError:  # pragma: no cover - non-Unix fallback
    fcntl = None
import hashlib
import json
import logging
import os
from pathlib import Path
import signal
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Set, Union
import uuid

from backend.app.core.config import settings
from backend.app.market_data.forward.base_connector import (
    BaseMarketDataConnector,
    ReadOnlySecurityError,
)
from backend.app.market_data.forward.exness_connector import ExnessWebSocketConnector
from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
    ForwardQuote,
    QuarantineResolutionRecord,
)
from backend.app.market_data.forward.quality_analyzer import (
    DataQualityAnalyzer,
    SessionQualityReport,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.validator import QuoteValidator

logger = logging.getLogger(__name__)

# Mandatory storage isolation prefix
PERMITTED_STORAGE_PREFIX = "data/forward_market"
FORBIDDEN_STORAGE_SUBSTRINGS = ["data/parquet", "data/holdout", "data/raw", "data/datasets", "development_dataset"]


def compute_file_sha256(file_path: Path) -> str:
    """Compute hex SHA-256 digest of a file on disk."""
    if not file_path.is_file():
        return ""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


DEFAULT_QUOTE_GAP_THRESHOLD_SECONDS: float = 15.0
DEFAULT_MAX_QUOTE_SILENCE_SECONDS: float = 300.0
DEFAULT_FSYNC_INTERVAL_TICKS: int = 25
DEFAULT_FSYNC_INTERVAL_SECONDS: float = 5.0
_SENTINEL = object()


class ConcurrentCollectionError(RuntimeError):
    """Raised when a duplicate active collection session or lock contention is detected."""
    pass


def _kernel_sync_fd(fd: int) -> None:
    """Flush OS kernel dirty pages for fd using fdatasync when available, else fsync."""
    if hasattr(os, "fdatasync"):
        os.fdatasync(fd)
    else:
        os.fsync(fd)


class ForwardDataCollector:
    """
    Supervised forward market-data collector.
    Enforces strict storage isolation, append-only quote writing, causal bar resampling,
    session manifest creation, and data quality metric generation.
    """

    COLLECTOR_VERSION = "1.0.0"
    SCHEMA_VERSION = "1.0.0"

    def __init__(
        self,
        symbol: str = "XAUUSD",
        storage_root: str = "data/forward_market/exness/XAUUSD",
        session_id: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        max_ticks: Optional[int] = None,
        connector: Optional[BaseMarketDataConnector] = None,
        validator: Optional[QuoteValidator] = None,
        resampler: Optional[CausalBarResampler] = None,
        account_environment: str = "demo",
        provider: str = "exness",
        quote_gap_threshold_seconds: Any = _SENTINEL,
        max_quote_silence_seconds: Optional[float] = DEFAULT_MAX_QUOTE_SILENCE_SECONDS,
        fsync_interval_ticks: int = DEFAULT_FSYNC_INTERVAL_TICKS,
        fsync_interval_seconds: float = DEFAULT_FSYNC_INTERVAL_SECONDS,
        enable_process_lock: bool = True,
    ):
        """
        Initialize ForwardDataCollector.

        Args:
            symbol: Financial instrument symbol (e.g. 'XAUUSD').
            storage_root: Root directory for session persistence.
            session_id: Optional unique session identifier.
            duration_seconds: Maximum session duration in seconds.
            max_ticks: Maximum ticks to collect before stopping.
            connector: Market data feed connector.
            validator: Point-in-time quote validator.
            resampler: Causal M1/M5 streaming bar resampler.
            account_environment: Account environment ('demo' or 'real').
            provider: Market data provider ('exness').
            quote_gap_threshold_seconds: Threshold in seconds to flag quote silence as an internal gap.
                Defaults to 15.0 seconds. Note: Quote-silence detection detects silence, not confirmed
                network failure. In quiet market conditions or periods of very low liquidity (such as
                market rollover), legitimate quiet intervals may also trigger silence gaps. Callers may
                explicitly override or pass None to disable silence gap detection.
        """
        self.symbol = symbol.upper()
        self.storage_root = Path(storage_root)
        self._validate_storage_isolation(self.storage_root)

        now_utc = datetime.now(timezone.utc)
        self.session_id = session_id or f"fwd_{provider}_{self.symbol.lower()}_{now_utc.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        self.session_dir = self.storage_root / "sessions" / self.session_id

        if self.session_dir.exists():
            raise FileExistsError(f"Session directory '{self.session_dir}' already exists; overwriting is strictly prohibited.")

        self.duration_seconds = duration_seconds
        self.max_ticks = max_ticks
        self.account_environment = account_environment
        self.provider = provider
        self.max_quote_silence_seconds: Optional[float] = (
            float(max_quote_silence_seconds)
            if (max_quote_silence_seconds is not None and float(max_quote_silence_seconds) > 0.0)
            else None
        )
        self.fsync_interval_ticks = max(1, int(fsync_interval_ticks))
        self.fsync_interval_seconds = max(0.1, float(fsync_interval_seconds))
        self.enable_process_lock = bool(enable_process_lock)
        self._lock_path: Path = self.storage_root / f".collector_{self.symbol.lower()}.lock"
        self._lock_fh = None
        self._stale_lock_recovered: bool = False
        self._kernel_sync_count: int = 0
        self._last_kernel_sync_epoch: float = time.monotonic()
        self._silence_intervals: List[Dict[str, Any]] = []
        self._active_silence_start_utc: Optional[datetime] = None
        self._active_silence_trigger: Optional[str] = None
        self._last_quote_utc: Optional[datetime] = None
        self._silence_clock_start_mono: float = time.monotonic()
        self._transport_disconnected: bool = False

        # Validator & Resampler
        self.validator = validator or QuoteValidator()
        if resampler is not None:
            self.resampler = resampler
            if quote_gap_threshold_seconds is not _SENTINEL:
                # Explicit override supplied by caller
                self.quote_gap_threshold_seconds = (
                    float(quote_gap_threshold_seconds)
                    if quote_gap_threshold_seconds is not None
                    else None
                )
                self.resampler._quote_gap_threshold_seconds = self.quote_gap_threshold_seconds
            else:
                # Respect pre-constructed resampler's existing configuration
                self.quote_gap_threshold_seconds = getattr(
                    self.resampler, "_quote_gap_threshold_seconds", None
                )
        else:
            threshold = (
                DEFAULT_QUOTE_GAP_THRESHOLD_SECONDS
                if quote_gap_threshold_seconds is _SENTINEL
                else quote_gap_threshold_seconds
            )
            self.quote_gap_threshold_seconds = (
                float(threshold) if threshold is not None else None
            )
            self.resampler = CausalBarResampler(
                symbol=self.symbol,
                quote_gap_threshold_seconds=self.quote_gap_threshold_seconds,
            )

        # Connector
        if connector is not None:
            self.connector = connector
        else:
            self.connector = ExnessWebSocketConnector(symbol=self.symbol)

        # State tracking
        self._running: bool = False
        self._start_time: Optional[datetime] = None
        self._end_time: Optional[datetime] = None
        self._stop_reason: str = "PENDING"
        self._previous_quote: Optional[ForwardQuote] = None
        self._ticks_collected: int = 0
        self._valid_ticks_count: int = 0
        self._rejected_ticks_count: int = 0
        self._finalized_m1_count: int = 0
        self._finalized_m5_count: int = 0

        # Memory buffer for quality analysis
        self._recorded_quotes: List[Dict[str, Any]] = []
        self._connection_events: List[Dict[str, Any]] = []
        self._stale_events: List[Dict[str, Any]] = []
        self._last_disconnect_time: Optional[datetime] = None

        # Quarantine resolution auditing state
        self._quarantine_resolutions_count: int = 0
        self._last_validator_res_idx: int = 0
        self._persisted_resolution_ids: Set[str] = set()
        self._quarantine_counts_by_type: Dict[str, int] = {
            "CONFIRMED_REGIME_SHIFT": 0,
            "REVERTED_EXCURSION": 0,
            "EXPIRED": 0,
            "CAPACITY_EVICTED": 0,
            "UNRESOLVED_AT_SHUTDOWN": 0,
        }

        # File handles
        self._quotes_file = None
        self._bars_m1_file = None
        self._bars_m5_file = None
        self._quarantine_resolutions_file = None

        self._task: Optional[asyncio.Task] = None

    @classmethod
    def _validate_storage_isolation(cls, path: Path) -> None:
        """Enforces that storage path strictly resides within data/forward_market and avoids protected areas."""
        clean_str = str(path.resolve())
        # Check against forbidden substrings
        for forbidden in FORBIDDEN_STORAGE_SUBSTRINGS:
            if forbidden in clean_str:
                raise PermissionError(
                    f"CRITICAL SECURITY VIOLATION: Storage path '{clean_str}' attempts to access protected dataset location '{forbidden}'."
                )

        # Check permitted marker
        if PERMITTED_STORAGE_PREFIX not in clean_str:
            raise PermissionError(
                f"Storage path '{clean_str}' is outside permitted forward market storage directory '{PERMITTED_STORAGE_PREFIX}'."
            )

    def acquire_process_lock(self) -> None:
        """
        Acquire non-blocking exclusive OS kernel flock on (storage_root/.collector_<symbol>.lock).
        Rejects concurrent collectors immediately with ConcurrentCollectionError without
        deleting active locks; recovers transparently if previous process crashed (kernel releases flock).
        """
        if not self.enable_process_lock or self._lock_fh is not None:
            return

        self.storage_root.mkdir(parents=True, exist_ok=True)
        fh = open(self._lock_path, "a+", encoding="utf-8")
        try:
            if fcntl is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EAGAIN):
                        fh.seek(0)
                        existing = fh.read().strip()
                        fh.close()
                        raise ConcurrentCollectionError(
                            f"CONCURRENT_COLLECTION_BLOCKED: Another active collector holds lock '{self._lock_path}' ({existing or 'locked'})."
                        ) from exc
                    raise

            # Detect stale lock left by ungraceful process termination (kernel released flock on crash)
            fh.seek(0)
            prior_raw = fh.read().strip()
            if prior_raw:
                try:
                    prior_meta = json.loads(prior_raw)
                    if prior_meta.get("status") == "LOCKED":
                        self._stale_lock_recovered = True
                        logger.warning(
                            f"Recovered stale collector lock '{self._lock_path}' left by dead PID={prior_meta.get('pid')} "
                            f"(session={prior_meta.get('session_id')})."
                        )
                except Exception:
                    self._stale_lock_recovered = True

            lock_payload = {
                "status": "LOCKED",
                "pid": os.getpid(),
                "session_id": self.session_id,
                "symbol": self.symbol,
                "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            fh.seek(0)
            fh.truncate(0)
            fh.write(json.dumps(lock_payload) + "\n")
            fh.flush()
            _kernel_sync_fd(fh.fileno())
            self._lock_fh = fh
        except Exception:
            if not fh.closed and self._lock_fh is not fh:
                try:
                    fh.close()
                except Exception:
                    pass
            raise

    def release_process_lock(self) -> None:
        """Safely mark lock released and unlock kernel flock without unlink races."""
        fh = self._lock_fh
        if fh is None:
            return
        self._lock_fh = None
        try:
            if not fh.closed:
                release_payload = {
                    "status": "RELEASED",
                    "pid": os.getpid(),
                    "session_id": self.session_id,
                    "symbol": self.symbol,
                    "released_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                fh.seek(0)
                fh.truncate(0)
                fh.write(json.dumps(release_payload) + "\n")
                fh.flush()
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                fh.close()
        except Exception as e:
            logger.warning(f"Error releasing process lock '{self._lock_path}': {e}")

    def _init_storage(self) -> None:
        """Create session directory and initialize append-only data files."""
        self.session_dir.mkdir(parents=True, exist_ok=False)
        quotes_path = self.session_dir / "quotes.jsonl"
        bars_m1_path = self.session_dir / "bars_m1.jsonl"
        bars_m5_path = self.session_dir / "bars_m5.jsonl"
        qres_path = self.session_dir / "quarantine_resolutions.jsonl"

        self._quotes_file = open(quotes_path, "a", encoding="utf-8")
        self._bars_m1_file = open(bars_m1_path, "a", encoding="utf-8")
        self._bars_m5_file = open(bars_m5_path, "a", encoding="utf-8")
        self._quarantine_resolutions_file = open(qres_path, "a", encoding="utf-8")
        logger.info(f"Initialized forward data storage session in '{self.session_dir}'.")

    def _persist_quarantine_resolution(self, record: QuarantineResolutionRecord) -> None:
        """Persist a quarantine resolution record to append-only JSONL with idempotent de-duplication."""
        if not record or record.resolution_id in self._persisted_resolution_ids:
            return

        self._persisted_resolution_ids.add(record.resolution_id)
        if self._quarantine_resolutions_file and not self._quarantine_resolutions_file.closed:
            rec_dict = record.to_dict()
            self._quarantine_resolutions_file.write(json.dumps(rec_dict) + "\n")
            self._quarantine_resolutions_file.flush()
            try:
                os.fsync(self._quarantine_resolutions_file.fileno())
            except Exception as e:
                logger.warning(f"Error fsyncing quarantine_resolutions: {e}")

            self._quarantine_resolutions_count += 1
            res_type = record.resolution_type.value if hasattr(record.resolution_type, "value") else str(record.resolution_type)
            self._quarantine_counts_by_type[res_type] = self._quarantine_counts_by_type.get(res_type, 0) + 1

    def _flush_storage(self) -> None:
        """Flush userspace buffers and sync OS kernel page cache across all open file handles."""
        for fh in (self._quotes_file, self._bars_m1_file, self._bars_m5_file, self._quarantine_resolutions_file):
            if fh and not fh.closed:
                try:
                    fh.flush()
                    _kernel_sync_fd(fh.fileno())
                except Exception as e:
                    logger.warning(f"Error syncing file handle: {e}")

    def _close_storage(self) -> None:
        """Flush, sync, and close all open file handles."""
        self._flush_storage()
        for fh in (self._quotes_file, self._bars_m1_file, self._bars_m5_file, self._quarantine_resolutions_file):
            if fh and not fh.closed:
                try:
                    fh.close()
                except Exception as e:
                    logger.warning(f"Error closing file handle: {e}")

    @staticmethod
    def _coerce_event_dt(ts_val: Any) -> datetime:
        if isinstance(ts_val, datetime):
            return ts_val if ts_val.tzinfo else ts_val.replace(tzinfo=timezone.utc)
        if isinstance(ts_val, str) and ts_val:
            dt = datetime.fromisoformat(ts_val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    def _open_silence_interval(self, start_utc: datetime, trigger: str) -> None:
        """Start tracking a continuous open-socket quote-silence interval."""
        if self._active_silence_start_utc is None:
            self._active_silence_start_utc = self._coerce_event_dt(start_utc)
            self._active_silence_trigger = trigger

    def _close_silence_interval(
        self,
        end_utc: datetime,
        *,
        ended_by: str,
        register_resampler_gap: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Close the active silence interval and record exact start/end timestamps."""
        if self._active_silence_start_utc is None:
            return None
        start_dt = self._active_silence_start_utc
        end_dt = max(start_dt, self._coerce_event_dt(end_utc))
        dur = round(max(0.0, (end_dt - start_dt).total_seconds()), 3)
        entry = {
            "start_utc": start_dt.isoformat(),
            "end_utc": end_dt.isoformat(),
            "duration_seconds": dur,
            "trigger": self._active_silence_trigger or "QUOTE_SILENCE",
            "ended_by": ended_by,
        }
        self._silence_intervals.append(entry)
        self._active_silence_start_utc = None
        self._active_silence_trigger = None

        gap_thr = self.quote_gap_threshold_seconds if self.quote_gap_threshold_seconds is not None else DEFAULT_QUOTE_GAP_THRESHOLD_SECONDS
        if register_resampler_gap and dur >= gap_thr and hasattr(self.resampler, "register_gap"):
            self.resampler.register_gap(
                start_dt,
                end_dt,
                gap_type="INTERNAL_GAP",
                description=f"Open-socket quote silence ({dur:.1f}s, ended_by={ended_by})",
            )
        return entry

    def _on_connection_event(self, event_name: str, payload: Dict[str, Any]) -> None:
        """Callback handler for explicit WebSocket lifecycle events dispatched by connector."""
        ev_ts = self._coerce_event_dt(payload.get("timestamp"))
        if event_name == "DISCONNECTED":
            self._transport_disconnected = True
            self._close_silence_interval(ev_ts, ended_by="TRANSPORT_DISCONNECTED", register_resampler_gap=False)
            self.record_disconnect(
                timestamp=ev_ts,
                reason=payload.get("disconnect_reason") or payload.get("reason") or "CONNECTOR_DISCONNECTED",
                attempt_number=payload.get("attempt_number"),
                session_id=payload.get("session_id"),
                endpoint=payload.get("endpoint"),
            )
        elif event_name == "RECONNECTED" or (event_name == "CONNECTED" and payload.get("is_reconnect")):
            self._transport_disconnected = False
            self._silence_clock_start_mono = time.monotonic()
            self.record_reconnect(
                timestamp=ev_ts,
                event_label="RECONNECTED" if event_name == "RECONNECTED" else "CONNECTED",
                attempt_number=payload.get("attempt_number"),
                disconnect_reason=payload.get("disconnect_reason"),
                reconnect_delay_seconds=payload.get("reconnect_delay_seconds"),
                session_id=payload.get("session_id"),
                endpoint=payload.get("endpoint"),
            )
        elif event_name in ("CONNECTING", "CONNECTED", "RECONNECTING", "TERMINATED", "APP_RECEIVE_TIMEOUT"):
            if event_name == "APP_RECEIVE_TIMEOUT" and not self._transport_disconnected:
                self._open_silence_interval(
                    self._last_quote_utc or self._start_time or ev_ts,
                    trigger="APP_RECEIVE_TIMEOUT",
                )
            elif event_name == "CONNECTED":
                self._transport_disconnected = False
            rec = {
                "event": event_name,
                "timestamp": ev_ts.isoformat(),
                "attempt_number": payload.get("attempt_number"),
                "disconnect_reason": payload.get("disconnect_reason"),
                "reconnect_delay_seconds": payload.get("reconnect_delay_seconds"),
                "reconnected_at_utc": payload.get("reconnected_at_utc"),
                "session_id": payload.get("session_id"),
                "endpoint": payload.get("endpoint"),
                "is_reconnect": bool(payload.get("is_reconnect", False)),
            }
            if payload.get("note"):
                rec["note"] = payload["note"]
            self._connection_events.append(rec)

    def record_disconnect(
        self,
        timestamp: Optional[datetime] = None,
        reason: str = "WEBSOCKET_DISCONNECT",
        *,
        attempt_number: Optional[int] = None,
        session_id: Optional[str] = None,
        endpoint: Optional[str] = None,
    ) -> None:
        """Record transport/WebSocket disconnect event and notify resampler."""
        ts = self._coerce_event_dt(timestamp) if timestamp is not None else datetime.now(timezone.utc)
        rec: Dict[str, Any] = {
            "event": "DISCONNECTED",
            "reason": reason,
            "disconnect_reason": reason,
            "timestamp": ts.isoformat(),
        }
        if attempt_number is not None:
            rec["attempt_number"] = attempt_number
        if session_id is not None:
            rec["session_id"] = session_id
        if endpoint is not None:
            rec["endpoint"] = endpoint
        self._connection_events.append(rec)
        self._last_disconnect_time = ts
        if hasattr(self.resampler, "register_disconnect"):
            self.resampler.register_disconnect(ts, reason=reason)

    def record_reconnect(
        self,
        timestamp: Optional[datetime] = None,
        *,
        event_label: str = "RECONNECTED",
        attempt_number: Optional[int] = None,
        disconnect_reason: Optional[str] = None,
        reconnect_delay_seconds: Optional[float] = None,
        session_id: Optional[str] = None,
        endpoint: Optional[str] = None,
    ) -> None:
        """Record transport/WebSocket reconnect recovery event and notify resampler."""
        ts = self._coerce_event_dt(timestamp) if timestamp is not None else datetime.now(timezone.utc)
        rec: Dict[str, Any] = {
            "event": event_label,
            "is_reconnect": True,
            "timestamp": ts.isoformat(),
            "reconnected_at_utc": ts.isoformat(),
        }
        if attempt_number is not None:
            rec["attempt_number"] = attempt_number
        if disconnect_reason is not None:
            rec["disconnect_reason"] = disconnect_reason
        if reconnect_delay_seconds is not None:
            rec["reconnect_delay_seconds"] = reconnect_delay_seconds
        if session_id is not None:
            rec["session_id"] = session_id
        if endpoint is not None:
            rec["endpoint"] = endpoint
        self._connection_events.append(rec)
        if getattr(self, "_last_disconnect_time", None) is not None:
            dur = max(0.0, (ts - self._last_disconnect_time).total_seconds())
            self._connection_events.append({
                "event": "DISCONNECT_RESOLVED",
                "duration_seconds": dur,
                "timestamp": ts.isoformat(),
            })
            self._last_disconnect_time = None

        if hasattr(self.resampler, "register_reconnect"):
            self.resampler.register_reconnect(ts)

    def record_gap(
        self,
        start_time: datetime,
        end_time: datetime,
        gap_type: str = "FEED_GAP",
        description: Optional[str] = None,
    ) -> None:
        """Record an explicit internal feed gap interval and notify resampler."""
        self._connection_events.append({
            "event": "FEED_GAP",
            "start": start_time.isoformat(),
            "end": end_time.isoformat(),
            "gap_type": gap_type,
            "description": description,
        })
        if hasattr(self.resampler, "register_gap"):
            self.resampler.register_gap(start_time, end_time, gap_type=gap_type, description=description)

    def _on_quote_received(self, quote: ForwardQuote) -> None:
        """Handler called when a quote is dispatched by the connector."""
        if not self._running:
            return

        recv_time = datetime.now(timezone.utc)
        self._close_silence_interval(recv_time, ended_by="QUOTE_RESUMED", register_resampler_gap=False)
        self._silence_clock_start_mono = time.monotonic()
        self._last_quote_utc = recv_time
        self._ticks_collected += 1

        # Synchronize resampler feed start time on first received tick
        if self._ticks_collected == 1 and hasattr(self.resampler, "feed_start_time"):
            if self.resampler.feed_start_time is None:
                if self._start_time and abs((self._start_time - quote.provider_timestamp).total_seconds()) <= 300:
                    self.resampler.feed_start_time = self._start_time
                else:
                    self.resampler.feed_start_time = quote.provider_timestamp
            elif abs((self.resampler.feed_start_time - quote.provider_timestamp).total_seconds()) > 86400:
                self.resampler.feed_start_time = quote.provider_timestamp

        # 1. Validate quote
        val_result = self.validator.validate_quote(quote)
        is_valid = val_result.is_valid
        if is_valid:
            self._valid_ticks_count += 1
            self._previous_quote = quote
        else:
            self._rejected_ticks_count += 1

        # 1b. Persist any quarantine resolution events emitted by validator
        if hasattr(self.validator, "quarantine_resolutions"):
            for res in self.validator.quarantine_resolutions[self._last_validator_res_idx:]:
                self._persist_quarantine_resolution(res)
            self._last_validator_res_idx = len(self.validator.quarantine_resolutions)
        if getattr(val_result, "quarantine_resolution", None) is not None:
            self._persist_quarantine_resolution(val_result.quarantine_resolution)

        # 2. Resample into causal M1 and M5 bars
        finalized_bars: List[ForwardBar] = []
        if is_valid:
            finalized_bars = self.resampler.ingest_quote(quote)

        # 3. Construct persistent record dictionary
        if is_valid:
            validation_status = "VALID"
        elif getattr(val_result, "is_quarantined", False):
            validation_status = "QUARANTINED"
        else:
            validation_status = "INVALID"
        record: Dict[str, Any] = {
            "session_id": self.session_id,
            "sequence": self._ticks_collected,
            "instrument": self.symbol,
            "provider": self.provider,
            "account_environment": self.account_environment,
            "bid": quote.bid,
            "ask": quote.ask,
            "spread": quote.spread,
            "provider_timestamp": quote.provider_timestamp.isoformat(),
            "receive_timestamp": recv_time.isoformat(),
            "validation_status": validation_status,
            "anomalies": [a.to_dict() for a in val_result.anomalies],
            "provenance": quote.provenance.value,
            "is_execution_eligible": is_valid and quote.execution_eligible,
        }

        # 4. Append to quotes file with immediate userspace flush + bounded periodic fdatasync/fsync
        if self._quotes_file and not self._quotes_file.closed:
            self._quotes_file.write(json.dumps(record) + "\n")
            self._quotes_file.flush()
            now_mono = time.monotonic()
            if (
                self._ticks_collected % self.fsync_interval_ticks == 0
                or (now_mono - self._last_kernel_sync_epoch) >= self.fsync_interval_seconds
            ):
                try:
                    _kernel_sync_fd(self._quotes_file.fileno())
                    self._kernel_sync_count += 1
                    self._last_kernel_sync_epoch = now_mono
                except Exception as e:
                    logger.warning(f"Error syncing quotes.jsonl to kernel storage: {e}")

        # 5. Append finalized bars
        for bar in finalized_bars:
            bar_dict = bar.to_dict()
            bar_dict["session_id"] = self.session_id
            if bar.timeframe == "M1":
                self._finalized_m1_count += 1
                if self._bars_m1_file and not self._bars_m1_file.closed:
                    self._bars_m1_file.write(json.dumps(bar_dict) + "\n")
                    self._bars_m1_file.flush()
            elif bar.timeframe == "M5":
                self._finalized_m5_count += 1
                if self._bars_m5_file and not self._bars_m5_file.closed:
                    self._bars_m5_file.write(json.dumps(bar_dict) + "\n")
                    self._bars_m5_file.flush()

        # 6. Keep in memory for session analysis
        self._recorded_quotes.append(record)

        # Check tick limit
        if self.max_ticks and self._ticks_collected >= self.max_ticks:
            logger.info(f"Collector reached max ticks limit ({self.max_ticks}); initiating shutdown.")
            self._running = False
            self._stop_reason = "MAX_TICKS_REACHED"

    def start(self) -> None:
        """Start collection synchronously on the active event loop."""
        loop = asyncio.get_event_loop()
        self._task = loop.create_task(self.run_async())

    async def run_async(self) -> SessionQualityReport:
        """Run supervised collection loop until completion, duration timeout, or interruption."""
        self.acquire_process_lock()
        try:
            self._init_storage()
        except Exception:
            self.release_process_lock()
            raise

        self._running = True
        self._start_time = datetime.now(timezone.utc)
        self._stop_reason = "RUNNING"

        # Record initial connection event
        self._connection_events.append({
            "event": "STARTING",
            "timestamp": self._start_time.isoformat(),
        })

        # Subscribe to connector quotes and connection events
        self.connector.subscribe(self._on_quote_received)
        if hasattr(self.connector, "subscribe_connection_event"):
            self.connector.subscribe_connection_event(self._on_connection_event)

        # Launch connector if not already running
        if not self.connector.is_connected():
            if hasattr(self.connector, "start_async"):
                await self.connector.start_async()
            else:
                self.connector.start()

        logger.info(f"ForwardDataCollector started for {self.symbol} (Session: {self.session_id}).")

        # Register signal handlers for graceful shutdown on SIGINT and SIGTERM
        loop = asyncio.get_running_loop()
        def _sig_handler(sig_num: int) -> None:
            try:
                sig_name = signal.Signals(sig_num).name
            except Exception:
                sig_name = str(sig_num)
            logger.info(f"ForwardDataCollector received {sig_name}; initiating graceful shutdown.")
            self._stop_reason = f"SIGNAL_{sig_name}"
            self.stop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _sig_handler, sig)
            except (NotImplementedError, RuntimeError, ValueError):
                pass

        try:
            start_mono = time.monotonic()
            self._silence_clock_start_mono = start_mono
            while self._running:
                await asyncio.sleep(0.5)
                now_mono = time.monotonic()

                # Monotonic duration check immune to NTP wall-clock jumps over 4-hour runs
                if self.duration_seconds is not None:
                    elapsed = now_mono - start_mono
                    if elapsed >= self.duration_seconds:
                        logger.info(f"Collector reached duration limit ({self.duration_seconds}s); stopping.")
                        self._stop_reason = "DURATION_REACHED"
                        break

                # Check max ticks
                if self.max_ticks is not None and self._ticks_collected >= self.max_ticks:
                    self._stop_reason = "MAX_TICKS_REACHED"
                    break

                # Quote-silence tracking & clean auto-abort on prolonged silent open feed
                if not self._transport_disconnected:
                    silence_elapsed = now_mono - self._silence_clock_start_mono
                    gap_thr = (
                        self.quote_gap_threshold_seconds
                        if self.quote_gap_threshold_seconds is not None
                        else DEFAULT_QUOTE_GAP_THRESHOLD_SECONDS
                    )
                    if silence_elapsed >= gap_thr and self._active_silence_start_utc is None:
                        self._open_silence_interval(
                            self._last_quote_utc or self._start_time or datetime.now(timezone.utc),
                            trigger="QUOTE_SILENCE_THRESHOLD",
                        )
                    if self.max_quote_silence_seconds is not None and silence_elapsed >= self.max_quote_silence_seconds:
                        logger.warning(
                            f"Continuous quote silence reached {silence_elapsed:.1f}s >= "
                            f"{self.max_quote_silence_seconds:.1f}s without disconnect; aborting cleanly."
                        )
                        self._stop_reason = "MAX_QUOTE_SILENCE_EXCEEDED"
                        break

        except asyncio.CancelledError:
            logger.info("Collector task cancelled.")
            self._stop_reason = "CANCELLED"
        except Exception as e:
            logger.error(f"Error during collection: {e}")
            self._stop_reason = f"ERROR: {type(e).__name__}"
            raise
        finally:
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.remove_signal_handler(sig)
                except (NotImplementedError, RuntimeError, ValueError):
                    pass
            return await self.shutdown_async()

    def _classify_session_completeness(
        self,
        *,
        actual_duration_seconds: float,
        total_disconnected_seconds: float,
    ) -> Dict[str, Any]:
        """Classify bounded completeness explicitly without masking early stops or unresolved anomalies."""
        unresolved_q = int(self._quarantine_counts_by_type.get("UNRESOLVED_AT_SHUTDOWN", 0))
        reasons: List[str] = []
        duration_ratio: Optional[float] = None
        if self.duration_seconds is not None and self.duration_seconds > 0:
            duration_ratio = round(actual_duration_seconds / float(self.duration_seconds), 4)

        if self._valid_ticks_count <= 0:
            reasons.append("NO_VALID_QUOTES_RECORDED")
        if unresolved_q > 0:
            reasons.append(f"UNRESOLVED_QUARANTINES={unresolved_q}")
        if self.duration_seconds is not None:
            if self._stop_reason != "DURATION_REACHED":
                reasons.append(f"EARLY_STOP_REASON={self._stop_reason}")
            if actual_duration_seconds < (0.98 * float(self.duration_seconds)):
                reasons.append(f"UNDER_TARGET_DURATION({actual_duration_seconds:.2f}s<{self.duration_seconds:.2f}s)")
        elif self.max_ticks is not None:
            if self._stop_reason != "MAX_TICKS_REACHED" or self._ticks_collected < self.max_ticks:
                reasons.append(f"INCOMPLETE_TICK_TARGET({self._ticks_collected}<{self.max_ticks})")
        elif self._stop_reason == "MAX_QUOTE_SILENCE_EXCEEDED":
            reasons.append("EARLY_STOP_REASON=MAX_QUOTE_SILENCE_EXCEEDED")
        if total_disconnected_seconds > 300.0:
            reasons.append(f"EXCESSIVE_DISCONNECT_DURATION({total_disconnected_seconds:.1f}s>300s)")

        if self._valid_ticks_count <= 0:
            classification = "INCOMPLETE_NO_OBSERVATIONS"
        elif unresolved_q > 0:
            classification = "INCOMPLETE_UNRESOLVED_QUARANTINE"
        elif self._stop_reason == "MAX_QUOTE_SILENCE_EXCEEDED":
            classification = "INCOMPLETE_QUOTE_SILENCE_ABORT"
        elif self.duration_seconds is not None and (
            self._stop_reason != "DURATION_REACHED" or actual_duration_seconds < (0.98 * float(self.duration_seconds))
        ):
            classification = "INCOMPLETE_EARLY_TERMINATION"
        elif total_disconnected_seconds > 300.0:
            classification = "INCOMPLETE_TRANSPORT_DEGRADED"
        elif self.max_ticks is not None and self.duration_seconds is None and (
            self._stop_reason != "MAX_TICKS_REACHED" or self._ticks_collected < self.max_ticks
        ):
            classification = "INCOMPLETE_EARLY_TERMINATION"
        else:
            classification = "COMPLETE_BOUNDED_SESSION"

        return {
            "classification": classification,
            "is_complete_bounded_session": classification == "COMPLETE_BOUNDED_SESSION",
            "shutdown_reason": self._stop_reason,
            "target_duration_seconds": self.duration_seconds,
            "actual_duration_seconds": round(actual_duration_seconds, 3),
            "duration_ratio": duration_ratio,
            "unresolved_quarantines": unresolved_q,
            "reasons": reasons,
        }

    def stop(self) -> None:
        """Signal collector to stop gracefully."""
        self._running = False
        if self._stop_reason == "RUNNING" or self._stop_reason == "PENDING":
            self._stop_reason = "MANUAL_STOP"

    async def shutdown_async(self) -> SessionQualityReport:
        """Perform graceful collector shutdown, compute file checksums, write manifest and quality report."""
        self._running = False
        self._end_time = datetime.now(timezone.utc)
        if self._stop_reason in ("RUNNING", "PENDING"):
            self._stop_reason = "STOPPED"

        logger.info(f"Stopping forward data collection (reason: {self._stop_reason})...")

        # Disconnect connector
        try:
            if hasattr(self.connector, "stop_async"):
                await self.connector.stop_async()
            else:
                self.connector.stop()
        except Exception as e:
            logger.warning(f"Error stopping connector: {e}")

        # Resolve any active ongoing quarantine excursion before closing storage
        if hasattr(self.validator, "resolve_active_quarantine_on_shutdown"):
            unresolved_res = self.validator.resolve_active_quarantine_on_shutdown()
            if unresolved_res is not None:
                self._persist_quarantine_resolution(unresolved_res)

        if hasattr(self.validator, "quarantine_resolutions"):
            for res in self.validator.quarantine_resolutions[self._last_validator_res_idx:]:
                self._persist_quarantine_resolution(res)
            self._last_validator_res_idx = len(self.validator.quarantine_resolutions)

        # Flush any trailing partial bars currently open in the resampler
        if hasattr(self.resampler, "flush"):
            feed_end = getattr(self.resampler, "feed_end_time", None) or self._end_time
            if feed_end == self._end_time and self._previous_quote and abs((self._end_time - self._previous_quote.provider_timestamp).total_seconds()) > 300:
                feed_end = self._previous_quote.provider_timestamp

            flushed_bars = self.resampler.flush(feed_end_time=feed_end)
            for bar in flushed_bars:
                bar_dict = bar.to_dict()
                bar_dict["session_id"] = self.session_id
                if bar.timeframe == "M1":
                    self._finalized_m1_count += 1
                    if self._bars_m1_file and not self._bars_m1_file.closed:
                        self._bars_m1_file.write(json.dumps(bar_dict) + "\n")
                        self._bars_m1_file.flush()
                elif bar.timeframe == "M5":
                    self._finalized_m5_count += 1
                    if self._bars_m5_file and not self._bars_m5_file.closed:
                        self._bars_m5_file.write(json.dumps(bar_dict) + "\n")
                        self._bars_m5_file.flush()

        # Close all files
        self._close_storage()

        # Close any trailing open-socket silence interval without fabricating quotes
        if self._active_silence_start_utc is not None:
            self._close_silence_interval(
                self._end_time,
                ended_by=self._stop_reason,
                register_resampler_gap=True,
            )

        # Compute file metrics and checksums
        quotes_path = self.session_dir / "quotes.jsonl"
        bars_m1_path = self.session_dir / "bars_m1.jsonl"
        bars_m5_path = self.session_dir / "bars_m5.jsonl"
        qres_path = self.session_dir / "quarantine_resolutions.jsonl"

        data_files_meta: List[Dict[str, Any]] = []
        for path, count, desc in [
            (quotes_path, self._ticks_collected, "Raw normalized forward quotes"),
            (bars_m1_path, self._finalized_m1_count, "Finalized causal M1 bars"),
            (bars_m5_path, self._finalized_m5_count, "Finalized causal M5 bars"),
            (qres_path, self._quarantine_resolutions_count, "Auditable quarantine resolution records"),
        ]:
            if path.exists() and path.stat().st_size > 0:
                data_files_meta.append({
                    "filename": path.name,
                    "description": desc,
                    "record_count": count,
                    "size_bytes": path.stat().st_size,
                    "sha256": compute_file_sha256(path),
                })

        # Run Data Quality Analysis
        report = DataQualityAnalyzer.analyze_session(
            session_id=self.session_id,
            instrument=self.symbol,
            provider=self.provider,
            quotes=self._recorded_quotes,
            connection_events=self._connection_events,
            stale_events=self._stale_events,
            collection_start=self._start_time,
            collection_end=self._end_time,
        )

        # Collect bar quality classifications and gap summary for Phase 10.2
        m1_quality_counts: Dict[str, int] = {k.value: 0 for k in BarQualityClassification}
        m5_quality_counts: Dict[str, int] = {k.value: 0 for k in BarQualityClassification}
        research_eligible_m1 = 0
        research_eligible_m5 = 0

        if hasattr(self.resampler, "get_finalized_bars"):
            for b in self.resampler.get_finalized_bars("M1"):
                qc_str = b.quality_classification.value if hasattr(b.quality_classification, "value") else str(b.quality_classification)
                m1_quality_counts[qc_str] = m1_quality_counts.get(qc_str, 0) + 1
                if b.is_research_eligible:
                    research_eligible_m1 += 1
            for b in self.resampler.get_finalized_bars("M5"):
                qc_str = b.quality_classification.value if hasattr(b.quality_classification, "value") else str(b.quality_classification)
                m5_quality_counts[qc_str] = m5_quality_counts.get(qc_str, 0) + 1
                if b.is_research_eligible:
                    research_eligible_m5 += 1

        gap_list = getattr(self.resampler, "_gap_records", [])
        gap_summary = {
            "total_gaps_detected": len(gap_list),
            "disconnect_gaps": sum(1 for g in gap_list if g.gap_type == "DISCONNECT"),
            "silence_gaps": sum(1 for g in gap_list if g.gap_type in ("INTERNAL_GAP", "QUOTE_SILENCE")),
            "total_gap_duration_seconds": round(sum((g.end_time - g.start_time).total_seconds() for g in gap_list), 3),
        }

        lifecycle_counts: Dict[str, int] = {}
        for cev in self._connection_events:
            ename = str(cev.get("event", "UNKNOWN"))
            lifecycle_counts[ename] = lifecycle_counts.get(ename, 0) + 1

        session_completeness = self._classify_session_completeness(
            actual_duration_seconds=report.duration_seconds,
            total_disconnected_seconds=report.reliability.total_disconnected_seconds,
        )

        # Assemble Session Manifest
        manifest = {
            "session_id": self.session_id,
            "instrument": self.symbol,
            "provider": self.provider,
            "account_environment": self.account_environment,
            "collector_version": self.COLLECTOR_VERSION,
            "schema_version": self.SCHEMA_VERSION,
            "collection_start": self._start_time.isoformat() if self._start_time else None,
            "collection_end": self._end_time.isoformat() if self._end_time else None,
            "target_duration_seconds": self.duration_seconds,
            "actual_duration_seconds": round(report.duration_seconds, 3),
            "shutdown_reason": self._stop_reason,
            "session_completeness": session_completeness,
            "total_records": self._ticks_collected,
            "valid_records": self._valid_ticks_count,
            "rejected_records": self._rejected_ticks_count,
            "finalized_m1_bars": self._finalized_m1_count,
            "finalized_m5_bars": self._finalized_m5_count,
            "quality_classification_summary": {
                "m1_bars": m1_quality_counts,
                "m5_bars": m5_quality_counts,
                "research_eligible_m1_bars": research_eligible_m1,
                "research_eligible_m5_bars": research_eligible_m5,
            },
            "gap_summary": gap_summary,
            "quarantine_resolution_summary": {
                "file_name": "quarantine_resolutions.jsonl",
                "record_count": self._quarantine_resolutions_count,
                "size_bytes": qres_path.stat().st_size if qres_path.exists() else 0,
                "sha256": compute_file_sha256(qres_path) if qres_path.exists() else "",
                "schema_version": self.SCHEMA_VERSION,
                "counts_by_type": dict(self._quarantine_counts_by_type),
            },
            "durability_policy": {
                "quotes_flush_mode": "PER_QUOTE_FLUSH",
                "bars_flush_mode": "PER_BAR_FLUSH",
                "kernel_sync_method": "fdatasync" if hasattr(os, "fdatasync") else "fsync",
                "fsync_interval_ticks": self.fsync_interval_ticks,
                "fsync_interval_seconds": self.fsync_interval_seconds,
                "kernel_sync_count": self._kernel_sync_count,
                "buffering_note": "Userspace io.TextIOWrapper flushed on every quote; periodic OS kernel sync via fdatasync/fsync; final fsync runs before SHA-256.",
            },
            "silence_policy_summary": {
                "max_quote_silence_seconds": self.max_quote_silence_seconds,
                "quote_gap_threshold_seconds": self.quote_gap_threshold_seconds,
                "silence_abort_triggered": self._stop_reason == "MAX_QUOTE_SILENCE_EXCEEDED",
                "silence_interval_count": len(self._silence_intervals),
                "total_silence_interval_seconds": round(
                    sum(float(s.get("duration_seconds", 0.0)) for s in self._silence_intervals), 3
                ),
                "max_silence_interval_seconds": round(
                    max((float(s.get("duration_seconds", 0.0)) for s in self._silence_intervals), default=0.0), 3
                ),
                "silence_intervals": list(self._silence_intervals),
            },
            "process_lock_info": {
                "enabled": self.enable_process_lock,
                "lock_file": str(self._lock_path) if self.enable_process_lock else None,
                "stale_lock_recovered": self._stale_lock_recovered,
            },
            "data_files": data_files_meta,
            "connection_stats": report.reliability.to_dict(),
            "connection_lifecycle_summary": {
                "counts_by_event": lifecycle_counts,
                "events": list(self._connection_events),
            },
            "validation_stats": {
                "total_ticks": self._ticks_collected,
                "valid_ticks": self._valid_ticks_count,
                "rejected_ticks": self._rejected_ticks_count,
                "invalid_quotes": report.quote_quality.invalid_bid_ask_count,
                "crossed_quotes": report.quote_quality.crossed_quote_count,
                "duplicate_quotes": report.quote_quality.duplicate_quote_count,
                "stale_quotes": report.quote_quality.stale_quote_count,
            },
            "data_quality_summary": {
                "spread_median": report.quote_quality.spread_median,
                "spread_mean": report.quote_quality.spread_mean,
                "median_inter_tick_interval_seconds": report.tick_arrival.median_interval_seconds,
                "median_latency_seconds": report.timestamp_quality.median_latency_seconds,
            },
        }

        try:
            # Save manifest.json
            manifest_path = self.session_dir / "manifest.json"
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)
                f.flush()
                _kernel_sync_fd(f.fileno())

            # Save quality_report.json
            quality_json_path = self.session_dir / "quality_report.json"
            with open(quality_json_path, "w", encoding="utf-8") as f:
                json.dump(report.to_dict(), f, indent=2)
                f.flush()
                _kernel_sync_fd(f.fileno())

            # Save quality_report.md
            quality_md_path = self.session_dir / "quality_report.md"
            with open(quality_md_path, "w", encoding="utf-8") as f:
                f.write(report.to_markdown())
                f.flush()
                _kernel_sync_fd(f.fileno())
        finally:
            self.release_process_lock()

        logger.info(
            f"Forward collection session '{self.session_id}' completed cleanly: "
            f"{self._ticks_collected} ticks collected, {self._valid_ticks_count} valid. "
            f"Manifest and quality report saved in '{self.session_dir}'."
        )

        return report
