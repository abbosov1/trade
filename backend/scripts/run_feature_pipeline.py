#!/usr/bin/env python3
"""
CLI Execution Script for Feature Engineering Pipeline.
Generates institutional multi-timeframe feature Parquet datasets for XAU/USD Gold.
"""

import argparse
import logging
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.app.quant.features.pipeline import (
    FeaturePipeline,
    FeaturePipelineSecurityError,
    HoldoutAccessViolationError,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("run_feature_pipeline")


def main():
    parser = argparse.ArgumentParser(
        description="Institutional Feature Engineering Pipeline for XAU/USD Gold."
    )
    parser.add_argument(
        "--data-dir",
        type=str,
        required=True,
        help="Explicit path to approved multi-timeframe Parquet directory containing M5, M15, H1, H4 inputs.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="data/features/XAUUSD",
        help="Output directory for generated feature datasets (default: data/features/XAUUSD).",
    )
    parser.add_argument(
        "--warmup-bars",
        type=int,
        default=200,
        help="Warmup bars count (default: 200).",
    )

    args = parser.parse_args()

    logger.info("Starting Master Feature Engineering Pipeline for XAU/USD Gold...")
    try:
        pipeline = FeaturePipeline(
            parquet_lake_dir=args.data_dir,
            features_output_dir=args.output_dir,
            warmup_bars=args.warmup_bars,
        )
        df, summary = pipeline.build_m5_feature_dataset()
    except (FeaturePipelineSecurityError, HoldoutAccessViolationError, ValueError, FileNotFoundError) as e:
        logger.error(f"Pipeline execution rejected: {e}")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("FEATURE PIPELINE EXECUTION SUMMARY")
    print("=" * 60)
    for k, v in summary.items():
        print(f"  {k:20s}: {v}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
