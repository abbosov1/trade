"""
Phase 10.3 Test Suite: Deterministic Research Dataset Construction & Verification.
Tests offline reproducible dataset building, M1/M5 reconstruction, strict Phase 10.2 eligibility,
exclusion auditing, out-of-order/discontinuity guards, atomic publication, and cryptographic integrity.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional
import pytest

import pyarrow.parquet as pq

from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
)
from backend.app.market_data.research.builder import (
    BUILDER_VERSION,
    DatasetVerifier,
    ResearchDatasetBuilder,
    compute_file_sha256,
)
from backend.app.market_data.research.schemas import (
    BarExclusionReason,
    BuildSourceMode,
    DatasetAlreadyExistsError,
    DatasetManifest,
    DuplicateIntervalError,
    IntegrityVerificationError,
    MissingSessionBoundaryError,
    OutOfOrderQuoteError,
    QuoteExclusionReason,
    QuoteSequenceDiscontinuityError,
    RESEARCH_DATASET_ARROW_SCHEMA,
    SecurityBoundaryError,
)


# ---------------------------------------------------------------------------
# Test Helpers & Synthetic Session Fixtures
# ---------------------------------------------------------------------------

def create_synthetic_quote(
    session_id: str,
    sequence: int,
    ts: datetime,
    symbol: str = "XAUUSD",
    bid: float = 3800.00,
    ask: float = 3800.25,
    validation_status: str = "VALID",
    anomalies: Optional[List[str]] = None,
    provenance: str = "LIVE_SOURCE",
    is_execution_eligible: bool = True,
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
        "anomalies": anomalies or [],
        "provenance": provenance,
        "is_execution_eligible": is_execution_eligible,
    }


def generate_dense_quotes(
    session_id: str,
    start_dt: datetime,
    end_dt: datetime,
    interval_seconds: float = 3.0,
    symbol: str = "XAUUSD",
    start_seq: int = 1,
) -> List[Dict[str, Any]]:
    """Generate evenly spaced quotes ensuring no quote silence > 15s."""
    quotes = []
    seq = start_seq
    cur = start_dt + timedelta(seconds=1)
    while cur < end_dt:
        quotes.append(create_synthetic_quote(session_id, seq, cur, symbol=symbol))
        seq += 1
        cur += timedelta(seconds=interval_seconds)
    return quotes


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


# ---------------------------------------------------------------------------
# Test Cases (Covering Requirements 1 to 21 + Smoke Build)
# ---------------------------------------------------------------------------

def test_deterministic_parquet_output(tmp_path: Path):
    """Req 1: Deterministic Parquet output from identical source inputs/configuration."""
    sess_id = "fwd_det_test_01"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 3, 0, tzinfo=timezone.utc)

    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    out_dir_1 = tmp_path / "build1"
    out_dir_2 = tmp_path / "build2"

    builder1 = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=out_dir_1,
    )
    builder2 = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=out_dir_2,
    )

    dest1, man1 = builder1.build_dataset([sess_dir])
    dest2, man2 = builder2.build_dataset([sess_dir])

    # Parquet files must be byte-for-byte identical
    parquet_bytes1 = (dest1 / "dataset.parquet").read_bytes()
    parquet_bytes2 = (dest2 / "dataset.parquet").read_bytes()
    assert parquet_bytes1 == parquet_bytes2
    assert man1.dataset_sha256 == man2.dataset_sha256
    assert man1.dataset_id == man2.dataset_id


def test_m1_reconstruction_and_eligibility(tmp_path: Path):
    """Req 2: M1 reconstruction and eligibility."""
    sess_id = "fwd_m1_test"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 3, 0, tzinfo=timezone.utc)

    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sess_dir])

    assert manifest.eligible_bars_retained == 3
    assert manifest.rejected_bars_count == 0

    table = pq.read_table(dest / "dataset.parquet")
    assert table.num_rows == 3
    pydict = table.to_pydict()
    assert pydict["symbol"] == ["XAUUSD", "XAUUSD", "XAUUSD"]
    assert pydict["timeframe"] == ["M1", "M1", "M1"]
    assert all(pydict["is_research_eligible"])
    assert all(qc == "COMPLETE" for qc in pydict["quality_classification"])


def test_m5_reconstruction_and_eligibility(tmp_path: Path):
    """Req 3: M5 reconstruction and eligibility."""
    sess_id = "fwd_m5_test"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 10, 0, tzinfo=timezone.utc)

    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=5.0)
    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M5",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sess_dir])

    assert manifest.eligible_bars_retained == 2
    assert manifest.rejected_bars_count == 0

    table = pq.read_table(dest / "dataset.parquet")
    assert table.num_rows == 2
    assert all(table.to_pydict()["is_research_eligible"])


def test_legacy_stored_bars_rejected():
    """Req 4: Legacy stored bars cannot be promoted to eligible records."""
    legacy_bar_dict = {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "interval_start": "2026-11-17T11:17:00+00:00",
        "interval_end": "2026-11-17T11:18:00+00:00",
        "bid_open": 3857.208, "bid_high": 3857.685, "bid_low": 3857.141, "bid_close": 3857.204,
        "ask_open": 3857.448, "ask_high": 3857.925, "ask_low": 3857.381, "ask_close": 3857.444,
        "open": 3857.328, "high": 3857.805, "low": 3857.261, "close": 3857.324,
        "tick_count": 40, "tick_volume": 1.0,
        "provenance": "LIVE_SOURCE",
        "is_finalized": True,
    }
    bar = ForwardBar.from_dict(legacy_bar_dict)
    assert bar.is_research_eligible is False
    assert bar.quality_classification == BarQualityClassification.INSUFFICIENT_COVERAGE
    assert bar.completeness_ratio == 0.0
    assert bar.is_partial is True


def test_initial_partial_bars_excluded(tmp_path: Path):
    """Req 5: Initial partial bars are excluded."""
    sess_id = "fwd_initial_partial_test"
    # Feed starts mid-interval at 10:00:30 (30s late into 10:00:00-10:01:00)
    start_dt = datetime(2026, 11, 20, 10, 0, 30, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)

    # Dense quotes every 2s ensures no internal silence gaps
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sess_dir])

    # 1 bar complete [10:01 - 10:02], 1 bar partial [10:00 - 10:01] excluded
    assert manifest.eligible_bars_retained == 1
    assert manifest.rejected_bars_count == 1
    assert manifest.exclusion_summary.get(BarExclusionReason.REJECTED_INITIAL_PARTIAL.value) == 1

    # Verify exclusions file
    exclusions_lines = (dest / "exclusions.jsonl").read_text().strip().split("\n")
    assert len(exclusions_lines) == 1
    exc_obj = json.loads(exclusions_lines[0])
    assert exc_obj["exclusion_reason"] == BarExclusionReason.REJECTED_INITIAL_PARTIAL.value
    assert exc_obj["quality_classification"] == "INITIAL_PARTIAL"


def test_trailing_partial_bars_excluded(tmp_path: Path):
    """Req 6: Trailing partial bars are excluded."""
    sess_id = "fwd_trailing_partial_test"
    # Feed stops mid-interval at 10:02:30
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 30, tzinfo=timezone.utc)

    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sess_dir])

    # 2 complete bars [10:00-10:01, 10:01-10:02], 1 trailing partial [10:02-10:03] excluded
    assert manifest.eligible_bars_retained == 2
    assert manifest.rejected_bars_count == 1
    assert manifest.exclusion_summary.get(BarExclusionReason.REJECTED_TRAILING_PARTIAL.value) == 1


def test_internal_gap_excluded(tmp_path: Path):
    """Req 7: Internal gaps and quote silence are excluded."""
    sess_id = "fwd_silence_test"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 3, 0, tzinfo=timezone.utc)

    # Normal quotes every 2s, except a 25s silence gap in [10:01:10 - 10:01:35]
    quotes = []
    seq = 1
    cur = start_dt + timedelta(seconds=1)
    while cur < end_dt:
        if datetime(2026, 11, 20, 10, 1, 10, tzinfo=timezone.utc) < cur < datetime(2026, 11, 20, 10, 1, 35, tzinfo=timezone.utc):
            pass  # omit quotes during the 25s silence gap
        else:
            quotes.append(create_synthetic_quote(sess_id, seq, cur))
            seq += 1
        cur += timedelta(seconds=2.0)

    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        quote_gap_threshold_seconds=15.0,
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sess_dir])

    # Bar [10:01 - 10:02] has internal silence gap and must be excluded
    assert manifest.eligible_bars_retained == 2
    assert manifest.rejected_bars_count == 1
    assert manifest.exclusion_summary.get(BarExclusionReason.REJECTED_INTERNAL_GAP.value) == 1


def test_invalid_and_quarantined_quotes_handled(tmp_path: Path):
    """Req 8: Invalid and quarantined quotes are handled correctly."""
    sess_id = "fwd_bad_quotes_test"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)

    # Quotes spaced every 2s with some invalid/quarantined quotes modified in-place
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    quotes[5]["validation_status"] = "INVALID"
    quotes[5]["anomalies"] = ["PRICE_SPIKE"]
    quotes[5]["bid"] = 9999.0
    quotes[5]["ask"] = 9999.5
    quotes[5]["is_execution_eligible"] = False

    quotes[10]["validation_status"] = "QUARANTINED"
    quotes[10]["is_execution_eligible"] = False

    sess_dir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sess_dir])

    assert manifest.eligible_bars_retained == 2
    assert manifest.quote_summary["rejected_quotes"] == 2
    assert manifest.exclusion_summary.get(QuoteExclusionReason.REJECTED_INVALID_QUOTE.value) == 1
    assert manifest.exclusion_summary.get(QuoteExclusionReason.REJECTED_QUARANTINED_QUOTE.value) == 1

    # Verify spike price 9999 did not enter Parquet
    table = pq.read_table(dest / "dataset.parquet")
    highs = table.to_pydict()["high"]
    assert all(h < 5000.0 for h in highs)


def test_missing_or_invalid_session_boundaries_fail_closed(tmp_path: Path):
    """Req 9: Missing or invalid session boundaries fail closed."""
    sess_id = "fwd_bad_boundary_test"
    sess_dir = tmp_path / "sessions" / sess_id
    sess_dir.mkdir(parents=True)
    quotes_file = sess_dir / "quotes.jsonl"
    quotes_file.write_text("")

    # collection_end before collection_start
    manifest_dict = {
        "session_id": sess_id,
        "collection_start": "2026-11-20T10:00:00+00:00",
        "collection_end": "2026-11-20T09:00:00+00:00",
        "data_files": [{"filename": "quotes.jsonl", "sha256": compute_file_sha256(quotes_file)}],
    }
    (sess_dir / "manifest.json").write_text(json.dumps(manifest_dict))

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    with pytest.raises(MissingSessionBoundaryError):
        builder.build_dataset([sess_dir])


def test_quote_sequence_discontinuity_and_timestamp_ordering_detected(tmp_path: Path):
    """Req 10: Quote sequence discontinuity and timestamp-order violations are detected."""
    # Subtest 1: Sequence jump
    sess_id1 = "fwd_seq_jump"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes_jump = [
        create_synthetic_quote(sess_id1, 1, start_dt + timedelta(seconds=2)),
        create_synthetic_quote(sess_id1, 3, start_dt + timedelta(seconds=4)),  # Missing sequence 2
    ]
    sess_dir1 = write_synthetic_session(tmp_path / "sessions" / sess_id1, sess_id1, start_dt, end_dt, quotes_jump)
    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    with pytest.raises(QuoteSequenceDiscontinuityError):
        builder.build_dataset([sess_dir1])

    # Subtest 2: Out of order timestamp
    sess_id2 = "fwd_ooo_ts"
    quotes_ooo = [
        create_synthetic_quote(sess_id2, 1, start_dt + timedelta(seconds=30)),
        create_synthetic_quote(sess_id2, 2, start_dt + timedelta(seconds=10)),  # Timestamp regressed
    ]
    sess_dir2 = write_synthetic_session(tmp_path / "sessions" / sess_id2, sess_id2, start_dt, end_dt, quotes_ooo)
    with pytest.raises(OutOfOrderQuoteError):
        builder.build_dataset([sess_dir2])


def test_separate_sessions_resampled_independently(tmp_path: Path):
    """Req 11: Separate sessions are resampled independently."""
    sess_id1 = "fwd_sess_1"
    start1 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end1 = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes1 = generate_dense_quotes(sess_id1, start1, end1, interval_seconds=2.0)
    sdir1 = write_synthetic_session(tmp_path / "sessions" / sess_id1, sess_id1, start1, end1, quotes1)

    sess_id2 = "fwd_sess_2"
    start2 = datetime(2026, 11, 20, 11, 0, 0, tzinfo=timezone.utc)
    end2 = datetime(2026, 11, 20, 11, 2, 0, tzinfo=timezone.utc)
    quotes2 = generate_dense_quotes(sess_id2, start2, end2, interval_seconds=2.0)
    sdir2 = write_synthetic_session(tmp_path / "sessions" / sess_id2, sess_id2, start2, end2, quotes2)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sdir1, sdir2])

    # 2 bars from sess 1 + 2 bars from sess 2 = 4 bars
    assert manifest.eligible_bars_retained == 4
    table = pq.read_table(dest / "dataset.parquet")
    sessions_col = table.to_pydict()["source_session_id"]
    assert sessions_col == [sess_id1, sess_id1, sess_id2, sess_id2]


def test_inter_session_gaps_remain_unfilled(tmp_path: Path):
    """Req 12: Inter-session gaps remain unfilled (no synthetic bars or interpolation)."""
    sess_id1 = "fwd_gap_s1"
    start1 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end1 = datetime(2026, 11, 20, 10, 1, 0, tzinfo=timezone.utc)
    q1 = generate_dense_quotes(sess_id1, start1, end1, interval_seconds=2.0)
    sdir1 = write_synthetic_session(tmp_path / "sessions" / sess_id1, sess_id1, start1, end1, q1)

    sess_id2 = "fwd_gap_s2"
    start2 = datetime(2026, 11, 20, 11, 0, 0, tzinfo=timezone.utc)  # 59-minute gap!
    end2 = datetime(2026, 11, 20, 11, 1, 0, tzinfo=timezone.utc)
    q2 = generate_dense_quotes(sess_id2, start2, end2, interval_seconds=2.0)
    sdir2 = write_synthetic_session(tmp_path / "sessions" / sess_id2, sess_id2, start2, end2, q2)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sdir1, sdir2])

    assert manifest.eligible_bars_retained == 2
    assert len(manifest.gaps_between_sessions) == 1
    assert manifest.gaps_between_sessions[0].gap_seconds == 3540.0  # 59 minutes

    # No candles between 10:01 and 11:00
    table = pq.read_table(dest / "dataset.parquet")
    starts = table.to_pydict()["interval_start"]
    assert len(starts) == 2
    assert starts[0] == start1
    assert starts[1] == start2


def test_duplicate_intervals_across_sessions_fail_clearly(tmp_path: Path):
    """Req 13: Duplicate intervals across sessions fail clearly."""
    sess_id1 = "fwd_dup_s1"
    start1 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end1 = datetime(2026, 11, 20, 10, 3, 0, tzinfo=timezone.utc)
    q1 = generate_dense_quotes(sess_id1, start1, end1, interval_seconds=2.0)
    sdir1 = write_synthetic_session(tmp_path / "sessions" / sess_id1, sess_id1, start1, end1, q1)

    sess_id2 = "fwd_dup_s2"
    # Overlaps [10:02 - 10:03] with sess 1
    start2 = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    end2 = datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)
    q2 = generate_dense_quotes(sess_id2, start2, end2, interval_seconds=2.0)
    sdir2 = write_synthetic_session(tmp_path / "sessions" / sess_id2, sess_id2, start2, end2, q2)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    with pytest.raises(DuplicateIntervalError) as exc_info:
        builder.build_dataset([sdir1, sdir2])
    assert sess_id1 in str(exc_info.value)
    assert sess_id2 in str(exc_info.value)


def test_malformed_and_contradictory_records(tmp_path: Path):
    """Req 14: Malformed and contradictory records are excluded or cause safe build failure."""
    sess_id = "fwd_malformed"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)

    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    # Modify quotes in-place to introduce contradictory crossed and negative quotes
    quotes[2]["bid"] = 3800.5
    quotes[2]["ask"] = 3800.1  # crossed
    quotes[4]["bid"] = -10.0   # negative

    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sdir])

    # 2 invalid quotes excluded
    assert manifest.quote_summary["rejected_quotes"] == 2
    assert manifest.eligible_bars_retained == 2


def test_dataset_checksum_verification_succeeds(tmp_path: Path):
    """Req 15: Dataset checksum verification succeeds for an untouched dataset."""
    sess_id = "fwd_verify_ok"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, manifest = builder.build_dataset([sdir])

    result = DatasetVerifier.verify(dest, strict=True)
    assert result.is_valid is True
    assert result.manifest_verified is True
    assert result.parquet_verified is True
    assert result.exclusions_verified is True
    assert result.schema_verified is True
    assert result.monotonicity_verified is True
    assert result.eligibility_verified is True
    assert result.row_count == 2


def test_dataset_modification_detected(tmp_path: Path):
    """Req 16: Dataset modification is detected."""
    sess_id = "fwd_tamper_parquet"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, _ = builder.build_dataset([sdir])

    # Make writable to simulate tampering
    parquet_file = dest / "dataset.parquet"
    os.chmod(dest, 0o755)
    os.chmod(parquet_file, 0o644)
    with open(parquet_file, "ab") as f:
        f.write(b"\x00")  # Corrupt 1 byte at the end

    with pytest.raises(IntegrityVerificationError) as exc_info:
        DatasetVerifier.verify(dest, strict=True)
    assert "PARQUET CHECKSUM MISMATCH" in str(exc_info.value)


def test_manifest_modification_detected(tmp_path: Path):
    """Req 17: Manifest modification is detected through manifest.sha256."""
    sess_id = "fwd_tamper_manifest"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, _ = builder.build_dataset([sdir])

    manifest_file = dest / "manifest.json"
    os.chmod(dest, 0o755)
    os.chmod(manifest_file, 0o644)
    m_data = json.loads(manifest_file.read_text())
    m_data["symbol"] = "TAMPERED_SYMBOL"
    manifest_file.write_text(json.dumps(m_data, indent=2))

    with pytest.raises(IntegrityVerificationError) as exc_info:
        DatasetVerifier.verify(dest, strict=True)
    assert "MANIFEST CHECKSUM MISMATCH" in str(exc_info.value)


def test_exclusions_modification_detected(tmp_path: Path):
    """Req 18: Exclusions modification is detected."""
    sess_id = "fwd_tamper_exc"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, _ = builder.build_dataset([sdir])

    exc_file = dest / "exclusions.jsonl"
    os.chmod(dest, 0o755)
    os.chmod(exc_file, 0o644)
    with open(exc_file, "a") as f:
        f.write('{"tampered": true}\n')

    with pytest.raises(IntegrityVerificationError) as exc_info:
        DatasetVerifier.verify(dest, strict=True)
    assert "EXCLUSIONS CHECKSUM MISMATCH" in str(exc_info.value)


def test_interrupted_publication_leaves_no_partial_final_dataset(tmp_path: Path, monkeypatch):
    """Req 19: Interrupted publication leaves no partial final dataset."""
    sess_id = "fwd_interrupt_test"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    out_base = tmp_path / "out"
    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=out_base,
    )

    # Monkeypatch os.replace to simulate mid-publication system failure
    def failing_replace(src, dst):
        raise IOError("Simulated disk I/O failure before atomic rename")

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(IOError):
        builder.build_dataset([sdir])

    # No published directory should exist
    published_dirs = [p for p in out_base.iterdir() if not p.name.startswith(".tmp_")] if out_base.exists() else []
    assert len(published_dirs) == 0

    # No leftover staging directory should exist
    tmp_dirs = [p for p in out_base.iterdir() if p.name.startswith(".tmp_")] if out_base.exists() else []
    assert len(tmp_dirs) == 0


def test_existing_dataset_cannot_be_overwritten(tmp_path: Path):
    """Req 20: An existing dataset ID cannot be overwritten."""
    sess_id = "fwd_overwrite_test"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    dest, _ = builder.build_dataset([sdir])
    assert dest.exists()

    # Attempting to build again with identical parameters to the same base directory must fail
    with pytest.raises(DatasetAlreadyExistsError):
        builder.build_dataset([sdir])


def test_source_session_files_remain_unchanged(tmp_path: Path):
    """Req 21: Source session files remain strictly unchanged before and after building."""
    sess_id = "fwd_immutable_source"
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    quotes = generate_dense_quotes(sess_id, start_dt, end_dt, interval_seconds=2.0)
    sdir = write_synthetic_session(tmp_path / "sessions" / sess_id, sess_id, start_dt, end_dt, quotes)

    quotes_hash_before = compute_file_sha256(sdir / "quotes.jsonl")
    manifest_hash_before = compute_file_sha256(sdir / "manifest.json")

    builder = ResearchDatasetBuilder(
        permitted_source_roots=[tmp_path / "sessions"],
        output_base_dir=tmp_path / "out",
    )
    builder.build_dataset([sdir])

    quotes_hash_after = compute_file_sha256(sdir / "quotes.jsonl")
    manifest_hash_after = compute_file_sha256(sdir / "manifest.json")

    assert quotes_hash_before == quotes_hash_after
    assert manifest_hash_before == manifest_hash_after


def test_security_boundary_blocks_forbidden_paths():
    """Req: Safety boundary strictly prevents access to forbidden paths."""
    forbidden_holdout = Path("data/holdout")
    builder = ResearchDatasetBuilder()
    with pytest.raises(SecurityBoundaryError):
        builder._validate_session_path(forbidden_holdout)

    forbidden_parquet = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")
    with pytest.raises(SecurityBoundaryError):
        builder._validate_session_path(forbidden_parquet)


# ---------------------------------------------------------------------------
# Technical Smoke Build Using All 6 Permitted Forward Sessions
# ---------------------------------------------------------------------------

def test_six_sessions_technical_smoke_build(tmp_path: Path):
    """
    Read-only technical smoke build using the 6 permitted forward sessions.
    Builds both M1 and M5 to temporary directories without modifying source sessions.
    Verifies that DatasetVerifier passes on both artifacts.
    """
    source_root = Path("data/forward_market/exness/XAUUSD/sessions").resolve()
    assert source_root.exists()

    historical_six_session_names = [
        "fwd_exness_xauusd_20261117_104419_f96f40",
        "fwd_exness_xauusd_20261117_111720_d9ff16",
        "fwd_exness_xauusd_20261117_124051_871b3d",
        "fwd_exness_xauusd_20261117_131922_a2d46f",
        "fwd_exness_xauusd_20261119_142618_444979",
        "fwd_exness_xauusd_20261119_142733_7d88fb",
    ]
    session_dirs = [source_root / s for s in historical_six_session_names]
    for sdir in session_dirs:
        assert sdir.exists() and sdir.is_dir(), f"Historical session directory missing: {sdir}"
    assert len(session_dirs) == 6

    # Record hashes of all source files before smoke build
    source_hashes_before = {}
    for sdir in session_dirs:
        for f in sdir.iterdir():
            if f.is_file():
                source_hashes_before[str(f)] = compute_file_sha256(f)

    # 1. Smoke Build M1 Dataset
    m1_out_base = tmp_path / "smoke_m1"
    builder_m1 = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        output_base_dir=m1_out_base,
    )
    dest_m1, manifest_m1 = builder_m1.build_dataset(session_dirs)

    # Verify M1 counts
    # Total evaluated: 69 bars
    # 58 eligible bars retained, 11 rejected (4 initial partial, 5 trailing partial, 2 internal gap)
    assert manifest_m1.eligible_bars_retained == 58
    assert manifest_m1.rejected_bars_count == 11
    assert manifest_m1.total_bars_evaluated == 69
    assert manifest_m1.quality_summary["COMPLETE"] == 58
    assert manifest_m1.quality_summary["INITIAL_PARTIAL"] == 4
    assert manifest_m1.quality_summary["TRAILING_PARTIAL"] == 5
    assert manifest_m1.quality_summary["INTERNAL_GAP"] == 2

    # Verify M1 dataset with DatasetVerifier
    ver_m1 = DatasetVerifier.verify(dest_m1, strict=True)
    assert ver_m1.is_valid is True
    assert ver_m1.row_count == 58

    # 2. Smoke Build M5 Dataset
    m5_out_base = tmp_path / "smoke_m5"
    builder_m5 = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M5",
        output_base_dir=m5_out_base,
    )
    dest_m5, manifest_m5 = builder_m5.build_dataset(session_dirs)

    # Verify M5 counts
    # Total evaluated: 19 bars
    # 8 eligible bars retained, 11 rejected (4 initial partial, 5 trailing partial, 2 internal gap)
    assert manifest_m5.eligible_bars_retained == 8
    assert manifest_m5.rejected_bars_count == 11
    assert manifest_m5.total_bars_evaluated == 19
    assert manifest_m5.quality_summary["COMPLETE"] == 8
    assert manifest_m5.quality_summary["INITIAL_PARTIAL"] == 4
    assert manifest_m5.quality_summary["TRAILING_PARTIAL"] == 5
    assert manifest_m5.quality_summary["INTERNAL_GAP"] == 2

    # Verify M5 dataset with DatasetVerifier
    ver_m5 = DatasetVerifier.verify(dest_m5, strict=True)
    assert ver_m5.is_valid is True
    assert ver_m5.row_count == 8

    # 3. Verify that 100% of source files remained untouched
    for sdir in session_dirs:
        for f in sdir.iterdir():
            if f.is_file():
                assert compute_file_sha256(f) == source_hashes_before[str(f)], f"Source file was mutated: {f}"
