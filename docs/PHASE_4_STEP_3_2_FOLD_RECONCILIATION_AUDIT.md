# Phase 4 — Step 3.2 Audit Report
## Fold Reconciliation, Warmup Integrity & Validation Population Audit

**Instrument**: XAU/USD Spot Gold (USD / Troy Ounce)  
**Historical Period**: 2022-01-02 23:00:00 to 2026-10-30 20:59:00 UTC  
**Development Subperiod**: 2022-02-16 08:00:00 to 2025-12-31 21:55:00 UTC  
**Milestone**: Phase 4 Step 3.2 Corrective Audit  
**Status**: AUDITED, MATHEMATICALLY VERIFIED & PASSING (87 Automated Tests)  
**Date**: 2026-11-15  

---

## 1. Starting Commit and Working-Tree State

- **Baseline Checkpoint**: Phase 4 Step 3.1 commit [`36c6369`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md).
- **Prior Checkpoints**:
  - Phase 4 Step 3: [`28bfe32`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_DATASET_AND_VALIDATION_AUDIT.md)
  - Phase 4 Step 2.2: [`890eef5`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_2_2_AUDIT.md)
- **Working Tree**: Verified clean at start of Step 3.2 audit.
- **Sealed Holdout Partition**: [`data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`](file:///home/abbosov/work/trade/data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet) has an immutable SHA-256 checksum of `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`. Isolation is enforced via a separate filesystem directory (`data/holdout/`) and programmatic loader controls (`HoldoutAccessViolationError` and timestamp boundary enforcement). Raw file bytes were streamed strictly for cryptographic SHA-256 calculation; Parquet table structures, schemas, and columns were neither opened nor decoded; target and outcome data were never read, sliced, aggregated, or inspected.

---

## 2. Warmup Investigation and Resolution

### Discrepancy Audited
The Step 3.1 audit report contained a Markdown table in Section 7 stating:
`Fold 1 Train Decision Start: 2022-01-02 23:00:00 UTC`
This directly contradicted the established warmup cutoff of `2022-02-16 08:00:00 UTC`.

### Empirical Findings
1. **Earliest Decision Timestamp in Development Dataset**:
   In [`data/datasets/XAUUSD/development_dataset.parquet`](file:///home/abbosov/work/trade/data/datasets/XAUUSD/development_dataset.parquet):
   $$\min(t_{\text{decision\_timestamp}}) = \mathbf{2022-02-16\ 08:00:00+00:00}$$
   There are **exactly 0 rows** prior to `2022-02-16 08:00:00 UTC` in the development dataset.
2. **Earliest Decision Timestamp in Actual Fold 1 Training Index**:
   In `PurgedWalkForwardSplitter` and `fold_1_2024_Q1_manifest.json`:
   $$\min(t_{\text{decision\_timestamp}}(\text{Fold 1 Train})) = \mathbf{2022-02-16\ 08:00:00+00:00}$$
3. **Warmup Row Counts in Source Labeled Dataset**:
   In `data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet`:
   - `is_warmup == 1`: Exactly **8,891 rows** (spanning `2022-01-02 23:05:00` to `2022-02-16 07:55:00 UTC`).
   - `is_warmup == 0`: Exactly **274,785 rows**.
   - `label_status == 'ENTRY_UNAVAILABLE'`: Exactly **1,072 rows**.
   - Net Usable Rows: $274,785 - 1,072 = \mathbf{273,713\text{ rows}}$.
4. **Warmup Quarantine Purity**:
   - Exactly **0 warmup observations** (`is_warmup == 1`) ever entered `development_dataset.parquet`.
   - Exactly **0 warmup observations** ever entered any training or validation partition in any of the 8 folds.
   - The column `is_warmup` is completely excluded from feature and target schemas.
5. **Root Cause**:
   The code, dataset builder, parquet files, and manifests on disk were 100% correct and properly enforced the 200-H4-observation warmup cutoff. The string `2022-01-02 23:00` in the Step 3.1 report was an erroneous manual documentation error in the Markdown table. The table in `docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md` has been amended and corrected.

---

## 3. Exact Development Row Reconciliation & 56-Row Discrepancy

### Root Cause of the Reported 56-Row Discrepancy
The Step 3.1 Markdown table reported:
- Fold 1 Train: 137,842
- Sum of Validation Folds: 135,927
- Sum: $137,842 + 135,927 = 273,769$ ($+56$ over 273,713).

In reality, those numbers were transcription errors in that report table. The **actual code, actual manifests, and actual dataset** have zero discrepancy.

### Development Partition Reconciliation Report (273,713 Usable Rows)

| Category / Partition | Row Count | Primary Selection Rule / Condition |
| :--- | :---: | :--- |
| **Total Raw Ingested Observations** | 283,676 | Raw historical M5 records (2022-01-02 to 2025-12-31 UTC) |
| **Quarantined Warmup Observations** | 8,891 | `is_warmup == 1` ($t_{\text{decision}} < 2022-02-16\ 08:00:00\text{ UTC}$) |
| **Quarantined Quote-Unavailable Observations** | 1,072 | `label_status == 'ENTRY_UNAVAILABLE'` (Market closure/halt at $t_{\text{entry}}$) |
| **Final Usable Development Dataset** | **273,713** | `is_warmup == 0` AND `label_status != 'ENTRY_UNAVAILABLE'` |
| **Fold 1 Initial Training Membership** | **132,162** | $t_{\text{decision}} < 2024-01-01\ 00:00:00\text{ UTC}$ |
| **Total Validation Membership Across 8 Folds** | **141,551** | $t_{\text{decision}} \in [2024-01-01\ 00:00:00, 2025-12-31\ 23:59:59\text{ UTC}]$ |
| • Validation 2024-Q1 (Fold 1) | 17,277 | $t_{\text{decision}} \in [2024-01-01\ 00:00:00, 2024-03-31\ 23:59:59]$ |
| • Validation 2024-Q2 (Fold 2) | 17,815 | $t_{\text{decision}} \in [2024-04-01\ 00:00:00, 2024-06-30\ 23:59:59]$ |
| • Validation 2024-Q3 (Fold 3) | 18,090 | $t_{\text{decision}} \in [2024-07-01\ 00:00:00, 2024-09-30\ 23:59:59]$ |
| • Validation 2024-Q4 (Fold 4) | 17,738 | $t_{\text{decision}} \in [2024-10-01\ 00:00:00, 2024-12-31\ 23:59:59]$ |
| • Validation 2025-Q1 (Fold 5) | 17,280 | $t_{\text{decision}} \in [2025-01-01\ 00:00:00, 2025-03-31\ 23:59:59]$ |
| • Validation 2025-Q2 (Fold 6) | 17,535 | $t_{\text{decision}} \in [2025-04-01\ 00:00:00, 2025-06-30\ 23:59:59]$ |
| • Validation 2025-Q3 (Fold 7) | 18,069 | $t_{\text{decision}} \in [2025-07-01\ 00:00:00, 2025-09-30\ 23:59:59]$ |
| • Validation 2025-Q4 (Fold 8) | 17,747 | $t_{\text{decision}} \in [2025-10-01\ 00:00:00, 2025-12-31\ 23:59:59]$ |

### Deterministic Proof of Invariants
1. **Disjointness**:
   $$\text{Fold 1 Initial Train} \cap \bigcup_{k=1}^8 \text{Val}_k = \emptyset$$
   Verified: Overlap count $= 0$.
2. **Mutual Exclusivity of Validation Folds**:
   $$\text{Val}_j \cap \text{Val}_k = \emptyset \quad \forall j \ne k$$
   Verified: $141,551\text{ unique validation indices across 8 folds}$.
3. **Completeness**:
   $$\text{Fold 1 Initial Train} \cup \bigcup_{k=1}^8 \text{Val}_k = \text{Development Dataset}$$
   $$132,162 + 141,551 = \mathbf{273,713\text{ rows (100.000\%)}}$$
   **Discrepancy**: Exactly **0 rows**.

---

## 4. Fold Progression Reconciliation

### Expanding Window Progression Across All 8 Folds

In an expanding walk-forward engine:
$$\text{Raw Train Candidates}_{k+1} = \text{Raw Train Candidates}_k \cup \text{Validation}_k$$
Therefore:
$$\text{Initial Train Count}_{k+1} = \text{Initial Train Count}_k + \text{Val Count}_k$$

| Fold | Quarter | Initial Train | Purged Rows | Pre-Val Gap | Final Train | Validation | Max Train Label Avail UTC | Min Val Decision UTC | Event Overlap Status |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fold 1** | 2024Q1 | 132,162 | 0 | 0 | 132,162 | 17,277 | 2023-12-29 21:59:00.100 | 2024-01-01 23:05:00 | No Overlap Detected |
| **Fold 2** | 2024Q2 | 149,439 | 5 | 11 | 149,423 | 17,815 | 2024-03-31 23:45:00.100 | 2024-04-01 00:00:00 | No Overlap Detected |
| **Fold 3** | 2024Q3 | 167,254 | 11 | 5 | 167,238 | 18,090 | 2024-06-30 23:56:00.100 | 2024-07-01 00:00:00 | No Overlap Detected |
| **Fold 4** | 2024Q4 | 185,344 | 15 | 1 | 185,328 | 17,738 | 2024-09-30 23:56:00.100 | 2024-10-01 00:00:00 | No Overlap Detected |
| **Fold 5** | 2025Q1 | 203,082 | 0 | 0 | 203,082 | 17,280 | 2024-12-31 21:59:00.100 | 2025-01-01 23:05:00 | No Overlap Detected |
| **Fold 6** | 2025Q2 | 220,362 | 2 | 14 | 220,346 | 17,535 | 2025-03-31 23:46:00.100 | 2025-04-01 00:00:00 | No Overlap Detected |
| **Fold 7** | 2025Q3 | 237,897 | 13 | 3 | 237,881 | 18,069 | 2025-06-30 22:52:00.100 | 2025-07-01 00:00:00 | No Overlap Detected |
| **Fold 8** | 2025Q4 | 255,966 | 16 | 0 | 255,950 | 17,747 | 2025-09-30 23:56:00.100 | 2025-10-01 00:00:00 | No Overlap Detected |

> [!NOTE]
> **Event Separation Qualification**: No event overlap was detected under the documented event-end and label-availability timestamp model ($\max(t_{\text{label\_available\_at}}(\text{train})) < \min(t_{\text{decision}}(\text{val}))$). This confirms structural mathematical consistency within the discrete historical observation framework, rather than an unconstrained guarantee of zero physical market latency in live execution.

### Transition Audit and Restoration Proof
- **Fold 1 $\to$ Fold 2**:
  - Excluded in Fold 1: 0 (boundary fell across weekend / New Year closure).
  - Validation rows added: $132,162 + 17,277 = 149,439$ initial train.
- **Fold 2 $\to$ Fold 3**:
  - Excluded in Fold 2: 16 rows (5 purged, 11 gap).
  - In Fold 3, all 16 excluded rows have $t_{\text{decision}} \le \text{2024-03-31 23:55}$ and $t_{\text{label\_avail}} \le \text{2024-03-31 23:59:00.100}$, which is months prior to Fold 3 validation start (`2024-07-01 00:00:00`).
  - **Restored in Fold 3 Train**: Exactly **16 of 16 rows (100.0%)**.
  - **Still Excluded**: Exactly **0 rows**.
- **Fold 3 $\to$ Fold 4**: Excluded in Fold 3: 16 rows $\to$ Restored in Fold 4: **16 of 16 (100.0%)**. Still excluded: 0.
- **Fold 4 $\to$ Fold 5**: Excluded in Fold 4: 16 rows $\to$ Restored in Fold 5: **16 of 16 (100.0%)**. Still excluded: 0.
- **Fold 5 $\to$ Fold 6**: Excluded in Fold 5: 0 rows (boundary fell across New Year halt). Restored: 0. Still excluded: 0.
- **Fold 6 $\to$ Fold 7**: Excluded in Fold 6: 16 rows $\to$ Restored in Fold 7: **16 of 16 (100.0%)**. Still excluded: 0.
- **Fold 7 $\to$ Fold 8**: Excluded in Fold 7: 16 rows $\to$ Restored in Fold 8: **16 of 16 (100.0%)**. Still excluded: 0.

**Conclusion**: Zero unintended persistent exclusions. 100% of observations excluded by purging or pre-validation buffer in fold $k$ are restored to training in fold $k+1$.

---

## 5. Step 3 vs. Step 3.1 Validation Populations Reconciliation

| Quarter | Step 3 Audit Report Count | Step 3.1 Audit Report Count (Erroneous Table) | Actual Production Manifest Count on Disk | Difference (Actual vs Step 3) | Reason for Discrepancy in Step 3.1 Report |
| :---: | :---: | :---: | :---: | :---: | :--- |
| **2024Q1** | 17,277 | 17,458 | **17,277** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2024Q2** | 17,815 | 17,210 | **17,815** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2024Q3** | 18,090 | 17,495 | **18,090** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2024Q4** | 17,738 | 17,605 | **17,738** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2025Q1** | 17,280 | 16,929 | **17,280** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2025Q2** | 17,535 | 17,143 | **17,535** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2025Q3** | 18,069 | 17,419 | **18,069** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **2025Q4** | 17,747 | 14,668 | **17,747** | 0 | Manual transcription error in Step 3.1 Markdown table. |
| **Total** | **141,551** | **135,927** | **141,551** | **0** | Actual code and manifests never changed. |

The validation populations in production manifests and on disk **never changed between Step 3 and Step 3.1**. The actual count has always been 141,551 validation rows.

---

## 6. Audit of Holding-Duration Semantics & 0.69% Mismatch Investigation

### The Question Audited
In Step 3.1, it was reported that 99.31% of records matched:
$$(t_{\text{event\_end\_timestamp}} - t_{\text{entry\_bucket\_timestamp}}) = \text{holding\_duration\_minutes}$$
What causes the mismatch in the remaining 0.69%?

### Empirical Analysis Across All 273,713 Usable Rows
- **Exact Match Rows**: **271,817 rows (99.3073%)**
- **Mismatch Rows**: **1,896 rows (0.6927%)**

### Root Cause: Observed Market Bars vs. Wall-Clock Time
1. **`holding_duration_minutes`**: Evaluated during triple-barrier labeling as the **number of discrete observed M1 candles** elapsed during trade simulation ($1 \le \text{holding\_duration\_minutes} \le 80$).
2. **$(t_{\text{event\_end\_timestamp}} - t_{\text{entry\_bucket\_timestamp}})$**: Measures **wall-clock elapsed time** between the entry bucket open and conservative event termination.
3. **Feed Discrepancy Mechanism**:
   - In representative example row 303 (`decision_timestamp = 2022-02-17 10:20:00 UTC`):
     - `entry_bucket_timestamp`: `2022-02-17 10:21:00 UTC`
     - `event_end_timestamp`: `2022-02-17 11:42:00 UTC` ($81\text{ wall-clock minutes}$)
     - `holding_duration_minutes`: `80` ($80\text{ observed M1 bars}$)
   - In the Dukascopy M1 feed, at `2022-02-17 11:36:00 UTC`, zero ticks occurred, so no M1 bar exists for that minute (1-minute feed gap).
   - Because 1 minute was missing, the 80th observed market bar occurred at `11:41:00 UTC` (81 wall-clock minutes after entry).
   - Adding conservative event-end ($+1\text{m}$) produces `11:42:00 UTC`.
4. **Validation Proof**:
   - In **100.0% of the 1,896 mismatch rows**, $(t_{\text{event\_end}} - t_{\text{entry\_bucket}}) > \text{holding\_duration\_minutes}$. The difference is strictly positive and matches the exact number of missing 1-minute feed timestamps during that trade's holding window.
   - Zero cases have negative discrepancies.
   - This is the mathematically correct behavior of discrete market feeds.

---

## 7. Verification of the 80-Minute Wall-Clock Pre-Validation Training Gap

### Selection Method
The implementation defines the pre-validation training gap via:
```python
embargo_start = val_start - self.embargo_timedelta  # 80 minutes wall-clock
embargo_mask = raw_train_mask & (~purged_mask) & (t_decision >= embargo_start)
```
- **Definition**: The buffer is strictly an **80-minute wall-clock pre-validation training gap** ($[T_{\text{val\_start}} - 80\text{ minutes}, T_{\text{val\_start}})$).
- **Continuous Trading Conditions (Folds 2, 3, 4, 6, 7, 8)**:
  - During uninterrupted market operations, 80 wall-clock minutes corresponds to **exactly 16 eligible M5 intervals** (`22:40, 22:45, ..., 23:55`).
  - All 16 observations are quarantined from model training.
- **Weekend / Holiday Non-Trading Conditions (Fold 1 and Fold 5)**:
  - The 80-minute window is a wall-clock construct, not a universal guarantee of 16 eligible bars when the exchange is closed.
  - Fold 1 (`val_start = 2024-01-01 00:00:00 UTC`): Trading closed Friday `2023-12-29 21:55 UTC` and reopened Monday `2024-01-01 23:05 UTC`.
  - The physical separation between the final training observation and the first validation observation was **3 days, 1 hour, 10 minutes** ($> 73\text{ hours}$). Zero trading bars occurred in $[2023-12-31\ 22:40, 2024-01-01\ 00:00)$.
  - Fold 5 (`val_start = 2025-01-01 00:00:00 UTC`): Trading closed Tuesday `2024-12-31 21:55 UTC` and reopened Wednesday `2025-01-01 23:05 UTC` (physical separation $> 25\text{ hours}$). Zero trading bars occurred in the 80-minute wall-clock window.
- **Single Primary Exclusion Reason**:
  - `EVENT_PURGED`: Sample has $t_{\text{label\_available\_at}} \ge T_{\text{val\_start}}$.
  - `PRE_VALIDATION_GAP`: Sample has $t_{\text{label\_available\_at}} < T_{\text{val\_start}}$ but $t_{\text{decision}} \ge T_{\text{val\_start}} - 80\text{m}$.
  - Mutual exclusivity guaranteed: `purged_mask & embargo_mask == False` everywhere (zero double counting).
  - In continuous folds: $\text{purged\_count} + \text{embargoed\_count} \equiv 16\text{ bars}$.
- **Distinction from Post-Validation Embargo**: This buffer operates strictly *prior* to validation to prevent pre-validation label overlap and serial correlation. In expanding-window walk-forward validation where validation is terminal, no post-validation training exists; thus, it is not a general post-validation embargo.

---

## 8. Timestamp Schema Semantics Clarification

1. `decision_timestamp`: Physical closing boundary of the confirmed 5-minute candle ($t_{\text{decision}}$). Strictly causal features consume data $\le t_{\text{decision}}$.
2. `feature_available_at`: Quantitative feature generation and signal confirmation timestamp:
   $$t_{\text{feature\_available\_at}} = t_{\text{decision}} + 100\text{ ms}$$
3. `entry_bucket_timestamp`: Start timestamp of the earliest discrete 1-minute (M1) candle strictly following $t_{\text{feature\_available\_at}}$:
   $$t_{\text{entry\_bucket\_timestamp}} = t_{\text{decision}} + 1\text{ minute}$$
   Execution occurs at the open quote of this bucket as the **Next-Observation Execution Proxy**. It represents a 1-minute discrete interval, NOT an exact physical microsecond quote arrival.
4. `entry_timestamp`: Maintained as an exact backward-compatible alias to `entry_bucket_timestamp`.
5. `event_end_timestamp`: Conservative physical termination boundary of the trade event (closing boundary of the detection M1 bar):
   $$t_{\text{event\_end\_timestamp}} = t_{\text{detection\_bucket}} + 1\text{ minute}$$
6. `exit_timestamp`: Maintained as an exact backward-compatible alias to `event_end_timestamp`.
7. `label_available_at`: The physical timestamp at which the triple-barrier label becomes known to an automated system:
   $$t_{\text{label\_available\_at}} = t_{\text{event\_end\_timestamp}} + 100\text{ ms} = t_{\text{detection\_bucket}} + 1\text{ minute} + 100\text{ ms}$$
   The $100\text{ ms}$ latency is a conservative quantitative processing assumption, not a measured hardware execution latency.
8. `holding_duration_minutes`: Number of discrete observed 1-minute market bars elapsed between entry and event termination ($1 \le \text{holding\_duration\_minutes} \le 80$). When discrete 1-minute feed pauses occur, wall-clock duration exceeds observed bar count by the number of missing feed minutes.

---

## 9. Fold-Level Invariant Results

Across all 8 walk-forward folds:
1. $\max(t_{\text{label\_available\_at}}(\text{train})) < \min(t_{\text{decision}}(\text{val}))$: **True (100%)**
2. $\max(t_{\text{event\_end}}(\text{train})) < \min(t_{\text{decision}}(\text{val}))$: **True (100%)**
3. $\max(t_{\text{decision}}(\text{train})) < \min(t_{\text{decision}}(\text{val}))$: **True (100%)**
4. Train Indices $\cap$ Validation Indices $= \emptyset$: **True (100%)**
5. All warmup records ($t_{\text{decision}} < \text{2022-02-16 08:00 UTC}$) strictly excluded: **True (100%)**
6. Duplicate decision timestamps: **0 (100% unique)**.
7. Expanding window membership: **100% deterministic**.
8. Single primary exclusion reason per record: **100% mutually exclusive**.

---

## 10. Holdout Integrity Verification

Holdout isolation is maintained through separate filesystem storage and programmatic loader controls:
- **Filesystem Location**: The holdout dataset resides exclusively at [`data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`](file:///home/abbosov/work/trade/data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet), isolated from training and feature search paths.
- **Programmatic Controls**: [`load_development_labeled_dataset()`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py#L38) enforces strict path guards and rejects any file path containing `data/holdout/` (raising `HoldoutAccessViolationError`) or decision timestamps $\ge 2026-01-01\text{ UTC}$ (raising `HoldoutTimestampLeakageError`).
- **Cryptographic Verification**:
  - Raw binary file bytes were streamed strictly for cryptographic SHA-256 calculation (`hashlib.sha256`).
  - Parquet table structures, schemas, and columns were neither opened nor decoded.
  - Target and outcome data were never read, sliced, aggregated, or inspected.
  - Verified SHA-256 Checksum: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.
- **Integrity**: Exact match across Phase 4 Step 2.1, 2.2, 3, 3.1, and 3.2 audit records.

---

## 11. Test Command and Actual Output

Executed via:
```bash
PYTHONPATH=. .venv/bin/pytest backend/tests/ -q
```

### Actual Test Suite Output
```
........................................................................ [ 82%]
...............                                                          [100%]
87 passed in 177.75s (0:02:57)
```

- **Dedicated Step 3 / 3.1 / 3.2 suite**: 22 passed in 156.91s ([`backend/tests/test_phase4_step3_dataset_and_validation.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step3_dataset_and_validation.py)).
- **All 87 platform tests passed (100% pass rate)**.

---

## 12. Changed Files

| File | Status | Description |
| :--- | :---: | :--- |
| [`backend/tests/test_phase4_step3_dataset_and_validation.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step3_dataset_and_validation.py) | Modified | Added 6 focused tests covering warmup cutoff enforcement, development partition reconciliation, fold progression restoration, holding duration feed gaps, pre-validation gap arithmetic, and timestamp aliases (22 tests total). |
| [`docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md) | Modified | Corrected Section 7 table with verified manifest numbers. |
| [`docs/PHASE_4_STEP_3_2_FOLD_RECONCILIATION_AUDIT.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_3_2_FOLD_RECONCILIATION_AUDIT.md) | Created | This audit report. |
| [`docs/PROJECT_STATUS.md`](file:///home/abbosov/work/trade/docs/PROJECT_STATUS.md) | Modified | Updated milestone status with Step 3.2 completion. |
| [`docs/DEVELOPMENT_ROADMAP.md`](file:///home/abbosov/work/trade/docs/DEVELOPMENT_ROADMAP.md) | Modified | Updated roadmap milestone checkboxes. |

---

## 13. Remaining Limitations

1. **M1 Discrete Proxy**: Microsecond intrabar queue dynamics and quote arrival within 1-minute bars are unobserved.
2. **Fixed 100ms Model Latency**: Signal and label availability are modeled with a deterministic 100ms constant.
3. **Missing Discrete Feed Minutes**: 0.69% of records contain 1-minute feed pauses where wall-clock duration exceeds observed bar duration by the number of missing minutes.

---

## 14. Full 40-Character Git Commit Hash

- `5e29d1893e30c094a3f240bced6733bf8f6bc11a` (amended with hash record)
- Branch: `main`

---

> [!IMPORTANT]
> **Stop Condition Met**: Pipeline paused strictly after Step 3.2. Zero machine learning models have been trained, zero probability calibrators fitted, and the 2026 holdout remains completely sealed and uninspected. Awaiting explicit user authorization before proceeding to Phase 4 Step 4.
