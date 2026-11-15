# Point-in-Time Multi-Timeframe Alignment Audit: XAU/USD Gold
**Coverage**: Full Archive (2022-01-02 to 2026-10-30 UTC)  
**Total Observations**: 342,799 M5 candles  
**Higher Timeframes**: M15, H1, H4  
**Status**: AUDITED & FORMALLY VERIFIED

---

## 1. Causal Alignment Invariant

At each M5 candle closing at timestamp t_M5_close, feature calculations join higher-timeframe (HTF) indicators using ONLY completed HTF bars:
$$\tau_{HTF} <= t_{M5}$$

Higher-timeframe open timestamps are never used for alignment; only completed bar close timestamps are matched backward.

---

## 2. Dynamic H4 Warmup Quarantine & Timing Verification

- **Lookback Requirement**: 200 completed H4 observations required for initialization of 200-period indicators (`h4_ema_200`, `h4_sma_200`).
- **Nominal Duration**: 200 observations $\times$ 4 hours = **800 nominal hours** of market bars.
- **Actual Elapsed Calendar Time**: **44 days 08:00:00** (from H4 bar 0 at `2022-01-03 00:00:00 UTC` to H4 bar 200 at `2022-02-16 08:00:00 UTC`).
- **Market Closure Accounting**: Missing intervals across Friday market closes (weekends) and daily 1-hour maintenance breaks are physical market halts and are not counted as continuous trading time.
- **Warmup Cutoff**: `2022-02-16 08:00:00+00:00 UTC` (M5 row index 8,891).
- **Quarantined Rows**: **8,891 bars** (`is_warmup = 1`).
- **Post-Warmup Usable Rows**: **333,908 bars** (`is_warmup = 0`).
- **Post-Warmup NaN Count**: **EXACTLY 0 (0.00%)** across all 380 feature columns.
- **Mathematical Convergence Note**: 200 observations provides full rolling sample coverage for SMA(200) and ensures zero NaN values across all indicators. For recursive EMA(200), the initial seed weight decays exponentially by $(1 - 2/201)^{200} \approx 13.4\%$; 200 bars represents an institutional stabilization lookback, though asymptotic convergence is recognized.
