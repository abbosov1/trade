"""
Master Quantitative Feature Pipeline for XAU/USD Gold.

Orchestrates:
1. Timezone-aware session classification across all timeframes.
2. Vectorized technical indicator generation.
3. Market regime detection.
4. Point-in-time multi-timeframe alignment (M15, H1, H4 -> M5).
5. Warm-up tagging and Parquet persistence.
"""

from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import logging
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.quant.features.sessions import GoldMarketSessionClassifier
from backend.app.quant.features.indicators import TechnicalIndicatorEngine
from backend.app.quant.features.regimes import GoldMarketRegimeDetector, RegimeConfig
from backend.app.quant.features.alignment import MultiTimeframeAligner

logger = logging.getLogger("quant.feature_pipeline")


class FeaturePipeline:
    """
    End-to-end feature engineering pipeline for multi-timeframe gold models.
    """

    def __init__(
        self,
        parquet_lake_dir: str = "data/parquet/XAUUSD",
        features_output_dir: str = "data/features/XAUUSD",
        warmup_bars: int = 200
    ):
        self.lake_dir = Path(parquet_lake_dir)
        self.output_dir = Path(features_output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.warmup_bars = warmup_bars

        self.session_classifier = GoldMarketSessionClassifier()
        self.regime_detector = GoldMarketRegimeDetector()
        self.aligner = MultiTimeframeAligner(base_tf="M5")

    def process_timeframe(self, df_raw: pd.DataFrame, prefix: str = "") -> pd.DataFrame:
        """
        Process a single timeframe: add sessions, compute indicators, classify regimes.
        """
        # 1. Sessions
        df_sess = self.session_classifier.add_session_features(df_raw)

        # 2. Indicators
        engine = TechnicalIndicatorEngine()
        df_ind = engine.compute_all_features(df_sess)

        # 3. Regimes
        df_reg = self.regime_detector.classify_regimes(df_ind)
        return df_reg

    def build_m5_feature_dataset(self) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Build the unified M5 feature dataset with PIT-aligned M15, H1, and H4 features.
        """
        logger.info("Loading resampled Parquet datasets...")
        df_m5_raw = pd.read_parquet(self.lake_dir / "XAUUSD_M5.parquet")
        df_m15_raw = pd.read_parquet(self.lake_dir / "XAUUSD_M15.parquet")
        df_h1_raw = pd.read_parquet(self.lake_dir / "XAUUSD_H1.parquet")
        df_h4_raw = pd.read_parquet(self.lake_dir / "XAUUSD_H4.parquet")

        logger.info(f"Loaded: M5={len(df_m5_raw)}, M15={len(df_m15_raw)}, H1={len(df_h1_raw)}, H4={len(df_h4_raw)}")

        # Process each higher timeframe independently
        logger.info("Processing HTF indicators and regimes...")
        df_m15_feat = self.process_timeframe(df_m15_raw)
        df_h1_feat = self.process_timeframe(df_h1_raw)
        df_h4_feat = self.process_timeframe(df_h4_raw)

        # Process M5 base
        logger.info("Processing base M5 indicators and regimes...")
        df_m5_feat = self.process_timeframe(df_m5_raw)

        # Save standalone HTF features
        self._save_parquet(df_m15_feat, "XAUUSD_M15_features.parquet")
        self._save_parquet(df_h1_feat, "XAUUSD_H1_features.parquet")
        self._save_parquet(df_h4_feat, "XAUUSD_H4_features.parquet")

        # Causal PIT Alignment onto M5
        logger.info("Executing causal point-in-time multi-timeframe alignment onto M5...")
        htf_data = {
            "M15": df_m15_feat,
            "H1": df_h1_feat,
            "H4": df_h4_feat
        }
        df_m5_aligned = self.aligner.align(df_m5_feat, htf_data)

        # Causal Warm-up tagging based on longest indicator dependency (200 H4 bars)
        if len(df_h4_feat) >= 200:
            h4_warmup_cutoff = df_h4_feat["timestamp"].iloc[200]
            df_m5_aligned["is_warmup"] = (df_m5_aligned["timestamp"] < h4_warmup_cutoff).astype(int)
        else:
            df_m5_aligned["is_warmup"] = 0
            df_m5_aligned.loc[: self.warmup_bars - 1, "is_warmup"] = 1

        # Save final master dataset
        out_path = self._save_parquet(df_m5_aligned, "XAUUSD_M5_features.parquet")
        logger.info(f"Successfully generated master M5 feature dataset: {out_path} ({len(df_m5_aligned)} rows, {len(df_m5_aligned.columns)} cols)")

        summary = {
            "total_rows": len(df_m5_aligned),
            "total_features": len(df_m5_aligned.columns),
            "warmup_rows": int(df_m5_aligned["is_warmup"].sum()),
            "usable_rows": int((df_m5_aligned["is_warmup"] == 0).sum()),
            "start_time": str(df_m5_aligned["timestamp"].iloc[0]),
            "end_time": str(df_m5_aligned["timestamp"].iloc[-1]),
            "output_path": str(out_path)
        }
        return df_m5_aligned, summary

    def _save_parquet(self, df: pd.DataFrame, filename: str) -> Path:
        target = self.output_dir / filename
        table = pa.Table.from_pandas(df)
        pq.write_table(table, target, compression="zstd")
        return target
