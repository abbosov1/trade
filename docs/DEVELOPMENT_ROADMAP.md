# Quantitative Trading Platform: Development Roadmap & Milestones

## Engineering Philosophy & Zero-Budget Constraints
1. **Local-First & Free-First**: Zero reliance on paid cloud databases, paid market data APIs, or paid serverless tiers during research & development.
2. **Reproducibility**: Every model, feature, and backtest run must be deterministically reproducible from raw immutable data to final out-of-sample metrics.
3. **Pessimistic Backtesting**: Always assume adverse execution costs (spread, slippage, commission, conservative intrabar stop sequencing).

---

## Roadmap Phases

### Phase 0: Architecture, Quantitative Foundations & Database Design [COMPLETED]
- [x] Complete architectural assessment and critique of mathematical specifications.
- [x] Design microservices and modular library boundaries.
- [x] Document Entity Relationship models and relational constraints.
- [x] Establish API and WebSocket communication specifications.
- [x] Create comprehensive architectural and quantitative methodology documents.

---

### Phase 1: Backend Foundation, Authentication & Relational Storage [COMPLETED]
- [x] FastAPI application structure with lifespan management and dependency injection.
- [x] Pydantic v2 configuration with strict validation and zero-budget defaults (`APP_ENV`, `TRADING_MODE=paper`, `ALLOW_PAID_DATA=false`).
- [x] Async SQLAlchemy 2.0 database engine with connection pooling and PostgreSQL/SQLite dual-mode compatibility for rapid local testing.
- [x] Complete database models: `users`, `candles`, `signals`, `trades`, `model_registry`, `model_metrics`, `risk_events`, `market_events`, `user_drawings`, `accounts`, `audit_logs`.
- [x] Alembic migration environment configured and initial migration generated.
- [x] JWT authentication, password hashing with Argon2/bcrypt, role-based access control (Admin, Trader, ReadOnly).
- [x] Healthcheck endpoints (`/health/live`, `/health/ready`).
- [x] Test suite covering configuration, database transactions, auth, and schema validation.

**Acceptance Criteria**:
- FastAPI launches locally without errors.
- Unit and integration tests pass with 100% success.
- Protected endpoints reject unauthenticated or unauthorized requests.

---

### Phase 0.5 & Phase 2: Historical Gold Market Data Acquisition & Ingestion Pipeline [COMPLETED]
- [x] Dukascopy free historical XAU/USD M1 and tick downloader.
- [x] Bid/Ask spread analyzer capturing historical point-in-time spreads ($Spread = Ask - Bid$).
- [x] Ingestion validator:
  - Timestamp continuity checks (UTC strictly).
  - Outlier and corrupt tick filter.
  - Bid-ask spread sanity verification ($Ask > Bid$).
  - Resampling engine from M1 base to M5, M15, H1, H4, D1.
- [x] FRED API economic indicator client for real yields, 10Y Treasury, and DXY macro context *(deferred macro enrichment module; historical Dukascopy XAU/USD M1 acquisition verified)*.
- [x] Storage manager:
  - Raw CSV in `data/raw/dukascopy/XAUUSD/M1/`.
  - Processed normalized Parquet files in `data/parquet/XAUUSD/`.
  - Data quality audit report in `data/reports/`.

**Acceptance Criteria**:
- Successfully ingest genuine historical XAU/USD M1 data at zero cost.
- Resampled M5, M15, H1, H4 bars match institutional OHLC conventions.
- Zero lookahead in candle close timestamps.
- Comprehensive data quality report generated.

---

### Phase 3: Quantitative Engine & Feature Store (COMPLETED)
- [x] Technical indicators: EMAs, SMAs, MACD, RSI, ATR in $/oz, Normalized ATR, Bollinger Bands.
- [x] Volatility modeling: Parkinson, Garman-Klass, Realized Volatility, Volatility Expansion Ratio, Spread-to-ATR friction.
- [x] Market regime classifier: 10 deterministic regimes, ADX, Choppiness Index, Trend Persistence, Volatility Regime, Orthogonal Boolean Flags.
- [x] Strict Point-in-Time Multi-Timeframe Alignment module (proven zero future bar leakage via backward as-of join).
- [x] Timezone-aware sessions with DST handling across London/NY and LBMA 10:30 & 15:00 fixing windows.
- [x] Triple-Barrier Labeling engine ($TP = 2.2 \times ATR$, $SL = 1.2 \times ATR$, $H = 16$ bars) with executable Bid/Ask pricing, cost friction, and conservative Stop-Loss first collision resolution.
- [x] Comprehensive reporting: `reports/features/XAUUSD_FEATURE_REPORT.md`, `reports/features/XAUUSD_FEATURE_CORRELATION.md`, `reports/labels/XAUUSD_LABEL_REPORT.md`.

