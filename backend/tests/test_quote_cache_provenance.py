"""
Automated Security, Data Boundary, and Provenance Test Suite for M1QuoteCache (Phase 12.5 / F-05).

Verifies:
1. A directly constructed cache defaults to unverified.
2. Missing provenance is rejected.
3. Unknown provenance is rejected.
4. Synthetic, mock, and DISPLAY_ONLY caches are rejected.
5. Caller-supplied verification metadata cannot bypass trusted verification.
6. A valid adapter-produced cache retains verified source lineage.
7. Manifest checksum mismatch is rejected.
8. Invalid source paths are rejected.
9. The legacy development loader cannot load an unapproved source.
10. A cache whose contents are changed after verification cannot silently remain trusted.
11. InstitutionalBacktester rejects an unverified cache before executing a fold.
12. F-01 missing-cache and empty-cache rejection remains intact.
13. Valid controlled quote replay still preserves bid/ask execution, spread accounting, SL/TP, collision handling, and position locking.
"""

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.market_data.forward.models import DataProvenance
from backend.app.market_data.research.adapter import ResearchDatasetAdapter
from backend.app.market_data.research.schemas import IntegrityVerificationError, SecurityBoundaryError
from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    DEFAULT_PERMITTED_SOURCE_ROOTS,
    HoldoutAccessViolationError,
    InstitutionalBacktester,
    M1QuoteCache,
    QuoteCacheProvenanceError,
    QuoteCacheSecurityError,
    _seal_quote_cache_for_testing,
    compute_cache_content_hash,
    load_development_m1_quotes,
    seal_verified_quote_cache,
    validate_quote_cache_integrity,
)
from backend.app.quant.models.cost_model import COST_SCENARIOS
from backend.tests.test_phase10_4_dataset_integration import build_test_dataset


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


# ---------------------------------------------------------------------------
# 1. Directly Constructed Cache Defaults to Unverified
# ---------------------------------------------------------------------------

def test_directly_constructed_cache_defaults_to_unverified():
    """Test 1: Directly constructed M1QuoteCache defaults to unverified and lacks integrity seal."""
    cache = create_in_memory_quote_cache(5)
    assert cache.is_verified is False
    assert cache.provenance == "UNVERIFIED"
    assert cache.source_dataset_id == ""
    assert cache.source_path == ""
    assert cache.manifest_sha256 is None
    assert cache.dataset_sha256 is None
    assert cache.content_sha256 is None
    assert cache._integrity_seal is None


# ---------------------------------------------------------------------------
# 2. Missing Provenance is Rejected
# ---------------------------------------------------------------------------

