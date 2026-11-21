"""
Phase 10.4: Research Dataset Integration & M1QuoteCache Adapter Tests.

Strictly verifies:
1. Verified dataset loading fail-closed behavior via DatasetVerifier and in-memory TOCTOU protection.
2. Rejection of corrupted Parquet bytes, altered manifests, and mismatched hashes.
3. Path traversal and symlink escape rejection enforcing dataset root boundaries.
4. Schema adaptation and validation of symbol, timeframe, and genuine provenance.
5. Strict rejection of ineligible, incomplete, partial, or gap-containing bars.
6. Mapping into M1QuoteCache with microsecond UTC timestamps, mid OHLC, dual Bid/Ask arrays, and spreads.
7. Rejection of duplicate or non-monotonic timestamps without silent re-ordering.
8. Rejection of unhandled internal gaps (60s < diff <= 900s) to protect counterfactual replay.
9. Preservation of supported long session gaps (> 900s) handled by InstitutionalBacktester SESSION_GAP_EXPIRY.
10. Causal quote replay integration with InstitutionalBacktester confirming entry timing and zero lookahead.

Note on Test Fixtures:
All datasets in this suite are synthetic test fixtures generated in isolated tmp_path directories.
They test software correctness only and do not establish market profitability or strategy performance.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.app.market_data.research.adapter import (
    DEFAULT_DATASET_ROOT,
    DatasetAdapterError,
    DatasetPathSecurityError,
    ResearchDatasetAdapter,
    SchemaAdaptationError,
    UnexpectedIntervalGapError,
)
from backend.app.market_data.research.builder import (
    DatasetVerifier,
    ResearchDatasetBuilder,
    compute_file_sha256,
)
from backend.app.market_data.research.schemas import (
    BuildSourceMode,
    DatasetManifest,
    IntegrityVerificationError,
    RESEARCH_DATASET_ARROW_SCHEMA,
    SecurityBoundaryError,
)
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    InstitutionalBacktester,
    M1QuoteCache,
)


# ---------------------------------------------------------------------------
# Test Fixture Helpers
# ---------------------------------------------------------------------------

def create_synthetic_quote(
    session_id: str,
    sequence: int,
    ts: datetime,
    symbol: str = "XAUUSD",
    bid: float = 3800.00,
    ask: float = 3800.25,
    validation_status: str = "VALID",
    provenance: str = "LIVE_SOURCE",
) -> Dict[str, Any]:
    """Generate normalized quote dictionary matching quotes.jsonl schema."""
    return {
        "session_id": session_id,
        "sequence": sequence,
        "instrument": symbol,
        "provider": "exness",
        "account_environment": "demo",
        "bid": bid,
        "ask": ask,
        "spread": round(ask - bid, 5),
        "provider_timestamp": ts.isoformat(),
        "receive_timestamp": (ts + timedelta(milliseconds=150)).isoformat(),
        "validation_status": validation_status,
        "anomalies": [],
        "provenance": provenance,
        "is_execution_eligible": True,
    }


def write_synthetic_session(
    session_dir: Path,
    session_id: str,
    collection_start: datetime,
    collection_end: datetime,
    quotes: List[Dict[str, Any]],
    symbol: str = "XAUUSD",
) -> Path:
    """Create a fully valid synthetic forward session directory on disk."""
    session_dir.mkdir(parents=True, exist_ok=True)
    quotes_path = session_dir / "quotes.jsonl"
    with open(quotes_path, "w", encoding="utf-8") as f:
        for q in quotes:
            f.write(json.dumps(q) + "\n")

    quotes_hash = compute_file_sha256(quotes_path)

    manifest_dict = {
        "session_id": session_id,
        "instrument": symbol,
        "provider": "exness",
        "account_environment": "demo",
        "collector_version": "1.0.0",
        "schema_version": "1.0.0",
        "collection_start": collection_start.isoformat(),
        "collection_end": collection_end.isoformat(),
        "target_duration_seconds": (collection_end - collection_start).total_seconds(),
        "actual_duration_seconds": (collection_end - collection_start).total_seconds(),
        "shutdown_reason": "DURATION_REACHED",
        "total_records": len(quotes),
        "valid_records": sum(1 for q in quotes if q.get("validation_status") == "VALID"),
        "rejected_records": sum(1 for q in quotes if q.get("validation_status") != "VALID"),
        "finalized_m1_bars": 0,
        "finalized_m5_bars": 0,
        "data_files": [
            {
                "filename": "quotes.jsonl",
                "description": "Raw normalized forward quotes",
                "record_count": len(quotes),
                "size_bytes": quotes_path.stat().st_size,
                "sha256": quotes_hash,
            }
        ],
        "connection_stats": {
            "uptime_seconds": (collection_end - collection_start).total_seconds(),
            "disconnect_count": 0,
            "reconnect_count": 0,
            "longest_disconnect_seconds": 0.0,
            "total_disconnected_seconds": 0.0,
            "stale_duration_seconds": 0.0,
        },
    }

    manifest_path = session_dir / "manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_dict, f, indent=2)

    return session_dir


def build_test_dataset(
    sessions_root: Path,
    dataset_root: Path,
    dataset_id: str = "test_ds_m1",
    num_complete_bars: int = 5,
    symbol: str = "XAUUSD",
    timeframe: str = "M1",
    base_time: Optional[datetime] = None,
) -> Path:
    """Helper to build a clean Phase 10.3 research dataset fixture in isolated directory."""
    t0 = base_time or datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t_end = t0 + timedelta(minutes=num_complete_bars)

    # Dense quotes: 1 quote every 3 seconds across num_complete_bars
    quotes = []
    seq = 1
    cur = t0
    while cur <= t_end:
        quotes.append(create_synthetic_quote("test_sess", seq, cur, symbol=symbol, bid=3800.0, ask=3800.30))
        seq += 1
        cur += timedelta(seconds=3)

    session_dir = sessions_root / "test_sess"
    write_synthetic_session(session_dir, "test_sess", t0, t_end, quotes, symbol=symbol)

    builder = ResearchDatasetBuilder(
        symbol=symbol,
        timeframe=timeframe,
        permitted_source_roots=[sessions_root],
    )
    dataset_dir = dataset_root / dataset_id
    pub_dir, manifest = builder.build_dataset(
        session_dirs=[session_dir],
        output_dir=dataset_dir,
    )
    return pub_dir


# ---------------------------------------------------------------------------
# Integration Tests
# ---------------------------------------------------------------------------

def test_successful_verified_dataset_loading(tmp_path: Path):
    """Test 1: Verify successful loading of a cryptographically valid dataset."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=5)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    table = adapter.load_verified_dataset(dataset_dir, expected_symbol="XAUUSD", expected_timeframe="M1")

    assert isinstance(table, pa.Table)
    assert table.num_rows == 5
    assert table.column_names == RESEARCH_DATASET_ARROW_SCHEMA.names
    # Verify values
    pydict = table.to_pydict()
    assert all(qc == "COMPLETE" for qc in pydict["quality_classification"])
    assert all(el is True for el in pydict["is_research_eligible"])
    assert all(p == "LIVE_SOURCE" for p in pydict["provenance"])