**Acceptance Criteria**:
- Deterministic feature generation on historical data: PASSED (17,880 rows, 380 features).
- Unit tests verify absolute absence of future data leakage across timeframes: PASSED (`test_alignment.py`).
- Verified triple-barrier label outputs with explicit conservative collision handling: PASSED (`test_labeling.py`).

---

### Phase 4: Machine Learning Modeling & Purged Walk-Forward Validation [COMPLETED (With Deferred Items)]
- [x] Multi-year historical data expansion (2022–2026, 1.71M M1 candles, 342K M5 candles). (Step 1 COMPLETED)
- [x] Multi-year feature store rebuild (380 features, dynamic H4 warmup) & triple-barrier labeling. (Step 2 COMPLETED)
- [x] Dataset reconciliation, holdout partition isolation & execution cost audit. (Step 2.1 & 2.2 COMPLETED)
- [x] Development dataset builder & Purged Walk-Forward Cross-Validation engine with 80-minute wall-clock pre-validation training gap. (Step 3, 3.1 & 3.2 COMPLETED)
- [x] Baseline models: Prior baseline (`DummyClassifier`) and Multinomial Logistic Regression (`StandardScaler` + `OneHotEncoder` + L-BFGS). (Step 4 COMPLETED)
- [x] Production candidate: LightGBM Multi-Class GBDT Classifier ($P(\text{SELL}), P(\text{WAIT}), P(\text{BUY})$). (Step 4 COMPLETED)
- [x] Probability calibration: Chronologically safe forward-chaining Multiclass Temperature Scaling. (Step 4 COMPLETED)
- [x] Independent model audits, categorical vocabulary isolation verification, ECE reconciliation & research pipeline hardening (safe manifest defaults, explicit probability evaluator, per-class OvR reliability diagnostics, `ConvergenceStatus` enum, and final metric reconciliation). (Step 4.1, 4.2, 4.3 & 4.3.2 COMPLETED)
- [x] Institutional Backtester with realistic execution (Step 5 COMPLETED, superseded by Step 5.2):
  - Dynamic bid/ask spread deduction (embedded natively in executable Ask/Bid quotes without double subtraction).
  - Realistic slippage and commissions modeled independently via `ExecutionCostModel`.
  - Expected Value ($EV_{net}$) threshold gating and sequential single-position locking.
- [x] Step 5.1 Audit & Step 5.2 Backtester Remediation & Counterfactual Execution Replay (Step 5.2 COMPLETED):
  - Deterministic calibrated prediction loading from pooled forward-chained parquet (`load_walk_forward_predictions`) with 1-to-1 match check and hard failure on missing artifacts.
  - Causal counterfactual M1 quote-bar replay (`simulate_counterfactual_trade`) decoupling trade simulation from target label proxy columns.
  - Continuous cross-fold position locking across walk-forward quarterly boundaries.
  - US DST-aware rollover break filtering (17:00–18:00 America/New_York local time).
  - Disjoint cost sensitivity analysis: fixed-trade-set sensitivity (pure friction drag) vs scenario-aware gating sensitivity.
- [x] Step 5.5 Audit & Step 5.6 Bid/Ask OHLC Execution Remediation (Step 5.6 COMPLETED):
  - Ingested and preserved all 8 independent Dukascopy Bid/Ask series (`open_bid`, `high_bid`, `low_bid`, `close_bid`, `open_ask`, `high_ask`, `low_ask`, `close_ask`) in canonical M1 Parquet, retaining midpoint OHLC for backward compatibility.
  - Eliminated non-causal close-spread midpoint proxy execution pricing (`open_mid ± spread/2`, `high_mid ± spread/2`).
  - Implemented exact causal execution rules: Long entry at `open_ask`, Short entry at `open_bid`, Long barriers use `high_bid`/`low_bid`, Short barriers use `low_ask`/`high_ask`.
  - Added adverse executable open fill for gap-through-stop (no optimistic stop-price fills).
  - Replaced retrospective prior-close gap liquidation (`c_idx - 1`) with causal Friday 16:55 NY pre-close liquidation and next-available quote liquidation.
  - Re-ran controlled development replay across all 6 model/mode combinations (`reports/backtest/phase4_strategy_evaluation_v3.json`, `reports/backtest/XAUUSD_PHASE4_STRATEGY_REPORT_v3.md`).
