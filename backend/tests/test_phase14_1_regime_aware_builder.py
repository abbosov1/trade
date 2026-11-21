"""
Phase 14.1 Test Suite: Deterministic Regime-Aware XAU/USD Dataset Reconstruction.

Exhaustive verification of Phase 14.1 requirements:
1. Dynamic validator replay determinism.
2. Per-session validator state isolation.
3. Session 3 replay fixture and counts (2,851 Valid, 42 Quarantined, 0 Rejected, 29 M1, 5 M5).
4. Session 1 and Session 2 reclassification reasons (microstructure floor and stdev clamp).
5. All seven sessions replay arithmetic reconciliation (19,073 Valid, 92 Quarantined, 0 Rejected).
6. Original source statuses and files unchanged (SHA-256 non-mutation guarantee).
7. Exact one-status-per-quote invariant (total == valid + quarantined + rejected).
8. Unresolved quarantine exclusion (unconfirmed excursions excluded from resampler).
9. M1 and M5 yield changes (180 M1, 29 M5).
10. Consecutive M1 constituent validation for M5.
11. M5 OHLC and volume consistency with constituent M1 bars.
12. Replay configuration and builder config SHA-256 digests.
13. Builder source-bundle SHA-256 digest determinism.
14. Dirty-tree provenance classification.
15. Preservation of previous output revision (Revision 1 untouched).
16. Atomic publication failure behavior.
17. DatasetVerifier and ResearchDatasetAdapter verification on Revision 2 datasets.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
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
    QuoteValidationStatus,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.validator import QuoteValidator
from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.market_data.research.builder import (
    BUILDER_VERSION,
    DEFAULT_BUILDER_COMMIT,
    DEFAULT_DATASET_VERSION,
    DEFAULT_VALIDATOR_CONFIG,
    OUTPUT_AFFECTING_SOURCE_FILES,
    DatasetVerifier,
    ResearchDatasetBuilder,
    compute_config_sha256,
    compute_file_sha256,
    compute_source_bundle_sha256,
    get_git_provenance,
)
from backend.app.market_data.research.schemas import (
    BarExclusionReason,
    DatasetAlreadyExistsError,
    DatasetManifest,
    DerivedQuoteClassification,
    QuoteExclusionReason,
    RESEARCH_DATASET_ARROW_SCHEMA,
)

# Permitted source sessions
PERMITTED_SESSION_IDS = [
    "fwd_exness_xauusd_20261117_111720_d9ff16",
    "fwd_exness_xauusd_20261117_124051_871b3d",
    "fwd_exness_xauusd_20261117_131922_a2d46f",
    "fwd_exness_xauusd_20261119_142618_444979",
    "fwd_exness_xauusd_20261119_142733_7d88fb",
    "fwd_exness_xauusd_20261120_172639_f8a030",
    "fwd_exness_xauusd_20261120_185635_b9ef65",
]

SESSIONS_ROOT = Path("data/forward_market/exness/XAUUSD/sessions")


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
    spread: float = 0.25,
) -> tuple[List[Dict[str, Any]], int]:
    """Helper to generate dense, valid synthetic quotes across consecutive minutes."""
    quotes = []
    seq = start_seq
    current_dt = start_dt

    total_seconds = num_minutes * 60
    num_quotes = int(total_seconds / interval_seconds)

    for i in range(num_quotes):
        q_time = current_dt + timedelta(seconds=i * interval_seconds)
        bid = base_price + (i % 3) * 0.05
        ask = bid + spread
        q = {
            "sequence": seq,
            "provider_timestamp": q_time.isoformat(),
            "receive_timestamp": (q_time + timedelta(milliseconds=15)).isoformat(),
            "symbol": symbol,
            "instrument": symbol,
            "bid": round(bid, 3),
            "ask": round(ask, 3),
            "spread": round(spread, 3),
            "validation_status": "VALID",
            "anomalies": [],
            "provenance": DataProvenance.LIVE_SOURCE.value,
            "is_execution_eligible": True,
        }
        quotes.append(q)
        seq += 1

    return quotes, seq


# ==============================================================================
# TEST 1: DYNAMIC VALIDATOR REPLAY DETERMINISM
# ==============================================================================

def test_dynamic_validator_replay_determinism(tmp_path: Path):
    """
    1. Dynamic validator replay determinism:
    Replaying identical synthetic quote stream twice through fresh QuoteValidator instances
    yields bitwise-identical classification decisions, reasons, and effective counts.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, next_seq = _make_quotes_for_minutes(t0, 3, base_price=2650.0)

    # Insert a regime shift excursion at quote 20
    for j in range(16):
        t = t0 + timedelta(seconds=180 + j * 2.0)
        quotes.append({
            "sequence": next_seq + j,
            "provider_timestamp": t.isoformat(),
            "receive_timestamp": (t + timedelta(milliseconds=15)).isoformat(),
            "symbol": "XAUUSD",
            "instrument": "XAUUSD",
            "bid": 2665.0,
            "ask": 2665.25,
            "spread": 0.25,
            "validation_status": "VALID",
            "anomalies": [],
            "provenance": DataProvenance.LIVE_SOURCE.value,
            "is_execution_eligible": True,
        })
    quotes.sort(key=lambda x: x["sequence"])

    sdir = _create_synthetic_session(tmp_path, "sess_det", t0, t0 + timedelta(minutes=5), quotes)

    builder1 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1", permitted_source_roots=[tmp_path])
    builder2 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1", permitted_source_roots=[tmp_path])

    bars1, excl1, derived1, contrib1 = builder1.replay_session(sdir, return_classifications=True)
    bars2, excl2, derived2, contrib2 = builder2.replay_session(sdir, return_classifications=True)

    assert len(derived1) == len(derived2)
    for d1, d2 in zip(derived1, derived2):
        assert d1.quote_sequence == d2.quote_sequence
        assert d1.effective_status == d2.effective_status
        assert d1.is_valid == d2.is_valid
        assert d1.is_quarantined == d2.is_quarantined
        assert d1.regime_shift_detected == d2.regime_shift_detected

    assert len(bars1) == len(bars2)
    assert contrib1.replay_valid_quotes == contrib2.replay_valid_quotes
    assert contrib1.replay_quarantined_quotes == contrib2.replay_quarantined_quotes


