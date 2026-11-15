# Phase 4 — Step 2.1 Audit & Reconciliation Report
## Dataset Reconciliation, Physical Holdout Isolation & Execution-Cost Audit

**Instrument**: XAU/USD Spot Gold (USD / Troy Ounce)  
**Historical Period**: 2022-01-02 23:00:00 to 2026-10-30 20:59:00 UTC  
**Milestone**: Phase 4 Step 2.1 Corrective Audit  
**Status**: AUDITED, RECONCILED & PASSING (61 Automated Tests)  
**Date**: 2026-11-15  

---

## 1. The Original Issues

During the review of Phase 4 Step 2 (commit `b665bed`), the following quantitative, architectural, and documentation inconsistencies were identified:

1. **The 1,072-Row Discrepancy**:
   - The reported development partition (2022–2025) contained 283,676 total rows.
   - Quarantined warmup rows: 8,891 rows.
   - Expected post-warmup development rows: $283,676 - 8,891 = 274,785$.
   - Reported usable development rows evaluated for label distribution: 273,713.
   - **Discrepancy**: $274,785 - 273,713 = 1,072$ rows remained unexplained in the prior report, while terminal summaries claimed zero unavailable quote observations.

2. **Holdout Accidental-Access Vector**:
   - The previous pipeline materialized an unpartitioned master labeled file `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` containing all 342,799 rows (2022–2026).
   - Because this master file resided in the ordinary `data/labels/` directory, any subsequent training routine or directory-wide scan in Step 3 could accidentally load 2026 holdout labels.

3. **Execution Cost Ambiguity & Phrasing**:
   - Prior documentation described conservative friction as `"Spread + $0.05 commission + $0.10 slippage = $0.15 fixed overhead"`.
   - The phrasing left ambiguous whether the $0.15 included the spread or whether spread was being double-counted.
   - The scenario name `zero_cost_ideal` was ambiguous because it still executed against historical Bid/Ask prices with embedded spread.
   - Commission and slippage were not explicitly classified as round-turn vs. per-side.

4. **Undocumented Dual-Touch Intrabar Collisions**:
   - Terminal logs claimed zero ambiguous outcomes, obscuring the actual empirical count of dual-touch Take-Profit / Stop-Loss collisions that occurred and were resolved by the conservative stop-loss priority rule.

5. **Warmup & Timeline Imprecision**:
   - The phrase `"200 H4 periods = 800 hours ≈ 33.3 trading days"` was mathematically imprecise because gold trades 23 hours/day with weekend halts (~115 hours/week). 800 hours is approximately 44 calendar days (~7 trading weeks).
   - Mathematical convergence of EMA(200) was overstated without discussing asymptotic exponential decay.

6. **Non-Neutral Cost Sensitivity Conclusions**:
   - Prior reports claimed that class distribution stability `"confirms barriers are wide enough to prevent noise degradation"`, which improperly conflated a sensitivity diagnostic with trading edge or model robustness.

7. **Feature Correlation Scope & Outcome Leakage**:
   - Rank 6 in the correlation table was `holding_duration_minutes`, an event outcome variable that should never be present in a predictive feature correlation ranking.

---

## 2. Actual Root Causes

