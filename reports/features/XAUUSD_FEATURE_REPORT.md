# Institutional Feature Engineering & Quality Report: XAU/USD Gold
**Asset**: XAU/USD Spot Gold  
**Coverage Period**: 2022-01-02 23:05:00+00:00 to 2026-10-30 21:00:00+00:00 UTC  
**Total M5 Observations**: **342,799 bars**  
**Total Engineered Features**: **380 columns**  
**Warmup Quarantined Rows**: **8,891 bars** (based on 200 completed H4 bars)  
**Total Usable Observations**: **333,908 bars**  
**Status**: APPROVED & VALIDATED

---

## 1. Executive Summary

Phase 4 Step 2 has rebuilt the institutional feature store across the complete 4-year 10-month historical archive (January 2022 to October 2026).
All 63 quantitative indicators were computed deterministically across M5, M15, H1, and H4 timeframes and joined via causal backward as-of alignment.

---

## 2. Warmup & Validity Audit

- **Dynamic Warmup Horizon**: The longest lookback dependency is the H4 200-period moving average (`h4_sma_200`, `h4_ema_200`), requiring 200 completed H4 candles (~800 trading hours ~33.3 trading days).
- **Warmup Cutoff**: H4 candle 200 completed on `2022-02-16 08:00:00 UTC` (M5 row index 8,891).
- **Warmup Quarantine**: The first **8,891 M5 rows** are tagged `is_warmup = 1` and excluded from supervised learning.
- **Post-Warmup Completeness**: After warmup cutoff, **0 features** have null values.

---

## 3. Storage Inventory

| Dataset | Rows | Columns | File Size (MB) |
| :--- | :--- | :--- | :--- |
| `data/features/XAUUSD/XAUUSD_M5_features.parquet` | 342,799 | 380 | 277.46 MB |
| `data/features/XAUUSD/XAUUSD_M15_features.parquet` | 114,273 | 74 | 3.30 MB |
| `data/features/XAUUSD/XAUUSD_H1_features.parquet` | 28,585 | 74 | 0.88 MB |
| `data/features/XAUUSD/XAUUSD_H4_features.parquet` | 7,729 | 74 | 0.28 MB |

---

## 4. Empirical Market Regime Frequencies (% by Year)

| Market Regime State | 2022 (%) | 2023 (%) | 2024 (%) | 2025 (%) | 2026 (%) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`SIDEWAYS`** | 23.7% | 22.9% | 30.0% | 37.9% | 40.7% |
| **`VOLATILITY_EXPANSION`** | 17.3% | 15.7% | 15.9% | 14.1% | 13.8% |
| **`ABNORMAL_SPREAD`** | 26.6% | 29.6% | 15.2% | 7.6% | 0.7% |
| **`LOW_VOLATILITY`** | 8.6% | 7.5% | 11.3% | 10.1% | 11.7% |
| **`HIGH_VOLATILITY`** | 4.1% | 6.4% | 5.2% | 3.7% | 4.4% |
| **`STRONG_TREND_UP`** | 3.4% | 3.4% | 4.5% | 6.0% | 5.8% |
| **`WEAK_TREND_UP`** | 4.3% | 3.7% | 5.2% | 5.9% | 5.7% |
| **`STRONG_TREND_DOWN`** | 3.8% | 3.2% | 3.8% | 4.4% | 5.4% |
| **`WEAK_TREND_DOWN`** | 4.1% | 3.5% | 4.9% | 6.1% | 7.8% |
| **`MARKET_CLOSED_OR_BREAK`** | 4.1% | 4.1% | 4.1% | 4.1% | 4.0% |

