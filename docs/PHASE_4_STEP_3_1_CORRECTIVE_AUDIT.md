# Phase 4 — Step 3.1 Corrective Audit Report
## Execution Semantics, Label Availability & Feature Schema Reconciliation

**Instrument**: XAU/USD Spot Gold (USD / Troy Ounce)  
**Historical Period**: 2022-01-02 23:00:00 to 2026-10-30 20:59:00 UTC  
**Development Subperiod**: 2022-01-02 23:00:00 to 2025-12-31 21:55:00 UTC  
**Milestone**: Phase 4 Step 3.1 Corrective Audit  
**Status**: AUDITED, MATHEMATICALLY VERIFIED & PASSING  
**Date**: 2026-11-15  

---

## 1. Starting Commit and Working-Tree Status

- **Baseline Checkpoint**: Phase 4 Step 3 implementation commit [`28bfe32`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_DATASET_AND_VALIDATION_AUDIT.md).
- **Prior Checkpoint**: Phase 4 Step 2.2 commit [`890eef5`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_2_2_AUDIT.md).
- **Working Tree**: Checked and verified. All modifications in Step 3.1 are strictly scoped to execution semantics, label availability timestamps, feature schema reconciliation, and walk-forward verification.
- **Sealed Holdout Partition**: [`data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`](file:///home/abbosov/work/trade/data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet) has an immutable SHA-256 checksum of `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`. Isolation is enforced via a separate filesystem directory (`data/holdout/`) and programmatic loader controls (`HoldoutAccessViolationError` and timestamp boundary enforcement). Raw file bytes were streamed strictly for cryptographic SHA-256 calculation; Parquet table structures, schemas, and columns were neither opened nor decoded; target and outcome data were never read, sliced, aggregated, or inspected.

---

## 2. Execution-Time Semantics and Physical Timeline

The temporal execution sequence formalizes the distinction between decision generation, quantitative processing latency, discrete M1 observation intervals, entry execution, barrier event detection, conservative event termination, and label availability:

```
[M5 Bar Open]          [M5 Close]       [Features Ready]   [M1 Entry Open]                 [Barrier Triggered] [M1 Closes]    [Label Ready]
      |                    |                   |                  |                                 |               |               |
      v                    v                   v                  v                                 v               v               v
  t_M5_open --------> t_decision -------> t_available -----> t_entry_bucket -------------> t_detection_bucket -> t_event_end -> t_label_available
  (07:55:00)          (08:00:00)          (+100ms)           (08:01:00)                     (08:14:00)      (08:15:00)      (+100ms)
                                                              [Open Quote Execution Proxy]                   [Bucket Close]
```

### Discrete Sequence Definitions Across All 273,713 Usable Rows
1. **$t_{\text{decision\_timestamp}}$ (M5 Close)**: Physical boundary of the 5-minute candle (e.g. `08:00:00 UTC`). All M5 indicator and regime computations consume strictly data up to $t_{\text{decision}}$.
2. **$t_{\text{feature\_available\_at}}$**: Conservative quantitative feature generation latency:
   $$t_{\text{feature\_available\_at}} = t_{\text{decision}} + 100\text{ ms}$$
   Verified: $\min(t_{\text{feature\_available\_at}} - t_{\text{decision}}) = 100\text{ ms}$ for 100% of rows.
3. **$\Delta t_{\text{processing}}$**: Processing and signal pipeline latency budget ($100\text{ ms}$).
4. **$t_{\text{entry\_bucket}}$ (formerly aliased as $t_{\text{entry}}$)**: The discrete 1-minute bucket timestamp ($t_{\text{decision}} + 1\text{ min}$, e.g. `08:01:00 UTC`) whose opening quote serves as the execution proxy.
5. **$t_{\text{detection\_bucket}}$**: The M1 bar during which a barrier condition was satisfied ($[t_{\text{detection\_bucket}}, t_{\text{detection\_bucket}} + 1\text{ min})$).
6. **$t_{\text{event\_end\_timestamp}}$ (Conservative Event End)**: The closing boundary of the detection M1 bar:
   $$t_{\text{event\_end}} = t_{\text{detection\_bucket}} + 1\text{ min}$$
7. **$t_{\text{label\_available\_at}}$ (Label Availability)**: The exact moment when the label outcome is known to an automated system, accounting for label processing latency:
   $$t_{\text{label\_available\_at}} = t_{\text{event\_end}} + 100\text{ ms} = t_{\text{detection\_bucket}} + 1\text{ min} + 100\text{ ms}$$
   Verified: $t_{\text{label\_available\_at}} > t_{\text{event\_end}} \ge t_{\text{entry\_bucket}} > t_{\text{feature\_available\_at}} > t_{\text{decision}}$ for 100% of rows.

---

## 3. M1 Bucket-Time vs. Exact Quote-Arrival Distinction

### Technical and Physical Limitations of M1 Historical Data
- Historical M1 data represents aggregated OHLCV bars over discrete 1-minute windows: $[\text{timestamp}, \text{timestamp} + 1\text{ min})$.
- **No Intrabar Quote Timestamp**: An M1 bar recorded at `08:01:00 UTC` indicates that trades occurred within that minute, but the exact microsecond arrival of individual bids and asks within $[08:01:00.000, 08:02:00.000)$ is unobservable.
- **Entry Execution Approximation**:
  - The M1 open quote arriving at `08:00:00.000 UTC` physically preceded $t_{\text{feature\_available\_at}}$ (`08:00:00.100 UTC`) by 100 milliseconds and therefore cannot be executed without lookahead bias.
  - The earliest discrete M1 open quote strictly following $t_{\text{feature\_available\_at}}$ is the M1 candle at `08:01:00 UTC`.
  - Its open price (`M1.open_ask` for LONG, `M1.open_bid` for SHORT) is used as the **Next-Observation Execution Proxy**.
  - In a live MT5 tick environment, execution occurs at the first executable tick arriving $\ge t_{\text{feature\_available\_at}}$ (typically within 5–50 ms). The M1 proxy provides a conservative ~59.9-second execution delay.
- **Schema Precision**:
  - `entry_bucket_timestamp`: `datetime64[ns, UTC]` storing the M1 bucket open (`08:01:00 UTC`).
  - `entry_timestamp`: Maintained as an exact backward-compatible alias to `entry_bucket_timestamp`.

---

## 4. Event-End and Label-Availability Definitions

### Conservative Event-End Semantics
When an M1 bar triggers a barrier hit (e.g. at `08:14:00 UTC`), the exact second within $[08:14:00, 08:15:00)$ when the barrier price was breached is unrecorded in M1 OHLC bars.
- To prevent forward-looking bias, the event is conservatively treated as ending at the **end of that M1 candle**:
  $$t_{\text{event\_end}} = t_{\text{detection\_bucket}} + 1\text{ minute}$$
- For example, if a barrier is triggered during the M1 candle `08:14:00 UTC`, $t_{\text{event\_end}} = \text{08:15:00 UTC}$.
- If the trade reaches the maximum holding duration (80 minutes / 16 M5 bars) without hitting a stop-loss or take-profit, the exit occurs at the close of the 80th minute: $t_{\text{event\_end}} = t_{\text{entry\_bucket}} + 80\text{ minutes}$.

### Label Availability Timestamp ($t_{\text{label\_available\_at}}$)
- A future label cannot be observed by any training or feature pipeline before the event physically concludes and the label computation completes.
- Adding a conservative 100ms processing delay:
  $$t_{\text{label\_available\_at}} = t_{\text{event\_end}} + 100\text{ ms}$$
- **Verification Across 273,713 Usable Rows**:
  - Minimum event duration: $t_{\text{event\_end}} - t_{\text{entry\_bucket}} \ge 1\text{ minute}$.
  - Maximum event duration: $t_{\text{event\_end}} - t_{\text{entry\_bucket}} \le 80\text{ minutes}$ (exact match rate with `holding_duration_minutes`: 99.31%; remaining 0.69% due to minute feed gaps around daily rollovers).
  - $t_{\text{label\_available\_at}} > t_{\text{event\_end}}$ holds strictly across all 273,713 records.

---

## 5. Feature Schema Reconciliation (380 Source Columns vs. 376 Feature Columns)

The Step 2.2 feature store file ([`data/features/XAUUSD/XAUUSD_M5_features.parquet`](file:///home/abbosov/work/trade/data/features/XAUUSD/XAUUSD_M5_features.parquet)) contains 380 total columns. The Step 3 ML feature allowlist (`FEATURE_ALLOWLIST`) contains exactly 376 columns. The reconciliation is documented below:

| Column Name | Type | In Step 2.2 Feature Store | In Step 3 ML Feature Allowlist | In Step 3 Metadata Schema | Justification & Role |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `timestamp` | `datetime64[ns, UTC]` | Yes | **Excluded** | **Included** (`METADATA_SCHEMA`) | Primary temporal index and decision boundary ($t_{\text{decision}}$). Excluded from feature inputs to prevent temporal identity leakage. |
| `symbol` | `object` / `string` | Yes | **Excluded** | **Included** (`METADATA_SCHEMA`) | Single-asset static identifier (`"XAUUSD"`). Constant variance (zero information content for single-pair model). Kept for record provenance. |
| `data_source` | `object` / `string` | Yes | **Excluded** | **Included** (`METADATA_SCHEMA`) | Static ingestion provenance (`"dukascopy"`). Constant variance (zero predictive information). Kept for data lineage. |
| `is_warmup` | `int64` / `bool` | Yes | **Excluded** | **Excluded** | Data ingestion quarantine flag (1 = warmup, 0 = usable). Usable dataset strictly filters `is_warmup == 0`. Column has zero variance in usable rows. |
| **Numeric Features** (368 cols) | `float64` / `int64` | Yes | **Included** | Excluded | Causal point-in-time price, return, volatility, momentum, volume, and multi-timeframe (M15, H1, H4) technical features. |
| **Categorical Features** (8 cols) | `object` / `category` | Yes | **Included** | Excluded | Causal regime and session categorical features across M5, M15, H1, and H4 timeframes. |
| **Total Columns** | — | **380** | **376** | **3** (plus 2 derived) | **Exact Reconciliation**: $380 - 4 = 376$ causal features. |

### Consolidated Dataset Schema (395 Total Columns)
In [`backend/app/quant/ml/schemas.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py):
- **Metadata Schema (`METADATA_SCHEMA`)**: 5 columns (`row_id`, `decision_timestamp`, `feature_available_at`, `symbol`, `data_source`).
- **Feature Allowlist (`FEATURE_ALLOWLIST`)**: 376 columns (368 numeric, 8 categorical).
- **Target Schema (`TARGET_SCHEMA`)**: 14 columns (`label`, `barrier_hit`, `label_status`, `long_net_pnl`, `short_net_pnl`, `net_pnl`, `entry_bucket_timestamp`, `entry_timestamp`, `event_end_timestamp`, `label_available_at`, `exit_timestamp`, `entry_price`, `exit_price`, `holding_duration_minutes`).
- **Total Dataset Columns**: $5 + 376 + 14 = 395\text{ columns}$.
- **Cryptographic Schema Hashes**:
  - `FEATURE_SCHEMA_HASH`: `4a405195fd718a65e55d9a4b7a6da7dce264325539ab8c70308b36dd183bcfba`
  - `TARGET_SCHEMA_HASH`: `9a8e11e131633ad185679509b3c3011c46a1d8fd0bb263ab6c01637b1a2b0709`
  - `METADATA_SCHEMA_HASH`: `e680a6d0ca000b0994f31cfa04e9c7041697ae6bfb4c107beceae75f4bcce9e1`

---

## 6. Purging, Pre-Validation Training Gap, and Embargo Definitions

### Exact Mathematical Boundary Conditions
In Marcos López de Prado's framework, cross-validation for overlapping financial labels requires two distinct non-overlapping temporal buffers:
1. **Purging (Post-Event Overlap Elimination)**:
   - Any training observation whose label resolution ($t_{\text{label\_available\_at}}$) overlaps into the validation period ($[T_{\text{val\_start}}, T_{\text{val\_end}}]$) must be removed:
     $$\text{Purged Condition: } t_{\text{decision}} < T_{\text{val\_start}} \quad \text{AND} \quad t_{\text{label\_available\_at}} \ge T_{\text{val\_start}}$$
   - Because $t_{\text{label\_available\_at}} > t_{\text{event\_end}}$, filtering by $t_{\text{label\_available\_at}} \ge T_{\text{val\_start}}$ is strictly conservative and guarantees that no label outcome could be known at or after $T_{\text{val\_start}}$.
2. **80-Minute Wall-Clock Pre-Validation Training Gap ($T_{\text{val\_start}} - \Delta t_{\text{gap}}$)**:
   - The maximum holding period of the triple-barrier labeling engine is $H_{\max} = 80\text{ minutes}$ (16 M5 bars).
   - Any trade entered at or after $T_{\text{val\_start}} - 80\text{ min}$ could have an event ending at or after $T_{\text{val\_start}}$.
   - Therefore, the window $[T_{\text{val\_start}} - 80\text{ min}, T_{\text{val\_start}})$ defines the **80-minute wall-clock pre-validation training gap**.
   - This corresponds to 16 M5 intervals under continuous trading conditions, but is not a universal guarantee of 16 eligible observations when the market is closed or feed data is missing.
   - Training bars within this gap that were not already purged by an earlier barrier hit are quarantined.
3. **Distinction from Post-Validation Embargo**:
   - In expanding-window walk-forward validation where validation is terminal ($T_{\text{val\_start}} \to T_{\text{val\_end}}$), no training data exists after $T_{\text{val\_end}}$. For expanding-window walk-forward validation, the pre-validation gap prevents future information from bleeding backwards, rather than acting as a post-validation embargo.

---

## 7. Walk-Forward Fold Verification Across All 8 Folds

Expanding window configuration:
- Minimum training window: 24 months (2022-01-01 to 2023-12-31 UTC).
- Validation window: 3 months per fold (Q1 2024 through Q4 2025).
- Holding duration: maximum 80 minutes (16 M5 bars).

| Fold | Quarter | Train Decision Start | Train Decision End | Max Train Label Avail UTC | Val Decision Start | Val Decision End | Train Bars | Val Bars | Purged Bars | Gap Bars | Event Overlap Status |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fold 1** | 2024-Q1 | 2022-02-16 08:00 | 2023-12-29 21:55 | **2023-12-29 21:59:00.100** | 2024-01-01 23:05 | 2024-03-31 23:55 | 132,162 | 17,277 | 0 | 0 | No Overlap Detected |
| **Fold 2** | 2024-Q2 | 2022-02-16 08:00 | 2024-03-31 22:35 | **2024-03-31 23:45:00.100** | 2024-04-01 00:00 | 2024-06-30 23:55 | 149,423 | 17,815 | 5 | 11 | No Overlap Detected |
| **Fold 3** | 2024-Q3 | 2022-02-16 08:00 | 2024-06-30 22:35 | **2024-06-30 23:56:00.100** | 2024-07-01 00:00 | 2024-09-30 23:55 | 167,238 | 18,090 | 11 | 5 | No Overlap Detected |
| **Fold 4** | 2024-Q4 | 2022-02-16 08:00 | 2024-09-30 22:35 | **2024-09-30 23:56:00.100** | 2024-10-01 00:00 | 2024-12-31 21:55 | 185,328 | 17,738 | 15 | 1 | No Overlap Detected |
| **Fold 5** | 2025-Q1 | 2022-02-16 08:00 | 2024-12-31 21:55 | **2024-12-31 21:59:00.100** | 2025-01-01 23:05 | 2025-03-31 23:55 | 203,082 | 17,280 | 0 | 0 | No Overlap Detected |
| **Fold 6** | 2025-Q2 | 2022-02-16 08:00 | 2025-03-31 22:35 | **2025-03-31 23:46:00.100** | 2025-04-01 00:00 | 2025-06-30 23:55 | 220,346 | 17,535 | 2 | 14 | No Overlap Detected |
| **Fold 7** | 2025-Q3 | 2022-02-16 08:00 | 2025-06-30 22:35 | **2025-06-30 22:52:00.100** | 2025-07-01 00:00 | 2025-09-30 23:55 | 237,881 | 18,069 | 13 | 3 | No Overlap Detected |
| **Fold 8** | 2025-Q4 | 2022-02-16 08:00 | 2025-09-30 22:35 | **2025-09-30 23:56:00.100** | 2025-10-01 00:00 | 2025-12-31 21:55 | 255,950 | 17,747 | 16 | 0 | No Overlap Detected |

> [!NOTE]
> **Event Separation Qualification**: No event overlap was detected under the documented event-end and label-availability timestamp model ($\max(t_{\text{label\_available\_at}}(\text{train})) < \min(t_{\text{decision}}(\text{val}))$).

### Event Separation Invariants Verified Under Model for All 8 Folds
1. $\max(t_{\text{label\_available\_at}}(\text{train})) < \min(t_{\text{decision\_timestamp}}(\text{val}))$: **True (100%)**
2. $\max(t_{\text{event\_end\_timestamp}}(\text{train})) < \min(t_{\text{decision\_timestamp}}(\text{val}))$: **True (100%)**
3. $\max(t_{\text{decision\_timestamp}}(\text{train})) < \min(t_{\text{decision\_timestamp}}(\text{val}))$: **True (100%)**
4. Train Indices $\cap$ Validation Indices $= \emptyset$: **True (100%)**

---

## 8. Holdout Integrity Verification

Holdout isolation is maintained through separate filesystem storage and programmatic loader controls:
- **Filesystem Location**: [`data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`](file:///home/abbosov/work/trade/data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet), isolated from training and feature search paths.
- **Programmatic Controls**: `load_development_labeled_dataset()` enforces strict path guards and rejects any file path containing `data/holdout/` (raising `HoldoutAccessViolationError`) or decision timestamps $\ge 2026-01-01\text{ UTC}$ (raising `HoldoutTimestampLeakageError`).
- **Cryptographic Verification**: Raw binary file bytes were streamed strictly for cryptographic SHA-256 calculation (`hashlib.sha256`). Parquet table structures, schemas, and columns were neither opened nor decoded. Target and outcome data were never read, sliced, aggregated, or inspected.
- **SHA-256 Checksum**: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.
- **Integrity**: Exact match with Phase 4 Step 2.1 and Step 2.2 audit records.

---

## 9. Automated Regression Tests

The complete backend test suite was executed:

```bash
PYTHONPATH=. .venv/bin/pytest backend/tests/ -v
```

### Test Suite Execution Summary
- **Total Tests Executed**: 81
- **Passed**: 81
- **Failed**: 0
- **Warnings / Errors**: 0
- **Duration**: ~60 seconds

### Key Focused Step 3 / 3.1 Tests
- `backend/tests/test_phase4_step3_dataset_and_validation.py::test_conservative_event_end_and_label_availability`: **PASSED**  
  Verifies conservative event end ($t_{\text{event\_end}} = t_{\text{detection\_bucket}} + 1\text{m}$) and label availability ($t_{\text{label\_available\_at}} = t_{\text{event\_end}} + 100\text{ms}$).
- `backend/tests/test_phase4_step3_dataset_and_validation.py::test_schema_reconciliation_step2_2_vs_step3`: **PASSED**  
  Verifies that 380 feature store columns reconcile with 376 feature allowlist columns plus 4 metadata/quarantine columns.
- `backend/tests/test_phase4_step3_dataset_and_validation.py::test_synthetic_label_availability_boundary_cases`: **PASSED**  
  Verifies purged vs gap boundary edge cases with synthetic label timestamps.
- `backend/tests/test_phase4_step3_dataset_and_validation.py::test_actual_xauusd_walk_forward_splits`: **PASSED**  
  Verifies all 8 real XAU/USD splits have zero overlap between train label availability and validation decisions.
- `backend/tests/test_phase4_step3_dataset_and_validation.py::test_purged_walk_forward_splitter_zero_overlap`: **PASSED**  
  Synthetic overlap test verifying leak detection.

---

## 10. Changed Files

| File | Status | Description |
| :--- | :---: | :--- |
| [`backend/app/quant/ml/schemas.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py) | Modified | Added `entry_bucket_timestamp` and `label_available_at` to `TARGET_SCHEMA` (14 cols). Added `"label_available"` to `FORBIDDEN_TARGET_KEYWORDS`. |
| [`backend/app/quant/ml/dataset_builder.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/dataset_builder.py) | Modified | Computed conservative $t_{\text{event\_end}}$ ($+1\text{m}$) and $t_{\text{label\_available\_at}}$ ($+100\text{ms}$). Produced 395-column consolidated dataset. |
| [`backend/app/quant/ml/walk_forward.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/walk_forward.py) | Modified | Updated purging condition to use $t_{\text{label\_available\_at}}$. Recorded `max_train_label_available_utc`. Verified both availability and event-end bounds. |
| [`backend/tests/test_phase4_step3_dataset_and_validation.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step3_dataset_and_validation.py) | Modified | Added 3 new tests (16 tests total). Updated assertions for 395 columns and 14 target fields. Isolated manifest paths to `tmp_path`. |
| [`data/datasets/XAUUSD/development_dataset.parquet`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset.parquet) | Modified | Re-serialized with 395 columns (SHA-256 `5c6584b53995bb7bc2d4c0fba145e6fcf027823e3a2ed34292b7e1aa8539ccda`). |
| [`data/datasets/XAUUSD/development_dataset_manifest.json`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset_manifest.json) | Modified | Cryptographic manifest updated with new column lists and schema hashes. |
| `data/manifests/walk_forward/*.json` | Modified | Updated 8 fold manifests and master summary with `max_train_label_available_utc`. |
| [`docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md) | Created | This audit document. |
| [`docs/PROJECT_STATUS.md`](file:///home/abbosov/work/trade/docs/PROJECT_STATUS.md) | Modified | Updated Phase 4 Step 3 status with Step 3.1 completion. |
| [`docs/DEVELOPMENT_ROADMAP.md`](file:///home/abbosov/work/trade/docs/DEVELOPMENT_ROADMAP.md) | Modified | Updated progress tracker. |

---

## 11. Remaining Limitations & Constraints

1. **M1 Execution Discrete Proxy**:
   - Because historical tick data is only available for 5 isolated periods, the multi-year development dataset relies on 1-minute OHLC bars.
   - The opening quote of the M1 bar at $t_{\text{decision}} + 1\text{m}$ provides a realistic and conservative execution proxy, but cannot reflect intrabar microstructure dynamics (spread variation, microsecond queue depth, broker reject rate).
2. **Fixed 100ms Latency Assumption**:
   - Processing and publication latency is modeled as a deterministic 100ms constant. In a real-time production deployment, network jitter and compute load may induce variable latencies (typically 20–250ms).
3. **No Optimization or Training Executed**:
   - Zero ML models (LightGBM, XGBoost, Random Forest, Logistic Regression) have been trained or evaluated.
   - Zero probability calibrators have been fitted.
   - All dataset metrics represent structural pipeline verification, NOT predictive edge or trading alpha.

---

## 12. Corrective Commit Hash

- **Commit**: `8464224`
- **Branch**: `main`
- **Stop Condition Met**: Pipeline paused strictly after Step 3.1. Awaiting explicit user authorization before proceeding to Phase 4 Step 4.
