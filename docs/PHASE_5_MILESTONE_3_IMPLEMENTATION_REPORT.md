# PHASE 5 — MILESTONE 3 & 3.1 IMPLEMENTATION REPORT
## INSTITUTIONAL VOLATILITY-ADJUSTED POSITION SIZING & MARGIN RISK BUDGETING
### INCLUDING MILESTONE 3.1 VOLUME LATTICE, MARGIN CURRENCY & TIMESTAMP REMEDIATION

**Implementation Date**: 2026-11-16  
**Git Baseline Pre-Milestone 3**: `094cbdff4070d5a140e9238a5da18a3d8a5516a2`  
**Milestone 3 Baseline Commit**: `0b6004922171a73d29ff92045cde79561df2e199`  
**Milestone 3.1 Status**: REMEDIATED & VERIFIED  
**Permanent Data Incident Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Trading System State**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`  

---

## 1. Executive Summary & Remediation Boundary

Phase 5 Milestone 3 & 3.1 implements institutional, deterministic, volatility-adjusted position sizing and margin risk budgeting that integrates directly with the accepted Phase 5 Milestone 2/2.1 Dynamic ATR Triple-Barrier engine.

### Core Capabilities & Remediated Flaws:
1. **Explicit Volume Lattice Conventions (`VolumeLatticeConvention`)**:
   - **`ZERO_ORIGIN`**: $V = n \times \text{volume\_step}$ such that $\text{volume\_min} \le V \le \text{volume\_max}$. Smallest legal volume is $\lceil \text{volume\_min} / \text{volume\_step} \rceil \times \text{volume\_step}$, preventing false rejections.
   - **`MIN_ORIGIN`**: $V = \text{volume\_min} + n \times \text{volume\_step}$ such that $V \le \text{volume\_max}$, where $n \ge 0$.
   - **Maximum Volume Clamping**: Always clamps downward to the largest legal volume on the lattice; never assigns unaligned `volume_max` directly.
   - **Missing/Unknown Convention**: Missing, unknown, or inconsistent volume lattices fail closed with `INVALID_VOLUME_LATTICE` or `INVALID_VOLUME_CONSTRAINTS`.
2. **Dimensionally Sound Two-Leg Margin Currency Conversion**:
   - Explicitly establishes that notional is denominated in **`profit_currency`** (quote currency, USD):
     $$\text{notional\_profit} = \text{entry\_price} \times \text{contract\_size}$$
     $$\text{margin\_amount\_profit} = \text{notional\_profit} \times \text{margin\_initial}$$
   - Converts from `profit_currency` to `margin_currency` via causal exchange rate $R_{\text{profit}\to\text{margin}}$ (identity if identical):
     $$\text{margin\_amount\_margin} = \text{margin\_amount\_profit} \times R_{\text{profit}\to\text{margin}}$$
   - Converts from `margin_currency` to `account_currency` via causal exchange rate $R_{\text{margin}\to\text{account}}$ (identity if identical):
     $$\text{margin\_per\_lot\_account} = \text{margin\_amount\_margin} \times R_{\text{margin}\to\text{account}}$$
   - Eliminates the previous dimensional defect where margin notional in USD was mistakenly treated as EUR without conversion.
3. **Timezone-Awareness Validation on All Conversion Timestamps**:
   - `CurrencyConversionRate` requires `observed_at` and `available_at` to be timezone-aware. Naive timestamps fail closed with `INVALID_INPUT_TIMESTAMP`, eliminating unhandled Python `TypeError` exceptions. Aware timestamps are normalized to UTC for safe causal comparisons ($\text{observed\_at} \le \text{available\_at} \le \text{decision\_at}$).
4. **Configured Maximum Risk Ceiling Output Attribute**:
   - [`PositionSizingOutput`](file:///home/abbosov/work/trade/backend/app/quant/risk/position_sizer.py#L86) explicitly exposes `configured_maximum_risk_fraction: float` across both accepted and rejected sizing evaluations.
5. **Post-Rounding Monetary Risk & Margin Headroom Invariants**:
   - Downward quantization is strictly applied using `Decimal` arithmetic.
   - Invariant enforced: $\text{actual\_stop\_loss\_account} \le \text{risk\_budget\_account}$ with zero breach tolerance.
   - Restrictive margin headroom safely scales volume down to a legal step $\ge \text{first\_legal\_volume}$. Excess margin never expands volume beyond the risk budget.

---

## 2. Architecture & Modules Implemented

### 2.1 Package Structure
- [`backend/app/quant/models/instrument_spec.py`](file:///home/abbosov/work/trade/backend/app/quant/models/instrument_spec.py): Added [`VolumeLatticeConvention`](file:///home/abbosov/work/trade/backend/app/quant/models/instrument_spec.py#L8-L15) (`ZERO_ORIGIN`, `MIN_ORIGIN`) and `volume_step_lattice: Optional[str] = None` attribute with serialization support.
- [`backend/app/quant/risk/__init__.py`](file:///home/abbosov/work/trade/backend/app/quant/risk/__init__.py): Exported public interfaces (`PositionSizer`, `PositionSizerConfig`, `PositionSizingOutput`, `CurrencyConversionRate`, `PositionSizerRejectionReason`, `VolumeLatticeConvention`).
- [`backend/app/quant/risk/position_sizer.py`](file:///home/abbosov/work/trade/backend/app/quant/risk/position_sizer.py): Remediated sizing engine with exact lattice quantization (`quantize_volume_to_lattice`), two-leg margin conversion (`resolve_currency_conversion`), timezone-aware timestamp normalization (`validate_and_normalize_utc`), and `configured_maximum_risk_fraction` output exposure.
- [`backend/tests/test_phase5_milestone3_position_sizer.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone3_position_sizer.py): 65 deterministic synthetic unit tests across 8 test suites.

