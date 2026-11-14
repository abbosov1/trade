# Quantitative Feature Correlation & Collinearity Report
## Asset: XAU/USD (Spot Gold / US Dollar)

**Author**: Institutional Quantitative Engineering Team  
**Date**: November 2026  
**Scope**: 380 Engineered Features vs. Mutually Exclusive 3-Class Target Label  
**Sample Period**: Q2 2024 (17,680 Usable M5 Bars)  
**Status**: AUDITED

---

## 1. Executive Summary

This report evaluates linear and rank correlation structures across the 380 engineered features, examining:
1. Feature-to-target correlations ($r_{y, x_i}$) with the 3-class target label $\in \{-1, 0, +1\}$ and individual net PnL vectors (`long_net_pnl`, `short_net_pnl`).
2. Inter-feature collinearity clusters across trend, volatility, and momentum indicators.
3. Information redundancy and implications for downstream ML model training (Phase 4).

---

## 2. Feature-to-Target Correlation Analysis

### 2.1 Top Positively Correlated Features with 3-Class Target Label

The 3-class label represents $+1$ for BUY, $-1$ for SELL, and $0$ for WAIT.

| Rank | Feature | Timeframe | Correlation ($r$) | Description |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `h4_macd_hist_slope_atr` | H4 | **+0.0578** | Normalized H4 MACD momentum acceleration |
| 2 | `h1_macd_hist` | H1 | **+0.0510** | H1 MACD Histogram |
| 3 | `h1_return_persistence_12` | H1 | **+0.0508** | Fraction of positive bars over 12 H1 bars |
| 4 | `h1_ema_9_slope_atr` | H1 | **+0.0507** | Short-term H1 moving average slope in ATR units |
| 5 | `h1_stoch_k_14` | H1 | **+0.0480** | H1 Fast Stochastic %K |
| 6 | `h4_log_ret_3` | H4 | **+0.0474** | 3-bar (12-hour) logarithmic return |
| 7 | `h4_roc_3` | H4 | **+0.0473** | 3-bar rate of change % |
| 8 | `m15_macd_signal` | M15 | **+0.0471** | M15 MACD Signal Line |
| 9 | `h1_stoch_d_14` | H1 | **+0.0451** | H1 Slow Stochastic %D |
| 10 | `h1_ema_20_slope_atr` | H1 | **+0.0440** | Medium-term H1 moving average slope |

> [!NOTE]
> Positive correlations with the forward-looking directional label are dominated by higher-timeframe momentum and normalized slope features (H1 and H4), confirming the quantitative hypothesis that higher-timeframe trend persistence provides meaningful directional signal on base M5 observations.

### 2.2 Top Negatively Correlated Features with 3-Class Target Label

| Rank | Feature | Timeframe | Correlation ($r$) | Description |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `h4_ema_50` | H4 | **-0.0822** | Raw H4 50-period EMA price level |
| 2 | `h1_ema_200` | H1 | **-0.0821** | Raw H1 200-period EMA price level |
| 3 | `h1_ema_100` | H1 | **-0.0777** | Raw H1 100-period EMA price level |
| 4 | `h4_ema_20` | H4 | **-0.0741** | Raw H4 20-period EMA price level |
| 5 | `h4_ema_100` | H4 | **-0.0738** | Raw H4 100-period EMA price level |
| 6 | `h1_ema_50` | H1 | **-0.0723** | Raw H1 50-period EMA price level |
| 7 | `m15_ema_200` | M15 | **-0.0722** | Raw M15 200-period EMA price level |
| 8 | `sma_200` | M5 | **-0.0704** | Raw M5 200-period SMA price level |
| 9 | `h4_ema_9` | H4 | **-0.0695** | Raw H4 9-period EMA price level |
| 10 | `m15_ema_100` | M15 | **-0.0692** | Raw M15 100-period EMA price level |

> [!WARNING]
> Raw unnormalized price levels (`ema_50`, `ema_200`, `sma_200`) show negative correlation with forward return labels over this sample. In financial time series, raw price levels are non-stationary and prone to spurious correlation. Phase 4 tree models must prioritize normalized features (`dist_ema_atr`, `ema_slope_atr`) over raw unnormalized price quotes.

---

## 3. Inter-Feature Collinearity Matrix

```
                      atr_14  rsi_14  macd_hist  adx_14  choppiness_14  vol_expansion  spread_to_atr  garman_klass
atr_14                  1.00   -0.04      -0.04    0.24          -0.14           0.62          -0.78          0.95
rsi_14                 -0.04    1.00       0.57   -0.03          -0.02          -0.01           0.01         -0.05
macd_hist              -0.04    0.57       1.00    0.00          -0.01          -0.04           0.01         -0.05
adx_14                  0.24   -0.03       0.00    1.00          -0.30           0.33          -0.24          0.30
choppiness_index_14    -0.14   -0.02      -0.01   -0.30           1.00          -0.18           0.11         -0.17
vol_expansion_ratio     0.62   -0.01      -0.04    0.33          -0.18           1.00          -0.52          0.72
spread_to_atr          -0.78    0.01       0.01   -0.24           0.11          -0.52           1.00         -0.71
garman_klass_vol_14     0.95   -0.05      -0.05    0.30          -0.17           0.72          -0.71          1.00
```

### Key Collinearity Observations:
1. **Garman-Klass Volatility vs. ATR ($r = 0.95$)**:
   Garman-Klass provides a more efficient variance estimate using intrabar OHLC, but tracks ATR closely. Both can be retained for tree-based feature selection in Phase 4.
2. **Spread-to-ATR vs. ATR ($r = -0.78$)**:
   During high-volatility expansions in Gold, per-bar movement expands dramatically relative to quoted broker spread, drastically reducing execution friction as a percentage of expected bar movement.
3. **RSI vs. MACD Histogram ($r = 0.57$)**:
   Both capture short-term momentum divergence, showing moderate but non-redundant correlation.
4. **Choppiness Index vs. ADX ($r = -0.30$)**:
   Demonstrates expected inverse relationship between consolidation/choppiness ($CI$) and directional trend strength ($ADX$).

---

## 4. Phase 4 Recommendations for Modeling

1. **Feature Pruning**: Exclude raw unnormalized moving averages (`ema_9`, `ema_20`, `sma_50`, etc.) from model feature inputs to prevent non-stationary drift. Retain ATR-normalized distances (`dist_ema_9_atr`) and slopes (`ema_9_slope_atr`).
2. **Orthogonal Volatility Inputs**: Retain `spread_to_atr`, `vol_expansion_ratio`, and `choppiness_index_14` as primary risk/regime gating features.
3. **Multi-Timeframe Dominance**: Higher-timeframe momentum and regime flags (H1 and H4) provide complementary directional context to M5 microstructure features.