def test_rejection_of_modified_parquet_file(tmp_path: Path):
    """Test 2: Modifying Parquet bytes triggers TOCTOU / checksum failure."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=4)

    parquet_file = dataset_dir / "dataset.parquet"
    # Make writable temporarily, modify bytes, restore read-only
    os.chmod(parquet_file, 0o644)
    data = bytearray(parquet_file.read_bytes())
    data[-1] ^= 0xFF  # Flip bits in last byte
    parquet_file.write_bytes(data)
    os.chmod(parquet_file, 0o444)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises(IntegrityVerificationError, match="DATASET PARQUET CHECKSUM MISMATCH|TOCTOU CHECKSUM MISMATCH"):
        adapter.load_verified_dataset(dataset_dir)


def test_rejection_of_modified_manifest_or_checksum(tmp_path: Path):
    """Test 3: Modifying manifest.json triggers sidecar mismatch and failure."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=3)

    manifest_file = dataset_dir / "manifest.json"
    os.chmod(manifest_file, 0o644)
    manifest_data = json.loads(manifest_file.read_text())
    manifest_data["eligible_bars_retained"] = 999  # Tamper with count
    manifest_file.write_text(json.dumps(manifest_data, indent=2))
    os.chmod(manifest_file, 0o444)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises(IntegrityVerificationError, match="MANIFEST CHECKSUM MISMATCH"):
        adapter.load_verified_dataset(dataset_dir)


