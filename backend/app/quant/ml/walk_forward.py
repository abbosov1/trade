"""
Institutional Purged Walk-Forward Validation Engine for XAU/USD Gold.

Implements Marcos López de Prado's event-based purging and embargo methodology:
1. Event-based Purging:
   Any training observation whose label event interval overlaps the validation period
   (t_end >= T_val_start) is strictly purged from training.
2. Post-Training Embargo:
   A configurable buffer (default 16 M5 bars = 80 minutes) immediately preceding
   the validation boundary is embargoed to prevent serial correlation and autoregressive leakage.
3. Chronological Walk-Forward Folds:
   Expanding training window with sequential out-of-sample quarterly validation windows across 2024-2025.
4. Independent Machine-Readable Manifests:
   Each fold emits a cryptographic manifest recording exact boundary timestamps, row counts,
   purged counts, embargo counts, and schema hashes.
"""

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backend.app.quant.ml.schemas import (
    FEATURE_ALLOWLIST,
    METADATA_SCHEMA,
    TARGET_COLUMNS,
    TARGET_SCHEMA,
    compute_schema_hash,
)

logger = logging.getLogger(__name__)

DEFAULT_MANIFEST_DIR = Path("data/manifests/walk_forward")


@dataclass(frozen=True)
class WalkForwardFoldConfig:
    """Configuration for a single walk-forward split."""
    fold_id: str
    val_name: str
    val_start_utc: str
    val_end_utc: str


# Institutional expanding quarterly folds across the 2024-2025 out-of-sample development evaluation period
DEFAULT_QUARTERLY_FOLDS: Tuple[WalkForwardFoldConfig, ...] = (
    WalkForwardFoldConfig("fold_1_2024_Q1", "2024Q1", "2024-01-01 00:00:00+00:00", "2024-03-31 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_2_2024_Q2", "2024Q2", "2024-04-01 00:00:00+00:00", "2024-06-30 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_3_2024_Q3", "2024Q3", "2024-07-01 00:00:00+00:00", "2024-09-30 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_4_2024_Q4", "2024Q4", "2024-10-01 00:00:00+00:00", "2024-12-31 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_5_2025_Q1", "2025Q1", "2025-01-01 00:00:00+00:00", "2025-03-31 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_6_2025_Q2", "2025Q2", "2025-04-01 00:00:00+00:00", "2025-06-30 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_7_2025_Q3", "2025Q3", "2025-07-01 00:00:00+00:00", "2025-09-30 23:59:59+00:00"),
    WalkForwardFoldConfig("fold_8_2025_Q4", "2025Q4", "2025-10-01 00:00:00+00:00", "2025-12-31 23:59:59+00:00"),
)


@dataclass(frozen=True)
class WalkForwardFoldManifest:
    """Machine-readable manifest for an individual walk-forward fold."""
    fold_id: str
    fold_index: int
    validation_name: str
    train_start_utc: str
    train_end_utc: str
    val_start_utc: str
    val_end_utc: str
    initial_train_count: int
    purged_count: int
    embargoed_count: int
    final_train_count: int
    val_count: int
    max_train_event_end_utc: str
    max_train_label_available_utc: str
    min_val_decision_utc: str
    is_leak_free: bool
    feature_schema_hash: str
    target_schema_hash: str
    source_dataset_hash: str
    split_config_hash: str
    created_at_utc: str

    def to_dict(self) -> Dict[str, any]:
        return asdict(self)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)


@dataclass
class WalkForwardFold:
    """Represents the resolved indices and metadata for an evaluated walk-forward fold."""
    manifest: WalkForwardFoldManifest
    train_indices: np.ndarray
    val_indices: np.ndarray
    purged_indices: np.ndarray
    embargoed_indices: np.ndarray

    def verify_zero_overlap(self, df: pd.DataFrame) -> None:
        """
        Verify with mathematical certainty that no training event overlaps validation.
        """
        if len(self.train_indices) == 0 or len(self.val_indices) == 0:
            return

        t_avail_col = (
            TARGET_SCHEMA.label_available_at
            if TARGET_SCHEMA.label_available_at in df.columns
            else TARGET_SCHEMA.event_end_timestamp
        )
        t_end_col = TARGET_SCHEMA.event_end_timestamp
        t_dec_col = METADATA_SCHEMA.decision_timestamp

        train_t_avail = pd.to_datetime(df.iloc[self.train_indices][t_avail_col], utc=True)
        train_t_end = pd.to_datetime(df.iloc[self.train_indices][t_end_col], utc=True)
        val_t_dec = pd.to_datetime(df.iloc[self.val_indices][t_dec_col], utc=True)

        max_train_avail = train_t_avail.max()
        max_train_end = train_t_end.max()
        min_val_dec = val_t_dec.min()

        if max_train_avail >= min_val_dec or max_train_end >= min_val_dec:
            raise ValueError(
                f"CRITICAL PURGING FAILURE in {self.manifest.fold_id}: "
                f"max training label avail {max_train_avail} (end: {max_train_end}) >= min validation decision {min_val_dec}"
            )


