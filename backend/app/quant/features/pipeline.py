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
from typing import Any, Dict, List, Optional, Tuple, Union
import logging
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.quant.features.sessions import GoldMarketSessionClassifier
from backend.app.quant.features.indicators import TechnicalIndicatorEngine
from backend.app.quant.features.regimes import GoldMarketRegimeDetector, RegimeConfig
from backend.app.quant.features.alignment import MultiTimeframeAligner

logger = logging.getLogger("quant.feature_pipeline")

# Phase 4 Safety: Holdout boundary cutoff strictly enforced
HOLDOUT_CUTOFF_UTC = pd.Timestamp("2026-01-01 00:00:00", tz="UTC")

# Strict forbidden substrings for data security boundaries
FORBIDDEN_PATH_SUBSTRINGS: Tuple[str, ...] = (
    "holdout",
    "parquet/XAUUSD",
    "development_dataset.parquet",
)

# Standard default permitted source root (Phase 10 research datasets)
DEFAULT_PERMITTED_SOURCE_ROOTS: Tuple[Path, ...] = (
    Path("data/research_datasets").resolve(),
)


class FeaturePipelineSecurityError(RuntimeError):
    """Raised when an unapproved, unpartitioned, or protected path is accessed."""
    pass


class HoldoutAccessViolationError(RuntimeError):
    """Raised when data containing timestamps >= 2026-01-01 UTC is detected."""
    pass


class FeaturePipeline:
    """
    End-to-end feature engineering pipeline for multi-timeframe gold models.
    """

    def __init__(
        self,
        parquet_lake_dir: Optional[Union[str, Path]] = None,
        features_output_dir: str = "data/features/XAUUSD",
        warmup_bars: int = 200,
        permitted_source_roots: Optional[List[Union[str, Path]]] = None,
    ):
        if parquet_lake_dir is None:
            raise ValueError(
                "CRITICAL: FeaturePipeline requires explicit 'parquet_lake_dir' configuration. "
                "Implicit fallback to unpartitioned legacy directories has been eliminated."
            )

        self.permitted_roots: List[Path] = [
            Path(p).resolve()
            for p in (permitted_source_roots if permitted_source_roots is not None else DEFAULT_PERMITTED_SOURCE_ROOTS)
        ]

        self.lake_dir = self._validate_and_resolve_source_path(parquet_lake_dir)
        self.output_dir = self._validate_output_dir(features_output_dir)
        self.warmup_bars = warmup_bars

        self.session_classifier = GoldMarketSessionClassifier()
        self.regime_detector = GoldMarketRegimeDetector()
        self.aligner = MultiTimeframeAligner(base_tf="M5")

    def _validate_and_resolve_source_path(self, lake_dir: Union[str, Path]) -> Path:
        """
        Validates that the source directory is an approved, non-contaminated path.
        Fails closed on:
        - Non-existent directories.
        - Path traversal escapes (..).
        - Symlink escapes pointing outside allowed roots.
        - Unpartitioned legacy canonical directory (data/parquet/XAUUSD).
        - Any protected or holdout path.
        """
        raw_path = Path(lake_dir)
        try:
            resolved = raw_path.resolve(strict=True)
        except (FileNotFoundError, RuntimeError) as e:
            raise FileNotFoundError(f"Source directory does not exist or is inaccessible: {raw_path} ({e})")

        # 1. Prohibit unpartitioned legacy canonical directory
        prohibited_canonical = Path("data/parquet/XAUUSD").resolve()
        if resolved == prohibited_canonical or prohibited_canonical in resolved.parents:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Access to unpartitioned legacy canonical directory '{resolved}' is strictly prohibited. "
                "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
            )

        # 2. Check holdout root and path components
        holdout_root = Path("data/holdout").resolve()
        if resolved == holdout_root or holdout_root in resolved.parents or "holdout" in resolved.parts:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Path '{resolved}' accesses sealed holdout data. "
                "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
            )

        # 3. Check development dataset and protected artifacts
        if "development_dataset.parquet" in resolved.parts or "development_dataset.parquet" == resolved.name:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Path '{resolved}' references protected development dataset artifact. "
                "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
            )

        if not resolved.is_dir():
            raise NotADirectoryError(f"Source path is not a directory: {resolved}")

        # 4. Verify path is within at least one permitted source root
        is_permitted = any(
            (root == resolved or root in resolved.parents)
            for root in self.permitted_roots
        )
        if not is_permitted:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Source path '{resolved}' is not within any approved source root."
            )

        return resolved

    def _validate_output_dir(self, output_dir: Union[str, Path]) -> Path:
        """Ensures output directory does not target protected areas."""
        out_path = Path(output_dir)
        resolved = out_path.resolve()
        holdout_root = Path("data/holdout").resolve()
        prohibited_canonical = Path("data/parquet/XAUUSD").resolve()
        if resolved == holdout_root or holdout_root in resolved.parents or "holdout" in resolved.parts:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Output directory '{resolved}' cannot target holdout path."
            )
        if resolved == prohibited_canonical or prohibited_canonical in resolved.parents:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Output directory '{resolved}' cannot target canonical directory."
            )
        resolved.mkdir(parents=True, exist_ok=True)
        return resolved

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
        logger.info(f"Validating and loading multi-timeframe Parquet inputs from {self.lake_dir}...")

        # 1. Validate required timeframe files exist and do not escape via symlinks
        required_tfs = ["M5", "M15", "H1", "H4"]
        raw_dfs: Dict[str, pd.DataFrame] = {}

        for tf in required_tfs:
            tf_file = self.lake_dir / f"XAUUSD_{tf}.parquet"
            if not tf_file.exists() or not tf_file.is_file():
                raise FileNotFoundError(
                    f"Missing required timeframe input file '{tf_file.name}' in '{self.lake_dir}'."
                )
            resolved_tf = tf_file.resolve(strict=True)
            if not (self.lake_dir == resolved_tf.parent or self.lake_dir in resolved_tf.parents):
                raise FeaturePipelineSecurityError(
                    f"SECURITY VIOLATION: Input file '{tf_file}' resolves outside source directory: '{resolved_tf}'."
                )

            df_tf = pd.read_parquet(resolved_tf)
            if len(df_tf) == 0:
                raise ValueError(f"Required timeframe input '{tf_file.name}' is empty (0 rows).")

            # 2. Enforce timestamp and provenance boundaries
            if "timestamp" not in df_tf.columns:
                raise KeyError(f"Required column 'timestamp' missing from '{tf_file.name}'.")

            ts_series = pd.to_datetime(df_tf["timestamp"], utc=True)
            if (ts_series >= HOLDOUT_CUTOFF_UTC).any():
                raise HoldoutAccessViolationError(
                    f"SECURITY VIOLATION: File '{tf_file.name}' contains observations >= 2026-01-01 UTC. "
                    "Holdout data access is strictly forbidden. "
                    "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
                )

            if "provenance" in df_tf.columns:
                if (df_tf["provenance"] == "DISPLAY_ONLY").any():
                    raise ValueError(
                        f"CRITICAL: File '{tf_file.name}' contains DISPLAY_ONLY provenance records. "
                        "Display-only data cannot enter feature pipeline."
                    )

            raw_dfs[tf] = df_tf

        df_m5_raw = raw_dfs["M5"]
        df_m15_raw = raw_dfs["M15"]
        df_h1_raw = raw_dfs["H1"]
        df_h4_raw = raw_dfs["H4"]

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
