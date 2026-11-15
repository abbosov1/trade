"""
Deterministic Development Dataset Builder for XAU/USD Gold ML Pipeline.

Implements strict causal feature extraction, target isolation, and cryptographic provenance.
Guarantees:
1. Only approved development records (< 2026-01-01 UTC) are ingested.
2. Sealed holdout directory (data/holdout/) is blocked at runtime.
3. Feature allowlist is strictly enforced (376 features, 0 forbidden target columns).
4. Features (X) and Targets (y) are strictly disjoint.
5. Deterministic row ordering, metadata provenance, and cryptographic SHA-256 manifest.
"""

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from backend.app.quant.data.training_loader import (
    DEFAULT_DEV_LABELED_PATH,
    HOLDOUT_CUTOFF_UTC,
    HOLDOUT_DIR,
    HoldoutAccessViolationError,
    HoldoutTimestampLeakageError,
    load_development_labeled_dataset,
)
from backend.app.quant.ml.schemas import (
    CATEGORICAL_FEATURES,
    FEATURE_ALLOWLIST,
    METADATA_COLUMNS,
    METADATA_SCHEMA,
    NUMERIC_FEATURES,
    TARGET_COLUMNS,
    TARGET_SCHEMA,
    TargetLeakageError,
    compute_schema_hash,
    validate_feature_columns,
    validate_schema_separation,
    validate_target_columns,
)

logger = logging.getLogger(__name__)

DEFAULT_OUTPUT_DIR = Path("data/datasets/XAUUSD")
DEFAULT_DATASET_FILENAME = "development_dataset.parquet"
DEFAULT_MANIFEST_FILENAME = "development_dataset_manifest.json"


@dataclass(frozen=True)
class DatasetManifest:
    """Cryptographic manifest documenting development dataset provenance and schema hashes."""
    dataset_id: str
    dataset_file: str
    dataset_sha256: str
    source_labels_file: str
    source_labels_sha256: str
    total_usable_rows: int
    warmup_rows_excluded: int
    entry_unavailable_rows_excluded: int
    start_decision_timestamp_utc: str
    end_decision_timestamp_utc: str
    feature_count: int
    numeric_feature_count: int
    categorical_feature_count: int
    feature_schema_hash: str
    target_count: int
    target_schema_hash: str
    metadata_count: int
    metadata_schema_hash: str
    created_at_utc: str

    def to_dict(self) -> Dict[str, any]:
        return asdict(self)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)


