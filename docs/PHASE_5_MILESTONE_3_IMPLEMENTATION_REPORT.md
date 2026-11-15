# PHASE 5 — MILESTONE 3 IMPLEMENTATION REPORT
## INSTITUTIONAL VOLATILITY-ADJUSTED POSITION SIZING & MARGIN RISK BUDGETING

**Implementation Date**: 2026-11-16  
**Git Baseline Pre-Milestone 3**: `094cbdff4070d5a140e9238a5da18a3d8a5516a2`  
**Milestone 3 Commit**: *Pending*  
**Milestone 3 Status**: COMPLETED  
**Permanent Data Incident Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Trading System State**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`  

---

## 1. Executive Summary & Authorization Boundary

Phase 5 Milestone 3 implements institutional, deterministic, volatility-adjusted position sizing and margin risk budgeting that integrates with the accepted Phase 5 Milestone 2/2.1 Dynamic ATR Triple-Barrier engine.

### Core Capabilities Delivered:
1. **Deterministic Monetary Risk Budgeting**: Computes exact monetary risk budgets ($\text{Account Equity} \times \text{Requested Risk Fraction}$) bounded strictly by a configurable ceiling (`maximum_per_trade_risk_fraction=0.01`, 1.0% default).
2. **Contract-Size and Instrument-Aware Loss Modeling**: Converts per-unit price stop loss (USD/troy ounce) into monetary loss per standard lot using broker contract specification (`spec.contract_size`), natively accounting for observable spread without double counting and incorporating round-turn execution friction.
3. **Point-in-Time Causal Currency Conversion**: Supports multi-currency accounts and profit/margin conversions via `CurrencyConversionRate` with strict temporal causality assertions (`observed_at <= available_at <= decision_at`) and configurable staleness thresholds (`max_conversion_staleness_seconds=3600.0`).
4. **Volume-Step Downward Quantization & Post-Rounding Risk Invariant**: Quantizes raw risk lots strictly downwards to the broker volume step lattice (`ROUND_FLOOR`). Enforces post-rounding risk recalculation ensuring `actual_stop_loss_account <= risk_budget_account` without any risk budget breach tolerance. If raw volume is below `spec.volume_min`, the engine fails closed with `RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME` and never rounds up.
5. **Independent Margin Headroom & Allocation Ceilings**: Independently calculates required margin per lot and validates both broker available margin and an institutional maximum margin allocation ceiling (`max_margin_allocation_fraction=0.50`, 50% default). Excess margin never enlarges position size; tight margin safely reduces position size or fails closed.
6. **Explicit Comprehensive Rejection Taxonomy**: Employs a typed enumeration (`PositionSizerRejectionReason`) with 20 distinct, non-overlapping rejection codes covering input validity, barrier status, instrument specification, currency causality, risk budgets, and margin limits.

### Strict Scope & Data Guardrails Enforced:
- **Zero Protected Data Access**: No access, reading, scanning, or hashing of `data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, raw 2026 data, or `development_dataset.parquet`.
- **Zero Real Data Dependency**: Purely in-memory, deterministic synthetic test fixtures were used for development and verification.
- **Strictly Limited Scope**: Portfolio circuit breakers (Milestone 4), news blackout enforcement (Milestone 5), pre-trade signal synthesis (Milestone 6), broker execution adapter, and live trading remain **NOT STARTED** and pending separate authorization.
- **Permanent Incident Classification**: Preserved exactly as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.

---

## 2. Architecture & Modules Implemented

