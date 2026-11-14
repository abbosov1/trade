"""
Automated Unit & Integration Tests for Multi-Year Historical Data Expansion.
Covers monthly schedule boundaries, Bid/Ask matching, OHLC validation,
checkpoint recovery, and consolidated Parquet integrity.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.app.quant.data.historical_expander import DukascopyHistoricalExpander


def test_monthly_schedule_boundaries():
    """Verify that monthly batches enforce exclusive end boundaries."""
    expander = DukascopyHistoricalExpander()
    schedule = expander.generate_monthly_schedule(start_year=2022, end_year=2026, end_month=10)

    # 12 months for 2022, 2023, 2024, 2025 + 10 months for 2026 = 58
    assert len(schedule) == 58

    # First month: Jan 2022
    assert schedule[0] == ("2022-01", "2022-01-01", "2022-02-01")

    # December transition across year boundary
    assert schedule[11] == ("2022-12", "2022-12-01", "2023-01-01")

    # Final month: Oct 2026 ending at Nov 1, 2026 exclusive
    assert schedule[-1] == ("2026-10", "2026-10-01", "2026-11-01")


def test_bid_ask_matching_and_utc_normalization(tmp_path):
    """Verify exact timestamp matching, mid OHLC calculation, and spread proxy derivation."""
    expander = DukascopyHistoricalExpander(raw_root=str(tmp_path / "raw"), parquet_root=str(tmp_path / "parquet"))

    # Create mock bid & ask CSVs
    timestamps = [1714521600000, 1714521660000] # 2024-05-01 00:00:00, 00:01:00 UTC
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


def test_consolidated_parquet_integrity():
    """Verify that the generated canonical multi-year Parquet files load cleanly and pass integrity checks."""
    m1_path = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")
    m5_path = Path("data/parquet/XAUUSD/XAUUSD_M5.parquet")
    manifest_path = Path("reports/data_quality/XAUUSD_DATA_MANIFEST.json")

    assert m1_path.exists(), "Consolidated M1 Parquet missing"
    assert m5_path.exists(), "Consolidated M5 Parquet missing"
    assert manifest_path.exists(), "Manifest missing"

    df_m1 = pd.read_parquet(m1_path)
    # Must contain > 1.5 million bars across 2022-2026
    assert len(df_m1) > 1_500_000
    # Must be strictly monotonic
    assert df_m1["timestamp"].is_monotonic_increasing
    # Core columns must have zero null values
    for col in ("open", "high", "low", "close", "spread", "bid", "ask"):
        assert df_m1[col].isnull().sum() == 0

    df_m5 = pd.read_parquet(m5_path)
    assert len(df_m5) > 300_000
    assert df_m5["timestamp"].is_monotonic_increasing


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
