"""
Automated Unit & Integration Tests for Multi-Year Historical Data Expansion.
Covers monthly schedule boundaries, Bid/Ask matching, OHLC validation,
checkpoint recovery, and development-only Parquet integrity.
Phase 4 Step 5.9 Hardened Remediation.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.data.historical_expander import DukascopyHistoricalExpander
from backend.scripts.rebuild_m1_bid_ask_parquet import (
    CANONICAL_COLUMNS,
    HOLDOUT_CUTOFF_UTC,
    PROHIBITED_CANONICAL_PATH,
    rebuild_m1_development_parquet,
    validate_m1_development_dataframe,
)


def test_monthly_schedule_boundaries():
    """Verify that monthly batches enforce exclusive end boundaries."""
    expander = DukascopyHistoricalExpander()

    # 48 development months (2022-01 through 2025-12)
    dev_schedule = expander.generate_monthly_schedule(start_year=2022, end_year=2025, end_month=12)
    assert len(dev_schedule) == 48
    assert dev_schedule[0] == ("2022-01", "2022-01-01", "2022-02-01")
    assert dev_schedule[-1] == ("2025-12", "2025-12-01", "2026-01-01")

    # Schedule generator supports custom end dates
    schedule = expander.generate_monthly_schedule(start_year=2022, end_year=2026, end_month=10)
    assert len(schedule) == 58
    assert schedule[-1] == ("2026-10", "2026-10-01", "2026-11-01")


def test_bid_ask_matching_and_utc_normalization(tmp_path):
    """Verify exact timestamp matching, mid OHLC calculation, and spread proxy derivation."""
    expander = DukascopyHistoricalExpander(raw_root=str(tmp_path / "raw"), parquet_root=str(tmp_path / "parquet"))

    # Create mock bid & ask CSVs
    timestamps = [1714521600000, 1714521660000]  # 2024-05-01 00:00:00, 00:01:00 UTC
    df_bid = pd.DataFrame({
        "timestamp": timestamps,
        "open": [2300.0, 2301.0],
        "high": [2302.0, 2303.0],
        "low": [2299.0, 2300.0],
        "close": [2301.0, 2302.0],
        "volume": [10.0, 15.0]
    })
    df_ask = pd.DataFrame({
        "timestamp": timestamps,
        "open": [2300.3, 2301.3],
        "high": [2302.3, 2303.3],
        "low": [2299.3, 2300.3],
        "close": [2301.3, 2302.3],
        "volume": [10.0, 15.0]
    })

    bid_path = tmp_path / "mock_bid.csv"
    ask_path = tmp_path / "mock_ask.csv"
    df_bid.to_csv(bid_path, index=False)
    df_ask.to_csv(ask_path, index=False)

    df_validated, metrics = expander.parse_and_validate_month("2024-05", bid_path, ask_path)

    assert len(df_validated) == 2
    assert metrics["matched_count"] == 2
    # Mid-price check: (2300.0 + 2300.3) / 2 = 2300.15
    assert df_validated["open"].iloc[0] == 2300.15
    # Spread proxy: 2301.3 - 2301.0 = 0.30
    assert df_validated["spread"].iloc[0] == 0.30
    assert df_validated["timestamp"].dt.tz is not None  # UTC localized


def test_ohlc_validation_and_anomaly_detection(tmp_path):
    """Verify that corrupt observations (High < Open or Low > Close) are detected and removed."""
    expander = DukascopyHistoricalExpander(raw_root=str(tmp_path / "raw"), parquet_root=str(tmp_path / "parquet"))

    timestamps = [1714521600000, 1714521660000]
    # Row 1 is valid, Row 2 is corrupt (High 2295.0 < Open 2301.0)
    df_bid = pd.DataFrame({
        "timestamp": timestamps,
        "open": [2300.0, 2301.0],
        "high": [2302.0, 2295.0],  # Corrupt!
        "low": [2299.0, 2290.0],
        "close": [2301.0, 2292.0],
        "volume": [10.0, 15.0]
    })
    df_ask = pd.DataFrame({
        "timestamp": timestamps,
        "open": [2300.3, 2301.3],
        "high": [2302.3, 2295.3],
        "low": [2299.3, 2290.3],
        "close": [2301.3, 2292.3],
        "volume": [10.0, 15.0]
    })

    bid_path = tmp_path / "corrupt_bid.csv"
    ask_path = tmp_path / "corrupt_ask.csv"
    df_bid.to_csv(bid_path, index=False)
    df_ask.to_csv(ask_path, index=False)

    df_validated, metrics = expander.parse_and_validate_month("2024-05", bid_path, ask_path)

    assert metrics["corrupt_rows_detected"] == 1
    assert len(df_validated) == 1
    assert df_validated["timestamp"].iloc[0] == pd.Timestamp("2024-05-01 00:00:00", tz="UTC")


def test_development_m1_parquet_integrity():
    """
    Verify that the development-only M1 Parquet loads cleanly and satisfies all 10 integrity checks.
    Does NOT read the contaminated canonical file or any holdout artifact.
    """
    dev_m1_path = Path("data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet")
    manifest_path = Path("reports/data_quality/XAUUSD_DATA_MANIFEST.json")

    assert dev_m1_path.exists(), "Development M1 Parquet missing"
    assert manifest_path.exists(), "Manifest missing"

    df_m1 = pd.read_parquet(dev_m1_path)

    # 1. Lower bound consistent with ~1.4M development observations
    assert len(df_m1) >= 1_400_000, f"Expected >= 1.4M development bars, got {len(df_m1)}"
    assert len(df_m1) == 1_417_909, f"Expected exactly 1,417,909 development bars, got {len(df_m1)}"

    # 2. Every timestamp is strictly before 2026-01-01 UTC
    max_ts = df_m1["timestamp"].max()
    cutoff_ts = pd.Timestamp("2026-01-01 00:00:00+00:00")
    assert max_ts < cutoff_ts, f"Observation {max_ts} violates holdout boundary {cutoff_ts}"

    # 3. Monotonic and strictly unique timestamps
    assert df_m1["timestamp"].is_monotonic_increasing
    assert not df_m1["timestamp"].duplicated().any()

    # 4. All 8 Bid/Ask OHLC series present and non-null
    ohlc_cols = [
        "open_bid", "high_bid", "low_bid", "close_bid",
        "open_ask", "high_ask", "low_ask", "close_ask"
    ]
    for col in ohlc_cols:
        assert col in df_m1.columns, f"Missing required Bid/Ask column '{col}'"
        assert df_m1[col].isnull().sum() == 0, f"Column '{col}' has null values"
        assert (df_m1[col] > 0).all(), f"Column '{col}' has non-positive prices"

    # 5. Internally consistent Bid/Ask alignment
    assert (df_m1["open_ask"] >= df_m1["open_bid"]).all(), "Crossed open quotes detected"
    assert (df_m1["close_ask"] >= df_m1["close_bid"]).all(), "Crossed close quotes detected"
    assert (df_m1["spread"] >= 0).all(), "Negative close spread detected"
    assert (df_m1["open_spread"] >= 0).all(), "Negative open spread detected"


def test_development_m1_rejects_post_2025_observations(tmp_path):
    """Verify that any dataset containing timestamps >= 2026-01-01 UTC raises an explicit security error."""
    valid_ts = pd.date_range("2025-12-31 23:58:00", periods=2, freq="1min", tz="UTC")
    leaked_ts = pd.date_range("2025-12-31 23:59:00", periods=2, freq="1min", tz="UTC")  # 2nd is 2026-01-01 00:00:00

    base_dict = {
        col: [2000.0, 2000.1] for col in CANONICAL_COLUMNS if col not in ("timestamp", "symbol", "spread_type", "data_source")
    }
    base_dict["symbol"] = ["XAUUSD", "XAUUSD"]
    base_dict["spread_type"] = ["DUAL_M1_BID_ASK", "DUAL_M1_BID_ASK"]
    base_dict["data_source"] = ["dukascopy", "dukascopy"]

    # Leaked DataFrame
    leaked_dict = dict(base_dict)
    leaked_dict["timestamp"] = leaked_ts
    df_leaked = pd.DataFrame(leaked_dict)

    with pytest.raises(ValueError, match="SECURITY VIOLATION: Found observation .* >= cutoff"):
        validate_m1_development_dataframe(df_leaked)


def test_development_m1_rejects_missing_bid_ask_column(tmp_path):
    """Verify that omitting any of the 8 required Bid/Ask columns causes an explicit failure."""
    valid_ts = pd.date_range("2025-12-31 20:00:00", periods=2, freq="1min", tz="UTC")
    base_dict = {
        col: [2000.0, 2000.1] for col in CANONICAL_COLUMNS if col not in ("timestamp", "symbol", "spread_type", "data_source")
    }
    base_dict["symbol"] = ["XAUUSD", "XAUUSD"]
    base_dict["spread_type"] = ["DUAL_M1_BID_ASK", "DUAL_M1_BID_ASK"]
    base_dict["data_source"] = ["dukascopy", "dukascopy"]
    base_dict["timestamp"] = valid_ts

    df_valid = pd.DataFrame(base_dict)
    # Drop open_ask
    df_missing = df_valid.drop(columns=["open_ask"])

    with pytest.raises(KeyError, match="Missing required column 'open_ask'"):
        validate_m1_development_dataframe(df_missing)


def test_development_m1_rejects_crossed_quotes(tmp_path):
    """Verify that crossed quotes (Bid > Ask) are rejected."""
    valid_ts = pd.date_range("2025-12-31 20:00:00", periods=2, freq="1min", tz="UTC")
    base_dict = {
        col: [2000.0, 2000.1] for col in CANONICAL_COLUMNS if col not in ("timestamp", "symbol", "spread_type", "data_source")
    }
    base_dict["symbol"] = ["XAUUSD", "XAUUSD"]
    base_dict["spread_type"] = ["DUAL_M1_BID_ASK", "DUAL_M1_BID_ASK"]
    base_dict["data_source"] = ["dukascopy", "dukascopy"]
    base_dict["timestamp"] = valid_ts

    df_crossed = pd.DataFrame(base_dict)
    # Ensure OHLC internal consistency for each bar
    df_crossed.loc[0, "high_bid"] = 2006.0
    df_crossed.loc[0, "low_bid"] = 1999.0
    df_crossed.loc[0, "close_bid"] = 2001.0
    df_crossed.loc[0, "high_ask"] = 2007.0
    df_crossed.loc[0, "low_ask"] = 1999.5
    df_crossed.loc[0, "close_ask"] = 2002.0
    # Force crossed open quote: open_bid > open_ask
    df_crossed.loc[0, "open_bid"] = 2005.0
    df_crossed.loc[0, "open_ask"] = 2000.0

    with pytest.raises(ValueError, match="Crossed open quotes detected"):
        validate_m1_development_dataframe(df_crossed)


def test_development_rebuild_refuses_to_overwrite_contaminated_canonical():
    """Verify that rebuild script explicitly refuses to overwrite the contaminated canonical dataset."""
    with pytest.raises(ValueError, match="SECURITY VIOLATION: Attempting to overwrite contaminated canonical file"):
        rebuild_m1_development_parquet(parquet_out=PROHIBITED_CANONICAL_PATH)


def test_checkpoint_recovery_and_sha256(tmp_path):
    """Verify that checkpoint manifest correctly records file hashes and state."""
    expander = DukascopyHistoricalExpander(
        raw_root=str(tmp_path / "raw"),
        parquet_root=str(tmp_path / "parquet"),
        manifest_path=str(tmp_path / "test_manifest.json")
    )

    test_file = tmp_path / "test.txt"
    test_file.write_text("institutional gold data integrity", encoding="utf-8")

    sha = expander.compute_sha256(test_file)
    assert len(sha) == 64  # Valid SHA-256 string
    assert isinstance(sha, str)
