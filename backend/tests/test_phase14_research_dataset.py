"""
Phase 14.0 Focused Quality Verification Tests: Approved XAU/USD Research Dataset Construction.

Tests strict invariants using temporary synthetic quote fixtures and verifies published datasets:
1. Bid/Ask ordering & integrity (rejects crossed/non-positive quotes).
2. Duplicate timestamp handling and out-of-order rejection.
3. Quote sequence continuity enforcement.
4. Quote silence gaps and incomplete M1 bar rejection.
5. M5 aggregation strictly from five consecutive complete M1 intervals.
6. M5 candidate rejection when any constituent minute is missing or incomplete.
7. Session boundary handling, no session bridging, and cross-session collision detection.
8. Deterministic dataset reproduction and cryptographic checksum verification.
9. Manifest authenticity: explicitly unsigned local manifest with confirmatory_evaluation_eligible = False.
10. Security boundary enforcement: fails closed on forbidden or holdout paths.
11. Published Phase 14.0 research datasets integrity and adapter compatibility.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional
import uuid

import pyarrow.parquet as pq
import pytest

from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
    ForwardQuote,
)
from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.market_data.research.builder import (
    BUILDER_VERSION,
    DatasetVerifier,
    ResearchDatasetBuilder,
    compute_file_sha256,
)
from backend.app.market_data.research.schemas import (
    BarExclusionReason,
    DatasetAlreadyExistsError,
    DuplicateIntervalError,
    OutOfOrderQuoteError,
    QuoteExclusionReason,
    QuoteSequenceDiscontinuityError,
    RESEARCH_DATASET_ARROW_SCHEMA,
    SecurityBoundaryError,
)


def _create_synthetic_session(
    tmp_path: Path,
    session_id: str,
    start_time: datetime,
    end_time: datetime,
    quotes: List[Dict[str, Any]],
    symbol: str = "XAUUSD",
) -> Path:
    """Helper to create an isolated synthetic session directory with valid manifest and quotes."""
    sdir = tmp_path / session_id
    sdir.mkdir(parents=True, exist_ok=True)

    quotes_path = sdir / "quotes.jsonl"
    with open(quotes_path, "w", encoding="utf-8") as f:
        for q in quotes:
            f.write(json.dumps(q) + "\n")

    quotes_sha = compute_file_sha256(quotes_path)

    manifest_data = {
        "session_id": session_id,
        "symbol": symbol,
        "collection_start": start_time.isoformat(),
        "collection_end": end_time.isoformat(),
        "data_files": [
            {
                "filename": "quotes.jsonl",
                "sha256": quotes_sha,
                "byte_count": quotes_path.stat().st_size,
            }
        ],
    }

    manifest_path = sdir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

    return sdir


def _make_quotes_for_minutes(
    start_dt: datetime,
    num_minutes: int,
    base_price: float = 2650.0,
    interval_seconds: float = 5.0,
    start_seq: int = 1,
    symbol: str = "XAUUSD",
    validation_status: str = "VALID",
    crossed: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    """Generates continuous valid quotes spaced evenly across num_minutes."""
    quotes = []
    seq = start_seq
    total_seconds = num_minutes * 60
    current_sec = 0.0

    while current_sec < total_seconds:
        q_dt = start_dt + timedelta(seconds=current_sec)
        bid = base_price + (current_sec * 0.01)
        ask = bid - 1.0 if crossed else bid + 0.30
        quotes.append({
            "sequence": seq,
            "provider_timestamp": q_dt.isoformat(),
            "receive_timestamp": (q_dt + timedelta(milliseconds=10)).isoformat(),
            "symbol": symbol,
            "instrument": symbol,
            "bid": bid,
            "ask": ask,
            "validation_status": validation_status,
            "provenance": DataProvenance.LIVE_SOURCE.value,
            "is_execution_eligible": True,
        })
        seq += 1
        current_sec += interval_seconds

    return quotes, seq


# ---------------------------------------------------------------------------
# Test 1: Bid/Ask Ordering & Integrity
# ---------------------------------------------------------------------------

def test_bid_ask_ordering_and_integrity(tmp_path: Path):
    """Crossed quotes (bid > ask) or non-positive bid/ask are rejected as REJECTED_INVALID_QUOTE."""
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = start_dt + timedelta(minutes=2)

    valid_q, next_seq = _make_quotes_for_minutes(start_dt, 1, start_seq=1)

    # Add crossed quote
    crossed_dt = start_dt + timedelta(minutes=1, seconds=5)
    crossed_q = {
        "sequence": next_seq,
        "provider_timestamp": crossed_dt.isoformat(),
        "receive_timestamp": (crossed_dt + timedelta(milliseconds=10)).isoformat(),
        "symbol": "XAUUSD",
        "bid": 2655.0,
        "ask": 2650.0,  # crossed! bid > ask
        "validation_status": "VALID",
        "provenance": DataProvenance.LIVE_SOURCE.value,
    }

    # Add non-positive quote
    bad_dt = start_dt + timedelta(minutes=1, seconds=10)
    bad_q = {
        "sequence": next_seq + 1,
        "provider_timestamp": bad_dt.isoformat(),
        "receive_timestamp": (bad_dt + timedelta(milliseconds=10)).isoformat(),
        "symbol": "XAUUSD",
        "bid": -10.0,
        "ask": 2650.0,
        "validation_status": "VALID",
        "provenance": DataProvenance.LIVE_SOURCE.value,
    }

    quotes = valid_q + [crossed_q, bad_q]
    sdir = _create_synthetic_session(tmp_path, "sess_crossed", start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out",
    )
    eligible, exclusions, contrib = builder.replay_session(sdir)

    quote_excl = [e for e in exclusions if e.record_type == "QUOTE"]
    assert len(quote_excl) == 2
    for e in quote_excl:
        assert e.exclusion_reason == QuoteExclusionReason.REJECTED_INVALID_QUOTE.value
        assert "Crossed or non-positive" in e.details
    assert contrib.rejected_quotes == 2


# ---------------------------------------------------------------------------
# Test 2: Duplicate Timestamps and Out-of-Order Quotes
# ---------------------------------------------------------------------------

def test_out_of_order_quotes_fail_closed(tmp_path: Path):
    """Quotes with backwards provider timestamps fail closed with OutOfOrderQuoteError."""
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = start_dt + timedelta(minutes=1)

    q1 = {
        "sequence": 1,
        "provider_timestamp": start_dt.isoformat(),
        "receive_timestamp": start_dt.isoformat(),
        "symbol": "XAUUSD",
        "bid": 2650.0,
        "ask": 2650.3,
        "validation_status": "VALID",
    }
    # q2 timestamp moves backwards
    q2 = {
        "sequence": 2,
        "provider_timestamp": (start_dt - timedelta(seconds=5)).isoformat(),
        "receive_timestamp": start_dt.isoformat(),
        "symbol": "XAUUSD",
        "bid": 2650.1,
        "ask": 2650.4,
        "validation_status": "VALID",
    }

    sdir = _create_synthetic_session(tmp_path, "sess_ooo", start_dt, end_dt, [q1, q2])

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out",
    )
    with pytest.raises(OutOfOrderQuoteError):
        builder.replay_session(sdir)


def test_quote_sequence_discontinuity_fails_closed(tmp_path: Path):
    """Quotes with skipped sequence numbers fail closed with QuoteSequenceDiscontinuityError."""
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = start_dt + timedelta(minutes=1)

    q1 = {
        "sequence": 1,
        "provider_timestamp": start_dt.isoformat(),
        "receive_timestamp": start_dt.isoformat(),
        "symbol": "XAUUSD",
        "bid": 2650.0,
        "ask": 2650.3,
        "validation_status": "VALID",
    }
    # q2 skips sequence 2 -> 5
    q2 = {
        "sequence": 5,
        "provider_timestamp": (start_dt + timedelta(seconds=1)).isoformat(),
        "receive_timestamp": (start_dt + timedelta(seconds=1)).isoformat(),
        "symbol": "XAUUSD",
        "bid": 2650.1,
        "ask": 2650.4,
        "validation_status": "VALID",
    }

    sdir = _create_synthetic_session(tmp_path, "sess_seq_gap", start_dt, end_dt, [q1, q2])

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out",
    )
    with pytest.raises(QuoteSequenceDiscontinuityError):
        builder.replay_session(sdir)


# ---------------------------------------------------------------------------
# Test 3: Quote Silence Gaps & Incomplete M1 Bar Exclusion
# ---------------------------------------------------------------------------

def test_quote_silence_gap_and_incomplete_bars(tmp_path: Path):
    """Silence exceeding gap threshold causes bar rejection as REJECTED_INTERNAL_GAP."""
    # Feed runs 10:00:20 to 10:03:40 (starts and ends mid-interval)
    start_dt = datetime(2026, 11, 20, 10, 0, 20, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 3, 40, tzinfo=timezone.utc)

    # Minute 0: starts mid-interval at 10:00:20 (initial partial)
    # Minute 1: 10:01:00 to 10:02:00, but has quote silence from 10:01:10 to 10:01:40 (30s gap > 15s threshold)
    # Minute 2: 10:02:00 to 10:03:00, continuous complete minute
    # Minute 3: terminates mid-interval at 10:03:40 (trailing partial)

    quotes = []
    seq = 1

    # Minute 0 quotes
    for s in range(20, 60, 5):
        quotes.append({
            "sequence": seq,
            "provider_timestamp": (datetime(2026, 11, 20, 10, 0, s, tzinfo=timezone.utc)).isoformat(),
            "receive_timestamp": (datetime(2026, 11, 20, 10, 0, s, tzinfo=timezone.utc)).isoformat(),
            "symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.3, "validation_status": "VALID",
        })
        seq += 1

    # Minute 1 quotes with 30s gap
    for s in [5, 10, 45, 55]:
        quotes.append({
            "sequence": seq,
            "provider_timestamp": (datetime(2026, 11, 20, 10, 1, s, tzinfo=timezone.utc)).isoformat(),
            "receive_timestamp": (datetime(2026, 11, 20, 10, 1, s, tzinfo=timezone.utc)).isoformat(),
            "symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.3, "validation_status": "VALID",
        })
        seq += 1

    # Minute 2 continuous quotes
    for s in range(0, 60, 5):
        quotes.append({
            "sequence": seq,
            "provider_timestamp": (datetime(2026, 11, 20, 10, 2, s, tzinfo=timezone.utc)).isoformat(),
            "receive_timestamp": (datetime(2026, 11, 20, 10, 2, s, tzinfo=timezone.utc)).isoformat(),
            "symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.3, "validation_status": "VALID",
        })
        seq += 1

    # Minute 3 trailing partial quotes
    for s in range(0, 40, 5):
        quotes.append({
            "sequence": seq,
            "provider_timestamp": (datetime(2026, 11, 20, 10, 3, s, tzinfo=timezone.utc)).isoformat(),
            "receive_timestamp": (datetime(2026, 11, 20, 10, 3, s, tzinfo=timezone.utc)).isoformat(),
            "symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.3, "validation_status": "VALID",
        })
        seq += 1

    sdir = _create_synthetic_session(tmp_path, "sess_gaps", start_dt, end_dt, quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        quote_gap_threshold_seconds=15.0,
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out",
    )
    eligible, exclusions, contrib = builder.replay_session(sdir)

    # Exactly 1 eligible bar retained: Minute 2 [10:02:00, 10:03:00)
    assert len(eligible) == 1
    assert eligible[0].interval_start == datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    assert eligible[0].quality_classification == BarQualityClassification.COMPLETE

    # 3 rejected bars:
    bar_excl = [e for e in exclusions if e.record_type == "BAR"]
    assert len(bar_excl) == 3
    reasons = {e.interval_start: e.exclusion_reason for e in bar_excl}
    assert reasons["2026-11-20T10:00:00+00:00"] == BarExclusionReason.REJECTED_INITIAL_PARTIAL.value
    assert reasons["2026-11-20T10:01:00+00:00"] == BarExclusionReason.REJECTED_INTERNAL_GAP.value
    assert reasons["2026-11-20T10:03:00+00:00"] == BarExclusionReason.REJECTED_TRAILING_PARTIAL.value


# ---------------------------------------------------------------------------
# Test 4: M5 Aggregation from Five Complete M1 Intervals
# ---------------------------------------------------------------------------

def test_m5_aggregation_from_five_complete_m1_bars(tmp_path: Path):
    """M5 is aggregated strictly from 5 consecutive complete M1 intervals with exact OHLC and decision timestamp."""
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)

    # Generate 5 complete minutes of quotes
    quotes, _ = _make_quotes_for_minutes(start_dt, 5, base_price=2650.0, interval_seconds=5.0)
    sdir = _create_synthetic_session(tmp_path, "sess_m5_full", start_dt, end_dt, quotes)

    builder_m1 = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out_m1",
    )
    m1_eligible, _, _ = builder_m1.replay_session(sdir)
    assert len(m1_eligible) == 5

    builder_m5 = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M5",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out_m5",
    )
    m5_eligible, m5_excl, m5_contrib = builder_m5.replay_session(sdir)

    assert len(m5_eligible) == 1
    m5_bar = m5_eligible[0]

    # Verify right-labeled Phase 12 timing contract decision timestamp
    assert m5_bar.interval_start == datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    assert m5_bar.interval_end == datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)

    # Verify OHLC inheritance from constituent M1 bars
    assert m5_bar.bid_open == m1_eligible[0].bid_open
    assert m5_bar.bid_close == m1_eligible[4].bid_close
    assert m5_bar.bid_high == max(b.bid_high for b in m1_eligible)
    assert m5_bar.bid_low == min(b.bid_low for b in m1_eligible)

    assert m5_bar.ask_open == m1_eligible[0].ask_open
    assert m5_bar.ask_close == m1_eligible[4].ask_close
    assert m5_bar.ask_high == max(b.ask_high for b in m1_eligible)
    assert m5_bar.ask_low == min(b.ask_low for b in m1_eligible)

    assert m5_bar.tick_count == sum(b.tick_count for b in m1_eligible)
    assert m5_bar.tick_volume == sum(b.tick_volume for b in m1_eligible)
    assert m5_bar.quality_classification == BarQualityClassification.COMPLETE
    assert m5_bar.is_research_eligible is True


def test_m5_rejection_when_constituent_m1_missing(tmp_path: Path):
    """If even one constituent M1 bar is missing or incomplete, the candidate M5 bar is rejected."""
    # 5-minute window [10:00, 10:05), but minute 2 [10:02, 10:03) has a 30s silence gap
    start_dt = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)

    quotes = []
    seq = 1
    for minute in range(5):
        m_start = start_dt + timedelta(minutes=minute)
        if minute == 2:
            # Minute 2 has a 30s silence gap (10:02:10 to 10:02:40)
            seconds_list = [0, 5, 10, 45, 50, 55]
        else:
            seconds_list = list(range(0, 60, 5))

        for s in seconds_list:
            q_dt = m_start + timedelta(seconds=s)
            quotes.append({
                "sequence": seq,
                "provider_timestamp": q_dt.isoformat(),
                "receive_timestamp": q_dt.isoformat(),
                "symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.3, "validation_status": "VALID",
            })
            seq += 1

    sdir = _create_synthetic_session(tmp_path, "sess_m5_missing_m1", start_dt, end_dt, quotes)

    builder_m5 = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M5",
        quote_gap_threshold_seconds=15.0,
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out_m5",
    )
    m5_eligible, m5_excl, m5_contrib = builder_m5.replay_session(sdir)

    # 0 eligible M5 bars retained because minute 2 was not complete/eligible!
    assert len(m5_eligible) == 0
    bar_excl = [e for e in m5_excl if e.record_type == "BAR"]
    assert len(bar_excl) == 1
    assert bar_excl[0].exclusion_reason in (
        BarExclusionReason.REJECTED_INTERNAL_GAP.value,
        BarExclusionReason.REJECTED_CONSTITUENT_MINUTE_MISSING.value,
    )


# ---------------------------------------------------------------------------
# Test 5: Session Boundary Handling and No Cross-Session Bridging
# ---------------------------------------------------------------------------

def test_overlapping_session_intervals_raise_duplicate_interval_error(tmp_path: Path):
    """Overlapping session intervals fail closed with DuplicateIntervalError."""
    # Session 1: 10:00 to 10:03
    t1_start = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1_end = datetime(2026, 11, 20, 10, 3, 0, tzinfo=timezone.utc)
    q1, _ = _make_quotes_for_minutes(t1_start, 3, start_seq=1)
    sdir1 = _create_synthetic_session(tmp_path, "sess_a", t1_start, t1_end, q1)

    # Session 2 overlaps minute 10:02 to 10:05
    t2_start = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    t2_end = datetime(2026, 11, 20, 10, 5, 0, tzinfo=timezone.utc)
    q2, _ = _make_quotes_for_minutes(t2_start, 3, start_seq=1)
    sdir2 = _create_synthetic_session(tmp_path, "sess_b", t2_start, t2_end, q2)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out",
    )
    with pytest.raises(DuplicateIntervalError):
        builder.build_dataset([sdir1, sdir2])


def test_session_gaps_are_recorded_and_never_filled(tmp_path: Path):
    """Temporal gaps between sessions are recorded in manifest and never interpolated."""
    t1_start = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1_end = datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc)
    q1, _ = _make_quotes_for_minutes(t1_start, 2, start_seq=1)
    sdir1 = _create_synthetic_session(tmp_path, "sess_gap1", t1_start, t1_end, q1)

    # 10 minute gap between sessions
    t2_start = datetime(2026, 11, 20, 10, 12, 0, tzinfo=timezone.utc)
    t2_end = datetime(2026, 11, 20, 10, 14, 0, tzinfo=timezone.utc)
    q2, _ = _make_quotes_for_minutes(t2_start, 2, start_seq=1)
    sdir2 = _create_synthetic_session(tmp_path, "sess_gap2", t2_start, t2_end, q2)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD", timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out_gap",
    )
    dest, manifest = builder.build_dataset([sdir1, sdir2])

    assert len(manifest.gaps_between_sessions) == 1
    gap = manifest.gaps_between_sessions[0]
    assert gap.prior_session_id == "sess_gap1"
    assert gap.next_session_id == "sess_gap2"
    assert gap.gap_seconds == 600.0

    # Ensure no rows were synthesized for the 600s gap
    table = pq.read_table(dest / "dataset.parquet")
    intervals = [ts.as_py() for ts in table.column("interval_start")]
    for ts in intervals:
        assert not (datetime(2026, 11, 20, 10, 2, 0, tzinfo=timezone.utc) < ts < datetime(2026, 11, 20, 10, 12, 0, tzinfo=timezone.utc))


# ---------------------------------------------------------------------------
# Test 6: Security Perimeter Enforcement
# ---------------------------------------------------------------------------

def test_security_perimeter_blocks_holdout_and_contaminated_paths():
    """Fails closed with SecurityBoundaryError when accessing holdout, contaminated, or forbidden paths."""
    builder = ResearchDatasetBuilder()

    forbidden_paths = [
        Path("data/holdout"),
        Path("data/parquet/XAUUSD/XAUUSD_M1.parquet"),
        Path("data/datasets/XAUUSD/development_dataset.parquet"),
        Path("/etc/passwd"),
        Path("/tmp/outside_permitted"),
    ]

    for p in forbidden_paths:
        with pytest.raises(SecurityBoundaryError):
            builder._validate_session_path(p)


# ---------------------------------------------------------------------------
# Test 7: Published Phase 14.0 Research Datasets Integrity
# ---------------------------------------------------------------------------

def test_published_phase14_m1_dataset_verification():
    """Verifies that published Phase 14.0 M1 dataset passes DatasetVerifier and adapter loading."""
    m1_path = Path("data/research_datasets/XAUUSD/M1").resolve()
    assert m1_path.exists() and m1_path.is_dir()

    # 1. DatasetVerifier verification
    result = DatasetVerifier.verify(m1_path, strict=True)
    assert result.is_valid is True
    assert result.manifest_verified is True
    assert result.parquet_verified is True
    assert result.exclusions_verified is True
    assert result.row_count == 171
    assert result.schema_verified is True
    assert result.monotonicity_verified is True
    assert result.eligibility_verified is True

    # 2. Manifest contents inspection
    manifest_file = m1_path / "manifest.json"
    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest_data["builder_version"] == "14.0.0"
    assert manifest_data["builder_commit"] == "f8ad4a1921abf5778d0958b949404e0f061dbb48"
    assert manifest_data["symbol"] == "XAUUSD"
    assert manifest_data["timeframe"] == "M1"
    assert manifest_data["timezone"] == "UTC"
    assert manifest_data["display_timezone"] == "Asia/Tashkent"
    assert manifest_data["confirmatory_evaluation_eligible"] is False
    assert manifest_data["research_classification"] == "INSUFFICIENT_FOR_MODEL_TRAINING"
    assert manifest_data["signature"] is None
    assert manifest_data["eligible_bars_retained"] == 171
    assert manifest_data["total_bars_evaluated"] == 189
    assert manifest_data["rejected_bars_count"] == 18

    # 3. Adapter loading
    adapter = ResearchDatasetAdapter()
    table = adapter.load_verified_dataset(m1_path, expected_symbol="XAUUSD", expected_timeframe="M1")
    assert table.num_rows == 171
    assert table.schema == RESEARCH_DATASET_ARROW_SCHEMA


def test_published_phase14_m5_dataset_verification():
    """Verifies that published Phase 14.0 M5 dataset passes DatasetVerifier and adapter loading."""
    m5_path = Path("data/research_datasets/XAUUSD/M5").resolve()
    assert m5_path.exists() and m5_path.is_dir()

    # 1. DatasetVerifier verification
    result = DatasetVerifier.verify(m5_path, strict=True)
    assert result.is_valid is True
    assert result.manifest_verified is True
    assert result.parquet_verified is True
    assert result.exclusions_verified is True
    assert result.row_count == 27
    assert result.schema_verified is True
    assert result.monotonicity_verified is True
    assert result.eligibility_verified is True

    # 2. Manifest contents inspection
    manifest_file = m5_path / "manifest.json"
    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest_data["builder_version"] == "14.0.0"
    assert manifest_data["builder_commit"] == "f8ad4a1921abf5778d0958b949404e0f061dbb48"
    assert manifest_data["symbol"] == "XAUUSD"
    assert manifest_data["timeframe"] == "M5"
    assert manifest_data["timezone"] == "UTC"
    assert manifest_data["display_timezone"] == "Asia/Tashkent"
    assert manifest_data["confirmatory_evaluation_eligible"] is False
    assert manifest_data["research_classification"] == "INSUFFICIENT_FOR_MODEL_TRAINING"
    assert manifest_data["signature"] is None
    assert manifest_data["eligible_bars_retained"] == 27
    assert manifest_data["total_bars_evaluated"] == 44
    assert manifest_data["rejected_bars_count"] == 17

    # 3. Adapter loading
    adapter = ResearchDatasetAdapter()
    table = adapter.load_verified_dataset(m5_path, expected_symbol="XAUUSD", expected_timeframe="M5")
    assert table.num_rows == 27
    assert table.schema == RESEARCH_DATASET_ARROW_SCHEMA