def compute_file_sha256(file_path: Path) -> str:
    """Compute deterministic SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


class DevelopmentDatasetBuilder:
    """
    Builds the isolated development dataset for model training and purged walk-forward validation.
    """

    def __init__(
        self,
        source_labels_path: Optional[Path] = None,
        output_dir: Optional[Path] = None,
    ):
        self.source_labels_path = Path(source_labels_path or DEFAULT_DEV_LABELED_PATH)
        self.output_dir = Path(output_dir or DEFAULT_OUTPUT_DIR)
        self.dataset_path = self.output_dir / DEFAULT_DATASET_FILENAME
        self.manifest_path = self.output_dir / DEFAULT_MANIFEST_FILENAME

    def build_development_dataset(self) -> Tuple[pd.DataFrame, DatasetManifest]:
        """
        Execute the deterministic dataset building pipeline.
        
        Returns:
            Tuple[pd.DataFrame, DatasetManifest]: (Sanitized dataset, Cryptographic manifest)
        """
        logger.info(f"Building development dataset from {self.source_labels_path}...")

        # 1. Validate source path guards
        target_path = self.source_labels_path.resolve()
        holdout_root = HOLDOUT_DIR.resolve()
        if holdout_root in target_path.parents or target_path == holdout_root:
            raise HoldoutAccessViolationError(
                f"SECURITY VIOLATION: Dataset builder cannot access sealed holdout directory: {target_path}"
            )
        if target_path.is_dir():
            raise ValueError(f"Directory input prohibited: {target_path}")

        # Compute source labels hash
        source_labels_hash = compute_file_sha256(self.source_labels_path)

        # 2. Ingest development labeled records with strict loader guards
        # allow_warmup=True first so we can precisely count exclusions
        df_raw = load_development_labeled_dataset(
            file_path=self.source_labels_path,
            allow_warmup=True,
            require_entry_available=False,
        )

        total_raw = len(df_raw)
        warmup_mask = df_raw["is_warmup"] == 1
        warmup_count = int(warmup_mask.sum())

        post_warmup = df_raw[~warmup_mask].copy()
        entry_unavail_mask = post_warmup["label_status"] == "ENTRY_UNAVAILABLE"
        entry_unavail_count = int(entry_unavail_mask.sum())

        df_usable = post_warmup[~entry_unavail_mask].copy()
        usable_count = len(df_usable)

        logger.info(
            f"Ingested {total_raw} raw records: {warmup_count} warmup excluded, "
            f"{entry_unavail_count} entry unavailable excluded -> {usable_count} usable records."
        )

        # 3. Timestamp sanity and monotonic ordering
        ts_col = "decision_timestamp" if "decision_timestamp" in df_usable.columns else "timestamp"
        df_usable["decision_timestamp"] = pd.to_datetime(df_usable[ts_col], utc=True)

        # Sort chronologically
        df_usable = df_usable.sort_values("decision_timestamp").reset_index(drop=True)

        # Verify no duplicate decision timestamps
        duplicates = df_usable["decision_timestamp"].duplicated().sum()
        if duplicates > 0:
            raise ValueError(f"DUPLICATE TIMESTAMPS DETECTED: {duplicates} duplicate decision timestamps found.")

        # Verify strictly < 2026-01-01 UTC
        max_ts = df_usable["decision_timestamp"].max()
        if max_ts >= pd.Timestamp(HOLDOUT_CUTOFF_UTC):
            raise HoldoutTimestampLeakageError(
                f"HOLDOUT LEAKAGE: Max timestamp {max_ts} violates cutoff {HOLDOUT_CUTOFF_UTC}"
            )

        # 4. Construct Metadata Matrix
        metadata_df = pd.DataFrame(index=df_usable.index)
        metadata_df[METADATA_SCHEMA.row_id] = np.arange(len(df_usable), dtype=np.int64)
        metadata_df[METADATA_SCHEMA.decision_timestamp] = df_usable["decision_timestamp"]
        metadata_df[METADATA_SCHEMA.feature_available_at] = pd.to_datetime(
            df_usable["feature_available_at"], utc=True
        )
        metadata_df[METADATA_SCHEMA.symbol] = "XAUUSD"
        metadata_df[METADATA_SCHEMA.data_source] = "dukascopy"

        # 5. Extract and Validate Causal Features (X)
        for col in FEATURE_ALLOWLIST:
            if col not in df_usable.columns:
                raise ValueError(f"Required approved feature '{col}' missing from source data.")

        features_df = df_usable[list(FEATURE_ALLOWLIST)].copy()
        validate_feature_columns(list(features_df.columns))

        # Check for NaN in features
        feature_nans = features_df.isna().sum().sum()
        if feature_nans > 0:
            raise ValueError(f"NaN DETECTED IN FEATURES: Found {feature_nans} null values across usable features.")

        # 6. Extract and Validate Targets (y)
        targets_df = pd.DataFrame(index=df_usable.index)
        targets_df[TARGET_SCHEMA.directional_target] = df_usable["label"].astype(np.int32)
        targets_df[TARGET_SCHEMA.barrier_hit] = df_usable["barrier_hit"].astype(str)
        targets_df[TARGET_SCHEMA.label_status] = df_usable["label_status"].astype(str)
        targets_df[TARGET_SCHEMA.long_net_pnl] = df_usable["long_net_pnl"].astype(np.float64)
        targets_df[TARGET_SCHEMA.short_net_pnl] = df_usable["short_net_pnl"].astype(np.float64)

        # Realized net PnL corresponding to directional label
        labels = targets_df[TARGET_SCHEMA.directional_target].to_numpy()
        long_pnl = targets_df[TARGET_SCHEMA.long_net_pnl].to_numpy()
        short_pnl = targets_df[TARGET_SCHEMA.short_net_pnl].to_numpy()
        net_pnl_arr = np.where(labels == 1, long_pnl, np.where(labels == -1, short_pnl, 0.0))
        targets_df[TARGET_SCHEMA.net_pnl] = net_pnl_arr

        # Execution bucket timestamps
        targets_df[TARGET_SCHEMA.entry_timestamp] = pd.to_datetime(df_usable["entry_timestamp"], utc=True)
        targets_df[TARGET_SCHEMA.entry_bucket_timestamp] = targets_df[TARGET_SCHEMA.entry_timestamp]

        # Conservative event-end timestamp: closing boundary of the exit M1 candle (detection bucket start + 1 min)
        raw_exit_bucket = pd.to_datetime(df_usable["event_end_timestamp"], utc=True)
        targets_df[TARGET_SCHEMA.event_end_timestamp] = raw_exit_bucket + pd.Timedelta(minutes=1)
        targets_df[TARGET_SCHEMA.exit_timestamp] = targets_df[TARGET_SCHEMA.event_end_timestamp]

        # Label availability timestamp: conservative event-end + quantitative latency (100ms)
        targets_df[TARGET_SCHEMA.label_available_at] = (
            targets_df[TARGET_SCHEMA.event_end_timestamp] + pd.Timedelta(milliseconds=100)
        )

        targets_df[TARGET_SCHEMA.entry_price] = df_usable["entry_price"].astype(np.float64)
        targets_df[TARGET_SCHEMA.exit_price] = df_usable["exit_price"].astype(np.float64)
        targets_df[TARGET_SCHEMA.holding_duration_minutes] = df_usable["holding_duration_minutes"].astype(np.int32)

        validate_target_columns(list(targets_df.columns))

        # 7. Mathematical Schema Separation Enforcement
        validate_schema_separation(features_df, targets_df)

        # 8. Assemble Consolidated Output Dataset
        # Columns ordering: Metadata (5) + Features (376) + Targets (14) = 395 columns
        output_df = pd.concat([metadata_df, features_df, targets_df], axis=1)

        # 9. Save Dataset to Parquet
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output_df.to_parquet(
            self.dataset_path,
            index=False,
            engine="pyarrow",
            compression="snappy",
        )
        logger.info(f"Saved {len(output_df)} development rows to {self.dataset_path}")

        # Compute dataset SHA-256
        dataset_sha256 = compute_file_sha256(self.dataset_path)

        # 10. Generate and Save Manifest
        manifest = DatasetManifest(
            dataset_id="XAUUSD_M5_DEVELOPMENT_2022_2025",
            dataset_file=self.dataset_path.name,
            dataset_sha256=dataset_sha256,
            source_labels_file=str(self.source_labels_path),
            source_labels_sha256=source_labels_hash,
            total_usable_rows=usable_count,
            warmup_rows_excluded=warmup_count,
            entry_unavailable_rows_excluded=entry_unavail_count,
            start_decision_timestamp_utc=str(df_usable["decision_timestamp"].min()),
            end_decision_timestamp_utc=str(df_usable["decision_timestamp"].max()),
            feature_count=len(FEATURE_ALLOWLIST),
            numeric_feature_count=len(NUMERIC_FEATURES),
            categorical_feature_count=len(CATEGORICAL_FEATURES),
            feature_schema_hash=compute_schema_hash(FEATURE_ALLOWLIST),
            target_count=len(TARGET_COLUMNS),
            target_schema_hash=compute_schema_hash(TARGET_COLUMNS),
            metadata_count=len(METADATA_COLUMNS),
            metadata_schema_hash=compute_schema_hash(METADATA_COLUMNS),
            created_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        manifest.save(self.manifest_path)
        logger.info(f"Saved manifest to {self.manifest_path}")

        return output_df, manifest

    def load_development_dataset(self) -> pd.DataFrame:
        """
        Load the verified development dataset and validate cryptographic integrity against manifest.
        """
        if not self.dataset_path.exists():
            raise FileNotFoundError(f"Development dataset not found: {self.dataset_path}")
        if not self.manifest_path.exists():
            raise FileNotFoundError(f"Dataset manifest not found: {self.manifest_path}")

        # Verify checksum
        actual_hash = compute_file_sha256(self.dataset_path)
        with open(self.manifest_path, "r", encoding="utf-8") as f:
            manifest_dict = json.load(f)
        expected_hash = manifest_dict["dataset_sha256"]

        if actual_hash != expected_hash:
            raise ValueError(
                f"CRYPTOGRAPHIC INTEGRITY MISMATCH: {self.dataset_path} hash {actual_hash} != {expected_hash}"
            )

        return pd.read_parquet(self.dataset_path)

    @staticmethod
    def get_features_and_targets(
        df: pd.DataFrame,
    ) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        """
        Extract clean (X, y, metadata) matrices from the consolidated development dataset.
        
        Enforces strict schema validation:
        - X contains ONLY approved FEATURE_ALLOWLIST columns.
        - y contains ONLY approved TARGET_COLUMNS.
        - metadata contains ONLY approved METADATA_COLUMNS.
        - X and y are mathematically disjoint.
        """
        # Validate columns
        feature_cols = [c for c in df.columns if c in FEATURE_ALLOWLIST]
        target_cols = [c for c in df.columns if c in TARGET_COLUMNS]
        metadata_cols = [c for c in df.columns if c in METADATA_COLUMNS]

        validate_feature_columns(feature_cols)
        validate_target_columns(target_cols)

        X = df[feature_cols].copy()
        y = df[target_cols].copy()
        metadata = df[metadata_cols].copy()

        # Set index to decision_timestamp if present
        if METADATA_SCHEMA.decision_timestamp in metadata.columns:
            ts_index = metadata[METADATA_SCHEMA.decision_timestamp]
            X.index = ts_index
            y.index = ts_index
            metadata.index = ts_index

        validate_schema_separation(X, y)
        return X, y, metadata
