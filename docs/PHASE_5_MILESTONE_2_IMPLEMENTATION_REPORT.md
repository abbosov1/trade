# PHASE 5 — MILESTONE 2 & 2.1 IMPLEMENTATION REPORT
## DYNAMIC ATR TRIPLE-BARRIER ADAPTATION & REGIME-CONDITIONED BARRIER PROFILES
### INCLUDING MILESTONE 2.1 UNIT, QUOTE-SIDE & BROKER DISTANCE REMEDIATION

**Implementation Date**: 2026-11-15  
**Git Baseline Pre-Milestone 2**: `8331a485aa63cf57ed15939791e125890ffeaa92`  
**Milestone 2 Commit**: `d63c21eecd8830e91a3c1ed7d961d6e8fc1ff56b`  
**Milestone 2.1 Status**: COMPLETED  
**Permanent Data Incident Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Trading System State**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`  

---

## 1. Executive Summary & Authorization Boundary

Phase 5 Milestone 2 & 2.1 implements and hardens the dynamic triple-barrier calculation engine:
1. **Regime-Conditioned Volatility Profiles**: Profiles for `LOW`, `NORMAL`, and `EXPANDING` volatility regimes adjusting ATR stop multipliers, target R:R ratios, structural pivot buffers, and vertical barrier holding durations.
2. **Structural Swing Pivot Anchoring with Quote-Side Provenance**: Causal point-in-time integration with confirmed swing lows on `QuoteSide.BID` (for BUY) and confirmed swing highs on `QuoteSide.ASK` (for SELL). Rejects `QuoteSide.MID` and quote-side mismatches with `"STRUCTURE_QUOTE_SIDE_MISMATCH"`.
3. **Executable Quote-Side Pricing & Broker Stop Distance Separation**:
   - Strict separation of entry and exit pricing (BUY entry at Ask, exit at Bid; SELL entry at Bid, exit at Ask) eliminating double-counted spreads.
   - Broker placement distances measured strictly from the current market exit quote (Bid for BUY, Ask for SELL) rather than entry reference prices.
   - Both stop-loss and take-profit validated against broker minimum stop distance (`spec.stops_level * spec.point`), failing closed with `"STOP_DISTANCE_BELOW_MINIMUM"` and `"TARGET_DISTANCE_BELOW_MINIMUM"`.
4. **Price-Distance Unit Consistency**: Canonical renaming of all direct price-distance fields suffixed with `_pts` to `_price` (denominated in USD/troy ounce), while maintaining backward-compatible aliases.
5. **Configuration Identity Fingerprint**: Deterministic canonical SHA-256 fingerprint (`config_fingerprint`) across all material configuration parameters exposed on both config and output.
6. **Decimal-Safe Directionally Conservative Tick Rounding**: Directional tick rounding using `decimal.Decimal` (BUY stop rounded down, target rounded up; SELL stop rounded up, target rounded down) with post-rounding R:R recalculation.
7. **Non-Overlapping Transaction Cost Accounting**: Explicit round-turn commission and slippage integration without double-counting bid/ask spread.
8. **Timezone-Safe Vertical Barrier Expiry**: Explicit future timestamp generation based on regime-conditioned holding limits.

### Strict Scope & Data Guardrails Enforced
- **Zero Protected Data Access**: No access, reading, scanning, or hashing of `data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, or `development_dataset.parquet`.
- **Zero Real Data Dependency**: Purely in-memory, deterministic synthetic test fixtures were used for development and verification.
- **Strictly Limited Scope**: Position sizing, volume calculations, margin budgeting, portfolio risk controls, circuit breakers, news blackout enforcement, and pre-trade signal synthesis remain **NOT STARTED** and pending separate authorization.
- **No Profitability Claims**: Barrier profiles represent quantitative modeling hypotheses, not empirically optimized trading edges or guarantees of trading profitability.

---

## 2. Architecture & Modules Implemented