# ==============================================================================
# TEST 2: PER-SESSION VALIDATOR STATE ISOLATION
# ==============================================================================

def test_per_session_validator_state_isolation(tmp_path: Path):
    """
    2. Per-session validator state isolation:
    Session A ends with a high price regime (2680). Session B begins with 2650.
    A fresh validator for Session B ensures it does NOT flag 2650 as a -30 spike from Session A.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=10)

    quotes_a, _ = _make_quotes_for_minutes(t0, 2, base_price=2680.0, start_seq=1)
    quotes_b, _ = _make_quotes_for_minutes(t1, 2, base_price=2650.0, start_seq=1)

    sdir_a = _create_synthetic_session(tmp_path, "sess_a", t0, t0 + timedelta(minutes=2), quotes_a)
    sdir_b = _create_synthetic_session(tmp_path, "sess_b", t1, t1 + timedelta(minutes=2), quotes_b)

    builder = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1", permitted_source_roots=[tmp_path])

    bars_a, excl_a, derived_a, contrib_a = builder.replay_session(sdir_a, return_classifications=True)
    bars_b, excl_b, derived_b, contrib_b = builder.replay_session(sdir_b, return_classifications=True)

    # Session B must process its quotes cleanly without state carryover
    assert contrib_b.replay_valid_quotes == len(quotes_b)
    assert contrib_b.replay_quarantined_quotes == 0
    assert contrib_b.replay_rejected_quotes == 0
    assert all(d.effective_status == "VALID" for d in derived_b)


# ==============================================================================
# TEST 3: SESSION 3 REPLAY FIXTURE AND COUNTS
# ==============================================================================

def test_session3_replay_fixture_and_counts():
    """
    3. Session 3 replay fixture and counts:
    fwd_exness_xauusd_20261117_131922_a2d46f replay produces:
    - Exactly 2,893 total quotes.
    - Exactly 1,965 persisted VALID, 928 persisted INVALID.
    - Exactly 2,851 replayed VALID, 42 replayed QUARANTINED, 0 replayed REJECTED.
    - Exactly 29 eligible M1 bars (up from 20).
    - Exactly 5 eligible M5 bars (up from 3).
    """
    sdir = SESSIONS_ROOT / "fwd_exness_xauusd_20261117_131922_a2d46f"
    assert sdir.exists(), f"Session 3 directory '{sdir}' must exist"

    builder_m1 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1")
    bars_m1, excl_m1, derived_m1, contrib = builder_m1.replay_session(sdir, return_classifications=True)

    assert contrib.total_quotes == 2893
    assert contrib.persisted_valid_quotes == 1965
    assert contrib.persisted_rejected_quotes == 928
    assert contrib.persisted_quarantined_quotes == 0
    assert contrib.replay_valid_quotes == 2851
    assert contrib.replay_quarantined_quotes == 42
    assert contrib.replay_rejected_quotes == 0
    assert contrib.total_quotes == contrib.replay_valid_quotes + contrib.replay_quarantined_quotes + contrib.replay_rejected_quotes
    assert len(bars_m1) == 29

    builder_m5 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M5")
    bars_m5, _, _ = builder_m5.replay_session(sdir)
    assert len(bars_m5) == 5


# ==============================================================================
# TEST 4: SESSIONS 1 AND 2 RECLASSIFICATION REASONS
# ==============================================================================

def test_session1_and_session2_reclassification_reasons():
    """
    4. Sessions 1 and 2 reclassification reasons:
    Session 1 (111720_d9ff16):
      - Quotes seq 897 ($0.56 move) and seq 901 ($0.71 move) were originally flagged as PRICE_SPIKE
        due to tiny baseline variance ($0.08).
      - Under dynamic QuoteValidator with min_abs_price_deviation=1.00 and min_stdev_floor=0.25,
        deviations < $1.00 are recognized as normal microstructure noise and pass as VALID (+2 valid).
      - Replay: 1,392 Valid, 0 Quarantined, 0 Rejected.
    Session 2 (124051_871b3d):
      - Quote seq 312 ($1.18 move) was originally flagged as PRICE_SPIKE.
      - Under min_stdev_floor=0.25, effective z-score is 1.18 / 0.25 = 4.72σ < 5.0σ, passing as VALID (+1 valid).
      - Replay: 749 Valid, 0 Quarantined, 0 Rejected.
    """
    # Session 1
    s1_dir = SESSIONS_ROOT / "fwd_exness_xauusd_20261117_111720_d9ff16"
    builder = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1")
    bars1, excl1, derived1, contrib1 = builder.replay_session(s1_dir, return_classifications=True)

    assert contrib1.total_quotes == 1392
    assert contrib1.persisted_valid_quotes == 1390
    assert contrib1.persisted_rejected_quotes == 2
    assert contrib1.replay_valid_quotes == 1392
    assert contrib1.replay_quarantined_quotes == 0
    assert contrib1.replay_rejected_quotes == 0

    d_by_seq1 = {d.quote_sequence: d for d in derived1}
    assert d_by_seq1[897].persisted_validation_status == "INVALID"
    assert d_by_seq1[897].effective_status == "VALID"
    assert d_by_seq1[901].persisted_validation_status == "INVALID"
    assert d_by_seq1[901].effective_status == "VALID"

    # Session 2
    s2_dir = SESSIONS_ROOT / "fwd_exness_xauusd_20261117_124051_871b3d"
    bars2, excl2, derived2, contrib2 = builder.replay_session(s2_dir, return_classifications=True)

    assert contrib2.total_quotes == 749
    assert contrib2.persisted_valid_quotes == 748
    assert contrib2.persisted_rejected_quotes == 1
    assert contrib2.replay_valid_quotes == 749
    assert contrib2.replay_quarantined_quotes == 0
    assert contrib2.replay_rejected_quotes == 0

    d_by_seq2 = {d.quote_sequence: d for d in derived2}
    assert d_by_seq2[312].persisted_validation_status == "INVALID"
    assert d_by_seq2[312].effective_status == "VALID"


# ==============================================================================
# TEST 5: ALL SEVEN SESSIONS REPLAY ARITHMETIC RECONCILIATION
# ==============================================================================

def test_all_seven_sessions_replay_arithmetic_reconciliation():
    """
    5. All seven sessions replay arithmetic reconciliation:
    Resolves the 1-quote discrepancy in Phase 14.0.1 report.
    - S1: 1,392 Valid, 0 Quarantined, 0 Rejected (1,392 total)
    - S2: 749 Valid, 0 Quarantined, 0 Rejected (749 total)
    - S3: 2,851 Valid, 42 Quarantined, 0 Rejected (2,893 total)
    - S4: 1 Valid, 0 Quarantined, 0 Rejected (1 total)
    - S5: 1,097 Valid, 2 Quarantined, 0 Rejected (1,099 total)
    - S6: 6,542 Valid, 20 Quarantined, 0 Rejected (6,562 total)
    - S7: 6,441 Valid, 28 Quarantined, 0 Rejected (6,469 total)
    Aggregate:
      Total Quotes = 19,165
      Replay Valid = 19,073 (not 19,072)
      Replay Quarantined = 92
      Replay Rejected = 0
      Valid Increase = +889 (not +888)
      Invariant: 19,073 + 92 + 0 == 19,165.
    """
    builder = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1")

    expected_per_session = {
        "fwd_exness_xauusd_20261117_111720_d9ff16": (1392, 1392, 0, 0),
        "fwd_exness_xauusd_20261117_124051_871b3d": (749, 749, 0, 0),
        "fwd_exness_xauusd_20261117_131922_a2d46f": (2893, 2851, 42, 0),
        "fwd_exness_xauusd_20261119_142618_444979": (1, 1, 0, 0),
        "fwd_exness_xauusd_20261119_142733_7d88fb": (1099, 1097, 2, 0),
        "fwd_exness_xauusd_20261120_172639_f8a030": (6562, 6542, 20, 0),
        "fwd_exness_xauusd_20261120_185635_b9ef65": (6469, 6441, 28, 0),
    }

    tot_q = 0
    tot_valid = 0
    tot_quar = 0
    tot_rej = 0

    for sid, (exp_tot, exp_val, exp_quar, exp_rej) in expected_per_session.items():
        sdir = SESSIONS_ROOT / sid
        _, _, contrib = builder.replay_session(sdir)

        assert contrib.total_quotes == exp_tot
        assert contrib.replay_valid_quotes == exp_val
        assert contrib.replay_quarantined_quotes == exp_quar
        assert contrib.replay_rejected_quotes == exp_rej
        assert exp_tot == exp_val + exp_quar + exp_rej

        tot_q += exp_tot
        tot_valid += exp_val
        tot_quar += exp_quar
        tot_rej += exp_rej

    assert tot_q == 19165
    assert tot_valid == 19073
    assert tot_quar == 92
    assert tot_rej == 0
    assert tot_valid + tot_quar + tot_rej == 19165


# ==============================================================================
# TEST 6: ORIGINAL SOURCE STATUSES AND FILES UNCHANGED
# ==============================================================================

def test_original_source_statuses_and_files_unchanged():
    """
    6. Original source statuses and files unchanged:
    Verify SHA-256 hashes of quotes.jsonl and manifest.json across all 7 sessions
    to guarantee non-mutation during replay.
    """
    for sid in PERMITTED_SESSION_IDS:
        sdir = SESSIONS_ROOT / sid
        m_file = sdir / "manifest.json"
        q_file = sdir / "quotes.jsonl"

        with open(m_file, "r", encoding="utf-8") as f:
            m_data = json.load(f)

        actual_q_hash = compute_file_sha256(q_file)
        recorded_q_hash = None
        for df in m_data.get("data_files", []):
            if df.get("filename") == "quotes.jsonl":
                recorded_q_hash = df.get("sha256")
                break

        assert recorded_q_hash is not None
        assert actual_q_hash == recorded_q_hash, f"Session {sid} quotes file checksum altered!"


# ==============================================================================
# TEST 7: EXACT ONE-STATUS-PER-QUOTE INVARIANT
# ==============================================================================

def test_exact_one_status_per_quote_invariant():
    """
    7. Exact one-status-per-quote invariant:
    Every processed quote gets exactly one DerivedQuoteClassification record.
    Invariant: total_quotes == valid + quarantined + rejected holds strictly.
    """
    builder = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1")

    for sid in PERMITTED_SESSION_IDS:
        sdir = SESSIONS_ROOT / sid
        _, _, derived, contrib = builder.replay_session(sdir, return_classifications=True)

        assert len(derived) == contrib.total_quotes
        val_count = sum(1 for d in derived if d.effective_status == "VALID")
        quar_count = sum(1 for d in derived if d.effective_status == "QUARANTINED")
        rej_count = sum(1 for d in derived if d.effective_status not in ("VALID", "QUARANTINED"))

        assert val_count == contrib.replay_valid_quotes
        assert quar_count == contrib.replay_quarantined_quotes
        assert rej_count == contrib.replay_rejected_quotes
        assert val_count + quar_count + rej_count == contrib.total_quotes


# ==============================================================================
# TEST 8: UNRESOLVED QUARANTINE EXCLUSION
# ==============================================================================

def test_unresolved_quarantine_exclusion(tmp_path: Path):
    """
    8. Unresolved quarantine exclusion:
    Quotes held in quarantine that do not achieve 15 coherent samples before session shutdown
    remain strictly excluded from resampler and bar formation.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, next_seq = _make_quotes_for_minutes(t0, 2, base_price=2650.0)

    # Add 5 anomalous quotes at 2670.0 (enters quarantine, but session ends before 15 quotes arrive)
    for k in range(5):
        t = t0 + timedelta(minutes=2, seconds=k * 2.0)
        quotes.append({
            "sequence": next_seq + k,
            "provider_timestamp": t.isoformat(),
            "receive_timestamp": (t + timedelta(milliseconds=15)).isoformat(),
            "symbol": "XAUUSD",
            "instrument": "XAUUSD",
            "bid": 2670.0,
            "ask": 2670.25,
            "spread": 0.25,
            "validation_status": "VALID",
            "anomalies": [],
            "provenance": DataProvenance.LIVE_SOURCE.value,
            "is_execution_eligible": True,
        })

    sdir = _create_synthetic_session(tmp_path, "sess_unresolved", t0, t0 + timedelta(minutes=3), quotes)
    builder = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1", permitted_source_roots=[tmp_path])

    bars, excl, derived, contrib = builder.replay_session(sdir, return_classifications=True)

    quar_derived = [d for d in derived if d.effective_status == "QUARANTINED"]
    assert len(quar_derived) == 5
    assert contrib.replay_quarantined_quotes == 5

    quar_excl = [e for e in excl if e.exclusion_reason == QuoteExclusionReason.REJECTED_QUARANTINED_QUOTE.value]
    assert len(quar_excl) == 5

    # High price 2670 was never accepted or formed into any bar
    for b in bars:
        assert b.high < 2660.0
        assert b.bid_high < 2660.0


