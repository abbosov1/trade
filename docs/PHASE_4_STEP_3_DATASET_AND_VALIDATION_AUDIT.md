# Phase 4 — Step 3 Audit Report
## Development Dataset Builder & Purged Walk-Forward Validation Engine

> [!NOTE]
> **Corrective Audit Notice**: Phase 4 Step 3.1 formalized execution timing, label availability, and schema reconciliation. Phase 4 Step 3.2 performed a full fold reconciliation and warmup audit, verifying the 2022-02-16 08:00 UTC warmup cutoff (0 warmup in any fold), exact partition identity ($132,162 + 141,551 = 273,713$, 0 discrepancy), 100% restoration of excluded observations across expanding folds, and discrete feed-gap mechanics for holding duration. See [`docs/PHASE_4_STEP_3_2_FOLD_RECONCILIATION_AUDIT.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_2_FOLD_RECONCILIATION_AUDIT.md) for full details.

**Instrument**: XAU/USD Spot Gold (USD / Troy Ounce)  
**Historical Period**: 2022-01-02 23:00:00 to 2026-10-30 20:59:00 UTC  
**Milestone**: Phase 4 Step 3 Implementation & Audit  
**Status**: AUDITED, VERIFIED & PASSING (78 Automated Tests)  
**Date**: 2026-11-15  

---

## 1. Starting Commit and Working-Tree Status

- **Baseline Checkpoint**: Phase 4 Step 2.2 commit [`890eef5`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_2_2_AUDIT.md).
- **Working Tree Verification**: Working tree was completely clean prior to Step 3 implementation.
- **Sealed Holdout Partition**: [`data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`](file:///home/abbosov/work/trade/data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet) has an immutable SHA-256 checksum of `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.

---

## 2. Execution-Timing Audit Results

The exact temporal sequence for every observation in the development dataset was audited and verified:

```
[M5 Candle]          [Latency]         [M1 Open Quote]                         [Event End]
t_decision --------> t_available -----> t_entry ------------------------------> t_end
(M5 Close)           (+100ms)          (First executable quote: t_dec + 1m)    (Barrier hit / 80m expiry)
```

### Discrete Sequence Metrics (273,713 Usable Development Rows)
1. **M5 Candle Close ($t_{\text{decision}}$)**: The physical closing boundary of the 5-minute candle (e.g. `2022-02-16 08:00:00 UTC`). All M5 indicator and regime computations consume strictly data up to $t_{\text{decision}}$.
2. **Feature Availability ($t_{\text{available}}$)**: Modeled with a conservative computational processing latency:
   $$t_{\text{available}} = t_{\text{decision}} + 100\text{ ms}$$
   `min(t_available - t_decision) == 100ms` (verified across 100% of rows).
3. **Processing Latency**: $\Delta t_{\text{latency}} = 100\text{ ms}$ ($0.100\text{ seconds}$).
4. **First Executable Quote ($t_{\text{quote\_first}}$)**: The historical market data consists of discrete 1-minute (M1) OHLCV bars. The M1 bar at $t_{\text{decision}}$ represents $[t_{\text{decision}}, t_{\text{decision}} + 1\text{ min})$; its open quote arrived at $t_{\text{decision}} + 0.000\text{ s}$, which physically precedes $t_{\text{available}}$ ($+0.100\text{ s}$). Therefore, under 1-minute discrete data, that quote cannot be traded. The earliest discrete quote arriving strictly after $t_{\text{available}}$ is the open of the subsequent M1 candle ($t_{\text{decision}} + 1\text{ min}$).
5. **Actual Entry Timestamp ($t_{\text{entry}}$)**:
   $$t_{\text{entry}} = t_{\text{decision}} + 1\text{ min}$$
   Execution occurs at executable quote:
   - For LONG: $Ask_{\text{entry}} = \text{M1}[t_{\text{entry}}].ask$
   - For SHORT: $Bid_{\text{entry}} = \text{M1}[t_{\text{entry}}].bid$
   `min(t_entry - t_available) == 59.900 seconds` (verified across 100% of rows).
6. **Market Closure / Halt Protection**: If the market is halted at $t_{\text{entry}}$ (774 daily rollover halts, 202 Friday weekly closes, 96 holiday closures), no valid M1 quote exists. Rather than generating an artificial quote, the pipeline marks `label_status = "ENTRY_UNAVAILABLE"` and quarantines the record from training.
7. **Label Event End ($t_{\text{end}}$)**: The timestamp when the trade resolves:
   $$t_{\text{entry}} \le t_{\text{end}} \le t_{\text{entry}} + 80\text{ min}$$
   `All t_end >= t_entry == True` (verified across 100% of rows).

---

## 3. Feature Allowlist and Target Schema

### Feature Allowlist (`FEATURE_ALLOWLIST`: 376 Columns)
Features are strictly causal, point-in-time, and pre-decision. An immutable tuple of 376 feature column names is defined in [`backend/app/quant/ml/schemas.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py):
- **Numeric Features (368 columns)**: Price, volume, spread, volatility estimators (Parkinson, Garman-Klass, Realized Volatility), moving average slopes, distances to EMAs, momentum oscillators (RSI, MACD, Stochastics, Williams %R), Choppiness Index, ADX, plus aligned multi-timeframe equivalents from M15, H1, and H4.
- **Categorical Features (8 columns)**: `session_name`, `market_regime`, `m15_session_name`, `m15_market_regime`, `h1_session_name`, `h1_market_regime`, `h4_session_name`, `h4_market_regime`.
- **Feature Schema Hash**: `4a405195fd718a65e55d9a4b7a6da7dce264325539ab8c70308b36dd183bcfba`.

### Target Schema (`TARGET_SCHEMA`: 12 Columns)
Targets represent future outcomes generated by the triple-barrier labeling engine:
- Directional target: `label` (int32: -1 for SELL, 0 for WAIT, +1 for BUY).
- Event outcomes: `barrier_hit` (str), `label_status` (str).
- Realized returns: `long_net_pnl` (float64), `short_net_pnl` (float64), `net_pnl` (float64, directional return).
- Event timestamps: `entry_timestamp` (datetime64[ns, UTC]), `event_end_timestamp` (datetime64[ns, UTC]), `exit_timestamp` (datetime64[ns, UTC]).
- Execution prices: `entry_price` (float64), `exit_price` (float64).
- Duration: `holding_duration_minutes` (int32).
- **Target Schema Hash**: `3253e53c236528bc62ec5a8d07d829ef99b46cb41c2ae5859ced8d8cff90fc95`.

### Metadata Schema (`METADATA_SCHEMA`: 5 Columns)
Audit and provenance fields: `row_id`, `decision_timestamp`, `feature_available_at`, `symbol`, `data_source`.
- **Metadata Schema Hash**: `e680a6d0ca000b0994f31cfa04e9c7041697ae6bfb4c107beceae75f4bcce9e1`.

### Disjointness and Anti-Leakage Contract
- Feature and Target sets are strictly disjoint:
  $$\text{FEATURE\_ALLOWLIST} \cap \text{TARGET\_COLUMNS} = \emptyset$$
- Any forbidden column or keyword (`label`, `barrier`, `pnl`, `exit_price`, etc.) inserted into a feature matrix is immediately caught by [`validate_feature_columns`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py#L905) and raises [`TargetLeakageError`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py#L18).

---

## 4. Development Dataset Construction Method

The dataset builder [`DevelopmentDatasetBuilder`](file:///home/abbosov/work/trade/backend/app/quant/ml/dataset_builder.py):
1. Loads the development partition using the secure [`load_development_labeled_dataset`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py) loader.
2. Rejects holdout paths, directory scans, and wildcards.
3. Excludes 8,891 H4 warmup rows (`is_warmup == 1`).
4. Excludes 1,072 quote-unavailable rows (`label_status == 'ENTRY_UNAVAILABLE'`).
5. Validates that all timestamps are monotonic ascending, in UTC, and strictly $< 2026-01-01\text{ UTC}$.
6. Assembles metadata (5 cols), causal features (376 cols), and targets (12 cols) into a single consolidated table of 393 columns.
7. Saves the dataset to [`data/datasets/XAUUSD/development_dataset.parquet`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset.parquet) and writes the cryptographic manifest [`data/datasets/XAUUSD/development_dataset_manifest.json`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset_manifest.json).

---

## 5. Dataset Row Counts

| Partition / Stage | Row Count | Status | Notes |
| :--- | :---: | :---: | :--- |
| **Raw Development Ingestion** | 283,676 | Ingested | 2022-01-01 to 2025-12-31 UTC |
| **Quarantined Warmup Rows** | 8,891 | Excluded | H4 200-bar lookback initialization (`is_warmup == 1`) |
| **Post-Warmup Rows** | 274,785 | Filtered | 100% non-null across all 380 features |
| **Quote-Unavailable Rows** | 1,072 | Excluded | Market closures/halts at $t_{\text{entry}}$ (`ENTRY_UNAVAILABLE`) |
| **Final Usable Development Rows** | **273,713** | **Active** | Usable training and walk-forward validation observations |
| **Feature NaNs across Usable Rows** | **0 (0.00%)** | Clean | Zero missing values |
| **Duplicate Timestamps** | **0** | Clean | Strictly monotonic unique decision timestamps |

- **Output File**: `data/datasets/XAUUSD/development_dataset.parquet`
- **Output SHA-256**: `d37355c08fc5c896691c3ba6c5f987ba636d04e5441fba20542deeafaee43ec3`

---

## 6. Walk-Forward Fold Design

The walk-forward validation engine [`PurgedWalkForwardSplitter`](file:///home/abbosov/work/trade/backend/app/quant/ml/walk_forward.py) evaluates models across **8 chronological expanding-window folds** covering 2024 and 2025:
- **Initial Training Window**: 2022-02-16 to 2023-12-31 UTC (~22.5 months, 132,162 usable bars).
- **Validation Windows**: 8 consecutive calendar quarters ($Q1\text{ 2024}$ through $Q4\text{ 2025}$), each containing ~17,200 to 18,100 M5 observations (~65 trading days).
- **Expanding Training Architecture**: As validation moves forward from $Q1\text{ 2024}$ to $Q4\text{ 2025}$, the training window expands chronologically, incorporating prior quarters into training.

---

## 7. Purging Interval Convention

### Definition & Boundary Rule
- Let a validation window be defined by $[T_{\text{val\_start}}, T_{\text{val\_end}}]$.
- A training candidate sample $i$ has decision timestamp $t_{\text{decision}, i} < T_{\text{val\_start}}$, and label event resolution timestamp $t_{\text{end}, i}$.
- **Purging Condition**:
  $$\text{Purge sample } i \iff t_{\text{end}, i} \ge T_{\text{val\_start}}$$
- **Retention Condition**:
  $$\text{Retain sample } i \iff t_{\text{end}, i} < T_{\text{val\_start}}$$
- **Endpoint Ambiguity Resolution**: Samples whose label events closed *exactly* at $T_{\text{val\_start}}$ are strictly purged to eliminate any endpoint overlap ambiguity.

---

## 8. 80-Minute Wall-Clock Pre-Validation Training Gap

- **Gap Horizon**: 16 M5 bars ($16 \times 5\text{ minutes} = 80\text{ minutes}$), matching the vertical barrier horizon $H = 16$.
- **Gap Window**: $[T_{\text{val\_start}} - 80\text{ minutes}, T_{\text{val\_start}})$.
- **Gap Rule**: Any training sample whose decision timestamp falls within this 80-minute pre-validation buffer, and was not already purged by event overlap, is quarantined as `PRE_VALIDATION_GAP`.
- **Operating Mechanics**: Corresponds to exactly 16 eligible M5 intervals under continuous trading conditions, but is a wall-clock construct rather than a universal guarantee of 16 observations when markets are halted (e.g. over weekends or New Year closures).
- **Distinction from Post-Validation Embargo**: This buffer operates strictly *prior* to validation to prevent pre-validation label overlap and serial correlation. In expanding-window walk-forward validation where validation is terminal, no post-validation training exists; thus, it is not a general post-validation embargo.

---

## 9. Fold-by-Fold Row Counts

| Fold ID | Validation Quarter | Raw Train | Purged Rows | Pre-Val Gap | Final Train Rows | Validation Rows | Max Train Event End | Min Val Decision | Event Overlap Status |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fold 1** | **2024Q1** | 132,162 | 0 | 0 | **132,162** | 17,277 | 2023-12-29 21:58:00 UTC | 2024-01-01 23:05:00 UTC | No Overlap Detected |
| **Fold 2** | **2024Q2** | 149,439 | 5 | 11 | **149,423** | 17,815 | 2024-03-31 22:38:00 UTC | 2024-04-01 00:00:00 UTC | No Overlap Detected |
| **Fold 3** | **2024Q3** | 167,254 | 11 | 5 | **167,238** | 18,090 | 2024-06-30 22:38:00 UTC | 2024-07-01 00:00:00 UTC | No Overlap Detected |
| **Fold 4** | **2024Q4** | 185,344 | 15 | 1 | **185,328** | 17,738 | 2024-09-30 22:38:00 UTC | 2024-10-01 00:00:00 UTC | No Overlap Detected |
| **Fold 5** | **2025Q1** | 203,082 | 0 | 0 | **203,082** | 17,280 | 2024-12-31 21:58:00 UTC | 2025-01-01 23:05:00 UTC | No Overlap Detected |
| **Fold 6** | **2025Q2** | 220,362 | 2 | 14 | **220,346** | 17,535 | 2025-03-31 22:38:00 UTC | 2025-04-01 00:00:00 UTC | No Overlap Detected |
| **Fold 7** | **2025Q3** | 237,897 | 13 | 3 | **237,881** | 18,069 | 2025-06-30 22:38:00 UTC | 2025-07-01 00:00:00 UTC | No Overlap Detected |
| **Fold 8** | **2025Q4** | 255,966 | 16 | 0 | **255,950** | 17,747 | 2025-09-30 22:38:00 UTC | 2025-10-01 00:00:00 UTC | No Overlap Detected |

### Mathematical Invariants
1. Whenever the boundary falls across continuous trading, $\text{Purged} + \text{Pre-Val Gap} = 16\text{ bars}$ ($80\text{ minutes}$).
2. When the boundary falls across a weekend closure (Fold 1 and Fold 5), the market halt exceeds 48 hours, so zero trades overlap and no bars fall within 80 minutes of validation start.
3. The sum of all validation bars across 8 quarters equals:
   $$17,277 + 17,815 + 18,090 + 17,738 + 17,280 + 17,535 + 18,069 + 17,747 = 141,551\text{ bars}$$
   Combined with initial training ($132,162$ bars):
   $$132,162 + 141,551 = 273,713\text{ usable development bars (100.00\%)}$$

---

## 10. Event-Overlap Verification

Under the documented event-end and label-availability timestamp model:
$$\max(t_{\text{end, train}}) < \min(t_{\text{decision, val}})$$
- No event overlap was detected under the documented event-end and label-availability timestamp model.
- Zero training trades were open when validation began.
- Verified programmatically via [`verify_zero_overlap`](file:///home/abbosov/work/trade/backend/app/quant/ml/walk_forward.py#L90) during split generation and in unit tests.

---

## 11. Holdout Protection Verification

Holdout isolation is maintained through separate filesystem storage and programmatic loader controls:
1. **Filesystem Separation**: Sealed holdout data resides exclusively at [`data/holdout/`](file:///home/abbosov/work/trade/data/holdout/).
2. **Loader Guard Enforcement**: Attempting to load [`data/holdout/`](file:///home/abbosov/work/trade/data/holdout/) via training loaders raises [`HoldoutAccessViolationError`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py#L17).
3. **Post-2025 Timestamp Guard**: Attempting to pass timestamps $\ge 2026-01-01\text{ UTC}$ raises [`HoldoutTimestampLeakageError`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py#L22).
4. **Cryptographic Checksum Verification**: Raw binary file bytes were streamed strictly for cryptographic SHA-256 calculation (`hashlib.sha256`). Parquet table structures, schemas, and columns were neither opened nor decoded; target/outcome columns were never read or aggregated:
   ```
   e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa
   ```

---

## 12. Test Command and Actual Output

Executed via:
```bash
PYTHONPATH=. .venv/bin/pytest backend/tests/ -q
```

### Actual Test Suite Output
```
........................................................................ [ 92%]
......                                                                   [100%]
78 passed in 26.39s
```

All **78 automated tests passed (100% pass rate)**, including 13 dedicated Phase 4 Step 3 tests in [`test_phase4_step3_dataset_and_validation.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step3_dataset_and_validation.py).

---

## 13. Changed and Created Files

| File | Status | Description |
|---|---|---|
| [`schemas.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py) | Created | Feature allowlist (376 cols), target schema (12 cols), metadata schema (5 cols), schema hashes |
| [`dataset_builder.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/dataset_builder.py) | Created | Deterministic development dataset builder with strict anti-leakage guards |
| [`walk_forward.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/walk_forward.py) | Created | Purged walk-forward validation splitter with 16-bar embargo and fold manifests |
| [`__init__.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/__init__.py) | Created | ML subsystem exports |
| [`build_development_dataset.py`](file:///home/abbosov/work/trade/backend/scripts/build_development_dataset.py) | Created | CLI runner for dataset construction and walk-forward split generation |
| [`test_phase4_step3_dataset_and_validation.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step3_dataset_and_validation.py) | Created | 13 comprehensive unit tests covering timing, allowlist, purging, and holdout |
| [`development_dataset.parquet`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset.parquet) | Created | 273,713 usable development rows, 393 columns (SHA-256 `d37355c0...`) |
| [`development_dataset_manifest.json`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset_manifest.json) | Created | Cryptographic dataset provenance and schema manifest |
| [`walk_forward_manifest.json`](file:///home/abbosov/work/trade/data/manifests/walk_forward/walk_forward_manifest.json) | Created | Consolidated 8-fold walk-forward validation manifest |
| `data/manifests/walk_forward/fold_*_manifest.json` | Created | 8 individual fold manifests |
| [`PROJECT_STATUS.md`](file:///home/abbosov/work/trade/docs/PROJECT_STATUS.md) | Updated | Updated with Phase 4 Step 3 audit results |
| [`DEVELOPMENT_ROADMAP.md`](file:///home/abbosov/work/trade/docs/DEVELOPMENT_ROADMAP.md) | Updated | Updated roadmap milestone checkboxes |
| [`PHASE_4_STEP_3_DATASET_AND_VALIDATION_AUDIT.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_DATASET_AND_VALIDATION_AUDIT.md) | Created | Complete Step 3 audit documentation |

---

## 14. Remaining Quantitative Limitations

1. **Discrete M1 Entry Approximation**: Historical execution entry occurs at the open quote of the discrete M1 candle following signal confirmation ($t_{\text{decision}} + 1\text{ min}$). Sub-minute intra-candle quote arrival dynamics are approximated.
2. **Fixed Latency Model**: Computational and network latency is modeled as a deterministic 100ms parameter. Variable queuing delays during major macroeconomic volatility spikes (e.g. US Non-Farm Payrolls) are not dynamically modeled.
3. **No Retraining within Quarters**: Models evaluated on each quarterly validation fold will be trained strictly on prior data without intra-quarter refitting.

---

## 15. Exact Git Commit Hash

- `51a2263` (amended with hash record)
