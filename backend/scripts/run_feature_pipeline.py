#!/usr/bin/env python3
"""
CLI Execution Script for Feature Engineering Pipeline.
Generates institutional multi-timeframe feature Parquet datasets for XAU/USD Gold.
"""

import logging
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.app.quant.features.pipeline import FeaturePipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("run_feature_pipeline")


def main():
    logger.info("Starting Master Feature Engineering Pipeline for XAU/USD Gold...")
    pipeline = FeaturePipeline()
    df, summary = pipeline.build_m5_feature_dataset()

    print("\n" + "=" * 60)
    print("FEATURE PIPELINE EXECUTION SUMMARY")
    print("=" * 60)
    for k, v in summary.items():
        print(f"  {k:20s}: {v}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