def test_path_traversal_rejection(tmp_path: Path):
    """Test 4: Reject path traversal escaping configured root."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=2)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)

    # Attempt directory traversal using ..
    traversal_path = dataset_dir / ".." / ".." / "sessions" / "test_sess"
    with pytest.raises(DatasetPathSecurityError, match="escapes allowed dataset root"):
        adapter.load_verified_dataset(traversal_path)

    # Attempt root directory itself
    with pytest.raises(DatasetPathSecurityError, match="cannot be the root directory itself"):
        adapter.load_verified_dataset(dataset_root)


def test_symlink_escape_rejection(tmp_path: Path):
    """Test 5: Symlinks escaping the allowed root fail closed after path resolution."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=2)

    # Outside secret folder
    outside_dir = tmp_path / "outside_secret"
    outside_dir.mkdir()

    symlink_path = dataset_root / "sneaky_symlink"
    os.symlink(outside_dir, symlink_path)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises(DatasetPathSecurityError, match="escapes allowed dataset root"):
        adapter.load_verified_dataset(symlink_path)


def test_rejection_of_incorrect_symbol_or_timeframe(tmp_path: Path):
    """Test 6: Reject dataset if symbol or timeframe does not match expectation."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, symbol="XAUUSD", timeframe="M1")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)

    with pytest.raises(SchemaAdaptationError, match="Symbol mismatch"):
        adapter.load_verified_dataset(dataset_dir, expected_symbol="EURUSD")

    with pytest.raises(SchemaAdaptationError, match="Timeframe mismatch"):
        adapter.load_verified_dataset(dataset_dir, expected_timeframe="M5")


def test_rejection_of_non_genuine_provenance(tmp_path: Path):
    """Test 7: Fail closed if dataset contains non-genuine provenance."""
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = dataset_root / "fake_prov_ds"
    dataset_dir.mkdir(parents=True)

    # Create table with HISTORICAL_SIMULATED provenance
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=1)
    cols = {
        "symbol": ["XAUUSD"],
        "timeframe": ["M1"],
        "interval_start": [t0],
        "interval_end": [t1],
        "first_observation_timestamp": [t0],
        "last_observation_timestamp": [t1],
        "bid_open": [3800.0], "bid_high": [3801.0], "bid_low": [3799.0], "bid_close": [3800.5],
        "ask_open": [3800.3], "ask_high": [3801.3], "ask_low": [3799.3], "ask_close": [3800.8],
        "open": [3800.15], "high": [3801.15], "low": [3799.15], "close": [3800.65],
        "tick_count": [20],
        "tick_volume": [20.0],
        "provenance": ["HISTORICAL_SIMULATED"],  # FORBIDDEN NON-GENUINE
        "source_session_id": ["sess_1"],
        "quality_classification": ["COMPLETE"],
        "is_partial": [False],
        "expected_duration_seconds": [60.0],
        "observed_duration_seconds": [60.0],
        "completeness_ratio": [1.0],
        "is_research_eligible": [True],
        "gap_count": [0],
        "uncovered_gap_seconds": [0.0],
    }
    table = pa.Table.from_pydict(cols, schema=RESEARCH_DATASET_ARROW_SCHEMA)
    pq_path = dataset_dir / "dataset.parquet"
    pq.write_table(table, pq_path)
    exc_path = dataset_dir / "exclusions.jsonl"
    exc_path.write_text("")

    manifest = DatasetManifest(
        dataset_id="fake_prov_ds",
        symbol="XAUUSD",
        timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path),
        exclusions_sha256=compute_file_sha256(exc_path),
        eligible_bars_retained=1,
    )
    man_path = dataset_dir / "manifest.json"
    man_path.write_text(manifest.to_json())
    (dataset_dir / "manifest.sha256").write_text(f"{compute_file_sha256(man_path)}  manifest.json\n")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises((SchemaAdaptationError, IntegrityVerificationError), match="Non-genuine provenance|RESEARCH ELIGIBILITY INVARIANT VIOLATION"):
        adapter.load_verified_dataset(dataset_dir)


def test_rejection_of_ineligible_incomplete_or_partial_records(tmp_path: Path):
    """Test 8: Fail closed if dataset contains ineligible or partial rows."""
    dataset_root = tmp_path / "research_datasets"

    for bad_field, bad_val, err_pattern in [
        ("is_research_eligible", False, "Ineligible bar detected"),
        ("is_partial", True, "Partial bar detected"),
        ("quality_classification", "INITIAL_PARTIAL", "Incomplete bar quality"),
        ("gap_count", 1, "contains internal gaps"),
    ]:
        ds_dir = dataset_root / f"bad_{bad_field}"
        ds_dir.mkdir(parents=True)
        t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
        t1 = t0 + timedelta(minutes=1)
        row = {
            "symbol": ["XAUUSD"], "timeframe": ["M1"],
            "interval_start": [t0], "interval_end": [t1],
            "first_observation_timestamp": [t0], "last_observation_timestamp": [t1],
            "bid_open": [3800.0], "bid_high": [3801.0], "bid_low": [3799.0], "bid_close": [3800.5],
            "ask_open": [3800.3], "ask_high": [3801.3], "ask_low": [3799.3], "ask_close": [3800.8],
            "open": [3800.15], "high": [3801.15], "low": [3799.15], "close": [3800.65],
            "tick_count": [20], "tick_volume": [20.0],
            "provenance": ["LIVE_SOURCE"],
            "source_session_id": ["sess_1"],
            "quality_classification": ["COMPLETE"],
            "is_partial": [False],
            "expected_duration_seconds": [60.0],
            "observed_duration_seconds": [60.0],
            "completeness_ratio": [1.0],
            "is_research_eligible": [True],
            "gap_count": [0],
            "uncovered_gap_seconds": [0.0],
        }
        row[bad_field] = [bad_val]
        if bad_field == "gap_count":
            row["uncovered_gap_seconds"] = [20.0]

        table = pa.Table.from_pydict(row, schema=RESEARCH_DATASET_ARROW_SCHEMA)
        pq_path = ds_dir / "dataset.parquet"
        pq.write_table(table, pq_path)
        exc_path = ds_dir / "exclusions.jsonl"
        exc_path.write_text("")
        manifest = DatasetManifest(
            dataset_id=f"bad_{bad_field}",
            symbol="XAUUSD", timeframe="M1",
            dataset_sha256=compute_file_sha256(pq_path),
            exclusions_sha256=compute_file_sha256(exc_path),
            eligible_bars_retained=1,
        )
        man_path = ds_dir / "manifest.json"
        man_path.write_text(manifest.to_json())
        (ds_dir / "manifest.sha256").write_text(f"{compute_file_sha256(man_path)}  manifest.json\n")

        adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
        with pytest.raises((SchemaAdaptationError, IntegrityVerificationError), match=f"{err_pattern}|RESEARCH ELIGIBILITY INVARIANT VIOLATION"):
            adapter.load_verified_dataset(ds_dir)


def test_utc_timestamp_and_bid_ask_ohlc_mapping(tmp_path: Path):
    """Test 9: Verify accurate mapping into M1QuoteCache arrays and precision."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=4)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(dataset_dir)

    assert isinstance(cache, M1QuoteCache)
    assert cache.total_bars == 4
    assert cache.m1_ts_us.dtype == "datetime64[us]"
    assert cache.m1_open.dtype == np.float64
    assert cache.has_independent_bid_ask is True

    # Price levels
    assert np.all(cache.m1_open > 0.0)
    assert np.all(cache.m1_low <= cache.m1_open)
    assert np.all(cache.m1_open <= cache.m1_high)
    assert np.all(cache.m1_open_bid <= cache.m1_open_ask)
    assert np.all(cache.m1_close_bid <= cache.m1_close_ask)