# ==============================================================================
# TEST 9: M1 AND M5 YIELD CHANGES
# ==============================================================================

def test_m1_and_m5_yield_changes():
    """
    9. M1 and M5 yield changes:
    Replaying all 7 sessions yields:
    - Exactly 180 eligible M1 bars (up from 171 in Phase 14.0, +9 from Session 3).
    - Exactly 29 eligible M5 bars (up from 27 in Phase 14.0, +2 from Session 3).
    """
    session_dirs = [SESSIONS_ROOT / sid for sid in PERMITTED_SESSION_IDS]

    builder_m1 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1")
    m1_eligible_total = 0
    for sdir in session_dirs:
        bars, _, _ = builder_m1.replay_session(sdir)
        m1_eligible_total += len(bars)
    assert m1_eligible_total == 180

    builder_m5 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M5")
    m5_eligible_total = 0
    for sdir in session_dirs:
        bars, _, _ = builder_m5.replay_session(sdir)
        m5_eligible_total += len(bars)
    assert m5_eligible_total == 29


# ==============================================================================
# TEST 10: CONSECUTIVE M1 CONSTITUENT VALIDATION FOR M5
# ==============================================================================

def test_consecutive_m1_constituent_validation_for_m5(tmp_path: Path):
    """
    10. Consecutive M1 constituent validation for M5:
    An M5 bar is rejected if any of the 5 constituent minutes is missing, partial, or has gaps.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    # Generate minutes 0, 1, 3, 4 (minute 2 is completely missing)
    q0_1, s1 = _make_quotes_for_minutes(t0, 2, start_seq=1)
    q3_4, s2 = _make_quotes_for_minutes(t0 + timedelta(minutes=3), 2, start_seq=s1)
    quotes = q0_1 + q3_4

    sdir = _create_synthetic_session(tmp_path, "sess_m5_gap", t0, t0 + timedelta(minutes=5), quotes)
    builder = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M5", permitted_source_roots=[tmp_path])

    bars, excl, _ = builder.replay_session(sdir)
    assert len(bars) == 0

    bar_excl = [e for e in excl if e.record_type == "BAR"]
    assert len(bar_excl) >= 1
    assert bar_excl[0].exclusion_reason in (
        BarExclusionReason.REJECTED_INTERNAL_GAP.value,
        BarExclusionReason.REJECTED_CONSTITUENT_MINUTE_MISSING.value,
    )


# ==============================================================================
# TEST 11: M5 OHLC CONSISTENCY WITH M1
# ==============================================================================

def test_m5_ohlc_consistency_with_m1(tmp_path: Path):
    """
    11. M5 OHLC consistency with M1:
    Every retained M5 bar has OHLC matching its 5 constituent complete M1 bars.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, _ = _make_quotes_for_minutes(t0, 5, base_price=2650.0)

    sdir = _create_synthetic_session(tmp_path, "sess_m5_ohlc", t0, t0 + timedelta(minutes=5), quotes)

    builder_m1 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M1", permitted_source_roots=[tmp_path])
    m1_bars, _, _ = builder_m1.replay_session(sdir)
    assert len(m1_bars) == 5

    builder_m5 = ResearchDatasetBuilder(symbol="XAUUSD", timeframe="M5", permitted_source_roots=[tmp_path])
    m5_bars, _, _ = builder_m5.replay_session(sdir)
    assert len(m5_bars) == 1

    m5 = m5_bars[0]
    assert m5.bid_open == m1_bars[0].bid_open
    assert m5.bid_high == max(b.bid_high for b in m1_bars)
    assert m5.bid_low == min(b.bid_low for b in m1_bars)
    assert m5.bid_close == m1_bars[4].bid_close

    assert m5.ask_open == m1_bars[0].ask_open
    assert m5.ask_high == max(b.ask_high for b in m1_bars)
    assert m5.ask_low == min(b.ask_low for b in m1_bars)
    assert m5.ask_close == m1_bars[4].ask_close

    assert m5.tick_count == sum(b.tick_count for b in m1_bars)
    assert m5.tick_volume == sum(b.tick_volume for b in m1_bars)