@dataclass(frozen=True)
class WalkForwardManifest:
    """Consolidated manifest containing all walk-forward folds."""
    total_folds: int
    source_dataset_hash: str
    embargo_bars: int
    embargo_minutes: int
    folds: List[Dict[str, any]]
    created_at_utc: str

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2)


class PurgedWalkForwardSplitter:
    """
    Chronological expanding walk-forward split engine with event-based purging and embargo.
    """

    def __init__(
        self,
        embargo_bars: int = 16,
        bar_duration_minutes: int = 5,
        folds_config: Optional[Sequence[WalkForwardFoldConfig]] = None,
        manifest_dir: Optional[Path] = None,
    ):
        self.embargo_bars = embargo_bars
        self.bar_duration_minutes = bar_duration_minutes
        self.embargo_timedelta = pd.Timedelta(minutes=embargo_bars * bar_duration_minutes)
        self.folds_config = tuple(folds_config or DEFAULT_QUARTERLY_FOLDS)
        self.manifest_dir = Path(manifest_dir) if manifest_dir is not None else None

    def generate_splits(
        self,
        df: pd.DataFrame,
        source_dataset_hash: str = "UNKNOWN",
    ) -> List[WalkForwardFold]:
        """
        Generate purged walk-forward splits from the development dataset.
        
        Args:
            df: Consolidated development dataset containing metadata, features, and targets.
            source_dataset_hash: SHA-256 hash of the input dataset for cryptographic tracking.
            
        Returns:
            List[WalkForwardFold]: Resolved folds with train/val indices and manifests.
        """
        logger.info(f"Generating {len(self.folds_config)} purged walk-forward splits...")

        t_dec_col = METADATA_SCHEMA.decision_timestamp
        t_avail_col = (
            TARGET_SCHEMA.label_available_at
            if TARGET_SCHEMA.label_available_at in df.columns
            else TARGET_SCHEMA.event_end_timestamp
        )
        t_end_col = TARGET_SCHEMA.event_end_timestamp

        if t_dec_col not in df.columns:
            raise ValueError(f"Required decision timestamp column '{t_dec_col}' not found.")
        if t_end_col not in df.columns:
            raise ValueError(f"Required event end timestamp column '{t_end_col}' not found.")

        t_decision = pd.to_datetime(df[t_dec_col], utc=True).to_numpy()
        t_label_avail = pd.to_datetime(df[t_avail_col], utc=True).to_numpy()
        t_event_end = pd.to_datetime(df[t_end_col], utc=True).to_numpy()

        feature_hash = compute_schema_hash(FEATURE_ALLOWLIST)
        target_hash = compute_schema_hash(TARGET_COLUMNS)

        resolved_folds: List[WalkForwardFold] = []
        manifest_list: List[Dict[str, any]] = []

        for idx, cfg in enumerate(self.folds_config):
            val_start = pd.Timestamp(cfg.val_start_utc)
            val_end = pd.Timestamp(cfg.val_end_utc)

            # 1. Validation set selection: [val_start, val_end]
            val_mask = (t_decision >= val_start) & (t_decision <= val_end)
            val_indices = np.where(val_mask)[0]

            if len(val_indices) == 0:
                raise ValueError(f"Empty validation set for fold {cfg.fold_id} ({cfg.val_name})")

            # 2. Raw training candidates: t_decision < val_start (strictly prior)
            raw_train_mask = t_decision < val_start
            raw_train_indices = np.where(raw_train_mask)[0]
            initial_train_count = len(raw_train_indices)

            # 3. Event-based Purging:
            # Training samples whose labels were NOT confirmed available before validation start
            # Rule: Purge sample if t_label_avail >= val_start (or t_event_end >= val_start)
            purged_mask = raw_train_mask & (t_label_avail >= val_start)
            purged_indices = np.where(purged_mask)[0]
            purged_count = len(purged_indices)

            # 4. Pre-Validation Training Gap / Embargo:
            # Training samples within pre-validation buffer [val_start - embargo_timedelta, val_start)
            # that were not already purged by label availability
            embargo_start = val_start - self.embargo_timedelta
            embargo_mask = raw_train_mask & (~purged_mask) & (t_decision >= embargo_start)
            embargoed_indices = np.where(embargo_mask)[0]
            embargoed_count = len(embargoed_indices)

            # 5. Final Training Set:
            # Retain samples strictly before embargo window AND whose labels were available before val_start
            final_train_mask = raw_train_mask & (~purged_mask) & (~embargo_mask)
            train_indices = np.where(final_train_mask)[0]
            final_train_count = len(train_indices)

            # 6. Verification and Boundary Metrics
            max_train_end = (
                str(pd.to_datetime(t_event_end[train_indices]).max())
                if final_train_count > 0
                else "N/A"
            )
            max_train_avail = (
                str(pd.to_datetime(t_label_avail[train_indices]).max())
                if final_train_count > 0
                else "N/A"
            )
            min_val_dec = str(pd.to_datetime(t_decision[val_indices]).min())

            is_leak_free = True
            if final_train_count > 0:
                is_leak_free = (pd.to_datetime(max_train_avail) < pd.to_datetime(min_val_dec)) and (
                    pd.to_datetime(max_train_end) < pd.to_datetime(min_val_dec)
                )
                if not is_leak_free:
                    raise ValueError(
                        f"LEAKAGE DETECTED in {cfg.fold_id}: max train label avail {max_train_avail} >= min val dec {min_val_dec}"
                    )

            # Split configuration hash
            split_config_dict = {
                "fold_id": cfg.fold_id,
                "val_start": cfg.val_start_utc,
                "val_end": cfg.val_end_utc,
                "embargo_bars": self.embargo_bars,
                "bar_duration_minutes": self.bar_duration_minutes,
            }
            split_config_hash = hashlib.sha256(
                json.dumps(split_config_dict, sort_keys=True).encode("utf-8")
            ).hexdigest()

            # 7. Fold Manifest
            train_start_str = str(pd.to_datetime(t_decision[train_indices]).min())
            train_end_str = str(pd.to_datetime(t_decision[train_indices]).max())

            fold_manifest = WalkForwardFoldManifest(
                fold_id=cfg.fold_id,
                fold_index=idx + 1,
                validation_name=cfg.val_name,
                train_start_utc=train_start_str,
                train_end_utc=train_end_str,
                val_start_utc=str(pd.to_datetime(t_decision[val_indices]).min()),
                val_end_utc=str(pd.to_datetime(t_decision[val_indices]).max()),
                initial_train_count=initial_train_count,
                purged_count=purged_count,
                embargoed_count=embargoed_count,
                final_train_count=final_train_count,
                val_count=len(val_indices),
                max_train_event_end_utc=max_train_end,
                max_train_label_available_utc=max_train_avail,
                min_val_decision_utc=min_val_dec,
                is_leak_free=is_leak_free,
                feature_schema_hash=feature_hash,
                target_schema_hash=target_hash,
                source_dataset_hash=source_dataset_hash,
                split_config_hash=split_config_hash,
                created_at_utc=datetime.now(timezone.utc).isoformat(),
            )

            # Save fold manifest if explicit output directory is configured
            if self.manifest_dir is not None:
                fold_manifest_path = self.manifest_dir / f"{cfg.fold_id}_manifest.json"
                fold_manifest.save(fold_manifest_path)

            fold_obj = WalkForwardFold(
                manifest=fold_manifest,
                train_indices=train_indices,
                val_indices=val_indices,
                purged_indices=purged_indices,
                embargoed_indices=embargoed_indices,
            )
            fold_obj.verify_zero_overlap(df)

            resolved_folds.append(fold_obj)
            manifest_list.append(fold_manifest.to_dict())

            logger.info(
                f"[{cfg.fold_id}] Train: {final_train_count} (raw: {initial_train_count}, "
                f"purged: {purged_count}, embargoed: {embargoed_count}) | Val: {len(val_indices)} | "
                f"Leak-free: {is_leak_free}"
            )

        # 8. Save Consolidated Walk-Forward Manifest if explicit output directory is configured
        if self.manifest_dir is not None:
            consolidated = WalkForwardManifest(
                total_folds=len(resolved_folds),
                source_dataset_hash=source_dataset_hash,
                embargo_bars=self.embargo_bars,
                embargo_minutes=self.embargo_bars * self.bar_duration_minutes,
                folds=manifest_list,
                created_at_utc=datetime.now(timezone.utc).isoformat(),
            )
            consolidated_path = self.manifest_dir / "walk_forward_manifest.json"
            consolidated.save(consolidated_path)
            logger.info(f"Saved consolidated walk-forward manifest to {consolidated_path}")

        return resolved_folds
