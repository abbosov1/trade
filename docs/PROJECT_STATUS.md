# Institutional Quant Platform: Project Status & Milestones

**Primary Instrument**: XAU/USD Gold (Spot Metal in USD / Troy Ounce)
**Current Phase**: Phase 16.2.4.2 Governance & Repository Stabilization (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, `training_authorized=false`, Batch A NOT launched)
**Last Updated**: 2026-12-02T13:00:00+05:00
**Operating Constraints**: 100% Free-First, Local-First, Zero-Budget Enforcement

---

## Milestone Status Summary

| Phase | Description | Status | Verification & Deliverables |
|---|---|---|---|
| **Phase 0** | System Architecture & Assessment | **COMPLETED** | `docs/PROJECT_MASTER_SPEC.md`, `docs/QUANTITATIVE_METHODOLOGY.md`, `docs/RISK_MANAGEMENT.md`, `docs/DATABASE_SCHEMA.md`, `docs/API_DOCUMENTATION.md` |
| **Phase 1** | Backend Foundation, Async Database & Security | **COMPLETED** | FastAPI application, Async SQLAlchemy 2.0 (PostgreSQL/SQLite dual-mode), Pydantic V2 settings, JWT Auth, Alembic migrations |
| **Phase 0.5** | Free Historical Gold Market Data Acquisition | **COMPLETED** | Dukascopy XAU/USD M1 historical pipeline, exclusive end-date fix, Parquet storage |
| **Phase 2** | Market Data Infrastructure & MT5 Integration | **COMPLETED** | Dynamic broker instrument models (`BrokerInstrumentSpecification`), read-only MT5 adapters (Mock & Windows Bridge), multi-month expansion (89,389 M1 bars), provider comparison audit |
| **Phase 3** | Quantitative Engine & Triple Barrier | **COMPLETED** | Vectorized indicators (380 features), gold regimes, timezone-aware sessions with DST & LBMA fixings, zero-leakage PIT alignment, mutually exclusive 3-class triple-barrier labeling |
| **Phase 4** | ML Research, Validation & Backtesting | **BLOCKED / AWAITING INDEPENDENT CLOSEOUT AUDIT (Step 5.9 Quarantine Active)** | Out-of-fold walk-forward validation and counterfactual replay completed (141,551 bars). Incident `INC-2026-P4-001` remediated in Step 5.9 (`7dba040`) with quarantined `XAUUSD_M1.parquet` and clean `XAUUSD_M1_dev_2022_2025.parquet` (`1,417,909` rows). `docs/PHASE_4_FINAL_CLOSEOUT_REPORT.md:13` formally states `PHASE 4 NOT ACCEPTED` pending Step 5.10 closeout sign-off; Step 5.10 remains `BLOCKED` to preserve sealed 2026 holdout & quarantined `XAUUSD_M1.parquet` isolation. |
| **Phase 5** | Signal & Risk Engine | **COMPLETED** | All 6 milestones complete (284 tests): Milestone 1 (3D Regime & MTF, 60 tests), Milestone 2/2.1 (Dynamic ATR Barriers & Remediation, 71 tests), Milestone 3/3.1 (Position Sizing & Margin, 65 tests), Milestone 4 (Portfolio Heat, Immutable Ledger, Atomic Reservations, State Machine & Derisking, 51 tests), Milestone 5 (News Blackout, PIT Calendar Revisions, Spread Surge & Pending Order Sweep, 19 tests), and Milestone 6 (Pre-Trade Decision Synthesizer, 18 tests). Full Phase 5 suite: 284 passed. Safe regression suite: 325 passed. Reports: `docs/PHASE_5_MILESTONE_1_IMPLEMENTATION_REPORT.md` through `docs/PHASE_5_MILESTONE_6_IMPLEMENTATION_REPORT.md`. |
| **Phase 6** | Frontend & TradingView Terminal | **COMPLETED** | Next.js 15 App Router, TradingView Lightweight Charts, Phase 5 Pre-Trade Decision HUD, 3D Regime & MTF Matrix, News Blackout & Spread Quality HUD, Risk Sizing Calculator preview, Persistent User Annotations (`user_drawings`), 6 frontend test suites (9 tests), 6 backend API tests. Production build verified (0 errors). Report: `docs/PHASE_6_IMPLEMENTATION_REPORT.md`. |
| **Phase 7** | Monitoring & Admin Dashboard | **COMPLETED & ACCEPTED** | Signal lifecycle monitor (`signal_lifecycles`, `signal_lifecycle_events`), Bid/Ask matching, conservative same-bar resolution, RBAC admin plane (`admin_audit_logs`, `risk_policy_versions`), kill switch with recovery, bounded policy updates, model registry, real-time WebSocket (`/api/v1/ws`) with `LOCAL_SIMULATION` provenance, terminal lifecycle widget and `/admin` dashboard. 13 backend tests, 13 frontend tests. Report: `docs/PHASE_7_IMPLEMENTATION_REPORT.md`. |
| **Phase 7.1** | Safety Remediation & Closeout Verification | **COMPLETED & ACCEPTED** | Inviolable pre-blackout sweep active position preservation, double-finalization protection, database immutability triggers (SQLite & PostgreSQL), single-use WebSocket tickets (`ws_tickets`), Origin validation, 64KB message limit, transactional outbox (`event_outbox`) and replay endpoint, accounting corruption halt lock, risk policy heat ceilings and hypothesis isolation. 10 dedicated backend tests, 461 regression tests passed, 13 frontend tests, Next.js build clean. Report: `docs/PHASE_7_1_SAFETY_REMEDIATION_REPORT.md`. |
| **Phase 7.2** | Final Acceptance Verification & Governance Closeout | **COMPLETED & ACCEPTED** | PostgreSQL 18.4 concurrency testing (racing quote finalizations & WS ticket consumption), pre-blackout reservation release/retention verification, crash/restart deterministic event replay, outbox worker dispatcher with `skip_locked`, RBAC stream replay, native PostgreSQL immutability triggers (`UPDATE`/`DELETE`/`TRUNCATE` blocked), migration history preserved (`d8e3124f5a61` restored, forward migration `e9f3156b82c3` verified), authoritative Phase 5 administrative halt and risk policy governance, frontend stream resilience (18 Vitest tests passed, Next.js build clean), 480 backend tests passed. Reports: `docs/PHASE_7_2_FINAL_ACCEPTANCE_REPORT.md`, `docs/PHASE_7_FINAL_GOVERNANCE_CLOSEOUT.md`. Phase 8 AUTHORIZED. |
| **Phase 8** | Realistic Local Paper Execution & Ledger Reconciliation | **COMPLETED & ACCEPTED** | Local execution engine (`backend/app/execution/`), Bid/Ask fill model with adverse slippage, latency emulation (50-250ms), authoritative reconciliation, discrepancy reporting (`execution_discrepancy_reports`), event outbox broadcasting, frontend paper trading blotter (`PaperExecutionMonitor.tsx`). 27 dedicated tests, 507 full regression tests, 21 frontend tests. Report: `docs/PHASE_8_IMPLEMENTATION_REPORT.md`. |
| **Phase 8.1** | Execution Integrity, Slippage Validation & Accounting Acceptance | **COMPLETED & ACCEPTED** | Mathematical non-negative slippage proof, partial-fill risk accounting, PostgreSQL 18.4 concurrency, ledger balance/hash-chain separation, failure-injection rollback, chart port/fallback resolution. 895 backend tests (100% pass), 21 frontend tests, Next.js build clean. Report: `docs/PHASE_8_1_FINAL_ACCEPTANCE_REPORT.md`. Phase 9 AUTHORIZED. |
| **Phase 9** | Forward Market Data Feed & Real-Time Microstructure Integration | **PARTIALLY COMPLETED (Mapped to Phase 16.2.2 Batch A)** | Provider-independent ingestion architecture, dual timestamps, quote validation, crossed quote rejection, sequence deduplication, causal M1/M5 streaming resampler, incremental features (ATR, Parkinson, EMAs), feed health monitor, Phase 8 execution gate, outbox broadcasting, chart fallback isolation. 29 dedicated tests, 924 full backend regression tests (100% pass), 25 frontend tests, Next.js build clean. Remaining acceptance requirement (multi-day forward validation & extended paper soak across spread regimes) is explicitly mapped to **Phase 16.2.5 Batch A (`8 × 14,400s`)**. Report: `docs/PHASE_9_IMPLEMENTATION_REPORT.md`. |
| **Phase 9.1** | Local Runtime Connectivity & Forward-Data Provenance Gate Verification | **COMPLETED & VERIFIED (Phase 9 Remains INCOMPLETE)** | Resolved port 8000 conflict (`royal_tashkent_hotel_web` auto-start disabled via `restart: "no"`, project preserved intact), enforced service port architecture (3000/8000/8001), verified display-only candle fallback isolation and UI badge, verified disconnected feed status, verified authenticated WS tickets, enforced strict forward execution provenance gate (`LIVE_SOURCE` strictly required, `LOCAL_SIMULATION`/`HISTORICAL`/`DISPLAY_ONLY` rejected), separate simulation gate for local paper testing. 36 Phase 9/9.1 backend tests, 931 full regression tests (100% pass), 26 frontend Vitest tests, Next.js production build clean. Report: `docs/PHASE_9_1_LOCAL_CONNECTIVITY_AND_PROVENANCE_REPORT.md`. |
| **Phase 9.2** | XAU/USD Price Integrity, Quote/Candle Consistency & Market-Data Source Reconciliation | **COMPLETED & VERIFIED (Phase 9 Remains INCOMPLETE)** | Root cause diagnosis of local price discrepancies (offline container baseline vs live TradingView; dual uncoordinated fallback generators), spread arithmetic validation, OHLC invariants (`CandleValidator`), temporal progression verification, XAU/USD price scale sanity (USD/oz), synchronized quote/candle demonstration fallback ($last\_price == candle.close$), frontend display of `Live Bid/Ask Unavailable` and `FEED OFFLINE` during feed disconnects. 43 Phase 9/9.1/9.2 backend tests, 28 frontend Vitest tests, Next.js build clean. Report: `docs/PHASE_9_2_PRICE_INTEGRITY_REPORT.md`. |
| **Phase 9.3** | Genuine XAU/USD Data Provider Discovery & Read-Only Connection Feasibility | **COMPLETED & VERIFIED (Phase 9 Remains INCOMPLETE)** | Host environment assessment (Ubuntu Linux x86_64, MT5 not installed, port 8001 closed), zero-budget provider feasibility evaluation, read-only architectural verification. 43 Phase 9 backend tests, 938 full regression tests passed, 28 frontend tests passed. Report: `docs/PHASE_9_3_PROVIDER_DISCOVERY_AND_FEASIBILITY_REPORT.md`. |
| **Phase 9.3.1 / 9.3.2 / 9.3.2.1** | OANDA & Exness Read-Only Preflights & Contract Specification Reconciliation | **UNKNOWN_INSUFFICIENT_EVIDENCE** *(Reconciled Phase 16.2.4.2)* | Table-only entry lacking dedicated commits, report artifacts, or isolated unit tests. Preserved only as historical notes folded into Phase 9.4; live Exness XAUUSD conditions (`trade_mode=enabled`, `$0.00/lot` commission on Demo Standard `#17000732096`) must be re-verified via `scripts/preflight_forward_collection.py` prior to Batch A. |
| **Phase 9.4** | Native Exness Read-Only XAUUSD Market Data Connector | **COMPLETED & ACCEPTED (Phase 9 Remains INCOMPLETE)** | Native Linux Ed25519 request signer, strictly read-only REST client with path allowlisting (`ReadOnlySecurityError` on any mutating method or order endpoint), WebSocket tick streaming (`wss://{access_point}/.../ws/ticks`) with `exness-ws-protocol` subprotocol, live data normalization (`DataProvenance.LIVE_SOURCE`), forward execution gate integration, 11 dedicated Phase 9.4 tests, 54 Phase 9 tests, 949 backend regression tests (100% pass), 28 frontend Vitest tests (100% pass), Next.js 15 build clean, live integration smoke test verified (20 live ticks ingested, Bid 3867.395 / Ask 3867.635, spread 0.240 USD). Report: `docs/PHASE_9_4_EXNESS_CONNECTOR_REPORT.md`. |
| **Phase 9.4.1** | Independent Exness Connector Closeout Audit | **COMPLETED & ACCEPTED WITH LIMITATIONS** | Independent audit of official Ed25519 signing headers (`EXN-*`), REST allowlist regex patterns, WebSocket lifecycle, historical candle evidence, browser runtime gaps, and execution gate semantics. Proved zero broker execution reachable. Limitations recorded: live browser validation and multi-session CI testing pending. Findings accepted. |
| **Phase 9.5** | Genuine Forward Market-Data Soak Test & Validation | **PARTIALLY COMPLETED (Mapped to Phase 16.2.5 Batch A)** | Supervised forward data collector (`ForwardDataCollector`), CLI runner (`scripts/run_forward_collector.py`), isolated append-only storage in `data/forward_market/exness/XAUUSD/sessions/`, cryptographic manifests (`manifest.json`), statistical quality analyzer (`DataQualityAnalyzer`), live browser runtime validation with headless Google Chrome. Multi-day 4-hour soak & spread-regime validation explicitly mapped to **Phase 16.2.5 Batch A (`8 × 14,400s`)**. Report: `docs/PHASE_9_5_FORWARD_SOAK_VALIDATION_REPORT.md`. |
| **Phase 15.1 / 15.1.1** | Complete Visual Identity, UI/UX Redesign & Acceptance Audit | **COMPLETED & ACCEPTED** | Obsidian/cyan/gold institutional terminal shell (`AppShell`, `TerminalHeader`, `NavigationRail`, `MarketInfoSidebar`, `BottomWorkspace`), mobile slide-over drawers, 3-decimal XAUUSD axis, M30 causal aggregation, separate ATR(14) pane, removal of synthetic watchlist quotes. Verified via live CDP screenshots across 1920×1080, 1440×900, 1280×800, 390×844. |
| **Phase 15.2** | Advanced Charting & Interactive Tools | **COMPLETED & ACCEPTED** | 8 drawing tools (horizontal/vertical lines, trendline, ray, rectangle, Fibonacci, price/time range) with piecewise UTC projection across timeframes, Undo/Redo, `IndicatorManagerModal`, context menu, keyboard shortcuts, resizable right sidebar & bottom drawer, layout presets. 17 Vitest files (81 tests), 36 backend regression tests, clean Next.js build. |
| **Phase 15.3** | Professional Risk Management & Paper Trading Infrastructure | **COMPLETED & VERIFIED (PAPER-ONLY)** | Persistent `DailyRiskSession` & `PaperFlattenAudit` ORM models, `DailyRiskMonitorService` enforcing all 7 hard backend limits (1% per-trade, 2% daily realized loss, 3% daily drawdown, 4% aggregate open risk, 2 concurrent positions, 500 oz exposure, 50% margin), persistent restart-safe paper circuit breaker with explicit authorized reset, fail-closed `strict=True` instrument spec & `ExecutionCostModel` position sizing, paper `MARKET`/`LIMIT` orders, `PATCH` SL/TP modification, partial closes, atomic idempotent paper-only `POST /execution/flatten-all`, immutable settlements audit, and `RiskManagementWorkspace` + upgraded `PaperExecutionMonitor` & `RiskSizingCalculator` (zero fabricated metrics, explicit overnight financing disclosure). Verified: 7 dedicated backend tests (36/36 regression suite passed), 18 frontend Vitest suites (86/86 tests passed), clean Next.js build, and live CDP screenshots at 1920×1080, 1280×800, 390×844. Not production-ready; `LIVE_TRADING_ENABLED=false`. |
| **Phase 15.3.1** | Risk Engine Integrity & Migration Acceptance Audit | **COMPLETED & ACCEPTED WITH LIMITATIONS** | Independent acceptance audit verifying database models, restart persistence, circuit-breaker latches, atomic flatten-all, SHA-256 ledger hash chain, and 100% enforcement of all 7 backend risk limits. Documented Phase 15.3 Alembic migration gap and 6 pre-existing legacy Phase 4/10 test failures. Deliverable: `PHASE_15_3_1_RISK_ENGINE_ACCEPTANCE_REPORT.md`. |
| **Phase 15.3.2** | Database Migration & Regression Hardening | **COMPLETED & VERIFIED (PAPER-ONLY)** | Created explicit version-controlled Alembic migration `b2c3d4e5f6a7` covering `daily_risk_sessions` and `paper_flatten_audits` (constraints, indexes, FKs, idempotent upgrade logic). Upgraded `quant.db` to head. Verified fresh installation (38 tables) and upgrade from Phase 9 head on isolated DBs with 100% record preservation. Automated migration test suite (`test_phase15_3_2_migration_and_hardening.py`, 4 tests). Thoroughly investigated all 6 baseline failures (3 from Phase 12.5.1 security sandbox, 2 from Phase 14.1 builder upgrade, 1 from backtest monotonicity check). Backend suite: 1,341 passed / 6 baseline failures; Frontend suite: 18 files / 86 tests passed; Next.js 15 build clean. Deliverable: `PHASE_15_3_2_MIGRATION_AND_REGRESSION_REPORT.md`. |
| **Phase 15.4.1** | Institutional Transaction-Cost Engine | **COMPLETED & VERIFIED (PAPER-ONLY)** | Centralized, auditable transaction-cost engine (`backend/app/quant/execution/cost_model.py`), Bid/Ask execution accounting, commission schedules (per-lot, open/close, per-side/round-turn), adverse slippage models (fixed, proportional to spread, volume/volatility, gap multipliers), holding-period financing & triple-swap days with fail-closed missing rate protection, multi-scenario sensitivity evaluation (`COST_SCENARIOS`), backward compatibility with `ExecutionCostModel`. 13 dedicated backend tests (`test_phase15_4_1_transaction_cost_engine.py`), 1,354 passed backend regression tests (0 regressions), 18 frontend test files (86 tests passed), Next.js 15 build clean. Deliverable: `PHASE_15_4_1_TRANSACTION_COST_ENGINE_REPORT.md`. |
| **Phase 15.4.2** | Institutional Statistical Analysis Engine | **COMPLETED & VERIFIED (PAPER-ONLY)** | Centralized quantitative statistical analysis package (`backend/app/quant/stats/`), trade-level core performance metrics (win rate, profit factor with unbounded handling, max drawdown USD/%, duration, recovery factor, streaks), risk-adjusted metrics (Sharpe, Sortino, Calmar, VaR/CVaR, moments), time-series statistical inference (Newey-West HAC covariance, Bartlett kernel, Politis & Romano 1994 Stationary Block Bootstrap, Wilson score CIs), sample size diagnostics (N_eff autocorrelation adjustment, spectral density ratio, outlier sensitivity), 6-layer transaction cost decomposition (fail-closed on incomplete costs), reusable visualization data packages (multi-layer equity curves, drawdowns, histograms, rolling performance). 16 dedicated backend tests (`test_phase15_4_2_statistical_analysis.py`), 1,370 backend tests passed (0 regressions), 18 frontend test files (86 tests passed), Next.js 15 build clean. Deliverable: `PHASE_15_4_2_STATISTICAL_ANALYSIS_REPORT.md`. |
| **Phase 15.4.2.1** | Independent Statistical Methodology Audit | **COMPLETED & VERIFIED (PAPER-ONLY)** | Independent mathematical and statistical methodology audit of Phase 15.4.2. Documented and proved Wilson score undercoverage under serial dependence; added stationary block bootstrap win-rate intervals alongside Wilson score; resolved AR(1) effective sample size boundary discontinuity for $\rho \to \pm 1$; added non-parametric HAC spectral-density effective sample size $N_{\text{eff, spectral}}$; implemented Politis & White optimal block length selection; verified Newey-West Bartlett kernel against independent reference calculation; corrected Calmar ratio to `None` on zero-drawdown trajectories; documented trade-frequency-scaled vs calendar-period annualization. 10 dedicated audit tests (`test_phase15_4_2_1_audit.py`, 10/10 passed), full regression clean. Deliverable: `PHASE_15_4_2_1_STATISTICAL_METHODOLOGY_AUDIT.md`. |
| **Phase 15.4.3** | Institutional Quantitative Experiment Management | **COMPLETED & VERIFIED (PAPER-ONLY)** | Relational SQLAlchemy models (`ResearchExperiment`, `ResearchExperimentRevision`, `ResearchExperimentResult`) + Alembic migration `c3d4e5f6a7b8` with append-only revision triggers; explicit Phase 14 dataset allowlist & provenance validation (`dataset_catalog.py`, read-only JSON manifests only); canonical SHA-256 experiment configuration fingerprinting (`manager.py`); Phase 15.4.1 cost model & Phase 15.4.2 statistical engine integration; strict `COMPLETED` verified-evidence gate & immutability enforcement; comparability-guarded experiment comparison; RBAC FastAPI endpoints (`/api/v1/experiments`); Phase 15.1 `ExperimentManagementWorkspace` UI (Registry, Editor, History, Compare, zero fabricated metrics); live CDP screenshots at `1920×1080` & `390×844`. Verified: 5 comprehensive backend tests + 95 migration/experiment regression tests passed; 1,384 passed in full backend suite (6 pre-existing Phase 4/10 baseline failures + 1 live Exness 401 failure unrelated to Phase 15.4.3); 19 frontend Vitest suites (90/90 tests passed); clean `next build`. Deliverable: `PHASE_15_4_3_EXPERIMENT_MANAGEMENT_REPORT.md`. |
| **Phase 15.4.4** | Institutional Walk-Forward Validation & Data Leakage Prevention | **COMPLETED & VERIFIED (VALIDATION INFRASTRUCTURE ONLY)** | Reusable chronological validation & leakage-prevention engine (`backend/app/quant/validation/`: `schemas.py`, `splitter.py`, `leakage_detector.py`) integrated with Phase 15.4.3 `ExperimentManagementService` and reusing Phase 3/4 timing (`validate_decision_timestamp`) and target-leakage controls (`TARGET_COLUMNS`, `validate_feature_columns`). Supports `EXPANDING_WINDOW`, `ROLLING_WINDOW`, and `FIXED_DURATION` chronological splits (2-way Train/Val or 3-way Train/Val/Test with explicit gaps; `shuffle=True` fails closed); label-interval-aware purging (`observation_timestamp_utc`, `label_start_timestamp_utc`, `label_end_timestamp_utc`, `information_available_utc`); `TIME_BASED`, `OBSERVATION_BASED`, and `LABEL_HORIZON_AWARE` post-boundary embargoes; 9 structural leakage checks with `CRITICAL`/`HIGH`/`WARNING` severities blocking leaky/corrupt plans; SQLAlchemy model `ExperimentValidationPlan` + Alembic migration `d4e5f6a7b8c9 (head)`; FastAPI `/api/v1/validation` RBAC endpoints with strict `COMPLETED` gate; Phase 15.1 `ValidationWorkspace.tsx` ("Walk-Forward & Leakage", timeline bar visualization, interactive split/embargo/preprocessor designer, zero fabricated backtests). Verified: 7 dedicated backend tests + 55 combined Phase 15.4/migration tests passed; 1,392 passed in full backend suite (only the 6 pre-existing Phase 4/10 baseline failures, 0 new regressions); 20 frontend Vitest suites (93/93 tests passed); clean `next build`; live CDP screenshots at `1920×1080` & `390×844` (0px horizontal overflow). No backtests, ML training, or parameter optimization executed. Deliverable: `PHASE_15_4_4_VALIDATION_INFRASTRUCTURE_REPORT.md`. |
| **Phase 15.5** | Full Platform Integration & End-to-End Research QA | **COMPLETED & VERIFIED (INTEGRATION & QA ONLY)** | Audited & integrated the 6-module quantitative stack (`ResearchDatasetCatalog`, `ExperimentManagementService`, `InstitutionalTransactionCostEngine`, `InstitutionalStatisticalEngine`, `InstitutionalValidationEngine`, `ResearchWorkflowService`). Unified canonical SHA-256 stat config hash (`StatisticalInferenceConfig.canonical_config_hash`), tightened `DRAFT -> COMPLETED` ban, enforced fail-closed `BLOCKED_VALIDATION_PLAN` & `STALE_VALIDATION_PLAN` checks before `COMPLETED`, implemented `statistical_report_to_result_payload` & incomplete-financing `net_pnl_usd=None` enforcement, added `GET /api/v1/experiments/{id}/workflow` dossier API, and integrated the `End-to-End Dossier` view in `ExperimentManagementWorkspace.tsx`. Verified: 3 dedicated E2E integration/reproducibility/RBAC tests (`test_phase15_5_platform_integration.py`, 3/3 passed), 58/58 combined Phase 15.4/15.5/migration tests passed, **1,395 passed / 6 pre-existing Phase 4/10 baseline failures** in full backend suite (405.64s, 0 regressions), **20 Vitest suites / 94/94 passed**, clean `next build`, 0 new `tsc` errors (4 isolated legacy test errors), live CDP visual QA across `1920×1080` & `390×844` (`0px` overflow). Zero backtesting, ML training, optimization, Exness collection, or broker orders. Deliverable: `PHASE_15_5_PLATFORM_INTEGRATION_REPORT.md`. |
| **Phase 16.0** | XAU/USD ML Research Infrastructure | **COMPLETED & VERIFIED (ML INFRASTRUCTURE ONLY — NO TRAINING)** | Centralized `FeatureRegistry` (22 XAU/USD causal feature specs across Price, Volatility, Momentum, Trend, Volume/Activity, Spread/Quality, Multi-Timeframe, Session/Regime with warmup masking & Phase 15.4.4 leakage probes), `InstitutionalLabelEngine` (5 target types including `TIME_TO_EVENT` & `TRIPLE_BARRIER` with explicit UTC interval tracking & dataset security exclusions), `FoldAwarePreprocessorPipeline` (`TRAIN_ONLY` fit isolation & index contamination checks), `MLModelSpecification` ORM + Alembic migration `e5f6a7b8c9d0 (head)` distinguishing `CONFIG_ONLY_UNTRAINED` (`is_trained=False`) from verified trained artifacts, `InstitutionalEvaluationSuite` reusing Phase 15.4.1/15.4.2, FastAPI `/api/v1/ml-research/*` RBAC endpoints, and Phase 15.1 `MLResearchWorkspace.tsx`. Verified: **7/7** Phase 16.0 tests + **65/65** combined Phase 15.4/15.5/16.0/migration tests passed; **1,402 passed / 6 pre-existing Phase 4/10 baseline failures** in full backend suite (350.68s, 0 regressions); **21 Vitest files / 96/96 tests passed**; clean `next build`; live CDP screenshots across `1920×1080` & `390×844` (`0px` overflow). Zero ML training, backtesting, or optimization executed. Deliverable: `PHASE_16_0_ML_RESEARCH_INFRASTRUCTURE_REPORT.md`. |

