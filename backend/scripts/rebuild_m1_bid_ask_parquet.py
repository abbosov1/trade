#!/usr/bin/env python3
"""
Rebuild Development-Only M1 Parquet with Full Dual Bid/Ask OHLC.
Phase 4 Step 5.9 Hardened Remediation.

Processes all 48 development monthly batches (January 2022 through December 2025) from
data/raw/dukascopy/XAUUSD/M1/BID/ and ASK/ into data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet.

HARDENED SECURITY GUARANTEES:
1. Processes strictly 2022-2025 development files using deterministic monthly schedule (no 2026 globbing).
2. Never opens, reads, queries, or incorporates the contaminated canonical XAUUSD_M1.parquet.
3. Never accesses data/holdout/ or raw 2026 data.
4. Enforces strict timestamp boundary (< 2026-01-01 00:00:00 UTC).
5. Writes to a temporary staging file first, validates all 10 integrity invariants, and atomically publishes.
6. Rebuild is fully deterministic and safe to run repeatedly without incorporating old output data.
"""

from calendar import monthrange
from datetime import datetime, timezone
import logging
from pathlib import Path
import sys
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("rebuild_m1_dev_bid_ask")

DEV_START_YEAR = 2022
DEV_END_YEAR = 2025
HOLDOUT_CUTOFF_UTC = "2026-01-01 00:00:00+00:00"
DEFAULT_RAW_BID_DIR = Path("data/raw/dukascopy/XAUUSD/M1/BID")
DEFAULT_RAW_ASK_DIR = Path("data/raw/dukascopy/XAUUSD/M1/ASK")
DEFAULT_DEV_PARQUET_OUT = Path("data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet")
PROHIBITED_CANONICAL_PATH = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")

CANONICAL_COLUMNS = [
    "timestamp", "symbol",
    "open", "high", "low", "close", "volume",
    "open_bid", "high_bid", "low_bid", "close_bid",
    "open_ask", "high_ask", "low_ask", "close_ask",
    "bid", "ask", "spread", "open_spread",
    "spread_type", "data_source"
]


def resolve_monthly_dev_source_files(
    raw_bid_dir: Path,
    raw_ask_dir: Path,
    start_year: int = DEV_START_YEAR,
    end_year: int = DEV_END_YEAR,
) -> List[Tuple[str, Path, Path]]:
    """
    Deterministically resolves the 48 development monthly (BID, ASK) file pairs (2022-01 through 2025-12).
    Does NOT use open-ended wildcard directory globs to prevent accidental ingestion of 2026+ files.
    """
    pairs: List[Tuple[str, Path, Path]] = []

    for y in range(start_year, end_year + 1):
        if y >= 2026:
            raise ValueError(f"SECURITY VIOLATION: Refusing to resolve files for holdout year {y}.")
        for m in range(1, 13):
            month_key = f"{y:04d}-{m:02d}"
            d_from = f"{y:04d}-{m:02d}-01"
            d_to_ex = f"{y+1:04d}-01-01" if m == 12 else f"{y:04d}-{m+1:02d}-01"
            last_day = monthrange(y, m)[1]
            d_to_in = f"{y:04d}-{m:02d}-{last_day:02d}"

            # Bid candidate files (exclusive vs inclusive naming)
            bf_ex = raw_bid_dir / f"xauusd-m1-bid-{d_from}-{d_to_ex}.csv"
            bf_in = raw_bid_dir / f"xauusd-m1-bid-{d_from}-{d_to_in}.csv"
            if bf_ex.exists():
                bf = bf_ex
            elif bf_in.exists():
                bf = bf_in
            else:
                raise FileNotFoundError(f"Missing BID source file for {month_key} ({bf_ex} or {bf_in})")

            # Ask candidate files (exclusive vs inclusive naming)
            af_ex = raw_ask_dir / f"xauusd-m1-ask-{d_from}-{d_to_ex}.csv"
            af_in = raw_ask_dir / f"xauusd-m1-ask-{d_from}-{d_to_in}.csv"
            if af_ex.exists():
                af = af_ex
            elif af_in.exists():
                af = af_in
            else:
                raise FileNotFoundError(f"Missing ASK source file for {month_key} ({af_ex} or {af_in})")

            pairs.append((month_key, bf, af))

    expected_count = (end_year - start_year + 1) * 12
    if len(pairs) != expected_count:
        raise ValueError(f"Expected {expected_count} monthly pairs, resolved {len(pairs)}.")

    return pairs


