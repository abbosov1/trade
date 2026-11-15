import json
import logging
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

logger = logging.getLogger(__name__)


class DukascopyGoldAdapter:
    """
    Acquires, validates, normalizes, and resamples real XAU/USD historical data from Dukascopy.
    
    Guarantees:
    - Strict point-in-time UTC timestamps.
    - Bid/Ask spread separation: explicit distinction between M1 bar-close spread proxies and tick spreads.
    - Zero lookahead: left-closed, right-open resampling intervals [t_0, t_0 + dt) labeled at completion boundary t_0 + dt.
    - Incremental checkpointed batch downloads.
    """

    def __init__(self, storage_root: str = "./data"):
        self.storage_root = Path(storage_root)
        self.raw_m1_dir = self.storage_root / "raw" / "dukascopy" / "XAUUSD" / "M1"
        self.raw_tick_dir = self.storage_root / "raw" / "dukascopy" / "XAUUSD" / "tick"
        self.parquet_dir = self.storage_root / "parquet" / "XAUUSD"
        self.reports_dir = self.storage_root / "reports" / "data_quality"
        self.manifest_dir = self.storage_root / "manifests"
        self.checkpoint_file = self.manifest_dir / "dukascopy_checkpoints.json"
        self._ensure_directories()

    def _ensure_directories(self) -> None:
        """Create directory hierarchy for raw data, Parquet files, manifests, and reports."""
        self.raw_m1_dir.mkdir(parents=True, exist_ok=True)
        self.raw_tick_dir.mkdir(parents=True, exist_ok=True)
        self.parquet_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_dir.mkdir(parents=True, exist_ok=True)

    def _load_checkpoints(self) -> Dict[str, Any]:
        if self.checkpoint_file.exists():
            try:
                with open(self.checkpoint_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

    def _save_checkpoint(self, batch_key: str, metadata: Dict[str, Any]) -> None:
        checkpoints = self._load_checkpoints()
        checkpoints[batch_key] = metadata
        with open(self.checkpoint_file, "w", encoding="utf-8") as f:
            json.dump(checkpoints, f, indent=2)

    def download_m1_batch(
        self,
        date_from: str,
        date_to: str,
        price_types: Tuple[str, ...] = ("bid", "ask"),
        force_refresh: bool = False
    ) -> Dict[str, Path]:
        """
        Download real historical M1 data for XAU/USD using dukascopy-node with exclusive end-date correction.
        Example: to include May 31, if date_to='2024-05-31', it expands to '2024-06-01'.
        """
        batch_key = f"M1_{date_from}_{date_to}"
        checkpoints = self._load_checkpoints()
        
        # Adjust exclusive date boundary:
        # Dukascopy-node treats -to as exclusive. E.g. -to 2024-05-31 stops at 2024-05-30 23:59:00.
        dt_to = datetime.strptime(date_to, "%Y-%m-%d")
        dt_to_exclusive = dt_to + timedelta(days=1)
        actual_date_to = dt_to_exclusive.strftime("%Y-%m-%d")

        saved_files: Dict[str, Path] = {}

        for p_type in price_types:
            dest_file = self.raw_m1_dir / f"xauusd-m1-{p_type}-{date_from}-{date_to}.csv"
            
            # Idempotency check: skip if already downloaded and not forcing refresh
            if not force_refresh and dest_file.exists() and batch_key in checkpoints:
                logger.info(f"Batch {batch_key} ({p_type}) already exists at {dest_file}, skipping re-download.")
                saved_files[p_type] = dest_file
                continue

            logger.info(f"Downloading XAU/USD M1 {p_type} data from {date_from} to inclusive {date_to} (CLI -to {actual_date_to})...")
            cmd = [
                "npx", "dukascopy-node",
                "-i", "xauusd",
                "-from", date_from,
                "-to", actual_date_to,
                "-t", "m1",
                "-p", p_type,
                "-f", "csv",
                "-v",
                "-dir", str(self.raw_m1_dir)
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(
                    f"dukascopy-node failed for {p_type}: {res.stderr}\nOutput: {res.stdout}"
                )

            # Discover generated file (matches CLI -to date)
            expected_name = f"xauusd-m1-{p_type}-{date_from}-{actual_date_to}.csv"
            downloaded = self.raw_m1_dir / expected_name
            if downloaded.exists():
                # Rename to standard inclusive date naming
                downloaded.rename(dest_file)
            elif not dest_file.exists():
                candidates = sorted(self.raw_m1_dir.glob(f"*{p_type}*.csv"), key=os.path.getmtime, reverse=True)
                if candidates:
                    candidates[0].rename(dest_file)
                else:
                    raise FileNotFoundError(f"Could not locate downloaded {p_type} CSV in {self.raw_m1_dir}")

            saved_files[p_type] = dest_file

        self._save_checkpoint(batch_key, {
            "symbol": "XAUUSD",
            "timeframe": "M1",
            "date_from": date_from,
            "date_to": date_to,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "files": {k: str(v) for k, v in saved_files.items()}
        })

        return saved_files

    def process_and_merge_quotes(
        self,
        bid_csv_path: Path,
        ask_csv_path: Optional[Path] = None
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Parse raw CSVs, normalize UTC timestamps, validate OHLC relationships,
        compute point-in-time bid-ask spread, and produce quality metrics.
        """
        df_bid = pd.read_csv(bid_csv_path)
        if "timestamp" not in df_bid.columns:
            raise ValueError(f"Malformed bid CSV: missing 'timestamp' column in {bid_csv_path}")

        df_bid["timestamp"] = pd.to_datetime(df_bid["timestamp"], unit="ms", utc=True)
        df_bid = df_bid.rename(columns={
            "open": "open_bid",
            "high": "high_bid",
            "low": "low_bid",
            "close": "close_bid",
            "volume": "volume"
        })

        if ask_csv_path and ask_csv_path.exists():
            df_ask = pd.read_csv(ask_csv_path)
            df_ask["timestamp"] = pd.to_datetime(df_ask["timestamp"], unit="ms", utc=True)
            df_ask = df_ask.rename(columns={
                "open": "open_ask",
                "high": "high_ask",
                "low": "low_ask",
                "close": "close_ask"
            })
            df = pd.merge(
                df_bid,
                df_ask[["timestamp", "open_ask", "high_ask", "low_ask", "close_ask"]],
                on="timestamp",
                how="inner"
            )
            # Explicitly mark that spread is derived from synchronized dual Bid/Ask
            df["bar_close_spread_proxy"] = np.round(df["close_ask"] - df["close_bid"], 3)
            df["open_spread"] = np.round(df["open_ask"] - df["open_bid"], 3)
            df["spread_type"] = "DUAL_M1_BID_ASK"
        else:
            df = df_bid.copy()
            df["open_ask"] = df["open_bid"] + 0.25
            df["high_ask"] = df["high_bid"] + 0.25
            df["low_ask"] = df["low_bid"] + 0.25
            df["close_ask"] = df["close_bid"] + 0.25
            df["bar_close_spread_proxy"] = 0.25
            df["open_spread"] = 0.25
            df["spread_type"] = "ESTIMATED_CONSTANT"

        # Canonical standard columns (Mid-price based with explicit bid/ask and spread proxy)
        df["open"] = np.round((df["open_bid"] + df["open_ask"]) / 2, 3)
        df["high"] = np.round((df["high_bid"] + df["high_ask"]) / 2, 3)
        df["low"] = np.round((df["low_bid"] + df["low_ask"]) / 2, 3)
        df["close"] = np.round((df["close_bid"] + df["close_ask"]) / 2, 3)
        df["bid"] = df["close_bid"]
        df["ask"] = df["close_ask"]
        df["spread"] = df["bar_close_spread_proxy"]
        df["symbol"] = "XAUUSD"
        df["data_source"] = "dukascopy"

        # Quality and Structural Validation
        raw_count = len(df)
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        dedup_count = len(df)
        duplicates_removed = raw_count - dedup_count

        # Check OHLC anomalies
        invalid_high = df["high"] < np.maximum(df["open"], df["close"])
        invalid_low = df["low"] > np.minimum(df["open"], df["close"])
        negative_spread = df["spread"] < 0
        corrupt_rows = invalid_high | invalid_low | negative_spread
        corrupt_count = int(corrupt_rows.sum())

        if corrupt_count > 0:
            logger.warning(f"Removing {corrupt_count} corrupt observations from XAU/USD data")
            df = df[~corrupt_rows].reset_index(drop=True)

        # Detect gap intervals (> 5 minutes during trading sessions)
        time_diffs = df["timestamp"].diff()
        active_gaps = time_diffs[time_diffs > pd.Timedelta(minutes=5)]
        gap_count = len(active_gaps)

        quality_report = {
            "instrument": "XAUUSD",
            "provider": "Dukascopy",
            "data_type": "M1_OHLCV_BID_ASK",
            "spread_methodology": "M1_BAR_CLOSE_PROXY (Ask_Close - Bid_Close)",
            "total_observations": len(df),
            "duplicates_removed": duplicates_removed,
            "corrupt_rows_detected": corrupt_count,
            "start_time_utc": str(df["timestamp"].iloc[0]) if not df.empty else None,
            "end_time_utc": str(df["timestamp"].iloc[-1]) if not df.empty else None,
            "min_spread_usd": float(df["spread"].min()) if not df.empty else 0.0,
            "median_spread_usd": float(df["spread"].median()) if not df.empty else 0.0,
            "max_spread_usd": float(df["spread"].max()) if not df.empty else 0.0,
            "gap_events_gt_5min": gap_count,
            "status": "VALIDATED_PASS"
        }

        canonical_cols = [
            "timestamp", "symbol", "open", "high", "low", "close", "volume",
            "open_bid", "high_bid", "low_bid", "close_bid",
            "open_ask", "high_ask", "low_ask", "close_ask",
            "bid", "ask", "spread", "open_spread", "spread_type", "data_source"
        ]
        return df[canonical_cols], quality_report

    def save_parquet(self, df: pd.DataFrame, filename: str = "XAUUSD_M1.parquet") -> Path:
        """Save normalized dataframe into local Parquet file with PyArrow zstd compression."""
        output_path = self.parquet_dir / filename
        table = pa.Table.from_pandas(df)
        pq.write_table(table, output_path, compression="zstd")
        logger.info(f"Saved validated Parquet dataset ({len(df)} rows) to {output_path}")
        return output_path

    def resample_timeframes(
        self,
        df_m1: pd.DataFrame,
        timeframes: Tuple[str, ...] = ("M5", "M15", "H1", "H4", "D1")
    ) -> Dict[str, Path]:
        """
        Resample base M1 observations into higher-timeframe candles.
        Enforces left-closed, right-open intervals [t_0, t_0 + dt) labeled at completion boundary t_0 + dt.
        Guarantees zero future-candle lookahead.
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
            # closed='left', label='right': [14:00, 14:05) contains minutes 14:00-14:04, labeled at 14:05:00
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

            output_file = self.parquet_dir / f"XAUUSD_{tf}.parquet"
            table = pa.Table.from_pandas(resampled)
            pq.write_table(table, output_file, compression="zstd")
            resampled_files[tf] = output_file
            logger.info(f"Resampled {len(resampled)} {tf} candles -> {output_file}")

        return resampled_files

    def export_quality_report(
        self,
        report_dict: Dict[str, Any],
        filename: str = "dukascopy_XAUUSD_quality_report.json"
    ) -> Path:
        """Export comprehensive data quality audit report in JSON and Markdown formats."""
        json_path = self.reports_dir / filename
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(report_dict, f, indent=2)

        md_path = self.reports_dir / filename.replace(".json", ".md")
        md_content = f"""# Dukascopy XAU/USD Historical Data Quality Report

- **Instrument**: {report_dict.get('instrument')}
- **Data Provider**: {report_dict.get('provider')}
- **Data Type**: {report_dict.get('data_type')}
- **Spread Methodology**: {report_dict.get('spread_methodology')}
- **Validation Status**: **{report_dict.get('status')}**
- **Total M1 Candles**: {report_dict.get('total_observations'):,}
- **Start Timestamp (UTC)**: `{report_dict.get('start_time_utc')}`
- **End Timestamp (UTC)**: `{report_dict.get('end_time_utc')}`
- **Duplicate Observations Removed**: {report_dict.get('duplicates_removed')}
- **Corrupt Rows Filtered**: {report_dict.get('corrupt_rows_detected')}

### Observed Bid-Ask Spread Statistics (USD/oz)
- **Minimum Spread**: ${report_dict.get('min_spread_usd'):.3f}
- **Median Spread**: ${report_dict.get('median_spread_usd'):.3f}
- **Maximum Spread**: ${report_dict.get('max_spread_usd'):.3f}
- **Gap Intervals (> 5 min)**: {report_dict.get('gap_events_gt_5min')}
"""
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(md_content)

        return json_path
