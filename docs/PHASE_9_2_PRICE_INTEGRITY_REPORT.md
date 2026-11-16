# Phase 9.2: XAU/USD Price Integrity, Quote/Candle Consistency & Market-Data Source Reconciliation Report

**Execution Date**: 2026-11-16T21:40:00+05:00  
**Phase Baseline HEAD**: `b12df55f21966606e6b24468c3a70db8ee785128`  
**Operating Mode**: Zero-Budget Local Simulation (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`)  
**Phase 9 Status**: `INCOMPLETE` — `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`  
**Phase 9.2 Status**: `COMPLETED & VERIFIED`

---

## 1. Executive Summary & Root Cause Analysis of Price Discrepancies

### 1.1 Observed Price Discrepancies
During terminal inspection, two distinct discrepancies were identified:
1. **External Discrepancy**: Local platform price (~$2,650.00 / $2,633.94) vs TradingView FX_IDC (~$3,858.750).
2. **Internal Discrepancy**: Local terminal header Bid/Ask ($2,649.88 / $2,650.12) vs M5 candle close ($2,633.94).

### 1.2 Root Cause of External Discrepancy (Local vs TradingView FX_IDC)
- **Local Isolation & Historical Baseline**: The platform is executing in an isolated, offline container environment with zero paid third-party data providers and no active external broker connection (`feedHealth.state = DISCONNECTED`, `is_connected = false`). The $2,650.00 baseline was established during Phase 0–Phase 3 based on the historical training dataset era (2024 Dukascopy spot gold, where gold traded in the $2,600–$2,750 range).
- **TradingView Feed Origin**: TradingView's `FX_IDC` feed reflects real-time spot gold pricing from Interactive Data Corporation under current live market conditions. The local platform has no active network bridge to this feed.
- **Resolution**: Under zero-budget and local-first constraints, TradingView prices are NOT hardcoded. Instead, the disconnected status is explicitly surfaced, demonstration data is visibly tagged as `DISPLAY ONLY`, and simulated data is isolated from execution.

### 1.3 Root Cause of Internal Discrepancy (Header Quote vs Candle Close)
- **Dual Uncoordinated Fallback Generators**: When the database contains no persisted historical bars:
  1. `GET /api/v1/market/candles` invoked `MT5MockAdapter.get_historical_candles()`, which seeded a 150-step random walk starting at $2,650.00 and drifted over the series to finish at close **$2,633.94**.
  2. `GET /api/v1/market/quote` independently evaluated `latest_candle is None`, fell back to a hardcoded static $2,650.00 base, and computed Bid **$2,649.88** and Ask **$2,650.12**, stamped with `now_utc`, completely uncoupled from the candle series.
  3. The frontend `TerminalHeader.tsx` rendered the Bid and Ask prices unconditionally whenever `quote` was truthy, even while the right-side status badge displayed `DISCONNECTED`.
- **Resolution**:
  - `GET /api/v1/market/quote` and `GET /api/v1/market/forward/quote` now synchronize directly with the demonstration candle series when the database is empty: `last_price` equals the last candle close ($2,633.94), and `bid` and `ask` match the candle bounds ($2,633.82 / $2,634.07).
  - When `feedHealth.state === "DISCONNECTED"`, `TerminalHeader.tsx` suppresses simulated prices and displays `Live Bid/Ask Unavailable` alongside `FEED OFFLINE`.
  - When connected with local simulation, quotes are clearly labeled `SIM BID` and `SIM ASK` with `LOCAL SIMULATION` provenance.

---

## 2. Complete Trace of Every Price Source

| Component | Source / Function | Endpoint / Pipeline | Fallback Behavior | Provenance Tag |
|---|---|---|---|---|
| **Header Bid / Ask / Spread** | `get_latest_quote()` in `market.py` | `GET /api/v1/market/quote` | Derived from latest demonstration candle | `DISPLAY_ONLY` when feed offline |
| **Current Market Price** | `page.tsx` (`currentPrice`) | Derived from live quote or latest candle close | Uses `candles[last].close` (no hardcoded 2650) | Matches candle provenance |
| **Candles (M1, M5, H1, etc.)** | `get_candles()` in `market.py` | `GET /api/v1/market/candles` | 150-bar deterministic `MT5MockAdapter` | `DISPLAY_ONLY` |
| **Forward Streaming Bars** | `CausalBarResampler` | `GET /api/v1/market/forward/bars` | Watermark causal interval aggregation | `LIVE_SOURCE` or `LOCAL_SIMULATION` |
| **Risk & Position Sizing Preview** | `previewRiskSizing()` | `POST /api/v1/risk/preview` | Ingests `currentPrice` from terminal | Audit spec fingerprint retained |
| **Phase 5 Pre-Trade Decision** | `get_trade_decision_candidate()` | `GET /api/v1/signals/decision-candidate` | Ingests latest signal or default WAIT | `WAIT` with model provenance |
| **Phase 7 Lifecycle Observations** | `SignalLifecycleService.process_quote_observation` | In-memory quote matching | Quote observation timestamps validated | Retains quote provenance |
| **Phase 8 Paper Execution Quotes** | `PaperExecutionService.process_market_quote` | Forward quote ingestion gate | Disconnected feed blocks admission | `LIVE_SOURCE` (or `LOCAL_SIMULATION`) |
| **Phase 9 Forward Market Quotes** | `ForwardMarketDataService.ingest_quote` | `GET /api/v1/market/forward/quote` | Synchronized with demonstration candle | `LIVE_SOURCE`, `LOCAL_SIMULATION`, `DISPLAY_ONLY` |

---

## 3. Verified Instrument Identity & Units

- **Instrument**: XAU/USD Spot Gold (London OTC Spot Metal).
- **Physical Underlying**: Gold in Troy Ounces ($1\text{ oz} \approx 31.1034768\text{ g}$).
- **Quote Currency**: US Dollar (USD).
- **Contract Size**: 100.0 troy ounces per standard lot ($1.0\text{ lot} = 100\text{ oz}$; $0.01\text{ lot} = 1\text{ oz}$).
- **Pricing Precision**: 2 decimals ($0.01/oz tick size; 1 pip = $0.10/oz).
- **Price Scale Sanity**: Prices validated within $[100.0, 20000.0]$ USD/oz.
- **Verification of Units**:
  - Zero cents-vs-dollars conversion error (prices are strictly USD, never integer cents).
  - Zero futures contract confusion (spot gold specifications configured, no COMEX GC expiry months).
  - Zero integer scaling error.
  - Zero timezone offset error (all timestamps are strictly UTC `datetime.timezone.utc`).

---

## 4. Quote & Candle Consistency Engine

Implemented in `backend/app/market_data/forward/validator.py`:

1. **Spread Arithmetic Verification**:
   - Stated spread must equal $Ask - Bid$ within numerical precision ($|Spread - (Ask - Bid)| \le 10^{-4}$).
   - Mismatches are rejected with `MicrostructureAnomalyType.SPREAD_ARITHMETIC_MISMATCH`.
2. **Quote Sanity & Cross Rejection**:
   - Bid and Ask must be strictly positive and finite (`math.isfinite() > 0.0`).
   - Crossed quotes ($Bid > Ask$) are fatally rejected with `CROSSED_QUOTE`.
   - Zero spreads are flagged with `ZERO_SPREAD`.
3. **Candle OHLC Invariants (`CandleValidator`)**:
   - $High \ge \max(Open, Close, Low)$ and $Low \le \min(Open, Close, High)$.
   - Violations are rejected with `OHLC_INVARIANT_VIOLATION`.
   - Interval order strictly enforced: $interval\_start < interval\_end$.
   - Bid/Ask OHLC bounds and non-crossed close ($BidClose \le AskClose$) enforced.
4. **Quote and Candle Temporal Consistency (`validate_quote_candle_consistency`)**:
   - Quotes preceding candle interval start are rejected.
   - Intrabar quotes exceeding finalized candle extreme bounds are rejected.
   - Quotes arriving after interval end ($quote.ts \ge interval\_end$) are recognized as valid causal market progression, NOT corruption.
   - Mismatched provenances (`DISPLAY_ONLY` vs `LIVE_SOURCE`) are strictly rejected from cross-comparison.

---

## 5. Frontend Price Presentation & Fallback Isolation

Updated in `frontend/src/components/terminal/TerminalHeader.tsx` and `frontend/src/app/page.tsx`:
- **When Feed is Offline (`feedHealth.state === "DISCONNECTED"`)**:
  - Header center displays: `Live Bid/Ask Unavailable` and `FEED OFFLINE`.
  - Right badge displays: `DISCONNECTED` in red.
  - Chart displays: `DISPLAY ONLY (DEMO)` badge and `Feed: DISPLAY ONLY`.
  - Zero invented quotes are presented to the trader.
- **When Local Simulation is Active**:
  - Header center displays: `SIM BID` and `SIM ASK` with `LOCAL SIMULATION` badge.
- **When Genuine Live Feed is Active**:
  - Header center displays: `BID` and `ASK` with `LIVE SOURCE` badge.
- **Current Price Alignment**:
  - `RiskSizingCalculator` receives `currentPrice` derived from the latest candle close ($2,633.94) instead of an independent hardcoded fallback.

---

## 6. Verification Test Summary

| Suite | Focus | Results | Time |
|---|---|---|---|
| **Phase 9.2 Dedicated Tests** | Spread arithmetic, OHLC invariants, price scale, synchronization | **7 / 7 PASSED (100%)** | 1.00s |
| **All Phase 9 Tests (9, 9.1, 9.2)** | Full forward market data & validation suite | **43 / 43 PASSED (100%)** | 1.51s |
| **Focused Regression Suite** | Market API, Phase 6 API, Phase 7 governance, Phase 8 slippage | **398 / 398 PASSED (100%)** | 3.14s |
| **Frontend Vitest Suite** | Terminal header, HUDs, risk calculator, WebSocket | **28 / 28 PASSED (100%)** | 4.61s |
| **Next.js Production Build** | Static page compilation (`pnpm build`) | **Compiled successfully (0 errors)** | 4.3s |

---

## 7. Institutional Status Declaration

- **Phase 9 Status**: `INCOMPLETE`
- **Assessment**: `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`  
  *(Maintained strictly: genuine forward-market validation requires a verified live external broker connection running over sustained market hours, which is unattached in the offline development environment)*
- **Phase 9.2 Status**: `COMPLETED & VERIFIED`