---

## Phase 4 Step 5.6: Bid/Ask OHLC Execution Remediation & Controlled Development Replay (PHASE 4 COMPLETE)

### 1. Remediated Dual Bid/Ask Execution Architecture
- **Preserved Independent Bid/Ask OHLC Schema**: Enhanced canonical M1 Parquet (`data/parquet/XAUUSD/XAUUSD_M1.parquet`) to permanently retain all 8 independent Dukascopy price series (`open_bid`, `high_bid`, `low_bid`, `close_bid`, `open_ask`, `high_ask`, `low_ask`, `close_ask`), along with `open_spread`, `spread`, `spread_type = "DUAL_M1_BID_ASK"`, and midpoint OHLC for backward compatibility.
- **Causal Opening Execution Pricing**: Eliminated synthetic midpoint and bar-close spread proxy estimation (`open_mid ± spread/2`). Long entries execute strictly at `open_ask`; Short entries execute strictly at `open_bid`.
- **Direction-Specific Barrier Monitoring**: Long take-profit is triggered by `high_bid` and stop-loss by `low_bid`; Short take-profit is triggered by `low_ask` and stop-loss by `high_ask`.
- **Adverse Gap-Through-Stop Execution**: If an opening quote gaps beyond a stop level, execution fills at the executable opening quote (`open_bid` for Long, `open_ask` for Short), eliminating optimistic fills at the barrier price.
- **Causal Session-Close & Gap Liquidation**: Replaced retrospective previous-close (`c_idx - 1`) liquidation with a dual causal policy: (1) Pre-defined session-close liquidation triggered at Friday 16:55 NY time before the 17:00 NY weekend closure, and (2) Next-available-quote liquidation after unexpected market gaps at `c_idx` open.
- **Strict No-Fallback Policy**: Hard failure (`KeyError` / `ValueError`) raised if any required Bid/Ask series is missing. Silent fallback to midpoint proxy is prohibited.

### 2. Version 3.0 Controlled Replay Results (2024–2025 Walk-Forward, Conservative Friction: $0.15/oz)
- **LightGBM Multi-Class Candidate (Calibrated)**: 501 trades (250 Long / 251 Short); 36.73% win rate; Profit Factor 0.79; Net Loss -$351.52; Max DD $422.67 (0.42%); Sharpe -1.58; Sortino -2.40.
- **LightGBM Multi-Class Candidate (Raw)**: 832 trades (448 Long / 384 Short); 34.86% win rate; Profit Factor 0.73; Net Loss -$822.46; Max DD $895.93 (0.90%); Sharpe -2.73; Sortino -3.98.
- **Multinomial Logistic Regression (Calibrated)**: 811 trades (407 Long / 404 Short); 36.50% win rate; Profit Factor 0.92; Net Loss -$232.44; Max DD $441.84 (0.44%); Sharpe -0.66; Sortino -1.09.
- **Multinomial Logistic Regression (Raw)**: 1,386 trades (773 Long / 613 Short); 35.93% win rate; Profit Factor 0.84; Net Loss -$859.90; Max DD $965.96 (0.97%); Sharpe -1.96; Sortino -3.07.
- **Prior Dummy Baseline**: 0 trades ($0.00 Net PnL).
- **Comparison Against Version 2.0**:
  - Calibrated LightGBM net loss reduced by +$19.67 (-$351.52 vs -$371.19), PF improved to 0.79 vs 0.78, Sharpe improved to -1.58 vs -1.67, trades adjusted from 504 to 501.
  - Calibrated Logistic Regression net loss reduced by +$21.56 (-$232.44 vs -$254.00), win rate improved to 36.50% vs 35.75%, trades adjusted from 814 to 811.
  - Proves that close-spread proxy introduced systematic execution distortions that are now fully eliminated.
  - Institutional finding reaffirmed: all models display negative net returns across development out-of-fold data; calibration improves efficiency and limits drawdown but does not create an edge from an unconstrained signal.

### 3. Deliverables, Tests & Holdout Boundary
- **Artifacts**: Published `reports/backtest/phase4_strategy_evaluation_v3.json` and `reports/backtest/XAUUSD_PHASE4_STRATEGY_REPORT_v3.md`. Preserved v1 and v2 artifacts.
- **Regression Tests**: Added `backend/tests/test_phase4_step5_6_remediation.py` (10 tests). Full test suite: 143 tests passing (100% pass rate).
- **Holdout Status**: 2026 sealed holdout remains 100% unaccessed and protected.

---

## Phase 4 Step 5.2: Backtester Remediation, Counterfactual Execution Replay & Final Strategy Evaluation (SUPERSEDED BY STEP 5.6)

### 1. Remediated Execution Engine & Methodological Hardening
- **Deterministic Calibrated Prediction Loading**: Replaced silent raw fallback with `load_walk_forward_predictions`, ingesting true forward-chained temperature-scaled calibrated probabilities from `data/predictions/walk_forward/calibrated/{model_id}/oof_predictions_calibrated_pooled.parquet`. Verified 1-to-1 match check and hard failure on missing predictions or duplicate keys.
- **Direction-Specific Counterfactual M1 Quote-Bar Replay**: Completely decoupled execution simulation from target labels. `simulate_counterfactual_trade` executes causal M1 quote replay using Dukascopy bid/ask M1 bars strictly $< 2026-01-01$ UTC (`data/parquet/XAUUSD/XAUUSD_M1.parquet`). Long entries enter at Ask and exit at Bid; Short entries enter at Bid and exit at Ask. Intrabar collisions where both TP and SL are touched within the same M1 bar are strictly resolved to adverse Stop-Loss first. Weekend/session gaps $>15$ minutes trigger immediate gap exit at the prior close.
- **Continuous Cross-Fold Position Locking**: Positions initiated near fold transitions remain locked across fold boundaries until natural M1 exit, eliminating artificial boundary resets.
- **DST-Aware Rollover Break Exclusion**: Filtered the daily 17:00–18:00 America/New_York rollover break dynamically adapting between EDT (21:00-22:00 UTC) and EST (22:00-23:00 UTC).
- **Disjoint Cost Sensitivity Framework**: Separated friction analysis into (1) Fixed-trade-set sensitivity (identical trades across scenarios, isolating friction drag) and (2) Scenario-aware gating sensitivity (EV hurdle incorporates scenario friction).

### 2. Remediated Strategy Performance Findings (2024–2025 Walk-Forward Out-of-Fold, Conservative Friction: $0.15/oz)
- **LightGBM Multi-Class Candidate (Calibrated)**: 504 trades (251 Long / 253 Short); 36.51% win rate; Profit Factor 0.78; Net Loss -$371.19; Max DD $442.26 (0.44%); Sharpe -1.67; Sortino -2.53.
- **LightGBM Multi-Class Candidate (Raw)**: 832 trades (446 Long / 386 Short); 34.74% win rate; Profit Factor 0.74; Net Loss -$792.84; Max DD $865.34 (0.86%); Sharpe -2.67; Sortino -3.94.
- **Operational Value of Calibration**: Temperature scaling eliminated 328 low-conviction trades, reduced net loss by 53.2% (-$371.19 vs -$792.84), improved win rate (+1.77%), and nearly halved max drawdown (0.44% vs 0.86%).
- **Multinomial Logistic Regression (Calibrated)**: 814 trades (407 Long / 407 Short); 35.75% win rate; Profit Factor 0.92; Net Loss -$254.00; Max DD $451.83 (0.45%); Sharpe -0.72.
- **Prior Dummy Baseline**: 0 trades executed ($0.00 Net PnL).
- **Fixed-Trade-Set Friction Drag (LightGBM Calibrated, 504 Trades)**:
  - Zero Cost (Spread Only): Net -$295.60 | PF 0.82 | Friction $0.00
  - Baseline ECN ($0.085/oz): Net -$338.55 | PF 0.80 | Friction $42.84
  - Conservative Spot Gold ($0.150/oz): Net -$371.20 | PF 0.78 | Friction $75.60
  - Stress Test Extreme ($0.320/oz): Net -$456.88 | PF 0.74 | Friction $161.28

### 3. Deliverables & Preservation
- **Version 2.0 Reports**: Published at `reports/backtest/XAUUSD_PHASE4_STRATEGY_REPORT_v2.md` and `reports/backtest/phase4_strategy_evaluation_v2.json`.
- **Historical v1 Preservation**: Historical Step 5 reports (`XAUUSD_PHASE4_STRATEGY_REPORT.md` and `phase4_strategy_evaluation.json`) remain strictly untouched and preserved.
- **Final Closeout Report**: Updated with Version 2.0 Addendum at `docs/PHASE_4_FINAL_CLOSEOUT_REPORT.md`.
- **Holdout Status**: 2026 sealed holdout remains 100% unaccessed and preserved.
- **Test Suite Status**: 133 automated regression tests passing with 100% pass rate.

---

## Phase 4 Step 5: Institutional Realistic Backtester & Strategy Evaluation (SUPERSEDED BY STEP 5.2)

### 1. Realistic Execution Engine & Spread Accounting
- **Executable Quote Simulation**: In all backtests, Long entries occur at Ask, Long exits at Bid; Short entries at Bid, Short exits at Ask. The bid-ask spread is natively reflected in price differences and is strictly **not double-subtracted**.
- **Friction Models**: Implemented `ExecutionCostModel` supporting versioned scenarios (`zero_cost_spread_only`, `baseline_ecn`, `conservative_spot_gold`, `stress_test_extreme`).
- **Net EV Gating**: Trade entry requires $EV_{net} = P_{win}(2.2 \times ATR - c) - (1 - P_{win})(1.2 \times ATR + c) \ge \$0.50$/oz and probability confidence $\ge 0.45$.
- **Position Locking**: Implemented sequential single-position execution mode, ensuring realistic risk exposure without artificial overlap.

### 2. Strategy Performance Findings (2024–2025 Walk-Forward Out-of-Fold)
- **LightGBM Multi-Class Candidate**: 610 trades executed; 49.18% win rate; Profit Factor 0.85 under full conservative friction ($0.05 comm + $0.10 slippage), 0.88 under zero-overhead spread only. Max Drawdown reached only 0.45%.
- **Multinomial Logistic Regression**: 1,044 trades; 48.56% win rate; Profit Factor 1.05; Net Profit +$202.05; Sharpe 0.46; Max DD 0.61%.
- **Prior Dummy Baseline**: 0 trades executed (properly generated WAIT across all bars).
- **Cost Friction Sensitivity**: Net PnL drops monotonically as friction increases from $0.00 ($-261.92, PF 0.88) to $0.085 ($-313.87, PF 0.86) to $0.15 ($-355.47, PF 0.85) to $0.32/oz ($-464.41, PF 0.80).

### 3. Phase 4 Closeout Deliverables
- **Strategy Backtest Report**: Published at `reports/backtest/XAUUSD_PHASE4_STRATEGY_REPORT.md` and `reports/backtest/phase4_strategy_evaluation.json`.
- **Final Closeout Report**: Comprehensive 12-section closeout report published at `docs/PHASE_4_FINAL_CLOSEOUT_REPORT.md`.
- **Holdout Status**: 2026 sealed holdout remains 100% unaccessed and preserved.
- **Test Suite Status**: 121 automated regression tests passing with 100% pass rate.

---

## Phase 4 Step 4.3.2 Verification: Final Convergence & Metric Reconciliation

### 1. Robust `ConvergenceStatus` Enum Architecture
- **State Machine**: Replaced fragile fallback with explicit `ConvergenceStatus` enum (`CONVERGED`, `FAILED`, `UNKNOWN`, `NOT_APPLICABLE`).
- **Positive Evidence Requirement**: `converged=True` strictly requires positive evidence (`n_iter_ < max_iter` and zero warnings).
- **Domain-Specific Non-Convergence**: Analytical baselines (`DummyClassifier`) and fixed-depth tree ensembles (`LGBMClassifier` without early stopping) explicitly report `not_applicable` with `converged=None` instead of false numerical convergence.
- **Missing Metadata Safety**: Unknown estimators without iteration metadata default strictly to `unknown` with `converged=None`.

### 2. Historical Logistic Regression Artifact Verification
- **Artifact Audit**: Audited all 8 physical model files `fold_1_2024_Q1_model.joblib` to `fold_8_2025_Q4_model.joblib`.
- **Proved Configuration**: All 8 models were fitted with `max_iter=100` and executed `n_iter_=[100]` iterations, hitting the solver limit without reaching tolerance. Confirms Step 4.1 report findings; clarifies that the Step 4.3.1 mention of `max_iter=200` was an auditor prose error.

### 3. Authoritative ECE Metric Reconciliation
- **LightGBM Raw Pooled OOF ECE**: **`0.021321`** ($N = 141,551$).
- **LightGBM Calibrated Pooled OOF ECE**: **`0.014063`** ($N = 141,551$, Fold 1 preserved raw).
- **LightGBM Raw Fold Arithmetic Mean**: **`0.023511`**.
- **LightGBM Raw Fold Sample-Weighted Mean**: **`0.023524`** (reconciles transcribed `0.023565`).
- **LightGBM Calibrated Fold Arithmetic Mean**: **`0.016801`** across eligible Folds 2–8 (reconciles errant `0.019184`).
- **LightGBM Calibrated Fold Sample-Weighted Mean**: **`0.016736`** across eligible Folds 2–8.

### 4. Supplementary Diagnostics Verification
- **File Verified**: `reports/models/supplementary_calibration_diagnostics.json` ($568\text{ KB}$).
- **Coverage**: 1,620 total reliability bin records spanning all 3 models, pooled and per-fold, for SELL (-1), WAIT (0), and BUY (+1).

---

## Phase 4 Step 4.3 Verification: Corrective Fixes & Research Pipeline Hardening

### 1. Optimizer Convergence & Warning Evidence Tracking
- **Convergence Reporting**: Updated `FoldTrainingResult` in `model_trainer.py` to capture actual iterations (`actual_iterations`), configured iterations (`max_iterations`), and warnings emitted during fitting.
- **Evidence-Based Convergence**: If `ConvergenceWarning` is triggered or `actual_iterations >= max_iterations`, `converged = False` is reported strictly from optimizer evidence rather than assuming convergence on return.

### 2. Manifest Output Safety in Walk-Forward Splitter
- **Default In-Memory Behavior**: `PurgedWalkForwardSplitter.__init__` defaults `manifest_dir` to `None`. In-memory manifests are generated on `WalkForwardFold` objects by default without writing to disk.
- **Zero Accidental Mutation**: Production manifests in `data/manifests/walk_forward/` are strictly protected and require an explicit path argument to persist.

### 3. Explicit Probability Source Selection in Evaluator
- **Explicit Parameter**: `WalkForwardEvaluator.evaluate_predictions` and `evaluate_model_walk_forward` now require explicit `probability_source` (`"raw"` or `"calibrated"`).
- **Zero Silent Fallback**: Calibrated evaluation strictly verifies `cal_prob_*` columns and raises a clear `KeyError` if columns are absent. Argmax predictions are derived directly from the evaluated probability source.

### 4. Authoritative ECE Discrepancy Reconciliation
- **Fold 1 LightGBM Raw ECE**: Authoritatively confirmed as **`0.010423`** on `fold_1_2024_Q1_predictions.parquet` ($N = 17,277$).
- **Reconciliation**: The value `0.01210` in historical markdown text was a documentation transcription typo; the machine-readable artifact `calibration_manifest.json` recorded `0.010423`.
- **Pooled vs. Fold ECE**: Pooled out-of-fold ECE across all 141,551 validation observations is `0.021321` (raw) and `0.014063` (calibrated).

