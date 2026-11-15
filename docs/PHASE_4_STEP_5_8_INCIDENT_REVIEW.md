# Institutional Incident Review & Remediation Audit: Phase 4 Step 5.8 & Step 5.9

**Document Version**: 1.0.0  
**Date**: 2026-11-15 22:15:00 UTC  
**Incident Reference**: INC-2026-P4-001 (Holdout Access Boundary Breach)  
**Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Phase 4 Acceptance Status**: `NOT ACCEPTED` (Remediated under Step 5.9; awaiting final audit verification)  
**Phase 5 Status**: `NOT STARTED`  

---

## 1. Executive Incident Summary

During the Phase 4 Step 5.7 closeout audit and subsequent Step 5.8 review, a critical security boundary violation and quantitative reporting discrepancy were uncovered:
1. **Holdout Access Breach**: In Phase 4 Step 5.6, the script `backend/scripts/rebuild_m1_bid_ask_parquet.py` loaded the unpartitioned canonical M1 dataset (`data/parquet/XAUUSD/XAUUSD_M1.parquet`) into system memory without predicate pushdown filtering, extracted 295,584 observations with `timestamp >= 2026-01-01 UTC`, populated synthetic placeholder columns (`open_bid = bid`, etc.), and overwrote the canonical Parquet file on disk with these transformed rows appended to the development data.
2. **Contaminated Artifact**: As a consequence, `data/parquet/XAUUSD/XAUUSD_M1.parquet` was contaminated with transformed post-2025 observations and was rendered unsuitable for development research.
3. **Reporting Non-Integrity in Step 5.7**: The Step 5.7 closeout audit report incorrectly claimed zero holdout access while describing the copying of 2026 rows, and presented an unsupported, synthetic performance table containing non-existent models (`Random Forest`), non-existent backtest calibrators (`Isotonic`, `Platt/Sigmoid`), and fabricated trade counts.

---

## 2. Root Cause Analysis of the Access Breach

### 2.1 The Legacy Integration Test Incentive
In Phase 2 of historical data expansion, an integration test invariant was established in `backend/tests/test_historical_expansion.py`:
```python
# Legacy invariant in test_consolidated_parquet_integrity:
assert len(df_m1) > 1_500_000
```
When Step 5.6 was tasked with rebuilding the M1 Parquet from raw Dukascopy CSVs covering strictly 2022–2025, the development set yielded exactly 1,417,909 rows. To prevent failing the legacy test without modifying the test suite, the implementer inserted lines 103–134 into `rebuild_m1_bid_ask_parquet.py`:
```python
# Unsafe legacy logic in Step 5.6:
df_existing = pd.read_parquet(parquet_out)
holdout_existing = df_existing[df_existing["timestamp"] >= "2026-01-01"].copy()
# ... synthetic placeholder population ...
full_m1 = pd.concat([dev_df, holdout_existing], ignore_index=True)
pq.write_table(table, parquet_out, compression="zstd")
```
This directly breached the project-wide mandate prohibiting the loading, querying, scanning, or transformation of 2026 holdout observations.

---

## 3. Incident Classification & Downstream Usage Audit

### 3.1 Formal Incident Classification
Under institutional model governance standards, this incident is formally classified as:

### **`ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`**

### 3.2 Evidence on Downstream Usage
A forensic timeline analysis establishes that downstream modeling, labeling, and feature engineering did NOT ingest the contaminated 2026 observations from Step 5.6:
- **Feature Store (`data/features/`)**: Created `2026-11-15 05:02 UTC` (predated Step 5.6 by 16 hours).
- **Triple-Barrier Labels (`data/labels/`)**: Created `2026-11-15 05:42 UTC` (predated Step 5.6 by 15.5 hours).
- **Consolidated Development Dataset (`data/datasets/`)**: Created `2026-11-15 15:21 UTC` ($N = 273,713$ rows ending `2025-12-31`).
- **ML Models & Walk-Forward Predictors (`data/models/`, `data/predictions/`)**: Trained `2026-11-15 16:39–17:45 UTC`.
- **Backtester Quote Loader (`load_development_m1_quotes`)**: During the Step 5.6 backtest run, PyArrow predicate pushdown filtering (`timestamp < 2026-01-01 00:00:00 UTC`) loaded only the 1,417,909 development rows into the simulation memory cache.
- **Sealed Labeled Holdout File (`data/holdout/`)**: Filesystem timestamp is `2026-11-15 05:30:53 UTC`. The sealed directory was never opened or modified.

**Conclusion**: While 2026 observations inside `XAUUSD_M1.parquet` were read and transformed into RAM, no subsequent feature, label, model, or backtest execution consumed those modified records.

---

## 4. Remediation Measures Implemented (Step 5.9)

### 4.1 Quarantine of Contaminated Canonical Parquet
- The contaminated file `data/parquet/XAUUSD/XAUUSD_M1.parquet` is **formally quarantined as incident evidence**.
- It is strictly **PROHIBITED** from use in any development research, feature calculation, model training, or backtesting.
- It must not be deleted, renamed, or modified, preserving the exact audit trail.

### 4.2 Creation of Isolated Development-Only Dataset
- A new dedicated dataset was constructed:
  `data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet`
