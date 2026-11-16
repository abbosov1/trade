# PHASE 5 — MILESTONE 6 IMPLEMENTATION REPORT
## Pre-Trade Decision Synthesizer: ML Probability + Market Regime + MTF + Expected Value + Risk Integration

**Author**: Antigravity Quantitative Engineering & Risk Team  
**Date**: 2026-11-16  
**Repository Branch**: `main`  
**Starting Commit Baseline**: `0a3920ebf4483c20e8047dece4875cedbda56267`  
**Execution Context**: Phase 5 Milestone 6 Implementation, Full Phase 5 Verification & Closeout  
**Safety Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Operating Constraints**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper` (local simulation only; zero broker order execution; zero MT5 `order_send`; zero Alpaca execution)

---

## 1. Executive Summary

Phase 5 Milestone 6 (*Pre-Trade Decision Synthesizer*) has been implemented, validated, and integrated into an authoritative, deterministic pre-trade evaluation pipeline. This completes the entire scope of **Phase 5 (Intelligent Signal & Risk Management Engine)**.

The pre-trade decision synthesizer (`backend/app/quant/synthesis/`) coordinates all quantitative signals, risk thresholds, volatility regimes, dynamic barriers, position sizes, circuit breakers, and macroeconomic news restrictions developed across Milestones 1 through 5. Every trade evaluation runs through a 14-step deterministic, non-bypassable pipeline that produces an immutable `TradeDecisionCandidate` equipped with exhaustive audit provenance and a SHA-256 decision fingerprint.

Crucially, this implementation strictly respects model-label semantics: it recognizes that 3-class classification probabilities ($P_{\text{BUY}}$, $P_{\text{SELL}}$, $P_{\text{WAIT}}$) derived from Phase 3 triple-barrier labeling do **not** represent dynamic barrier hit probabilities ($P(\text{TP} \mid \text{BUY})$). In the absence of an empirically justified payoff distribution, the engine fails closed with `WAIT` and `EV_ESTIMATION_UNAVAILABLE`. Furthermore, direction-specific Expected Value ($EV$) accounts for executable Ask/Bid pricing already embedded in dynamic barriers, completely eliminating cost double counting.

All 18 Milestone 6 synthetic tests, 284 Phase 5 test suite items, and 325 safe regression tests pass with zero failures. Zero live trading, zero broker connectivity, and zero access to protected historical parquet partitions (`data/parquet/XAUUSD/XAUUSD_M1.parquet`, `development_dataset.parquet`, holdout data) occurred.

---

## 2. Synthesis Subsystem Architecture (`backend/app/quant/synthesis/`)

The synthesizer package is partitioned into clean, decoupled, deterministic modules:

```
backend/app/quant/synthesis/
├── __init__.py                # Package exports
├── models.py                  # Domain models, enums, policy configuration, decision candidate
├── prediction_validator.py    # Strict causal validation of ML prediction payloads
├── ev_engine.py               # Direction-specific expected value calculation & cost treatment
└── synthesizer.py             # 14-step pre-trade evaluation pipeline & atomic reservation integration
```

### 2.1 Core Contracts & Data Structures (`models.py`)

- **`DecisionStatus`**: `APPROVED`, `WAIT`, `REJECTED`.
- **`TradeDirection`**: `BUY`, `SELL`, `WAIT`.
- **`RejectionReasonCode`**: Exhaustive enum covering 20+ typed failure conditions (e.g., `PREDICTION_INVALID`, `EV_ESTIMATION_UNAVAILABLE`, `REGIME_INCOMPATIBLE`, `MTF_CONFLICT`, `BARRIER_INVALID`, `NEWS_BLACKOUT_ACTIVE`, `SPREAD_SURGE_ACTIVE`, `PLATFORM_HALTED`, `CIRCUIT_BREAKER_ACTIVE`, `INSUFFICIENT_HEADROOM`, `MARGIN_LIMIT_EXCEEDED`).
- **`ModelPredictionPayload`**: Validated container for model probabilities (`p_buy`, `p_sell`, `p_wait`), prediction timestamp, model version, calibration version, feature version, dataset row ID, and symbol.
- **`PayoffDistribution`**: Empirically justified conditional terminal distribution ($P(\text{TP})$, $P(\text{SL})$, $P(\text{EXPIRY})$) with strict provenance and `is_justified` flag.
- **`ExpectedValueResult`**: Detailed breakdown of gross EV, unembedded costs, net EV, and direction.
- **`SynthesisPolicyConfig`**: Immutable configuration specifying minimum net EV hurdle, directional probability hurdles, probability margin thresholds, staleness limits, commission rates ($0.04/oz = $4.00/lot), permitted regimes, and fail-closed production flag (`is_production_approved`).
- **`TradeDecisionCandidate`**: Authoritative immutable output contract containing status, direction, rejection reasons, full component audit dictionaries, instrument fingerprint, configuration fingerprint, reproducible SHA-256 decision fingerprint, and optional reservation/order references.

---

## 3. Critical Model-Label Semantics & Directional Edge

### 3.1 The Label Semantics Disconnect ($P_{\text{BUY}} \ne P(\text{TP})$)

In the Phase 3 quantitative labeling specification:
- Label `1` (`BUY`) was defined as:
  $$\text{long\_net\_pnl} > 0 \quad \land \quad \text{short\_net\_pnl} \le 0$$
  under a fixed reference training barrier (2.2 ATR Take-Profit, 1.2 ATR Stop-Loss, 60-bar vertical horizon) evaluated on historical development data.
- Label `2` (`SELL`) was defined as:
  $$\text{short\_net\_pnl} > 0 \quad \land \quad \text{long\_net\_pnl} \le 0$$
- Label `0` (`WAIT`) was defined as neither or both showing net positive PnL under the reference barrier.

Therefore:
1. $P(\text{label} = 1)$ is the probability that a bar satisfies the exclusive long edge condition under the **reference fixed barrier**.
2. It is **NOT** the probability that a trade will hit an arbitrary runtime dynamic barrier target $P(\text{TP} \mid \text{BUY})$.
3. Equating $P(\text{label} = 1) \equiv P(\text{TP})$ and $(1 - P) \equiv P(\text{SL})$ is mathematically invalid, conflates classification confidence with physical terminal barrier probabilities, and creates deceptive EV calculations.

### 3.2 Enforced Synthesis Policy

To maintain quantitative integrity:
1. **Primary Model Direction**: Direction requires $P(d) \ge \text{min\_directional\_probability}$ (default 0.45) AND $P(d) - P(\text{opposite}) \ge \text{min\_probability\_margin}$ (default 0.05). If not met, direction is `WAIT`.
2. **Conditional Payoff Requirement**: Runtime Expected Value requires an explicit `PayoffDistribution` calibrated to runtime dynamic barrier conditions.
3. **Fail-Closed Default**: If `payoff_distribution` is `None` or `not payoff_distribution.is_justified`, `ExpectedValueEngine` strictly fails closed, setting $EV = 0.0$ and rejecting with:
   `"EV_ESTIMATION_UNAVAILABLE: Unjustified runtime barrier payoff distribution. Raw classification probabilities cannot be substituted for P(TP) without calibration."`
4. The candidate status is assigned `WAIT` (or `REJECTED`), completely preventing unverified signals from reaching execution.

---

## 4. Direction-Specific Expected Value & Cost Treatment

### 4.1 Cost Double-Counting Prevention

Milestone 2 dynamic barriers compute barrier target prices using executable Bid/Ask quotes:
- **BUY Order**:
  - Entry Reference: executable `Ask`
  - Take-Profit Price: executable `Bid` at target ($P_{\text{TP}} = \text{Ask} + \Delta_{\text{TP}}$)
  - Stop-Loss Price: executable `Bid` at stop ($P_{\text{SL}} = \text{Ask} - \Delta_{\text{SL}}$)
  - Gross Reward per oz: $G_{\text{TP}} = P_{\text{TP}} - \text{Ask}$
  - Gross Loss per oz: $G_{\text{SL}} = P_{\text{SL}} - \text{Ask}$ (negative)
- **SELL Order**:
  - Entry Reference: executable `Bid`
  - Take-Profit Price: executable `Ask` at target ($P_{\text{TP}} = \text{Bid} - \Delta_{\text{TP}}$)
  - Stop-Loss Price: executable `Ask` at stop ($P_{\text{SL}} = \text{Bid} + \Delta_{\text{SL}}$)
  - Gross Reward per oz: $G_{\text{TP}} = \text{Bid} - P_{\text{TP}}$
  - Gross Loss per oz: $G_{\text{SL}} = \text{Bid} - P_{\text{SL}}$ (negative)

Because barrier prices are already computed relative to executable entry and exit sides, the **market spread is already embedded in the gross barrier payoffs**.

Subtracting spread a second time in the EV calculation would artificially penalize viable strategies. Therefore, the unembedded transaction cost $C_{\text{unembedded}}$ strictly contains only:
1. Broker commission per ounce (e.g., \$0.04/oz = \$4.00 per standard 100oz lot).
2. Unembedded adverse execution slippage (if any modeled beyond executable quotes).

### 4.2 Net Expected Value Formulation

For direction $d \in \{\text{BUY}, \text{SELL}\}$:

$$EV_{\text{net}}(d) = P(\text{TP} \mid d) \cdot G_{\text{TP}}(d) + P(\text{SL} \mid d) \cdot G_{\text{SL}}(d) + P(\text{EXP} \mid d) \cdot \Delta_{\text{drift}} - C_{\text{unembedded}}(d)$$

Where:
- $G_{\text{TP}}(d) > 0$ is the gross reward per ounce upon hitting Take-Profit.
- $G_{\text{SL}}(d) < 0$ is the gross loss per ounce upon hitting Stop-Loss.
- $\Delta_{\text{drift}}$ is the expected price drift upon vertical time expiry (default \$0.00/oz).
- $C_{\text{unembedded}} = \text{commission\_per\_oz} + \text{unembedded\_slippage\_per\_oz}$.

If $EV_{\text{net}} < \text{min\_net\_ev\_usd\_per\_oz}$, the candidate is rejected with `NEGATIVE_EXPECTED_VALUE`.

---

## 5. 14-Step Deterministic Pre-Trade Evaluation Pipeline

`PreTradeDecisionSynthesizer.evaluate_candidate_pure` evaluates every potential candidate sequentially through 14 deterministic gates:

| Step | Gate Name | Validation Check | Failure Code |
|---|---|---|---|
| 1 | Production Policy Gate | `synthesis_policy.is_production_approved` | `SYNTHESIS_POLICY_UNAPPROVED` |
| 2 | Model Prediction Validation | Probabilities finite, $\sum P \approx 1$, non-stale ($\le 600$s), causal ($t_{\text{pred}} \le t_{\text{dec}}$), provenance match | `PREDICTION_INVALID`, `PREDICTION_STALE`, `PROVENANCE_MISMATCH` |
| 3 | Directional Threshold Gate | $P(d) \ge P_{\text{min}}$ and $P(d) - P(\text{opp}) \ge \Delta_{\text{min}}$ | None (status set to `WAIT`) |
| 4 | Market Regime Compatibility | Regime valid, tradeable, volatility in permitted set (`LOW`, `NORMAL`, `EXPANDING`), quality sufficient | `REGIME_INCOMPATIBLE`, `MARKET_QUALITY_INSUFFICIENT` |
| 5 | MTF Alignment Confirmation | Multi-timeframe confirmation valid, confirms direction, no higher-timeframe conflict | `MTF_CONFLICT` |
| 6 | Macroeconomic News Blackout | Not in active blackout window, no imminent release freeze, calendar feed fresh | `NEWS_BLACKOUT_ACTIVE`, `NEWS_IMMINENT_FREEZE`, `NEWS_CALENDAR_UNAVAILABLE` |
| 7 | Spread-Surge Protection | Current spread within baseline expansion ratio ($< 2.0\times$ rolling median) | `SPREAD_SURGE_ACTIVE` |
| 8 | Dynamic Barrier Integrity | Barrier accepted, matches direction, non-stale ($\le 300$s), non-inverted, $R:R \ge \text{threshold}$ | `BARRIER_INVALID`, `BARRIER_STALE`, `BARRIER_INVERTED` |
| 9 | Position Sizing Validation | Sizing accepted, volume $> 0$, volume $\le$ max allowed, risk within limit | `POSITION_SIZING_REJECTED` |
| 10 | Expected Value (EV) Engine | Justified payoff distribution available, $EV_{\text{net}} \ge EV_{\text{min}}$ | `EV_ESTIMATION_UNAVAILABLE`, `NEGATIVE_EXPECTED_VALUE` |
| 11 | Platform Circuit Breakers | Platform not halted, drawdown tier valid, consecutive loss streak within limit | `PLATFORM_HALTED`, `CONSECUTIVE_LOSS_LIMIT` |
| 12 | Portfolio Heat Budget | Projected total heat $\le$ max allowed portfolio heat fraction | `CIRCUIT_BREAKER_ACTIVE: Portfolio heat limit exceeded` |
| 13 | Margin Headroom Budget | Required margin $\le$ available margin headroom | `MARGIN_LIMIT_EXCEEDED` |
| 14 | Fingerprint & Provenance Assembly | Compute deterministic SHA-256 fingerprint; set `APPROVED` if zero rejections | `APPROVED` / `REJECTED` / `WAIT` |

---

## 6. Atomic Reservation Lifecycle Integration

In `PreTradeDecisionSynthesizer.synthesize_and_reserve`:
1. The candidate is evaluated through the pure 14-step synthesizer.
2. If the candidate is `REJECTED` or `WAIT`:
   - **Zero financial reservation is created**.
   - No database lock or state modification occurs.
   - The returned `TradeDecisionCandidate` contains `reservation_reference = None` and `order_reference = None`.
3. If the candidate is `APPROVED`:
   - Within an asynchronous database transaction, `OrderLifecycleService.create_order_with_reservation` is invoked.
   - Committed risk headroom and margin are atomically reserved against `account_id` and `portfolio_id`.
   - The candidate is updated with the persistent `order_id` and `reservation_id`.
   - An immutable audit trail records the transition.

---

## 7. Deterministic Decision Fingerprint & Audit Trail

To ensure absolute auditability and counterfactual reproducibility:
- Every candidate generates a 16-character SHA-256 `decision_fingerprint` calculated from a canonical, key-sorted JSON serialization of:
  - `symbol`
  - `status`
  - `direction`
  - `probabilities`
  - `regime`
  - `barrier`
  - `sizing`
  - `spec_fingerprint`
  - `synthesis_policy_fingerprint`
- Identical candidate inputs produce identical fingerprints; any variation in input prices, probabilities, or configuration yields an altered fingerprint.

---

## 8. Synthetic Verification & Full Regression Results

### 8.1 Milestone 6 Unit Test Suite (`backend/tests/test_phase5_milestone6_synthesizer.py`)

18 synthetic tests verify the synthesizer under all operational conditions:
- `test_prediction_validator_accepts_valid_payload`: PASS
- `test_prediction_validator_rejects_invalid_probability_sums`: PASS
- `test_prediction_validator_rejects_nan_and_infinite_probabilities`: PASS
- `test_prediction_validator_rejects_stale_and_future_predictions`: PASS
- `test_prediction_validator_rejects_provenance_mismatches`: PASS
- `test_ev_engine_fails_closed_when_payoff_evidence_unjustified`: PASS
- `test_ev_engine_positive_and_negative_ev_cases`: PASS
- `test_ev_engine_direction_specific_sell_payoff`: PASS
- `test_synthesizer_approves_candidate_when_all_gates_pass`: PASS
- `test_synthesizer_returns_wait_when_payoff_unjustified`: PASS
- `test_synthesizer_rejects_on_regime_and_quality_incompatibility`: PASS
- `test_synthesizer_rejects_on_mtf_conflict`: PASS
- `test_synthesizer_rejects_inverted_barriers`: PASS
- `test_synthesizer_rejects_on_active_news_blackout_and_spread_surge`: PASS
- `test_synthesizer_rejects_on_platform_halt_and_heat_limits`: PASS
- `test_synthesize_and_reserve_creates_atomic_reservation_on_approval`: PASS
- `test_synthesize_and_reserve_allocates_zero_reservation_on_rejection`: PASS
- `test_decision_reproducibility_and_fingerprinting`: PASS

### 8.2 Complete Phase 5 Test Suite

All 284 Phase 5 tests pass:
```
======================== 284 passed, 1 warning in 3.84s ========================
```
- Milestone 1 (3D Regime & MTF Confirmation): 60 tests PASS
- Milestone 2 & 2.1 (Dynamic ATR Barriers): 71 tests PASS
- Milestone 3 & 3.1 (Position Sizing & Margin): 65 tests PASS
- Milestone 4 (Risk Circuit Breakers & Immutability): 51 tests PASS
- Milestone 5 (News Blackout & Spread Surge): 19 tests PASS
- Milestone 6 (Pre-Trade Decision Synthesizer): 18 tests PASS

### 8.3 Safe Regression Test Suite

All 325 tests in the platform safe regression suite pass:
```
325 passed, 1 warning in 10.04s
```

---

## 9. Safety, Data Boundary & Zero-Budget Compliance

- **Incident Boundary Maintained**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED` remains in effect.
- **Data Boundary Preserved**: Zero access to quarantined canonical parquet (`data/parquet/XAUUSD/XAUUSD_M1.parquet`), `data/holdout/`, raw 2026 data, or `development_dataset.parquet`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`. Local simulation only; zero broker API calls executed.
- **Zero-Budget**: 100% free-first local execution. Zero paid external API dependencies.

---

## 10. Known Limitations & Phase 6 Handover

1. **Empirical Payoff Calibration**: Runtime $P(\text{TP} \mid d)$ estimation requires a calibrated empirical surface linking dynamic barrier widths to historical out-of-fold hit distributions. Until calibrated in forward paper simulation (Phase 8), the engine appropriately assigns `WAIT` to prevent uncalibrated trades.
2. **Phase 6 Scope**: The pre-trade decision synthesizer is an authoritative backend computation engine. Visualizing its outputs (AI Signal HUD, multi-timeframe matrix, real-time barrier overlays) is the explicit scope of **Phase 6: Frontend TradingView Terminal & HUD**.

**Phase 5 Milestone 6 is COMPLETE.**  
**Phase 5 is COMPLETE.**