---

## 3. Mathematical Formulations & Semantics

### 3.1 Monetary Risk Budgeting
$$\text{risk\_budget\_account} = \text{account\_equity} \times \text{requested\_risk\_fraction}$$
Constraint: $0 < \text{requested\_risk\_fraction} \le \text{config.maximum\_per\_trade\_risk\_fraction}$ ($1.0\%$ default).

### 3.2 Loss per Unit & Spread Accounting
$$\text{loss\_per\_unit} = \text{barrier.trade\_stop\_risk\_price} + \text{round\_turn\_friction\_usd}$$
- Spread is already embedded in `barrier.trade_stop_risk_price` ($P_{\text{entry\_ask}} - P_{\text{stop\_bid}}$ for BUY; $P_{\text{stop\_ask}} - P_{\text{entry\_bid}}$ for SELL).
- Round-turn friction ($0.15/oz$ default) comprises commission and slippage only; spread is **not** double-counted.

### 3.3 Loss per Standard Lot & FX Conversion
$$\text{loss\_per\_lot\_profit} = \text{loss\_per\_unit} \times \text{spec.contract\_size}$$
$$\text{loss\_per\_lot\_account} = \text{loss\_per\_lot\_profit} \times R_{\text{profit}\to\text{account}}$$

### 3.4 Explicit Volume Lattice Quantization
Let $v_{min} = \text{Decimal}(\text{volume\_min})$, $v_{max} = \text{Decimal}(\text{volume\_max})$, $v_{step} = \text{Decimal}(\text{volume\_step})$, and $r = \text{raw\_lots}$.

#### Case A: `ZERO_ORIGIN`
- Smallest legal volume: $v_{first} = \lceil v_{min} / v_{step} \rceil \times v_{step}$.
- Largest legal volume: $v_{last} = \lfloor v_{max} / v_{step} \rfloor \times v_{step}$.
- If $r < v_{first}$: fails closed with `RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME`.
- Otherwise: $v_{selected} = \min(\lfloor r / v_{step} \rfloor \times v_{step}, v_{last})$.

