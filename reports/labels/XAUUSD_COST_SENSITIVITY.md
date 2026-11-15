# Institutional Execution Cost Sensitivity Report: XAU/USD Gold
**Dataset**: Development Partition (2022-01-02 to 2025-12-31 UTC)  
**Total Development Usable Observations**: 273,713 M5 bars  
**Generated**: 2026-11-15 00:42:15 UTC  
**Status**: AUDITED & VALIDATED (Neutral Sensitivity Diagnostic)

---

## 1. Executive Summary

This report evaluates label sensitivity across 4 versioned institutional cost models on the development historical partition (2022–2025).
The objective is to measure how directional signal density shifts when varying round-turn commission and slippage parameters.

> [!NOTE]
> **Sensitivity Diagnostic Caution**: Observed class distribution changes across friction levels serve strictly as an empirical sensitivity diagnostic of hurdle attainment under historical quotes. They do NOT imply predictive edge, trading profitability, parameter robustness, absence of market noise, or positive expected value.

---

## 2. Cost Scenarios & Microstructure Accounting

All scenarios execute trades against authentic historical M1 quotes:
- **Long**: Enters at executable Ask quote, exits at executable Bid quote.
- **Short**: Enters at executable Bid quote, exits at executable Ask quote.

Because entry and exit prices are distinct Bid/Ask quotes, the **historical bid-ask spread is embedded directly in the execution price difference**:
$$\text{Gross PnL}_{\text{Long}} = \text{Bid}_{\text{exit}} - \text{Ask}_{\text{entry}}$$
$$\text{Gross PnL}_{\text{Short}} = \text{Bid}_{\text{entry}} - \text{Ask}_{\text{exit}}$$

The spread is **NOT** added to friction or deducted a second time.

Commission and slippage assumptions are specified as **ROUND-TURN** values per troy ounce:

| Scenario | Commission (RT) | Commission (Per Side) | Slippage Buffer (RT) | Slippage (Per Side) | Spread Handling | Additional Non-Spread Overhead |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`zero_cost_spread_only`** | $0.00 / oz | $0.00 / oz | $0.00 / oz | $0.00 / oz | Actual historical M1 Bid/Ask | **$0.000 / oz** |
| **`baseline_ecn`** | $0.035 / oz | $0.0175 / oz | $0.05 / oz | $0.025 / oz | Actual historical M1 Bid/Ask | **$0.085 / oz** |
| **`conservative_spot_gold` (Primary)** | **$0.050 / oz** | **$0.0250 / oz** | **$0.10 / oz** | **$0.050 / oz** | Actual historical M1 Bid/Ask | **$0.150 / oz** |
| **`stress_test_extreme`** | $0.070 / oz | $0.0350 / oz | $0.25 / oz | $0.125 / oz | Actual historical M1 Bid/Ask | **$0.320 / oz** |

*Disclaimer: These are quantitative research modeling assumptions for historical simulation, not verified or broker-guaranteed execution terms on MT5.*

---

## 3. Empirical Class Distribution Across Scenarios

Sample: 273,713 usable development M5 bars (2022–2025).

| Scenario | Round-Turn Overhead | BUY (+1) Count (%) | WAIT (0) Count (%) | SELL (-1) Count (%) |
| :--- | :--- | :--- | :--- | :--- |
| `zero_cost_spread_only` | $0.000 / oz | 79,941 (29.21%) | 116,571 (42.59%) | 77,201 (28.21%) |
| `baseline_ecn` | $0.085 / oz | 78,921 (28.83%) | 118,528 (43.30%) | 76,264 (27.86%) |
| **`conservative_spot_gold`** | **$0.150 / oz** | **78,184 (28.56%)** | **119,983 (43.84%)** | **75,546 (27.60%)** |
| `stress_test_extreme` | $0.320 / oz | 76,241 (27.85%) | 123,742 (45.21%) | 73,730 (26.94%) |

---

## 4. Sensitivity Observations

1. **Shift to WAIT**: Moving from `zero_cost_spread_only` ($0.00 overhead) to `conservative_spot_gold` ($0.15 overhead) increases the WAIT proportion by +1.25 percentage points (from 42.58% to 43.83%), with BUY decreasing by 0.64 pp and SELL decreasing by 0.61 pp.
2. **Stress Escalation**: Moving to `stress_test_extreme` ($0.32 overhead) increases the WAIT proportion to 45.21% (+2.63 pp from zero overhead).
3. **Directional Symmetry**: The BUY and SELL class proportions remain roughly symmetric across all overhead tiers (BUY/SELL ratio ~ 1.035).