- [x] Step 5.8 Incident Review & Step 5.9 Quarantine Remediation (Step 5.9 COMPLETED):
  - Investigated Step 5.6 holdout access incident: `rebuild_m1_bid_ask_parquet.py` loaded and copied 295,584 post-2025 rows into canonical file.
  - Classified incident: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
  - Quarantined `data/parquet/XAUUSD/XAUUSD_M1.parquet` as contaminated incident evidence (strictly prohibited for research).
  - Published clean development-only dataset: `data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet` (1,417,909 rows, max timestamp 2025-12-31 21:58:00 UTC).
  - Hardened `rebuild_m1_bid_ask_parquet.py` (deterministic 48 months, no input reading, 10 integrity assertions).
  - Remediated `test_historical_expansion.py` (removed legacy `> 1.5M` assertion, added development invariants).
  - Formally retracted unsupported Step 5.7 chat table; confirmed Version 3.0 results as authoritative.
  - Phase 4 Acceptance Status: CLOSED WITH CONDITIONAL ACCEPTANCE.
  - Phase 5: COMPLETED (Milestones 1, 2, 2.1, 3, 3.1, 4, 5 & 6 Complete).

**Acceptance Criteria & Phase Status**:
- Development out-of-fold walk-forward validation & counterfactual backtesting: EVALUATED (141,551 bars, 8 quarters, full cost scenarios).
- Holdout period evaluation (2026 partition): DEFERRED to Phase 8 forward testing (Incident INC-2026-P4-001 remediated under Step 5.9; classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED).
- Phase 4 Closeout Report: Published at `docs/PHASE_4_FINAL_CLOSEOUT_REPORT.md` (Version 3.1) and incident report at `docs/PHASE_4_STEP_5_8_INCIDENT_REVIEW.md`.
- Phase 4 Acceptance: CLOSED WITH CONDITIONAL ACCEPTANCE.
- Phase 5: COMPLETED (All 6 Milestones Complete, 284 synthetic tests passing).

---

### Phase 5: Intelligent Signal & Risk Management Engine (COMPLETED)
- [x] Milestone 1: Three-dimensional market regime evaluation (`TrendState`, `VolatilityState`, `MarketQuality` with deterministic hysteresis and fail-closed trade eligibility).
- [x] Milestone 1: Causal multi-timeframe confirmation (M5, M15, H1, H4 strictly causal point-in-time, no-lookahead mathematically proven).
- [x] Milestone 2: Dynamic ATR triple-barrier adaptation & regime-conditioned barrier profiles (executable-side Ask/Bid pricing, structural pivot anchoring, decimal tick rounding).
- [x] Milestone 2.1: Dynamic barrier unit, quote-side & broker distance remediation (broker stop distance validated from market exit quotes, structural pivot quote-side provenance, direct price unit renaming to `_price`, canonical SHA-256 fingerprinting).
- [x] Milestone 3: Institutional volatility-adjusted position sizing & margin risk budgeting (contract-size aware loss modeling, downward volume-step quantization, post-rounding risk invariants, causal PIT FX conversion, independent margin allocation headroom).
- [x] Milestone 3.1: Position sizing volume lattice origin, two-leg margin currency conversion, timestamp validation & output completeness remediation.
- [x] Milestone 4: Portfolio risk circuit breakers (daily loss limit, consecutive loss cooldown, emergency killswitch, immutable financial ledger, valuation proof bundles, atomic reservations, persistent recovery state machine & simulated derisking).
- [x] Milestone 5: High-impact economic news blackout enforcement (economic calendar persistence, immutable revision tracking, point-in-time zero-lookahead query, deterministic blackout windows, causal rolling median spread-surge detection, pre-blackout pending order cancellation, pre-trade risk engine integration).
- [x] Milestone 6: Pre-trade decision synthesizer (ML probability validation, label semantics reconciliation, direction-specific EV calculation with no double counting, regime/MTF/barrier/sizing/news/circuit breaker integration, 14-step deterministic pipeline, atomic order reservation lifecycle, SHA-256 decision fingerprinting).

**Acceptance Criteria**:
- All signal generations produce auditable metadata and execution plans (COMPLETED - `TradeDecisionCandidate` contract).
- Risk engine strictly blocks trades exceeding exposure or margin thresholds (COMPLETED - 14-step gate pipeline).

---

### Phase 6: Frontend TradingView Terminal & HUD (COMPLETED)
- [x] Next.js 15 App Router with Tailwind CSS and dark/light institutional UI (`frontend/`).
- [x] TradingView Lightweight Charts integration with real-time candlestick rendering, volume histograms, crosshair inspection, and dynamic barrier lines (Entry Reference, TP, SL).
- [x] Multi-timeframe matrix display (M5, M15, H1, H4 alignment with confirmed, neutral, conflicting status).
- [x] AI Signal HUD with probability breakdowns ($P_{\text{BUY}}$, $P_{\text{WAIT}}$, $P_{\text{SELL}}$), direction-specific net EV, gate failure callouts, and SHA-256 decision fingerprints.
- [x] Interactive Risk Calculator linked directly to active chart prices with non-executing preview guarantee.
- [x] Persistent user drawings stored via authenticated backend API (`user_drawings`) with multi-tenant user isolation.
- [x] Comprehensive test suite (Vitest in frontend, FastAPI test suite in backend).