#### Case B: `MIN_ORIGIN`
- Smallest legal volume: $v_{first} = v_{min}$.
- Largest legal volume: $v_{last} = v_{min} + \lfloor (v_{max} - v_{min}) / v_{step} \rfloor \times v_{step}$.
- If $r < v_{first}$: fails closed with `RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME`.
- Otherwise: $v_{selected} = \min(v_{min} + \lfloor (r - v_{min}) / v_{step} \rfloor \times v_{step}, v_{last})$.

**Mandatory Example Verification ($v_{min}=0.03, v_{step}=0.02, v_{max}=0.15$)**:
- **`ZERO_ORIGIN`**: Legal sequence is $\{0.04, 0.06, 0.08, 0.10, 0.12, 0.14\}$. Raw $0.038$ fails closed; raw $0.045 \to 0.04$; raw $0.20 \to 0.14$ (clamped, never $0.15$).
- **`MIN_ORIGIN`**: Legal sequence is $\{0.03, 0.05, 0.07, 0.09, 0.11, 0.13, 0.15\}$. Raw $0.038 \to 0.03$; raw $0.049 \to 0.03$; raw $0.20 \to 0.15$.

### 3.5 Two-Leg Margin Currency Conversion
1. Notional in profit currency:
   $$\text{notional\_profit} = \text{entry\_price} \times \text{contract\_size}$$
2. Margin required in profit currency:
   $$\text{margin\_amount\_profit} = \text{notional\_profit} \times \text{margin\_initial}$$
3. Margin in broker margin currency:
   $$\text{margin\_amount\_margin} = \text{margin\_amount\_profit} \times R_{\text{profit}\to\text{margin}}$$
4. Margin in account currency:
   $$\text{margin\_per\_lot\_account} = \text{margin\_amount\_margin} \times R_{\text{margin}\to\text{account}}$$

**Verified Across All 4 Combinations**:
1. Profit USD, Margin USD, Account USD: $R_{\text{profit}\to\text{margin}} = 1.0$, $R_{\text{margin}\to\text{account}} = 1.0$.
2. Profit USD, Margin USD, Account EUR: $R_{\text{profit}\to\text{margin}} = 1.0$, $R_{\text{margin}\to\text{account}} = 0.92 \to 10,810 \text{ EUR}$.
3. Profit USD, Margin EUR, Account EUR: $R_{\text{profit}\to\text{margin}} = 0.92$, $R_{\text{margin}\to\text{account}} = 1.0 \to 10,810 \text{ EUR}$.
4. Profit USD, Margin EUR, Account USD: $R_{\text{profit}\to\text{margin}} = 0.92$, $R_{\text{margin}\to\text{account}} = 1.0869565 \to 11,750 \text{ USD}$. Both legs verified independently.

---

## 4. Rejection Taxonomy

