# Institutional Quantitative Strategy Backtest Report: XAU/USD Spot Gold (Version 2.0)

> [!IMPORTANT]
> **SUPERSEDED NOTICE**: This Version 2.0 report supersedes the previous Step 5 report (`XAUUSD_PHASE4_STRATEGY_REPORT.md`).
> The Step 5.1 audit identified that previous calibrated runs ingested raw probabilities due to missing per-fold calibrated files,
> and evaluated PnL using label-outcome proxy columns from `development_dataset.parquet`. This Version 2.0 report executes
> genuine **direction-specific counterfactual M1 quote-bar replay** and ingests true **temperature-scaled calibrated probabilities**.

**Date**: 2026-11-15 15:19:55 UTC
**Instrument**: XAU/USD (Spot Gold in USD / Troy Ounce)
**Timeframe**: M5 (5-minute OHLCV decision bars, 1-minute execution bars)
**Evaluation Period**: 2024-01-01 to 2025-12-31 UTC (8 Expanding Chronological Folds, N = 141,551 bars)
**Execution Simulation**: Counterfactual M1 Quote-Bar Replay (Ask for Long, Bid for Short, Intrabar SL First Collision Resolution)
**Position Locking**: Continuous single-position locking across fold boundaries
**Sealed Holdout Isolation**: Strictly Enforced (zero 2026 observations loaded or accessed)

---

## 1. Executive Summary & Model Matrix (Version 2.0)

| Model ID | Probability Source | Trades | Long / Short | Win Rate | Gross Profit ($) | Gross Loss ($) | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe | Sortino |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`lightgbm_multiclass`** | `calibrated` | 504 | 251 / 253 | 36.51% | $1,326.13 | $1,697.32 | **$-371.19** | **0.78** | $442.26 | 0.44% | **-1.67** | -2.53 |
| **`lightgbm_multiclass`** | `raw` | 832 | 446 / 386 | 34.74% | $2,202.79 | $2,995.63 | **$-792.84** | **0.74** | $865.34 | 0.86% | **-2.67** | -3.94 |
| **`multinomial_logistic_regression`** | `calibrated` | 814 | 407 / 407 | 35.75% | $2,808.67 | $3,062.67 | **$-254.00** | **0.92** | $451.83 | 0.45% | **-0.72** | -1.19 |
| **`multinomial_logistic_regression`** | `raw` | 1,388 | 772 / 616 | 35.88% | $4,472.20 | $5,249.85 | **$-777.65** | **0.85** | $952.92 | 0.95% | **-1.78** | -2.82 |
| **`prior_dummy`** | `calibrated` | 0 | 0 / 0 | 0.00% | $0.00 | $0.00 | **$0.00** | **0.00** | $0.00 | 0.00% | **0.00** | 0.00 |
| **`prior_dummy`** | `raw` | 0 | 0 / 0 | 0.00% | $0.00 | $0.00 | **$0.00** | **0.00** | $0.00 | 0.00% | **0.00** | 0.00 |

---

## 2. Trade Exit Reason Distributions (Counterfactual M1 Replay)

| Model ID & Source | Total Trades | Take Profit Hits | Stop Loss Hits | Intrabar Collision SL | Vertical Expirations | Session Gap Expirations |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **`lightgbm_multiclass_calibrated_conservative`** | 504 | 98 | 283 | 0 | 117 | 6 |
| **`lightgbm_multiclass_raw_conservative`** | 832 | 159 | 483 | 0 | 178 | 12 |
| **`multinomial_logistic_regression_calibrated_conservative`** | 814 | 184 | 472 | 0 | 149 | 9 |
| **`multinomial_logistic_regression_raw_conservative`** | 1,388 | 293 | 799 | 0 | 283 | 13 |
| **`prior_dummy_calibrated_conservative`** | 0 | 0 | 0 | 0 | 0 | 0 |
| **`prior_dummy_raw_conservative`** | 0 | 0 | 0 | 0 | 0 | 0 |

---

## 3. Fold-by-Fold Performance Breakdown (`lightgbm_multiclass` Calibrated v2)

