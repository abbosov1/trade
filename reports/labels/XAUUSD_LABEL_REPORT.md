# Triple-Barrier Labeling Audit & Holdout Integrity Report: XAU/USD Gold
**Coverage**: Full Archive 2022-01-02 to 2026-10-30 UTC (342,799 total bars)  
**Development Partition (2022–2025)**: 283,676 bars (273,713 usable post-warmup)  
**Final Sealed Holdout (2026)**: 59,123 bars  
**Primary Cost Model**: `conservative_spot_gold` (commission $0.05/oz, slippage $0.10/oz)  
**Status**: AUDITED & VALIDATED

---

## 1. Development Period Label Distribution (2022–2025)

```
============================================================
DEVELOPMENT PERIOD LABEL DISTRIBUTION (273,713 Usable Bars)
============================================================
WAIT (0)  : 119,983 (43.8%)
BUY (+1)  : 78,184 (28.6%)
SELL (-1) : 75,546 (27.6%)
============================================================
```

```
============================================================
DEVELOPMENT PERIOD BARRIER HIT DISTRIBUTION
============================================================
NO_EDGE               : 119,983 (43.8%)
UPPER_TAKE_PROFIT     : 108,562 (39.7%)
VERTICAL_EXPIRY       :  45,168 (16.5%)
============================================================
```

---

## 2. Final Sealed Holdout Protection (January – October 2026)

In strict accordance with Phase 4 governance, the final holdout period is **sealed**:
- **Dataset File**: `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`
- **Total Observations**: **59,123 bars**
- **Date Range**: 2026-01-01 00:00:00 UTC to 2026-10-30 20:59:00 UTC
- **SHA-256 Checksum**: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`
- **Protection Policy**: **SEALED & LOCKED**. Outcome distributions, barrier hits, and label proportions for 2026 remain uninspected and unexamined. Zero tuning or feature selection may access this holdout.

---

## 3. Dataset Checksums & Parquet Inventory

| Dataset Partition | File Path | Total Rows | File Size | SHA-256 Checksum |
| :--- | :--- | :--- | :--- | :--- |
| **Master Consolidated** | `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` | 342,799 | 298.24 MB | `668b687c21cf38be0b53cbb7786d1661823974683c601683398551be863f16aa` |
| **Development (2022–2025)** | `data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet` | 283,676 | 248.64 MB | `f5b6e9227deeb1112476ff9629dd8496873c3d4d892c78b5b04bf3270acc156f` |
| **Sealed Holdout (2026)** | `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` | 59,123 | 56.65 MB | `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa` |