The engine enforces 21 typed rejection reasons in [`PositionSizerRejectionReason`](file:///home/abbosov/work/trade/backend/app/quant/risk/position_sizer.py#L32-L54):

| Code | Trigger |
|---|---|
| `INVALID_BARRIER_OUTPUT` | Barrier is None, non-finite price, or missing SHA-256 fingerprint |
| `BARRIER_NOT_ACCEPTED` | Barrier is rejected or regime is `EXTREME`/`UNKNOWN` |
| `INVALID_ACCOUNT_EQUITY` | Account equity $\le 0$, NaN, infinite, or non-numeric |
| `INVALID_ACCOUNT_CURRENCY` | Account currency is empty, missing, or malformed |
| `INVALID_RISK_FRACTION` | Requested risk $\le 0$, NaN, or infinite |
| `RISK_FRACTION_EXCEEDS_LIMIT` | Requested risk exceeds configured ceiling (1.0%) |
| `INVALID_INSTRUMENT_SPECIFICATION` | Spec is None or dimensions are non-positive |
| `INVALID_CONTRACT_SIZE` | Contract size is $\le 0$, NaN, or infinite |
| `INVALID_TICK_VALUE` | Tick value is $\le 0$, NaN, or infinite |
| `INVALID_VOLUME_CONSTRAINTS` | Volume min, max, or step are $\le 0$, or $v_{first} > v_{last}$ |
| `INVALID_VOLUME_LATTICE` | Volume lattice convention is missing, None, or unrecognized |
| `RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME` | Raw volume is below the first legal lattice volume |
| `CURRENCY_CONVERSION_UNAVAILABLE` | Required conversion leg is missing or non-positive |
| `CURRENCY_CONVERSION_STALE` | Conversion rate exceeds staleness threshold (3600s) |
| `CURRENCY_CONVERSION_NON_CAUSAL` | Rate timestamp is in the future relative to decision time |
| `COST_INPUT_INVALID` | Transaction cost override is negative or non-finite |
| `MARGIN_REQUIREMENT_UNAVAILABLE` | Margin initial is $\le 0$, NaN, or non-finite |
| `INSUFFICIENT_AVAILABLE_MARGIN` | Available margin cannot support the first legal lattice volume |
| `MARGIN_ALLOCATION_LIMIT_EXCEEDED` | Margin ceiling cannot support the first legal lattice volume |
| `POST_ROUNDING_RISK_EXCEEDED` | Decrementing volume to cure post-rounding breach breaches $v_{first}$ |
| `INVALID_INPUT_TIMESTAMP` | Decision, barrier, or FX timestamp is naive or invalid |

---

## 5. Verification & Test Suite Results

### 5.1 Unit Tests (`test_phase5_milestone3_position_sizer.py`)
Executed with 65 synthetic unit tests (100% pass rate in 0.18s):
- **`TestRiskBudgetCalculations` (15 tests)**: Linear scaling, ceiling guards, non-positive equity/risk handling.
- **`TestContractSizeAndCurrencyConversions` (15 tests)**: Contract sizes (100, 10, 1 oz), FX conversion direction, stale/future/invalid rate handling.
- **`TestVolumeLatticeRemediation` (6 tests)**: Mandatory ZERO_ORIGIN and MIN_ORIGIN examples, unaligned $v_{min}$/$v_{max}$, missing lattice rejection, impossible lattice rejection, and lattice overrides.
- **`TestMarginCurrencyRemediation` (7 tests)**: All 4 currency combinations, missing conversion legs, inverted pair rejection.
- **`TestTimestampAwarenessAndCausality` (4 tests)**: Naive observed, available, and decision timestamps fail closed with `INVALID_INPUT_TIMESTAMP` without raising `TypeError`. Non-UTC offsets normalized safely.
- **`TestOutputCompletenessAndRejections` (10 tests)**: `configured_maximum_risk_fraction` exposed on accepted and rejected outputs; all 21 enum reasons validated; unaccepted barrier, missing fingerprint, non-positive risk, and extreme regime fail-closed handling.
- **`TestMarginBudgetingAndHeadroom` (4 tests)**: Margin accuracy, insufficient margin, margin allocation ceiling, and margin volume reduction.
- **`TestIndependentRiskAndMarginConstraints` (2 tests)**: Independence of constraints; ample margin never enlarges position.

### 5.2 Full Safe Regression Suite
```
245 passed in 3.10s
```
- Milestone 3 & 3.1 Position Sizer: 65 passed
- Milestone 2 & 2.1 Dynamic Barriers: 71 passed
- Milestone 1 Regime & MTF: 60 passed
- Safe existing unit/integration tests: 49 passed

---

## 6. Permanent Incident & Data Boundary Compliance

- **Classification**: Preserved strictly as:
  $$\text{ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED}$$
- **Zero Access**: Confirmed zero access or reads of `data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, raw 2026 data, or `development_dataset.parquet`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
