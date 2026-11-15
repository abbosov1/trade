# Feature Correlation & Collinearity Report: XAU/USD Gold
**Sample**: Development Partition (2022–2025: 273,713 usable M5 bars)  
**Target**: 3-Class Label in [-1 (SELL), 0 (WAIT), +1 (BUY)]  
**Status**: AUDITED

---

## 1. Top Positively Correlated Features with Directional Label

| Rank | Feature | Correlation ($r$) | Description |
| :--- | :--- | :--- | :--- |
| 1 | `h4_ema_stack_score` | **+0.0225** | Normalized directional momentum / slope |
| 2 | `h4_dist_ema_200_atr` | **+0.0218** | Normalized directional momentum / slope |
| 3 | `h4_dist_ema_50_atr` | **+0.0213** | Normalized directional momentum / slope |
| 4 | `h4_ema_200_slope_atr` | **+0.0210** | Normalized directional momentum / slope |
| 5 | `h4_ema_50_slope_atr` | **+0.0205** | Normalized directional momentum / slope |
| 6 | `holding_duration_minutes` | **+0.0204** | Normalized directional momentum / slope |
| 7 | `h1_ema_200_slope_atr` | **+0.0194** | Normalized directional momentum / slope |
| 8 | `h1_dist_ema_200_atr` | **+0.0188** | Normalized directional momentum / slope |
| 9 | `h4_adx_14` | **+0.0187** | Normalized directional momentum / slope |
| 10 | `h4_rsi_14` | **+0.0185** | Normalized directional momentum / slope |

---

## 2. Top Negatively Correlated Features with Directional Label

| Rank | Feature | Correlation ($r$) | Description |
| :--- | :--- | :--- | :--- |
| 1 | `h4_minus_di_14` | **-0.0178** | Non-stationary raw moving averages |
| 2 | `m15_choppiness_index_14` | **-0.0127** | Non-stationary raw moving averages |
| 3 | `h4_spread_to_atr` | **-0.0109** | Non-stationary raw moving averages |
| 4 | `h1_spread_to_atr` | **-0.0106** | Non-stationary raw moving averages |
| 5 | `h1_roc_1` | **-0.0097** | Non-stationary raw moving averages |
| 6 | `h1_log_ret_1` | **-0.0097** | Non-stationary raw moving averages |
| 7 | `breakout_dist_high_atr` | **-0.0093** | Non-stationary raw moving averages |
| 8 | `m15_is_trending_down` | **-0.0093** | Non-stationary raw moving averages |
| 9 | `m15_macd_hist` | **-0.0090** | Non-stationary raw moving averages |
| 10 | `macd_hist` | **-0.0086** | Non-stationary raw moving averages |

---

## 3. Quantitative Insights for Modeling
- Non-stationary raw price levels (`ema_50`, `ema_200`, `sma_200`) show spurious negative drift over the 4-year bull market. They must be excluded via strict feature allowlist.
- Normalized ATR-scaled slopes (`h1_ema_9_slope_atr`, `h4_macd_hist_slope_atr`) provide scale-independent, stationary predictive signal.