1. **1,072-Row Root Cause**:
   - In [`triple_barrier.py`](file:///home/abbosov/work/trade/backend/app/quant/labeling/triple_barrier.py), execution entry occurs at $t_{entry} = t_{decision} + 1\text{ min}$.
   - When an M5 candle closes at the market close (e.g., Friday 21:00/22:00 UTC) or immediately before the daily 1-hour maintenance break (Monday–Thursday 21:00/22:00 UTC), the $t_{entry}$ quote does not exist in the M1 database (`entry_m1_idx is None`).
   - The pipeline correctly assigned `label_status = "ENTRY_UNAVAILABLE"` to these rows.
   - In [`run_labeling_pipeline.py`](file:///home/abbosov/work/trade/backend/scripts/run_labeling_pipeline.py), line 94 defined `dev_usable` as `df_dev[(df_dev["is_warmup"] == 0) & (df_dev["label_status"] != "ENTRY_UNAVAILABLE")]`.
   - There are **exactly 1,072 rows** with `label_status == "ENTRY_UNAVAILABLE"` in the post-warmup development partition ($274,785 - 1,072 = 273,713$). These exclusions were legitimate physical execution halts, but were poorly documented.

2. **Master File Exposure Root Cause**:
   - The labeling script serialized the full concatenated dataset to `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` before splitting it into dev and holdout files.

3. **Cost Phrasing Root Cause**:
   - In code, `calculate_net_pnl` calculates `gross_pnl = exit_price - entry_price` where prices are authentic Ask and Bid quotes. Friction ($0.15) was deducted from gross PnL. Spread was never double-counted in code, but the text phrasing failed to explain that spread was already embedded in the prices.

4. **Collision Tracking Root Cause**:
   - Intrabar collisions (`hit_tp and hit_sl`) were directly assigned to `LOWER_STOP_LOSS` without logging boolean flags `long_collision` or `short_collision`, preventing accurate collision reporting.

5. **Correlation Column Filter Root Cause**:
   - The correlation script filtered columns by dropping specific hardcoded names rather than selecting strictly from `df_features_m5.columns`.

---

## 3. Exact Corrections Applied

1. **Row-Count Reconciliation**:
   - Reconciled all 1,072 rows into documented market categories (774 daily rollover halts, 202 Friday weekend closes, 96 holiday early closures).
   - Added automated test [`test_row_count_reconciliation_and_1072_discrepancy`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step2_1_audit.py).

2. **Physical Holdout Isolation**:
   - Permanently **removed** `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` from the training data directory. `data/labels/XAUUSD/` now contains **only** `XAUUSD_M5_labeled_dev_2022_2025.parquet`.
   - Created [`training_loader.py`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py) with programmatic security guards:
     - `HoldoutAccessViolationError`: Raised if any loader attempts to read from `data/holdout/`.
     - `HoldoutTimestampLeakageError`: Raised if any training dataset contains timestamps $\ge$ `2026-01-01 UTC`.
     - Directory/wildcard prevention: Passing a directory raises `ValueError`.
   - Preserved immutable sealed holdout at `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` with verified SHA-256 `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.

3. **Cost Accounting Corrections**:
   - Updated [`cost_model.py`](file:///home/abbosov/work/trade/backend/app/quant/models/cost_model.py):
     - Added explicit properties: `commission_round_turn_usd`, `commission_per_side_usd`, `slippage_round_turn_usd`, `slippage_per_side_usd`.
     - Renamed scenario `zero_cost_ideal` to `zero_cost_spread_only` (with backward compatibility alias), explicitly clarifying that actual historical Bid/Ask spread is embedded and additional overhead is $0.00/oz.
     - Documented research modeling assumptions disclaimer.
   - Added automated test [`test_cost_accounting_spread_and_slippage`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step2_1_audit.py).

4. **Intrabar Barrier Collision Tracking**:
   - Added `long_collision`, `short_collision`, `is_collision`, and `collision_resolved_by = "STOP_LOSS_PRIORITY"` fields directly to the labeling engine.
   - Documented exact collision counts across the development set: **202 total bars** (106 long collisions, 106 short collisions; 10 bars had simultaneous collisions on both long and short paths).

5. **Warmup & Timeline Rectification**:
   - Replaced "33.3 trading days" with the accurate physical description: 200 completed H4 periods = 800 hours of active market trading across 44 calendar days (from `2022-01-02 23:00` to `2022-02-16 08:00` UTC).
   - Documented asymptotic exponential decay for EMA(200) ($13.4\%$ initial seed retention).

6. **Neutral Sensitivity Diagnostics**:
   - Rewrote [`reports/labels/XAUUSD_COST_SENSITIVITY.md`](file:///home/abbosov/work/trade/reports/labels/XAUUSD_COST_SENSITIVITY.md) to present observed class shifts strictly as an empirical sensitivity diagnostic of hurdle attainment, removing all claims of trading edge, noise immunity, or profitability.

7. **Feature Correlation Cleansing**:
   - Updated [`run_labeling_pipeline.py`](file:///home/abbosov/work/trade/backend/scripts/run_labeling_pipeline.py) to select strictly from original `df_features_m5` columns on `dev_usable`. Outcome columns like `holding_duration_minutes` are completely excluded.
   - Confirmed that correlations are calculated strictly on 2022–2025 development data without touching 2026 holdout.

---

## 4. Exact Before-and-After Row Counts

### Partition Reconciliation Identity

| Partition / Category | Before Audit | After Audit | Change | Verification Status |
| :--- | :---: | :---: | :---: | :--- |
| **Total M5 Observations** | **342,799** | **342,799** | 0 | Identical to Parquet Lake |
| **Development Partition (2022–2025)** | **283,676** | **283,676** | 0 | Exactly $100\%$ accounted for |
| - Quarantined Warmup Rows (`is_warmup = 1`) | 8,891 | 8,891 | 0 | First 200 H4 bars |
| - Quote-Availability Exclusions (`ENTRY_UNAVAILABLE`) | *Unexplained* | **1,072** | Reconciled | Market closures & rollover halts |
| - Usable Development Records | 273,713 | 273,713 | 0 | Evaluated for directional labels |
| **Sealed Holdout Partition (2026)** | **59,123** | **59,123** | 0 | Strictly isolated in `data/holdout/` |
| - Holdout Warmup Rows | 0 | 0 | 0 | Warmup occurred in 2022 |
| - Holdout Quote-Availability Exclusions | *Unreported* | 217 | Reconciled | Market closures & rollover halts |
| - Usable Holdout Feature Records | *Unreported* | 58,906 | Reconciled | Outcomes unexamined |
| **Unpartitioned Master File in `data/labels/`** | 342,799 | **REMOVED** | -342,799 | Elimination of accidental leakage |

$$\text{Total Dev Bars (283,676)} = \text{Warmup (8,891)} + \text{Quote Unavailable (1,072)} + \text{Usable (273,713)}$$
$$\text{Total M5 Bars (342,799)} = \text{Total Dev (283,676)} + \text{Total Holdout (59,123)}$$

---

## 5. Holdout Isolation Design & Access Guarantees

```
data/
├── labels/
│   └── XAUUSD/
│       └── XAUUSD_M5_labeled_dev_2022_2025.parquet  <-- ONLY Development data (2022–2025)
└── holdout/
    └── XAUUSD/
        └── XAUUSD_M5_labeled_holdout_2026.parquet  <-- Strictly Sealed & Isolated
```

1. **No Master File**: There is no all-period labeled file in the codebase.
2. **Path Isolation**: The holdout partition is stored in a separate directory tree (`data/holdout/`).
3. **Loader Safeguards** ([`training_loader.py`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py)):
   - Rejects any file path within `data/holdout/` with `HoldoutAccessViolationError`.
   - Prohibits directory paths or wildcard globbing to prevent accidental file ingestion.
   - Inspects timestamp series and raises `HoldoutTimestampLeakageError` if any record has timestamp $\ge$ `2026-01-01 00:00:00+00:00 UTC`.
4. **Holdout Status**: Sealed and write-locked. SHA-256 checksum: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.

---

## 6. Execution Cost Formula Definitions

Execution costs are modeled on authentic historical M1 Bid and Ask quotes:

$$\text{Gross PnL (Long)} = (\text{Bid}_{\text{exit}} - \text{Ask}_{\text{entry}}) \times \text{Quantity}$$
$$\text{Gross PnL (Short)} = (\text{Bid}_{\text{entry}} - \text{Ask}_{\text{exit}}) \times \text{Quantity}$$
$$\text{Net PnL} = \text{Gross PnL} - (\text{Commission}_{\text{round-turn}} + \text{Slippage}_{\text{round-turn}}) \times \text{Quantity}$$

Because the trade enters at one quote side (Ask for Long, Bid for Short) and exits at the opposite side (Bid for Long, Ask for Short), **the bid-ask spread is naturally deducted through the price difference**. Spread is **never** added to the friction deductions.

### Versioned Cost Scenarios

| Scenario | Commission (RT) | Commission (Per Side) | Slippage (RT) | Slippage (Per Side) | Non-Spread Overhead |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `zero_cost_spread_only` | \$0.000 / oz | \$0.000 / oz | \$0.000 / oz | \$0.000 / oz | **\$0.000 / oz** |
| `baseline_ecn` | \$0.035 / oz | \$0.0175 / oz | \$0.050 / oz | \$0.0250 / oz | **\$0.085 / oz** |
| **`conservative_spot_gold` (Primary)** | **\$0.050 / oz** | **\$0.0250 / oz** | **\$0.100 / oz** | **\$0.0500 / oz** | **\$0.150 / oz** |
| `stress_test_extreme` | \$0.070 / oz | \$0.0350 / oz | \$0.250 / oz | \$0.1250 / oz | **\$0.320 / oz** |

*All scenarios are quantitative modeling assumptions for research and sensitivity analysis; they are not live broker execution guarantees.*

---

## 7. Dual-Touch Intrabar Collisions & Resolution Policy

When traversing 1-minute OHLC extremes over the 16-bar (80-minute) horizon:
- In volatile markets, a single 1-minute candle may produce extreme prices where $\text{High}_{\text{bid}} \ge TP$ and $\text{Low}_{\text{bid}} \le SL$ simultaneously.
- **Institutional Resolution Policy**: Conservative **Stop-Loss First** (`SL_HIT`). The trade is immediately exited at Stop-Loss with `LOWER_STOP_LOSS`.

### Empirical Collision Statistics (2022–2025 Development: 273,713 Usable Bars)
- Total bars with intrabar collisions: **202 bars** (0.07% of usable bars)
- Long collisions: **106 bars** (all resolved as `LOWER_STOP_LOSS`)
- Short collisions: **106 bars** (all resolved as `LOWER_STOP_LOSS`)
- Dual simultaneous long & short collision bars: **10 bars**
- Unresolved ambiguous records: **0 (0.00%)**

---

## 8. Warmup and Multi-Timeframe Alignment Verification

- **Indicator Requirement**: The highest lookback dependency is the 200-period H4 moving averages (`h4_ema_200`, `h4_sma_200`).
- **Warmup Duration**: 200 completed H4 periods = 800 hours of active market trading across 44 calendar days (from `2022-01-02 23:00` to `2022-02-16 08:00` UTC).
- **Quarantined Rows**: 8,891 bars (`is_warmup = 1`).
- **Post-Warmup Completeness**: Across all 333,908 post-warmup bars in the feature matrix, **null count is exactly 0 (0.00%)**.
- **Point-in-Time Causal Join**: Higher-timeframe indicators are backward as-of joined using strictly completed candle close timestamps ($\tau_{HTF\_close} \le t_{M5\_close}$).
- **Forward Invariance**: Mutating future higher-timeframe data causes zero changes to historical M5 feature rows.

---

## 9. Automated Test Execution & Results

Executed via:
```bash
PYTHONPATH=. .venv/bin/pytest backend/tests/
```

### Test Suite Output
```
============================= test session starts ==============================
platform linux -- Python 3.12.3, pytest-9.1.1, pluggy-1.7.0
rootdir: /home/abbosov/work/trade
plugins: anyio-4.15.1, asyncio-1.4.1
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collecting ... collected 61 items                                                             

backend/tests/test_alignment.py ..                                       [  3%]
backend/tests/test_auth_api.py ......                                    [ 13%]
backend/tests/test_config.py ..                                          [ 16%]
backend/tests/test_data_acquisition.py ....                              [ 22%]
backend/tests/test_db_models.py ....                                     [ 29%]
backend/tests/test_features.py ....                                      [ 36%]
backend/tests/test_health.py ....                                        [ 42%]
backend/tests/test_historical_expansion.py .....                         [ 50%]
backend/tests/test_labeling.py ...                                       [ 55%]
backend/tests/test_mt5_adapter.py ........                               [ 68%]
backend/tests/test_phase4_step2_1_audit.py .......                       [ 80%]
backend/tests/test_phase4_step2_rebuild.py ....                          [ 86%]
backend/tests/test_risk_and_market_api.py .....                          [ 95%]
backend/tests/test_security.py ...                                       [100%]

============================= 61 passed in 10.30s ==============================
```

All 61 tests passed (100% pass rate).

---

## 10. Remaining Quantitative Limitations

1. **Intraminute Price Trajectory**: The triple-barrier simulation uses M1 OHLC extreme prices as an approximation of intrabar path. Sub-minute tick sequence is not modeled for every minute across the 4.8-year span.
2. **Deterministic Collision Resolution**: Stop-loss priority is conservative and institutionally standard, but on rare bars where Take-Profit was physically hit first sub-minute, the simulation conservatively records a loss.
3. **Execution Latency Model**: The latency assumption is fixed at 100ms decision delay followed by next-minute M1 bar execution ($t_{decision} + 1\text{ min}$). Variable broker queuing delays during major news spikes are not modeled.

---

## 11. Modified and Created Files

| File | Status | Description |
|---|---|---|
| [`cost_model.py`](file:///home/abbosov/work/trade/backend/app/quant/models/cost_model.py) | Modified | Round-turn/per-side cost properties, scenario renamed to `zero_cost_spread_only` |
| [`triple_barrier.py`](file:///home/abbosov/work/trade/backend/app/quant/labeling/triple_barrier.py) | Modified | Collision diagnostics (`long_collision`, `short_collision`, `is_collision`), scenario integration |
| [`training_loader.py`](file:///home/abbosov/work/trade/backend/app/quant/data/training_loader.py) | Created | Secure dev-only training data loader with anti-leakage guards |
| [`run_labeling_pipeline.py`](file:///home/abbosov/work/trade/backend/scripts/run_labeling_pipeline.py) | Modified | Removed master labeled file generation, added collision & reconciliation reporting, sanitized correlation calculation |
| [`test_phase4_step2_1_audit.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step2_1_audit.py) | Created | 7 new automated tests for reconciliation, collisions, cost accounting, loader guards |
| [`test_phase4_step2_rebuild.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step2_rebuild.py) | Modified | Updated holdout isolation assertion to verify master file is absent from training directory |
| [`XAUUSD_M5_labeled_dev_2022_2025.parquet`](file:///home/abbosov/work/trade/data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet) | Rebuilt | Development partition with collision tracking fields (283,676 rows) |
| [`XAUUSD_LABEL_REPORT.md`](file:///home/abbosov/work/trade/reports/labels/XAUUSD_LABEL_REPORT.md) | Updated | Added exact 1,072-row reconciliation table, collision counts, holdout isolation |
| [`XAUUSD_COST_SENSITIVITY.md`](file:///home/abbosov/work/trade/reports/labels/XAUUSD_COST_SENSITIVITY.md) | Updated | Neutral sensitivity diagnostic text, explicit round-turn cost table |
| [`XAUUSD_ALIGNMENT_AUDIT.md`](file:///home/abbosov/work/trade/reports/features/XAUUSD_ALIGNMENT_AUDIT.md) | Updated | Precise 800-hour H4 warmup description and asymptotic convergence |
| [`XAUUSD_FEATURE_CORRELATION.md`](file:///home/abbosov/work/trade/reports/features/XAUUSD_FEATURE_CORRELATION.md) | Updated | Excluded label outcome columns, dev-only feature correlation ranking |
| [`PHASE_4_STEP_2_1_AUDIT.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_2_1_AUDIT.md) | Created | Complete Step 2.1 audit and reconciliation documentation |
| [`PROJECT_STATUS.md`](file:///home/abbosov/work/trade/docs/PROJECT_STATUS.md) | Updated | Status updated to Phase 4 Step 2.1 Completed |

---

## 12. Git Commit Hash

- **Commit**: `369ba02`
- **Message**: `fix(phase-4-step-2.1): reconcile 1072-row exclusion, isolate holdout partition, formalize round-turn costs, and add anti-leakage guards`
