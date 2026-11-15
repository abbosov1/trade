# PHASE 5 — MILESTONE 2 IMPLEMENTATION REPORT
## DYNAMIC ATR TRIPLE-BARRIER ADAPTATION & REGIME-CONDITIONED BARRIER PROFILES

**Implementation Date**: 2026-11-15  
**Git Baseline**: `8331a485aa63cf57ed15939791e125890ffeaa92`  
**Milestone Status**: COMPLETED  
**Permanent Data Incident Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Trading System State**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`  

---

## 1. Executive Summary & Authorization Boundary

Phase 5 Milestone 2 implements the dynamic triple-barrier calculation engine:
1. **Regime-Conditioned Volatility Profiles**: Profiles for `LOW`, `NORMAL`, and `EXPANDING` volatility regimes adjusting ATR stop multipliers, target R:R ratios, structural pivot buffers, and vertical barrier holding durations.
2. **Structural Swing Pivot Anchoring**: Causal point-in-time integration with confirmed swing lows (for BUY) and confirmed swing highs (for SELL).
3. **Executable Quote-Side Pricing**: Strict separation of entry and exit pricing (BUY entry at Ask, exit at Bid; SELL entry at Bid, exit at Ask) eliminating double-counted spreads.
4. **Decimal-Safe Directionally Conservative Tick Rounding**: Directional tick rounding using `decimal.Decimal` (BUY stop rounded down, target rounded up; SELL stop rounded up, target rounded down) with post-rounding R:R recalculation.
5. **Non-Overlapping Transaction Cost Accounting**: Explicit round-turn commission and slippage integration without double-counting bid/ask spread.
6. **Timezone-Safe Vertical Barrier Expiry**: Explicit future timestamp generation based on regime-conditioned holding limits.

### Strict Scope & Data Guardrails Enforced
- **Zero Protected Data Access**: No access, reading, scanning, or hashing of `data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, or `development_dataset.parquet`.
- **Zero Real Data Dependency**: Purely in-memory, deterministic synthetic test fixtures were used for development and verification.
- **Strictly Limited Scope**: Position sizing, volume calculations, margin budgeting, portfolio risk controls, circuit breakers, news blackout enforcement, and pre-trade signal synthesis remain **NOT STARTED** and pending separate authorization.
- **No Profitability Claims**: Barrier profiles represent quantitative modeling hypotheses, not empirically optimized trading edges or guarantees of trading profitability.

---

## 2. Architecture & Modules Implemented