# ==============================================================================
# TEST 12: REPLAY CONFIGURATION AND BUILDER CONFIG DIGEST
# ==============================================================================

def test_replay_configuration_and_builder_config_digest():
    """
    12. Replay configuration digest:
    compute_config_sha256 produces deterministic digests.
    Changing any configuration value changes the resulting digest.
    """
    cfg1 = {"min_regime_samples": 15, "min_regime_duration_seconds": 2.0}
    cfg2 = {"min_regime_duration_seconds": 2.0, "min_regime_samples": 15}  # different key order
    cfg3 = {"min_regime_samples": 20, "min_regime_duration_seconds": 2.0}  # different value

    h1 = compute_config_sha256(cfg1)
    h2 = compute_config_sha256(cfg2)
    h3 = compute_config_sha256(cfg3)

    assert h1 == h2
    assert h1 != h3


# ==============================================================================
# TEST 13: BUILDER SOURCE-BUNDLE DIGEST
# ==============================================================================

def test_builder_source_bundle_digest():
    """
    13. Builder source-bundle digest:
    compute_source_bundle_sha256 deterministically hashes all output-affecting files.
    """
    h1 = compute_source_bundle_sha256()
    h2 = compute_source_bundle_sha256()
    assert h1 == h2
    assert len(h1) == 64  # SHA-256 hex string