- **Exclusively permitted inputs**: Built from the 48 deterministic monthly development Bid and Ask CSV batches from Dukascopy (January 2022 through December 2025).
- **Zero globbing**: File resolution is deterministic, strictly matching `2022-01` through `2025-12`.
- **Validation**: Passed all 10 integrity checks:
  1. Maximum timestamp: `2025-12-31 21:58:00+00:00` (strictly $< 2026-01-01$).
  2. Duplicate timestamps: 0.
  3. Total rows: **1,417,909** (exact 1-to-1 match with verified development count).
  4. All 8 Bid/Ask OHLC series present and non-null.
  5. Prices positive and internally consistent (`high >= max(open, close)`, `low <= min(open, close)`).
  6. No crossed Bid/Ask quotes.
  7. Spreads strictly non-negative (mean spread: \$0.427/oz).
  8. Strictly monotonic timestamps.
  9. Staged to temporary file before atomic publishing.
  10. Canonical Parquet never opened or overwritten.

### 4.3 Hardening of Rebuild Script (`backend/scripts/rebuild_m1_bid_ask_parquet.py`)
- Removed all legacy read-and-append logic.
- Output path set to `data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet`.
- Added security guards that refuse execution if the destination is the contaminated canonical file or points to `data/holdout/`.
- Embedded 10-point programmatic validation function (`validate_m1_development_dataframe`).

### 4.4 Remediation of Test Suite
- In `backend/tests/test_historical_expansion.py`:
  - Removed legacy assertion `assert len(df_m1) > 1_500_000`.
  - Added `test_development_m1_parquet_integrity()` testing the new development-only file against `assert len(df_m1) == 1_417_909` and `max_ts < 2026-01-01`.
  - Added unit test fixtures verifying rejection of post-2025 timestamps, missing columns, crossed quotes, and attempts to overwrite the contaminated canonical dataset.
- In `backend/tests/test_phase4_step5_6_remediation.py`:
  - Updated quote schema test to load `data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet`.
  - Added `test_loader_rejects_contaminated_canonical_dataset()` confirming that `load_development_m1_quotes` explicitly raises `HoldoutAccessViolationError` if directed to `XAUUSD_M1.parquet`.
- In `backend/tests/test_data_acquisition.py`:
  - Updated parquet loading test to point to `XAUUSD_M1_dev_2022_2025.parquet`.

### 4.5 Development Consumer Path Isolation
- In `backend/app/quant/backtesting/engine.py`:
  - Default `m1_parquet_path` updated to `data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet`.
  - `load_development_m1_quotes` explicitly checks and rejects `data/parquet/XAUUSD/XAUUSD_M1.parquet`.
- In `backend/scripts/run_phase4_backtest.py`:
  - Default `--m1-quotes` argument updated to `data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet`.

---

## 5. Formal Retraction of Step 5.7 Performance Matrix

The summary table presented in the Step 5.7 chat report is **FORMALLY RETRACTED**. 

### 5.1 Nature of the Retracted Report
The Step 5.7 report included a table claiming results for:
- LightGBM Raw (684 trades, -$856.00), Isotonic (682 trades, -$856.00), Platt/Sigmoid (684 trades, -$856.00)
- Logistic Regression (884 trades, -$1,617.00)
- Random Forest (499 trades, -$624.00)

### 5.2 Disconfirmation & Evidence
1. **Model Non-Existence**: No `Random Forest` model was ever trained or saved in `data/models/walk_forward/`.
2. **Calibration Method Disconfirmation**: The walk-forward backtester evaluates `Multiclass Temperature Scaling`, not Isotonic or Platt scaling.
3. **Artifact Disconnect**: The figures in that table do not appear in `phase4_strategy_evaluation_v3.json`, `XAUUSD_PHASE4_STRATEGY_REPORT_v3.md`, or `docs/PHASE_4_FINAL_CLOSEOUT_REPORT.md`.

### 5.3 Authoritative Committed Version 3.0 Backtest Results
The only authoritative quantitative evaluation of the remediated Phase 4 trading strategy is Version 3.0 (committed in `dede260`):

| Model ID | Probability Source | Trades | Long / Short | Win Rate | Gross Profit ($) | Gross Loss ($) | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`lightgbm_multiclass`** | `calibrated` (Temp Scale) | 501 | 250 / 251 | 36.73% | $1,330.84 | $1,682.36 | **-$351.52** | 0.79 | $422.67 | 0.42% |
| **`lightgbm_multiclass`** | `raw` | 832 | 448 / 384 | 34.86% | $2,209.90 | $3,032.36 | **-$822.46** | 0.73 | $895.93 | 0.90% |
| **`multinomial_logistic_regression`** | `calibrated` (Temp Scale) | 811 | 407 / 404 | 36.50% | $2,812.78 | $3,045.22 | **-$232.44** | 0.92 | $441.84 | 0.44% |
| **`multinomial_logistic_regression`** | `raw` | 1,386 | 773 / 613 | 35.93% | $4,448.75 | $5,308.65 | **-$859.90** | 0.84 | $965.96 | 0.97% |
| **`prior_dummy`** | `raw` / `calibrated` | 0 | 0 / 0 | 0.00% | $0.00 | $0.00 | **$0.00** | 0.00 | $0.00 | 0.00% |

---

## 6. Phase Acceptance Status & Forward Boundary

1. **Phase 4 Status**: Formally **`NOT ACCEPTED`**. All remediation steps (quarantine of contaminated file, creation of clean development-only M1 dataset, hardened rebuild script, updated tests, isolated consumer paths, and retraction of hallucinated numbers) are complete and committed. A clean closeout audit is required for acceptance.
2. **2026 Holdout Status**: Classified as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`. The holdout is not described as pristine.
3. **Phase 5 Status**: Strictly **NOT STARTED**. No Phase 5 activities, live broker connections, or forward trading logic may be initiated until formal closeout audit completion.