def test_spread_and_quote_cache_array_construction(tmp_path: Path):
    """Test 10: Verify closing spread calculation and contiguous layout."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=3)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(dataset_dir)

    # Closing spread: ask_close - bid_close
    expected_spread = cache.m1_ask - cache.m1_bid
    np.testing.assert_allclose(cache.m1_spread, expected_spread, rtol=1e-6)
    assert np.all(cache.m1_spread >= 0.0)

    # Check contiguous memory
    assert cache.m1_ts_us.flags["C_CONTIGUOUS"]
    assert cache.m1_open.flags["C_CONTIGUOUS"]
    assert cache.m1_spread.flags["C_CONTIGUOUS"]
    assert cache.m1_open_bid.flags["C_CONTIGUOUS"]


def test_duplicate_and_non_monotonic_timestamp_rejection(tmp_path: Path):
    """Test 11: Duplicate or non-monotonic timestamps fail closed without re-sorting."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = dataset_root / "dup_ts_ds"
    ds_dir.mkdir(parents=True)

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    # Duplicate t0 in interval_start
    cols = {
        "symbol": ["XAUUSD", "XAUUSD"], "timeframe": ["M1", "M1"],
        "interval_start": [t0, t0], "interval_end": [t0 + timedelta(minutes=1), t0 + timedelta(minutes=1)],
        "first_observation_timestamp": [t0, t0], "last_observation_timestamp": [t0 + timedelta(minutes=1), t0 + timedelta(minutes=1)],
        "bid_open": [3800.0, 3800.0], "bid_high": [3801.0, 3801.0], "bid_low": [3799.0, 3799.0], "bid_close": [3800.5, 3800.5],
        "ask_open": [3800.3, 3800.3], "ask_high": [3801.3, 3801.3], "ask_low": [3799.3, 3799.3], "ask_close": [3800.8, 3800.8],
        "open": [3800.15, 3800.15], "high": [3801.15, 3801.15], "low": [3799.15, 3799.15], "close": [3800.65, 3800.65],
        "tick_count": [20, 20], "tick_volume": [20.0, 20.0],
        "provenance": ["LIVE_SOURCE", "LIVE_SOURCE"],
        "source_session_id": ["sess_1", "sess_1"],
        "quality_classification": ["COMPLETE", "COMPLETE"],
        "is_partial": [False, False],
        "expected_duration_seconds": [60.0, 60.0], "observed_duration_seconds": [60.0, 60.0],
        "completeness_ratio": [1.0, 1.0], "is_research_eligible": [True, True],
        "gap_count": [0, 0], "uncovered_gap_seconds": [0.0, 0.0],
    }
    table = pa.Table.from_pydict(cols, schema=RESEARCH_DATASET_ARROW_SCHEMA)
    pq_path = ds_dir / "dataset.parquet"
    pq.write_table(table, pq_path)
    exc_path = ds_dir / "exclusions.jsonl"
    exc_path.write_text("")
    manifest = DatasetManifest(
        dataset_id="dup_ts_ds",
        symbol="XAUUSD", timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path),
        exclusions_sha256=compute_file_sha256(exc_path),
        eligible_bars_retained=2,
    )
    man_path = ds_dir / "manifest.json"
    man_path.write_text(manifest.to_json())
    (ds_dir / "manifest.sha256").write_text(f"{compute_file_sha256(man_path)}  manifest.json\n")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises((SchemaAdaptationError, IntegrityVerificationError), match="Non-monotonic|interval too short|MONOTONICITY VIOLATION"):
        adapter.load_verified_dataset(ds_dir)


