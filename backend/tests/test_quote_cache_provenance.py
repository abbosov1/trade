"""
Automated Security, Data Boundary, and Provenance Test Suite for M1QuoteCache (Phase 12.5.1).

Verifies closure of trusted-cache sealing bypass:
1. Direct calls to public backtesting APIs cannot seal arbitrary arrays as trusted.
2. A fabricated LIVE_SOURCE string cannot authorize a cache.
3. Caller-supplied manifest hashes cannot authorize a cache.
4. Caller-supplied is_verified=True cannot authorize a cache.
5. Direct cache construction remains unverified.
6. Setting PYTEST_CURRENT_TEST in a normal process does not enable any trusted-sealing capability.
7. Modified quote arrays invalidate an existing seal.
8. Modified provenance or source metadata invalidates an existing seal.
9. A cache produced by a genuinely verified adapter ingestion can pass the backtester.
10. F-01 missing-cache and empty-cache checks remain intact.
11. Bid/ask replay, spread, SL/TP, intrabar collision handling, and position locking remain intact.
12. Suspected bypass attempt: forged verification token or mismatched arrays fails closed.
13. Manifest checksum mismatch and invalid source paths are rejected.
14. The legacy development loader cannot load unapproved sources.
"""

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
from typing import Tuple
import numpy as np
import pandas as pd
import pyarrow as pa
import pytest

import backend.app.quant.backtesting as quant_backtesting_pkg
from backend.app.market_data.forward.models import DataProvenance
from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.market_data.research.schemas import (
    DatasetManifest,
    DatasetVerificationToken,
    IntegrityVerificationError,
    SecurityBoundaryError,
)
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    DEFAULT_PERMITTED_SOURCE_ROOTS,
    HoldoutAccessViolationError,
    InstitutionalBacktester,
    M1QuoteCache,
    QuoteCacheProvenanceError,
    QuoteCacheSecurityError,
    _authorize_and_seal_quote_cache,
    compute_cache_content_hash,
    load_development_m1_quotes,
    validate_quote_cache_integrity,
)
from backend.app.quant.models.cost_model import COST_SCENARIOS
from backend.tests.test_phase4_step5_backtester import create_verified_research_dataset_fixture


def create_in_memory_quote_cache(n_bars: int = 10) -> M1QuoteCache:
    """Helper to construct raw unverified in-memory M1QuoteCache."""
    timestamps = pd.date_range("2024-01-01 10:00:00", periods=n_bars, freq="1min", tz="UTC")
    ts_us = timestamps.tz_convert(None).to_numpy(dtype="datetime64[us]")

    open_bid = np.full(n_bars, 2000.0, dtype=np.float64)
    open_ask = np.full(n_bars, 2000.30, dtype=np.float64)
    high_bid = np.full(n_bars, 2001.0, dtype=np.float64)
    high_ask = np.full(n_bars, 2001.30, dtype=np.float64)
    low_bid = np.full(n_bars, 1999.0, dtype=np.float64)
    low_ask = np.full(n_bars, 1999.30, dtype=np.float64)
    close_bid = np.full(n_bars, 2000.5, dtype=np.float64)
    close_ask = np.full(n_bars, 2000.8, dtype=np.float64)

    mid_open = (open_bid + open_ask) / 2.0
    mid_high = (high_bid + high_ask) / 2.0
    mid_low = (low_bid + low_ask) / 2.0
    mid_close = (close_bid + close_ask) / 2.0
    spread = open_ask - open_bid

    return M1QuoteCache(
        m1_ts_us=ts_us,
        m1_open=mid_open,
        m1_high=mid_high,
        m1_low=mid_low,
        m1_close=mid_close,
        m1_spread=spread,
        m1_bid=close_bid,
        m1_ask=close_ask,
        total_bars=n_bars,
        min_timestamp=str(timestamps[0]),
        max_timestamp=str(timestamps[-1]),
        _m1_open_bid=open_bid,
        _m1_high_bid=high_bid,
        _m1_low_bid=low_bid,
        _m1_close_bid=close_bid,
        _m1_open_ask=open_ask,
        _m1_high_ask=high_ask,
        _m1_low_ask=low_ask,
        _m1_close_ask=close_ask,
    )


