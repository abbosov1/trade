# Institutional Quantitative Strategy Backtest Report: XAU/USD Spot Gold

**Date**: 2026-11-15 14:39:35 UTC
**Instrument**: XAU/USD (Spot Gold in USD / Troy Ounce)
**Timeframe**: M5 (5-minute OHLCV)
**Evaluation Period**: 2024-01-01 to 2025-12-31 UTC (8 Expanding Chronological Folds, N = 141,551 bars)
**Execution Model**: Conservative Executable Bid/Ask Pricing (Ask for Long, Bid for Short) + Slippage & Commissions
**Sealed Holdout Isolation**: Strictly Enforced (2026 data unaccessed)

---

## 1. Executive Summary & Model Comparison

| Model ID | Probability Source | Trades | Win Rate | Net Profit ($) | Profit Factor | Max Drawdown (%) | Annualized Sharpe | Annualized Sortino | Calmar Ratio |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`lightgbm_multiclass`** | `calibrated` | 610 | 49.18% | $-355.47 | **0.85** | 0.45% | **-1.19** | -1.61 | -0.41 |
| **`lightgbm_multiclass`** | `raw` | 610 | 49.18% | $-355.47 | **0.85** | 0.45% | **-1.19** | -1.61 | -0.41 |
| **`multinomial_logistic_regression`** | `calibrated` | 1,044 | 48.56% | $202.05 | **1.05** | 0.61% | **0.46** | 0.67 | 0.17 |
| **`multinomial_logistic_regression`** | `raw` | 1,044 | 48.56% | $202.05 | **1.05** | 0.61% | **0.46** | 0.67 | 0.17 |
| **`prior_dummy`** | `calibrated` | 0 | 0.00% | $0.00 | **0.00** | 0.00% | **0.00** | 0.00 | 0.00 |
| **`prior_dummy`** | `raw` | 0 | 0.00% | $0.00 | **0.00** | 0.00% | **0.00** | 0.00 | 0.00 |

---

## 2. Fold-by-Fold Performance Breakdown (LightGBM Calibrated Candidate)

| Fold ID | Quarter | Bars | Trades | Win Rate | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe Ratio |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`fold_1_2024_Q1`** | 1 2024 Q1 | 17,277 | 44 | 65.91% | $34.43 | 1.47 | $33.30 | 0.03% | 2.24 |
| **`fold_2_2024_Q2`** | 2 2024 Q2 | 17,815 | 106 | 42.45% | $-133.06 | 0.58 | $143.89 | 0.14% | -4.70 |
| **`fold_3_2024_Q3`** | 3 2024 Q3 | 18,090 | 80 | 61.25% | $72.25 | 1.46 | $17.99 | 0.02% | 2.72 |
| **`fold_4_2024_Q4`** | 4 2024 Q4 | 17,738 | 64 | 40.62% | $-29.62 | 0.83 | $52.80 | 0.05% | -1.34 |
| **`fold_5_2025_Q1`** | 5 2025 Q1 | 17,280 | 34 | 61.76% | $3.76 | 1.04 | $43.10 | 0.04% | 0.21 |
| **`fold_6_2025_Q2`** | 6 2025 Q2 | 17,535 | 164 | 43.90% | $-287.72 | 0.70 | $298.65 | 0.30% | -4.16 |
| **`fold_7_2025_Q3`** | 7 2025 Q3 | 18,069 | 47 | 53.19% | $-19.72 | 0.85 | $61.90 | 0.06% | -0.92 |
| **`fold_8_2025_Q4`** | 8 2025 Q4 | 17,747 | 71 | 46.48% | $4.21 | 1.01 | $159.03 | 0.16% | 0.07 |

---

## 3. Cost Friction Sensitivity Analysis

| Cost Scenario | Round-Turn Commission | Round-Turn Slippage | Total Friction/oz | Total Trades | Net Profit ($) | Profit Factor | Max DD (%) | Total Friction Paid ($) |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`zero_cost_spread_only`** | $0.000 | $0.000 | $0.000 | 611 | $-261.92 | **0.88** | 0.37% | $0.00 |
| **`baseline_ecn`** | $0.035 | $0.050 | $0.085 | 611 | $-313.87 | **0.86** | 0.41% | $51.94 |
| **`conservative_spot_gold`** | $0.050 | $0.100 | $0.150 | 610 | $-355.47 | **0.85** | 0.45% | $91.50 |
| **`stress_test_extreme`** | $0.070 | $0.250 | $0.320 | 609 | $-464.41 | **0.80** | 0.54% | $194.88 |

---

## 4. Methodological Invariants & Risk Controls

1. **Spread Accounting**: In all simulated trades, entry and exit occur strictly at observable executable quotes (Ask for Long, Bid for Short). The bid-ask spread is natively reflected in price differentials and is **not double-subtracted**.
2. **Net EV Thresholding**: Trades are evaluated against $EV_{net} = P_{win}(2.2 \cdot ATR - c) - (1-P_{win})(1.2 \cdot ATR + c) \ge \$0.50$/oz.
3. **Microstructure Gating**: Bars with $\frac{\text{Spread}}{ATR_{M5}} > 0.15$ or during daily roll break (22:00-23:00 UTC) are strictly invalidated (`WAIT`).
4. **Sequential Execution Mode**: Single-position locking was enforced, preventing overlapping trades from artificially compounding risk or inflating returns.
5. **Holdout Status**: 2026 holdout evaluation is strictly **BLOCKED** to preserve the sealed test partition for future final verification.

---

**Report Status**: VERIFIED AND COMPLETE