def test_unexpected_internal_gap_rejection(tmp_path: Path):
    """Test 12: Unexpected gaps in (60s, 900s] fail closed to protect counterfactual replay."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = dataset_root / "gap_120s_ds"
    ds_dir.mkdir(parents=True)

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=2)  # 120s gap between bar 0 and bar 1!
    cols = {
        "symbol": ["XAUUSD", "XAUUSD"], "timeframe": ["M1", "M1"],
        "interval_start": [t0, t1], "interval_end": [t0 + timedelta(minutes=1), t1 + timedelta(minutes=1)],
        "first_observation_timestamp": [t0, t1], "last_observation_timestamp": [t0 + timedelta(minutes=1), t1 + timedelta(minutes=1)],
        "bid_open": [3800.0, 3800.0], "bid_high": [3801.0, 3801.0], "bid_low": [3799.0, 3799.0], "bid_close": [3800.5, 3800.5],
        "ask_open": [3800.3, 3800.3], "ask_high": [3801.3, 3801.3], "ask_low": [3799.3, 3799.3], "ask_close": [3800.8, 3800.8],
        "open": [3800.15, 3800.15], "high": [3801.15, 3801.15], "low": [3799.15, 3799.15], "close": [3800.65, 3800.65],
        "tick_count": [20, 20], "tick_volume": [20.0, 20.0],
        "provenance": ["LIVE_SOURCE", "LIVE_SOURCE"],
        "source_session_id": ["sess_1", "sess_1"],
        "quality_classification": ["COMPLETE", "COMPLETE"],
        "is_partial": [False, False],
        "expected_duration_seconds": [60.0, 60.0], "observed_duration_seconds": [60.0, 60.0],
        "completeness_ratio": [1.0, 1.0], "is_research_eligible": [True, True],
        "gap_count": [0, 0], "uncovered_gap_seconds": [0.0, 0.0],
    }
    table = pa.Table.from_pydict(cols, schema=RESEARCH_DATASET_ARROW_SCHEMA)
    pq_path = ds_dir / "dataset.parquet"
    pq.write_table(table, pq_path)
    exc_path = ds_dir / "exclusions.jsonl"
    exc_path.write_text("")
    manifest = DatasetManifest(
        dataset_id="gap_120s_ds",
        symbol="XAUUSD", timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path),
        exclusions_sha256=compute_file_sha256(exc_path),
        eligible_bars_retained=2,
    )
    man_path = ds_dir / "manifest.json"
    man_path.write_text(manifest.to_json())
    (ds_dir / "manifest.sha256").write_text(f"{compute_file_sha256(man_path)}  manifest.json\n")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    # The dataset can be loaded as a table, but to_m1_quote_cache MUST fail closed
    with pytest.raises(UnexpectedIntervalGapError, match="UNEXPECTED INTERVAL GAP: Gap of 120s detected"):
        adapter.to_m1_quote_cache(ds_dir)


def test_preservation_of_supported_long_session_gaps(tmp_path: Path):
    """Test 13: Gaps > 900s are preserved for InstitutionalBacktester SESSION_GAP_EXPIRY."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = dataset_root / "long_gap_ds"
    ds_dir.mkdir(parents=True)

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=1)
    t2 = t0 + timedelta(minutes=60)  # 59-minute gap (>900s)!
    t3 = t2 + timedelta(minutes=1)

    cols = {
        "symbol": ["XAUUSD", "XAUUSD", "XAUUSD", "XAUUSD"], "timeframe": ["M1", "M1", "M1", "M1"],
        "interval_start": [t0, t1, t2, t3],
        "interval_end": [t1, t0 + timedelta(minutes=2), t3, t2 + timedelta(minutes=2)],
        "first_observation_timestamp": [t0, t1, t2, t3],
        "last_observation_timestamp": [t1, t0 + timedelta(minutes=2), t3, t2 + timedelta(minutes=2)],
        "bid_open": [3800.0, 3800.0, 3802.0, 3802.0], "bid_high": [3801.0, 3801.0, 3803.0, 3803.0],
        "bid_low": [3799.0, 3799.0, 3801.0, 3801.0], "bid_close": [3800.5, 3800.5, 3802.5, 3802.5],
        "ask_open": [3800.3, 3800.3, 3802.3, 3802.3], "ask_high": [3801.3, 3801.3, 3803.3, 3803.3],
        "ask_low": [3799.3, 3799.3, 3801.3, 3801.3], "ask_close": [3800.8, 3800.8, 3802.8, 3802.8],
        "open": [3800.15, 3800.15, 3802.15, 3802.15], "high": [3801.15, 3801.15, 3803.15, 3803.15],
        "low": [3799.15, 3799.15, 3801.15, 3801.15], "close": [3800.65, 3800.65, 3802.65, 3802.65],
        "tick_count": [20, 20, 20, 20], "tick_volume": [20.0, 20.0, 20.0, 20.0],
        "provenance": ["LIVE_SOURCE"] * 4,
        "source_session_id": ["sess_1", "sess_1", "sess_2", "sess_2"],
        "quality_classification": ["COMPLETE"] * 4,
        "is_partial": [False] * 4,
        "expected_duration_seconds": [60.0] * 4, "observed_duration_seconds": [60.0] * 4,
        "completeness_ratio": [1.0] * 4, "is_research_eligible": [True] * 4,
        "gap_count": [0] * 4, "uncovered_gap_seconds": [0.0] * 4,
    }
    table = pa.Table.from_pydict(cols, schema=RESEARCH_DATASET_ARROW_SCHEMA)
    pq_path = ds_dir / "dataset.parquet"
    pq.write_table(table, pq_path)
    exc_path = ds_dir / "exclusions.jsonl"
    exc_path.write_text("")
    manifest = DatasetManifest(
        dataset_id="long_gap_ds",
        symbol="XAUUSD", timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path),
        exclusions_sha256=compute_file_sha256(exc_path),
        eligible_bars_retained=4,
    )
    man_path = ds_dir / "manifest.json"
    man_path.write_text(manifest.to_json())
    (ds_dir / "manifest.sha256").write_text(f"{compute_file_sha256(man_path)}  manifest.json\n")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    assert cache.total_bars == 4
    # The gap of 59 min (3540s) is preserved in m1_ts_us
    gap_sec = (cache.m1_ts_us[2] - cache.m1_ts_us[1]).astype("timedelta64[s]").astype(int)
    assert gap_sec == 3540


