"""
Phase 9.5: Supervised Forward Market Data Collector.
Collects, validates, resamples, and persists genuine live forward market observations
into isolated, session-partitioned, append-only storage with cryptographic manifests.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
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
_SENTINEL = object()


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
        """Flush and sync all open file handles."""
        for fh in (self._quotes_file, self._bars_m1_file, self._bars_m5_file, self._quarantine_resolutions_file):
            if fh and not fh.closed:
                try:
                    fh.flush()
                    os.fsync(fh.fileno())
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

    def _on_connection_event(self, event_name: str, payload: Dict[str, Any]) -> None:
        """Callback handler for transport connection events dispatched by the connector."""
        if event_name == "DISCONNECTED":
            self.record_disconnect(timestamp=payload.get("timestamp"), reason=payload.get("reason", "CONNECTOR_DISCONNECTED"))
        elif event_name in ("CONNECTED", "RECONNECTED"):
            self.record_reconnect(timestamp=payload.get("timestamp"))

    def record_disconnect(self, timestamp: Optional[datetime] = None, reason: str = "WEBSOCKET_DISCONNECT") -> None:
        """Record transport/WebSocket disconnect event and notify resampler."""
        ts = timestamp or datetime.now(timezone.utc)
        self._connection_events.append({
            "event": "DISCONNECTED",
            "reason": reason,
            "timestamp": ts.isoformat(),
        })
        self._last_disconnect_time = ts
        if hasattr(self.resampler, "register_disconnect"):
            self.resampler.register_disconnect(ts, reason=reason)

    def record_reconnect(self, timestamp: Optional[datetime] = None) -> None:
        """Record transport/WebSocket reconnect event and notify resampler."""
        ts = timestamp or datetime.now(timezone.utc)
        self._connection_events.append({
            "event": "CONNECTED",
            "is_reconnect": True,
            "timestamp": ts.isoformat(),
        })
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

        # 4. Append to quotes file
        if self._quotes_file and not self._quotes_file.closed:
            self._quotes_file.write(json.dumps(record) + "\n")
            if self._ticks_collected % 10 == 0:
                self._quotes_file.flush()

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
        self._init_storage()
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
            start_epoch = time.time()
            while self._running:
                await asyncio.sleep(0.5)

                # Check duration limit
                if self.duration_seconds is not None:
                    elapsed = time.time() - start_epoch
                    if elapsed >= self.duration_seconds:
                        logger.info(f"Collector reached duration limit ({self.duration_seconds}s); stopping.")
                        self._stop_reason = "DURATION_REACHED"
                        break

                # Check max ticks
                if self.max_ticks is not None and self._ticks_collected >= self.max_ticks:
                    self._stop_reason = "MAX_TICKS_REACHED"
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
            "data_files": data_files_meta,
            "connection_stats": report.reliability.to_dict(),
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

        # Save manifest.json
        manifest_path = self.session_dir / "manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        # Save quality_report.json
        quality_json_path = self.session_dir / "quality_report.json"
        with open(quality_json_path, "w", encoding="utf-8") as f:
            json.dump(report.to_dict(), f, indent=2)

        # Save quality_report.md
        quality_md_path = self.session_dir / "quality_report.md"
        with open(quality_md_path, "w", encoding="utf-8") as f:
            f.write(report.to_markdown())

        logger.info(
            f"Forward collection session '{self.session_id}' completed cleanly: "
            f"{self._ticks_collected} ticks collected, {self._valid_ticks_count} valid. "
            f"Manifest and quality report saved in '{self.session_dir}'."
        )

        return report
