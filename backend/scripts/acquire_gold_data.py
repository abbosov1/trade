import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.app.quant.data.dukascopy_adapter import DukascopyGoldAdapter


def main():
    print("=== Starting Real Historical XAU/USD Gold Acquisition (Phase 0.5) ===")
    adapter = DukascopyGoldAdapter(storage_root="./data")

    # Target: 1 full month of real institutional XAU/USD M1 data
    date_from = "2024-05-01"
    date_to = "2024-05-31"

    print(f"Step 1: Downloading genuine XAU/USD M1 historical data ({date_from} to {date_to})...")
    saved_files = adapter.download_m1_dataset(date_from=date_from, date_to=date_to, price_types=("bid", "ask"))
    print(f"Downloaded files: {saved_files}")

    print("Step 2: Processing and merging Bid/Ask quotes with quality validation...")
    df_m1, quality_report = adapter.process_and_merge_quotes(
        bid_csv_path=saved_files["bid"],
        ask_csv_path=saved_files.get("ask")
    )
    print(f"Processed {len(df_m1)} M1 rows. Quality report: {quality_report}")

    print("Step 3: Saving canonical XAUUSD_M1.parquet dataset...")
    m1_parquet = adapter.save_parquet(df_m1, filename="XAUUSD_M1.parquet")
    print(f"Parquet saved to: {m1_parquet}")

    print("Step 4: Resampling to higher timeframes (M5, M15, H1, H4, D1)...")
    resampled = adapter.resample_timeframes(df_m1)
    for tf, path in resampled.items():
        print(f"  - {tf}: {path}")

    print("Step 5: Exporting data quality reports...")
    report_json = adapter.export_quality_report(quality_report)
    print(f"Quality report exported to: {report_json}")
    print("=== XAU/USD Phase 0.5 Data Acquisition Completed Successfully! ===")


if __name__ == "__main__":
    main()