def test_causal_entry_timing_in_counterfactual_backtester(tmp_path: Path):
    """Test 14: Counterfactual trade executes at exactly decision_ts + 1m Ask/Bid."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=10)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(dataset_dir)

    backtester = InstitutionalBacktester()
    config = BacktestConfig(
        confidence_threshold=0.45,
        tp_multiplier=2.0,
        sl_multiplier=1.0,
        vertical_horizon_minutes=5,
    )

    # Decision at bar 0 start: 10:00:00 UTC
    decision_ts = pd.Timestamp(cache.m1_ts_us[0], tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=config,
        m1_cache=cache,
    )

    assert trade is not None
    # Entry timestamp must be exactly decision_ts + 1 minute (10:01:00 UTC)
    expected_entry_ts = str(decision_ts + pd.Timedelta(minutes=1))
    assert trade["entry_timestamp"] == expected_entry_ts
    # Entry price for BUY must be Ask at entry bar open
    idx_entry = np.searchsorted(cache.m1_ts_us, np.datetime64((decision_ts + pd.Timedelta(minutes=1)).tz_convert(None), "us"))
    expected_ask = float(cache.m1_open_ask[idx_entry])
    assert trade["entry_price"] == expected_ask


def test_no_lookahead_leakage(tmp_path: Path):
    """Test 15: Modifying future prices cannot change entry price or barrier calculations."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=8)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache1 = adapter.to_m1_quote_cache(dataset_dir)

    backtester = InstitutionalBacktester()
    config = BacktestConfig(vertical_horizon_minutes=5)
    decision_ts = pd.Timestamp(cache1.m1_ts_us[0], tz="UTC")

    trade1 = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=3.0,
        config=config,
        m1_cache=cache1,
    )

    # Now create cache2 with radically different future prices on bars 5, 6, 7
    cache2_table = adapter.load_verified_dataset(dataset_dir)
    pydict = cache2_table.to_pydict()
    pydict["open"][6] = 5000.0  # Future price surge
    pydict["high"][6] = 5100.0
    pydict["close"][6] = 5050.0
    pydict["bid_open"][6] = 4999.85
    pydict["bid_high"][6] = 5099.85
    pydict["bid_close"][6] = 5049.85
    pydict["ask_open"][6] = 5000.15
    pydict["ask_high"][6] = 5100.15
    pydict["ask_close"][6] = 5050.15
    table2 = pa.Table.from_pydict(pydict, schema=RESEARCH_DATASET_ARROW_SCHEMA)
    ds_dir2 = dataset_root / "ds2_future_surge"
    ds_dir2.mkdir(parents=True, exist_ok=True)
    pq_path2 = ds_dir2 / "dataset.parquet"
    pq.write_table(table2, pq_path2)
    exc_path2 = ds_dir2 / "exclusions.jsonl"
    exc_path2.write_text("", encoding="utf-8")
    man2 = DatasetManifest(
        dataset_id="ds2_future_surge",
        symbol="XAUUSD",
        timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path2),
        exclusions_sha256=compute_file_sha256(exc_path2),
        eligible_bars_retained=len(table2),
    )
    man_path2 = ds_dir2 / "manifest.json"
    man_path2.write_text(man2.to_json(), encoding="utf-8")
    (ds_dir2 / "manifest.sha256").write_text(f"{compute_file_sha256(man_path2)}  manifest.json\n", encoding="utf-8")
    cache2 = adapter.to_m1_quote_cache(ds_dir2)

    trade2 = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=3.0,
        config=config,
        m1_cache=cache2,
    )

    # Entry price and decision point must be 100% IDENTICAL
    assert trade1["entry_price"] == trade2["entry_price"]
    assert trade1["entry_timestamp"] == trade2["entry_timestamp"]


