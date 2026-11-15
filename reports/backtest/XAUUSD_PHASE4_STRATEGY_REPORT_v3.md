# Institutional Quantitative Strategy Backtest Report: XAU/USD Spot Gold (Version 3.0: Dual Bid/Ask OHLC Remediation)

> [!IMPORTANT]
> **SUPERSEDED NOTICE**: This Version 3.0 report supersedes the Step 5.2 report (`XAUUSD_PHASE4_STRATEGY_REPORT_v2.md`).
> The Step 5.5 audit identified that Step 5.2 used a bar-close spread proxy to estimate opening entry prices (`open_mid ± spread/2`)
> and bar-close spread for intrabar barrier monitoring. This Version 3.0 report executes genuine **counterfactual dual Bid/Ask M1 OHLC replay**
> with all 8 independent Dukascopy series (`open_bid`, `high_bid`, `low_bid`, `close_bid`, `open_ask`, `high_ask`, `low_ask`, `close_ask`),
> adverse fills on gap-through-stop, and causal session gap / Friday 16:55 NY pre-close liquidation.

**Date**: 2026-11-15 16:10:51 UTC
**Instrument**: XAU/USD (Spot Gold in USD / Troy Ounce)
**Timeframe**: M5 (5-minute OHLCV decision bars, 1-minute execution bars)
**Evaluation Period**: 2024-01-01 to 2025-12-31 UTC (8 Expanding Chronological Folds, N = 141,551 bars)
**Execution Simulation**: Dual Bid/Ask M1 OHLC Replay (Exact open_ask for Long, open_bid for Short, High/Low Bid for Long barriers, High/Low Ask for Short barriers, Adverse Gap-Through-Stop Fills, Conservative SL Collision Resolution)
**Position Locking**: Continuous single-position locking across fold boundaries
**Sealed Holdout Isolation**: Strictly Enforced (zero 2026 observations loaded or accessed)

---

## 1. Executive Summary & Model Matrix (Version 3.0: Dual Bid/Ask OHLC Remediation)

| Model ID | Probability Source | Trades | Long / Short | Win Rate | Gross Profit ($) | Gross Loss ($) | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe | Sortino |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`lightgbm_multiclass`** | `calibrated` | 501 | 250 / 251 | 36.73% | $1,330.84 | $1,682.36 | **$-351.52** | **0.79** | $422.67 | 0.42% | **-1.58** | -2.40 |
| **`lightgbm_multiclass`** | `raw` | 832 | 448 / 384 | 34.86% | $2,209.90 | $3,032.36 | **$-822.46** | **0.73** | $895.93 | 0.90% | **-2.73** | -3.98 |
| **`multinomial_logistic_regression`** | `calibrated` | 811 | 407 / 404 | 36.50% | $2,812.78 | $3,045.22 | **$-232.44** | **0.92** | $441.84 | 0.44% | **-0.66** | -1.09 |
| **`multinomial_logistic_regression`** | `raw` | 1,386 | 773 / 613 | 35.93% | $4,448.75 | $5,308.65 | **$-859.90** | **0.84** | $965.96 | 0.97% | **-1.96** | -3.07 |
| **`prior_dummy`** | `calibrated` | 0 | 0 / 0 | 0.00% | $0.00 | $0.00 | **$0.00** | **0.00** | $0.00 | 0.00% | **0.00** | 0.00 |
| **`prior_dummy`** | `raw` | 0 | 0 / 0 | 0.00% | $0.00 | $0.00 | **$0.00** | **0.00** | $0.00 | 0.00% | **0.00** | 0.00 |

---

## 2. Trade Exit Reason Distributions (Counterfactual M1 Replay)

| Model ID & Source | Total Trades | Take Profit Hits | Stop Loss Hits | Intrabar Collision SL | Vertical Expirations | Session Gap Expirations |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **`lightgbm_multiclass_calibrated_conservative`** | 501 | 98 | 279 | 0 | 118 | 6 |
| **`lightgbm_multiclass_raw_conservative`** | 832 | 160 | 481 | 0 | 178 | 13 |
| **`multinomial_logistic_regression_calibrated_conservative`** | 811 | 183 | 468 | 0 | 151 | 9 |
| **`multinomial_logistic_regression_raw_conservative`** | 1,386 | 292 | 800 | 0 | 281 | 13 |
| **`prior_dummy_calibrated_conservative`** | 0 | 0 | 0 | 0 | 0 | 0 |
| **`prior_dummy_raw_conservative`** | 0 | 0 | 0 | 0 | 0 | 0 |

---

## 3. Fold-by-Fold Performance Breakdown (`lightgbm_multiclass` Calibrated v2)