| Fold ID | Quarter | Bars | Trades (L/S) | Win Rate | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe Ratio | Skipped Locked |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`fold_1_2024_Q1`** | 1 2024 Q1 | 17,277 | 61 (20/41) | 44.26% | $8.29 | 1.07 | $40.83 | 0.04% | 0.48 | 429 |
| **`fold_2_2024_Q2`** | 2 2024 Q2 | 17,815 | 90 (78/12) | 34.44% | $-104.54 | 0.55 | $110.10 | 0.11% | -5.01 | 746 |
| **`fold_3_2024_Q3`** | 3 2024 Q3 | 18,090 | 65 (13/52) | 41.54% | $3.95 | 1.03 | $34.97 | 0.03% | 0.17 | 540 |
| **`fold_4_2024_Q4`** | 4 2024 Q4 | 17,738 | 43 (33/10) | 37.21% | $-17.68 | 0.84 | $53.29 | 0.05% | -1.03 | 311 |
| **`fold_5_2025_Q1`** | 5 2025 Q1 | 17,280 | 25 (0/25) | 24.00% | $-46.98 | 0.40 | $49.57 | 0.05% | -4.21 | 168 |
| **`fold_6_2025_Q2`** | 6 2025 Q2 | 17,535 | 142 (83/59) | 36.62% | $-137.69 | 0.80 | $212.35 | 0.21% | -2.45 | 886 |
| **`fold_7_2025_Q3`** | 7 2025 Q3 | 18,069 | 45 (0/45) | 28.89% | $-94.48 | 0.43 | $103.76 | 0.10% | -5.09 | 294 |
| **`fold_8_2025_Q4`** | 8 2025 Q4 | 17,747 | 33 (24/9) | 36.36% | $17.94 | 1.12 | $66.63 | 0.07% | 0.57 | 198 |

---

## 4. Disjoint Cost Sensitivity Analyses

### 4.1 Analysis 1: Fixed-Trade-Set Cost Sensitivity (Identical Trade Set)
Evaluates the exact same trade decisions across friction scenarios, isolating pure transaction drag:

| Cost Scenario | Round-Turn Commission | Round-Turn Slippage | Total Friction/oz | Trades | Net Profit ($) | Profit Factor | Max DD ($) | Total Friction Paid ($) |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`zero_cost_spread_only`** | $0.000 | $0.000 | $0.000 | 504 | $-295.60 | **0.82** | $378.85 | $0.00 |
| **`baseline_ecn`** | $0.035 | $0.050 | $0.085 | 504 | $-338.55 | **0.80** | $414.69 | $42.84 |
| **`conservative_spot_gold`** | $0.050 | $0.100 | $0.150 | 504 | $-371.20 | **0.78** | $442.27 | $75.60 |
| **`stress_test_extreme`** | $0.070 | $0.250 | $0.320 | 504 | $-456.88 | **0.74** | $514.52 | $161.28 |

### 4.2 Analysis 2: Scenario-Aware Gating Sensitivity (EV Hurdle Incorporates Friction)
Re-runs the backtest from scratch with scenario friction deducted inside the Net EV gating formula:

| Cost Scenario | Total Friction/oz | Qualifying Trades | Win Rate | Net Profit ($) | Profit Factor | Max DD (%) |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **`zero_cost_spread_only`** | $0.000 | 504 | 36.90% | $-295.60 | **0.82** | 0.38% |
| **`baseline_ecn`** | $0.085 | 504 | 36.71% | $-338.41 | **0.80** | 0.41% |
| **`conservative_spot_gold`** | $0.150 | 504 | 36.51% | $-371.19 | **0.78** | 0.44% |
| **`stress_test_extreme`** | $0.320 | 499 | 35.87% | $-456.60 | **0.74** | 0.51% |

---

## 5. Methodological Invariants & Research-Bias Declarations

1. **Causal Direction-Specific Replay**: Long entries enter at Ask and exit at Bid; Short entries enter at Bid and exit at Ask. The backtest does not use any target labels, label-derived prices, or label-derived exit timestamps.
2. **Conservative Collision Resolution**: When both Take-Profit and Stop-Loss are touched on the same M1 bar, the trade is resolved as an adverse Stop-Loss hit.
3. **DST-Aware Rollover Break**: Rollover maintenance exclusion is anchored to America/New_York local time (17:00–18:00 NY local), correctly adapting between EDT (21:00-22:00 UTC) and EST (22:00-23:00 UTC).
4. **Continuous Fold Locking**: Positions are preserved continuously across walk-forward folds without artificial boundary resets.
5. **Exploratory Status**: Thresholds ($EV \ge \$0.50$, $P \ge 0.45$, spread/ATR $\le 0.15$) are versioned exploratory heuristics and have not been confirmatory pre-registered. Dynamic volatility-adjusted gating will be implemented in Phase 5.
6. **Sealed Holdout Isolation**: 2026 data was completely isolated and unexamined (zero rows loaded).

---

**Version 2.0 Closeout Status**: VERIFIED AND SUPERSEDING VERSION 1.0