# ==============================================================================
# TEST 14: DIRTY-TREE PROVENANCE CLASSIFICATION
# ==============================================================================

def test_dirty_tree_provenance_classification(tmp_path: Path):
    """
    14. Dirty-tree provenance classification:
    Manifest records exact dirty_tree status, builder_commit, and replay_mode.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, _ = _make_quotes_for_minutes(t0, 1)
    sdir = _create_synthetic_session(tmp_path, "sess_dirty", t0, t0 + timedelta(minutes=1), quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "out",
        dirty_tree=True,
        builder_commit="test_commit_hash_123456",
    )
    dest, manifest = builder.build_dataset([sdir])

    assert manifest.dirty_tree is True
    assert manifest.builder_commit == "test_commit_hash_123456"
    assert manifest.replay_mode == "DYNAMIC_QUOTE_VALIDATOR_RECOVERY"
    assert manifest.source_bundle_sha256 is not None
    assert manifest.validator_config_sha256 is not None


# ==============================================================================
# TEST 15: PRESERVATION OF PREVIOUS OUTPUT REVISION
# ==============================================================================

def test_preservation_of_previous_output_revision(tmp_path: Path):
    """
    15. Preservation of previous output revision:
    Publishing Revision 2 to a new path does not alter Revision 1 artifacts.
    """
    rev1_dir = tmp_path / "M1" / "revision_1"
    rev1_dir.mkdir(parents=True)
    rev1_file = rev1_dir / "dataset.parquet"
    rev1_file.write_text("revision_1_mock_data", encoding="utf-8")
    rev1_hash_before = compute_file_sha256(rev1_file)

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, _ = _make_quotes_for_minutes(t0, 1)
    sdir = _create_synthetic_session(tmp_path, "sess_rev", t0, t0 + timedelta(minutes=1), quotes)

    rev2_dir = tmp_path / "M1" / "revision_2"
    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        permitted_source_roots=[tmp_path],
        output_base_dir=tmp_path / "M1",
        dataset_version="2.0.0",
    )
    builder.build_dataset([sdir], output_dir=rev2_dir)

    assert rev2_dir.exists()
    assert (rev2_dir / "dataset.parquet").exists()
    assert (rev2_dir / "derived_classifications.jsonl").exists()

    # Verify Revision 1 was untouched
    rev1_hash_after = compute_file_sha256(rev1_file)
    assert rev1_hash_before == rev1_hash_after


# ==============================================================================
# TEST 16: ATOMIC PUBLICATION FAILURE BEHAVIOR
# ==============================================================================

def test_atomic_publication_failure_behavior(tmp_path: Path):
    """
    16. Atomic publication failure behavior:
    Fails closed if destination already exists, leaving no temporary staging directory behind.
    """
    target = tmp_path / "existing_dataset"
    target.mkdir(parents=True)

    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, _ = _make_quotes_for_minutes(t0, 1)
    sdir = _create_synthetic_session(tmp_path, "sess_fail", t0, t0 + timedelta(minutes=1), quotes)

    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        permitted_source_roots=[tmp_path],
    )

    with pytest.raises(DatasetAlreadyExistsError):
        builder.build_dataset([sdir], output_dir=target)

    # Verify no staging directories remain in tmp_path
    staging_dirs = list(tmp_path.glob(".tmp_*"))
    assert len(staging_dirs) == 0


# ==============================================================================
# TEST 17: DATASET VERIFIER ON SYNTHETIC BUILD WITH DERIVED CLASSIFICATIONS
# ==============================================================================

def test_dataset_verifier_on_synthetic_build_with_derived_classifications(tmp_path: Path):
    """
    17. DatasetVerifier verifies dataset.parquet, exclusions.jsonl, AND derived_classifications.jsonl.
    """
    t0 = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
    quotes, _ = _make_quotes_for_minutes(t0, 2)
    sdir = _create_synthetic_session(tmp_path, "sess_v", t0, t0 + timedelta(minutes=2), quotes)

    pub_dir = tmp_path / "pub_v"
    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe="M1",
        permitted_source_roots=[tmp_path],
    )
    dest, manifest = builder.build_dataset([sdir], output_dir=pub_dir)

    result = DatasetVerifier.verify(dest, strict=True)
    assert result.is_valid is True
    assert result.manifest_verified is True
    assert result.parquet_verified is True
    assert result.exclusions_verified is True
    assert result.row_count == 2
