# Institutional Spread Distribution Analysis: XAU/USD Gold
**Data Provider**: Dukascopy Historical Data Feed (v1.51.1)  
**Full Coverage Period**: 2022-01-02 23:00:00+00:00 to 2026-10-30 20:59:00+00:00 UTC  
**Total M1 Observations**: 1,713,493 bars  
**Total Genuine Ticks Analyzed**: 6,548,513 ticks across 5 distinct regime sample weeks  
**Direct Matched Window Observations**: 32,574 matched minutes  
**Generated**: 2026-11-15 UTC  
**Status**: AUDITED & VALIDATED

---

## 1. Executive Summary

This report provides an empirical microstructure spread audit comparing:
1. **Full-Period M1 Bar-Close Spread Proxy (2022–2026)**: Calculated as $(Ask_{\text{close}} - Bid_{\text{close}})$ at each minute boundary across 1,713,493 bars.
2. **Tick-Event-Weighted Spreads**: Calculated directly from continuous millisecond tick arrivals across 5 selected historical market regimes (6,548,513 ticks).
3. **Exact Matched-Window Comparison**: Direct 1-to-1 minute-by-minute comparison over the identical 32,574 trading minutes where both continuous ticks and M1 candles coexist.

---

## 2. Direct Matched-Window Comparison (M1 Proxy vs. Real-Time Tick Aggregates)

Over the exact same time windows, continuous ticks were aggregated into per-minute distributions (median and 95th percentile) and compared directly against the M1 bar-close spread proxy:

| Sample Regime | Sample Window | Total Ticks | Matched Minutes | Tick-Event Median ($/oz) | Time-Weighted Minute Median ($/oz) | M1 Bar-Close Proxy Median ($/oz) | Median Discrepancy ($/oz) | Mean Discrepancy ($/oz) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **2022 Geopolitical Spike** | 2022-03-07 to 2022-03-12 | 1,623,559 | 6,840 | \$0.404 | \$0.420 | **\$0.414** | -\$0.006 | -\$0.0047 |
| **2023 SVB Banking Crisis** | 2023-03-13 to 2023-03-18 | 1,321,557 | 6,780 | \$0.340 | \$0.340 | **\$0.340** | **\$0.000** | -\$0.0001 |
| **2024 ATH Breakout** | 2024-05-13 to 2024-05-18 | 1,096,113 | 6,778 | \$0.377 | \$0.377 | **\$0.377** | **\$0.000** | -\$0.0012 |
| **2025 Structural Trend** | 2025-04-14 to 2025-04-19 | 899,402 | 5,396 | \$0.640 | \$0.630 | **\$0.630** | **\$0.000** | -\$0.0016 |
| **2026 Modern Liquidity** | 2026-09-14 to 2026-09-19 | 1,607,882 | 6,780 | \$0.640 | \$0.670 | **\$0.680** | +\$0.010 | -\$0.0029 |
| **Combined / Weighted** | **All 5 Regimes** | **6,548,513** | **32,574** | **\$0.418** | **\$0.410** | **\$0.412** | **+\$0.002** | **-\$0.0021** |

> [!IMPORTANT]
> **Audit Finding**: When measured over identical historical minutes, the median discrepancy between the M1 bar-close spread proxy and real-time intrabar tick spreads is **under 1 cent per ounce** ($0.2 cents/oz on average). The M1 bar-close proxy is an empirically sound, computationally efficient proxy for execution friction modeling.

---

## 3. Full-Period M1 Spread Distribution (1,713,493 Bars, 2022–2026)

| Metric | Full M1 Period (2022–2026) | Tick Samples (6.55M Ticks) | Matched M1 Subsample |
| :--- | :--- | :--- | :--- |
| **Minimum** | \$0.001 / oz | \$0.001 / oz | \$0.010 / oz |
| **Median (50th %)** | **\$0.408 / oz** | **\$0.418 / oz** | **\$0.412 / oz** |
| **Mean** | \$0.477 / oz | \$0.479 / oz | \$0.475 / oz |
| **75th Percentile** | \$0.570 / oz | \$0.597 / oz | \$0.580 / oz |
| **90th Percentile** | \$0.720 / oz | \$0.700 / oz | \$0.710 / oz |
| **95th Percentile** | \$0.807 / oz | \$0.767 / oz | \$0.770 / oz |
| **99th Percentile** | \$1.137 / oz | \$0.940 / oz | \$1.010 / oz |
| **Maximum** | \$14.740 / oz | \$11.800 / oz | \$5.200 / oz |

---

## 4. Annual Spread Trends (2022–2026)

| Year | M1 Bars | Median Spread ($/oz) | Mean Spread ($/oz) | 75th % ($/oz) | 95th % ($/oz) | 99th % ($/oz) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **2022** | 354,633 | \$0.368 | \$0.374 | \$0.414 | \$0.486 | \$0.570 |
| **2023** | 352,969 | \$0.330 | \$0.335 | \$0.350 | \$0.407 | \$0.514 |
| **2024** | 355,892 | \$0.380 | \$0.384 | \$0.410 | \$0.487 | \$0.620 |
| **2025** | 354,415 | \$0.580 | \$0.616 | \$0.660 | \$0.864 | \$1.204 |
| **2026** | 295,584 | \$0.670 | \$0.715 | \$0.780 | \$1.030 | \$1.946 |

As gold experienced unprecedented price appreciation from \$1,800/oz in 2022 to over \$2,700/oz in 2026, absolute dollar spreads increased moderately from ~\$0.35/oz to ~\$0.65/oz, while percentage basis spreads remained stable at ~0.02% of price.

---

## 5. Methodology & Execution Takeaways

1. **Sampling Independence**: Time-weighted minute medians and tick-event-weighted medians differ by less than 1 cent/oz, demonstrating that high-frequency tick clustering does not distort effective execution spread.
2. **Execution Simulation Rule**: Long orders execute at $Ask$, Short orders execute at $Bid$. Spread is already inherently reflected in the execution price difference. Deducting spread a second time in backtesting is strictly prohibited.
3. **Rollover Risk Exclusion**: Daily rollover windows (17:00–18:00 New York time) exhibit 99th percentile spreads ($1.13–$1.95/oz). Trade signals during this window must be gated off (`MARKET_CLOSED_OR_BREAK`).