**Acceptance Criteria**:
- The frontend builds successfully with zero errors (`next build` static export).
- Chart data uses verified backend sources with explicit provenance banners.
- Pre-trade decision outputs strictly reflect backend synthesizer authority without frontend recalculation.
- Risk previews execute without creating orders or locking headroom reservations.
- Persistent user annotations operate with strict cross-user authorization barriers.

---

### Phase 7: Monitoring, Signal Lifecycle & Admin Control Plane (COMPLETED & ACCEPTED)
- [x] Signal lifecycle monitor (`signal_lifecycles`, `signal_lifecycle_events`, PENDING $\to$ ACTIVE $\to$ HIT_TP / HIT_SL / EXPIRED / CANCELLED).
- [x] Causal Bid/Ask quote evaluation and ambiguous-bar conservative stop-first resolution (`BAR_CONSERVATIVE_STOP_FIRST`).
- [x] Admin control plane for platform health diagnostics, emergency kill switch activation with mandatory reason, and audit logging (`admin_audit_logs`).
- [x] Bounded risk policy governance with monotonically versioned snapshots (`risk_policy_versions`) and cryptographic fingerprinting.
- [x] Phase 4 ML Model Registry visibility and inspection.
- [x] Real-time WebSocket broadcasting (`/api/v1/ws`) of market quotes, decision events, lifecycle transitions, and risk state with explicit `LOCAL_SIMULATION` provenance.
- [x] Frontend Next.js 15 terminal lifecycle monitoring table and dedicated `/admin` control plane dashboard.
- [x] Comprehensive test suites (13 Phase 7 backend tests, 461 safe regression tests, 13 frontend Vitest tests, Next.js production build verified).

---

### Phase 7.1: Safety Remediation & Independent Closeout Verification (COMPLETED & ACCEPTED)
- [x] Pre-blackout sweep lifecycle safety: only cancels `PENDING` candidates; `ACTIVE` simulated positions remain strictly preserved under active risk accounting.
- [x] Lifecycle concurrency and double-finalization protection: added `version` column, row-level locking (`with_for_update()`), and idempotent terminal transitions.
- [x] Database-enforced immutability triggers on `signal_lifecycle_events` and `admin_audit_logs` (SQLite and PostgreSQL).
- [x] WebSocket credential security: eliminated JWTs in query parameters, implemented single-use 60s tickets (`POST /api/v1/auth/ws-ticket`), Origin validation, and 64KB message payload ceilings.
- [x] Transactional outbox pattern (`event_outbox`, `OutboxService`) and cursor-based stream replay (`GET /api/v1/ws/replay`).
- [x] Administrative governance hardening: persistence across process restarts, accounting corruption blocks recovery, mandatory transition to `PROBATIONARY_RECOVERY` (0.50x budget).
- [x] Risk policy governance: hierarchical heat validation (`per_trade <= symbol_heat <= portfolio_heat`), allowlist parameter bounding, and strict isolation of unapproved research hypotheses.
- [x] Verification report published at `docs/PHASE_7_1_SAFETY_REMEDIATION_REPORT.md` (10 dedicated safety tests, 461 regression tests passing).

---

### Phase 7.2: Final Acceptance Verification & Governance Closeout (COMPLETED & ACCEPTED)
- [x] Genuine PostgreSQL 18.4 concurrency testing with two independent `asyncpg` sessions for racing quote finalizations and WS ticket consumption.
- [x] Pre-blackout reservation release for `PENDING` lifecycles verified; `ACTIVE` positions preserved and monitored through terminal TP/SL resolution.
- [x] Crash/restart recovery and deterministic event replay (`reconstruct_state_from_events`) with terminal latching.
- [x] Outbox worker dispatcher with `skip_locked`, monotonic sequences, retry backoff, and storage retention bounding (`purge_published_events`).
- [x] Role-based access control (RBAC) enforced on stream replay endpoints (`GET /api/v1/ws/replay`).
- [x] Frontend stream resilience: event deduplication, out-of-order rejection, sequence gap detection, and exponential backoff (18 Vitest tests passed, Next.js 15 build clean).
- [x] Native PostgreSQL 18.4 database immutability triggers verified against `UPDATE`, `DELETE`, and `TRUNCATE`.
- [x] Historical Alembic migration integrity preserved (`d8e3124f5a61` restored to exact baseline); new forward migration `e9f3156b82c3` applied.
- [x] Authoritative Phase 5 administrative halt governance: prohibited query param bypass, mandatory request body with substantive reason, preserved `KILLSWITCH_CLEAR_REJECTED` audit log on blocked recovery attempts.
- [x] Authoritative risk-policy parameter governance: immutable `is_production_approved`, research hypotheses locked, extra fields forbidden, hierarchical heat caps enforced.
- [x] Comprehensive regression verification: 480 backend tests passed, 18 frontend tests passed.
- [x] Final governance closeout report published at `docs/PHASE_7_FINAL_GOVERNANCE_CLOSEOUT.md`. Phase 8 formally AUTHORIZED.