| Fold ID | Quarter | Bars | Trades (L/S) | Win Rate | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe Ratio | Skipped Locked |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`fold_1_2024_Q1`** | 1 2024 Q1 | 17,277 | 61 (20/41) | 44.26% | $8.29 | 1.07 | $40.82 | 0.04% | 0.48 | 428 |
| **`fold_2_2024_Q2`** | 2 2024 Q2 | 17,815 | 90 (78/12) | 35.56% | $-103.44 | 0.56 | $108.46 | 0.11% | -4.96 | 746 |
| **`fold_3_2024_Q3`** | 3 2024 Q3 | 18,090 | 64 (12/52) | 42.19% | $7.88 | 1.05 | $34.97 | 0.03% | 0.35 | 540 |
| **`fold_4_2024_Q4`** | 4 2024 Q4 | 17,738 | 43 (33/10) | 37.21% | $-17.68 | 0.84 | $53.28 | 0.05% | -1.03 | 311 |
| **`fold_5_2025_Q1`** | 5 2025 Q1 | 17,280 | 24 (0/24) | 25.00% | $-44.73 | 0.39 | $47.32 | 0.05% | -4.22 | 176 |
| **`fold_6_2025_Q2`** | 6 2025 Q2 | 17,535 | 142 (83/59) | 35.92% | $-129.27 | 0.81 | $214.28 | 0.21% | -2.29 | 893 |
| **`fold_7_2025_Q3`** | 7 2025 Q3 | 18,069 | 44 (0/44) | 29.55% | $-90.60 | 0.44 | $99.88 | 0.10% | -4.89 | 291 |
| **`fold_8_2025_Q4`** | 8 2025 Q4 | 17,747 | 33 (24/9) | 36.36% | $18.03 | 1.12 | $66.57 | 0.07% | 0.57 | 198 |

---

## 4. Disjoint Cost Sensitivity Analyses

### 4.1 Analysis 1: Fixed-Trade-Set Cost Sensitivity (Identical Trade Set)
Evaluates the exact same trade decisions across friction scenarios, isolating pure transaction drag:

| Cost Scenario | Round-Turn Commission | Round-Turn Slippage | Total Friction/oz | Trades | Net Profit ($) | Profit Factor | Max DD ($) | Total Friction Paid ($) |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`zero_cost_spread_only`** | $0.000 | $0.000 | $0.000 | 501 | $-276.37 | **0.83** | $359.70 | $0.00 |
| **`baseline_ecn`** | $0.035 | $0.050 | $0.085 | 501 | $-319.15 | **0.81** | $395.41 | $42.59 |
| **`conservative_spot_gold`** | $0.050 | $0.100 | $0.150 | 501 | $-351.52 | **0.79** | $422.67 | $75.15 |
| **`stress_test_extreme`** | $0.070 | $0.250 | $0.320 | 501 | $-436.69 | **0.75** | $494.41 | $160.32 |

### 4.2 Analysis 2: Scenario-Aware Gating Sensitivity (EV Hurdle Incorporates Friction)
Re-runs the backtest from scratch with scenario friction deducted inside the Net EV gating formula:

| Cost Scenario | Total Friction/oz | Qualifying Trades | Win Rate | Net Profit ($) | Profit Factor | Max DD (%) |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **`zero_cost_spread_only`** | $0.000 | 501 | 37.33% | $-276.37 | **0.83** | 0.36% |
| **`baseline_ecn`** | $0.085 | 501 | 36.93% | $-318.77 | **0.81** | 0.39% |
| **`conservative_spot_gold`** | $0.150 | 501 | 36.73% | $-351.52 | **0.79** | 0.42% |
| **`stress_test_extreme`** | $0.320 | 496 | 36.49% | $-436.42 | **0.75** | 0.49% |

---

## 5. Methodological Invariants & Research-Bias Declarations

1. **Causal Direction-Specific Replay**: Long entries enter at Ask and exit at Bid; Short entries enter at Bid and exit at Ask. The backtest does not use any target labels, label-derived prices, or label-derived exit timestamps.
2. **Conservative Collision Resolution**: When both Take-Profit and Stop-Loss are touched on the same M1 bar, the trade is resolved as an adverse Stop-Loss hit.
3. **DST-Aware Rollover Break**: Rollover maintenance exclusion is anchored to America/New_York local time (17:00–18:00 NY local), correctly adapting between EDT (21:00-22:00 UTC) and EST (22:00-23:00 UTC).
4. **Continuous Fold Locking**: Positions are preserved continuously across walk-forward folds without artificial boundary resets.
5. **Exploratory Status**: Thresholds ($EV \ge \$0.50$, $P \ge 0.45$, spread/ATR $\le 0.15$) are versioned exploratory heuristics and have not been confirmatory pre-registered. Dynamic volatility-adjusted gating will be implemented in Phase 5.
6. **Sealed Holdout Isolation**: 2026 data was completely isolated and unexamined (zero rows loaded).

---

**Version 3.0: Dual Bid/Ask OHLC Remediation Closeout Status**: VERIFIED AND SUPERSEDING VERSION 2.0
