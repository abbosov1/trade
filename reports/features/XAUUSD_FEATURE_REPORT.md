# Institutional Feature Engineering Quality & Architecture Report
## Asset: XAU/USD (Spot Gold / US Dollar)

**Author**: Institutional Quantitative Engineering Team  
**Date**: November 2026  
**Milestone**: Phase 3 Feature Engine  
**Dataset Reference**: Dukascopy M1 Resampled (2024-04-01 to 2024-07-01 UTC)  
**Status**: APPROVED & VALIDATED

---

## 1. Executive Summary

Phase 3 implements an institutional-grade feature extraction pipeline engineered specifically for the physical, macro, and microstructure characteristics of XAU/USD spot gold.

- **Total Base M5 Observations**: 17,880 bars (spanning Q2 2024: April 1, 2024 – July 1, 2024 UTC).
- **Usable Post-Warmup Rows**: 17,680 bars.
- **Initial Warm-up Quarantine**: First 200 bars (`is_warmup = 1`) to allow rolling windows (e.g. 200-period SMAs/EMAs) to stabilize.
- **Total Engineered Feature Dimension**: 380 features (combining base M5, timezone-aware sessions, regimes, and point-in-time aligned M15, H1, H4 metrics).
- **Strict Anti-Lookahead Invariant**: 100% verified. Every higher-timeframe bar is joined causally using backward as-of alignment ($\tau_{HTF} \le t_{M5\_close}$).

> [!IMPORTANT]
> The current dataset covers Q2 2024 (April to June 2024). It serves as an empirical testbed for verifying causal alignment, data shapes, and pipeline mechanics. It is **NOT** presented as statistical proof of live trading profitability or long-term quantitative edge.

---

## 2. Feature Architecture & Taxonomy

The 380 features are categorized into four institutional functional pillars:

### 2.1 Trend & Moving Average Structure
- **Exponential Moving Averages (EMA)**: Spans 9, 20, 50, 100, 200.
- **Simple Moving Averages (SMA)**: Spans 50, 200.
- **ATR-Normalized EMA Slopes**: $\frac{EMA_t - EMA_{t-k}}{k \cdot ATR_{14}}$ ensuring scale independence across varying gold price regimes ($2,200 to $2,450/oz).
- **Price-to-EMA Distances**: $\frac{Close - EMA}{ATR_{14}}$ measured in volatility units.
- **EMA Stack Alignment Score**: Integer score in $[-3, +3]$ measuring multi-moving average bullish/bearish alignment ($EMA_9 > EMA_{20} > EMA_{50} > EMA_{200}$).
- **ADX & Directional Movement**: 14-period Wilder smoothed $ADX$, $+DI$, $-DI$.
- **Return Persistence**: Fraction of positive return bars over rolling 12 bars.

### 2.2 Volatility & Microstructure Friction
- **Average True Range (ATR)**: 14 and 21 periods via Wilder's exponential smoothing in USD/oz.
- **ATR Percentage of Price**: Scale-independent percentage volatility.
- **Rolling Realized Volatility**: Standard deviation of 1-bar log returns across rolling windows of 12, 36, and 72 bars.
- **Parkinson Extreme-Value Volatility**: High-Low volatility estimator over 14 bars.
- **Garman-Klass Efficient Volatility**: Incorporating Open, High, Low, and Close over 14 bars.
- **Bollinger Bands**: 20-period, 2.0 standard deviations; tracking Bandwidth and %B.
- **Volatility Expansion Ratio**: $\frac{ATR_{14}}{\text{SMA}(ATR_{14}, 72)}$ capturing volatility regime shifts.
- **Spread-to-ATR Friction Ratio**: $\frac{Spread}{ATR_{14}}$, measuring transaction friction relative to per-bar range.