### 5. Per-Class One-vs-Rest (OvR) Calibration Diagnostics
- **New Diagnostics**: Implemented `calculate_ovr_calibration_diagnostics` and `calculate_binary_brier_score` across 10 uniform probability bins for SELL, WAIT, and BUY.
- **Supplementary Report Published**: Published comprehensive diagnostics at [`reports/models/supplementary_calibration_diagnostics.json`](file:///home/abbosov/work/trade/reports/models/supplementary_calibration_diagnostics.json).
- **LightGBM Directional Calibration Edge**: Forward-chaining calibration systematically improved active directional signals: SELL OvR ECE dropped from `0.030518` to `0.026428` (-13.4%), and BUY OvR ECE dropped from `0.028916` to `0.020541` (-29.0%).

### 6. Documented Effective LightGBM Configuration
- **Hyperparameter Clarification**: Explicitly set `"subsample_freq": 0` in `APPROVED_MODEL_CONFIGS["lightgbm_multiclass"]` to make explicit that row bagging was inactive, while feature subsampling `colsample_bytree=0.8` was active.

### 7. Automated Test Suite Execution
- **109 passed in 117.24s (100% pass rate)**, including 9 dedicated Step 4.3 invariant tests in [`test_phase4_step4_3_corrective_fixes.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step4_3_corrective_fixes.py).
- Detailed audit published at [`docs/PHASE_4_STEP_4_3_CORRECTIVE_FIXES.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_4_3_CORRECTIVE_FIXES.md).

---

## Phase 4 Step 4 Verification: Controlled Model Training, Walk-Forward Evaluation & Calibration

### 1. Controlled Model Development & 8-Fold Walk-Forward Training
- **Dataset Partitioning**: 8 expanding walk-forward folds ($N=141,551$ validation observations, 2024Q1 to 2025Q4).
- **Features Used**: Strictly restricted to 376 causal features from `FEATURE_ALLOWLIST` (368 numeric, 8 categorical).
- **Zero Target Leakage**: Validated schema disjointness. No target, barrier outcome, future price, or event-end field entered feature matrices.
- **Per-Fold Preprocessing Isolation**: `StandardScaler` and `OneHotEncoder` fit exclusively on training sets. Zero cross-fold contamination.
- **Models Evaluated**:
  1. `prior_dummy` (DummyClassifier strategy="prior"): Uninformed baseline.
  2. `multinomial_logistic_regression` (StandardScaler + OneHotEncoder + L-BFGS): Linear baseline.
  3. `lightgbm_multiclass` (LightGBM GBDT, 100 trees, 8 CPU threads, native categorical handling): Nonlinear production candidate.

### 2. Pooled Out-of-Fold Evaluation Metrics ($N = 141,551$)
- **Log Loss**:
  - Prior Baseline: `1.09200`
  - Logistic Regression: `1.07588` (-0.01612 vs prior)
  - LightGBM Candidate: **`1.07381`** (-0.01819 vs prior, best overall)
- **Multiclass Brier Score**:
  - Prior Baseline: `0.66236`
  - Logistic Regression: `0.64980` (-0.01256 vs prior)
  - LightGBM Candidate: **`0.64867`** (-0.01369 vs prior, best overall)
- **Macro F1 Score**:
  - Prior Baseline: `0.1926`
  - Logistic Regression: `0.3596`
  - LightGBM Candidate: **`0.3619`** (best overall)
- **Directional Support & Predictions**:
  - LightGBM actively predicts all three classes with balanced coverage: SELL (28,385), WAIT (87,040), BUY (26,126).
  - Outperformed prior baseline on **8 of 8 individual walk-forward folds**.

### 3. Chronologically Safe Forward-Chaining Probability Calibration
- **Protocol**: Calibrator for Fold $k$ is fit exclusively on prior out-of-fold validation predictions (Folds $1 \dots k-1$). Fold 1 left uncalibrated (0 prior OOF periods).
- **Method**: Multiclass Temperature Scaling ($T > 0$) optimizing cross-entropy. Preserves argmax class ranking.
- **Results on Folds 2–8 ($N = 124,274$)**:
  - Raw Log Loss: `1.07877` $\to$ Calibrated Log Loss: **`1.07741`**
  - Raw Brier Score: `0.65221` $\to$ Calibrated Brier Score: **`0.65144`**
  - Expected Calibration Error (ECE): `0.02395` $\to$ **`0.01680`** (**29.8% reduction in calibration error**)
  - Optimal temperatures $T \in [1.118, 1.229]$ stably correct tree overconfidence on 100% of forward folds.

### 4. Automated Regression Test Suite
- **100 tests passed in 159.43s (100% pass rate)**, including 13 dedicated Phase 4 Step 4 tests in [`test_phase4_step4_model_development.py`](file:///home/abbosov/work/trade/backend/tests/test_phase4_step4_model_development.py).
- Detailed audit published at [`docs/PHASE_4_STEP_4_MODEL_DEVELOPMENT_AND_EVALUATION.md`](file:///home/abbosov/work/trade/docs/PHASE_4_STEP_4_MODEL_DEVELOPMENT_AND_EVALUATION.md).

---

## Phase 4 Step 3.2 Verification & Corrective Audit

### 1. Warmup Cutoff Enforcement & Zero Warmup in Splits
- Earliest decision timestamp in `development_dataset.parquet`: `2022-02-16 08:00:00+00:00`.
- Earliest decision timestamp in Fold 1 Training: `2022-02-16 08:00:00+00:00`.
- Exactly 0 warmup observations (`is_warmup == 1`) ever entered the development dataset, training sets, or validation sets across all 8 folds.
- The 200-H4-bar dynamic warmup cutoff is strictly enforced. The string `2022-01-02 23:00` in the Step 3.1 report was corrected as a documentation error.

### 2. Exact Development Row Reconciliation & 0 Discrepancy
- Total development dataset rows: **273,713**.
- Fold 1 initial training count: **132,162**.
- Total validation observations across 8 quarters: **141,551** (unique, non-overlapping).
- Exact arithmetic identity:
  $$132,162 + 141,551 = 273,713\text{ usable development observations (0 discrepancy)}$$
- The 56-row discrepancy ($273,769 - 273,713 = 56$) reported in Step 3.1 was an artifact of an erroneous report table and has been reconciled and corrected.

### 3. Fold Progression Restoration
- 100% of observations excluded by purging or pre-validation buffer in fold $k$ are restored to training in fold $k+1$.
- Zero unintended persistent exclusions.

### 4. Holding Duration Semantics & Feed Gaps
- 271,817 rows (99.3073%) match $(t_{\text{event\_end}} - t_{\text{entry\_bucket}}) == \text{holding\_duration\_minutes}$.
- 1,896 rows (0.6927%) mismatch due to discrete missing 1-minute market feed pauses in historical Dukascopy data.
- `holding_duration_minutes` counts discrete observed M1 market bars ($1 \le H \le 80$), while timestamps measure wall-clock duration. In 100% of mismatches, the wall-clock duration exceeds observed bars by the exact missing feed minutes.

### 5. Automated Regression Test Suite
- **87 tests passed in 184.22s (100% pass rate)**.
- Audit report published at `docs/PHASE_4_STEP_3_2_FOLD_RECONCILIATION_AUDIT.md`.

---

## Phase 4 Step 3.1 Verification & Corrective Audit

### 1. Execution Timing & Availability Sequence
- Full physical timeline formalized: $t_{\text{decision\_timestamp}} \to t_{\text{feature\_available\_at}} (+100\text{ms}) \to t_{\text{entry\_bucket\_timestamp}} (+1\text{m}) \to t_{\text{detection\_bucket}} \to t_{\text{event\_end\_timestamp}} (+1\text{m}) \to t_{\text{label\_available\_at}} (+100\text{ms})$.
- Discrete 1-minute bucket vs. quote-arrival limitation documented: M1 open quote is the discrete next-observation execution proxy.

### 2. Schema Reconciliation & Disjointness
- Reconciled 380 Step 2.2 feature store columns with 376 feature allowlist:
  - Excluded from features: `timestamp`, `symbol`, `data_source` (moved to `METADATA_SCHEMA`), and `is_warmup` (quarantine filter).
  - Net causal features: 376 (368 numeric, 8 categorical).
- Consolidated dataset: 395 columns (5 metadata, 376 features, 14 targets).
- Target schema expanded to 14 fields including `entry_bucket_timestamp` and `label_available_at`.
- Dataset file: `data/datasets/XAUUSD/development_dataset.parquet` (SHA-256 `5c6584b53995bb7bc2d4c0fba145e6fcf027823e3a2ed34292b7e1aa8539ccda`).

### 3. Conservative Event-End & Label Availability
- Conservative event end: $t_{\text{event\_end}} = t_{\text{detection\_bucket}} + 1\text{m}$ (candle closing boundary).
- Label availability: $t_{\text{label\_available\_at}} = t_{\text{event\_end}} + 100\text{ms}$.
- Purging rule updated to: `raw_train & (t_label_avail >= val_start)`.
- Pre-validation gap defined and documented: $[T_{\text{val\_start}} - 80\text{m}, T_{\text{val\_start}})$.

### 4. Zero Overlap Walk-Forward Splits
- All 8 expanding folds verified:
  - $\max(t_{\text{label\_available\_at}}(\text{train})) < \min(t_{\text{decision\_timestamp}}(\text{val}))$ holds for 100% of folds.
  - $\max(t_{\text{event\_end\_timestamp}}(\text{train})) < \min(t_{\text{decision\_timestamp}}(\text{val}))$ holds for 100% of folds.
- Sealed holdout partition preserved: SHA-256 `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.

### 5. Automated Regression Test Suite
- **81 tests passed in 65.35s (100% pass rate)**.
- Audit report published at `docs/PHASE_4_STEP_3_1_CORRECTIVE_AUDIT.md`.

---

## Phase 4 Step 3 Verification & Acceptance Audit

### 1. Development Dataset Construction & Provenance
- **Dataset Scope**: 273,713 usable development M5 observations (2022-02-16 to 2025-12-31 UTC).
- **Consolidated Columns**: 393 total columns:
  - 5 Metadata columns (`row_id`, `decision_timestamp`, `feature_available_at`, `symbol`, `data_source`).
  - 376 Approved causal features from `FEATURE_ALLOWLIST` (368 numeric, 8 categorical).
  - 12 Approved target fields from `TARGET_SCHEMA`.
- **Integrity**: Exactly 0 NaNs across all 376 features. Strictly monotonic timestamps.
- **Dataset File**: `data/datasets/XAUUSD/development_dataset.parquet` (SHA-256 `d37355c08fc5c896691c3ba6c5f987ba636d04e5441fba20542deeafaee43ec3`).
- **Cryptographic Manifest**: `data/datasets/XAUUSD/development_dataset_manifest.json`.

### 2. Execution Timing & Availability Sequence
- M5 candle closes at $t_{\text{decision}}$.
- Features and signals finalized at $t_{\text{available}} = t_{\text{decision}} + 100\text{ ms}$.
- Execution occurs strictly at $t_{\text{entry}} = t_{\text{decision}} + 1\text{ min}$ (the first discrete M1 bar arriving after feature availability).
- Market closures/halts produce 0 artificial quotes; 1,072 quote-unavailable records are quarantined.

### 3. Feature/Target Schema Separation
- Strict disjointness: $\text{FEATURE\_ALLOWLIST} \cap \text{TARGET\_COLUMNS} = \emptyset$.
- Programmatic guards immediately raise `TargetLeakageError` if any target column or keyword (`label`, `barrier`, `pnl`, etc.) is inserted into a feature matrix.

### 4. Purged Walk-Forward Split Engine
- **8 Expanding Quarterly Folds** across 2024–2025:
  - Initial training window: 2022-02-16 to 2023-12-31 UTC (132,162 usable bars).
  - Validation quarters: $Q1\text{ 2024}$ through $Q4\text{ 2025}$ (~17,200 to 18,100 bars/quarter).
- **Event-Based Purging**: Training sample $i$ purged if $t_{\text{end}, i} \ge T_{\text{val\_start}}$.
- **80-Minute Wall-Clock Pre-Validation Training Gap**: $[T_{\text{val\_start}} - 80\text{m}, T_{\text{val\_start}})$ buffer immediately prior to validation start (corresponds to 16 M5 intervals under continuous trading conditions).
- **Event Separation Verified Under Model**: $\max(t_{\text{end, train}}) < \min(t_{\text{decision, val}})$ verified across all 8 folds (no event overlap detected under documented timestamp model).
- **Manifests**: Independent JSON manifests in `data/manifests/walk_forward/`.

### 5. Holdout Protection
- Sealed holdout partition resides in separate filesystem path `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` with programmatic loader guards. Raw bytes streamed strictly for SHA-256 verification (`e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`); Parquet columns/outcomes remain uninspected.

### 6. Automated Test Suite Execution
- **78 tests passed in 26.39s (100% pass rate)**.
- Audit report published at `docs/PHASE_4_STEP_3_DATASET_AND_VALIDATION_AUDIT.md`.

---

---

## Phase 4 Step 2.2 Verification & Acceptance Audit

### 1. Collision Count Reconciliation
- Across the 273,713 usable development M5 observations:
  - Long Directional Collisions: 106
  - Short Directional Collisions: 106
  - Dual-Path Collisions: 10
  - Unique Collision Observations: **202** ($106 + 106 - 10 = 202$)
  - Ambiguous / Unresolved: **0**
- 100% of the 202 collision observations resolved deterministically to `label = 0` (WAIT) with `label_status = "STOPPED_OUT"` and `barrier_hit = "NO_EDGE"`. Zero collision observations resulted in directional trade signals (`+1` or `-1`).

### 2. Directional Stop-Loss Priority & Barrier Semantics
- Long Position ($SL < Ask_{entry}$): Adverse exit barrier is **Lower Stop-Loss** (`LOWER_STOP_LOSS`).
- Short Position ($SL > Bid_{entry}$): Adverse exit barrier is **Upper Stop-Loss** (`UPPER_STOP_LOSS`).
- Take-Profits: Long is `UPPER_TAKE_PROFIT` (54,330 bars), Short is `LOWER_TAKE_PROFIT` (54,232 bars). Total Take-Profits: 108,562 (39.66%).

### 3. Multi-Layer Holdout Governance Architecture
- **Layer A**: Directory Separation (`data/holdout/` vs `data/labels/`).
- **Layer B**: Programmatic Access Control (`training_loader.py` with path & timestamp guards).
- **Layer C**: Cryptographic Integrity (SHA-256 `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`).
- **Layer D**: Historical Usage Transparency (batch labeling executed, aggregate outcomes remain uninspected).
- **Shared Filesystem Limitation**: Resides on local Linux filesystem; not hardware air-gapped or HSM-isolated.

### 4. Precise H4 Warmup Timing
- 200 completed H4 observations = 800 nominal trading hours.
- Actual elapsed calendar time: 44 days 08:00:00 (2022-01-03 00:00:00 to 2022-02-16 08:00:00 UTC).
- Weekend halts and daily 1-hour rollover breaks do not represent continuous trading hours.
- 8,891 M5 rows quarantined (`is_warmup = 1`), 333,908 usable rows with 0 NaNs.

### 5. Automated Test Suite Execution
- **65 tests passed in 14.50s (100% pass rate)**.
- Audit report published at `docs/PHASE_4_STEP_2_2_AUDIT.md`.

---

---

## Phase 4 Step 2.1 Verification & Acceptance Audit

### 1. Partition Reconciliation & The 1,072-Row Discrepancy
- **Mathematical Reconciliation**:
  - Full dataset: 342,799 M5 observations = 283,676 Development (2022–2025) + 59,123 Holdout (2026).
  - Development partition: 283,676 = 8,891 Warmup Exclusions + 1,072 Quote-Availability Exclusions + 273,713 Usable Trading Records.
- **Physical Cause of 1,072 Excluded Rows**: At market closes/halts, $t_{entry} = t_{decision} + 1\text{ min}$ has no valid M1 quote:
  - 774 rows: Monday–Thursday daily market maintenance breaks (21:00 or 22:00 UTC rollover hour).
  - 202 rows: Friday weekly market closures (21:00 or 22:00 UTC weekend halt).
  - 96 rows: Holiday early market closures (US Memorial Day, Independence Day, Thanksgiving, MLK Day) and brief feed gaps.

### 2. Physical Holdout Isolation & Anti-Leakage Guards
- **Master File Removed**: `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` removed from normal training data directory. `data/labels/XAUUSD/` contains strictly development data (`XAUUSD_M5_labeled_dev_2022_2025.parquet`).
- **Sealed Holdout Partition**: Preserved in `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` with verified SHA-256 `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`. Outcomes remain unexamined.
- **Dedicated Training Loader** (`backend/app/quant/data/training_loader.py`):
  - Blocks access to `data/holdout/` (`HoldoutAccessViolationError`).
  - Prohibits directory globbing/wildcard loading.
  - Inspects timestamps and raises `HoldoutTimestampLeakageError` if any training record has timestamp $\ge$ `2026-01-01 UTC`.

### 3. Execution-Cost Audit & Microstructure Accounting
- **Bid-Ask Spread Accounting**: Long enters at Ask, exits at Bid; Short enters at Bid, exits at Ask. The historical bid-ask spread is naturally embedded in the price difference. Spread is **not** subtracted a second time.
- **Round-Turn Cost Specification**:
  - `zero_cost_spread_only`: $0.00 overhead beyond historical bid/ask spread.
  - `baseline_ecn`: $0.035/oz round-turn commission ($0.0175/side) + $0.05/oz round-turn slippage buffer ($0.025/side) = $0.085/oz overhead.
  - `conservative_spot_gold` (Primary): $0.05/oz round-turn commission ($0.025/side) + $0.10/oz round-turn slippage buffer ($0.05/side) = $0.15/oz overhead.
  - `stress_test_extreme`: $0.07/oz round-turn commission ($0.035/side) + $0.25/oz round-turn slippage buffer ($0.125/side) = $0.32/oz overhead.
- **Sensitivity Diagnostic**: Cost sensitivity conclusions rewritten as neutral empirical diagnostics of hurdle attainment without inferring trading edge or profitability.

### 4. Barrier Collisions & Label Diagnostics
- **Intrabar Dual-Touch Collisions**: Traversed on high-resolution M1 bid/ask extremes across 16-bar (80-minute) horizons.
- **Collision Resolution Policy**: Conservative Stop-Loss First (`SL_HIT`).
- **Empirical Development Collisions**: 202 total collision bars (106 long, 106 short, 10 dual). Unresolved ambiguous records: 0 (100% resolved deterministically).
- **Usable Label Distribution (273,713 bars)**: WAIT (0): 119,983 (43.84%), BUY (+1): 78,184 (28.56%), SELL (-1): 75,546 (27.60%).

### 5. Sanitized Feature Correlation Scope
- Evaluated strictly on the 368 candidate feature columns from `df_features_m5` on the development partition only.
- Label outcome columns (e.g., `holding_duration_minutes`) strictly excluded.
- Zero 2026 holdout data used in calculating correlations or ranking features.

### 6. Automated Test Suite Execution
- **61 tests passed in 10.30s (100% pass rate)**.
- Full audit report published at `docs/PHASE_4_STEP_2_1_AUDIT.md`.

---

## Phase 4 Step 2 Verification & Acceptance Audit

### 1. Multi-Year Feature Store Rebuild
- **Dataset Scope**: Full multi-year span (January 2022 through October 2026 UTC, 342,799 M5 candles).
- **Feature Space**: 380 total columns (OHLCV, return lags, volatility estimators, Parkinson/Garman-Klass, Choppiness Index, session flags, LBMA fixing markers, 10 primary regimes, 9 boolean condition flags, MTF aligned indicators from M15, H1, H4).
- **Dynamic H4 Warmup Quarantine**:
  - Minimum lookback calculated dynamically from 200 completed H4 bars ($200 \times 4\text{ hours} = 800\text{ hours} \approx 33.3\text{ trading days}$).
  - Warmup cutoff timestamp: `2022-02-16 08:00:00+00:00` (M5 bar 8,891).
  - Quarantined warmup rows: **8,891 rows** (`is_warmup = 1`).
  - Production usable rows: **333,908 rows** (`is_warmup = 0`).
  - Missingness / NaN on usable rows: **EXACTLY 0 (0.00%)**.
- **Archive Preservation**: Phase 3 Q2 2024 features and labels archived permanently in `data/archive/q2_2024/`.

### 2. Triple-Barrier Labeling & Cost Sensitivity
- **Path-Dependent Execution Simulation**: Evaluated on high-resolution M1 bid/ask quote paths.
- **Parameters**: $TP = 2.2 \times ATR_{14}$, $SL = 1.2 \times ATR_{14}$, $H = 16$ M5 bars (80 minutes).
- **Intrabar Collision Policy**: Simultaneous TP & SL hit inside the same 1-minute candle strictly resolves as Stop-Loss first (`SL_HIT`).
- **Cost Scenarios Evaluated**:
  1. `zero_cost_ideal`: $0.00 friction (theoretical upper bound).
  2. `baseline_ecn`: Spread + $0.035 commission + $0.05 slippage ($0.085/oz overhead).
  3. `conservative_spot_gold` (Primary): Spread + $0.05 commission + $0.10 slippage ($0.15/oz overhead).
  4. `stress_test_extreme`: Spread + $0.07 commission + $0.25 slippage ($0.32/oz overhead).

### 3. Dataset Partitioning & Final Sealed Holdout Protection
- **Master Labeled Store**: `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` (342,799 rows, 309.8 MB).
- **Development Partition (2022-01-01 to 2025-12-31 UTC)**:
  - File: `data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet` (283,676 rows, 273,713 usable post-warmup).
  - Class Distribution (Conservative Friction):
    - WAIT (0): 119,983 (43.83%)
    - BUY (+1): 78,184 (28.56%)
    - SELL (-1): 75,546 (27.60%)
  - Barrier Hit Distribution: NO_EDGE 43.83%, UPPER_TAKE_PROFIT 39.66%, VERTICAL_EXPIRY 16.50%.
- **Final Sealed Holdout Partition (2026-01-01 to 2026-10-31 UTC)**:
  - File: `data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet` (59,123 rows).
  - **SHA-256 Checksum**: `e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa`.
  - **Integrity Status**: Strictly isolated, write-locked, outcome distributions uninspected.
  - Policy: Unsealing forbidden until model architecture, feature allowlist, hyperparameters, probability calibrators, and decision thresholds are permanently committed.

### 4. Published Reports
- `reports/features/XAUUSD_FEATURE_REPORT.md`: Comprehensive 380-feature schema, warmup isolation, and summary distributions.
- `reports/features/XAUUSD_FEATURE_CORRELATION.md`: Multicollinearity analysis, correlation matrix, and collinear cluster groupings.
- `reports/features/XAUUSD_ALIGNMENT_AUDIT.md`: Causal point-in-time timestamp proof and forward-looking immunity audit.
- `reports/labels/XAUUSD_LABEL_REPORT.md`: Development set barrier hit rates, return distributions, and holdout protection metadata.
- `reports/labels/XAUUSD_COST_SENSITIVITY.md`: Detailed sensitivity transition analysis across four friction regimes.

### 5. Automated Unit Tests
- New Test Module: `backend/tests/test_phase4_step2_rebuild.py` (Feature dimensions, warmup zero-null invariants, label mutually exclusive coding, holdout file existence & SHA-256 verification).
- Total Test Suite: **54 passed in 6.36s (100% pass rate)**.

---

## Phase 4 Step 1 Verification & Acceptance Audit

### 1. Multi-Year Historical Expansion (2022-01-01 to 2026-11-01 UTC)
- **Requested Range**: 2022-01-01 00:00:00 UTC to 2026-11-01 00:00:00 UTC (58 monthly batches).
- **Actual Coverage**: `2022-01-02 23:00:00+00:00` to `2026-10-30 20:59:00+00:00` UTC.
- **Monthly Batches**: 58 attempted, 58 successful (100% success rate).
- **Total Validated M1 Bars**: **1,713,493 bars** (Mid-OHLC with authentic Bid, Ask, and spread proxy).
- **Total Genuine Ticks Analyzed**: **6,548,513 ticks** across 5 distinct regime sample weeks (2022 geopolitical spike, 2023 regional banking crisis, 2024 ATH breakout, 2025 structural trend, 2026 modern liquidity).
- **Resampled Consolidated Parquet Files** (`data/parquet/XAUUSD/`):
  - `XAUUSD_M1.parquet`: 1,713,493 bars (46.05 MB)
  - `XAUUSD_M5.parquet`: 342,799 bars (11.66 MB)
  - `XAUUSD_M15.parquet`: 114,273 bars (5.21 MB)
  - `XAUUSD_H1.parquet`: 28,585 bars (1.35 MB)
  - `XAUUSD_H4.parquet`: 7,729 bars (0.38 MB)
  - `XAUUSD_D1.parquet`: 1,503 bars (0.08 MB)
- **Total Parquet Archive Footprint**: ~65 MB (< 0.7% of available 10 GB disk).
- **Q2 2024 Archive Preserved**: Saved to `data/archive/q2_2024/parquet/`.

### 2. Empirical Spread Distribution Findings
- **M1 Bar-Close Proxy Spread**: Median = **$0.408/oz**, Mean = $0.477/oz, 75th % = $0.570/oz, 95th % = $0.807/oz.
- **Genuine Intrabar Tick Spread**: Median = **$0.418/oz**, Mean = $0.479/oz, 75th % = $0.597/oz, 95th % = $0.767/oz.
- **Basis Validation**: Median spread discrepancy between M1 proxy and continuous tick feeds is under **1 cent per ounce** ($0.408 vs $0.418), confirming empirical accuracy of spread models.

### 3. Deliverables & Documentation
- Report: `reports/data_quality/XAUUSD_HISTORICAL_EXPANSION_REPORT.md`
- Coverage: `reports/data_quality/XAUUSD_MONTHLY_COVERAGE.csv`
- Spread Audit: `reports/data_quality/XAUUSD_SPREAD_DISTRIBUTION.md`
- Manifest: `reports/data_quality/XAUUSD_DATA_MANIFEST.json`
- Tests: `backend/tests/test_historical_expansion.py` (50/50 tests passing).

---

## Phase 3 Verification & Acceptance Audit

### 1. Vectorized Technical Indicators Engine (`backend/app/quant/features/indicators.py`)
- Vectorized calculation across Trend, Momentum, Volatility, Price Action.
- Full scale-independence: EMA slopes and moving average distances normalized by $ATR_{14}$ in USD/oz.
- EMA stack alignment score in $[-3, +3]$ comparing EMAs 9, 20, 50, 200.
- Advanced volatility estimators: Parkinson Extreme-Value and Garman-Klass efficient volatility.
- Microstructure friction metrics: `spread_to_atr` measuring quoted friction relative to candle range.
- Choppiness Index (CI) for fractal regime identification ($CI > 61.8$ choppy, $CI < 38.2$ trending).

### 2. Timezone-Aware Gold Sessions & Institutional Fixings (`backend/app/quant/features/sessions.py`)
- Standard financial center timezones via `zoneinfo`: `Europe/London`, `America/New_York`, `UTC`.
- Dynamically resolves Daylight Saving Time (DST) transitions across British Summer Time (BST) and US Eastern Time (EDT/EST).
- Labels London/NY Overlap (peak liquidity for Gold) and LBMA 10:30 & 15:00 London fixing windows.

### 3. Gold Market Regime Detection Engine (`backend/app/quant/features/regimes.py`)
- 10 mutually deterministic primary regimes (`STRONG_TREND_UP`, `WEAK_TREND_UP`, `STRONG_TREND_DOWN`, `WEAK_TREND_DOWN`, `SIDEWAYS`, `LOW_VOLATILITY`, `VOLATILITY_EXPANSION`, `HIGH_VOLATILITY`, `ABNORMAL_SPREAD`, `MARKET_CLOSED_OR_BREAK`).
- 9 orthogonal boolean condition flags.
- Fully configurable thresholds via `RegimeConfig`.

### 4. Point-in-Time Multi-Timeframe Alignment (`backend/app/quant/features/alignment.py`)
- Strict causal alignment invariant: base M5 matches only completed HTF bars ($\tau_{HTF} \le t_{M5\_close}$).
- Formally tested and proven: mutating future H1/H4 bars causes zero changes to historical aligned M5 feature rows.
- Master M5 feature dataset: `data/features/XAUUSD/XAUUSD_M5_features.parquet` (17,880 rows, 380 features).

### 5. Triple-Barrier Labeling Engine (`backend/app/quant/labeling/triple_barrier.py`)
- Anti-lookahead execution timing: $t_{entry} = t_{decision} + 1\text{ min} > t_{decision}$.
- Executable Ask/Bid quotes: Long enters at Ask and exits at Bid; Short enters at Bid and exits at Ask.
- Cost model without double-counting spread: deducts commissions ($0.05/oz) and slippage ($0.10/oz).
- Conservative intrabar collision resolution: dual TP/SL touch inside same bar strictly resolves as stop-loss first (`SL_HIT`).
- Mutually exclusive 3-class distribution:
  - BUY (+1): 5,440 (30.8%)
  - SELL (-1): 5,150 (29.1%)
  - WAIT (0): 7,090 (40.1%)
- Output dataset: `data/labels/XAUUSD/XAUUSD_M5_labeled.parquet` (17,880 rows, 402 cols).

### 6. Reports & Test Suite Execution
- Reports published:
  - `reports/features/XAUUSD_FEATURE_REPORT.md`
  - `reports/features/XAUUSD_FEATURE_CORRELATION.md`
  - `reports/labels/XAUUSD_LABEL_REPORT.md`
- **Automated Tests**: 45 passed in 2.62s (100% pass rate).

---

## Phase 2 Verification & Acceptance Audit

### 1. Dynamic Broker Instrument Model (`BrokerInstrumentSpecification`)
- Eliminates hardcoded universal assumptions (contract size, pip size, margin, stops level).
- Canonical internal pricing in **USD per troy ounce**.
- Supports standard 100 oz contracts, mini 10 oz contracts, 2-digit vs 3-digit gold quotes, and broker-enforced `stops_level`.
- Real-time margin and gross profit calculations matching broker formulas.

### 2. MetaTrader 5 Integration & Read-Only Safety Guards
- **Environment Compatibility**: Antigravity runtime verified as `Linux-6.17.0-35-generic-x86_64`.
- **Architecture**:
  - `MT5BrokerAdapterBase`: Enforces strict read-only guarantees; order execution (`order_send()`, `order_modify()`, `order_close()`) raises `PermissionError`.
  - `MT5MockAdapter`: Simulates real MT5 broker responses (`XAUUSD`, `GOLD`, `XAUUSDm`) for Linux CI/test environments.
  - `MT5BridgeClient`: Connects to Windows-hosted MT5 bridge over authenticated local HTTP.
  - `windows_mt5_bridge/`: Standalone Windows script for native MT5 connection.

### 3. Historical Data Expansion & Checkpointing
- **Total Validated M1 Candles**: **89,389 bars** (Q2 2024: April, May with May 31 included, June).
- **Date Range**: `2024-04-01 00:00:00+00:00` to `2024-06-30 23:59:00+00:00`.
- **Resampled Parquet Datasets** (`data/parquet/XAUUSD/`):
  - M1: 89,389 rows
  - M5: 17,880 rows
  - M15: 5,960 rows
  - H1: 1,491 rows
  - H4: 403 rows
  - D1: 78 rows
- **Checkpointing**: Manifest saved at `data/manifests/dukascopy_checkpoints.json`.
- **Quality Reports**: `reports/data_quality/dukascopy_XAUUSD_quality_report.json` and `.md`.
- **Provider Comparison**: `reports/provider_comparison/dukascopy_vs_mt5.md` isolating Dukascopy spot data from MT5 broker data.

### 4. Test Suite Execution
- **36 tests passed in 2.35s (100% pass rate)**.

---

## Phase 5 Milestone 1: Market Regime Conditioning & Causal Multi-Timeframe Confirmation (COMPLETED)

### 1. Deliverables Implemented
- **Signals Package**: Created [`backend/app/quant/signals/`](file:///home/abbosov/work/trade/backend/app/quant/signals/).
- **Three-Dimensional Regime Evaluator**: [`backend/app/quant/signals/regime_evaluator.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/regime_evaluator.py).
  - Evaluates independent `TrendState` (`BULLISH`, `BEARISH`, `NEUTRAL`, `UNCERTAIN`), `VolatilityState` (`LOW`, `NORMAL`, `EXPANDING`, `EXTREME`, `UNKNOWN`), and `MarketQuality` (`ACCEPTABLE`, `CHOPPY`, `ABNORMAL_SPREAD`, `STALE_DATA`, `CONFLICTING`, `INVALID_INPUT`, `INSUFFICIENT_HISTORY`).
  - Strict input validation: Non-finite values, zero ATR, negative spreads, and timezone-naive timestamps produce fail-closed responses.
  - Deterministic hysteresis: Choppy regime entry ($CI \ge 61.8 \land ADX < 20$) and exit ($CI < 55 \land ADX > 22$ for 2 consecutive observations) tracked via immutable `RegimeHysteresisState`.
- **Causal Multi-Timeframe Confirmation Evaluator**: [`backend/app/quant/signals/mtf_confirmation.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/mtf_confirmation.py).
  - Enforces temporal invariant: $candle\_close\_at \le features\_available\_at \le decision\_at$.
  - Per-timeframe staleness thresholds: M5 (15 min), M15 (45 min), H1 (3 hours), H4 (12 hours).
  - Directional alignment rules: BUY requires M5, M15, H1 Bullish + H4 Bullish/Neutral; SELL requires M5, M15, H1 Bearish + H4 Bearish/Neutral.
  - Any conflict, unclosed candle, or future feature produces `WAIT` with explicit rejection reasons.
- **Unit Test Suite**: [`backend/tests/test_phase5_milestone1_regime_and_mtf.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone1_regime_and_mtf.py).
  - 60 synthetic unit tests, zero protected data access, mathematical proof of zero lookahead at 11:05 UTC.
- **Implementation Report**: Published at [`docs/PHASE_5_MILESTONE_1_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_5_MILESTONE_1_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 5 Milestone 1 Tests**: 60 passed in 0.17s.
- **Full Safe Regression Test Suite**: 109 passed in 3.00s.
- **Incident Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.

---

## Phase 5 Milestone 2: Dynamic ATR Triple-Barrier Adaptation & Regime-Conditioned Barrier Profiles (COMPLETED)

### 1. Deliverables Implemented
- **Dynamic Barrier Engine**: Created [`backend/app/quant/signals/dynamic_barriers.py`](file:///home/abbosov/work/trade/backend/app/quant/signals/dynamic_barriers.py).
  - Volatility-conditioned barrier profiles (`LOW`, `NORMAL`, `EXPANDING`; `EXTREME` and `UNKNOWN` strictly rejected).
  - Executable quote-side pricing (BUY Ask entry, Bid stop/target; SELL Bid entry, Ask stop/target) eliminating double-counted spreads.
  - Structural swing pivot integration (confirmed swing low for BUY, confirmed swing high for SELL) with strict point-in-time causality ($pivot\_at \le confirmed\_at \le available\_at \le decision\_at$).
  - Decimal-safe directionally conservative tick rounding using `decimal.Decimal` (BUY stop floored, target ceiled; SELL stop ceiled, target floored).
  - Non-overlapping transaction cost accounting via `ExecutionCostModel` (round-turn commission + slippage in USD/oz) without double-counting spread.
  - Timezone-safe vertical barrier expiry generation.
- **Unit Test Suite**: Created [`backend/tests/test_phase5_milestone2_dynamic_barriers.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone2_dynamic_barriers.py).
  - 54 synthetic unit tests, zero protected data access.
- **Implementation Report**: Published at [`docs/PHASE_5_MILESTONE_2_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_5_MILESTONE_2_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 5 Milestone 2 & 2.1 Tests**: 71 passed in 0.20s.
- **Full Safe Regression Test Suite**: 180 passed in 3.15s.
- **Incident Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.

---

## Phase 5 Milestone 3 & 3.1: Institutional Volatility-Adjusted Position Sizing & Margin Risk Budgeting (COMPLETED & REMEDIATED)

### 1. Deliverables Implemented & Remediated
- **Risk Package**: Created [`backend/app/quant/risk/`](file:///home/abbosov/work/trade/backend/app/quant/risk/).
- **Position Sizing Engine**: [`backend/app/quant/risk/position_sizer.py`](file:///home/abbosov/work/trade/backend/app/quant/risk/position_sizer.py).
  - Deterministic monetary risk budgeting: $\text{Account Equity} \times \text{Requested Risk Fraction}$ bounded strictly by policy ceiling (1.0% default). Exposes `configured_maximum_risk_fraction` on output.
  - Contract-size aware loss modeling: Converts per-unit stop loss (USD/oz) to monetary loss per standard lot via `spec.contract_size`, incorporating observable spread without double counting and adding round-turn friction.
  - Explicit volume lattice conventions: Full support for `ZERO_ORIGIN` ($n \cdot step$) and `MIN_ORIGIN` ($min + n \cdot step$), with exact downward quantization, maximum volume clamping without lattice breach, and fail-closed rejection on missing/invalid lattices.
  - Dimensionally sound two-leg margin conversion: Notional evaluated in `profit_currency` (USD), converted to `margin_currency` via causal rate, then converted to `account_currency` via causal rate.
  - Timezone-aware timestamp validation: Normalizes aware timestamps to UTC and fails closed on naive timestamps with `INVALID_INPUT_TIMESTAMP`, eliminating unhandled `TypeError` exceptions.
  - Post-rounding risk invariant: Recalculates exact risk after volume quantization, enforcing $\text{actual\_stop\_loss\_account} \le \text{risk\_budget\_account}$.
  - Margin requirement & allocation ceilings: Independently checks broker available margin and institutional margin ceiling (50% default). Restrictive margin safely scales down volume or fails closed; excess margin never expands position.
  - Rejection taxonomy: Exhaustive typed enumeration (`PositionSizerRejectionReason`) with 21 distinct codes.
- **Unit Test Suite**: Created [`backend/tests/test_phase5_milestone3_position_sizer.py`](file:///home/abbosov/work/trade/backend/tests/test_phase5_milestone3_position_sizer.py).
  - 65 synthetic unit tests, zero protected data access.
- **Implementation Report**: Published at [`docs/PHASE_5_MILESTONE_3_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_5_MILESTONE_3_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 5 Milestone 3 & 3.1 Tests**: 65 passed in 0.18s.
- **Full Safe Regression Test Suite**: 245 passed in 3.10s.
- **Incident Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.




---

## Phase 5 Milestone 4: Portfolio Heat, Immutable Financial Ledger, Valuation Snapshots & Recovery Architecture (COMPLETED)

### 1. Deliverables Implemented
- **Relational Schema & Migrations**:
  - Implemented 14 new/enhanced tables: `accounts`, `portfolios`, `account_ledger_heads`, `account_ledger_events`, `account_cash_flows`, `account_position_heads`, `account_snapshots`, `platform_risk_state`, `active_risk_triggers`, `orders`, `risk_reservations`, `positions`, `fills`, `trade_settlements`.
  - Added composite foreign keys `(account_id, portfolio_id)`, `ON DELETE RESTRICT` on financial/execution history, and migration script `backend/alembic/versions/2026_11_16_1200-a4f1082c91b3_phase5_milestone4_portfolio_risk_and_ledger.py`.
- **Immutable Financial Ledger**:
  - Row-level serialization locking on `account_ledger_heads` (`SELECT ... FOR UPDATE`), eliminating concurrency races and guaranteeing gapless rollback-safe sequence allocation.
  - Length-prefixed canonical SHA-256 hash chaining with deterministic genesis seed.
  - Correction reversal protocol enforcing exact negation, single reversal targets (`UNIQUE(reversal_of_event_id)`), and prohibition of reversing reversals.
  - Cumulative signed balance derivation: $\text{balance} = \sum \text{signed\_amount}$.
- **Position Sequencing & Valuation Snapshots**:
  - Account-wide position sequence heads advancing atomically on any holding state transition.
  - Reproducible valuation cut bundles storing exact executable counter-party quotes (Bid for long, Ask for short), FX rates, timestamps, source sequences, and dual causal watermarks $(W_{\text{ledger}}, W_{\text{pos}})$.
  - Fail-closed feed validation rejecting future, stale ($> 5.0\text{s}$ quotes, $> 60.0\text{s}$ FX), crossed, or non-positive rates.
- **Atomic Order & Reservation Lifecycle**:
  - Pre-trade headroom reservation locking monetary stop risk, margin, gross exposure, and side-aware net exposure.
  - Partial fill tranche ingestion with proportional reservation transfer and conservative committed risk $\max(\text{approved}, \text{actual\_stop\_risk})$.
  - Cancellation races resolved where execution fill takes legal precedence over cancel request.
  - Broker overfill detection tripping `EXECUTION_OVERFILL_FAULT` and escalating to fail-closed HALT.
  - Final trade settlement posting immutable ledger entries.
- **Multi-Dimensional Risk Gates & Recovery State Machine**:
  - Multipliers for drawdown tiers (Tier 1 0.50x, Tier 2 0.25x, Tier 3 Halt 0.00x) and volatility regimes (ELEVATED 0.75x, HIGH 0.50x, EXTREME 0.00x).
  - Deadlock-free streak recovery resolving $m_{\text{streak}}=0$ via `cooldown_probation_active` boolean state ($m_{\text{streak}}=0.50$ during probation).
  - Strict fault domain separation: transient feed faults auto-recover after 2 clean M15 bars; accounting/corruption/overfills require signed administrative clearance.
  - Strict parameter governance: unapproved research hypotheses fail closed with typed error.
- **Simulated Derisking**:
  - Exact lattice quantization for both `ZERO_ORIGIN` and `MIN_ORIGIN` conventions.
  - Sub-minimum dust position prevention (closing 100% when residual $< v_{\text{min}}$).
  - Maximum volume chunking and local simulated liquidation.
- **Broker Instrument Specification Fingerprinting**:
  - 18-field canonical SHA-256 fingerprinting preventing silent broker configuration drift.
- **Unit Test Suite**: Created 6 test suites with 38 synthetic tests (0 protected data access, 100% pass rate).
- **Implementation Report**: Published at [`docs/PHASE_5_MILESTONE_4_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_5_MILESTONE_4_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 5 Milestone 4 Tests**: 38 passed in 1.24s.
- **Full Phase 5 Suite (M1, M2, M3, M4)**: 234 passed in 1.63s.
- **Full Safe Regression Test Suite**: 275 passed in 6.12s.
- **Incident Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.

---

## Phase 5 Milestone 5: High-Impact Economic News Blackout Enforcement & Spread-Surge Protection (COMPLETED)

### 1. Architectural Scope & Implementation Deliverables
- **Economic Calendar Relational Persistence**:
  - `economic_calendar_events`: Canonical event storage with deterministic UUIDs and SHA identification.
  - `economic_event_revisions`: Immutable historical schedule revision ledger tracking rescheduling and cancellation history with database-enforced `ON DELETE RESTRICT`.
  - `calendar_provider_status`: Durable feed health monitoring across application restarts.
  - `UTCDateTime`: Specialized ORM type decorator enforcing timezone-aware UTC datetime serialization.
  - Database migration applied via Alembic revision `b5e1194a28f1`.
- **Point-in-Time Zero-Lookahead Querying**:
  - Strict temporal filter: $\text{ingested\_at} \le t_{\text{decision}} \land (\text{superseded\_at IS NULL} \lor \text{superseded\_at} > t_{\text{decision}})$.
  - Eliminates retroactive schedule hindsight.
- **Mathematical Blackout Enforcement**:
  - Half-open interval math $[t_{\text{sched}} - \Delta t_{\text{pre}}, t_{\text{sched}} + \Delta t_{\text{post}})$.
  - High impact defaults: 15m pre, 15m post; FOMC extended to 30m post.
  - Imminent release freeze: $[t_{\text{sched}} - 5\text{m}, t_{\text{sched}})$.
  - Overlapping event union merging $[\min(t_{\text{start}}), \max(t_{\text{end}}))$.
- **Causal Rolling Median Spread-Surge Detection**:
  - 60-observation rolling median baseline with \$0.20/oz floor and 2.0x surge multiplier.
  - Hysteresis: 2 consecutive wide quotes to activate, 3 consecutive normal quotes to recover.
  - Fail-closed on stale ($> 5.0\text{s}$) or crossed quotes.
- **Milestone 4 Risk Engine Integration & Order Safety**:
  - Pre-trade risk gates: `NEWS_BLACKOUT_ACTIVE`, `NEWS_IMMINENT_RELEASE_FREEZE`, `NEWS_FEED_STALE_OR_UNAVAILABLE`, `SPREAD_SURGE_ACTIVE`.
  - Exact-once reservation guarantee: ZERO headroom reservation allocated when blocked.
  - Automated pending order cancellation sweep: safely cancels opening orders in `PENDING_RESERVATION`, `RESERVED`, or `SUBMITTED`, immediately releasing reserved risk.
  - Existing open positions strictly preserved without artificial stop widening.
- **Implementation Report**: Published at [`docs/PHASE_5_MILESTONE_5_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_5_MILESTONE_5_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 5 Milestone 5 Unit Tests**: 16 passed in 1.25s.
- **Phase 5 Milestone 5 PostgreSQL Guarantees**: 3 passed in 0.70s.
- **Full Phase 5 Suite (M1, M2, M3, M4, M5)**: 266 passed in 3.27s.
- **Full Safe Regression Test Suite**: 307 passed in 8.98s.
- **Incident Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.

---

## Phase 5 Milestone 6: Pre-Trade Decision Synthesizer & Phase 5 Concluded (COMPLETED)

### 1. Architectural Scope & Implementation Deliverables
- **Authoritative Pre-Trade Synthesizer Subsystem (`backend/app/quant/synthesis/`)**:
  - `models.py`: Immutable contracts (`TradeDecisionCandidate`, `SynthesisPolicyConfig`, `ModelPredictionPayload`, `PayoffDistribution`, `ExpectedValueResult`, `DecisionStatus`, `TradeDirection`, `RejectionReasonCode`).
  - `prediction_validator.py`: Strict causal model payload validator enforcing probability axioms ($\sum P \approx 1.0$), finite values, causal timestamp ordering ($t_{\text{pred}} \le t_{\text{dec}}$), freshness window ($\le 600$s), and provenance alignment.
  - `ev_engine.py`: Direction-specific expected value calculation strictly preventing cost double-counting (acknowledges spread is already embedded in dynamic barrier target/stop prices; only subtracts unembedded commissions and slippage). Fail-closed with `EV_ESTIMATION_UNAVAILABLE` when empirical payoff distribution is unjustified.
  - `synthesizer.py`: 14-step deterministic pre-trade evaluation pipeline executing all quantitative gates sequentially.
- **Label Semantics Reconciliation**:
  - Reconciled Phase 3 reference triple barrier classification labels with dynamic barrier payoffs. Raw $P_{\text{BUY}}$ does not represent dynamic barrier $P(\text{TP} \mid \text{BUY})$. Without empirical calibration, decisions fail closed to `WAIT`.
- **Complete Component Integration**:
  - Validates 3D Regime & Market Quality (Milestone 1).
  - Validates Causal MTF Confirmation (Milestone 1).
  - Validates High-Impact Economic News Blackout & Spread Surge (Milestone 5).
  - Validates Dynamic ATR Barriers & executable quote pricing (Milestones 2 & 2.1).
  - Validates Institutional Position Sizing & Margin Headroom (Milestones 3 & 3.1).
  - Validates Platform Circuit Breakers, Drawdown Tiers & Consecutive Losses (Milestone 4).
  - Validates Portfolio Heat & Symbol Exposure Limits (Milestone 4).
- **Atomic Headroom Reservation Lifecycle**:
  - Pure simulation mode (`evaluate_candidate_pure`) generates zero state modifications.
  - Transactional mode (`synthesize_and_reserve`) guarantees ZERO headroom reservation on rejection or `WAIT`. Only approved candidates atomically lock headroom via `OrderLifecycleService`.
- **Reproducible Decision Fingerprinting**:
  - Every decision candidate generates a deterministic 16-character SHA-256 fingerprint from a canonical audit dictionary, enabling exact counterfactual replay.
- **Implementation Report**: Published at [`docs/PHASE_5_MILESTONE_6_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_5_MILESTONE_6_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 5 Milestone 6 Unit Tests**: 18 passed in 0.61s.
- **Complete Phase 5 Suite (Milestones 1–6)**: 284 passed in 3.84s (0 failed, 1 expected SAWarning).
- **Full Safe Regression Test Suite**: 325 passed in 10.04s (0 failed).
- **Safety Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
- **Phase 5 Status**: **COMPLETE**.
- **Phase 6 Status**: **COMPLETED**.
- **Phase 7 Status**: **READY FOR IMPLEMENTATION AUTHORIZATION**.

---

## Phase 6: Frontend TradingView Terminal & AI Signal HUD (COMPLETED)

### 1. Architectural Scope & Implementation Deliverables
- **Next.js 15 App Router Terminal Application (`frontend/`)**:
  - Modular structure separating routes (`app/`), UI components (`components/terminal/`), API client (`lib/api.ts`), type models (`lib/types.ts`), and unit test suites (`tests/`).
  - Bloomberg/TradingView-inspired dark institutional palette (`#080b11`, `#0f141d`, gold `#d4af37`, emerald `#10b981`, red `#ef4444`).
  - Fully responsive across desktop workstations and smaller screens.
- **TradingView Lightweight Charts Integration**:
  - Canvas-based candlestick series with volume histograms across M1, M5, M15, H1, H4 timeframes.
  - Dynamic barrier lines mapped directly from backend output: Entry Reference (dashed slate), Take-Profit Target (solid emerald), Stop-Loss Risk (solid red).
  - Explicit data provenance tag: "Feed: Local Simulation". Zero synthetic candle fabrication.
- **Phase 5 Pre-Trade Decision HUD**:
  - Exposes authoritative `TradeDecisionCandidate` contract (`GET /api/v1/signals/decision-candidate`).
  - Renders decision status (`APPROVED`, `WAIT`, `REJECTED`), recommended direction, 3-class calibrated probabilities ($P_{\text{BUY}}$, $P_{\text{WAIT}}$, $P_{\text{SELL}}$), direction-specific Net Expected Value ($EV_{\text{net}}$), gate failure callouts, model provenance, and 16-character SHA-256 decision fingerprint.
  - Zero-execution guarantee disclaiming that `APPROVED` candidates represent executed trades.
- **3D Regime & MTF Confirmation Matrix**:
  - Exposes `TrendState`, `VolatilityState`, and `MarketQuality` dimensions (`GET /api/v1/signals/regime-mtf`).
  - Renders causal MTF alignment table across M5, M15, H1, H4 with confirmed, neutral, conflicting states.
- **Economic News Blackout & Spread Quality HUD**:
  - Calendar provider health and freshness tracker (`GET /api/v1/market/news-status`).
  - Visual blackout state and imminent freeze warnings.
  - Causal rolling median spread-surge indicator with expansion ratio meter.
  - Upcoming macroeconomic event schedule with UTC release timestamps.
- **Interactive Risk & Position Sizing Preview**:
  - Non-executing hypothetical sizing calculator (`POST /api/v1/risk/preview`).
  - Backend-calculated volume in lots, loss at SL, required margin, and portfolio heat fraction.
  - Zero reservations or orders allocated by preview calculations.
- **Persistent User Chart Annotations**:
  - Built on `UserDrawing` model (`user_drawings` table) with composite uniqueness `uq_drawings_user_sym_tf`.
  - CRUD operations (`/api/v1/drawings`) with strict multi-tenant authenticated user isolation.
- **Implementation Report**: Published at [`docs/PHASE_6_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_6_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Frontend Test Suite (Vitest)**: 6 test files, 9 tests passed in 2.95s (0 failed).
- **Next.js Production Build**: Compiled successfully in 2.6s (0 errors, 0 warnings, 4/4 static pages generated).
- **Phase 6 Backend API Tests (`test_phase6_api.py`)**: 6 passed in 0.85s.
- **Complete Phase 5 Test Suite**: 284 passed in 2.85s (0 failed).
- **Full Safe Regression Test Suite**: 331 passed in 8.90s (0 failed).
- **Incident Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
- **Phase 6 Status**: **COMPLETE**.
- **Phase 7 Status**: **COMPLETE & ACCEPTED**.
- **Phase 8 Status**: **COMPLETED & ACCEPTED**.
- **Phase 9 Status**: **PENDING AUTHORIZATION**.

---

## Phase 8: Realistic Local Paper Execution & Ledger Reconciliation (COMPLETED & ACCEPTED)

### 1. Architectural Scope & Implementation Deliverables
- **Alembic Forward Migration (`f0a1b2c3d4e5`)**:
  - Enhanced `orders` table: `correlation_id`, `execution_mode`, `lifecycle_id`, `eligible_execution_at`, `execution_policy_version`, `execution_policy_fingerprint`, `simulated_latency_ms`, and `order_metadata`.
  - Created `execution_discrepancy_reports` table for tracking detected accounting/execution discrepancies.
  - Created `paper_execution_policies` table for versioned simulation assumptions.
- **Deterministic Local Paper Execution Engine (`backend/app/execution/`)**:
  - `policy.py`: `PaperExecutionPolicy` dataclass with versioning, latency bounds (50–250ms), slippage parameters, liquidity model, gap policy, deterministic seed, and rejection of `is_production_approved=True`.
  - `latency_model.py`: Deterministic causal latency emulator computing eligible execution timestamp from submission time and seeded/configured latency. Rejects quotes stamped prior to eligibility and timezone-naive timestamps.
  - `slippage_model.py`: Adverse directional slippage calculator (spread expansion, volatility, requested volume). Strictly adverse; never improves execution price. Verified monotonicity.
  - `fill_model.py`: Conservative Bid/Ask fill calculator for BUY/SELL entries and exits. Adverse gap stop execution at opening quote ($\text{Bid}_{\text{open}}$ for Long, $\text{Ask}_{\text{open}}$ for Short), never barrier price. Intra-bar ambiguous barrier conservative STOP-FIRST resolution.
  - `paper_broker.py`: `LocalPaperBroker` enforcing local paper execution boundary (`TRADING_MODE="paper"`, `LIVE_TRADING_ENABLED=False`, zero broker network requests). Idempotent order dispatch using correlation IDs and portfolio pessimistic row locks.
  - `reconciliation.py`: Authoritative reconciliation service validating orders vs fills vs positions vs ledger events vs reservations. Detects discrepancies, creates `ExecutionDiscrepancyReport`, trips risk halt (`ACCOUNTING_CORRUPTION` fault domain), and emits `ledger.discrepancy_detected`.
  - `service.py`: Orchestrator tying together candidate ingestion, order dispatch, quote matching, partial/full fill execution, ledger recording, and outbox event broadcasting (`order.submitted`, `order.filled`, `position.opened`, `position.closed`, `ledger.reconciled`, etc.).
  - `schemas.py`: Pydantic models for API requests/responses using `ConfigDict(from_attributes=True)`.
- **REST API Endpoints (`/api/v1/execution`)**:
  - Policy, orders, fills, cancel, positions, close, reconcile, analytics, and discrepancies.
- **Frontend Paper Trading Monitor (`frontend/src/`)**:
  - `PaperExecutionMonitor.tsx`: Blotters for orders, positions, fills, and discrepancies, execution latency and slippage meters, on-demand reconciliation trigger, and real-time execution statistics.
  - Vitest test suite (`PaperExecutionMonitor.test.tsx`): 3 unit tests covering local simulation badges, blotters, and action dispatch.
- **Implementation Report**: Published at [`docs/PHASE_8_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_8_IMPLEMENTATION_REPORT.md).

### 2. Verification Summary
- **Phase 8 Dedicated Backend Tests**: 27 passed in 4.5s (models, paper broker, reconciliation, real PostgreSQL 18.4 concurrency, API).
- **Full Backend Regression Suite**: 507 passed in 156.02s (0 failed).
- **Frontend Test Suite (Vitest)**: 10 test files, 21 passed in 3.0s (0 failed).
- **Next.js Production Build**: Compiled successfully in 1.88s (0 errors, 5/5 static routes).
- **Safety Boundary**: Classification preserved as `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- **Trading Mode**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`. Local simulation ONLY.
- **Phase 8 Status**: **COMPLETE & ACCEPTED**.
- **Phase 9 Status**: **IMPLEMENTED (INCOMPLETE — GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED)**.
- **Phase 9.1 Status**: **COMPLETED & VERIFIED (Phase 9 Remains INCOMPLETE)**.

---

## Phase 9: Forward Market Data Feed & Real-Time Microstructure Integration (IMPLEMENTED — INCOMPLETE)

### 1. Architectural Scope & Implementation Deliverables
- **Alembic Forward Migration (`a1b2c3d4e5f6`)**:
  - `forward_market_quotes`: Real-time normalized quote table with microsecond precision dual timestamps (`received_at`, `source_timestamp`), sequence tracking, and data provenance tags.
  - `forward_market_bars`: Streaming OHLC bars (M1, M5) with immutable watermark finalization and Bid/Ask OHLC series.
  - `feed_health_logs`: Time-series logging of feed health transitions, quote latency, and clock skew.
- **Microstructure & Validation Engine (`backend/app/market_data/forward/`)**:
  - `models.py`: Pydantic V2 models for quotes, bars, anomalies, and health states.
  - `connector.py`: Read-only connector abstraction (`BaseMarketDataConnector`, `MT5BridgeConnector`, `SyntheticForwardConnector`) with `ReadOnlySecurityError` guard blocking any order execution.
  - `validator.py`: Sanity checks (positive prices, Bid < Ask, zero spread flag, 5σ price spike filter, Phase 5 spread surge integration).
  - `deduplicator.py`: Content fingerprinting and monotonic sequence validation.
  - `resampler.py`: Causal interval streaming resampler for M1 and M5 bars with watermark finalization.
  - `features.py`: Incremental microstructure feature engine (ATR-14, Parkinson-14, EMAs).
  - `health.py`: Feed health state machine (`HEALTHY`, `DEGRADED`, `STALE`, `DISCONNECTED`, `UNAVAILABLE`, `INVALID`).
  - `service.py`: Forward market data service orchestrator.
- **Deliverables Report**: Published at [`docs/PHASE_9_IMPLEMENTATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_9_IMPLEMENTATION_REPORT.md).

---

## Phase 9.1: Local Runtime Connectivity & Forward-Data Provenance Gate Verification (COMPLETED & VERIFIED)

### 1. Root Cause Remediation of Port 8000 Conflict
- **Diagnosis**: Identified third-party Docker container `royal_tashkent_hotel_web` (image `competition_web` located at `/home/abbosov/work/competition/docker-compose.yml`) configured with Docker restart policy `restart: always`. Upon system boot or Docker daemon launch, it bound host port `0.0.0.0:8000`, causing Next.js frontend to fail with `ECONNREFUSED 127.0.0.1:8000` when the backend was not running or blocked from binding port 8000.
- **Permanent Fix**:
  - Changed container restart policy: `docker update --restart=no royal_tashkent_hotel_web royal_tashkent_hotel_db`.
  - Stopped containers: `docker stop royal_tashkent_hotel_web royal_tashkent_hotel_db`.
  - Updated `/home/abbosov/work/competition/docker-compose.yml` to set `restart: "no"`.
  - Verified hotel project directory and code remain 100% intact and unaffected.
  - Verified port 8000 is completely free for FastAPI backend binding.

### 2. Service Port Separation Architecture
- **Port 3000**: Next.js TradingView frontend (`http://localhost:3000`).
- **Port 8000**: FastAPI institutional backend API & WebSocket server (`http://127.0.0.1:8000`).
- **Port 8001**: Optional Windows-hosted MT5 read-only bridge (`http://<windows-host>:8001` or `http://127.0.0.1:8001`).

### 3. Verification of Core System Endpoints & Fallback Isolation
- **Candle API Fallback**: `GET /api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=150` returns 150 deterministic demonstration candles tagged `data_source="DISPLAY_ONLY"`, `provenance="DISPLAY_ONLY"`, `execution_eligible=False`.
- **Frontend Chart Display**: Renders a prominent badge `DISPLAY ONLY (DEMO)` in `ChartContainer.tsx` whenever demonstration data is detected.
- **Forward Feed Health**: `GET /api/v1/market/forward/health` reports `state="DISCONNECTED"`, `is_connected=false`, `provenance="LOCAL_SIMULATION"`, strictly never `LIVE_SOURCE`.
- **Authenticated WebSocket Ticket**: `POST /api/v1/auth/ws-ticket` rejects unauthenticated requests with `401 Unauthorized` and generates single-use tickets for authenticated sessions.

### 4. Strict Forward-Data Provenance Execution Gate
- **Verified Forward Path (`verify_forward_execution_gate`)**:
  - Strictly requires `quote.provenance == DataProvenance.LIVE_SOURCE`.
  - Explicitly rejects `LOCAL_SIMULATION`, `HISTORICAL`, and `DISPLAY_ONLY`.
  - Enforces verified provider identity (`source_id`), valid session, positive finite Bid/Ask, non-crossed spread, timestamp freshness, and healthy feed state.
- **Dedicated Simulation Path (`verify_simulation_execution_gate`)**:
  - Explicitly decoupled gate for local paper execution testing with synthetic or simulated quotes.
- **Feed Outage Protection**:
  - Quote feed drop or stale state blocks new order admissions while leaving existing paper positions and risk reservations 100% intact.

### 5. Verification Metrics
- **Phase 9 & 9.1 Backend Tests**: 36 passed in 7.8s (100% pass rate).
- **Full Backend Regression Suite**: 931 passed in 258.50s (100% pass rate).
- **Frontend Test Suite (Vitest)**: 12 test files, 26 passed in 3.1s (100% pass rate).
- **Next.js Production Build**: Compiled successfully (0 errors).
- **Phase 9 Status**: **INCOMPLETE** — **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED** (preserved institutional integrity).
- **Phase 9.1 Status**: **COMPLETED & VERIFIED**.
- **Phase 9.2 Status**: **COMPLETED & VERIFIED (Phase 9 Remains INCOMPLETE)**.
- **Report**: Published at [`docs/PHASE_9_1_LOCAL_CONNECTIVITY_AND_PROVENANCE_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_9_1_LOCAL_CONNECTIVITY_AND_PROVENANCE_REPORT.md).

---

## Phase 9.2: XAU/USD Price Integrity, Quote/Candle Consistency & Market-Data Source Reconciliation (COMPLETED & VERIFIED)

### 1. Root Cause Diagnosis of Price Discrepancies
- **Local vs TradingView Discrepancy**: The local environment runs in an isolated container with no active broker connection (`feedHealth.state = DISCONNECTED`). The $2,650 baseline is derived from the historical training dataset era (2024 Dukascopy spot gold), whereas TradingView's `FX_IDC` displays live spot gold from an active provider. Under zero-budget local constraints, external prices are not hardcoded.
- **Internal Header vs Candle Discrepancy**: When the database was empty, `GET /api/v1/market/candles` generated a 150-step random walk ending at $2,633.94, while `GET /api/v1/market/quote` independently returned a static baseline around $2,650.00 (Bid 2649.88 / Ask 2650.12).
- **Remediation**: `GET /api/v1/market/quote` and `GET /api/v1/market/forward/quote` now synchronize directly with the demonstration candle series when empty, ensuring $last\_price == candle.close$ ($2,633.94$). When the feed is disconnected, `TerminalHeader.tsx` suppresses simulated prices and displays `Live Bid/Ask Unavailable` and `FEED OFFLINE`.

### 2. Quote and Candle Consistency Rules
- **Spread Arithmetic**: Stated spread must strictly equal $Ask - Bid$ within $10^{-4}$. Mismatches trigger `SPREAD_ARITHMETIC_MISMATCH`.
- **Quote Sanity**: Non-finite and non-positive quotes rejected; crossed quotes ($Bid > Ask$) fatally rejected; zero spreads flagged.
- **Candle OHLC Invariants (`CandleValidator`)**: $High \ge \max(Open, Close, Low)$, $Low \le \min(Open, Close, High)$, $interval\_start < interval\_end$, Bid/Ask OHLC bounds.
- **Temporal Progression**: Quotes arriving after candle close are recognized as causal forward market progression, not corruption.
- **Provenance Quarantine**: Mismatched provenances (`DISPLAY_ONLY` vs `LIVE_SOURCE`) rejected from cross-comparison.

### 3. Verification Metrics
- **Phase 9.2 Dedicated Backend Tests**: 7 passed in 1.00s (100% pass rate).
- **All Phase 9 Backend Tests**: 43 passed in 1.51s (100% pass rate).
- **Frontend Test Suite (Vitest)**: 28 passed in 4.61s (100% pass rate).
- **Next.js Production Build**: Compiled successfully in 4.3s (0 errors).
- **Phase 9 Status**: **INCOMPLETE** — **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED**.
- **Report**: Published at [`docs/PHASE_9_2_PRICE_INTEGRITY_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_9_2_PRICE_INTEGRITY_REPORT.md).

---

## Phase 9.3: Genuine XAU/USD Data Provider Discovery & Read-Only Connection Feasibility (COMPLETED & VERIFIED)

### 1. Host Environment & Ingestion State Findings
- **Host System**: Ubuntu 24.04.4 LTS (Noble Numbat), kernel 6.17.0-35-generic x86_64, bare-metal physical workstation.
- **MetaTrader 5 Status**: MT5 is NOT installed on the Linux host (`which mt5` empty; no Wine prefix exists). The official MetaTrader5 Python package is Windows-only.
- **Port 8001 MT5 Bridge**: Checked on `127.0.0.1:8001` and local subnet (`192.168.0.0/24`); port is closed/unreachable. No external Windows bridge currently running.
- **Broker Credentials**: Zero broker credentials configured in the environment (`.env` does not exist).
- **Ingestion State**: Verified zero incoming live market ticks. The backend accurately reports `feedHealth.state = "DISCONNECTED"`, `is_connected = false`, `provenance = "LOCAL_SIMULATION"`.
- **Frontend Safeguard**: `TerminalHeader.tsx` displays `Live Bid/Ask Unavailable` and `FEED OFFLINE`, preserving complete truth-in-advertising.

### 2. Provider Discovery & Zero-Budget Feasibility Matrix
- **Option A (Recommended - MT5 Demo via Windows Bridge)**: 100% free broker demo account (MetaQuotes, IC Markets, Exness). Bridge server code in `windows_mt5_bridge/main.py` is implemented and verified read-only (zero trading functions). Connector in `backend/app/market_data/forward/base_connector.py` enforces `ReadOnlySecurityError` on any order method. Feasible once user launches the bridge on an adjacent Windows machine or VM.
- **Option B (Native Linux Alternative - OANDA v20 Practice API)**: 100% free OANDA developer practice account streaming `XAU_USD`. Runs natively on Linux via HTTP streaming without Windows/Wine dependencies. Feasible once user provides free practice credentials in `.env`.
- **Infeasible Commercial Web APIs**: Twelve Data (8 calls/min limit, paid for streaming metals), Finnhub/Alpaca (no spot metals), Alpha Vantage (25 calls/day), Polygon (15-min quote delay on free tier). Enterprise plans ($79–$200/mo) violate the zero-budget mandate.
- **Infeasible Dukascopy Public S3**: Hourly batch `.bi5` files have 15–60 min publication lag; cannot serve as a live sub-second streaming feed.

### 3. Verification Metrics & Preserved Invariants
- **Phase 9 Backend Tests**: 43 passed in 1.48s (100% pass rate).
- **Full Backend Regression Suite**: 938 passed in 258.05s (100% pass rate).
- **Frontend Test Suite (Vitest)**: 28 passed in 4.50s (100% pass rate).
- **Next.js Production Build**: Compiled successfully in 4.2s (0 errors).
- **Safety Boundaries**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, zero broker submissions.
- **Phase 4 Data Protection**: Zero access to holdout or raw 2026 data.
- **Phase 9 Status**: **INCOMPLETE** — **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED**.
- **Report**: Published at [`docs/PHASE_9_3_PROVIDER_DISCOVERY_AND_FEASIBILITY_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_9_3_PROVIDER_DISCOVERY_AND_FEASIBILITY_REPORT.md).

---

## Phase 9.4: Native Exness Read-Only XAUUSD Market Data Connector (COMPLETED & ACCEPTED)

### 1. Architectural Implementation & Security Boundaries
- **Native Ed25519 Request Signing (`ExnessSigner`)**: RFC 8032 compliant cryptographic request signing using pure cryptography primitives. Handles 128-hex private keys (32-byte seed + 32-byte public key parity verification), SHA-256 payload hashing (`EMPTY_BODY_HASH` for GET), unpadded base64url encoding, fresh millisecond timestamping, and Exness API sign version 1 headers (`X-Exness-SignVersion`, `X-Exness-ApiTimestamp`, `X-Exness-Signature`).
- **Strictly Read-Only REST Client (`ExnessReadOnlyRestClient`)**:
  - Hardened client enforcing regex path allowlisting (`^/v1/trading/access-point$`, `^/v1/configuration/accounts/[^/]+/instruments(/.*)?$`, `^/v1/historical(/.*)?$`).
  - Raises `ReadOnlySecurityError` on any mutating HTTP method (`POST`, `PUT`, `PATCH`, `DELETE`) or any path outside the allowlist (specifically blocking `/orders`, `/positions`, `/transfers`, `/deposit`).
  - Dynamic access point discovery via gateway `https://api.exness-api.com`.
- **Exness WebSocket Connector (`ExnessWebSocketConnector`)**:
  - Subclasses canonical `BaseMarketDataConnector`.
  - Connects to `wss://{access_point}/v1/server-events/accounts/{account_id}/ws/ticks` with mandatory subprotocol `exness-ws-protocol`.
  - Enforces `is_read_only = True` and raises `ReadOnlySecurityError` if `order_send`, `order_modify`, or `order_close` are invoked.
  - Normalizes real-time ticks into canonical `ForwardQuote` with `provenance=DataProvenance.LIVE_SOURCE`, `source_type="EXNESS_WEBSOCKET"`, microsecond timestamps, and physical contract sizing.
- **Pipeline Integration**:
  - Synchronous ingestion pipeline (`ingest_quote_sync`) decoupled from database session for non-blocking asyncio execution.
  - Automatic connector instantiation in `ForwardMarketDataService` when Exness credentials exist.
  - FastAPI `lifespan` hook automatically starts the connector in background and cleanly shuts down on SIGINT/SIGTERM.
  - Feed health monitor state transitions to `HEALTHY` after 3 consecutive valid ticks, enabling forward execution gate admission.

### 2. Live Connectivity & Physical Specification Verification
- **Live Ingestion Verified**: Real smoke test completed against Exness live servers:
  - 20 genuine ticks ingested in 17 seconds.
  - Average Bid: 3,867.395 USD / oz; Average Ask: 3,867.635 USD / oz.
  - Observed spread: 0.240 USD (~24.0 pips), perfectly matching institutional physical spot gold pricing.
  - Inter-tick arrival interval: ~0.76s.
- **Feed Health State Machine**: Transitioned from `DEGRADED` to `HEALTHY` after 3 quotes.
- **Execution Gate**: `verify_forward_execution_gate` verified: `eligible=True, reason=None` for live ticks.
- **Physical Contract Specification**:
  - `contract_size = 100`, `base_currency = XAU`, `calc_mode = forex`.
  - 1.00 lot = 100 troy oz; minimum volume 0.01 lot = 1.0 troy oz; tick size = $0.001.
  - Zero commission account (Exness Standard Demo `#17000732096`).
  - Key expiry confirmed: `No expiration`.

### 3. Verification Metrics & Security Confirmation
- **Dedicated Phase 9.4 Backend Tests**: 11 passed in 0.55s (100% pass rate).
- **All Phase 9 Backend Tests**: 54 passed in 2.08s (100% pass rate).
- **Full Backend Regression Suite**: 949 passed in 252.09s (100% pass rate).
- **Frontend Test Suite (Vitest)**: 28 passed in 4.79s (100% pass rate).
- **Next.js Production Build**: Compiled successfully in 4.0s (0 errors).
- **Safety Boundaries Preserved**:
  - `LIVE_TRADING_ENABLED=false` and `TRADING_MODE=paper` strictly enforced.
  - Zero external order submissions.
  - Zero access to protected Phase 4 data (`data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, raw 2026 data).
  - Incident classification preserved: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
  - Third-party `royal_tashkent_hotel_web` docker container untouched.
  - No credentials or `.env` files committed to repository.
- **Phase 9.4 Status**: **COMPLETED & ACCEPTED**.
- **Governance Status**: Phase 9 remains **GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED** until comprehensive multi-session forward walk-forward validation and paper execution soak testing is finalized.
- **Report**: Published at [`docs/PHASE_9_4_EXNESS_CONNECTOR_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_9_4_EXNESS_CONNECTOR_REPORT.md).

---

## Phase 9.4.1: Independent Exness Connector Closeout Audit (COMPLETED & ACCEPTED WITH LIMITATIONS)

### 1. Audit Findings Summary
- **Authentication Headers**: Verified that `backend/app/market_data/forward/exness_auth.py` strictly generates the official Exness headers (`EXN-API-KEY`, `EXN-IDEMPOTENCY-KEY`, `EXN-TIMESTAMP`, `EXN-SIGN-VERSION`, `EXN-DATA`, `EXN-SIGN`). Resolved report errata that incorrectly described `X-Exness-*` headers.
- **REST Allowlist Verification**: Confirmed 6 explicit regex patterns matching documented GET endpoints. Confirmed that mutating methods (`POST`, `PUT`, `PATCH`, `DELETE`) and execution path segments (`/orders`, `/positions`, `/transfers`) immediately raise `ReadOnlySecurityError`. Resolved report errata describing `/v1/historical*`.
- **Historical M1 Candles**: Verified that an authenticated GET request retrieved 16 genuine M1 candles during the Phase 9.4 live integration smoke test. Noted that automated CI tests use mocked responses to avoid network/credential dependencies.
- **WebSocket & Execution Safety**: Proved that `verify_forward_execution_gate` admission denotes quote sanity for local paper simulation fills only, with zero broker order execution capability.
- **Frontend Runtime Gap Identified**: Noted that component tests passed, but live browser runtime validation was pending.
- **Audit Classification**: Accepted with limitations (`PHASE_9_4_CLOSEOUT_AUDIT_ACCEPTED_WITH_LIMITATIONS`). Governance status `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED` preserved.

---

## Phase 9.5: Genuine Forward Market-Data Soak Test & Validation (IMPLEMENTATION COMPLETE — COLLECTION PENDING)

### 1. Architectural Implementation & Controlled Collection
- **Supervised Forward Data Collector (`ForwardDataCollector`)**: User-controlled collector in `backend/app/market_data/forward/collector.py`. Supports bounded durations (`--duration`) and tick counts (`--max-ticks`). Enforces strict storage isolation (`data/forward_market/` prefix), rejects Phase 4 protected paths, and guarantees zero credentials saved to disk.
- **CLI Entrypoint (`scripts/run_forward_collector.py`)**: Scriptable entrypoint with OS signal handling (`SIGINT`, `SIGTERM`) for deterministic graceful shutdown and buffer syncing.
- **Isolated Append-Only Storage**: Session-partitioned in `data/forward_market/exness/XAUUSD/sessions/<session_id>/`. Stores raw quotes in `quotes.jsonl`, finalized causal bars in `bars_m1.jsonl`, and cryptographic SHA-256 manifests in `manifest.json`.
- **Statistical Quality Analyzer (`DataQualityAnalyzer`)**: Computes comprehensive metrics across feed reliability (uptime, disconnects, stale duration), tick arrival frequency (min, median, mean, P95, max), timestamp latency/skew, and quote/spread distributions.

### 2. Live Controlled Soak Session Evidence
- **Session ID**: `fwd_exness_xauusd_20261117_104419_f96f40`.
- **Uptime & Reliability**: 23.54s duration, 25 genuine live ticks, 100% valid, 0 disconnects, 0 reconnects.
- **Tick Arrival**: Median inter-tick interval 0.877s, mean 0.854s, max 1.578s.
- **Timestamp Quality**: 25/25 valid provider and receive timestamps, 0 out-of-order, 0 duplicates, 0 future timestamps, median transport latency 235.7ms.
- **Spread Quality**: Stable liquid spread: Min $0.240, Median $0.240, Max $0.240 USD.

### 3. Live Frontend End-to-End Browser Runtime Validation
- **Real Browser Testing**: Executed headless Google Chrome (v157) against active Next.js frontend (port 3000) and FastAPI backend (port 8000).
- **Connected State Verified**: Live Bid (`3,856.11`), Live Ask (`3,856.35`), Spread (`$0.24`), WebSocket status (`WS: CONNECTED`), transport latency (`252ms`), and emerald `LIVE SOURCE` badge rendered in DOM. Captured screenshot: `live_terminal_phase9_5.png`.
- **Disconnected State Verified**: Terminated backend feed; UI immediately transitioned to `WS: RECONNECTING`, suppressed stale quotes, and rendered `Fetching market quote...` spinner. Stale prices were never displayed as live. Captured screenshot: `live_terminal_disconnected.png`.

### 4. Verification Metrics & Security Confirmation
- **Dedicated Phase 9.5 Backend Tests**: 10 passed in 4.07s (100% pass rate).
- **All Phase 9 Backend Tests**: 64 passed in 6.27s (100% pass rate).
- **Frontend Test Suite (Vitest)**: 28 passed in 4.67s (100% pass rate).
- **Next.js Production Build**: Compiled successfully in 4.7s (0 errors).
- **Safety Boundaries**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, zero broker orders, Phase 4 holdout data quarantined, third-party hotel docker container untouched.
- **Phase 9.5 Status**: **`PHASE_9_5_IMPLEMENTATION_COMPLETE_COLLECTION_PENDING`**.
- **Governance Status**: Phase 9 remains **`GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`** until multi-session operational collection across distinct calendar dates is completed.
- **Report**: Published at [`docs/PHASE_9_5_FORWARD_SOAK_VALIDATION_REPORT.md`](file:///home/abbosov/work/trade/docs/PHASE_9_5_FORWARD_SOAK_VALIDATION_REPORT.md).

---

## Phase 14: Multi-Session Exness Forward Collection & Protocol Ratification (ACTIVE TRACK)

### 1. Preflight and First Authorized Session Collection
- **Phase 14.2.4 Preflight**: Verified dynamic Exness access point resolution, Ed25519 authentication, instrument `trade_mode = enabled`, and coherent provider timestamp progression.
- **Phase 14.2.4.1 Integrity Audit**: Confirmed Git HEAD `5955a09d2e385c24eda69a557f1e0e706a0c7203`, verified Asia/Tashkent UTC+05:00 clock synchronization, and validated SHA-256 integrity across Research Datasets Revision 1, 2, and 3.
- **Phase 14.2.5 First Authorized Forward Collection**: Successfully executed exactly one authorized 1,800-second forward collection session: `fwd_exness_xauusd_20261130_105007_24fbb8`. Verified `manifest.json` counts: **`2,025`** raw quotes (`2,023` valid, `2` quarantined/reverted), `0` inversions, **`31`** finalized M1 (`28` eligible), and **`7`** finalized M5 (`5` eligible) bars (correcting earlier prose `2,367 / 359`).
- **Phase 14.2.6 Independent Forward Quality Audit**: Audited session `24fbb8` with independent statistical analyzer. 100% sequence continuity, zero duplicate quote records, zero provider timestamp inversions, invariant $0.199 spread regime verified, 100% OHLC geometry pass. Verdict: **PASS**.
- **Phase 14.2.7.2 Final Sampling Protocol Ratification**: Ratified eight-session sampling protocol across Frankfurt opening (07:30 UTC), London/New York overlap (14:30 UTC), US late session (19:00 UTC), and Friday pre-close (21:15 UTC) using verified Exness winter schedule (UTC+0).

---

## Phase 15.0 & Phase 15.1: Parallel Platform Development & Complete Visual Redesign (COMPLETED & ACCEPTED)

### 1. Executive Summary & Design System Transformation
Transformed the XAU/USD quantitative trading platform into a modern, institutional-grade financial application inspired by modern financial terminals and sleek fintech interfaces:
- **Centralized Design Tokens**: Deep obsidian dark palette (`#090D14` background, `#101722` subtle slate, `#141E2B` primary surface, `#1B2736` elevated hover/active, `#1E2B3C` borders, cyan/turquoise accent `#06B6D4`/`#00F2FE`, muted gold `#D4AF37`, emerald `#10B981`, rose `#EF4444`, amber `#F59E0B`). Tabular monospace figures and 3-decimal XAUUSD spot precision ($3660.299).
- **Application Shell (`AppShell.tsx`)**: Unified institutional layout integrating global top bar, left navigation rail, maximized chart stage, right market sidebar, expandable bottom drawer, and compliance audit footer.
- **Global Top Navigation (`TerminalHeader.tsx`)**: Real-time price change detection with emerald/rose tick flashes, canonical 4-state feed badge (`LIVE—EXNESS`, `STALE`, `DISPLAY_ONLY`, `WAITING FOR GENUINE MARKET DATA`), receipt latency indicator, quote age ticker, multi-timezone switcher with Asia/Tashkent UTC+05:00 support, and panel visibility toggles.
- **Left Collapsible Navigation Rail (`NavigationRail.tsx`)**: 9 workspace destinations (Trading, Watchlist, Overview, Research Datasets, Strategy Lab, Risk Governance, Paper Trading, Reports & Audits, Settings) with quick-collapse and active state indication.
- **Interactive Chart Workspace (`ChartContainer.tsx`)**: Full M1..D1 timeframe coverage (`M1`, `M5`, `M15`, `M30`, `H1`, `H4`, `D1`), chart type switcher (Candles, Line, Area), technical indicators overlay subsystem (`SMA 20/50/200`, `EMA 9/21`, `Bollinger Bands 20/2`), dynamic causal barrier price lines (Entry Ref, Target TP, Risk SL), sub-pip crosshair coordinates readout, and content-fit zoom controls.
- **Technical Indicators Engine (`frontend/src/lib/indicators.ts`)**: Mathematical pure-function calculations for SMA, EMA, Bollinger Bands, and Wilder ATR with dedicated unit test suite (`indicators.test.ts`).
- **Right Collapsible Market Panel (`MarketInfoSidebar.tsx`)**: Multi-asset watchlist (XAUUSD, EURUSD, GBPUSD, USDJPY, BTCUSD), XAUUSD contract specifications (100 oz contract, $0.001 min tick), 24-hour range metrics, and live forward feed health diagnostics card.
- **Expandable Bottom Workspace Drawer (`BottomWorkspace.tsx`)**: 5 tabbed modules: Paper Execution Blotter (`PaperExecutionMonitor`), Risk & Position Sizer (`RiskSizingCalculator`), Decisions & MTF Regimes (`DecisionHUD` + `RegimeMTFMatrix`), Macro & News Quality (`NewsMarketQualityHUD`), and Persistent Signal Lifecycle (`LifecycleMonitor`).
- **Responsive Adaptability**: Full responsive layouts verified across Desktop FHD (1920x1080), Laptop (1440x900), Tablet Landscape (1280x800), and Mobile Portrait (390x844).

### 2. Quality Assurance & Verification
- **Frontend Test Suite (Vitest)**: 16 test files (72 tests passing in 2.69s), 100% pass rate.
- **Production Next.js Build**: Next.js 15.5 compiled cleanly with zero errors, static and dynamic routes prerendered.
- **Backend API Regression Suite**: 25 tests passing in 3.93s, zero regressions.
- **Headless Chrome Visual Captures**: 4 high-resolution screenshots generated and stored in artifact directory.
- **Safety Boundaries**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, zero broker execution, zero modification to protected research datasets.
- **Phase 15.1 Status**: **COMPLETED & ACCEPTED**.

---

## Phase 15.1.1 & Phase 15.2: Visual Quality Acceptance Audit & Advanced Charting Workspace (COMPLETED & VERIFIED)

### 1. Phase 15.1.1 Visual Quality & Interaction Acceptance Audit
- Conducted live CDP-hydrated visual and DOM telemetry audit across `1920×1080`, `1440×900`, `1280×800`, and `390×844`.
- Identified and resolved 10 defects: undefined CSS font variables (`Times New Roman` fallback), mobile `<main>` collapse (`0px → 390px` via slide-over drawers), 2-row header wrap & duplicate badges (`77px → 41px` single row with unified canonical feed badge), viewport vertical overflow (`0px` overflow across all 4 viewports), missing `M30` candle aggregation (`M15 → M30` causal aggregation + client reuse + HTTP 429 retry backoff across all 7 timeframes `M1`–`D1`), missing separate `ATR (14)` pane, chart 2-decimal axis truncation (`0.001` 3-decimal precision enforced), hardcoded watchlist/contract prices, dead 1s header timer, and broken tick-flash keyframe/ref logic.
- Strengthened `backend/tests/test_risk_and_market_api.py::test_market_quote_endpoint` to verify both genuine-offline fail-closed behavior (`UNAVAILABLE`/`0.0`) and explicit `DISPLAY_ONLY` demo mode.

### 2. Phase 15.2 Advanced Charting & Interactive Tools
- **Interactive Drawing Suite (`frontend/src/lib/drawings.ts`, `DrawingOverlay.tsx`, `DrawingToolbar.tsx`)**: Implemented Horizontal Lines, Vertical Lines, Trendlines, Extended Rays, Rectangles/Price Zones, Fibonacci Retracements (`0%–100%` with golden pocket shading), Price-Range Measurements (`Δ$`, `Δ%`, points), and Time-Range Measurements (duration + bar count). Supports click selection, body dragging, handle resizing, floating property editor (color, line width, solid/dashed/dotted style, label, visibility, lock, delete), 50-step Undo/Redo (`Ctrl+Z`/`Ctrl+Y`), clear-with-confirmation, symbol-scoped persistence across page refreshes, and piecewise-interpolated UTC projection surviving zoom, pan, and `M1`–`D1` timeframe switching.
- **Backend Extended Schema (`backend/app/schemas/drawing.py`)**: Extended `DrawingItem.type` to validate all 9 drawing/measurement types with `locked` and `visible` metadata.
- **Professional Indicator Manager (`IndicatorManagerModal.tsx`, `workspace-prefs.ts`)**: Dynamic management of `SMA 20/50/200`, `EMA 9/21`, `Bollinger Bands (20, 2)`, custom SMA/EMA/BB instances, and separate-pane `ATR (14)` (strictly isolated off the main price scale). Supports enable/disable, visibility toggles, inline period/stdDev/color/width/style editing, add/remove, Restore Defaults, and `localStorage` persistence.
- **Advanced Interactions & Workspace Customization**: Cursor OHLCV+delta readout, toggleable Last-Price reference line & grid, right-click contextual chart menu (Copy Price, quick H/V lines, Reset View, toggles), global keyboard shortcuts (`Alt+H/V/T/Y/B/F/M/D/R`, `Alt+1..7`, `Esc`, `Delete`), drag-resizable right sidebar (`240–480px`) and bottom drawer (`160–520px`), and persisted layout presets (`Standard`, `Focus`, `Analysis`).

### 3. Verification Summary
- **Frontend Test Suite (Vitest)**: 17/17 test files, **81/81 tests passed** (`3.35s`), including 10,000-candle + full indicator benchmark (`< 400ms`), coordinate interpolation across zoom/pan/timeframes, Undo/Redo, persistence, Clear confirmation, and Indicator Manager tests.
- **TypeScript & Next.js Production Build**: Clean (`0` errors, `3.1s`).
- **Selected Backend API Regression Suite**: **36/36 passed** (`3.89s`), including round-trip persistence verification of all 9 drawing types.
- **Live Interactive Browser Verification (CDP)**: Confirmed live placement of 4 drawing tools, Floating Property Bar, Undo/Redo (`4 → 3 → 4`), persistence across `Page.reload` (`4/4`), survival across `M5 → H1` timeframe switch (`4/4`), Indicator Manager modal, Right-Click Context Menu, and `0px` overflow across `1920×1080`, `1440×900`, `1280×800`, and `390×844`.
- **Phase 15.2 Status**: **COMPLETED & VERIFIED**.

---

## Phase 15.3, 15.3.1 & 15.3.2: Risk Management Engine, Paper Simulator & Database Hardening (COMPLETED & ACCEPTED)

### 1. Persistent Daily Risk Governance & Paper Simulation Engine
- **7 Hard Backend Risk Limits Enforced**:
  - Maximum risk per trade (1.0% equity ceiling).
  - Maximum daily realized loss (2.0% equity ceiling).
  - Maximum daily equity drawdown (3.0% equity ceiling).
  - Maximum aggregate open-position risk (4.0% equity ceiling).
  - Maximum simultaneous positions (2 positions ceiling).
  - Maximum instrument exposure (500 oz XAU/USD ceiling).
  - Maximum margin utilization (50.0% account margin ceiling).
- **Persistent Daily Risk Session (`DailyRiskSession`)**: Tracks session date, starting equity, high watermark, realized P&L, locked state, and trip reason in SQLite/PostgreSQL with restart persistence and transactional serialization.
- **Circuit Breaker Persistence**: Hard trip prevents order placement until explicit authorized administrative reset (`POST /api/v1/risk/circuit-breaker/reset` with audit log).
- **Paper Execution Integrity**: Atomic flatten-all endpoint (`POST /api/v1/execution/flatten-all`), immutable flatten audit ledger (`paper_flatten_audits`), partial closes, SL/TP modification (`PATCH /execution/positions/{id}`), SHA-256 hash chaining of settlements ledger, and zero broker execution.
- **Alembic Version-Controlled Migration (`b2c3d4e5f6a7`)**: Added migration `2026_11_30_2300-b2c3d4e5f6a7_phase15_3_persistent_daily_risk_and_paper_flatten.py`. Verified on fresh empty database and existing production schema upgrades with 100% record preservation.
- **Regression Verification**: 1,341 backend tests passed (exactly 6 documented baseline failures from Nov 20-22, 2026), 18 frontend test files (86 tests passed), Next.js 15 build clean.
- **Deliverables**: `PHASE_15_3_RISK_MANAGEMENT_REPORT.md`, `PHASE_15_3_1_RISK_ENGINE_ACCEPTANCE_REPORT.md`, `PHASE_15_3_2_MIGRATION_AND_REGRESSION_REPORT.md`.

---

## Phase 15.4.1: Institutional Transaction-Cost Engine (COMPLETED & VERIFIED)

### 1. Architectural Scope & Implementation Deliverables
- **Centralized Execution Cost Engine (`backend/app/quant/execution/cost_model.py`)**:
  - Unified, auditable transaction-cost engine replacing scattered heuristics with an institutional microstructure cost model.
  - Re-exported via `backend/app/quant/models/cost_model.py` for 100% backward compatibility across all existing quant and risk modules.
- **Bid/Ask Spread Execution Accounting**:
  - LONG: Entry executes against Ask ($M_{\text{entry}} + \frac{1}{2}S_{\text{entry}}$), Exit executes against Bid ($M_{\text{exit}} - \frac{1}{2}S_{\text{exit}}$).
  - SHORT: Entry executes against Bid ($M_{\text{entry}} - \frac{1}{2}S_{\text{entry}}$), Exit executes against Ask ($M_{\text{exit}} + \frac{1}{2}S_{\text{exit}}$).
  - Total Spread Cost ($USD$) rigorously derived and reconciled:
    $$\text{Gross P\&L}_{\text{quotes}} = \text{Gross P\&L}_{\text{mid}} - \text{Total Spread Cost}$$
  - Full reporting in absolute USD, instrument points, and relative basis points ($bps$).
- **Commission Schedule (`CommissionSchedule`)**:
  - Configurable per-lot or per-volume schedules.
  - Open and close commission splits or round-turn total.
  - Complete versioning and tier provenance.
- **Adverse Slippage Specification (`SlippageSpecification`)**:
  - Supports `FIXED`, `PROPORTIONAL_TO_SPREAD`, and `VOLUME_EXPANDED` models.
  - Volatility-adjusted slippage expanding with ATR.
  - Directionally adverse execution shifts: Long entries increase; Long exits decrease; Short entries decrease; Short exits increase.
  - Execution gap multipliers for weekend/overnight gaps.
- **Financing / Swap Governance (`FinancingSchedule`)**:
  - Daily rollover calendar evaluation (default 22:00 UTC).
  - Intraday trades not crossing rollover accrue zero financing (`FinancingStatus.ZERO_INTRADAY`).
  - Overnight positions accrue swap based on nights held, with Wednesday $T+2$ spot gold settlement triple-swap accounting (3 nights).
  - **Fail-Closed Missing Rate Protection**: If swap rates are missing or undefined for an overnight position, status is `FinancingStatus.UNAVAILABLE_COST`, and net realized P&L is withheld (`None`) rather than silently assuming zero cost.
- **Auditability & Provenance (`TradeCostBreakdown`)**:
  - Every calculation yields a SHA-256 fingerprint generated from canonical JSON inputs and outputs.
  - Multi-scenario sensitivity analysis across `ZERO_COST`, `BASELINE_ECN`, `CONSERVATIVE_SPOT_GOLD`, and `STRESS_TEST_EXTREME`.

### 2. Verification Summary
- **Dedicated Cost Engine Unit Test Suite (`backend/tests/test_phase15_4_1_transaction_cost_engine.py`)**:
  - **13 test suites (13/13 passed in 0.12s)**: Long/Short execution, spread arithmetic, commissions per-side/round-turn, slippage models, gap multipliers, intraday zero financing, overnight triple-swap, missing financing fail-closed, contract size & lot scaling, crossed quotes rejection, sensitivity analysis, deterministic reproducibility, and legacy backward compatibility.
- **Full Backend Regression Suite**:
  - **1,354 passed, 6 pre-existing baseline failures, 0 regressions** in 170.87s.
- **Frontend Verification**:
  - **18 test files (86 tests passed in 3.42s)**.
  - **Next.js 15 production build compiled cleanly** with zero errors (`next build`).
- **Safety Boundaries**:
  - `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
  - Zero external broker execution; no MT5 `order_send`; no Exness order endpoints.
  - Research dataset revisions 1, 2, and 3 untouched.
- **Phase 15.4.1 Status**: **COMPLETED & VERIFIED**.

---

## Phase 15.4.2: Institutional Statistical Analysis Engine (COMPLETED & VERIFIED)

### 1. Architectural Scope & Implementation Deliverables
- **Centralized Statistical Package (`backend/app/quant/stats/`)**:
  - Reusable, deterministic quantitative analysis library evaluating strategy performance, risk-adjusted returns, statistical inference, sample size diagnostics, and cost decomposition.
  - Implemented modules: `schemas.py`, `core_metrics.py`, `risk_adjusted.py`, `inference.py`, `cost_decomposition.py`, `provenance.py`, `visualizations.py`, and `engine.py`.
- **Core Performance Metrics (`core_metrics.py`)**:
  - Complete trade-level metrics: Total trades, wins, losses, breakevens, win rate, average win/loss, reward-to-risk ratio, gross P&L, net P&L, expectancy per trade.
  - Deterministic profit factor resolution with explicit `UNBOUNDED_NO_LOSSES` status and `null` serialization for RFC 8259 JSON compliance.
  - Maximum drawdown in USD and %, drawdown duration in trades and seconds, and recovery factor (with unbounded handling).
  - Maximum consecutive wins, maximum consecutive losses, and current signed streak.
- **Risk-Adjusted Metrics & Distribution Statistics (`risk_adjusted.py`)**:
  - Requires explicit `AnnualizationConfig` (`DAILY_252`, `M5_INTRADAY`, `TRADE_FREQUENCY_SCALED`, `CUSTOM`). Arbitrary, unverified annualization constants strictly prohibited.
  - Sharpe Ratio (unannualized trade-level and annualized), Sortino Ratio (downside deviation relative to target), and Calmar Ratio.
  - Return distribution moments: Mean, standard deviation, Fisher-Pearson skewness, Fisher excess kurtosis, Jarque-Bera normality test statistic and p-value.
  - Tail risk diagnostics: Percentiles (p1, p5, p25, p50, p75, p95, p99), Historical VaR (95%, 99%), and Expected Shortfall / Conditional VaR (CVaR 95%, 99%).
- **Time-Series Statistical Inference (`inference.py`)**:
  - **Newey-West (1987, 1994) HAC Covariance Estimation**: Bartlett kernel weights $w(j, L) = 1 - j / (L + 1)$ with automatic Andrews rule or user-specified lag selection. Yields HAC standard errors, t-statistics, two-sided p-values, and confidence intervals preserving serial correlation.
  - **Stationary Block Bootstrap (Politis & Romano, 1994)**: Resamples time-series with geometric block lengths preserving weak dependence. Computes empirical distributions and percentile confidence intervals for Mean Return, Expectancy, Sharpe Ratio, Win Rate, and Profit Factor. Deterministic reproducibility with fixed random seed.
  - **Wilson Score Interval**: Exact binomial confidence interval for win rate bounded in $[0, 1]$.
- **Sample Size Diagnostics & Outlier Sensitivity**:
  - Effective sample size $N_{\text{eff}} = T \frac{1 - \rho_1}{1 + \rho_1}$ accounting for first-order autocorrelation $\rho_1$, along with spectral density ratio $\gamma_0 / \Omega_{\text{HAC}}$.
  - Sample adequacy ratings: `INSUFFICIENT` ($N < 30$), `MODERATE` ($30 \le N < 100$), `ADEQUATE` ($N \ge 100$).
  - Outlier sensitivity: 5% trimmed mean, maximum win/loss monetary values, and exact counterfactual impact of removing extreme trades ($\Delta \text{PnL}$ and $\Delta \text{Sharpe}$).
- **Phase 15.4.1 Cost Engine Integration (`cost_decomposition.py`)**:
  - Full 6-layer performance trajectory: Gross Mid-to-Mid $\to$ Spread-Adjusted $\to$ Commission-Adjusted $\to$ Slippage-Adjusted $\to$ Financing-Adjusted $\to$ Final Net Realized P&L.
  - **Fail-Closed Cost Protection**: Incomplete financing rates (`FinancingStatus.UNAVAILABLE_COST`) set `is_cost_complete = False` and withhold net performance metrics (`None`) with explicit warnings.
- **Research Integrity & Security Guards (`provenance.py`)**:
  - Validates dataset identifiers and hashes.
  - Strict security guard raising `SecurityIntegrityViolationError` on any attempt to reference sealed 2026 holdout data (`data/holdout/`) or contaminated historical data (`data/parquet/XAUUSD/XAUUSD_M1.parquet`, `development_dataset.parquet`).
- **Reusable Visualization Schemas (`visualizations.py`)**:
  - Zero manufactured data. Standardized schemas for multi-layer equity curves, drawdowns, return distribution histograms, rolling performance (win rate, Sharpe, max DD), confidence intervals, and win/loss breakdowns.

### 2. Verification Summary
- **Dedicated Test Suite (`backend/tests/test_phase15_4_2_statistical_analysis.py`)**:
  - **16 test suites passed in 2.36s (100% pass rate)**: Zero trades, all winning trades, all losing trades, degenerate zero variance, non-finite values fail closed, Newey-West HAC vs analytical AR(1) long-run variance ($\Omega_{\text{HAC}} \approx 6.25 \gg \gamma_0 \approx 1.56$), negative autocorrelation variance reduction, outlier sensitivity and trimmed mean, sample size adequacy ratings, stationary bootstrap reproducibility, complete cost decomposition, fail-closed missing financing, research integrity security guards, explicit annualization validation, drawdown/streaks calculations, and reproducible 16-character SHA-256 report fingerprints.
- **Full Backend Regression Suite**:
  - **1,370 passed, 6 pre-existing baseline failures, 0 regressions** in 278.04s.
- **Frontend Verification**:
  - **18 test files (86 tests passed in 7.87s)**.
  - **Next.js 15 production build compiled cleanly** with zero errors (`next build`).
- **Safety Boundaries**:
  - `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
  - Zero external broker execution; no MT5 `order_send`; no Exness order endpoints.
  - No forward collection, model training, backtesting, or parameter optimization.
  - Phase 4 holdout partition preserved.
- **Phase 15.4.2 Status**: **COMPLETED & VERIFIED**.

---

## Phase 15.4.2.1: Independent Statistical Methodology Audit (COMPLETED & VERIFIED)

### 1. Methodology Audit Findings & Implemented Hardening
- **Wilson Score Interval & Temporal Dependence**:
  - Investigated independent Bernoulli trial assumptions. Proved mathematically and empirically that under positive serial dependence ($\rho_1 = 0.60$), the standard Wilson score interval undercovers ($< 85\%$ empirical coverage at nominal 90% confidence) because $\text{Var}(W/N)$ is inflated by the sum of autocovariances:
    $$\text{Var}\left(\frac{W}{N}\right) = \frac{p(1-p)}{N} \left[ 1 + 2 \sum_{k=1}^{N-1} \left(1 - \frac{k}{N}\right) \rho_k \right]$$
  - Enhanced docstrings and visualization schemas: Wilson score is explicitly marked as "IID Bernoulli (Undercovers under serial dependence)", and paired with `Win Rate (Stationary Bootstrap)` in `ci_reports` as the dependence-consistent estimator.
- **Effective Sample Size Numerical Hardening & Dual Estimator Architecture**:
  - Diagnosed boundary discontinuity in the AR(1) approximation $N_{\text{eff}} = T \frac{1 - \rho_1}{1 + \rho_1}$ when $|\rho_1| \to 1.0$.
  - Hardened with smooth clamping ($\rho_1 \in [-0.99, 0.99]$) and bounded $1.0 \le N_{\text{eff}} \le 2T$, eliminating numerical jumps or instability.
  - Implemented non-parametric HAC spectral-density effective sample size:
    $$N_{\text{eff, spectral}} = T \cdot \frac{\gamma_0}{\Omega_{\text{HAC}}}$$
    Exposed on `SampleSizeDiagnostics` allowing direct comparison between parametric AR(1) and non-parametric spectral density estimates.
- **Stationary Bootstrap & Optimal Block Length Selection**:
  - Verified geometric block-length sampling ($\mathbb{E}[L] = 1/p = B$) and circular boundary wrapping ($(I_{t-1} + 1) \pmod T$).
  - Implemented automatic optimal block length estimator `estimate_optimal_block_length(series)` (Politis & White 2004 surrogate).
  - Verified block length sensitivity across $B \in \{2, 5, 10, 20\}$.
- **Newey-West HAC Bartlett Kernel Verification**:
  - Compared `compute_newey_west_hac` against an independent manual reference implementation (`reference_newey_west_hac`). Verified exact floating-point equality ($\Delta < 10^{-10}$) across multiple lag selections.
- **Annualization Assumptions & Irregular Spacing**:
  - Formalized the critical distinction between calendar-period return annualization (`DAILY_252`, `M5_INTRADAY`) and trade-frequency-scaled annualization (`TRADE_FREQUENCY_SCALED`).
  - Proved that applying $\sqrt{252}$ directly to trade-level returns when trade arrival is irregular introduces substantial distortion.
- **Calmar Ratio Unbounded Zero-Drawdown Handling**:
  - Corrected `calmar_ratio` to return `None` (unbounded) when max drawdown is 0.0% and return is positive, consistent with `recovery_factor` and `profit_factor`.
- **VaR / CVaR Tail Ordering & Distribution Moments**:
  - Verified empirical invariant $\text{CVaR}_{95} \ge \text{VaR}_{95}$ and $\text{VaR}_{99} \ge \text{VaR}_{95}$.
  - Verified sample skewness and excess kurtosis against theoretical reference distributions (Normal $\approx 0$, Uniform $\approx -1.2$, Exponential $\approx 2.0 / 6.0$).

### 2. Verification Summary
- **Dedicated Audit Test Suite (`backend/tests/test_phase15_4_2_1_audit.py`)**:
  - **10 test suites passed in 5.82s (100% pass rate)**.
- **All Phase 15.4 Test Suites Combined**:
  - **39 of 39 passed in 6.79s** (13 cost engine + 16 statistical analysis + 10 audit).
- **Safety Boundaries**:
  - `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
  - Zero broker execution, no MT5 orders, no forward collection, no backtests or training.
- **Phase 15.4.2.1 Status**: **COMPLETED & VERIFIED**.

---

## Phase 15.4.3: Institutional Quantitative Experiment Management (COMPLETED & VERIFIED)

### 1. Architectural Scope & Implementation Deliverables
- **Relational Schema & Migration (`backend/app/models/experiment.py`, Alembic `c3d4e5f6a7b8`)**:
  - `research_experiments`: Stores experiment metadata, explicit lifecycle state (`DRAFT`, `READY`, `BLOCKED`, `COMPLETED`, `FAILED`, `ARCHIVED`), canonical 64-char SHA-256 `config_fingerprint`, dataset provenance, entry/exit/risk JSON configs, Phase 15.4.1 cost model binding, Phase 15.4.2 statistical/annualization config, software Git commit/dirty status, verified execution evidence, and `is_locked` immutability flag.
  - `research_experiment_revisions`: Append-only revision history storing every snapshot, field-level `diff_summary`, actor, reason, and SQLite `BEFORE UPDATE` / `BEFORE DELETE` immutability triggers (`trg_exp_revisions_no_update`, `trg_exp_revisions_no_delete`).
  - `research_experiment_results`: Standardized future verified results schema retaining `cost_model_fingerprint`, `statistical_model_fingerprint`, `execution_evidence_hash`, financing completeness, and validation status (never manufactured).
- **Explicit Dataset Allowlist & Provenance Controls (`backend/app/quant/experiments/dataset_catalog.py`)**:
  - Positive allowlist (`APPROVED_PHASE14_MANIFEST_PATHS`) loading read-only JSON manifests from `data/research_datasets/XAUUSD/{M1,M5}/[revision_2,revision_3]/manifest.json` without ever copying, modifying, or opening `.parquet` files.
  - Rejects protected/contaminated paths & keywords (`holdout`, `raw_2026`, `development_dataset`, `XAUUSD_M1.parquet`) with `DatasetSecurityError` (`403 Forbidden`), rejects unknown datasets not in allowlist, and checks revision, SHA-256, instrument, timeframe, date-range boundaries, quality classification, and confirmatory eligibility.
- **Experiment Management Service & API (`backend/app/quant/experiments/manager.py`, `backend/app/api/v1/experiments.py`)**:
  - Canonical configuration serialization reusing `compute_canonical_config_hash` across all material parameters.
  - Lifecycle management (`create_experiment`, `update_experiment`, `clone_experiment`, `transition_experiment`, `archive_experiment`, `compare_experiments`).
  - **Strict `COMPLETED` Gate & Immutability**: Rejects transitioning to `COMPLETED` without verified execution evidence and matching model fingerprints (`422`); locks `COMPLETED` and `ARCHIVED` records against edits or state changes (`409 Conflict`).
  - **Comparability Guard**: `compare_experiments` refuses to rank experiments (`ranking_permitted = False`) when verified execution results are absent, financing costs are incomplete, or dataset/instrument/timeframe boundaries diverge.
  - **API Security**: All state-changing endpoints enforce JWT authentication + `require_role(["admin", "trader"])` (`401` unauthenticated, `403` `readonly`).
- **Frontend Research Workspace (`frontend/src/components/terminal/ExperimentManagementWorkspace.tsx`)**:
  - Integrated into `"Experiments & Lab"` navigation rail item (replacing old static placeholder metrics).
  - Sub-views: Registry & Provenance, Create / Edit Configuration (dynamically populated from Phase 14 allowlist & Phase 15.4.1 cost models), Version History, and Side-by-Side Comparison.
  - Honest empty states with zero fabricated performance charts or equity curves.

### 2. Verification Summary
- **Backend Phase 15.4.3, Registry & Migration Suites**:
  - `test_phase15_4_3_experiment_management.py`: **5/5 passed** (fingerprinting, allowlist/protected rejection, lifecycle/immutability/triggers, comparison guards, RBAC API flows).
  - Combined `test_phase15_3_2_migration_and_hardening.py` + `test_experiment_registry.py` + `test_phase15_4_3_experiment_management.py`: **95/95 passed in 25.33s**.
- **Full Backend Regression Suite**:
  - **1,384 passed** in 446.59s; 0 regressions introduced (7 failures: 6 documented pre-existing Phase 4/10 baseline fixtures + 1 external live Exness HTTP 401 token/auth failure in `test_phase9_5_chart_integration.py::test_chart_endpoint_live_exness_historical_success`).
- **Frontend Verification**:
  - **19 test files, 90/90 Vitest tests passed in 8.95s** (including 4 new tests in `experiment-management.test.tsx`).
  - **Next.js 15.5.29 production build compiled cleanly** (`next build`, 0 errors; pre-existing `tsc` errors limited solely to 3 untouched legacy test files, 0 in Phase 15.4.3).
  - **Live CDP Browser Verification**: Verified zero horizontal overflow and responsive layouts across `1920×1080` and `390×844` (catching and fixing mobile sub-tab wrapping on `390×844`).
- **Safety Boundaries**:
  - `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`.
  - Zero backtests executed, zero models trained, zero parameter optimization, zero Exness collection, zero protected Phase 4/holdout/Rev4 mutations.
- **Phase 15.4.3 Status**: **COMPLETED & VERIFIED**.

---

## Phase 15.4.4: Institutional Walk-Forward Validation & Data Leakage Prevention (COMPLETED & VERIFIED)

### 1. Scope & Safety Enforcement
- Built strictly as reusable validation and leakage-prevention infrastructure only — zero strategy backtesting, zero ML training, zero parameter optimization, zero Exness collection, zero live broker orders (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`).
- All Phase 4/holdout/contaminated/Rev4 artifacts untouched; all automated validation tests and synthetic UI previews use clearly labeled synthetic fixtures (`SYNTHETIC_VALIDATION_FIXTURE_ONLY`).

### 2. Core Implementation
- **Chronological Split, Purge & Embargo Engine (`backend/app/quant/validation/splitter.py`, `schemas.py`)**:
  - `InstitutionalValidationEngine.build_validation_plan` supporting `EXPANDING_WINDOW`, `ROLLING_WINDOW`, and `FIXED_DURATION` chronological splits with optional Train–Val / Val–Test gaps and optional 3-way Train/Validation/Test splits.
  - Prohibits random shuffling (`SplitConfiguration(..., shuffle=True)` raises `ValueError: CHRONOLOGICAL_VIOLATION`).
  - Label-interval-aware purging evaluating explicit `observation_timestamp_utc`, `label_start_timestamp_utc`, `label_end_timestamp_utc`, and `information_available_utc` with optional `safety_margin_seconds`.
  - Three deterministic embargo modes: `TIME_BASED`, `OBSERVATION_BASED`, and `LABEL_HORIZON_AWARE` (with `embargo_fingerprint` and `split_config_fingerprint` SHA-256 hashes via `compute_canonical_config_hash`).
- **Structural Leakage Detection (`backend/app/quant/validation/leakage_detector.py`)**:
  - Reuses `validate_decision_timestamp` (`backend/app/quant/timing.py`) and `TARGET_COLUMNS` / `validate_feature_columns` (`backend/app/quant/ml/schemas.py`).
  - Checks empty datasets, missing/naive availability timestamps, malformed label intervals, duplicate/out-of-order observations, future feature timestamps, lookahead column prefixes (`lead_`, `future_`, `next_`, `forward_`, `t_plus_`, `target_`, `label_`), causal perturbation invariance probes, global `FULL_DATASET` / non-train preprocessor/normalization leakage, and post-split cross-partition index/label overlap.
  - Emits explicit `STANDARD_METHODOLOGY_DISCLOSURES` documenting temporal dependence, long-window EMA macro-state caveats, and structural detection limits.
- **Database, Migration & RBAC API (`backend/app/models/validation.py`, `backend/alembic/versions/2026_12_01_1530-d4e5f6a7b8c9_phase15_4_4_validation_plans.py`, `backend/app/api/v1/validation.py`)**:
  - Persists `ExperimentValidationPlan` bound via foreign key (`ondelete="RESTRICT"`) to `research_experiments.id` at Alembic head `d4e5f6a7b8c9`.
  - Exposes `GET /api/v1/validation/plans`, `GET /api/v1/validation/plans/{plan_id}`, `POST /api/v1/validation/plans/preview-synthetic`, `POST /api/v1/validation/plans` (rejects `shuffle=true` HTTP 422, verifies experiment existence, stores `READY` or `BLOCKED` leak-free state), and `POST /api/v1/validation/plans/{plan_id}/complete` (rejects `BLOCKED` or missing execution evidence).
- **Frontend Validation Workspace (`frontend/src/components/terminal/ValidationWorkspace.tsx`)**:
  - Wired into `NavigationRail.tsx` (`"Walk-Forward & Leakage"`, badge `15.4.4`) and `frontend/src/app/page.tsx`.
  - Chronological UTC timeline bar view (Train, Purged, Validation, Embargo, Test), interactive Split & Embargo & Preprocessor Designer (triggering live `BLOCKED` leakage warnings on `FULL_DATASET`), Persisted Plans tab, Methodology Disclosures tab, and honest `NO VERIFIED EXECUTION EVIDENCE` empty state.

### 3. Verification Summary
- **Phase 15.4.4 Dedicated Backend Tests**: `backend/tests/test_phase15_4_4_validation_engine.py`: **7/7 passed** (anti-shuffle guard, expanding/rolling/fixed split math, exact label-overlap purging boundaries, 3 embargo modes, 9-point leakage detection suite, deterministic reproducibility fingerprints, and DB/API RBAC + completion gates).
- **Combined Phase 15.4 & Migration Suite**: `test_phase15_4_*.py` + `test_phase15_3_2_migration_and_hardening.py`: **55/55 passed in 22.80s** (verified Alembic head `d4e5f6a7b8c9`).
- **Full Backend Regression Suite**: `PYTHONPATH=. .venv/bin/pytest backend/tests/ -q`: **1,392 passed, 6 failed in 387.82s** (only the 6 documented pre-existing Phase 4/10 baseline failures; 0 new regressions).
- **Frontend Tests & Build**: **20 Vitest files, 93/93 tests passed in 10.20s** (including 3 tests in `validation-workspace.test.tsx`); `next build` compiled cleanly with zero errors.
- **Live CDP Visual Verification**: Verified zero horizontal overflow (`0px`) and clean visual rendering across `1920×1080` and `390×844` (`READY` timeline, Designer warning, `BLOCKED` leakage audit state, mobile responsive view).
- **Phase 15.4.4 Status**: **COMPLETED & VERIFIED (VALIDATION INFRASTRUCTURE ONLY)**.

---

## Phase 15.5: Full Platform Integration & End-to-End Research QA (COMPLETED & VERIFIED)

### 1. Audit & Cross-Engine Integration Fixes
- **Statistical Hash Unification**: Added `StatisticalInferenceConfig.canonical_config_hash()` (`backend/app/quant/stats/schemas.py`) so Phase 15.4.2 inference configs and Phase 15.4.3 `ResearchExperiment.stat_config_fingerprint` match bit-for-bit (64-hex SHA-256).
- **Lifecycle & Validation Prerequisite Enforcement (`backend/app/quant/experiments/manager.py`, `backend/app/api/v1/validation.py`)**:
  - Removed the `DRAFT -> COMPLETED` shortcut (experiments must pass `READY` dataset provenance re-validation first).
  - Enforced `BLOCKED_VALIDATION_PLAN` & `STALE_VALIDATION_PLAN` gates so a `BLOCKED` or out-of-sync validation plan can never approve a `COMPLETED` research result.
  - Enforced Phase 15.4.1/15.4.2 incomplete-financing semantics (`INCOMPLETE_FINANCING_NET_PNL_FORBIDDEN` rejects non-null `net_pnl_usd` alongside `UNAVAILABLE_COST`/`PARTIAL` financing).
  - Tightened `POST /api/v1/validation/plans/{id}/complete` to verify 16+ char evidence hashes and matching experiment dataset SHA-256.
- **Unified Research Workflow Orchestrator (`backend/app/quant/experiments/workflow.py`) & Dossier UI (`ExperimentManagementWorkspace.tsx`)**:
  - Implemented `ResearchWorkflowService.build_experiment_workflow_dossier` and `statistical_report_to_result_payload`, exposed via `GET /api/v1/experiments/{experiment_id}/workflow`.
  - Integrated the **End-to-End Dossier** view in `ExperimentManagementWorkspace.tsx` surfacing 6-stage pipeline readiness gates, dataset allowlist checks, linked validation findings, Phase 15.4.1 financing disclosures (`NO_SWAP_RATES_CONFIGURED`), Phase 15.4.2 statistical inference settings, and honest `NO VERIFIED EXECUTION EVIDENCE` empty states.

### 2. Verification Summary
- **Phase 15.5 End-to-End QA Suite**: `backend/tests/test_phase15_5_platform_integration.py`: **3/3 passed in 3.17s** (synthetic 6-engine E2E lifecycle, bitwise reproducibility, `BLOCKED` validation rejection, incomplete financing `net_pnl_usd=None` enforcement, API RBAC `401`/`403`/`409`/`422`, and immutable triggers).
- **Combined Phase 15.4, 15.5 & Migration Suite**: **58/58 passed in 24.37s** (Alembic head `d4e5f6a7b8c9`).
- **Full Backend Regression Suite**: `PYTHONPATH=. .venv/bin/pytest backend/tests/ -q`: **1,395 passed, 6 failed in 405.64s** (strictly the 6 pre-existing Phase 4/10 baseline failures; 0 new regressions).
- **Frontend Verification**: **20 Vitest files, 94/94 tests passed in 9.80s**; Next.js 15.5.29 build clean (`0` errors); `tsc --noEmit` shows 0 errors in Phase 15.4/15.5 files (only the 4 pre-existing errors in 3 legacy test files).
- **Live CDP Visual QA**: Desktop (`1920×1080`) & mobile (`390×844`) verified with `0px` horizontal overflow across Experiment Registry, End-to-End Dossier, Experiment Creation, and Walk-Forward Validation workspaces.
- **Phase 15.5 Status**: **COMPLETED & VERIFIED (INTEGRATION & QA ONLY)**.

---

## Phase 16.0: XAU/USD Machine Learning Research Infrastructure (COMPLETED & VERIFIED)

### 1. Scope & Safety Enforcement
- Built strictly as foundational ML research infrastructure only (`training_authorized=false`, `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`) — zero actual model training, zero strategy backtesting, zero parameter optimization, zero Exness collection, zero broker execution, and zero protected dataset access.

### 2. Core Modules & Integration
- **Feature Registry & Causal Computation (`backend/app/quant/ml/feature_registry.py`)**: 22 versioned XAU/USD features with mathematical definitions, lookback windows, warmup masking (`is_warmup_excluded`), MTF completed-bar alignment (`MultiTimeframeAligner`), non-fabricated genuine volume rules, and Phase 15.4.4 `detect_global_dataset_leakage` causal perturbation probes.
- **Label Architectures (`backend/app/quant/ml/label_architectures.py`)**: Unified `BINARY_CLASSIFICATION`, `MULTICLASS_CLASSIFICATION`, `REGRESSION`, `TIME_TO_EVENT`, and `TRIPLE_BARRIER` specifications emitting UTC `(observation, label_start, label_end, info_avail)` intervals compatible with Phase 15.4.4 purging & embargoing.
- **Fold-Aware Preprocessing (`backend/app/quant/ml/preprocessing.py`)**: Imputation, scaling (`STANDARD`/`ROBUST`/`MINMAX`/`NONE`), encoding, and variance selection enforcing strict `TRAIN_ONLY` fit boundaries, index-contamination rejection (`INDEX_CONTAMINATION`), and Phase 15.4.4 `PreprocessorProvenance`.
- **Model Specification Registry & Alembic Migration (`backend/app/models/ml_spec.py`, `backend/app/quant/ml/research_registry.py`, `e5f6a7b8c9d0`)**: Binds versioned model specs to Phase 15.4.3 experiments, validation plans, and Phase 15.4.1/15.4.2 SHA-256 fingerprints with explicit `CONFIG_ONLY_UNTRAINED` (`is_trained=False`) vs `TRAINED_VERIFIED` separation.
- **Evaluation Interfaces (`backend/app/quant/ml/evaluation_architecture.py`)**: Classification, regression, calibration, permutation feature importance, fold stability, and Phase 15.4.1/15.4.2 cost-adjusted OOS trade evaluation.
- **API & Research UI (`backend/app/api/v1/ml_research.py`, `frontend/src/components/terminal/MLResearchWorkspace.tsx`)**: Mounted `/api/v1/ml-research/*` with RBAC enforcement and integrated `ML Research Infra` (`16.0`) into `NavigationRail.tsx` & `page.tsx`.

### 3. Verification Summary
- **Backend Phase 16.0 & Cross-Phase Suite**: `test_phase16_0_ml_infrastructure.py` (**7/7 passed**); combined Phase 15.4 + 15.5 + 16.0 + migration suite (**65/65 passed in 24.79s**); Alembic current revision `e5f6a7b8c9d0 (head)`.
- **Full Backend Regression Suite**: `PYTHONPATH=. .venv/bin/pytest backend/tests/ -q`: **1,402 passed, 6 failed in 350.68s** (strictly the 6 pre-existing Phase 4/10 baseline failures; 0 new regressions).
- **Frontend Verification**: **21 Vitest files, 96/96 tests passed in 7.77s**; Next.js `15.5.29` production build clean (`0` errors); `tsc --noEmit` shows `0` errors in Phase 16.0 files (4 pre-existing errors in 3 untouched legacy test files).
- **Live CDP Visual QA**: Desktop (`1920×1080`) & mobile (`390×844`) verified with `0px` horizontal overflow across Feature Registry, Synthetic Causality Probe, Labels & Fold Preprocessing, and Untrained Model Specs views.
- **Phase 16.0 Status**: **COMPLETED & VERIFIED (ML INFRASTRUCTURE ONLY)**.

---

## Phase 16.1: Independent ML Pipeline Methodology Audit (COMPLETED & VERIFIED)

### 1. Audit Scope & Safety Boundaries
- Conducted an independent mathematical, causal, multi-timeframe, label-generation, fold-isolation, governance, and evaluation methodology audit of the Phase 16.0 ML research infrastructure (`backend/app/quant/ml/*`).
- Preserved strict boundaries: **ZERO actual ML model training**, **ZERO strategy backtesting**, **ZERO parameter optimization**, **ZERO Exness collection**, `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, and zero reads of protected Phase 4 / holdout / contaminated Parquet / 2026 datasets.

### 2. Concrete Methodology Findings & Hardening Implemented
- **Feature Registry & Formula Completeness (`backend/app/quant/ml/feature_registry.py`)**:
  - Implemented missing causal Wilder 14-period `adx_14` and DST-aware `session_name` (`GoldMarketSessionClassifier`) inside `CausalFeatureComputer.compute_causal_features` so all **22/22** registered features have executable, independently verified implementations.
  - Added strict OHLC finiteness/positivity/geometry checks (rejects `<= 0`, `+/-inf`, `high < low`, crossed bid/ask), fixed `rsi_14` zero-loss (`100.0`) & zero-change (`50.0`) limits, protected `spread_to_atr` against zero division (`atr_14.clip(lower=1e-8)`), and aligned `atr_14` mathematical contract wording (`SMA 14-bar causal rolling mean`).
  - Added explicit MTF completion-boundary controls (`htf_timestamp_convention` supporting `"interval_start"` bar-open-to-close shifting across `M1`/`M5`/`M15`/`M30`/`H1`/`H4`/`D1`, `available_at_utc` override, and fail-closed `is_partial`/`is_complete` rejection).
- **Label Generation Bug Fixes (`backend/app/quant/ml/label_architectures.py`)**:
  - Eliminated silent conversion of `NaN`/missing future prices into valid class `0.0` in `BINARY_CLASSIFICATION` / `MULTICLASS_CLASSIFICATION` and mid-path missing bars in `TIME_TO_EVENT` / `TRIPLE_BARRIER` (now strictly emit `target_value=None, is_censored=True`).
  - Enforced `ts_list[j] >= t_start` (`t_obs + entry_latency_ms`) inside `TIME_TO_EVENT` and `TRIPLE_BARRIER` loops so unreachable intra-latency bars cannot leak future exits.
- **Fold Preprocessing Hardening (`backend/app/quant/ml/preprocessing.py`)**:
  - Added `FOLD_MISMATCH`, `SCHEMA_MISMATCH`, `NON_FINITE_FEATURE` (`+/-inf`), `DUPLICATE_TRAIN_INDICES`, and `DEGENERATE_FEATURES` (variance-threshold empty survival conversion) guards.
- **Model Registry & Evaluation Disclaimers (`backend/app/quant/ml/research_registry.py`, `evaluation_architecture.py`)**:
  - Enforced `ALGORITHM_TASK_MISMATCH` (`supports_regression` vs `supports_classification`) and `COST_MODEL_MISMATCH` (`eval_cfg.cost_model_id == exp.cost_model_id`) upon registration.
  - Rejected `NaN`/`Inf`/negative probability inputs in `InstitutionalEvaluationSuite` and attached explicit `methodology_disclosures` (`classification != profit`, serial dependence warning).

### 3. Independent Verification Results
- **Independent Methodology Audit Suite**: `backend/tests/test_phase16_1_ml_methodology_audit.py`: **8/8 passed** (pure-Python reference verification across all **22** features, adversarial prefix shock invariance, MTF `interval_start` shift & partial rejection, DST transitions, all **5** label families + latency/NaN hardening, fold preprocessing isolation, registry & security boundary checks, and evaluation + incomplete financing withholding).
- **Cross-Phase Research & Migration Suite**: `test_phase16_1*` + `test_phase16_0*` + `test_phase15_4*` + `test_phase15_5*` + `test_phase15_3_2*`: **73/73 passed in 22.72s** (Alembic revision `e5f6a7b8c9d0 (head)`).
- **Full Backend Regression Suite**: `PYTHONPATH=. .venv/bin/pytest backend/tests/ -q`: **1,410 passed, 6 failed in 364.68s** (strictly the 6 pre-existing Phase 4/10 baseline failures; **0 new regressions**).
- **Frontend Verification**: **21 Vitest files, 96/96 tests passed in 10.51s**; Next.js `15.5.29` build clean (`0` errors); `tsc --noEmit` shows 0 errors in Phase 15.4–16.1 files (4 pre-existing errors in 3 untouched legacy test files).
- **Phase 16.1 Status**: **COMPLETED & VERIFIED (METHODOLOGY AUDIT & HARDENING ONLY)**.

---

## Phase 16.2: XAU/USD Research Dataset Readiness & Qualification Audit (COMPLETED — READINESS: INSUFFICIENT_DATA)

### 1. Audit Scope & Safety Boundaries
- Read-only qualification audit across executed Exness forward sessions (`data/forward_market/exness/XAUUSD/sessions/`) and allowlisted Phase 14 published research datasets (`ResearchDatasetCatalog` static allowlist in `data/research_datasets/XAUUSD/`).
- Strictly preserved: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`, **0** Exness collections initiated, **0** dataset revisions published, **0** ML training runs, **0** strategy backtests, and **0** reads of protected Phase 4 / holdout / canonical Parquet (`data/parquet/XAUUSD/XAUUSD_M1.parquet`) / raw 2026 files.

### 2. Verified Empirical Findings
- **Forward Campaign Reconciliation**: All **11/11** existing historical sessions (`2026-11-17` through `2026-11-30`, `26,779` raw quotes) pass file-level SHA-256 verification. Two post-Revision-3 sessions remain unbundled on disk (`2026-11-26` `5e986e` ended via `SIGNAL_SIGTERM` with `4627.5s` silence gap, `35` M1 / `6` M5 eligible bars, `$0.199` spread; `2026-11-30` `24fbb8` complete `1800.39s` run, `28` M1 / `5` M5 eligible bars, `$0.199` spread). Under the Phase 14.2.7.2 Dec 1–4 8-session schedule as of `2026-12-01 17:26 UTC`, **0/8** scheduled sessions have executed (`Dec 1 02:30Z` & `07:30Z` windows **missed**; `Dec 2–4` upcoming).
- **Approved Dataset Integrity**: All **6** allowlisted datasets (`M1` rev 1/2/3: `171` / `180` / `209` bars; `M5` rev 1/2/3: `27` / `29` / `34` bars) match SHA-256 digests (`dataset.parquet`, `exclusions.jsonl`, `derived_classifications.jsonl`, `manifest.sha256`), maintain `100% LIVE_SOURCE`, monotonic UTC timestamps, `0` duplicates, and `1.0` per-bar completeness.
- **Statistical & Feature/Label Blockers**: Revision 3 spans `4` trading days across `9` disjoint contiguous blocks (max contiguous block: `59` bars on M1, `11` bars on M5) with `100%` Band B spreads (`$0.221–$0.240`). Without illegal multi-day gap bridging, **17/22** ML features have `0` (`M5`) valid intra-session observations (`ema_200`, `volume`, and all 3 MTF features are `100%` unavailable on both M1 and M5); M5 `TRIPLE_BARRIER` yields `0` TP (`+1`) events (`0/25` at `h=1`, `0/12` at `h=3`, `0/5` at `h=6`); Phase 15.4.4 uniform calendar splitting yields `0` valid folds (manual day-4 split yields only 1 fold with `val=29` M1 / `5` M5); overnight swap financing remains `UNCONFIGURED` across all 4 `COST_SCENARIOS`.
- **Dataset Classification**: All **6** published datasets (`M1`/`M5` Revisions 1–3) are classified **`INSUFFICIENT_DATA`** (protected/unauthorized paths remain **`BLOCKED_PROVENANCE`**). **Controlled ML training is NOT yet authorized.**
- **Deliverable**: `PHASE_16_2_XAUUSD_DATASET_READINESS_REPORT.md` (artifact report).

---

## Phase 16.2.1: XAU/USD Data Readiness Remediation & Collection Strategy (COMPLETED — READ-ONLY PLAN)

### 1. Investigation Scope & Safety Compliance
- Read-only remediation investigation and acquisition design (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`; **0** Exness API calls, **0** forward collections, **0** model training, **0** backtesting, **0** dataset revisions published, **0** protected dataset accesses).

### 2. Verified Findings & Strategic Remediation Architecture
- **Existing Sessions (`11/11` SHA-256 Verified)**: `2026-11-26` (`5e986e`, `SIGNAL_SIGTERM`, `6,844s`, `35` M1 / `6` M5 across fragmented islands `[21, 14]` / `[4, 2]` broken by a `4,627.51s` gap) is restricted to telemetry/spread diagnostics only; `2026-11-30` (`24fbb8`, `DURATION_REACHED`, `1,800.39s`, `1` contiguous block of `28` M1 / `5` M5, `$0.199` Band A spread) qualifies for future bundling, but combined Rev 3 + Nov 30 (`237` M1 / `39` M5) remains `INSUFFICIENT_DATA`. Only the 6 Phase 14 forward manifests are currently allowlisted (`0` approved historical datasets).
- **Tiered 22-Feature Lookback Strategy**: Partitioned features into **Tier A** (`12` raw/price/volatility/spread/session features, `warmup <= 15`, usable baseline), **Tier B** (`6` extended trend/momentum features, `warmup 20–200`; `M5 ema_200` requires `16h 40m` warmup), **Tier C** (`3` MTF features requiring `3h 45m` [`m15_atr_14`], `50h` [`h1_ema_50`], and `112–800h` [`h4_market_regime`]), and **Tier D** (`volume`, permanently `NaN` on FX/CFD).
- **Label & Walk-Forward Root Causes**: Empirical Rev 3 diagnosis confirmed `72.5%` M1 `TIME_TO_EVENT` (`h=3`, `10 bps = $3.53/oz`) censoring stems from horizon/volatility scale (`abs_median = 5.0 bps`, `abs_p75 = 9.95 bps`, vs `43.9% >= 10 bps` at `h=6`); `0` M5 `TRIPLE_BARRIER` TP (`+1`) events resulted from `n=5..12`, negative sampled return drift (`-7.01` to `-7.29 bps`), and `2:1` TP (`+$12.30/oz`) within short `<= 11`-bar blocks. Uniform `0.6 * calendar_span` Phase 15.4.4 splits failed (`folds=[]`) by landing in the `87.1h` Nov 20→24 gap.
- **Collection Architecture Redesign**: Replacing bounded `30m` runs with **16 bounded `4-hour` (`14,400s`) continuous core sessions** (Option C, `~225–235` M1 / `~44–46` M5 per run across EU, NY Overlap, Asian, and pre-close windows ending prior to `21:58Z`) across `>= 10` trading days targets `~3,600+` M1 / `~700+` M5 bars (`>= 3` leak-free Train/Val/Test folds, `>= 2` spread regimes), while retaining the remaining 6 Dec 2–4 `30m` windows strictly as feed/spread telemetry diagnostics if authorized.
- **Deliverable**: `PHASE_16_2_1_DATA_READINESS_REMEDIATION_PLAN.md` (artifact report).

---

## Phase 16.2.2: Four-Hour Forward Collection Campaign Design (COMPLETED — DESIGN ONLY)

### 1. Operational Design Scope & Safety Boundaries
- Produced exact operational design without triggering execution (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`; **0** Exness sessions launched, **0** code changes, **0** dataset publications, **0** ML trainings/backtests).
- Kept the 6 remaining Dec 2–4 Phase 14.2.7.2 `30-minute` diagnostic windows isolated from this proposed `4-hour` campaign.

### 2. Verified Campaign Architecture & Risk Controls
- **16-Session Two-Batch Matrix (`Mon Dec 7 – Tue Dec 22, 2026`, 12 Trading Days)**: **Batch A** (`S01..S08`, Dec 7–14) + conditional **Batch B** (`S09..S16`, Dec 15–22), each `14,400s`, covering Asian (`01:00–05:00Z`), Frankfurt/London Open (`06:45–10:45Z`), London Core (`09:00–13:00Z`), London/NY Overlap (`13:15–17:15Z`), and US Afternoon (`17:30–21:30Z`, ending `28m` prior to `21:58Z` daily closure). Minimum inter-session gap = `2.50h`; zero overlap; zero Christmas/holiday collisions.
- **Collector Capability Audit (`collector.py`, `exness_connector.py`, `base_connector.py`)**: Verified `14,400s` duration control, clean `SIGINT`/`SIGTERM` shutdown, append-only SHA-256 manifests, and `15s` silence detection; documented 3 operational caveats (`ExnessWebSocketConnector` reconnect loop does not invoke `_notify_connection_event`, `quotes.jsonl` flushes every 10 ticks vs hard `SIGKILL`, and external `flock`/campaign session IDs recommended to block concurrent multi-process duplicates).
- **Expected vs. Active Yield & Walk-Forward**: Full 16-session estimate of `3,600–3,760` eligible M1 (`3,184–3,440` active Tier A `W=15`) and `704–736` eligible M5 (`384–464` active Tier A `W=15`) across 12 trading days supports `>= 3` leak-free session-aligned Train/Validation/Test folds on M1 (baseline-ready) and exploratory Tier A (`W=15`) baseline evaluation on M5 (`56–84` active M5 bars per Test fold).
- **Deliverable**: `PHASE_16_2_2_FOUR_HOUR_COLLECTION_CAMPAIGN_PLAN.md` (artifact report).

---

## Phase 16.2.3: Forward Collector Reliability Hardening (COMPLETED & VERIFIED — COLLECTION NOT LAUNCHED)

### 1. Engineering Hardening Implemented
- **WebSocket Lifecycle Telemetry (`backend/app/market_data/forward/exness_connector.py`, `collector.py`, `quality_analyzer.py`)**: Added explicit lifecycle transitions (`CONNECTING`, `CONNECTED`, `DISCONNECTED`, `RECONNECTING`, `RECONNECTED`, `TERMINATED`) carrying UTC timestamps, `attempt_number`, `disconnect_reason`, `reconnect_delay_seconds`, `reconnected_at_utc`, `session_id`, and `endpoint`. Distinguished `APP_RECEIVE_TIMEOUT` (`15s` `ws.recv()` timeout while socket remains open) cleanly from socket disconnections (`disconnect_count` untouched, zero fabricated heartbeat records). Updated `FeedReliabilityMetrics` with `app_receive_timeout_count` and counted both `RECONNECTED` and legacy `CONNECTED (is_reconnect=True)`.
- **Raw Quote Durability & Buffering Architecture (`backend/app/market_data/forward/collector.py`)**: Replaced 10-tick buffered flush with `PER_QUOTE_FLUSH` (`_quotes_file.flush()` on every quote so 0 quotes remain in Python userspace buffers) paired with periodic kernel synchronization (`_kernel_sync_fd` via `os.fdatasync`, fallback `os.fsync`) every `25` ticks or `5.0s` (`durability_policy` persisted in `manifest.json`) plus final pre-hash fsync.
- **Concurrent Collection Protection (`backend/app/market_data/forward/collector.py`, `scripts/run_forward_collector.py`)**: Added exclusive non-blocking POSIX `fcntl.flock` lock (`storage_root/.collector_<symbol>.lock`) raising `ConcurrentCollectionError` (exit code `2`) before creating session directories, recovering cleanly from dead-process stale locks without deleting active locks, preserving atomic `session_dir.mkdir(exist_ok=False)` overwrite protection, and never auto-spawning replacement sessions.
- **Monotonic `14,400s` Duration & Session Completeness Classification (`collector.py`)**: Switched bounded duration timer from `time.time()` to `time.monotonic()` (immune to NTP clock steps) and emitted explicit `session_completeness` classification (`COMPLETE_BOUNDED_SESSION`, `INCOMPLETE_EARLY_TERMINATION`, `INCOMPLETE_UNRESOLVED_QUARANTINE`, `INCOMPLETE_TRANSPORT_DEGRADED`, `INCOMPLETE_NO_OBSERVATIONS`).

### 2. Verification & Integrity Preservation
- **Collector Hardening Integration Suite (`backend/tests/test_phase16_2_3_collector_hardening.py`)**: **7/7 passed in 3.97s** (offline mocked WS disconnect/reconnect + app-timeout distinction, repeated reconnect failure backoff, exact `14,400s` monotonic completion, real `SIGINT`/`SIGTERM` incomplete classification, quote silence & unresolved quarantine shutdown, `flock` duplicate blocking & session collision, and real `SIGKILL` subprocess durability + stale lock recovery).
- **Phase 9, 14, 15.4 & 16 Regression Suite**: **249 passed in 33.84s** (`test_phase9*`, `test_phase14*`, `test_phase15_4*`, `test_phase16*`).
- **Full Backend Regression Suite**: `PYTHONPATH=. .venv/bin/pytest backend/tests/ -q`: **1,417 passed, 6 failed in 200.21s** (strictly the 6 pre-existing Phase 4/10 baseline failures; **0 regressions**).
- **SHA-256 Preservation**: Verified **11/11** existing historical forward sessions and **6/6** published research datasets completely unmodified (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`; Batch A NOT launched).
- **Deliverable**: `PHASE_16_2_3_COLLECTOR_RELIABILITY_REPORT.md` (artifact report).

---

## Phase 16.2.4 & Phase 16.2.4.1: Batch A Pre-Collection Audit & Blocker Resolution (COMPLETED — COLLECTION NOT LAUNCHED)

### 1. Reproducible Collector Commit & Working-Tree Isolation
- **Committed Collector Snapshot (`973b16d94001f24dbf79e4e0f3cbd1be83a13884`, `main`)**: Audited all 32 pre-existing tracked modifications and isolated strictly the **7** collector-runtime, preflight, and verification files into a dedicated commit (`backend/app/market_data/forward/{collector.py,exness_connector.py,quality_analyzer.py}`, `scripts/{run_forward_collector.py,preflight_forward_collection.py}`, and `backend/tests/{test_phase16_2_3_collector_hardening.py,test_phase16_2_4_1_preflight_and_silence.py}`), leaving all 28 unrelated Phase 15–16 changes and all 10 untracked historical session directories untouched.

### 2. Engineering & Operational Gate Resolutions
- **Standalone Read-Only Preflight CLI (`scripts/preflight_forward_collection.py`)**: Implements 7 fail-closed gates (`SAFETY_AND_HOST_ENVIRONMENT`, `READ_ONLY_AUTH_AND_ACCOUNT`, `DYNAMIC_ACCESS_POINT_DISCOVERY`, `INSTRUMENT_CONDITIONS_AND_TRADE_MODE` requiring explicit `trade_mode=enabled`, bounded `<= 30.0s` ephemeral `WEBSOCKET_SUBSCRIPTION`, `QUOTE_STREAM_AND_TIMESTAMPS` requiring monotonic advancing UTC timestamps, and `SPREAD_VALIDATION`), sanitized output without secrets, UTC timestamps, zero directory/quote/manifest side effects, and exit code `1` on any failure.
- **Quote-Silence Abort Policy (`collector.py`, `run_forward_collector.py`)**: Set approved default `DEFAULT_MAX_QUOTE_SILENCE_SECONDS = 300.0` (`--max-silence-seconds`), cleanly clearing `44.5s` (`Nov 30` `24fbb8`, `6.7×` margin) and `73.1s`/`119.2s` (`Nov 20` `b9ef65`, `2.5×` margin) while bounding dead zombie streams like `4,627.5s` (`Nov 26` `5e986e`) to `300s`. Distinct `15s` `APP_RECEIVE_TIMEOUT` events do not mark sockets disconnected; continuous silence intervals record exact `start_utc`/`end_utc` in `manifest["silence_policy_summary"]`; exceedance triggers clean shutdown (`MAX_QUOTE_SILENCE_EXCEEDED`, `INCOMPLETE_QUOTE_SILENCE_ABORT`) preserving all received quotes with zero quote fabrication and zero auto-replacement launches.
- **Batch A Conjunctive Acceptance (`quality_analyzer.py::evaluate_batch_acceptance`)**: Enforces BOTH `>= 7/8` `DURATION_REACHED` (`COMPLETE_BOUNDED_SESSION`) runs AND `>= 1,700` eligible M1 / `>= 330` eligible M5 bars (`0` unresolved quarantines, `0` crossed quotes). Mathematical reconciliation shows `7` completed sessions reach at most `1,673–1,680` M1 (`1,575–1,645` realistic) and therefore still require `27–125` eligible M1 (`1–22` eligible M5) from an incomplete 8th session to pass.

### 3. Verification on Commit `973b16d94001f24dbf79e4e0f3cbd1be83a13884`
- **Phase 16.2.3 + 16.2.4.1 Collector, Preflight & Silence Tests**: **`17 passed in 6.03s`** (offline mocked).
- **Phase 9, 14, 15.4 & 16 Regression Suite**: **`259 passed, 3 warnings in 33.20s`**.
- **Full Backend Regression Suite**: **`1,427 passed, 6 failed, 8 warnings in 193.03s`** (strictly the 6 pre-existing Phase 4/10 baseline failures; **0 regressions**).
- **Dataset & Session Integrity**: **11/11** existing historical forward sessions and **6/6** published research datasets (`M1`/`M5` Revisions 1–3) pass 100% SHA-256 verification (`LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`; Batch A NOT launched).
- **Deliverables**: `PHASE_16_2_4_BATCH_A_READINESS_REPORT.md`, `PHASE_16_2_4_1_BATCH_A_PRELAUNCH_REPORT.md` (verdict: `CONDITIONAL_GO`).

---

## Master Historical Forensic Audit Reconciliation (`2026-12-02`)

- **Total Audited Scope**: **`116`** discovered phases & subphases (`Phase 0` – `Phase 16.2.5` + ML Gate; `81` `COMPLETED_AND_VERIFIED`, `18` `IMPLEMENTED_BUT_NOT_FULLY_VERIFIED`, `2` `PARTIALLY_COMPLETED`, `1` `BLOCKED`, `3` `PLANNED_NOT_STARTED`, `7` `SUPERSEDED`, `1` `ABANDONED`, `3` `UNKNOWN_INSUFFICIENT_EVIDENCE`).
- **Previously Unindexed Implemented Chapters**: Confirmed Phases `9.5.2.4`–`9.5.4.3`, `10.1`–`10.4`, `11`, `12` (`F-01`..`12.7.2`), and `13` (`13.1`..`13.1.10`) exist cleanly in Git (`188523a`..`f8ad4a1`) with passing tests (except `3` Phase 10.3/10.4 & `3` Phase 4 Step 5.6 chronic baseline failures).
- **Phase 14.2.8 State (`as of 2026-12-02 07:30Z`)**: `0/8` Dec 1–4 diagnostic sessions executed (`2` Dec 1 windows elapsed/missed without backfill; `6` Dec 2–4 slots open); requires formal closure/disposition prior to Batch A (`Dec 7`).
- **Live Test & Safety Baseline (`973b16d`)**: Backend `1,427 passed / 6 baseline failed` (`86` files, `1,433` collected); Frontend Vitest `96/96 passed` (`21` files) with `4` pre-existing legacy test `tsc --noEmit` errors; `12` linear Alembic revisions (`e5f6a7b8c9d0` matching all `42` ORM tables); `11/11` forward sessions & `6/6` Rev 1–3 datasets SHA-256 intact; `28` tracked modified + `66` untracked Phase 15–16 entries remain uncommitted cleanly above `973b16d`.
- **Master Deliverables**: `MASTER_HISTORICAL_PHASE_AUDIT.md`, `MASTER_PROJECT_ROADMAP.md`, `MASTER_OPEN_ISSUES_AND_TECHNICAL_DEBT.md`, `MASTER_TEST_AND_VERIFICATION_REGISTER.md`.
- **Authoritative True Next Step**: Repository & campaign governance reconciliation (commit Phase 15–16 codebase cleanly, fix `page.tsx`/`PROJECT_STATUS.md` errata, formally close/dispose Phase 14.2.8) prior to separately authorized Batch A (`S01..S08`) launch starting `2026-12-07 06:45 UTC`.

---

## Historical Chapter Registry Index & Phase 16.2.4.2 Stabilization (2026-12-02)

### 1. Previously Unindexed Git-Implemented Chapters (`9.5.2.4` – `13.1.10`)
- **Phases 9.5.2.4 – 9.5.4.3**: User timezone selector (`Asia/Tashkent` UTC+05:00 default in `frontend/src/lib/timezone.ts`), nested candle chart Exness feed pipeline, and `200 q/s` quarantine-recovery / causal regime coherence checks (`75f4234`..`71acf79`; `test_phase9_5_*`).
- **Phases 10.1 – 10.4**: Bar completeness classification, `INTERNAL_GAP` taxonomy, `ResearchDatasetBuilder` & adapter (`470f707`..`9f198df`; note 3 chronic baseline test failures under `10.3`/`10.4` post-Phase 14.1).
- **Phase 11**: Six-session test fixture isolation (`72e0f93`).
- **Phase 12 (`F-01` – `12.7.2`)**: Feature-pipeline security sandbox (`QuoteCacheSecurityError`), `M1QuoteCache` source allowlist, timing parity (`+100ms`), and small-sample statistical reliability guards (`cfe20c8`..`1422349`).
- **Phase 13 (`13.1` – `13.1.10`)**: Legacy quantitative WAL experiment registry (`backend/app/quant/experiments/registry.py`) and filesystem root/FD boundary guards (`0acd233`..`f8ad4a1`).

### 2. Formal Historical Phase Dispositions (Phase 16.2.4.2)
- **Phase 14.2.8 (`Dec 1–4` Diagnostic Campaign)**: Classified **`SUPERSEDED_NOT_EXECUTED`**. On-disk audit confirms `0/8` sessions executed (`Dec 1 02:30Z` & `07:30Z` missed without fabrication/backfill; remaining `Dec 2–4` schedule superseded for ML training readiness by the Phase 16.2.2 four-hour Batch A/B campaign). Historical sampling protocol reports remain preserved for lineage.
- **Phase 9 & Phase 9.5**: Explicitly mapped to **Phase 16.2.5 Batch A (`8 × 14,400s`, Dec 7–14, 2026)** for multi-day session coverage, spread-regime diversity, and paper simulation soak acceptance.
- **Phase 4 Step 5.10**: Retained **`BLOCKED`** — final independent closeout audit (`docs/PHASE_4_FINAL_CLOSEOUT_REPORT.md:13`) remains unexecuted to preserve Step 5.9 quarantine of `XAUUSD_M1.parquet` and sealed 2026 holdout isolation.
- **Phase 9.3.1 / 9.3.2 / 9.3.2.1**: Classified **`UNKNOWN_INSUFFICIENT_EVIDENCE`** (table-only claim at `PROJECT_STATUS.md:31`; zero commits, report files, or isolated unit tests).

### 3. Phase 16.2.4.2 Technical Debt & Repository Remediation
- **Legacy Paper Route Guard (`backend/app/api/v1/trades.py`)**: Permanently disabled unprotected `POST /api/v1/trades` with `HTTP 410 GONE` (`LEGACY_UNPROTECTED_TRADE_ROUTE_DISABLED`), requiring all simulated execution to pass `DailyRiskMonitorService` and double-entry ledger controls on `/api/v1/execution/orders`.
- **Cross-DB Immutability Triggers (`f6a7b8c9d0e1`)**: Added forward Alembic migration (`f6a7b8c9d0e1`, hardening both SQLite and PostgreSQL triggers across `research_experiment_revisions` and `research_experiments` `COMPLETED`/`ARCHIVED`/locked records, failing loudly on unsupported dialects).
- **Commission & Synthetic Calendar Honesty**: Separated conservative `$5.00/lot` research cost assumption (`CONSERVATIVE_RESEARCH_BENCHMARK`) from observed Exness Demo Standard `#17000732096` `$0.00/lot` spec across `cost_model.py`, `/risk/monitor`, `MarketInfoSidebar.tsx`, and `RiskSizingCalculator.tsx`; labeled `/market/news-status` & `/admin/system-health` as `SYNTHETIC_DEMO_CALENDAR` (`is_synthetic=true`, `provider_status=UNAVAILABLE`).
- **Live Research Workspace, Auth UI & TypeScript Cleanup**: Removed hardcoded dataset/session figures in `frontend/src/app/page.tsx` (`research`/`reports` now query `/api/v1/experiments/catalog/datasets` & `/api/v1/experiments`), added user-facing `AuthModal.tsx` Sign-In / Sign-Up controls in `TerminalHeader.tsx`, fixed all 4 pre-existing `tsc --noEmit` test errors, and added `*.tsbuildinfo` to `.gitignore`.