### 2.1 Package Structure
- [`backend/app/quant/signals/dynamic_barriers.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/dynamic_barriers.py): Core dynamic barrier calculation engine, regime profiles, structural pivot data models, decimal tick-rounding, and fail-closed validation.
- [`backend/app/quant/signals/__init__.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/__init__.py): Exported public interfaces for Milestone 2 (`DynamicBarrierCalculator`, `DynamicBarrierConfig`, `DynamicBarrierOutput`, `ExecutableQuote`, `PivotType`, `RegimeBarrierProfile`, `StructuralPivot`).
- [`backend/tests/test_phase5_milestone2_dynamic_barriers.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone2_dynamic_barriers.py): 54 deterministic synthetic unit tests covering profiles, quotes, structural pivots, barrier math, tick rounding, transaction costs, vertical barrier expiration, and fail-closed edge cases.

---

## 3. Dynamic Barrier Calculation Mathematics

### 3.1 Executable Quote-Side Conventions
All calculations use executable-side market prices rather than midpoint quotes:
- **BUY (Long)**:
  - Entry Reference: Executable Ask price ($P_{entry} = \text{Ask}$).
  - Stop-Loss Trigger: Executable Bid exit side ($P_{stop} \le \text{Bid}$).
  - Take-Profit Trigger: Executable Bid exit side ($P_{target} \ge \text{Bid}$).
- **SELL (Short)**:
  - Entry Reference: Executable Bid price ($P_{entry} = \text{Bid}$).
  - Stop-Loss Trigger: Executable Ask exit side ($P_{stop} \ge \text{Ask}$).
  - Take-Profit Trigger: Executable Ask exit side ($P_{target} \le \text{Ask}$).

The bid/ask spread is embedded directly in the execution price difference between entry and exit sides, preventing double-counting.

### 3.2 Regime-Conditioned Profiles (`RegimeBarrierProfile`)
Initial experimental configuration defaults (`v1.0.0`):

| Volatility State | ATR Stop Multiplier | Target R:R Multiplier | Structural Buffer | Max Holding Duration | Status |
|---|---:|---:|---:|---:|---|
| `LOW` | 1.2 | 1.8 | 0.50 USD/oz | 4 hours | Supported |
| `NORMAL` | 1.5 | 1.7 | 0.75 USD/oz | 2 hours | Supported |
| `EXPANDING` | 2.0 | 1.5 | 1.00 USD/oz | 1 hour | Supported |
| `EXTREME` | N/A | N/A | N/A | N/A | **REJECTED** |
| `UNKNOWN` | N/A | N/A | N/A | N/A | **REJECTED** |

### 3.3 Conservative Stop & Target Formulation
#### For BUY:
1. **ATR Stop Candidate**:
   $$S_{ATR} = P_{entry} - (ATR_{14} \times \text{atr\_stop\_multiplier})$$
2. **Structural Stop Candidate**:
   $$S_{struct} = \text{pivot.price} - \text{structural\_buffer\_pts}$$
3. **Conservative Selection**:
   $$S_{raw} = \min(S_{ATR}, S_{struct})$$
   Respects both ATR noise breathing room and structural swing support protection.
4. **Target Calculation**:
   $$T_{raw} = P_{entry} + (P_{entry} - S_{raw}) \times \text{target\_rr\_multiplier}$$

#### For SELL:
1. **ATR Stop Candidate**:
   $$S_{ATR} = P_{entry} + (ATR_{14} \times \text{atr\_stop\_multiplier})$$
2. **Structural Stop Candidate**:
   $$S_{struct} = \text{pivot.price} + \text{structural\_buffer\_pts}$$
3. **Conservative Selection**:
   $$S_{raw} = \max(S_{ATR}, S_{struct})$$
   Respects both ATR noise breathing room and structural swing resistance protection.
4. **Target Calculation**:
   $$T_{raw} = P_{entry} - (S_{raw} - P_{entry}) \times \text{target\_rr\_multiplier}$$

---

## 4. Structural Pivot Causal Validation

A structural pivot [`StructuralPivot`](file:///home/abbosov/work/trade/backend/app/quant/signals/dynamic_barriers.py#L35-L48) is admitted only when satisfying the following causal point-in-time constraints:
1. **Directional Match**:
   - BUY requires `PivotType.SWING_LOW`.
   - SELL requires `PivotType.SWING_HIGH`.
   Mismatch fails closed with `"STRUCTURE_DIRECTION_MISMATCH"`.
2. **Temporal Causality**:
   $$\text{pivot\_at} \le \text{confirmed\_at} \le \text{available\_at} \le \text{decision\_at}$$
   Unconfirmed pivots (`is_confirmed=False`) fail closed with `"STRUCTURE_NOT_CONFIRMED"`. Future or unclosed availability timestamps fail closed with `"NON_CAUSAL_PIVOT"`.
3. **Freshness**:
   $$(\text{decision\_at} - \text{confirmed\_at}).\text{total\_seconds}() \le \text{max\_pivot\_age\_seconds} \ (86,400\text{s / 24h})$$
   Stale pivots fail closed with `"STRUCTURE_STALE"`.
4. **Configurable Fallback Policy**:
   Default configuration requires confirmed structural pivots (`allow_atr_only_fallback=False`). If missing, fails closed with `"STRUCTURE_UNAVAILABLE"`. An explicit ATR-only fallback is enabled only when explicitly configured.

---

## 5. Decimal-Safe Directionally Conservative Tick Rounding

All rounding operations use `decimal.Decimal` to avoid binary floating-point representation artifacts:
- **BUY Stop**: Rounded DOWN (`ROUND_FLOOR`) to the nearest tick to guarantee conservative placement below both ATR and structural barriers.
- **BUY Target**: Rounded UP (`ROUND_CEILING`) to the nearest tick to conservatively require full reward completion.
- **SELL Stop**: Rounded UP (`ROUND_CEILING`) to the nearest tick to guarantee conservative placement above both ATR and structural barriers.
- **SELL Target**: Rounded DOWN (`ROUND_FLOOR`) to the nearest tick to conservatively require full reward completion.

### Post-Rounding Recalculation & Invariant Verification:
1. Recalculate $\text{stop\_distance} = |P_{entry} - P_{stop\_rounded}|$.
2. Recalculate $\text{target\_distance} = |P_{target\_rounded} - P_{entry}|$.
3. Validate $\text{stop\_distance} \ge \text{spec.min\_broker\_stop\_distance\_usd}$ (reject with `"STOP_DISTANCE_BELOW_MINIMUM"` if violated).
4. Validate $\text{stop\_distance} \le \text{max\_stop\_distance\_pts}$ (reject with `"STOP_DISTANCE_EXCEEDS_POLICY"` if violated).
5. Recalculate gross reward-to-risk: $\text{gross\_rr} = \text{target\_distance} / \text{stop\_distance}$.

---

## 6. Non-Overlapping Transaction Cost Accounting

Friction is derived from [`ExecutionCostModel`](file:///home/abbosov/work/trade/backend/app/quant/models/cost_model.py):
- **Units**: All costs represent USD per troy ounce round-turn.
- **Non-Overlapping Spread**: Spread is already accounted for in executable Ask/Bid pricing; it is not subtracted a second time.
- **Round-Turn Friction**:
  $$\text{friction} = \text{commission\_per\_ounce\_usd} + \text{slippage\_per\_ounce\_usd}$$
- **Cost-Adjusted Reward-to-Risk**:
  $$\text{net\_reward} = \text{target\_distance} - \text{friction}$$
  $$\text{net\_risk} = \text{stop\_distance} + \text{friction}$$
  $$\text{net\_rr} = \frac{\text{net\_reward}}{\text{net\_risk}}$$
  If $\text{net\_reward} \le 0$ or $\text{net\_risk} \le 0$, the calculation fails closed with `"NONPOSITIVE_NET_REWARD"`.

---

## 7. Vertical Barrier Expiration

The vertical barrier timestamp is generated causally as:
$$\text{vertical\_barrier\_at} = \text{decision\_at} + \text{profile.max\_holding\_duration}$$
- Requires timezone-aware UTC datetime.
- Requires positive holding duration ($\text{max\_holding\_duration} > 0$).
- Output serves as a causal expiry instruction for downstream execution/simulation layers.

---

## 8. Verification & Test Execution Results

Execution was conducted under strict bytecode and cache prohibition:

### A. Milestone 2 Unit Tests
```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv/bin/pytest -p no:cacheprovider backend/tests/test_phase5_milestone2_dynamic_barriers.py -v
```
**Actual Result**: **54 passed in 0.18s** (100% pass rate).
- `TestProfileBehavior`: 6 tests passing (LOW, NORMAL, EXPANDING, EXTREME rejection, UNKNOWN rejection, parameter overrides/versioning).
- `TestQuoteValidation`: 17 tests passing (valid Bid/Ask, crossed quote, negative/zero prices, zero spread, NaN/Inf, stale quotes, future quotes, naive timestamps).
- `TestStructuralPivotValidation`: 10 tests passing (confirmed swing low/high, unconfirmed, confirmation after decision, availability after decision, future timestamps, stale pivots, wrong direction, missing pivot, ATR-only fallback).
- `TestBarrierMathematicsAndRounding`: 9 tests passing (long/short placement, directional tick rounding, minimum broker stop distance, excessive stop distance, ATR vs structural dominance, invalid pivot price).
- `TestTransactionCosts`: 4 tests passing (zero cost, cost model integration without double-counting spread, negative costs, nonpositive net reward).
- `TestVerticalBarrierAndTimezoneSafety`: 3 tests passing (correct future timestamp, naive decision timestamp rejection, non-positive duration rejection).
- `TestFailClosedAudits`: 5 tests passing (non-tradeable regime, directional conflict, abnormal spread, multiple simultaneous flaws, invalid instrument spec).

### B. Full Safe Regression Test Suite
```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv/bin/pytest -p no:cacheprovider \
  backend/tests/test_phase5_milestone2_dynamic_barriers.py \
  backend/tests/test_phase5_milestone1_regime_and_mtf.py \
  backend/tests/test_features.py \
  backend/tests/test_alignment.py \
  backend/tests/test_labeling.py \
  backend/tests/test_config.py \
  backend/tests/test_security.py \
  backend/tests/test_health.py \
  backend/tests/test_phase4_step5_backtester.py \
  backend/tests/test_db_models.py \
  backend/tests/test_auth_api.py \
  backend/tests/test_risk_and_market_api.py \
  backend/tests/test_mt5_adapter.py -q
```
**Actual Result**: **163 passed in 3.21s**, 0 failures, 0 errors.

---

## 9. Remaining Limitations & Next Steps

1. **Experimental Barrier Parameters**: Multipliers and buffers represent quantitative research defaults, not empirical optima or validated trading edges.
2. **Milestones 3–6 Not Started**: Position sizing, margin budgeting, portfolio risk controls, daily loss circuit breakers, news blackout enforcement, and pre-trade signal synthesis have not yet been implemented.
3. **Trading Prohibition**: System remains in paper mode (`TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`).
4. **Permanent Holdout Incident Classification**: Preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