def test_regression_existing_dataset_verification_behavior(tmp_path: Path):
    """Test 16: Verify DatasetVerifier behaves as expected directly."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=3)

    result = DatasetVerifier.verify(dataset_dir, strict=False)
    assert result.is_valid is True
    assert result.parquet_verified is True
    assert result.manifest_verified is True
    assert result.exclusions_verified is True
    assert result.row_count == 3


def test_rejection_of_non_m1_dataset_in_quote_cache(tmp_path: Path):
    """Test 17: Passing an M5 dataset into to_m1_quote_cache fails closed."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    # Build M5 dataset
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=15, timeframe="M5", dataset_id="test_ds_m5")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises((ValueError, SchemaAdaptationError), match="Cannot adapt non-M1 dataset|Timeframe mismatch"):
        adapter.to_m1_quote_cache(dataset_dir)


def test_genuine_forward_session_2_adaptation(tmp_path: Path):
    """Test 18: Build dataset from genuine Session 2 and adapt to M1QuoteCache."""
    genuine_sess_dir = Path("data/forward_market/exness/XAUUSD/sessions/fwd_exness_xauusd_20261117_111720_d9ff16")
    if not genuine_sess_dir.exists():
        pytest.skip("Genuine Session 2 directory not found.")

    dataset_root = tmp_path / "research_datasets"
    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        permitted_source_roots=[Path("data/forward_market/exness/XAUUSD/sessions")],
    )
    dataset_dir = dataset_root / "ds_sess2"
    pub_dir, manifest = builder.build_dataset(
        session_dirs=[genuine_sess_dir],
        output_dir=dataset_dir,
    )

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(pub_dir)
    assert cache.total_bars == 20
    assert cache.has_independent_bid_ask is True
    assert len(cache.m1_ts_us) == 20
    assert np.all(cache.m1_spread > 0.0)


