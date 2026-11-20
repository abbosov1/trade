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
import hashlib
import json
import logging
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.market_data.forward.models import DataProvenance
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

# Fixed immutable production allowlist of permitted source roots established by Phase 10 conventions
DEFAULT_PERMITTED_SOURCE_ROOTS: Tuple[Path, ...] = (
    Path("data/research_datasets").resolve(),
)

# Authoritative accepted source provenance values for research feature calculation
APPROVED_PROVENANCE_VALUES: Tuple[str, ...] = (
    DataProvenance.LIVE_SOURCE.value,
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
        require_manifest: bool = True,
    ):
        if parquet_lake_dir is None:
            raise ValueError(
                "CRITICAL: FeaturePipeline requires explicit 'parquet_lake_dir' configuration. "
                "Implicit fallback to unpartitioned legacy directories has been eliminated."
            )

        self.warmup_bars = warmup_bars
        self.require_manifest = require_manifest

        # Validate source path against fixed production allowlist
        self.lake_dir = self._validate_and_resolve_source_path(parquet_lake_dir)

        # Validate manifest if present or required by convention
        self._validate_source_manifest(self.lake_dir)

        self.output_dir = self._validate_output_dir(features_output_dir)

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
        - Any directory outside the fixed DEFAULT_PERMITTED_SOURCE_ROOTS.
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

        # 4. Verify path is strictly within the fixed production allowlist
        is_permitted = any(
            (root == resolved or root in resolved.parents)
            for root in DEFAULT_PERMITTED_SOURCE_ROOTS
        )
        if not is_permitted:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Source path '{resolved}' is not within any approved source root: "
                f"{[str(r) for r in DEFAULT_PERMITTED_SOURCE_ROOTS]}."
            )

        return resolved

    def _validate_source_manifest(self, lake_dir: Path) -> None:
        """
        Validates source dataset manifest using established repository conventions.
        Fails closed when:
        - Manifest is required and manifest.json is missing.
        - Manifest file is corrupt or invalid JSON.
        - Manifest is not a JSON object.
        - Declared symbol is not 'XAUUSD'.
        - Declared data_files SHA-256 checksums do not match files on disk.
        """
        manifest_path = lake_dir / "manifest.json"

        # Established repository convention: research datasets strictly require manifest.json
        is_under_research = any(
            lake_dir == root or root in lake_dir.parents
            for root in DEFAULT_PERMITTED_SOURCE_ROOTS
        )
        if self.require_manifest or is_under_research:
            if not manifest_path.exists():
                raise FeaturePipelineSecurityError(
                    f"SECURITY VIOLATION: Source directory '{lake_dir}' lacks required 'manifest.json' manifest. "
                    "Positive manifest integrity verification required by repository convention."
                )

        if not manifest_path.exists():
            return

        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest_data = json.load(f)
        except Exception as e:
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Source manifest 'manifest.json' in '{lake_dir}' is corrupt or invalid JSON: {e}"
            )

        if not isinstance(manifest_data, dict):
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Source manifest in '{lake_dir}' must be a JSON object."
            )

        declared_symbol = manifest_data.get("symbol")
        if declared_symbol is not None and declared_symbol != "XAUUSD":
            raise FeaturePipelineSecurityError(
                f"SECURITY VIOLATION: Source manifest in '{lake_dir}' declares symbol '{declared_symbol}', expected 'XAUUSD'."
            )

        # Validate data_files checksums if present
        data_files = manifest_data.get("data_files")
        if isinstance(data_files, list):
            for df_item in data_files:
                if isinstance(df_item, dict):
                    fn = df_item.get("filename")
                    expected_sha256 = df_item.get("sha256")
                    if fn and expected_sha256:
                        target_file = lake_dir / fn
                        if target_file.exists():
                            actual_sha256 = hashlib.sha256(target_file.read_bytes()).hexdigest()
                            if actual_sha256 != expected_sha256:
                                raise FeaturePipelineSecurityError(
                                    f"SECURITY VIOLATION: Manifest checksum mismatch for '{fn}': "
                                    f"actual {actual_sha256} != expected {expected_sha256}."
                                )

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

            # 2. Positive Provenance Validation
            if "provenance" not in df_tf.columns:
                raise FeaturePipelineSecurityError(
                    f"SECURITY VIOLATION: Required column 'provenance' missing from '{tf_file.name}' in '{self.lake_dir}'. "
                    "Positive provenance validation requires explicit provenance tagging."
                )

            prov_series = df_tf["provenance"]
            unapproved_mask = ~prov_series.isin(APPROVED_PROVENANCE_VALUES)
            if unapproved_mask.any():
                rejected_provenances = sorted(set(prov_series[unapproved_mask].astype(str)))
                raise FeaturePipelineSecurityError(
                    f"SECURITY VIOLATION: File '{tf_file.name}' contains unapproved provenance values: {rejected_provenances}. "
                    f"Only explicitly approved provenance {list(APPROVED_PROVENANCE_VALUES)} is permitted. "
                    "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
                )

            # 3. Enforce timestamp boundaries (< 2026-01-01 UTC)
            if "timestamp" not in df_tf.columns:
                raise KeyError(f"Required column 'timestamp' missing from '{tf_file.name}'.")

            ts_series = pd.to_datetime(df_tf["timestamp"], utc=True)
            if (ts_series >= HOLDOUT_CUTOFF_UTC).any():
                raise HoldoutAccessViolationError(
                    f"SECURITY VIOLATION: File '{tf_file.name}' contains observations >= 2026-01-01 UTC. "
                    "Holdout data access is strictly forbidden. "
                    "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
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