---

### Phase 8: Realistic Local Paper Execution & Ledger Reconciliation (COMPLETED & ACCEPTED)
- [x] Forward Alembic migration `f0a1b2c3d4e5`: order correlation IDs, execution metadata, `execution_discrepancy_reports`, and `paper_execution_policies`.
- [x] Deterministic local paper execution engine (`backend/app/execution/`): versioned policy store, latency model (50-250ms), adverse directional slippage model, conservative Bid/Ask fill model with gap liquidation.
- [x] Local Paper Broker enforcing strict local boundary (`TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`, zero external network calls).
- [x] Authoritative reconciliation service: orders vs fills vs positions vs ledger events vs risk reservations with discrepancy reporting and risk halt tripping.
- [x] Real-time event broadcasting via transactional outbox (`order.submitted`, `order.filled`, `position.opened`, `position.closed`, `ledger.reconciled`).
- [x] Frontend Paper Trading Monitor (`PaperExecutionMonitor.tsx`): live blotters for orders, positions, fills, and discrepancies with on-demand reconciliation.
- [x] Comprehensive test suites: 27 dedicated Phase 8 backend tests, real PostgreSQL 18.4 concurrency serialization, 507 full regression tests passed, 21 frontend Vitest tests passed, Next.js 15 build clean.
- [x] Implementation report published at `docs/PHASE_8_IMPLEMENTATION_REPORT.md`.

---

### Phase 9: Forward Market Data Feed & Real-Time Microstructure Integration (IMPLEMENTED — INCOMPLETE)
- [x] Forward Alembic migration `a1b2c3d4e5f6`: `forward_market_quotes`, `forward_market_bars`, `feed_health_logs`.
- [x] Strictly read-only connector framework (`BaseMarketDataConnector`, `MT5BridgeConnector`, `SyntheticForwardConnector`) with `ReadOnlySecurityError` execution guard.
- [x] Point-in-time quote validator: positive finite prices, immediate crossed quote rejection ($Bid > Ask$), zero spread flagging, trailing 5σ price spike filter, and Phase 5 spread surge integration.
- [x] Idempotent deduplication & monotonic sequence tracking: SHA-256 content fingerprint cache, sequence gap detection, out-of-order drop, session isolation.
- [x] Causal streaming resampler: M1 and M5 interval boundaries $[start, end)$, watermark finalization, bar immutability, separate Bid/Ask OHLC series.
- [x] Incremental microstructure feature pipeline: rolling spread baseline, spread expansion ratio, incremental ATR-14, Parkinson volatility-14, EMAs.
- [x] Feed health monitor state machine (`HEALTHY`, `DEGRADED`, `STALE`, `DISCONNECTED`, `UNAVAILABLE`, `INVALID`) with latency/clock skew tracking and 3-quote hysteresis recovery.
- [x] Phase 8 execution gate & outage safety: only healthy, non-display-only quotes dispatched to `PaperExecutionService.process_market_quote`; active positions and reservations preserved during feed outages.
- [x] Chart fallback contract split: empty-database fallback candles tagged `data_source="DISPLAY_ONLY"`, `provenance="DISPLAY_ONLY"`, `execution_eligible=False`.
- [x] Real-time event broadcasting via transactional outbox (`market.quote`, `market.bar.m1`, `market.bar.m5`, `market.feed_health`, `market.anomaly`).
- [x] Frontend terminal integration: provenance badges (`LIVE SOURCE`, `LOCAL SIMULATION`, `HISTORICAL`, `DISPLAY ONLY`, `STALE FEED`, `DISCONNECTED`) and feed latency display.
- [x] Test suites: 29 dedicated Phase 9 backend tests, 924 full backend regression tests (100% pass), 25 frontend Vitest tests (100% pass), Next.js 15 build clean.
- [x] Assessment status: Phase 9 reported as `INCOMPLETE` with `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED` due to absence of accessible live broker feed in offline container environment. Report: `docs/PHASE_9_IMPLEMENTATION_REPORT.md`.

---

