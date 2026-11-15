# Triple-Barrier Labeling Audit & Holdout Integrity Report: XAU/USD Gold
**Coverage**: Full Archive 2022-01-02 to 2026-10-30 UTC (342,799 total bars)  
**Development Partition (2022–2025)**: 283,676 bars (273,713 usable post-warmup and entry-available)  
**Final Sealed Holdout (2026)**: 59,123 bars  
**Primary Cost Model**: `conservative_spot_gold` (commission $0.05/oz RT, slippage $0.10/oz RT)  
**Status**: AUDITED & VALIDATED

---

## 1. Exact Dataset Partition Reconciliation

| Category | Development (2022–2025) | Holdout (2026) | Full Dataset (2022–2026) | Description |
| :--- | :---: | :---: | :---: | :--- |
| **Total M5 Observations** | **283,676** | **59,123** | **342,799** | Raw M5 bars from Parquet lake |
| - Warmup Exclusions (`is_warmup = 1`) | 8,891 | 0 | 8,891 | First 200 H4 bars lookback quarantine |
| - Quote-Availability Exclusions | 1,072 | 217 | 1,289 | Next-minute entry bar missing (market closure/halt) |
| **Usable Trading Observations** | **273,713** | **58,906** | **332,619** | Fully valid observations for modeling |

### Detailed Breakdown of the 1,072 Quote-Availability Exclusions (2022–2025)
The 1,072 development rows with `label_status == 'ENTRY_UNAVAILABLE'` were excluded because entering an order at $t_{entry} = t_{decision} + 1\text{ min}$ was impossible due to market halts:
- **774 rows**: Monday–Thursday daily market maintenance breaks (21:00 or 22:00 UTC rollover hour).
- **202 rows**: Friday weekly market closures (21:00 or 22:00 UTC weekend halt).
- **96 rows**: Early holiday market closures (US Memorial Day, Independence Day, Thanksgiving, MLK Day) and brief feed gaps.

---

## 2. Dual-Touch Intrabar Barrier Collisions & Resolution Policy

Because barrier checks traverse high-resolution 1-minute OHLC extremes, high and low prices within an M1 candle can occasionally cross both the Take-Profit and Stop-Loss boundaries simultaneously.
- **Resolution Policy**: Conservative **Stop-Loss First** (`SL_HIT`). Dual-touch collisions are immediately resolved as `LOWER_STOP_LOSS`.
- **Development Period Collision Counts** (273,713 usable bars):
  - Total Bars with Intrabar Collisions: **202** (0.07%)
  - Long Collisions: **106**
  - Short Collisions: **106**
  - Unresolved Ambiguous Records: **0 (0.00%)** (all deterministically resolved by stop-loss priority)

---

## 3. Development Period Label Distribution (2022–2025: 273,713 Usable Bars)

```
============================================================
DEVELOPMENT PERIOD LABEL DISTRIBUTION
============================================================
WAIT (0)  : 119,983 (43.84%)
BUY (+1)  : 78,184 (28.56%)
SELL (-1) : 75,546 (27.60%)
============================================================
```

```
============================================================
DEVELOPMENT PERIOD BARRIER HIT DISTRIBUTION
============================================================
NO_EDGE               : 119,983 (43.84%)
UPPER_TAKE_PROFIT     : 108,562 (39.66%)
VERTICAL_EXPIRY       :  45,168 (16.50%)
============================================================
```

---

## 4. Final Sealed Holdout Isolation (January – October 2026)

- **Dataset File**: `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`
- **Total Observations**: **59,123 bars**
- **Date Range**: 2026-01-01 00:00:00 UTC to 2026-10-30 20:59:00 UTC
- **SHA-256 Checksum**: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`
- **Physical Access Isolation**:
  - The unpartitioned master labeled file has been **completely removed** from `data/labels/XAUUSD/`.
  - Normal training loaders are restricted to `data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet`.
  - Any attempt to load from `data/holdout/` raises a `HoldoutAccessViolationError`.
  - Any training dataset containing timestamps $\ge$ 2026-01-01 raises a `HoldoutTimestampLeakageError`.
  - Holdout outcome distributions and returns remain **strictly sealed and uninspected**.

---

## 5. Storage Inventory

| Partition | Path | Rows | Size | SHA-256 Checksum |
| :--- | :--- | :---: | :---: | :--- |
| **Development (2022–2025)** | `data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet` | 283,676 | 248.70 MB | `0f8eb203a733963558c23ed139821386dd8f949c21bb11902e4f3ba8ebc76ff2` |
| **Sealed Holdout (2026)** | `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` | 59,123 | 53.40 MB | `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa` |