### 2.1 Package Structure
- [`backend/app/quant/signals/dynamic_barriers.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/dynamic_barriers.py): Core dynamic barrier calculation engine, regime profiles, structural pivot data models with quote-side provenance, broker stop distance validation, decimal tick-rounding, canonical SHA-256 fingerprinting, and fail-closed validation.
- [`backend/app/quant/signals/__init__.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/__init__.py): Exported public interfaces for Milestone 2 (`DynamicBarrierCalculator`, `DynamicBarrierConfig`, `DynamicBarrierOutput`, `ExecutableQuote`, `PivotType`, `QuoteSide`, `RegimeBarrierProfile`, `StructuralPivot`).
- [`backend/tests/test_phase5_milestone2_dynamic_barriers.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone2_dynamic_barriers.py): 71 deterministic synthetic unit tests covering profiles, quotes, structural pivots, barrier math, tick rounding, transaction costs, vertical barrier expiration, broker distance validation, quote-side provenance, dimensional separation, unit aliases, configuration fingerprinting, and fail-closed edge cases.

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

### 3.2 Broker Placement Distance vs. Trade Risk (Milestone 2.1 Remediation)
A critical distinction is enforced between **Trade Risk** (financial loss per unit if stopped out) and **Broker Placement Distance** (distance from current market quote checked by broker servers):

#### For BUY (Long):
- **Trade Stop Risk**:
  $$\text{trade\_stop\_risk\_price} = P_{entry} - P_{stop} = \text{quote.ask} - P_{stop}$$
- **Trade Target Reward**:
  $$\text{trade\_target\_reward\_price} = P_{target} - P_{entry} = P_{target} - \text{quote.ask}$$
- **Broker Stop-Loss Placement Distance**:
  $$\text{broker\_sl\_placement\_distance\_price} = \text{quote.bid} - P_{stop}$$
- **Broker Take-Profit Placement Distance**:
  $$\text{broker\_tp\_placement\_distance\_price} = P_{target} - \text{quote.bid}$$

#### For SELL (Short):
- **Trade Stop Risk**:
  $$\text{trade\_stop\_risk\_price} = P_{stop} - P_{entry} = P_{stop} - \text{quote.bid}$$
- **Trade Target Reward**:
  $$\text{trade\_target\_reward\_price} = P_{entry} - P_{target} = \text{quote.bid} - P_{target}$$
- **Broker Stop-Loss Placement Distance**:
  $$\text{broker\_sl\_placement\_distance\_price} = P_{stop} - \text{quote.ask}$$
- **Broker Take-Profit Placement Distance**:
  $$\text{broker\_tp\_placement\_distance\_price} = \text{quote.ask} - P_{target}$$

#### Broker Validation Boundaries:
Both broker placement distances are validated against broker minimum distance:
$$\text{min\_dist} = \text{spec.min\_broker\_stop\_distance\_usd} = \text{round}(\text{spec.stops\_level} \times \text{spec.point}, \text{spec.digits})$$
- If $\text{broker\_sl\_placement\_distance\_price} < \text{min\_dist}$: fails closed with `"STOP_DISTANCE_BELOW_MINIMUM"`.
- If $\text{broker\_tp\_placement\_distance\_price} < \text{min\_dist}$: fails closed with `"TARGET_DISTANCE_BELOW_MINIMUM"`.
- If $\text{trade\_stop\_risk\_price} > \text{config.max\_stop\_distance\_price}$: fails closed with `"STOP_DISTANCE_EXCEEDS_POLICY"`.

### 3.3 Regime-Conditioned Profiles (`RegimeBarrierProfile`)
Initial experimental configuration defaults (`v1.0.0`):

| Volatility State | ATR Stop Multiplier | Target R:R Multiplier | Structural Buffer (`structural_buffer_price`) | Max Holding Duration | Status |
|---|---:|---:|---:|---:|---|
| `LOW` | 1.2 | 1.8 | 0.50 USD/oz | 4 hours | Supported |
| `NORMAL` | 1.5 | 1.7 | 0.75 USD/oz | 2 hours | Supported |
| `EXPANDING` | 2.0 | 1.5 | 1.00 USD/oz | 1 hour | Supported |
| `EXTREME` | N/A | N/A | N/A | N/A | **REJECTED** |
| `UNKNOWN` | N/A | N/A | N/A | N/A | **REJECTED** |

### 3.4 Conservative Stop & Target Formulation
#### For BUY:
1. **ATR Stop Candidate**:
   $$S_{ATR} = P_{entry} - (ATR_{14} \times \text{atr\_stop\_multiplier})$$
2. **Structural Stop Candidate**:
   $$S_{struct} = \text{pivot.price} - \text{structural\_buffer\_price}$$
3. **Conservative Selection**:
   $$S_{raw} = \min(S_{ATR}, S_{struct})$$
   Respects both ATR noise breathing room and structural swing support protection.
4. **Target Calculation**:
   $$T_{raw} = P_{entry} + (P_{entry} - S_{raw}) \times \text{target\_rr\_multiplier}$$

#### For SELL:
1. **ATR Stop Candidate**:
   $$S_{ATR} = P_{entry} + (ATR_{14} \times \text{atr\_stop\_multiplier})$$
2. **Structural Stop Candidate**:
   $$S_{struct} = \text{pivot.price} + \text{structural\_buffer\_price}$$
3. **Conservative Selection**:
   $$S_{raw} = \max(S_{ATR}, S_{struct})$$
   Respects both ATR noise breathing room and structural swing resistance protection.
4. **Target Calculation**:
   $$T_{raw} = P_{entry} - (S_{raw} - P_{entry}) \times \text{target\_rr\_multiplier}$$

---

## 4. Structural Pivot Causal & Quote-Side Validation

A structural pivot [`StructuralPivot`](file:///home/abbosov/work/trade/backend/app/quant/signals/dynamic_barriers.py#L42-L55) is admitted only when satisfying the following causal point-in-time constraints:
1. **Directional Match & Quote-Side Provenance (Milestone 2.1 Remediation)**:
   - BUY requires `PivotType.SWING_LOW` AND `QuoteSide.BID`. Mismatched type yields `"STRUCTURE_DIRECTION_MISMATCH"`; mismatched side yields `"STRUCTURE_QUOTE_SIDE_MISMATCH"`.
   - SELL requires `PivotType.SWING_HIGH` AND `QuoteSide.ASK`. Mismatched type yields `"STRUCTURE_DIRECTION_MISMATCH"`; mismatched side yields `"STRUCTURE_QUOTE_SIDE_MISMATCH"`.
   - `QuoteSide.MID` is explicitly rejected with `"STRUCTURE_QUOTE_SIDE_MISMATCH"`.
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
1. Recalculate trade risk and reward: $\text{trade\_stop\_risk\_price}$, $\text{trade\_target\_reward\_price}$.
2. Recalculate broker placement distances: $\text{broker\_sl\_placement\_distance\_price}$, $\text{broker\_tp\_placement\_distance\_price}$.
3. Validate broker placement distances $\ge \text{spec.min\_broker\_stop\_distance\_usd}$.
4. Validate trade stop risk $\le \text{config.max\_stop\_distance\_price}$.
5. Recalculate gross reward-to-risk: $\text{gross\_rr} = \text{trade\_target\_reward\_price} / \text{trade\_stop\_risk\_price}$.

---

## 6. Non-Overlapping Transaction Cost Accounting

Friction is derived from [`ExecutionCostModel`](file:///home/abbosov/work/trade/backend/app/quant/models/cost_model.py):
- **Units**: All costs represent USD per troy ounce round-turn.
- **Non-Overlapping Spread**: Spread is already accounted for in executable Ask/Bid pricing; it is not subtracted a second time.
- **Round-Turn Friction**:
  $$\text{friction} = \text{commission\_per\_ounce\_usd} + \text{slippage\_per\_ounce\_usd}$$
- **Cost-Adjusted Reward-to-Risk**:
  $$\text{net\_reward} = \text{trade\_target\_reward\_price} - \text{friction}$$
  $$\text{net\_risk} = \text{trade\_stop\_risk\_price} + \text{friction}$$
  $$\text{net\_rr} = \frac{\text{net\_reward}}{\text{net\_risk}}$$
  If $\text{net\_reward} \le 0$ or $\text{net\_risk} \le 0$, the calculation fails closed with `"NONPOSITIVE_NET_REWARD"`.

---

## 7. Vertical Barrier Expiration & Configuration Fingerprint

### 7.1 Vertical Barrier Expiration
The vertical barrier timestamp is generated causally as:
$$\text{vertical\_barrier\_at} = \text{decision\_at} + \text{profile.max\_holding\_duration}$$
- Requires timezone-aware UTC datetime.
- Requires positive holding duration ($\text{max\_holding\_duration} > 0$).
- Output serves as a causal expiry instruction for downstream execution/simulation layers.

### 7.2 Configuration Identity Fingerprint (`config_fingerprint`)
Deterministic canonical SHA-256 fingerprint computed over canonical JSON serialization of all material configuration parameters (`version`, `allow_atr_only_fallback`, `max_pivot_age_seconds`, `max_quote_staleness_seconds`, `max_stop_distance_price`, sorted `profiles` dictionary). Yields a 16-character hexadecimal digest attached to both config and output.

---

## 8. Verification & Test Execution Results

Execution was conducted under strict bytecode and cache prohibition:

### A. Milestone 2 & 2.1 Unit Tests
```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv/bin/pytest -p no:cacheprovider backend/tests/test_phase5_milestone2_dynamic_barriers.py -v
```
**Actual Result**: **71 passed in 0.19s** (100% pass rate).
- `TestProfileBehavior`: 6 tests passing (LOW, NORMAL, EXPANDING, EXTREME rejection, UNKNOWN rejection, parameter overrides/versioning).
- `TestQuoteValidation`: 17 tests passing (valid Bid/Ask, crossed quote, negative/zero prices, zero spread, NaN/Inf, stale quotes, future quotes, naive timestamps).
- `TestStructuralPivotValidation`: 10 tests passing (confirmed swing low/high, unconfirmed, confirmation after decision, availability after decision, future timestamps, stale pivots, wrong direction, missing pivot, ATR-only fallback).
- `TestBarrierMathematicsAndRounding`: 9 tests passing (long/short placement, directional tick rounding, minimum broker stop distance, excessive stop distance, ATR vs structural dominance, invalid pivot price).
- `TestTransactionCosts`: 4 tests passing (zero cost, cost model integration without double-counting spread, negative costs, nonpositive net reward).
- `TestVerticalBarrierAndTimezoneSafety`: 3 tests passing (correct future timestamp, naive decision timestamp rejection, non-positive duration rejection).
- `TestFailClosedAudits`: 5 tests passing (non-tradeable regime, directional conflict, abnormal spread, multiple simultaneous flaws, invalid instrument spec).
- `TestMilestone21BrokerDistanceValidation`: 4 tests passing (critical quote-side reference test for BUY and SELL, broker TP distance validation).
- `TestMilestone21StructuralPivotQuoteSide`: 6 tests passing (BUY BID accepted, BUY ASK rejected, BUY MID rejected, SELL ASK accepted, SELL BID rejected, SELL MID rejected).
- `TestMilestone21DimensionalSeparation`: 1 test passing (point != tick_size dimensional separation).
- `TestMilestone21UnitNamingAndAliases`: 3 tests passing (profile, config, and output unit naming and backward-compatible aliases).
- `TestMilestone21ConfigurationFingerprint`: 3 tests passing (identical fingerprints, material change detection, output fingerprint exposure).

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
**Actual Result**: **180 passed in 3.43s**, 0 failures, 0 errors.

---

## 9. Remaining Limitations & Next Steps

1. **Experimental Barrier Parameters**: Multipliers and buffers represent quantitative research defaults, not empirical optima or validated trading edges.
2. **Milestones 3–6 Not Started**: Position sizing, margin budgeting, portfolio risk controls, daily loss circuit breakers, news blackout enforcement, and pre-trade signal synthesis remain pending authorization.
3. **Trading Prohibition**: System remains in paper mode (`TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`).
4. **Permanent Holdout Incident Classification**: Preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