### Phase 9.1: Local Runtime Connectivity & Forward-Data Provenance Gate Verification (COMPLETED & VERIFIED)
- [x] Diagnose and permanently resolve local runtime connectivity conflict causing Next.js `ECONNREFUSED 127.0.0.1:8000`: disabled rogue background auto-restart on third-party `royal_tashkent_hotel_web` container (`restart: "no"`) while leaving hotel codebase intact.
- [x] Establish and document service port separation: Port 3000 (Next.js frontend), Port 8000 (FastAPI backend), Port 8001 (optional Windows-hosted MT5 bridge).
- [x] Verify empty-database candle fallback contract (`GET /api/v1/market/candles`): returns 150 deterministic demonstration candles tagged `data_source="DISPLAY_ONLY"`, `provenance="DISPLAY_ONLY"`, `execution_eligible=False`.
- [x] Verify frontend chart UI display: prominent `DISPLAY ONLY (DEMO)` badge rendered on chart when demonstration data is returned.
- [x] Verify forward feed status endpoint (`GET /api/v1/market/forward/health`): returns `state="DISCONNECTED"`, `is_connected=false`, `provenance="LOCAL_SIMULATION"`, never `LIVE_SOURCE`.
- [x] Verify authenticated WebSocket ticket endpoint (`POST /api/v1/auth/ws-ticket`): rejects unauthenticated requests with `401 Unauthorized` and issues single-use tickets for authenticated sessions.
- [x] Implement strict forward execution provenance gate (`verify_forward_execution_gate`): strictly requires `quote.provenance == DataProvenance.LIVE_SOURCE`; explicitly rejects `LOCAL_SIMULATION`, `HISTORICAL`, and `DISPLAY_ONLY`; verifies provider identity, session validity, freshness, and healthy feed state.
- [x] Decouple explicit simulation execution gate (`verify_simulation_execution_gate`) for local paper execution testing without conflation with genuine forward market data.
- [x] Verify feed outage safety: quote feed disconnect/stale blocks new paper orders while preserving existing open positions and risk reservations.
- [x] Execute complete verification suite: 36 Phase 9/9.1 backend tests passed (100%), 931 full regression tests passed (100%), 26 frontend Vitest tests passed (100%), Next.js 15 production build verified (0 errors).
- [x] Implementation report published at `docs/PHASE_9_1_LOCAL_CONNECTIVITY_AND_PROVENANCE_REPORT.md`.
- [x] Governance status: Phase 9 remains **INCOMPLETE** and **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED** until live forward market connectivity is genuinely established.

---

### Phase 9.2: XAU/USD Price Integrity, Quote/Candle Consistency & Market-Data Source Reconciliation (COMPLETED & VERIFIED)
- [x] Trace and identify every price generation path across backend REST endpoints, WebSocket feeds, and frontend UI components.
- [x] Diagnose root cause of price discrepancies: external TradingView FX_IDC difference caused by isolated offline container baseline vs live broker; internal header vs candle difference caused by two uncoordinated fallback generators (random walk ending at $2,633.94 vs static $2,650.00).
- [x] Enforce spread arithmetic validation rule ($Spread = Ask - Bid$) in `QuoteValidator` and flag mismatches with `SPREAD_ARITHMETIC_MISMATCH`.
- [x] Enforce candle OHLC invariants ($High \ge \max(O, C, L)$, $Low \le \min(O, C, H)$, $interval\_start < interval\_end$) in `CandleValidator`.
- [x] Implement `validate_quote_candle_consistency` ensuring temporal progression after candle close is recognized as valid market evolution rather than data corruption.
- [x] Verify XAU/USD physical price scale (USD per troy ounce), contract sizing (100 oz/lot), and eliminate cents-vs-dollars confusion.
- [x] Synchronize empty-database quote fallback with demonstration candles: `last_price` equals candle close ($2,633.94$) and Bid/Ask match candle extremes, eliminating the internal discrepancy.
- [x] Enforce single source of truth for display: when feed is disconnected, `TerminalHeader` renders `Live Bid/Ask Unavailable` and `FEED OFFLINE`, never masquerading simulated quotes as live market prices.
- [x] Execute test suites: 7 dedicated Phase 9.2 tests passed, 43 total Phase 9 tests passed, 398 focused regression tests passed, 28 frontend Vitest tests passed, Next.js 15 production build verified clean.
- [x] Implementation report published at `docs/PHASE_9_2_PRICE_INTEGRITY_REPORT.md`.
- [x] Governance status: Phase 9 remains **INCOMPLETE** and **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED**.

---

