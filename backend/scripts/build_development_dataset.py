#!/usr/bin/env python3
"""
CLI Script to Build Development Dataset and Generate Purged Walk-Forward Splits.
Phase 4 Step 3: Dataset Builder and Purged Walk-Forward Validation Engine.
"""

import argparse
import logging
import sys
from pathlib import Path

from backend.app.quant.ml.dataset_builder import DevelopmentDatasetBuilder
from backend.app.quant.ml.walk_forward import PurgedWalkForwardSplitter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("build_development_dataset")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build development dataset and walk-forward splits.")
    parser.add_argument(
        "--source-labels",
        type=str,
        default="data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet",
        help="Path to development labeled dataset",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="data/datasets/XAUUSD",
        help="Output directory for development dataset",
    )
    parser.add_argument(
        "--manifest-dir",
        type=str,
        default="data/manifests/walk_forward",
        help="Directory to save walk-forward manifests",
    )
    parser.add_argument(
        "--embargo-bars",
        type=int,
        default=16,
        help="Number of M5 bars for embargo buffer (default 16 bars = 80 min)",
    )
    args = parser.parse_args()

    logger.info("=" * 70)
    logger.info("PHASE 4 STEP 3: DEVELOPMENT DATASET BUILDER & PURGED WALK-FORWARD")
    logger.info("=" * 70)

    # 1. Build Development Dataset
    builder = DevelopmentDatasetBuilder(
        source_labels_path=Path(args.source_labels),
        output_dir=Path(args.output_dir),
    )
    df, manifest = builder.build_development_dataset()

    logger.info("=" * 70)
    logger.info("DATASET BUILD COMPLETED")
    logger.info(f"Dataset File: {manifest.dataset_file}")
    logger.info(f"Dataset SHA-256: {manifest.dataset_sha256}")
    logger.info(f"Usable Rows: {manifest.total_usable_rows:,}")
    logger.info(f"Feature Columns (X): {manifest.feature_count} ({manifest.numeric_feature_count} numeric, {manifest.categorical_feature_count} categorical)")
    logger.info(f"Target Columns (y): {manifest.target_count}")
    logger.info(f"Metadata Columns: {manifest.metadata_count}")
    logger.info(f"Feature Schema Hash: {manifest.feature_schema_hash}")
    logger.info(f"Target Schema Hash: {manifest.target_schema_hash}")
    logger.info("=" * 70)

    # 2. Generate Purged Walk-Forward Splits
    splitter = PurgedWalkForwardSplitter(
        embargo_bars=args.embargo_bars,
        manifest_dir=Path(args.manifest_dir),
    )
    folds = splitter.generate_splits(df, source_dataset_hash=manifest.dataset_sha256)

    logger.info("=" * 70)
    logger.info(f"GENERATED {len(folds)} PURGED WALK-FORWARD SPLITS")
    logger.info("=" * 70)
    for fold in folds:
        m = fold.manifest
        logger.info(
            f"Fold {m.fold_index} [{m.fold_id}] ({m.validation_name}): "
            f"Train={m.final_train_count:,} (Raw={m.initial_train_count:,}, Purged={m.purged_count}, Embargoed={m.embargoed_count}) | "
            f"Val={m.val_count:,} | Overlap-Free: {m.is_leak_free}"
        )
    logger.info("=" * 70)


if __name__ == "__main__":
    main()