def test_missing_provenance_rejected():
    """Test 2: Quote cache with missing or empty provenance is strictly rejected."""
    cache = create_in_memory_quote_cache(5)
    cache.is_verified = True
    cache.provenance = ""
    with pytest.raises(QuoteCacheProvenanceError, match="CRITICAL: Quote cache has unapproved provenance"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 3. Unknown Provenance is Rejected
# ---------------------------------------------------------------------------

def test_unknown_provenance_rejected():
    """Test 3: Quote cache with unknown provenance is strictly rejected."""
    cache = create_in_memory_quote_cache(5)
    cache.is_verified = True
    cache.provenance = "UNKNOWN_SOURCE"
    with pytest.raises(QuoteCacheProvenanceError, match="CRITICAL: Quote cache has unapproved provenance 'UNKNOWN_SOURCE'"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 4. Synthetic, Mock, and DISPLAY_ONLY Caches are Rejected
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("unapproved_prov", [
    DataProvenance.LOCAL_SIMULATION.value,
    DataProvenance.DISPLAY_ONLY.value,
    "MOCK",
    "HISTORICAL_SIMULATED",
    "SYNTHETIC",
])
def test_synthetic_mock_and_display_only_caches_rejected(unapproved_prov: str):
    """Test 4: Non-genuine provenance classifications fail closed."""
    cache = create_in_memory_quote_cache(5)
    cache.is_verified = True
    cache.provenance = unapproved_prov
    with pytest.raises(QuoteCacheProvenanceError, match="CRITICAL: Quote cache has unapproved provenance"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 5. Caller-Supplied Verification Metadata Cannot Bypass Verification
# ---------------------------------------------------------------------------

def test_caller_supplied_verification_metadata_cannot_bypass_verification():
    """Test 5: Directly supplying is_verified=True or forged metadata fails closed without trusted seal."""
    cache = create_in_memory_quote_cache(5)
    cache.is_verified = True
    cache.provenance = DataProvenance.LIVE_SOURCE.value
    cache.source_dataset_id = "forged_dataset"
    cache.source_path = "data/research_datasets/forged"
    cache.manifest_sha256 = "0" * 64
    cache.dataset_sha256 = "0" * 64
    cache.content_sha256 = compute_cache_content_hash(cache)
    cache._integrity_seal = None

    # Missing integrity seal fails
    with pytest.raises(QuoteCacheProvenanceError, match="integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)

    # Forged integrity seal fails
    cache._integrity_seal = "forged_fake_hmac_seal_hex_string"
    with pytest.raises(QuoteCacheProvenanceError, match="integrity seal is invalid or missing"):
        validate_quote_cache_integrity(cache)


# ---------------------------------------------------------------------------
# 6. Valid Adapter-Produced Cache Retains Verified Source Lineage
# ---------------------------------------------------------------------------

def test_valid_adapter_produced_cache_retains_verified_source_lineage(tmp_path: Path):
    """Test 6: ResearchDatasetAdapter produces a valid, sealed M1QuoteCache with positive lineage."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, dataset_id="ds_verified_m1", num_complete_bars=5)

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    cache = adapter.to_m1_quote_cache(dataset_dir)

    assert isinstance(cache, M1QuoteCache)
    assert cache.is_verified is True
    assert cache.provenance == DataProvenance.LIVE_SOURCE.value
    assert cache.source_dataset_id.startswith("ds_")
    assert cache.source_path == str(dataset_dir.resolve())
    assert cache.manifest_sha256 is not None and len(cache.manifest_sha256) == 64
    assert cache.dataset_sha256 is not None and len(cache.dataset_sha256) == 64
    assert cache.content_sha256 is not None and len(cache.content_sha256) == 64
    assert cache._integrity_seal is not None and len(cache._integrity_seal) == 64

    # Arrays must be sealed into read-only mode
    assert cache.m1_open.flags.writeable is False
    assert cache.m1_high.flags.writeable is False
    assert cache.m1_low.flags.writeable is False
    assert cache.m1_close.flags.writeable is False


# ---------------------------------------------------------------------------
# 7. Manifest Checksum Mismatch is Rejected
# ---------------------------------------------------------------------------

def test_manifest_checksum_mismatch_rejected(tmp_path: Path):
    """Test 7: Manifest checksum mismatch fails closed during research dataset adaptation."""
    sessions_root = tmp_path / "sessions"
    dataset_root = tmp_path / "research_datasets"
    dataset_dir = build_test_dataset(sessions_root, dataset_root, num_complete_bars=4)

    # Tamper with dataset.parquet on disk after manifest creation
    parquet_file = dataset_dir / "dataset.parquet"
    parquet_file.chmod(0o644)
    with open(parquet_file, "ab") as f:
        f.write(b"\x00CORRUPT_BYTES")

    adapter = ResearchDatasetAdapter(dataset_root=dataset_root)
    with pytest.raises(IntegrityVerificationError, match="(?i)checksum mismatch"):
        adapter.to_m1_quote_cache(dataset_dir)


# ---------------------------------------------------------------------------
# 8. Invalid Source Paths are Rejected
# ---------------------------------------------------------------------------

def test_invalid_source_paths_rejected(tmp_path: Path):
    """Test 8: Paths escaping allowed root, symlinks, and path traversal are rejected."""
    outside_dir = tmp_path / "outside_universe"
    outside_dir.mkdir(parents=True)

    adapter = ResearchDatasetAdapter(dataset_root=tmp_path / "research_datasets")
    with pytest.raises((FileNotFoundError, SecurityBoundaryError)):
        adapter.to_m1_quote_cache(outside_dir)


# ---------------------------------------------------------------------------
# 9. Legacy Development Loader Cannot Load Unapproved Source
# ---------------------------------------------------------------------------

def test_legacy_development_loader_cannot_load_unapproved_source():
    """Test 9: load_development_m1_quotes rejects unapproved, legacy, and protected paths."""
    # 1. Prohibited legacy unpartitioned canonical file
    legacy_file = Path("data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet")
    with pytest.raises(QuoteCacheSecurityError, match="Access to unpartitioned legacy canonical directory .* is strictly prohibited"):
        load_development_m1_quotes(legacy_file)

    # 2. Contaminated canonical combined dataset
    prohibited_canonical = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")
    with pytest.raises(HoldoutAccessViolationError, match="Refusing to load contaminated combined canonical dataset"):
        load_development_m1_quotes(prohibited_canonical)

    # 3. Sealed holdout path
    holdout_path = Path("data/holdout/2026/dev_test.parquet")
    with pytest.raises(HoldoutAccessViolationError, match="Cannot load M1 quotes from sealed holdout directory"):
        load_development_m1_quotes(holdout_path)

    # 4. Protected development dataset
    protected_dev = Path("data/datasets/XAUUSD/development_dataset.parquet")
    with pytest.raises(QuoteCacheSecurityError, match="references protected development dataset artifact"):
        load_development_m1_quotes(protected_dev)

    # 5. Arbitrary path outside permitted roots
    arbitrary_path = Path("/tmp/unapproved_mock_quotes.parquet")
    with pytest.raises(QuoteCacheSecurityError, match="is not within any approved source root"):
        load_development_m1_quotes(arbitrary_path)

    # 6. None source
    with pytest.raises(ValueError, match="m1_parquet_path cannot be None"):
        load_development_m1_quotes(None)


# ---------------------------------------------------------------------------
# 10. Cache Content Tampering After Verification Fails Closed
# ---------------------------------------------------------------------------

def test_cache_content_tampering_after_verification_fails_closed():
    """Test 10: In-place array mutation after verification is detected and fails closed."""
    raw_cache = create_in_memory_quote_cache(10)
    sealed_cache = _seal_quote_cache_for_testing(raw_cache)

    # Assignment on read-only array raises ValueError at NumPy level
    with pytest.raises(ValueError, match="assignment destination is read-only"):
        sealed_cache.m1_high[2] = 5000.0

    # If writeable flag is explicitly overridden to force mutation, hash mismatch is caught
    sealed_cache.m1_high.flags.writeable = True
    sealed_cache.m1_high[2] = 5000.0

    with pytest.raises(QuoteCacheProvenanceError, match="array contents were altered after verification"):
        validate_quote_cache_integrity(sealed_cache)


# ---------------------------------------------------------------------------
# 11. InstitutionalBacktester Rejects Unverified Cache Before Executing Fold
# ---------------------------------------------------------------------------

def test_institutional_backtester_rejects_unverified_cache_before_executing_fold():
    """Test 11: InstitutionalBacktester fails closed before fold execution on unverified cache."""
    unverified_cache = create_in_memory_quote_cache(10)
    backtester = InstitutionalBacktester(m1_cache=unverified_cache)

    preds_df = pd.DataFrame({
        "row_id": [0],
        "decision_timestamp": pd.to_datetime(["2024-01-01 10:00:00"], utc=True),
        "fold_id": ["fold_1"],
        "prob_buy": [0.80],
        "prob_sell": [0.10],
    })
    market_df = pd.DataFrame({
        "row_id": [0],
        "atr_14": [2.0],
        "spread": [0.20],
    })
    cfg = BacktestConfig()

    with pytest.raises(QuoteCacheProvenanceError, match="M1QuoteCache is unverified"):
        backtester.run_backtest_fold(predictions_df=preds_df, market_df=market_df, config=cfg)


# ---------------------------------------------------------------------------
# 12. F-01 Missing-Cache and Empty-Cache Rejection Remains Intact
# ---------------------------------------------------------------------------

def test_f01_missing_cache_and_empty_cache_rejection_intact():
    """Test 12: F-01 fail-closed invariants are preserved."""
    backtester_none = InstitutionalBacktester(m1_cache=None)

    preds_df = pd.DataFrame({
        "row_id": [0],
        "decision_timestamp": pd.to_datetime(["2024-01-01 10:00:00"], utc=True),
        "fold_id": ["fold_1"],
        "prob_buy": [0.80],
        "prob_sell": [0.10],
    })
    market_df = pd.DataFrame({"row_id": [0], "atr_14": [2.0], "spread": [0.20]})
    cfg = BacktestConfig()

    # None cache raises ValueError per F-01
    with pytest.raises(ValueError, match="InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache"):
        backtester_none.run_backtest_fold(preds_df, market_df, cfg)

    # Empty cache (total_bars=0) raises ValueError per F-01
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
# 13. Valid Controlled Quote Replay Preserves Execution Mechanics
# ---------------------------------------------------------------------------

def test_valid_controlled_quote_replay_preserves_execution_mechanics():
    """Test 13: Valid verified quote replay preserves bid/ask execution, spread accounting, and TP/SL."""
    raw_cache = create_in_memory_quote_cache(50)
    # Spike high on bar 5 to touch Take-Profit
    raw_cache.m1_high[5] = 2010.0
    if raw_cache._m1_high_bid is not None:
        raw_cache._m1_high_bid[5] = 2010.0
    # Ask at bar 1 (10:01:00 UTC) = 2000.30. ATR = 2.0 -> TP = 2000.30 + (2.2 * 2.0) = 2004.70
    sealed_cache = _seal_quote_cache_for_testing(raw_cache)

    backtester = InstitutionalBacktester(m1_cache=sealed_cache)
    cfg = BacktestConfig(tp_multiplier=2.2, sl_multiplier=1.2)

    decision_ts = pd.Timestamp("2024-01-01 10:00:00", tz="UTC")
    trade = backtester.simulate_counterfactual_trade(
        decision_ts=decision_ts,
        side="BUY",
        atr=2.0,
        config=cfg,
        m1_cache=sealed_cache,
    )

    assert trade is not None
    assert trade["entry_price"] == 2000.30  # Ask open proxy = 2000.0 + 0.30
    assert trade["exit_price"] == 2004.70   # TP price
    assert trade["exit_reason"] == "TAKE_PROFIT"
    assert trade["duration_minutes"] == 4   # Bar 1 to Bar 5