### Phase 9.3: Genuine XAU/USD Data Provider Discovery & Read-Only Connection Feasibility (COMPLETED & VERIFIED)
- [x] Audit physical host environment: verified Linux Ubuntu 24.04.4 LTS x86_64 bare-metal host with Python 3.12.3 in virtual environment.
- [x] Inspect MetaTrader 5 status: confirmed MT5 is not installed on the Linux host (`which mt5` empty; no Wine prefix exists); confirmed official MetaTrader5 Python package is Windows DLL-only.
- [x] Inspect MT5 bridge connectivity: confirmed port 8001 is closed locally and unreachable across LAN subnet (`192.168.0.0/24`); confirmed zero running broker bridges.
- [x] Audit broker credentials: confirmed zero broker credentials exist in environment (`.env` does not exist; `.env.example` has empty placeholders).
- [x] Verify feed status: confirmed platform reports `state="DISCONNECTED"`, `is_connected=false`, and `provenance="LOCAL_SIMULATION"`; confirmed UI shows `Live Bid/Ask Unavailable` and `FEED OFFLINE`.
- [x] Evaluate candidate providers against zero-budget constraints:
  - Option A (Recommended): Broker MT5 Demo via Windows Bridge on port 8001 (100% free, tick streaming, code already implemented and verified read-only).
  - Option B (Native Linux Alternative): OANDA v20 Practice API (100% free developer account, native Linux HTTP streaming, requires user API token).
  - Disqualified: Commercial APIs (Twelve Data, Polygon, Finnhub, Alpha Vantage) due to rate limits or paid enterprise requirements ($79–$200/mo); Dukascopy public S3 due to 15–60 min batch latency.
- [x] Verify read-only architectural guarantees: `windows_mt5_bridge/main.py` contains zero trading functions; `MT5BridgeConnector` enforces `ReadOnlySecurityError` on any order methods; `verify_forward_execution_gate` preserves strict provenance quarantine.
- [x] Execute complete verification suite: 43 Phase 9 backend tests passed (100%), 938 full regression tests passed (100%), 28 frontend Vitest tests passed (100%), Next.js 15 build clean (0 errors).
- [x] Implementation report published at `docs/PHASE_9_3_PROVIDER_DISCOVERY_AND_FEASIBILITY_REPORT.md`.
- [x] Governance status: Phase 9 remains **INCOMPLETE** and **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED**.

---

### Phase 9.4: Native Exness Read-Only XAUUSD Market Data Connector (COMPLETED & ACCEPTED)
- [x] Implement native Linux Ed25519 cryptographic request signer (`ExnessSigner`) with RFC 8032 compliance, SHA-256 payload hashing, unpadded base64url encoding, fresh timestamping, and 128-hex private key seed validation.
- [x] Implement strictly read-only REST client (`ExnessReadOnlyRestClient`) with strict endpoint allowlist (`/v1/trading/access-point`, `/v1/configuration/accounts/.../instruments`, `/v1/historical/...`), dynamic gateway access-point discovery, and `ReadOnlySecurityError` enforcement on any mutating HTTP method or order/position/transfer endpoint.
- [x] Implement asynchronous WebSocket connector (`ExnessWebSocketConnector`) connecting to `wss://{access_point}/v1/server-events/accounts/{account_id}/ws/ticks` with subprotocol `exness-ws-protocol` and `is_read_only = True` execution guard.
- [x] Normalize live ticks into canonical `ForwardQuote` with `provenance=DataProvenance.LIVE_SOURCE`, `source_type="EXNESS_WEBSOCKET"`, microsecond timestamps, and physical contract sizing (100 oz/lot).
- [x] Integrate connector into `ForwardMarketDataService` via decoupled synchronous pipeline (`ingest_quote_sync`), automatic startup in FastAPI `lifespan`, and graceful termination.
- [x] Validate feed health hysteresis transition from `DEGRADED` to `HEALTHY` and verify forward execution gate admission (`verify_forward_execution_gate` returns `eligible=True`).
- [x] Execute live integration smoke test against Exness servers: 20 genuine ticks ingested in 17s (Bid 3867.395 / Ask 3867.635, spread 0.240 USD, inter-tick interval ~0.76s).
- [x] Execute complete verification suite: 11 dedicated Phase 9.4 tests passed (100%), 54 Phase 9 tests passed (100%), 949 backend regression tests passed (100%), 28 frontend Vitest tests passed (100%), Next.js 15 production build verified (0 errors).
- [x] Preserved institutional safety invariants: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, zero mutating requests, Phase 4 holdout data protected, third-party hotel container untouched, zero secrets in git repository.
- [x] Implementation report published at `docs/PHASE_9_4_EXNESS_CONNECTOR_REPORT.md`.
- [x] Governance status: Implementation accepted (`PHASE_9_4_IMPLEMENTATION_ACCEPTED`); Phase 9 remains **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED** pending multi-session paper execution validation.

---

