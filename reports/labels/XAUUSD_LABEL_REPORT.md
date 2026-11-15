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

## 2. Directional Barrier Collisions & Resolution Reconciliation

Because barrier checks traverse high-resolution 1-minute OHLC extremes over 16-bar horizons, intrabar spikes can touch both Take-Profit and Stop-Loss boundaries simultaneously.
- **Directional Stop-Loss Priority**:
  - Long dual-touch collision resolves to **Lower Stop-Loss** (`LOWER_STOP_LOSS`, $SL < \text{entry}$).
  - Short dual-touch collision resolves to **Upper Stop-Loss** (`UPPER_STOP_LOSS`, $SL > \text{entry}$).
  - Neither collision can ever resolve to a Take-Profit or produce a positive return.
  - All 202 collision observations result in `label = 0` (WAIT) and `label_status = "STOPPED_OUT"`.

### Collision Reconciliation Table (Development Partition: 273,713 Usable Bars)
| Metric | Event Count | Description |
| :--- | :---: | :--- |
| **Long Directional Collisions** | **106** | Long touched both $TP$ and $SL$ within same M1 bar (resolved as `LOWER_STOP_LOSS`) |
| **Short Directional Collisions** | **106** | Short touched both $TP$ and $SL$ within same M1 bar (resolved as `UPPER_STOP_LOSS`) |
| **Total Directional Collision Events** | **212** | Sum of directional collision occurrences (106 + 106) |
| **Dual-Direction Collision Bars** | **10** | Observations where BOTH Long and Short experienced collisions |
| **Unique Collision Observations** | **202** | Unique M5 bars with at least one collision (106 + 106 - 10 = 202) |
| **Unresolved Ambiguous Records** | **0** | Deterministically resolved via directional Stop-Loss priority |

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
UPPER_TAKE_PROFIT     :  54,330 (19.85%)
LOWER_TAKE_PROFIT     :  54,232 (19.81%)
VERTICAL_EXPIRY       :  45,168 (16.50%)
============================================================
```

---

## 4. Final Sealed Holdout Governance Architecture (January – October 2026)

- **Dataset File**: `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`
- **Total Observations**: **59,123 bars**
- **Date Range**: 2026-01-01 00:00:00 UTC to 2026-10-30 20:59:00 UTC
- **SHA-256 Checksum**: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`

### Multi-Layer Holdout Governance Architecture
1. **Layer A — File Separation**: The holdout partition is stored in a separate directory path (`data/holdout/`) completely distinct from the model training directory (`data/labels/`). There is no unpartitioned master labeled file.
2. **Layer B — Programmatic Access Control**: The institutional loader (`training_loader.py`) enforces strict path blocking against `data/holdout/`, rejects directory globs/wildcards, and inspects timestamps to fail if any record has timestamp >= 2026-01-01 UTC.
3. **Layer C — Cryptographic Integrity**: The SHA-256 checksum (`e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`) verifies file immutability and detects unauthorized modification without opening the dataset.
4. **Layer D — Historical Usage Transparency**: Row-level holdout labels were generated during the historical batch pipeline run, but aggregate holdout performance metrics (class distributions, barrier hits, win rate, Sharpe) remain strictly uninspected, unsummarized, and unused.

> [!CAUTION]
> **Shared Filesystem Limitation**: Because the development environment and holdout partition reside on the same Linux filesystem, programmatic loader guards can be bypassed by unconstrained shell commands or custom scripts. True physical isolation would require network air-gapping or HSM-encrypted key separation.

---

## 5. Storage Inventory

| Partition | Path | Rows | Size | SHA-256 Checksum |
| :--- | :--- | :---: | :---: | :--- |
| **Development (2022–2025)** | `data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet` | 283,676 | 248.72 MB | `bf1816cb818c388af357c29c04ec1aa8af9cc12f07a349766e6fe57672cdd0dd` |
| **Sealed Holdout (2026)** | `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` | 59,123 | 56.65 MB | `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa` |
