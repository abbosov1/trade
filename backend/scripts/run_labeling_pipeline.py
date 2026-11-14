#!/usr/bin/env python3
"""
CLI Execution Script for Triple-Barrier Labeling Pipeline.
Applies rigorous institutional 3-class labeling to XAU/USD Gold M5 features.
"""

import logging
import sys
from pathlib import Path
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.app.quant.labeling.triple_barrier import TripleBarrierLabeler, TripleBarrierConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("run_labeling_pipeline")


def main():
    logger.info("Starting Triple-Barrier Labeling Pipeline for XAU/USD Gold...")
    features_path = Path("data/features/XAUUSD/XAUUSD_M5_features.parquet")
    m1_path = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet")
    output_dir = Path("data/labels/XAUUSD")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / "XAUUSD_M5_labeled.parquet"

    if not features_path.exists():
        raise FileNotFoundError(f"Feature dataset not found at {features_path}. Run feature pipeline first.")
    if not m1_path.exists():
        raise FileNotFoundError(f"M1 dataset not found at {m1_path}.")

    logger.info("Loading M5 feature dataset and M1 price action...")
    df_features_m5 = pd.read_parquet(features_path)
    df_m1 = pd.read_parquet(m1_path)

    config = TripleBarrierConfig()
    labeler = TripleBarrierLabeler(config=config)

    df_labeled = labeler.label_dataset(df_features_m5, df_m1)

    logger.info(f"Saving labeled dataset to {output_file}...")
    table = pa.Table.from_pandas(df_labeled)
    pq.write_table(table, output_file, compression="zstd")

    # Metrics summary
    usable = df_labeled[df_labeled["label_status"] != "WARMUP_OR_UNAVAILABLE"]
    label_counts = usable["label"].value_counts()
    status_counts = usable["label_status"].value_counts()
    barrier_counts = usable["barrier_hit"].value_counts()

    print("\n" + "=" * 60)
    print("TRIPLE-BARRIER LABELING EXECUTION SUMMARY")
    print("=" * 60)
    print(f"Total Rows Processed   : {len(df_labeled)}")
    print(f"Usable Labeled Rows    : {len(usable)}")
    print(f"Warmup / Excluded Rows : {len(df_labeled) - len(usable)}")
    print("\nTarget Label Distribution:")
    for lbl, count in label_counts.items():
        name = "BUY (+1)" if lbl == 1 else ("SELL (-1)" if lbl == -1 else "WAIT (0)")
        pct = (count / len(usable)) * 100.0
        print(f"  {name:12s}: {count:6d} ({pct:5.1f}%)")

    print("\nBarrier Hit Distribution:")
    for bar, count in barrier_counts.items():
        pct = (count / len(usable)) * 100.0
        print(f"  {bar:22s}: {count:6d} ({pct:5.1f}%)")

    print("\nLabel Status Breakdown:")
    for st, count in status_counts.items():
        pct = (count / len(usable)) * 100.0
        print(f"  {st:22s}: {count:6d} ({pct:5.1f}%)")

    print("=" * 60)
    print(f"Dataset successfully persisted -> {output_file}\n")


if __name__ == "__main__":
    main()