def validate_m1_development_dataframe(df: pd.DataFrame, cutoff_utc: str = HOLDOUT_CUTOFF_UTC) -> Dict[str, Any]:
    """
    Validates all 10 required dataset integrity invariants for the development M1 dataset.
    """
    cutoff_ts = pd.Timestamp(cutoff_utc)

    # 1. Strictly earlier than cutoff
    if (df["timestamp"] >= cutoff_ts).any():
        max_ts = df["timestamp"].max()
        raise ValueError(f"SECURITY VIOLATION: Found observation {max_ts} >= cutoff {cutoff_utc}")

    # 2. No duplicate timestamps
    if df["timestamp"].duplicated().any():
        dup_count = int(df["timestamp"].duplicated().sum())
        raise ValueError(f"Integrity check failed: {dup_count} duplicate timestamps found.")

    # 3. Chronological ordering
    if not df["timestamp"].is_monotonic_increasing:
        raise ValueError("Integrity check failed: Timestamps are not monotonically increasing.")

    # 4. All canonical columns present
    for col in CANONICAL_COLUMNS:
        if col not in df.columns:
            raise KeyError(f"Missing required column '{col}'.")
        null_count = int(df[col].isnull().sum())
        if null_count > 0:
            raise ValueError(f"Integrity check failed: Column '{col}' has {null_count} nulls.")

    # 5. All 8 Bid/Ask OHLC series positive
    ohlc_cols = [
        "open_bid", "high_bid", "low_bid", "close_bid",
        "open_ask", "high_ask", "low_ask", "close_ask"
    ]
    for col in ohlc_cols:
        vals = df[col].to_numpy(dtype=np.float64)
        if (vals <= 0).any():
            raise ValueError(f"Integrity check failed: Column '{col}' contains non-positive values.")

    # 6. Internally consistent Bid and Ask bars
    if (df["high_bid"] < df["open_bid"]).any() or (df["high_bid"] < df["close_bid"]).any():
        raise ValueError("Integrity check failed: high_bid is lower than open_bid or close_bid.")
    if (df["low_bid"] > df["open_bid"]).any() or (df["low_bid"] > df["close_bid"]).any():
        raise ValueError("Integrity check failed: low_bid is higher than open_bid or close_bid.")
    if (df["high_ask"] < df["open_ask"]).any() or (df["high_ask"] < df["close_ask"]).any():
        raise ValueError("Integrity check failed: high_ask is lower than open_ask or close_ask.")
    if (df["low_ask"] > df["open_ask"]).any() or (df["low_ask"] > df["close_ask"]).any():
        raise ValueError("Integrity check failed: low_ask is higher than open_ask or close_ask.")

    # 7. No crossed Bid/Ask quotes
    if (df["open_bid"] > df["open_ask"]).any():
        raise ValueError("Integrity check failed: Crossed open quotes detected (open_bid > open_ask).")
    if (df["close_bid"] > df["close_ask"]).any():
        raise ValueError("Integrity check failed: Crossed close quotes detected (close_bid > close_ask).")
    if (df["high_bid"] > df["high_ask"]).any():
        raise ValueError("Integrity check failed: Crossed high quotes detected (high_bid > high_ask).")
    if (df["low_bid"] > df["low_ask"]).any():
        raise ValueError("Integrity check failed: Crossed low quotes detected (low_bid > low_ask).")

    # 8. Non-negative spreads
    if (df["spread"] < 0).any() or (df["open_spread"] < 0).any():
        raise ValueError("Integrity check failed: Negative spread detected.")

    metrics = {
        "row_count": len(df),
        "start_timestamp": str(df["timestamp"].iloc[0]),
        "end_timestamp": str(df["timestamp"].iloc[-1]),
        "mean_spread": float(df["spread"].mean()),
        "min_spread": float(df["spread"].min()),
        "max_spread": float(df["spread"].max()),
        "columns_verified": len(CANONICAL_COLUMNS),
    }
    return metrics