### Phase 9.4.1: Independent Exness Connector Closeout Audit (COMPLETED & ACCEPTED WITH LIMITATIONS)
- [x] Independent verification of authentication headers against official Exness specification: verified pure `EXN-*` headers in code; resolved report errata regarding `X-Exness-*`.
- [x] Independent verification of REST allowlist: confirmed 6 permitted regex routes matching official documentation; confirmed rejection of mutation methods and execution paths.
- [x] Independent verification of historical candle retrieval: verified live retrieval in integration smoke test; distinguished unit test mocks vs CI offline constraints.
- [x] Independent verification of WebSocket lifecycle and execution gate semantics: proved quote eligibility applies solely to Phase 8 local paper broker simulator; proved zero broker execution capability.
- [x] Audit report published and classified `PHASE_9_4_CLOSEOUT_AUDIT_ACCEPTED_WITH_LIMITATIONS`.
- [x] Governance status: Phase 9 remains **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED**.

---

### Phase 9.5: Genuine Forward Market-Data Soak Test & Validation (IMPLEMENTATION COMPLETE — COLLECTION PENDING)
- [x] Implement supervised forward market-data collector (`ForwardDataCollector`) with bounded duration (`--duration`) and tick count (`--max-ticks`) controls.
- [x] Enforce strict storage isolation in `data/forward_market/exness/XAUUSD/sessions/<session_id>/` with hard security rejection of Phase 4 protected datasets (`data/parquet/`, `data/holdout/`, raw datasets).
- [x] Implement append-only data persistence (`quotes.jsonl`, `bars_m1.jsonl`, `bars_m5.jsonl`) and cryptographic SHA-256 session manifest (`manifest.json`).
- [x] Implement comprehensive statistical quality analyzer (`DataQualityAnalyzer`) evaluating feed reliability, tick arrival distributions, timestamp integrity/latencies, and quote/spread distributions.
- [x] Implement CLI entrypoint (`scripts/run_forward_collector.py`) with OS signal handling (`SIGINT`, `SIGTERM`) and clean graceful buffer flushing.
- [x] Execute real controlled soak session (`fwd_exness_xauusd_20261117_104419_f96f40`): 25 genuine live ticks, 100% valid, 0 disconnects, median latency 235.7ms, spread $0.240 USD.
- [x] Perform live frontend end-to-end browser runtime validation via headless Google Chrome: verified DOM rendering of live Bid/Ask (~3,856 USD), spread, latency, and `LIVE SOURCE` badge; verified disconnect transition to `WS: RECONNECTING` and stale price suppression.
- [x] Captured and archived real browser verification screenshots: `live_terminal_phase9_5.png` and `live_terminal_disconnected.png`.
- [x] Automated test suites: 10 dedicated Phase 9.5 backend tests passed (100%), 64 Phase 9 tests passed (100%), 28 frontend Vitest tests passed (100%), Next.js 15 production build clean.
- [x] Preserved institutional safety invariants: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, zero broker orders, Phase 4 holdout data quarantined, third-party hotel container untouched.
- [x] Implementation report published at `docs/PHASE_9_5_FORWARD_SOAK_VALIDATION_REPORT.md`.
- [x] Governance classification: `PHASE_9_5_IMPLEMENTATION_COMPLETE_COLLECTION_PENDING`; status remains **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED** until multi-session operational collection across distinct calendar dates is completed.

---

### Phase 9.5.2.4 – Phase 16.2.4.2 Reconciliation Note (Updated 2026-12-02)
- [x] **Phases 9.5.2.4–13**: Timezone display (`Asia/Tashkent`), bar completeness & gap taxonomy (`10.1–10.4`), fixture isolation (`11`), security/quote-cache allowlists & timing parity (`12`), and legacy experiment WAL registry (`13`) implemented and tracked cleanly.
- [x] **Phases 14–16.2.4.2**: Rev 1–3 research datasets (`14.1–14.2`), institutional terminal & paper risk/cost/stats/validation/experiment workspaces (`15.1–15.5`), ML infrastructure & methodology audit (`16.0–16.1`), dataset readiness audit & 16×4h Batch A/B campaign design (`16.2–16.2.2`), forward collector hardening & standalone preflight (`16.2.3–16.2.4.1`), and repository/technical-debt stabilization (`16.2.4.2`) completed.
- [x] **Phase 14.2.8 Formal Disposition**: Classified `SUPERSEDED_NOT_EXECUTED` (`0/8` executed; Dec 1 missed without backfill; Dec 2–4 telemetry-only proposal formally superseded by Phase 16.2.2 Batch A `8 × 14,400s` campaign).
- [ ] **Phase 16.2.5 Batch A (`Dec 7–14, 2026`)**: Next gated milestone (`NO_BATCH_A_DIRS`; requires explicit operator launch authorization + read-only `scripts/preflight_forward_collection.py` pass).
- [ ] **Phase 16 ML Model Training & Evaluation Gate**: Strictly `BLOCKED` until Phase 16.2.5 Batch A (+ conditional Batch B) reaches dataset readiness (`evaluate_batch_acceptance`).