### 2.1 Package Structure
- [`backend/app/quant/risk/__init__.py`](file:///home/abbosov/work/trade/backend/app/quant/risk/__init__.py): Exported public interfaces for Milestone 3 (`PositionSizer`, `PositionSizerConfig`, `PositionSizingOutput`, `CurrencyConversionRate`, `PositionSizerRejectionReason`).
- [`backend/app/quant/risk/position_sizer.py`](file:///home/abbosov/work/trade/backend/app/quant/risk/position_sizer.py): Core position sizing engine, data contracts, causal currency conversion logic, downward volume-step quantization, margin headroom evaluation, post-rounding risk invariants, and fail-closed validation.
- [`backend/tests/test_phase5_milestone3_position_sizer.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone3_position_sizer.py): 57 deterministic synthetic unit tests across 6 test suites covering risk budgets, contract sizes, currency conversions, volume lattices, margin constraints, and fail-closed rejection behavior.

---

## 3. Position Sizing & Margin Budgeting Mathematics

### 3.1 Monetary Risk Budgeting
The monetary risk budget represents the maximum permissible loss for a single trade in the account currency:
$$\text{risk\_budget\_account} = \text{account\_equity} \times \text{requested\_risk\_fraction}$$

**Constraints & Invariants**:
- $\text{account\_equity} > 0$ and finite; otherwise fails closed with `INVALID_ACCOUNT_EQUITY`.
- $0 < \text{requested\_risk\_fraction} \le \text{config.maximum\_per\_trade\_risk\_fraction}$; otherwise fails closed with `INVALID_REQUESTED_RISK_FRACTION` or `REQUESTED_RISK_EXCEEDS_CEILING`.

### 3.2 Loss per Unit & Spread Accounting
The loss per underlying unit (USD/troy ounce for XAU/USD) incorporates the executable-side price risk and round-turn friction:
$$\text{loss\_per\_unit} = \text{barrier.trade\_stop\_risk\_price} + \text{round\_turn\_friction\_usd}$$

**Executable Spread Semantics**:
- For **BUY (Long)**: $\text{trade\_stop\_risk\_price} = P_{\text{entry\_ask}} - P_{\text{stop\_bid}}$. The observable bid/ask spread is already embedded in this price distance.
- For **SELL (Short)**: $\text{trade\_stop\_risk\_price} = P_{\text{stop\_ask}} - P_{\text{entry\_bid}}$. The observable bid/ask spread is already embedded in this price distance.
- **Double Counting Prevention**: The bid/ask spread is strictly **not** added again in friction. Friction comprises round-turn commission and execution slippage only.

### 3.3 Loss per Standard Lot & Currency Conversion
For an instrument with base contract size $\text{spec.contract\_size}$ (e.g., 100.0 troy oz per standard lot for XAU/USD):
$$\text{loss\_per\_lot\_profit\_ccy} = \text{loss\_per\_unit} \times \text{spec.contract\_size}$$

When the instrument profit currency differs from the account currency:
$$\text{loss\_per\_lot\_account} = \text{loss\_per\_lot\_profit\_ccy} \times R_{\text{profit}\to\text{account}}$$
where $R_{\text{profit}\to\text{account}}$ is the point-in-time exchange rate (units of account currency per 1 unit of profit currency).

### 3.4 Raw Risk Lots & Downward Quantization
The theoretical risk-budgeted lot size is:
$$\text{raw\_risk\_lots} = \frac{\text{risk\_budget\_account}}{\text{loss\_per\_lot\_account}}$$

To respect broker order execution lattices, raw lots are quantized downwards to integer multiples of $\text{spec.volume\_step}$:
$$\text{step\_count} = \left\lfloor \frac{\text{raw\_risk\_lots}}{\text{spec.volume\_step}} \right\rfloor$$
$$\text{risk\_lots} = \text{step\_count} \times \text{spec.volume\_step}$$

**Quantization Guardrails**:
- If $\text{risk\_lots} < \text{spec.volume\_min}$: The risk budget cannot support even the minimum trade size without exceeding allowable risk. The engine **fails closed** with `RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME` and **never rounds up**.
- If $\text{risk\_lots} > \text{spec.volume\_max}$: The position is capped at $\text{spec.volume\_max}$.

### 3.5 Margin Requirement & Allocation Ceilings
Required margin per standard lot in margin currency is:
$$\text{margin\_per\_lot\_margin\_ccy} = P_{\text{entry}} \times \text{spec.contract\_size} \times \text{spec.margin\_initial}$$
$$\text{margin\_per\_lot\_account} = \text{margin\_per\_lot\_margin\_ccy} \times R_{\text{margin}\to\text{account}}$$

**Margin Headroom & Ceilings**:
1. **Available Margin Headroom**: Broker reported $\text{available\_margin}$.
2. **Policy Margin Ceiling**: Institutional maximum margin allocation:
   $$\text{margin\_ceiling\_account} = \text{account\_equity} \times \text{config.max\_margin\_allocation\_fraction}$$
3. **Effective Margin Headroom**:
   $$\text{effective\_margin\_headroom} = \min(\text{available\_margin}, \text{margin\_ceiling\_account})$$

**Margin Capacity**:
$$\text{max\_margin\_lots} = \left\lfloor \frac{\text{effective\_margin\_headroom} / \text{margin\_per\_lot\_account}}{\text{spec.volume\_step}} \right\rfloor \times \text{spec.volume\_step}$$

- If $\text{available\_margin} < \text{spec.volume\_min} \times \text{margin\_per\_lot\_account}$: fails closed with `INSUFFICIENT_AVAILABLE_MARGIN`.
- If $\text{margin\_ceiling\_account} < \text{spec.volume\_min} \times \text{margin\_per\_lot\_account}$: fails closed with `MARGIN_ALLOCATION_LIMIT_EXCEEDED`.

### 3.6 Final Volume Determination & Post-Rounding Invariant
The final trade volume is constrained by both risk budget and margin headroom:
$$\text{allocated\_volume} = \min(\text{risk\_lots}, \text{max\_margin\_lots})$$

**Strict Post-Rounding Risk Invariant**:
$$\text{actual\_stop\_loss\_account} = \text{allocated\_volume} \times \text{loss\_per\_lot\_account} \le \text{risk\_budget\_account}$$
Because downward truncation ($\lfloor \cdot \rfloor$) is strictly applied and verified by decimal arithmetic, $\text{actual\_stop\_loss\_account}$ will never exceed $\text{risk\_budget\_account}$. If floating-point representation ever causes a micro-breach, the engine decrements $\text{allocated\_volume}$ by one `volume_step`.

**Independence of Constraints**:
- Excess margin headroom **never** expands position size beyond $\text{risk\_lots}$.
- Binding margin constraints safely reduce position volume down to the nearest valid step $\ge \text{volume\_min}$.

---

## 4. Point-in-Time Currency Conversion & Causality Architecture

To prevent lookahead bias and ensure operational reliability, currency conversions are represented by the `CurrencyConversionRate` dataclass:

```python
@dataclass(frozen=True)
class CurrencyConversionRate:
    from_currency: str
    to_currency: str
    rate: float
    observed_at: datetime
    available_at: datetime
```

### Causality Invariants Enforced:
1. **Temporal Ordering**: $\text{observed\_at} \le \text{available\_at} \le \text{decision\_timestamp}$. Any rate where $\text{available\_at} > \text{decision\_timestamp}$ is strictly rejected with `CURRENCY_CONVERSION_NON_CAUSAL`.
2. **Freshness & Staleness**: $(\text{decision\_timestamp} - \text{available\_at}) \le \text{max\_conversion\_staleness\_seconds}$. Stale exchange rates are rejected with `CURRENCY_CONVERSION_STALE`.
3. **Positivity & Finite Values**: Rates must be finite and $> 0.0$. Negative, zero, NaN, or infinite rates are rejected with `INVALID_CURRENCY_CONVERSION_RATE`.

---

## 5. Rejection Reason Taxonomy

The position sizer employs an exhaustive, typed enumeration (`PositionSizerRejectionReason`):

| Rejection Code | Description |
|---|---|
| `UNACCEPTED_BARRIER` | Input dynamic barrier was rejected by the barrier calculator |
| `MISSING_BARRIER_FINGERPRINT` | Dynamic barrier output lacks a valid configuration SHA-256 fingerprint |
| `INVALID_BARRIER_DATA` | Barrier fields are missing, non-finite, or non-positive |
| `UNSUPPORTED_REGIME` | Volatility regime is not approved for position sizing (`EXTREME` or `UNKNOWN`) |
| `INVALID_ACCOUNT_EQUITY` | Account equity is $\le 0$, NaN, infinite, or non-numeric |
| `INVALID_ACCOUNT_CURRENCY` | Account currency is empty, missing, or malformed |
| `INVALID_REQUESTED_RISK_FRACTION` | Requested risk fraction is $\le 0$, NaN, or infinite |
| `REQUESTED_RISK_EXCEEDS_CEILING` | Requested risk fraction exceeds `maximum_per_trade_risk_fraction` (1.0%) |
| `INVALID_AVAILABLE_MARGIN` | Available margin is $\le 0$, NaN, infinite, or non-numeric |
| `INVALID_MARGIN_CEILING_CONFIG` | Configured margin allocation ceiling is $\le 0$ or $> 1.0$ |
| `INVALID_INSTRUMENT_SPEC` | Instrument specification is missing or contains non-positive dimensions |
| `INVALID_VOLUME_LATTICE` | Broker `volume_min`, `volume_max`, or `volume_step` are inconsistent or non-positive |
| `CURRENCY_CONVERSION_MISSING` | Required currency conversion rate was not provided |
| `CURRENCY_CONVERSION_STALE` | Currency conversion rate exceeds maximum permitted staleness |
| `CURRENCY_CONVERSION_NON_CAUSAL` | Currency conversion rate timestamp is in the future relative to decision time |
| `INVALID_CURRENCY_CONVERSION_RATE` | Currency conversion rate is non-positive, NaN, or infinite |
| `INVALID_EXECUTION_COST` | Execution cost override contains negative commission or slippage |
| `RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME` | Risk budget cannot support broker minimum trade volume |
| `INSUFFICIENT_AVAILABLE_MARGIN` | Available account margin cannot support broker minimum trade volume |
| `MARGIN_ALLOCATION_LIMIT_EXCEEDED` | Margin allocation ceiling prevents opening broker minimum trade volume |

---

## 6. Verification & Test Suite Results

### 6.1 Milestone 3 Unit Tests (`test_phase5_milestone3_position_sizer.py`)
57 deterministic synthetic tests passing (100% pass rate in 0.15s):
- **`TestRiskBudgetCalculations` (15 tests)**: Verifies exact monetary risk budgets across varying equity and risk fractions, ceiling boundary enforcement (1.0% exact accepted, 1.01% rejected), and fail-closed handling for invalid/non-finite equities and risk fractions.
- **`TestContractSizeAndCurrencyConversions` (15 tests)**: Verifies position sizing across standard (100.0 oz), mini (10.0 oz), and micro (1.0 oz) contracts; identity conversion when account currency equals profit currency; cross-currency conversion (USD to EUR); and fail-closed handling for missing, stale, future, negative, NaN, and infinite conversion rates.
- **`TestVolumeCalculationsAndRounding` (9 tests)**: Verifies exact downward step rounding (`ROUND_FLOOR`), coarse volume steps (0.10 lots), fail-closed rejection when raw volume is below `volume_min` without rounding up, maximum volume capping at `volume_max`, inconsistent broker volume lattices, and effective units represented.
- **`TestMarginBudgetingAndHeadroom` (4 tests)**: Verifies margin requirement accuracy, fail-closed rejection for insufficient available margin, fail-closed rejection for margin allocation ceiling breaches, and safe volume reduction when margin headroom is more restrictive than risk budget.
- **`TestIndependentRiskAndMarginConstraints` (2 tests)**: Confirms that ample excess margin never enlarges position size beyond the risk budget, and that tight risk budgets strictly bind even with abundant margin.
- **`TestFailClosedAudits` (12 tests)**: Verifies fail-closed behavior for unaccepted barriers, missing fingerprints, non-positive stop risk price, extreme/unknown volatility regimes, timezone-naive decision timestamps, empty account currencies, negative cost overrides, missing instrument specs, and non-masking multiple error accumulation.

### 6.2 Full Safe Regression Suite
Executed without touching quarantined historical parquet datasets:
```
237 passed in 3.27s
```
- Milestone 3 Position Sizer: 57 passed
- Milestone 2 & 2.1 Dynamic Barriers: 71 passed
- Milestone 1 Regime & MTF: 60 passed
- Existing Features, Alignment, Labeling, DB, Security & API suites: 49 passed

---

## 7. Data Boundary & Incident Compliance

- **Incident Classification**: Preserved strictly as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Zero Protected Data Access**: Confirmed zero calls or references to `data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, raw 2026 data, or `development_dataset.parquet`.
- **Operating Environment**: All tests run strictly with `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

---

## 8. Remaining Limitations & Blockers for Milestone 4

The completion of Milestone 3 establishes a deterministic, mathematically verified position sizing engine. However, the following components remain unbuilt and must be completed in subsequent milestones before any trade execution can occur:
1. **Portfolio Risk Circuit Breakers (Milestone 4)**: Daily loss limits, peak-to-trough drawdown limits, consecutive loss cooldown counters, and emergency system-wide kill switches.
2. **Economic News Blackout Enforcement (Milestone 5)**: High-impact macroeconomic release buffers (CPI, NFP, FOMC) with pre- and post-release execution blocks.
3. **Pre-Trade Decision Synthesizer (Milestone 6)**: Synthesis of machine-learning calibrated probabilities, multi-timeframe regime alignment, dynamic barrier geometry, and net expected value hurdles into unified trade orders.
4. **Broker Execution Adapters & Paper Trading (Phase 8)**: Live broker order submission remains completely disabled.