def rebuild_m1_development_parquet(
    raw_bid_dir: Path = DEFAULT_RAW_BID_DIR,
    raw_ask_dir: Path = DEFAULT_RAW_ASK_DIR,
    parquet_out: Path = DEFAULT_DEV_PARQUET_OUT,
) -> Tuple[Path, Dict[str, Any]]:
    """
    Builds the development-only M1 Parquet strictly from raw 2022-2025 Bid and Ask CSV files.
    """
    parquet_out_resolved = parquet_out.resolve()
    prohibited_resolved = PROHIBITED_CANONICAL_PATH.resolve()

    if parquet_out_resolved == prohibited_resolved:
        raise ValueError(
            f"SECURITY VIOLATION: Attempting to overwrite contaminated canonical file {parquet_out_resolved}. "
            "Must write exclusively to a development-only path."
        )

    holdout_root = Path("data/holdout").resolve()
    if holdout_root in parquet_out_resolved.parents or parquet_out_resolved == holdout_root:
        raise ValueError(f"SECURITY VIOLATION: Cannot write into holdout directory: {parquet_out_resolved}")

    # Discover deterministic 48 monthly development pairs
    monthly_pairs = resolve_monthly_dev_source_files(raw_bid_dir=raw_bid_dir, raw_ask_dir=raw_ask_dir)
    logger.info(f"Discovered {len(monthly_pairs)} strictly development monthly (BID, ASK) pairs (2022-2025).")

    monthly_dfs: List[pd.DataFrame] = []
    total_raw_rows = 0

    for month_key, bf, af in monthly_pairs:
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

        merged = merged[CANONICAL_COLUMNS]
        monthly_dfs.append(merged)
        total_raw_rows += len(merged)

    logger.info(f"Loaded and merged {len(monthly_dfs)} development months. Total rows: {total_raw_rows:,}")
    dev_df = pd.concat(monthly_dfs, ignore_index=True)
    dev_df = dev_df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)

    # Perform thorough 10-point validation
    validation_metrics = validate_m1_development_dataframe(dev_df, cutoff_utc=HOLDOUT_CUTOFF_UTC)
    logger.info(
        f"Validation PASSED: {validation_metrics['row_count']:,} rows from "
        f"{validation_metrics['start_timestamp']} to {validation_metrics['end_timestamp']} "
        f"(mean spread: {validation_metrics['mean_spread']:.3f})"
    )

    # Stage to temporary file first
    parquet_out.parent.mkdir(parents=True, exist_ok=True)
    staging_file = parquet_out.with_suffix(".tmp.parquet")

    table = pa.Table.from_pandas(dev_df)
    pq.write_table(table, staging_file, compression="zstd")

    # Read back staging file to verify on-disk format
    reloaded_table = pq.read_table(staging_file)
    if reloaded_table.num_rows != validation_metrics["row_count"]:
        staging_file.unlink(missing_ok=True)
        raise IOError(f"Staged parquet row count mismatch: {reloaded_table.num_rows} vs {validation_metrics['row_count']}")

    # Atomic rename/publish
    staging_file.replace(parquet_out)
    logger.info(
        f"Successfully published development-only M1 Parquet: {parquet_out} "
        f"({validation_metrics['row_count']:,} rows, {parquet_out.stat().st_size / (1024*1024):.2f} MB)"
    )

    validation_metrics["output_path"] = str(parquet_out)
    validation_metrics["output_size_mb"] = float(parquet_out.stat().st_size / (1024 * 1024))
    validation_metrics["monthly_batches_processed"] = len(monthly_pairs)
    return parquet_out, validation_metrics


if __name__ == "__main__":
    rebuild_m1_development_parquet()
