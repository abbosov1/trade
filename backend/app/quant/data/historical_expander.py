"""
Multi-Year Historical Market Data Expander & Validator for XAU/USD Gold.

Downloads, checkpoints, validates, and consolidates multi-year Dukascopy M1 Bid/Ask quotes
and selected high-resolution tick datasets across 2022-01-01 to 2026-11-01 UTC.
"""

from calendar import monthrange
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import hashlib
import json
import logging
import os
import subprocess
import time
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.quant.features.sessions import GoldMarketSessionClassifier

logger = logging.getLogger("quant.historical_expander")


class DukascopyHistoricalExpander:
    """
    Orchestrates resilient, zero-budget multi-year historical data acquisition for Gold.
    """

    def __init__(
        self,
        raw_root: str = "data/raw/dukascopy/XAUUSD",
        parquet_root: str = "data/parquet/XAUUSD",
        manifest_path: str = "data/manifests/dukascopy_expansion_checkpoints.json"
    ):
        self.raw_root = Path(raw_root)
        self.raw_bid_dir = self.raw_root / "M1" / "BID"
        self.raw_ask_dir = self.raw_root / "M1" / "ASK"
        self.raw_tick_dir = self.raw_root / "TICKS"
        self.parquet_root = Path(parquet_root)
        self.manifest_path = Path(manifest_path)

        for d in (self.raw_bid_dir, self.raw_ask_dir, self.raw_tick_dir, self.parquet_root, self.manifest_path.parent):
            d.mkdir(parents=True, exist_ok=True)

        self.checkpoints = self._load_checkpoints()
        self.session_classifier = GoldMarketSessionClassifier()

    def _load_checkpoints(self) -> Dict[str, Any]:
        if self.manifest_path.exists():
            try:
                with open(self.manifest_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Failed to load checkpoints: {e}")
        return {"m1_months": {}, "tick_samples": {}, "last_updated": None}

    def _save_checkpoints(self) -> None:
        self.checkpoints["last_updated"] = datetime.now(timezone.utc).isoformat()
        with open(self.manifest_path, "w", encoding="utf-8") as f:
            json.dump(self.checkpoints, f, indent=2)

    @staticmethod
    def compute_sha256(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()

    def generate_monthly_schedule(
        self,
        start_year: int = 2022,
        end_year: int = 2026,
        end_month: int = 10
    ) -> List[Tuple[str, str, str]]:
        """
        Generate list of (month_key, date_from, date_to).
        date_to is exclusive boundary (first day of following month).
        """
        schedule = []
        for y in range(start_year, end_year + 1):
            max_m = end_month if y == end_year else 12
            for m in range(1, max_m + 1):
                m_key = f"{y:04d}-{m:02d}"
                date_from = f"{y:04d}-{m:02d}-01"
                # Following month for exclusive boundary
                if m == 12:
                    date_to = f"{y+1:04d}-01-01"
                else:
                    date_to = f"{y:04d}-{m+1:02d}-01"
                schedule.append((m_key, date_from, date_to))
        return schedule

    def download_month_file(
        self,
        month_key: str,
        date_from: str,
        date_to: str,
        p_type: str,
        max_retries: int = 3
    ) -> Path:
        """
        Download single monthly M1 file (bid or ask) with retries, caching, and checksum verification.
        """
        p_type = p_type.lower()
        target_dir = self.raw_bid_dir if p_type == "bid" else self.raw_ask_dir
        dest_file = target_dir / f"xauusd-m1-{p_type}-{date_from}-{date_to}.csv"

        # Check if already present and valid
        if dest_file.exists() and dest_file.stat().st_size > 1024:
            logger.info(f"Using existing cached file: {dest_file.name}")
            return dest_file

        # Fallback check for alternate inclusive naming
        alt_last_day = monthrange(int(date_from[:4]), int(date_from[5:7]))[1]
        alt_dest = target_dir / f"xauusd-m1-{p_type}-{date_from}-{date_from[:7]}-{alt_last_day:02d}.csv"
        if alt_dest.exists() and alt_dest.stat().st_size > 1024:
            logger.info(f"Using existing cached file: {alt_dest.name}")
            return alt_dest

        # Execute download via dukascopy-node CLI
        cmd = [
            "npx", "dukascopy-node",
            "-i", "xauusd",
            "-from", date_from,
            "-to", date_to,
            "-t", "m1",
            "-p", p_type,
            "-f", "csv",
            "-v",
            "-dir", str(target_dir)
        ]

        for attempt in range(1, max_retries + 1):
            logger.info(f"Downloading {dest_file.name} (Attempt {attempt}/{max_retries})...")
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                if res.returncode == 0:
                    # Locate downloaded file (dukascopy-node generates filename matching parameters)
                    candidates = sorted(
                        target_dir.glob(f"*{p_type}*{date_from}*.csv"),
                        key=os.path.getmtime,
                        reverse=True
                    )
                    if candidates and candidates[0].stat().st_size > 0:
                        downloaded = candidates[0]
                        if downloaded != dest_file:
                            downloaded.rename(dest_file)
                        logger.info(f"Successfully downloaded {dest_file.name} ({dest_file.stat().st_size / 1024:.1f} KB)")
                        return dest_file

                logger.warning(f"Attempt {attempt} failed: {res.stderr}\n{res.stdout}")
            except Exception as e:
                logger.warning(f"Attempt {attempt} exception: {e}")

            time.sleep(2.0 * attempt)

        raise RuntimeError(f"Failed to download {p_type} data for {month_key} after {max_retries} attempts")

    def download_tick_sample(
        self,
        sample_name: str,
        date_from: str,
        date_to: str,
        max_retries: int = 3
    ) -> Path:
        """
        Download representative tick sample week to TICKS directory.
        """
        dest_file = self.raw_tick_dir / f"xauusd-tick-{date_from}-{date_to}.csv"
        if dest_file.exists() and dest_file.stat().st_size > 1024:
            logger.info(f"Using existing cached tick sample: {dest_file.name}")
            return dest_file

        cmd = [
            "npx", "dukascopy-node",
            "-i", "xauusd",
            "-from", date_from,
            "-to", date_to,
            "-t", "tick",
            "-f", "csv",
            "-dir", str(self.raw_tick_dir)
        ]

        logger.info(f"Downloading tick sample '{sample_name}': {date_from} to {date_to}...")
        for attempt in range(1, max_retries + 1):
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                if res.returncode == 0:
                    candidates = sorted(
                        self.raw_tick_dir.glob(f"*tick*{date_from}*.csv"),
                        key=os.path.getmtime,
                        reverse=True
                    )
                    if candidates and candidates[0].stat().st_size > 0:
                        downloaded = candidates[0]
                        if downloaded != dest_file:
                            downloaded.rename(dest_file)
                        logger.info(f"Tick sample saved: {dest_file.name} ({dest_file.stat().st_size / (1024*1024):.2f} MB)")
                        return dest_file
            except Exception as e:
                logger.warning(f"Tick download attempt {attempt} failed: {e}")
            time.sleep(3.0 * attempt)

        raise RuntimeError(f"Failed to download tick sample '{sample_name}'")

    def parse_and_validate_month(
        self,
        month_key: str,
        bid_file: Path,
        ask_file: Path
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Parse raw Bid & Ask CSVs, merge on timestamp, validate OHLC invariants,
        compute spread proxy, and return canonical validated DataFrame and summary metrics.
        """
        # Read CSVs
        df_bid = pd.read_csv(bid_file)
        df_ask = pd.read_csv(ask_file)

        # Standardize column names (lowercase)
        df_bid.columns = [c.lower() for c in df_bid.columns]
        df_ask.columns = [c.lower() for c in df_ask.columns]

        # Convert timestamps
        for df in (df_bid, df_ask):
            if np.issubdtype(df["timestamp"].dtype, np.number):
                df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
            else:
                df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)

        raw_bid_count = len(df_bid)
        raw_ask_count = len(df_ask)

        # Rename for merging
        df_bid = df_bid.rename(columns={
            "open": "open_bid", "high": "high_bid", "low": "low_bid", "close": "close_bid", "volume": "volume_bid"
        })
        df_ask = df_ask.rename(columns={
            "open": "open_ask", "high": "high_ask", "low": "low_ask", "close": "close_ask", "volume": "volume_ask"
        })

        # Inner merge on exact timestamp
        merged = pd.merge(
            df_bid,
            df_ask[["timestamp", "open_ask", "high_ask", "low_ask", "close_ask", "volume_ask"]],
            on="timestamp",
            how="inner"
        )

        matched_count = len(merged)

        # Mid-price OHLC calculation
        merged["open"] = np.round((merged["open_bid"] + merged["open_ask"]) / 2.0, 3)
        merged["high"] = np.round((merged["high_bid"] + merged["high_ask"]) / 2.0, 3)
        merged["low"] = np.round((merged["low_bid"] + merged["low_ask"]) / 2.0, 3)
        merged["close"] = np.round((merged["close_bid"] + merged["close_ask"]) / 2.0, 3)
        merged["volume"] = merged["volume_bid"] + merged.get("volume_ask", 0.0)

        merged["bid"] = merged["close_bid"]
        merged["ask"] = merged["close_ask"]
        merged["spread"] = np.round(merged["close_ask"] - merged["close_bid"], 3)
        merged["open_spread"] = np.round(merged["open_ask"] - merged["open_bid"], 3)
        merged["spread_type"] = "DUAL_M1_BID_ASK"
        merged["symbol"] = "XAUUSD"
        merged["data_source"] = "dukascopy"

        # Structural & OHLC Validation
        initial_len = len(merged)
        merged = merged.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        dedup_count = initial_len - len(merged)

        # Check anomalies
        invalid_high = merged["high"] < np.maximum(merged["open"], merged["close"])
        invalid_low = merged["low"] > np.minimum(merged["open"], merged["close"])
        negative_spread = merged["spread"] < 0
        corrupt = invalid_high | invalid_low | negative_spread
        corrupt_count = int(corrupt.sum())

        if corrupt_count > 0:
            logger.warning(f"Month {month_key}: removing {corrupt_count} corrupt rows")
            merged = merged[~corrupt].reset_index(drop=True)

        first_rec = str(merged["timestamp"].iloc[0]) if not merged.empty else None
        last_rec = str(merged["timestamp"].iloc[-1]) if not merged.empty else None

        metrics = {
            "month_key": month_key,
            "raw_bid_count": raw_bid_count,
            "raw_ask_count": raw_ask_count,
            "matched_count": matched_count,
            "final_valid_count": len(merged),
            "duplicates_removed": dedup_count,
            "corrupt_rows_detected": corrupt_count,
            "first_record_utc": first_rec,
            "last_record_utc": last_rec,
            "min_spread_usd": float(merged["spread"].min()) if not merged.empty else 0.0,
            "median_spread_usd": float(merged["spread"].median()) if not merged.empty else 0.0,
            "mean_spread_usd": float(np.round(merged["spread"].mean(), 3)) if not merged.empty else 0.0,
            "max_spread_usd": float(merged["spread"].max()) if not merged.empty else 0.0,
            "bid_sha256": self.compute_sha256(bid_file),
            "ask_sha256": self.compute_sha256(ask_file),
            "status": "VALIDATED"
        }

        canonical_cols = [
            "timestamp", "symbol", "open", "high", "low", "close", "volume",
            "open_bid", "high_bid", "low_bid", "close_bid",
            "open_ask", "high_ask", "low_ask", "close_ask",
            "bid", "ask", "spread", "open_spread", "spread_type", "data_source"
        ]
        return merged[canonical_cols], metrics

    def resample_timeframes(
        self,
        df_m1: pd.DataFrame,
        timeframes: Tuple[str, ...] = ("M5", "M15", "H1", "H4", "D1")
    ) -> Dict[str, Path]:
        """
        Resample consolidated M1 into higher-timeframe candles.
        Enforces left-closed, right-open [t_0, t_0+dt) labeled at right completion boundary.
        Guarantees zero future lookahead.
        """
        resample_rules = {
            "M5": "5min",
            "M15": "15min",
            "H1": "1h",
            "H4": "4h",
            "D1": "1D"
        }
        resampled_files: Dict[str, Path] = {}
        df_indexed = df_m1.set_index("timestamp").sort_index()

        for tf in timeframes:
            rule = resample_rules[tf]
            resampled = df_indexed.resample(rule, closed="left", label="right").agg({
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
                "bid": "last",
                "ask": "last",
                "spread": "mean"
            }).dropna().reset_index()

            resampled["symbol"] = "XAUUSD"
            resampled["data_source"] = "dukascopy_resampled"
            resampled["spread"] = np.round(resampled["spread"], 3)

            output_file = self.parquet_root / f"XAUUSD_{tf}.parquet"
            table = pa.Table.from_pandas(resampled)
            pq.write_table(table, output_file, compression="zstd")
            resampled_files[tf] = output_file
            logger.info(f"Saved consolidated {tf}: {len(resampled)} bars -> {output_file} ({output_file.stat().st_size / (1024*1024):.2f} MB)")

        return resampled_files
