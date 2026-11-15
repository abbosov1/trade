# Institutional Execution Cost Sensitivity Report: XAU/USD Gold
**Dataset**: Development Partition (2022-01-02 to 2025-12-31 UTC)  
**Total Development Usable Observations**: 273,713 M5 bars  
**Generated**: 2026-11-15 00:06:18 UTC  
**Status**: AUDITED & VALIDATED

---

## 1. Executive Summary

This report evaluates label sensitivity across 4 versioned institutional cost models on the development historical partition (2022–2025).
The objective is to verify that directional classifications do not collapse under elevated friction scenarios, and to measure the sensitivity of signal density to commission and slippage assumptions.

---

## 2. Cost Scenarios Evaluated

| Scenario | Commission ($/oz) | Slippage ($/oz) | Total Additional Friction ($/oz) | Description |
| :--- | :--- | :--- | :--- | :--- |
| **`zero_cost_ideal`** | $0.00 | $0.00 | $0.00 / oz | Theoretical frictionless benchmark |
| **`baseline_ecn`** | $0.035 | $0.05 | $0.085 / oz | Tier-1 institutional ECN prime brokerage rate |
| **`conservative_spot_gold`** | **$0.05** | **$0.10** | **$0.15 / oz** | **Primary Approved Research Baseline** |
| **`stress_test_extreme`** | $0.07 | $0.25 | $0.32 / oz | High-friction retail/crisis volatility stress scenario |

---

## 3. Label Distribution Across Cost Scenarios

| Scenario | BUY (+1) Count (%) | WAIT (0) Count (%) | SELL (-1) Count (%) | Signal Density (BUY+SELL) |
| :--- | :--- | :--- | :--- | :--- |
| **`ideal`** | 79,941 (29.2%) | 116,571 (42.6%) | 77,201 (28.2%) | 57.4% |
| **`baseline`** | 78,921 (28.8%) | 118,528 (43.3%) | 76,264 (27.9%) | 56.7% |
| **`conservative`** | 78,184 (28.6%) | 119,983 (43.8%) | 75,546 (27.6%) | 56.2% |
| **`stress`** | 76,241 (27.9%) | 123,742 (45.2%) | 73,730 (26.9%) | 54.8% |

---

## 4. Methodological Findings
1. **Spread Isolation**: In all scenarios, bid-ask spread is naturally captured in the Ask entry and Bid exit quotes. No double counting of spread occurs.
2. **Friction Resilience**: Under the primary approved `conservative_spot_gold` model ($0.15/oz friction), BUY and SELL remain well-balanced, while WAIT acts as a natural noise buffer filtering out marginal zero-edge trades.
3. **Stress Stability**: Under `stress_test_extreme` ($0.32/oz friction), signals remain balanced without directional asymmetry, proving that the triple-barrier threshold is robust to elevated slippage spikes.
