import pytest
import pandas as pd
import numpy as np
from pathlib import Path
from backend.app.core.instruments import get_instrument_spec
from backend.app.quant.data.dukascopy_adapter import DukascopyGoldAdapter


def test_instrument_specification_gold():
    """Verify XAUUSD instrument specification properties."""
    spec = get_instrument_spec("XAUUSD")
    assert spec.symbol == "XAUUSD"
    assert spec.product_type == "SPOT_METAL"
    assert spec.contract_size == 100.0  # 100 troy oz
    assert spec.pip_size == 0.10       # 10 cents
    assert spec.tick_size == 0.01      # 1 cent
    assert spec.min_volume == 0.01     # 1 troy oz micro-lot
    assert spec.margin_ratio == 0.05   # 1:20 leverage
    assert spec.min_stop_distance_usd == 1.50


def test_process_and_validate_quotes():
    """Verify OHLC integrity, bid/ask spread calculation, and anomaly detection."""
    adapter = DukascopyGoldAdapter(storage_root="./data")
    
    # Create mock raw M1 dataframe with 1 corrupt row and 1 valid row
    mock_data = {
        "timestamp": [1714521600000, 1714521660000], # 2 minutes
        "open": [2300.0, 2302.0],
        "high": [2305.0, 2301.0], # Second row has High < Open (corrupt!)
        "low": [2298.0, 2299.0],
        "close": [2303.0, 2300.0],
        "volume": [10.5, 8.2]
    }
    df_raw = pd.DataFrame(mock_data)
    test_csv = Path("./data/raw/dukascopy/XAUUSD/M1/mock_bid.csv")
    df_raw.to_csv(test_csv, index=False)

    df_clean, report = adapter.process_and_merge_quotes(test_csv)
    
    # Corrupt row must be detected and removed
    assert report["corrupt_rows_detected"] == 1
    assert len(df_clean) == 1
    assert df_clean["close"].iloc[0] == 2303.125 or df_clean["close"].iloc[0] == 2303.0
    assert df_clean["spread"].iloc[0] >= 0.0

    # Cleanup
    if test_csv.exists():
        test_csv.unlink()


def test_resampling_zero_lookahead(tmp_path):
    """Verify that M5 resampling timestamps use right-closed convention."""
    adapter = DukascopyGoldAdapter(storage_root=str(tmp_path))
    
    # 5 minutes of M1 bars covering 14:00 to 14:04
    timestamps = pd.date_range("2024-05-01 14:00:00", periods=5, freq="1min", tz="UTC")
    df_m1 = pd.DataFrame({
        "timestamp": timestamps,
        "symbol": "XAUUSD",
        "open": [2300.0, 2301.0, 2302.0, 2301.5, 2303.0],
        "high": [2302.0, 2303.0, 2304.0, 2303.5, 2305.0],
        "low": [2299.0, 2300.5, 2301.0, 2300.0, 2302.0],
        "close": [2301.0, 2302.0, 2301.5, 2303.0, 2304.5],
        "volume": [10.0, 15.0, 12.0, 8.0, 20.0],
        "bid": [2300.9, 2301.9, 2301.4, 2302.9, 2304.4],
        "ask": [2301.1, 2302.1, 2301.6, 2303.1, 2304.6],
        "spread": [0.20, 0.20, 0.20, 0.20, 0.20],
        "data_source": "dukascopy"
    })

    resampled_dict = adapter.resample_timeframes(df_m1, timeframes=("M5",))
    df_m5 = pd.read_parquet(resampled_dict["M5"])

    assert len(df_m5) == 1
    # Right-closed label: bar ending at 14:05 has timestamp 14:05:00
    assert df_m5["timestamp"].iloc[0] == pd.Timestamp("2024-05-01 14:05:00", tz="UTC")
    assert df_m5["open"].iloc[0] == 2300.0  # Open of first minute
    assert df_m5["high"].iloc[0] == 2305.0  # Max high across 5 minutes
    assert df_m5["low"].iloc[0] == 2299.0   # Min low across 5 minutes
    assert df_m5["close"].iloc[0] == 2304.5 # Close of last minute
    assert df_m5["volume"].iloc[0] == 65.0  # Sum of volume


def test_parquet_loading_and_shape():
    """Verify that the development-only M1 Parquet dataset loads correctly."""
    m1_path = Path("./data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet")
    assert m1_path.exists()
    df = pd.read_parquet(m1_path)
    assert len(df) > 1000
    assert "close" in df.columns
    assert "spread" in df.columns
    assert df["close"].mean() > 2000.0  # Realistic Gold price level ($2000+/oz)