def helper_build_verified_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, n_bars: int = 15) -> Tuple[M1QuoteCache, Path]:
    """Builds a genuine verified research dataset and returns an authorized M1QuoteCache."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(
        dataset_root / f"ds_prov_{n_bars}",
        n_bars=n_bars,
        start_time="2024-01-01 10:00:00",
        open_bid_val=2000.0,
        open_ask_val=2000.30,
        high_bid_val=2001.0,
        high_ask_val=2001.30,
        low_bid_val=1999.0,
        low_ask_val=1999.30,
        close_bid_val=2000.5,
        close_ask_val=2000.8,
    )
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)
    return cache, ds_dir


# ---------------------------------------------------------------------------
# 1. Direct Calls to Public Backtesting APIs Cannot Seal Arbitrary Arrays
# ---------------------------------------------------------------------------

def test_public_backtesting_api_does_not_export_sealing_functions():
    """Test 1: Public backtesting API does not expose any function to seal arbitrary arrays."""
    # Ensure seal functions are NOT exported publicly
    assert "seal_verified_quote_cache" not in dir(quant_backtesting_pkg)
    assert "_seal_quote_cache_for_testing" not in dir(quant_backtesting_pkg)

    # Calling internal _authorize_and_seal_quote_cache with arbitrary arrays and invalid token fails
    raw_cache = create_in_memory_quote_cache(10)
    with pytest.raises(QuoteCacheProvenanceError, match="Invalid verification token type"):
        _authorize_and_seal_quote_cache(raw_cache, token=None, source_table=None)

    with pytest.raises(QuoteCacheProvenanceError, match="Invalid verification token type"):
        _authorize_and_seal_quote_cache(raw_cache, token={"forged": True}, source_table=None)


# ---------------------------------------------------------------------------
# 2. Fabricated LIVE_SOURCE String Cannot Authorize a Cache
# ---------------------------------------------------------------------------

def test_fabricated_live_source_string_cannot_authorize_cache():
    """Test 2: A fabricated LIVE_SOURCE string cannot authorize a quote cache."""
    cache = create_in_memory_quote_cache(10)
    cache.provenance = "LIVE_SOURCE"
    cache.is_verified = True
    cache.source_dataset_id = "fabricated_ds_001"
    cache.source_path = "data/research_datasets/fabricated"

    with pytest.raises(QuoteCacheProvenanceError, match="Quote cache integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)

    backtester = InstitutionalBacktester(m1_cache=cache)
    with pytest.raises(QuoteCacheProvenanceError, match="Quote cache integrity seal is invalid or missing"):
        backtester.run_backtest_fold(
            predictions_df=pd.DataFrame({"row_id": [0], "decision_timestamp": [pd.Timestamp("2024-01-01 10:00:00", tz="UTC")], "fold_id": ["f1"], "prob_buy": [0.7], "prob_sell": [0.1]}),
            market_df=pd.DataFrame({"row_id": [0], "atr_14": [2.0], "spread": [0.20]}),
            config=BacktestConfig(),
        )


# ---------------------------------------------------------------------------
# 3. Caller-Supplied Manifest Hashes Cannot Authorize a Cache
# ---------------------------------------------------------------------------

def test_caller_supplied_manifest_hashes_cannot_authorize_cache():
    """Test 3: Caller-supplied manifest hashes cannot authorize a quote cache."""
    cache = create_in_memory_quote_cache(10)
    cache.provenance = "LIVE_SOURCE"
    cache.source_dataset_id = "injected_id"
    cache.source_path = "data/research_datasets/injected"
    cache.manifest_sha256 = "a" * 64
    cache.dataset_sha256 = "b" * 64
    cache.is_verified = True

    with pytest.raises(QuoteCacheProvenanceError, match="Quote cache integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 4. Caller-Supplied is_verified=True Cannot Authorize a Cache
# ---------------------------------------------------------------------------

def test_caller_supplied_is_verified_true_cannot_authorize_cache():
    """Test 4: Caller setting is_verified=True cannot bypass validation."""
    cache = create_in_memory_quote_cache(5)
    cache.is_verified = True

    with pytest.raises(QuoteCacheProvenanceError, match="unapproved provenance 'UNVERIFIED'"):
        validate_quote_cache_integrity(cache)

    cache.provenance = "LIVE_SOURCE"
    cache.source_dataset_id = "test"
    cache.source_path = "data/research_datasets"
    with pytest.raises(QuoteCacheProvenanceError, match="Quote cache integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 5. Direct Cache Construction Remains Unverified
# ---------------------------------------------------------------------------

def test_direct_cache_construction_remains_unverified():
    """Test 5: Directly constructed M1QuoteCache defaults to unverified."""
    cache = create_in_memory_quote_cache(10)
    assert cache.is_verified is False
    assert cache.provenance == "UNVERIFIED"
    assert cache.source_dataset_id == ""
    assert cache._integrity_seal is None

    with pytest.raises(QuoteCacheProvenanceError, match="M1QuoteCache is unverified"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 6. Setting PYTEST_CURRENT_TEST Does Not Enable Any Sealing or Bypass
# ---------------------------------------------------------------------------

def test_setting_pytest_current_test_does_not_enable_any_trusted_sealing(monkeypatch: pytest.MonkeyPatch):
    """Test 6 (Suspected Bypass): Setting PYTEST_CURRENT_TEST provides zero bypass capability."""
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "malicious_exploit_simulation::test_exploit")

    # Attempt 1: Raw cache with [test_isolated_in_memory] source_path
    cache = create_in_memory_quote_cache(10)
    cache.provenance = "LIVE_SOURCE"
    cache.is_verified = True
    cache.source_dataset_id = "fake_test_id"
    cache.source_path = "[test_isolated_in_memory]"

    # Must be rejected because [test_isolated_in_memory] is not permitted
    with pytest.raises(QuoteCacheSecurityError, match="references forbidden path|is not within any approved source root"):
        validate_quote_cache_integrity(cache)

    # Attempt 2: Direct call to InstitutionalBacktester
    backtester = InstitutionalBacktester(m1_cache=cache)
    with pytest.raises((QuoteCacheSecurityError, QuoteCacheProvenanceError)):
        backtester.run_backtest_fold(
            predictions_df=pd.DataFrame({"row_id": [0], "decision_timestamp": [pd.Timestamp("2024-01-01 10:00:00", tz="UTC")], "fold_id": ["f1"], "prob_buy": [0.7], "prob_sell": [0.1]}),
            market_df=pd.DataFrame({"row_id": [0], "atr_14": [2.0], "spread": [0.20]}),
            config=BacktestConfig(),
        )


# ---------------------------------------------------------------------------
# 7. Modified Quote Arrays Invalidate an Existing Seal
# ---------------------------------------------------------------------------

def test_modified_quote_arrays_invalidate_existing_seal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test 7: In-place array mutation after verification is detected and fails closed."""
    cache, _ = helper_build_verified_cache(tmp_path, monkeypatch, n_bars=10)

    # 1. Direct assignment on frozen array fails at NumPy level
    with pytest.raises(ValueError, match="assignment destination is read-only"):
        cache.m1_high[2] = 5000.0

    # 2. Replacing the array with altered data invalidates the cryptographic content hash
    cache.m1_high = np.array(cache.m1_high, copy=True)
    cache.m1_high[2] = 5000.0

    with pytest.raises(QuoteCacheProvenanceError, match="array contents were altered after verification"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 8. Modified Provenance or Source Metadata Invalidates an Existing Seal
# ---------------------------------------------------------------------------

def test_modified_provenance_or_metadata_invalidates_existing_seal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test 8: Modifying metadata after verification invalidates HMAC integrity seal."""
    cache, _ = helper_build_verified_cache(tmp_path, monkeypatch, n_bars=10)

    # 1. Modify provenance
    cache.provenance = "MOCK"
    with pytest.raises(QuoteCacheProvenanceError, match="unapproved provenance 'MOCK'"):
        validate_quote_cache_integrity(cache)

    # Reset provenance, modify dataset_id
    cache.provenance = "LIVE_SOURCE"
    cache.source_dataset_id = "tampered_dataset_id"
    with pytest.raises(QuoteCacheProvenanceError, match="Quote cache integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)

    # Modify manifest_sha256
    cache.source_dataset_id = "ds_prov_10"
    cache.manifest_sha256 = "f" * 64
    with pytest.raises(QuoteCacheProvenanceError, match="Quote cache integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 9. Genuinely Verified Adapter Ingestion Passes InstitutionalBacktester
# ---------------------------------------------------------------------------

def test_genuinely_verified_adapter_ingestion_passes_backtester(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test 9: Genuine research dataset loaded via ResearchDatasetAdapter passes InstitutionalBacktester."""
    cache, _ = helper_build_verified_cache(tmp_path, monkeypatch, n_bars=30)
    backtester = InstitutionalBacktester(m1_cache=cache)

    preds_df = pd.DataFrame({
        "row_id": [0],
        "decision_timestamp": [pd.Timestamp("2024-01-01 10:00:00", tz="UTC")],
        "fold_id": ["fold_1"],
        "prob_buy": [0.75],
        "prob_sell": [0.10],
    })
    market_df = pd.DataFrame({
        "row_id": [0],
        "atr_14": [2.0],
        "spread": [0.30],
    })
    cfg = BacktestConfig(confidence_threshold=0.50, vertical_horizon_minutes=5)

    result = backtester.run_backtest_fold(predictions_df=preds_df, market_df=market_df, config=cfg, fold_id="fold_1")
    assert result is not None
    assert result.fold_id == "fold_1"


# ---------------------------------------------------------------------------
# 10. F-01 Missing-Cache and Empty-Cache Checks Remain Intact
# ---------------------------------------------------------------------------

def test_f01_missing_cache_and_empty_cache_checks_intact():
    """Test 10: F-01 fail-closed invariants are preserved."""
    backtester_none = InstitutionalBacktester(m1_cache=None)
    preds_df = pd.DataFrame({"row_id": [0], "decision_timestamp": [pd.Timestamp("2024-01-01 10:00:00", tz="UTC")], "fold_id": ["f1"], "prob_buy": [0.7], "prob_sell": [0.1]})
    market_df = pd.DataFrame({"row_id": [0], "atr_14": [2.0], "spread": [0.20]})
    cfg = BacktestConfig()

    with pytest.raises(ValueError, match="InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache"):
        backtester_none.run_backtest_fold(preds_df, market_df, cfg)

    empty_cache = M1QuoteCache(
        m1_ts_us=np.array([], dtype="datetime64[us]"),
        m1_open=np.array([], dtype=np.float64),
        m1_high=np.array([], dtype=np.float64),
        m1_low=np.array([], dtype=np.float64),
        m1_close=np.array([], dtype=np.float64),
        m1_spread=np.array([], dtype=np.float64),
        m1_bid=np.array([], dtype=np.float64),
        m1_ask=np.array([], dtype=np.float64),
        total_bars=0,
        min_timestamp="2024-01-01 00:00:00",
        max_timestamp="2024-01-01 00:00:00",
    )
    backtester_empty = InstitutionalBacktester(m1_cache=empty_cache)
    with pytest.raises(ValueError, match="empty M1QuoteCache with zero quote bars"):
        backtester_empty.run_backtest_fold(preds_df, market_df, cfg)


# ---------------------------------------------------------------------------
# 11. Bid/Ask Replay, Spread, SL/TP, and Collision Handling Intact
# ---------------------------------------------------------------------------

def test_bid_ask_replay_sltp_and_collision_handling_intact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test 11: Valid verified quote replay preserves bid/ask execution, spread, and conservative SL collision."""
    # Build a dataset where bar 5 has an intrabar collision (touches both TP and SL)
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(
        dataset_root / "ds_collision",
        n_bars=20,
        start_time="2024-01-01 10:00:00",
        open_bid_val=2000.0,
        open_ask_val=2000.30,
        high_bid_val=2001.0,
        high_ask_val=2001.30,
        low_bid_val=1999.0,
        low_ask_val=1999.30,
        close_bid_val=2000.5,
        close_ask_val=2000.8,
    )

    # In bar 5, set high = 2010.0 (touches TP) and low = 1990.0 (touches SL)
    # Ensure bid <= ask consistency
    pq_path = ds_dir / "dataset.parquet"
    table = pa.parquet.read_table(pq_path).to_pandas()
    table.loc[5, "bid_high"] = 2010.0
    table.loc[5, "ask_high"] = 2010.30
    table.loc[5, "high"] = 2010.15
    table.loc[5, "bid_low"] = 1990.0
    table.loc[5, "ask_low"] = 1990.30
    table.loc[5, "low"] = 1990.15
    pa_table = pa.Table.from_pandas(table, schema=pa.parquet.read_table(pq_path).schema)
    pa.parquet.write_table(pa_table, pq_path)

    # Update manifest
    from backend.app.market_data.research.builder import compute_file_sha256
    man_path = ds_dir / "manifest.json"
    manifest_data = DatasetManifest(
        dataset_id=ds_dir.name,
        symbol="XAUUSD",
        timeframe="M1",
        dataset_sha256=compute_file_sha256(pq_path),
        exclusions_sha256=compute_file_sha256(ds_dir / "exclusions.jsonl"),
        eligible_bars_retained=20,
    )
    man_path.write_text(manifest_data.to_json(), encoding="utf-8")
    (ds_dir / "manifest.sha256").write_text(f"{compute_file_sha256(man_path)}  manifest.json\n", encoding="utf-8")

    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(ds_dir)

    backtester = InstitutionalBacktester(m1_cache=cache)
    cfg = BacktestConfig(tp_multiplier=2.0, sl_multiplier=1.0)
    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")

    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=cfg,
        m1_cache=cache,
    )
    assert trade is not None
    assert trade["entry_price"] == 2000.30
    # On collision: Conservative Stop-Loss First
    assert trade["exit_reason"] == "STOP_LOSS"
    assert trade["is_collision"] is True


# ---------------------------------------------------------------------------
# 12. Suspected Bypass Attempt: Forged Token or Mismatched Arrays Fails Closed
# ---------------------------------------------------------------------------

def test_suspected_bypass_forged_token_or_mismatched_arrays_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test 12 (Suspected Bypass): Proves that forged DatasetVerificationToken or supplying
    synthetic arrays that do not match the verified dataset fails closed.
    """
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_bypass_test", n_bars=10)
    monkeypatch.setattr(
        "backend.app.quant.backtesting.engine.DEFAULT_PERMITTED_SOURCE_ROOTS",
        (dataset_root.resolve(),),
    )

    # Attack Vector A: Attacker creates a forged DatasetVerificationToken with fake signature
    forged_token = DatasetVerificationToken(
        dataset_id="ds_bypass_test",
        dataset_dir=str(ds_dir),
        manifest_sha256="0" * 64,
        dataset_sha256="0" * 64,
        provenance="LIVE_SOURCE",
        signature="malicious_forged_signature_0000000000000000",
    )
    raw_cache = create_in_memory_quote_cache(10)
    dummy_table = pa.Table.from_arrays([pa.array([1])], names=["dummy"])

    with pytest.raises(QuoteCacheProvenanceError, match="verification token signature is invalid or forged"):
        _authorize_and_seal_quote_cache(raw_cache, token=forged_token, source_table=dummy_table)

    # Attack Vector B: Attacker obtains a real token from adapter, but attempts to seal fake arrays
    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    real_table = adapter.load_verified_dataset(ds_dir)
    real_token = adapter._last_verification_token
    assert real_token is not None

    # Attacker passes completely fabricated quote cache arrays
    fake_cache = create_in_memory_quote_cache(10)
    fake_cache.m1_ts_us = real_table["interval_start"].to_pandas().dt.tz_convert(None).to_numpy(dtype="datetime64[us]")
    fake_cache.m1_open = np.array(fake_cache.m1_open, copy=True)
    fake_cache.m1_open[0] = 9999.99  # Does not match real_table open price

    with pytest.raises(QuoteCacheProvenanceError, match="Cache open prices do not match verified dataset open"):
        _authorize_and_seal_quote_cache(fake_cache, token=real_token, source_table=real_table)


# ---------------------------------------------------------------------------
# 13. Manifest Checksum Mismatch and Invalid Source Paths Rejected
# ---------------------------------------------------------------------------

def test_manifest_checksum_mismatch_and_invalid_paths_rejected(tmp_path: Path):
    """Test 13: Altered manifest or parquet file is rejected by adapter."""
    dataset_root = tmp_path / "research_datasets"
    ds_dir = create_verified_research_dataset_fixture(dataset_root / "ds_corrupt", n_bars=10)

    # Corrupt parquet file
    pq_path = ds_dir / "dataset.parquet"
    pq_path.chmod(0o644)
    with open(pq_path, "ab") as f:
        f.write(b"CORRUPTION_BYTES")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises(IntegrityVerificationError):
        adapter.load_verified_dataset(ds_dir)

    # Path outside root
    outside_dir = tmp_path / "outside_root" / "ds"
    outside_dir.mkdir(parents=True)
    with pytest.raises(SecurityBoundaryError):
        adapter.load_verified_dataset(outside_dir)


# ---------------------------------------------------------------------------
# 14. Legacy Development Loader Cannot Load Unapproved Source
# ---------------------------------------------------------------------------

def test_legacy_development_loader_cannot_load_unapproved_source():
    """Test 14: load_development_m1_quotes strictly rejects legacy/holdout/unapproved sources."""
    # 1. Sealed holdout path
    with pytest.raises(HoldoutAccessViolationError, match="sealed holdout directory"):
        load_development_m1_quotes(Path("data/holdout/test.parquet"))

    # 2. Canonical contaminated path
    with pytest.raises(HoldoutAccessViolationError, match="Refusing to load contaminated combined canonical dataset"):
        load_development_m1_quotes(Path("data/parquet/XAUUSD/XAUUSD_M1.parquet"))

    # 3. Protected development dataset
    with pytest.raises(QuoteCacheSecurityError, match="protected development dataset artifact"):
        load_development_m1_quotes(Path("data/datasets/XAUUSD/development_dataset.parquet"))

    # 4. Unpartitioned legacy directory
    with pytest.raises(QuoteCacheSecurityError, match="unpartitioned legacy canonical directory"):
        load_development_m1_quotes(Path("data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet"))

    # 5. Arbitrary path outside permitted roots
    with pytest.raises(QuoteCacheSecurityError, match="is not within any approved source root"):
        load_development_m1_quotes(Path("/tmp/unapproved.parquet"))

    # 6. None source
    with pytest.raises(ValueError, match="m1_parquet_path cannot be None"):
        load_development_m1_quotes(None)
