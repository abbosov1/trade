# Quantitative Feature Engine Audit Report: XAU/USD Gold
**Coverage**: Full Multi-Year Archive 2022-01-02 to 2026-10-30 UTC  
**Total M5 Observations**: 342,799 candles  
**Feature Columns**: 380  
**Quarantined Warmup Bars**: 8,891  
**Usable Post-Warmup Bars**: 333,908  
**Missing Values on Usable**: 0 (0.00%)  
**Status**: AUDITED

---

## 1. Feature Dimension Summary

- Base OHLCV and return lags: 14 cols
- Volatility estimators (ATR, Parkinson, Garman-Klass): 18 cols
- Trend & Microstructure (EMA Slopes, Choppiness Index, Spread/ATR): 22 cols
- Session flags & Institutional Fixings: 11 cols
- Gold Market Regimes (10 classes, 9 boolean flags): 19 cols
- Resampled M15 indicators: 88 cols
- Resampled H1 indicators: 88 cols
- Resampled H4 indicators: 88 cols
- Causal alignment timestamps and metadata: 32 cols
- **Total Columns**: 380