### 2.3 Momentum & Oscillators
- **Relative Strength Index (RSI)**: 7 and 14 periods.
- **MACD**: Standard (12, 26, 9) MACD line, signal line, histogram, and ATR-normalized histogram slope.
- **Stochastic Oscillator**: 14-period Fast %K, 3-period Slow %K, and 3-period Slow %D.
- **Williams %R**: 14-period oscillator.
- **Rate of Change (ROC)**: 1, 3, 6, and 12-bar price changes.
- **Log Returns**: 1, 3, 6, and 12-bar continuous returns.

### 2.4 Candle Geometry & Intrabar Price Action
- **Candle Range & Body Size**: Absolute candle spread and real body.
- **Wick Rejection Ratios**: Upper and lower wick size relative to total bar range.
- **Breakout Distances**: Distance to 20-bar rolling High and Low in ATR units.
- **Choppiness Index (CI)**: 14-period fractal consolidation metric ($CI > 61.8$ consolidation, $CI < 38.2$ trending).

### 2.5 Market Sessions & Institutional Fixing Windows
Using Python's `zoneinfo` (`Europe/London`, `America/New_York`, UTC) to account for seasonal Daylight Saving Time transitions:
- `is_asian`: Asian Physical Session (00:00–07:00 UTC).
- `is_london`: London Core (08:00–16:30 London local time).
- `is_new_york`: New York Core (08:00–17:00 NY local time).
- `is_overlap`: London/New York overlap (highest liquidity window for Gold).
- `is_lbma_am_fix`: Morning LBMA Gold Price benchmark window (10:25–10:45 London time).
- `is_lbma_pm_fix`: Afternoon LBMA Gold Price benchmark window (14:55–15:15 London time).
- `is_maintenance_break`: Interbank rollover break (17:00–18:00 NY time).
- `is_weekend_closed`: Friday 17:00 NY to Sunday 18:00 NY.

---

## 3. Empirical Feature Statistics (Q2 2024 Sample)

| Feature | Mean | Std Dev | 25th % | Median | 75th % | Max |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`atr_14` (USD/oz)** | 1.868 | 0.899 | 1.266 | 1.623 | 2.259 | 7.070 |
| **`rsi_14`** | 50.53 | 11.48 | 42.85 | 50.59 | 58.14 | 93.07 |
| **`macd_hist`** | 0.0001 | 0.478 | -0.225 | 0.007 | 0.232 | 3.553 |
| **`adx_14`** | 25.32 | 10.56 | 17.39 | 23.20 | 31.46 | 74.45 |
| **`choppiness_index_14`** | 49.99 | 9.60 | 43.55 | 50.22 | 56.80 | 79.00 |
| **`spread_to_atr`** | 0.252 | 0.120 | 0.169 | 0.234 | 0.305 | 1.187 |
| **`vol_expansion_ratio`** | 1.027 | 0.363 | 0.768 | 0.993 | 1.228 | 3.158 |

---

## 4. Point-in-Time Multi-Timeframe Alignment Verification

The pipeline incorporates higher-timeframe features (M15, H1, H4) using pandas backward as-of joining:
$$\tau_{HTF} \le t_{M5\_close}$$

- An M5 bar closing at `14:05:00 UTC` is matched with the H1 candle ending at `14:00:00 UTC`.
- The in-progress H1 candle (`14:00` to `15:00`) is NOT matched until the M5 bar closing at `15:00:00 UTC`.
- Automated test suites verify that modifying future H1 or H4 bars produces zero changes in historical M5 aligned feature rows.

---

## 5. Storage & Production Artifacts

All processed datasets are saved in Apache Parquet format using PyArrow `zstd` compression:
- `data/features/XAUUSD/XAUUSD_M5_features.parquet` (16 MB, 17,880 rows, 380 cols)
- `data/features/XAUUSD/XAUUSD_M15_features.parquet` (3.3 MB, 5,960 rows)
- `data/features/XAUUSD/XAUUSD_H1_features.parquet` (883 KB, 1,491 rows)
- `data/features/XAUUSD/XAUUSD_H4_features.parquet` (280 KB, 403 rows)
