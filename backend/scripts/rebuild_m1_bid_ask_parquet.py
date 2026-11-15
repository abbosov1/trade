#!/usr/bin/env python3
"""
Rebuild Canonical M1 Parquet with Full Dual Bid/Ask OHLC.
Phase 4 Step 5.6 Execution Price Remediation.

Processes all 48 development monthly batches (2022-01 through 2025-12) from
data/raw/dukascopy/XAUUSD/M1/BID/ and ASK/ into data/parquet/XAUUSD/XAUUSD_M1.parquet.
Preserves all 8 independent Bid/Ask series alongside midpoints and backward-compatible fields.
"""

from pathlib import Path
import logging
import sys
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("rebuild_m1_bid_ask")


def rebuild_m1_parquet() -> Path:
    raw_bid_dir = Path("data/raw/dukascopy/XAUUSD/M1/BID")
    raw_ask_dir = Path("data/raw/dukascopy/XAUUSD/M1/ASK")
    parquet_out = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")

    # Discover development monthly files (2022-01 through 2025-12)
    dev_years = [str(y) for y in range(2022, 2026)]
    bid_files = sorted([f for f in raw_bid_dir.glob("*.csv") if any(y in f.name for y in dev_years)])
    ask_files = sorted([f for f in raw_ask_dir.glob("*.csv") if any(y in f.name for y in dev_years)])

    logger.info(f"Discovered {len(bid_files)} BID and {len(ask_files)} ASK dev files (2022-2025).")
    if len(bid_files) != 48 or len(ask_files) != 48:
        raise ValueError(f"Expected 48 monthly files each, found {len(bid_files)} bid and {len(ask_files)} ask.")

    monthly_dfs = []
    total_raw_rows = 0

    for bf, af in zip(bid_files, ask_files):
        b_key = bf.name.replace("xauusd-m1-bid-", "").replace(".csv", "")
        a_key = af.name.replace("xauusd-m1-ask-", "").replace(".csv", "")
        if b_key != a_key:
            raise ValueError(f"Filename mismatch: {bf.name} vs {af.name}")

        df_b = pd.read_csv(bf)
        df_a = pd.read_csv(af)

        # Normalize column names
        df_b.columns = [c.lower() for c in df_b.columns]
        df_a.columns = [c.lower() for c in df_a.columns]

        # Convert timestamps
        df_b["timestamp"] = pd.to_datetime(df_b["timestamp"], unit="ms", utc=True)
        df_a["timestamp"] = pd.to_datetime(df_a["timestamp"], unit="ms", utc=True)

        df_b = df_b.rename(columns={
            "open": "open_bid",
            "high": "high_bid",
            "low": "low_bid",
            "close": "close_bid",
            "volume": "volume_bid"
        })
        df_a = df_a.rename(columns={
            "open": "open_ask",
            "high": "high_ask",
            "low": "low_ask",
            "close": "close_ask",
            "volume": "volume_ask"
        })

        merged = pd.merge(
            df_b[["timestamp", "open_bid", "high_bid", "low_bid", "close_bid", "volume_bid"]],
            df_a[["timestamp", "open_ask", "high_ask", "low_ask", "close_ask", "volume_ask"]],
            on="timestamp",
            how="inner"
        )

        # Compute midpoints
        merged["open"] = np.round((merged["open_bid"] + merged["open_ask"]) / 2.0, 3)
        merged["high"] = np.round((merged["high_bid"] + merged["high_ask"]) / 2.0, 3)
        merged["low"] = np.round((merged["low_bid"] + merged["low_ask"]) / 2.0, 3)
        merged["close"] = np.round((merged["close_bid"] + merged["close_ask"]) / 2.0, 3)
        merged["volume"] = merged["volume_bid"] + merged.get("volume_ask", 0.0)

        # Backward compatibility and spread fields
        merged["bid"] = merged["close_bid"]
        merged["ask"] = merged["close_ask"]
        merged["spread"] = np.round(merged["close_ask"] - merged["close_bid"], 3)
        merged["open_spread"] = np.round(merged["open_ask"] - merged["open_bid"], 3)
        merged["spread_type"] = "DUAL_M1_BID_ASK"
        merged["symbol"] = "XAUUSD"
        merged["data_source"] = "dukascopy"

        monthly_dfs.append(merged)
        total_raw_rows += len(merged)

    logger.info(f"Loaded and merged {len(monthly_dfs)} months. Total rows: {total_raw_rows:,}")
    dev_df = pd.concat(monthly_dfs, ignore_index=True)
    dev_df = dev_df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    logger.info(f"Consolidated dev M1 rows: {len(dev_df):,} (from {dev_df['timestamp'].iloc[0]} to {dev_df['timestamp'].iloc[-1]})")

    # Read existing 2026 holdout rows to preserve overall table continuity without touching raw 2026 files
    df_existing = pd.read_parquet(parquet_out)
    holdout_existing = df_existing[df_existing["timestamp"] >= "2026-01-01"].copy()
    logger.info(f"Existing 2026 holdout rows preserved: {len(holdout_existing):,}")

    # Ensure holdout rows have all columns populated
    holdout_existing["open_bid"] = holdout_existing.get("open_bid", holdout_existing["bid"])
    holdout_existing["high_bid"] = holdout_existing.get("high_bid", holdout_existing["bid"])
    holdout_existing["low_bid"] = holdout_existing.get("low_bid", holdout_existing["bid"])
    holdout_existing["close_bid"] = holdout_existing["bid"]
    holdout_existing["open_ask"] = holdout_existing.get("open_ask", holdout_existing["ask"])
    holdout_existing["high_ask"] = holdout_existing.get("high_ask", holdout_existing["ask"])
    holdout_existing["low_ask"] = holdout_existing.get("low_ask", holdout_existing["ask"])
    holdout_existing["close_ask"] = holdout_existing["ask"]
    holdout_existing["open_spread"] = holdout_existing.get("open_spread", holdout_existing["spread"])
    holdout_existing["spread_type"] = "DUAL_M1_BID_ASK"

    canonical_cols = [
        "timestamp", "symbol",
        "open", "high", "low", "close", "volume",
        "open_bid", "high_bid", "low_bid", "close_bid",
        "open_ask", "high_ask", "low_ask", "close_ask",
        "bid", "ask", "spread", "open_spread",
        "spread_type", "data_source"
    ]

    dev_df = dev_df[canonical_cols]
    holdout_existing = holdout_existing[canonical_cols]

    full_m1 = pd.concat([dev_df, holdout_existing], ignore_index=True)
    full_m1 = full_m1.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)

    # Integrity assertions
    assert len(full_m1) > 1_500_000, f"Expected > 1.5M rows, got {len(full_m1)}"
    assert full_m1["timestamp"].is_monotonic_increasing, "Timestamps not monotonic"
    for col in canonical_cols:
        null_count = full_m1[col].isnull().sum()
        assert null_count == 0, f"Column '{col}' has {null_count} nulls"

    # Save to parquet
    table = pa.Table.from_pandas(full_m1)
    pq.write_table(table, parquet_out, compression="zstd")
    logger.info(f"Successfully saved updated canonical M1 Parquet: {parquet_out} ({len(full_m1):,} rows, {parquet_out.stat().st_size / (1024*1024):.2f} MB)")
    return parquet_out


if __name__ == "__main__":
    rebuild_m1_parquet()
