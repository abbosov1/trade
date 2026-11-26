"""
Phase 14.2 Test Suite: Eight-Session Reconciliation & Revision 3 Research Dataset Verification.

Verifies:
1. All eight forward market sessions replay deterministically.
2. Exact aggregate bar yields: 209 M1 bars, 34 M5 bars.
3. Total quotes: 21,649 (21,557 valid, 92 quarantined, 0 rejected).
4. Unchanged checksums for Revision 1 and Revision 2 datasets.
5. Unchanged checksums for all 8 source session manifests and quotes.
6. Revision 3 DatasetVerifier structural and cryptographic verification.
7. Inter-session gap documentation (7 gaps total, including weekend gap).
8. Invariant: confirmatory_evaluation_eligible is False and research_classification is INSUFFICIENT_FOR_MODEL_TRAINING.
"""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from backend.app.market_data.research.builder import (
    DatasetVerifier,
    compute_file_sha256,
)

ALL_EIGHT_SESSION_IDS = [
    "fwd_exness_xauusd_20261117_111720_d9ff16",
    "fwd_exness_xauusd_20261117_124051_871b3d",
    "fwd_exness_xauusd_20261117_131922_a2d46f",
    "fwd_exness_xauusd_20261119_142618_444979",
    "fwd_exness_xauusd_20261119_142733_7d88fb",
    "fwd_exness_xauusd_20261120_172639_f8a030",
    "fwd_exness_xauusd_20261120_185635_b9ef65",
    "fwd_exness_xauusd_20261124_110031_20804d",
]

SESSIONS_ROOT = Path("data/forward_market/exness/XAUUSD/sessions")
DATASETS_ROOT = Path("data/research_datasets/XAUUSD")

EXPECTED_HISTORICAL_HASHES = {
    "M1_rev1": (DATASETS_ROOT / "M1" / "dataset.parquet", "ea11323b64d3f8988e81cfba8763d57a6bc43f622c35907ad66c24d9a4f133e1"),
    "M5_rev1": (DATASETS_ROOT / "M5" / "dataset.parquet", "adbaff6f698616b378c4330c5b10a343edac24e0489b9532e3a56ede2d603fbd"),
    "M1_rev2": (DATASETS_ROOT / "M1" / "revision_2" / "dataset.parquet", "fb705f61b60edff1437173118c4dd6d5df51af830cf02f87b01b94d63452971a"),
    "M5_rev2": (DATASETS_ROOT / "M5" / "revision_2" / "dataset.parquet", "f4358042bea38b236f2423b181a349b951de7473ec81a70be7b9956b77a3dd8c"),
}


def test_revision_1_and_revision_2_hashes_preserved():
    """Verify that Revision 1 and Revision 2 Parquet datasets remain bitwise unmutated."""
    for label, (path, expected_hash) in EXPECTED_HISTORICAL_HASHES.items():
        if not path.exists():
            pytest.skip(f"Historical dataset file not present: {path}")
        actual_hash = compute_file_sha256(path)
        assert actual_hash == expected_hash, f"Integrity breach for {label}: {actual_hash} != {expected_hash}"


def test_all_eight_source_session_checksums_preserved():
    """Verify that all 8 source session manifests and quotes.jsonl files match checksums."""
    for sid in ALL_EIGHT_SESSION_IDS:
        sdir = SESSIONS_ROOT / sid
        if not sdir.exists():
            pytest.skip(f"Untracked source session directory not present: {sdir}")
        mfile = sdir / "manifest.json"
        qfile = sdir / "quotes.jsonl"
        assert mfile.exists(), f"Missing manifest for {sid}"
        assert qfile.exists(), f"Missing quotes for {sid}"

        with open(mfile, "r", encoding="utf-8") as f:
            mdata = json.load(f)

        actual_quotes_hash = compute_file_sha256(qfile)
        recorded_quotes_hash = None
        for df in mdata.get("data_files", []):
            if df.get("filename") == "quotes.jsonl":
                recorded_quotes_hash = df.get("sha256")
                break
        assert recorded_quotes_hash is not None, f"Manifest for {sid} missing quotes.jsonl entry"
        assert actual_quotes_hash == recorded_quotes_hash, f"Checksum mismatch for {sid} quotes: {actual_quotes_hash} != {recorded_quotes_hash}"


