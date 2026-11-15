# Feature Correlation & Collinearity Report: XAU/USD Gold
**Sample**: Development Partition (2022–2025: 273,713 usable M5 bars)  
**Target**: 3-Class Directional Label in [-1 (SELL), 0 (WAIT), +1 (BUY)]  
**Scope**: Evaluated EXCLUSIVELY on development partition. 2026 holdout was not inspected or used.  
**Predictor Space**: 368 numeric candidate features (label outcome columns strictly excluded).  
**Status**: AUDITED

---

## 1. Top Positively Correlated Features with Directional Label

| Rank | Feature | Correlation ($r$) | Category |
| :--- | :--- | :--- | :--- |
| 1 | `h4_ema_stack_score` | **+0.0225** | Normalized directional momentum / slope |
| 2 | `h4_dist_ema_200_atr` | **+0.0218** | Normalized directional momentum / slope |
| 3 | `h4_dist_ema_50_atr` | **+0.0213** | Normalized directional momentum / slope |
| 4 | `h4_ema_200_slope_atr` | **+0.0210** | Normalized directional momentum / slope |
| 5 | `h4_ema_50_slope_atr` | **+0.0205** | Normalized directional momentum / slope |
| 6 | `h1_ema_200_slope_atr` | **+0.0194** | Normalized directional momentum / slope |
| 7 | `h1_dist_ema_200_atr` | **+0.0188** | Normalized directional momentum / slope |
| 8 | `h4_adx_14` | **+0.0187** | Normalized directional momentum / slope |
| 9 | `h4_rsi_14` | **+0.0185** | Normalized directional momentum / slope |
| 10 | `h4_dist_ema_20_atr` | **+0.0171** | Normalized directional momentum / slope |

---

## 2. Top Negatively Correlated Features with Directional Label

| Rank | Feature | Correlation ($r$) | Category |
| :--- | :--- | :--- | :--- |
| 1 | `h4_minus_di_14` | **-0.0178** | Normalized counter-trend / volatility |
| 2 | `m15_choppiness_index_14` | **-0.0127** | Normalized counter-trend / volatility |
| 3 | `h4_spread_to_atr` | **-0.0109** | Normalized counter-trend / volatility |
| 4 | `h1_spread_to_atr` | **-0.0106** | Normalized counter-trend / volatility |
| 5 | `h1_roc_1` | **-0.0097** | Normalized counter-trend / volatility |
| 6 | `h1_log_ret_1` | **-0.0097** | Normalized counter-trend / volatility |
| 7 | `breakout_dist_high_atr` | **-0.0093** | Normalized counter-trend / volatility |
| 8 | `m15_is_trending_down` | **-0.0093** | Normalized counter-trend / volatility |
| 9 | `m15_macd_hist` | **-0.0090** | Normalized counter-trend / volatility |
| 10 | `macd_hist` | **-0.0086** | Normalized counter-trend / volatility |

---

## 3. Quantitative Insights for Step 3 Feature Allowlist
- Raw non-stationary price levels (`ema_50`, `ema_200`, `sma_200`) show spurious negative drift over the 4-year bull market. They must be excluded via strict feature allowlist.
- Normalized ATR-scaled slopes (`h4_ema_stack_score`, `h4_dist_ema_200_atr`, `h4_ema_200_slope_atr`) provide stationary predictive signal.
- The 2026 holdout dataset was NOT used in calculating correlations or ranking features.