def test_genuine_forward_sessions_all_six_gap_incompatibility(tmp_path: Path):
    """Test 19: Full 6-session dataset contains internal 120s gap in Session 4; fails closed."""
    sessions_root = Path("data/forward_market/exness/XAUUSD/sessions")
    historical_six_session_names = [
        "fwd_exness_xauusd_20261117_104419_f96f40",
        "fwd_exness_xauusd_20261117_111720_d9ff16",
        "fwd_exness_xauusd_20261117_124051_871b3d",
        "fwd_exness_xauusd_20261117_131922_a2d46f",
        "fwd_exness_xauusd_20261119_142618_444979",
        "fwd_exness_xauusd_20261119_142733_7d88fb",
    ]
    session_dirs = [sessions_root / name for name in historical_six_session_names]
    for sdir in session_dirs:
        if not sdir.exists():
            pytest.skip("All 6 genuine sessions not found.")

    dataset_root = tmp_path / "research_datasets"
    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        permitted_source_roots=[sessions_root],
    )
    dataset_dir = dataset_root / "ds_all_six"
    pub_dir, manifest = builder.build_dataset(
        session_dirs=session_dirs,
        output_dir=dataset_dir,
    )

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    # The dataset loads cleanly as a table
    table = adapter.load_verified_dataset(pub_dir)
    assert table.num_rows == 58

    # But adapting all 58 bars into a single M1QuoteCache MUST fail closed due to the 120s gap across 13:30 in Session 4!
    with pytest.raises(UnexpectedIntervalGapError, match="UNEXPECTED INTERVAL GAP: Gap of 120s detected"):
        adapter.to_m1_quote_cache(pub_dir)