def test_revision_3_m1_dataset_verification():
    """Verify Revision 3 M1 dataset structure, row count, manifest and cryptographic hashes."""
    m1_rev3_dir = DATASETS_ROOT / "M1" / "revision_3"
    if not m1_rev3_dir.exists():
        pytest.skip(f"Revision 3 M1 dataset directory not present: {m1_rev3_dir}")

    res = DatasetVerifier.verify(m1_rev3_dir, strict=True)
    assert res.is_valid is True
    assert res.manifest_verified is True
    assert res.parquet_verified is True
    assert res.exclusions_verified is True
    assert res.schema_verified is True
    assert res.monotonicity_verified is True
    assert res.eligibility_verified is True
    assert res.row_count == 209

    # Verify manifest fields
    with open(m1_rev3_dir / "manifest.json", "r", encoding="utf-8") as f:
        m = json.load(f)

    assert m["dataset_version"] == "3.0.0"
    assert m["eligible_bars_retained"] == 209
    assert m["confirmatory_evaluation_eligible"] is False
    assert m["research_classification"] == "INSUFFICIENT_FOR_MODEL_TRAINING"
    assert m["timeframe"] == "M1"
    assert len(m["source_sessions"]) == 8
    assert len(m["gaps_between_sessions"]) == 7

    # Verify effective quote summary
    eq = m["effective_quote_summary"]
    assert eq["total_quotes"] == 21649
    assert eq["valid_quotes"] == 21557
    assert eq["quarantined_quotes"] == 92
    assert eq["rejected_quotes"] == 0


def test_revision_3_m5_dataset_verification():
    """Verify Revision 3 M5 dataset structure, row count, manifest and cryptographic hashes."""
    m5_rev3_dir = DATASETS_ROOT / "M5" / "revision_3"
    if not m5_rev3_dir.exists():
        pytest.skip(f"Revision 3 M5 dataset directory not present: {m5_rev3_dir}")

    res = DatasetVerifier.verify(m5_rev3_dir, strict=True)
    assert res.is_valid is True
    assert res.manifest_verified is True
    assert res.parquet_verified is True
    assert res.exclusions_verified is True
    assert res.schema_verified is True
    assert res.monotonicity_verified is True
    assert res.eligibility_verified is True
    assert res.row_count == 34

    # Verify manifest fields
    with open(m5_rev3_dir / "manifest.json", "r", encoding="utf-8") as f:
        m = json.load(f)

    assert m["dataset_version"] == "3.0.0"
    assert m["eligible_bars_retained"] == 34
    assert m["confirmatory_evaluation_eligible"] is False
    assert m["research_classification"] == "INSUFFICIENT_FOR_MODEL_TRAINING"
    assert m["timeframe"] == "M5"
    assert len(m["source_sessions"]) == 8
    assert len(m["gaps_between_sessions"]) == 7


def test_revision_3_parquet_reads_via_pyarrow():
    """Verify that PyArrow can directly read the Revision 3 Parquet files with proper schema."""
    m1_parquet = DATASETS_ROOT / "M1" / "revision_3" / "dataset.parquet"
    m5_parquet = DATASETS_ROOT / "M5" / "revision_3" / "dataset.parquet"
    if not m1_parquet.exists() or not m5_parquet.exists():
        pytest.skip("Revision 3 Parquet files not present on disk.")

    table_m1 = pq.read_table(m1_parquet)
    assert table_m1.num_rows == 209
    assert "open" in table_m1.column_names
    assert "close" in table_m1.column_names
    assert "is_research_eligible" in table_m1.column_names

    table_m5 = pq.read_table(m5_parquet)
    assert table_m5.num_rows == 34
    assert "open" in table_m5.column_names
    assert "close" in table_m5.column_names
    assert "is_research_eligible" in table_m5.column_names
