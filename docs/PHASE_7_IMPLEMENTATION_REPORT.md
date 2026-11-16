# Phase 7: Monitoring, Signal Lifecycle & Admin Control Plane
## Implementation, Integration, Validation & Closeout Report

**Date**: 2026-11-16  
**Primary Instrument**: XAU/USD Gold (Spot Metal in USD / Troy Ounce)  
**Status**: COMPLETE & VERIFIED  
**Repository Branch**: `main`  
**Incident Classification**: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`  
**Execution Boundary**: `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper` (Strict Local Simulation Only; Zero Broker Execution; Zero MT5 `order_send`)  
**Operating Constraints**: 100% Free-First, Local-First, Zero-Budget Compliance  

---

## 1. Executive Summary

Phase 7 of the institutional XAU/USD quantitative trading platform delivers a robust, real-time monitoring and governance framework spanning three integrated capabilities:
1. **Persistent Signal Lifecycle Monitor**: Complete, deterministic tracking of all approved pre-trade decision candidates from the Phase 5 decision synthesizer through their simulated lifecycle:
   $$\text{PENDING} \longrightarrow \text{ACTIVE} \longrightarrow \{\text{HIT\_TP}, \text{HIT\_SL}, \text{EXPIRED}, \text{CANCELLED}\}$$
   Evaluating transitions against causal Bid/Ask quotes and OHLC bars with strictly conservative same-bar tie-breaking (`BAR_CONSERVATIVE_STOP_FIRST`).
2. **Administrative Control Plane & RBAC Governance**: Role-based access control protecting platform health diagnostics, model registry visibility, emergency killswitch halt latches, and strictly bounded risk-policy configuration with cryptographic, immutable audit logging (`admin_audit_logs`, `risk_policy_versions`).
3. **Real-Time Event Broadcasting**: An authenticated WebSocket delivery engine (`/api/v1/ws`) broadcasting market quotes, decision events, lifecycle transitions, and risk state to frontend clients with explicit `LOCAL_SIMULATION` provenance metadata.
4. **Institutional Frontend UI**: Next.js 15 terminal integration featuring the `LifecycleMonitor` table with state filtering and audit drill-downs, an `AdminControlPlane` dashboard at `/admin`, and real-time WebSocket connectivity status in the terminal header.

---

## 2. Architecture & Data Model

### 2.1 Database Relational Schema & Alembic Migration
Alembic migration `2026_11_16_1600-c7d2039e1f82_phase7_signal_lifecycle_and_admin_audit.py` (revision `c7d2039e1f82`) introduced four relational tables:

1. **`signal_lifecycles`**:
   - `id`: UUID primary key.
   - `decision_id`: Foreign key reference to synthesis candidate.
   - `symbol`: Instrument identifier (`XAUUSD`).
   - `direction`: Directional candidate (`BUY` / `SELL`).
   - `lifecycle_state`: Enum (`PENDING`, `ACTIVE`, `HIT_TP`, `HIT_SL`, `EXPIRED`, `CANCELLED`).
   - `entry_reference_price`, `take_profit_price`, `stop_loss_price`, `volume_lots`.
   - `activated_at`, `activation_price`, `resolved_at`, `exit_price`, `simulated_pnl_usd`.
   - `resolution_method`: Enum (`EXACT_QUOTE`, `BAR_CONSERVATIVE_STOP_FIRST`, `VERTICAL_HORIZON_EXPIRY`, `PRE_BLACKOUT_SWEEP`).
   - `barrier_fingerprint`, `risk_policy_fingerprint`.
   - `is_simulation`: Hardcoded `True` to prevent confusion with broker positions.

2. **`signal_lifecycle_events`**:
   - `id`: UUID primary key.
   - `lifecycle_id`: Foreign key referencing `signal_lifecycles.id`.
   - `from_state`, `to_state`: Transition state pairs.
   - `observation_timestamp`: Causal timestamp of market observation.
   - `market_price`: Executable market quote at transition.
   - `trigger_reason`: Audit description (e.g., `"LONG_TAKE_PROFIT_BID_REACHED"`, `"BAR_TOUCH_CONSERVATIVE_STOP_LOSS"`).
   - `resolution_method`: Resolution taxonomy identifier.
   - `metadata`: JSON payload containing detailed intrabar touch points.

3. **`admin_audit_logs`**:
   - `id`: UUID primary key.
   - `user_id`, `actor_email`: Identity of authenticated administrative actor.
   - `action`: Administrative action identifier (`KILLSWITCH_HALT`, `KILLSWITCH_CLEAR`, `RISK_POLICY_UPDATE`).
   - `target_resource`: Resource string (e.g., `account:primary_account:portfolio:primary_portfolio`, `risk_policy:v1.1`).
   - `before_state`, `after_state`: JSON state capture.
   - `reason`: Mandatory audit reason (minimum 5 characters).
   - `ip_address`, `created_at`.

4. **`risk_policy_versions`**:
   - `id`: UUID primary key.
   - `version`: Monotonically increasing version tag (`v1.0`, `v1.1`, ...).
   - `configuration_fingerprint`: 16-character SHA-256 fingerprint.
   - `parameters`: Immutable JSON configuration snapshot.
   - `change_reason`: Mandatory explanation.
   - `approved_by_admin`: Admin actor email.

### 2.2 Lifecycle Transition Semantics & Bid/Ask Mechanics

To maintain institutional fidelity, all lifecycle evaluations strictly obey executable market prices:
- **BUY Candidates**:
  - Admission: Enters as `PENDING`.
  - Activation: Triggered when `executable_ask <= entry_reference_price`. Activation price is recorded as `executable_ask`.
  - Take-Profit: Triggered when `executable_bid >= take_profit_price`. Exit price is recorded as `executable_bid`.
  - Stop-Loss: Triggered when `executable_bid <= stop_loss_price`. Exit price is recorded as `executable_bid`.
- **SELL Candidates**:
  - Admission: Enters as `PENDING`.
  - Activation: Triggered when `executable_bid >= entry_reference_price`. Activation price is recorded as `executable_bid`.
  - Take-Profit: Triggered when `executable_ask <= take_profit_price`. Exit price is recorded as `executable_ask`.
  - Stop-Loss: Triggered when `executable_ask >= stop_loss_price`. Exit price is recorded as `executable_ask`.
- **Ambiguous-Bar Conservative Resolution (`BAR_CONSERVATIVE_STOP_FIRST`)**:
  - When an incoming OHLC bar's high and low encompass both the take-profit and stop-loss levels, the platform conservatively assumes the stop-loss was touched first.
  - This guarantees that no optimistic edge or intrabar path assumption is credited to the strategy.
- **Vertical Horizon Expiry**:
  - Bars or quotes observed after the designated expiry horizon transition `ACTIVE` or `PENDING` orders to `EXPIRED`.
- **Pre-Blackout Sweep**:
  - Approaching high-impact economic news releases transition unfulfilled `PENDING` or `ACTIVE` lifecycles to `CANCELLED`.

---

## 3. Admin Control Plane Governance

### 3.1 Role-Based Access Control (RBAC)
- Admin endpoints (`/api/v1/admin/*`) require the `admin` role JWT claim.
- Non-admin users attempting access receive `HTTP 403 Forbidden`.
- Unauthenticated requests receive `HTTP 401 Unauthorized`.

### 3.2 System Health Diagnostics (`GET /api/v1/admin/system-health`)
Provides end-to-end operational telemetry:
- Database connection status and engine latency.
- WebSocket broadcaster connectivity and client counts.
- Risk engine state machine status (`NORMAL`, `HEAT_WARNING`, `VOLATILITY_RESTRICTED`, `HALTED`).
- Zero-budget compliance enforcement (`ALLOW_PAID_DATA=False`, `ALLOW_PAID_APIS=False`, `100%_FREE_FIRST_COMPLIANT`).

### 3.3 Emergency Kill Switch (`POST /api/v1/admin/killswitch`)
- **HALT Action**:
  - Atomically trips the `ADMIN_KILL_SWITCH` trigger with severity `HALT` and fault domain `ADMIN_MANUAL`.
  - Immediately transitions the platform risk state to `HALTED`.
  - Freezes all new candidate generation and rejects order admissions.
  - Requires mandatory explanation (`reason`, 5–500 chars).
- **CLEAR Action**:
  - Initiates audited recovery via `PlatformRecoveryManager.administrative_clear_halt`.
  - Clears active triggers and transitions the platform into `PROBATIONARY_RECOVERY` (0.50x risk budget).
  - Strictly prohibits casual unhalting directly to full risk allocation.

### 3.4 Bounded Risk Policy Governance (`GET/POST /api/v1/admin/risk-policy`)
Administrators can adjust only strictly allowlisted, bounded risk parameters:
- `max_per_trade_risk_fraction`: $\in [0.1\%, 3.0\%]$ (default 1.0%).
- `max_portfolio_heat_fraction`: $\in [1.0\%, 8.0\%]$ (default 4.0%).
- `max_consecutive_losses`: $\in [2, 10]$ (default 3).
- `max_quote_staleness_seconds`: $\in [1.0, 30.0]$ seconds (default 5.0s).

Out-of-bounds parameters are rejected at the Pydantic API boundary with `HTTP 422`. Each valid update creates a new immutable version record with SHA-256 policy fingerprint recomputation and an audit log entry.

---

## 4. Real-Time WebSocket Infrastructure (`/api/v1/ws`)

### 4.1 Specification
- Standardized message envelope:
  ```json
  {
    "schema_version": "v1.0",
    "sequence": 142,
    "event_type": "lifecycle:transition",
    "source": "LOCAL_SIMULATION",
    "payload": { ... },
    "published_at": "2026-11-16T15:30:00.000000Z"
  }
  ```
- Explicit `LOCAL_SIMULATION` provenance tag on every broadcasted envelope.
- Topics:
  - `market`: Real-time quote and candle observations.
  - `signals`: Synthesis decision candidates.
  - `lifecycle`: Simulated state transitions.
  - `risk`: Platform risk state updates and alerts.
  - `news`: Economic blackout status changes.
  - `admin`: Administrative actions (restricted to users with `admin` role).

---

## 5. Frontend Terminal Integration

- **`LifecycleMonitor.tsx`**:
  - Real-time display of simulated trades with direction, volume, reference prices, and realized PnL.
  - Multi-state filter buttons (`ALL`, `PENDING`, `ACTIVE`, `HIT_TP`, `HIT_SL`, `EXPIRED`, `CANCELLED`).
  - Expandable event audit trail showing timestamped transitions.
  - Clear watermark: `LOCAL SIMULATION ONLY`.
- **`AdminControlPlane.tsx` & `/admin` Route**:
  - Real-time diagnostics dashboard.
  - Two-step emergency kill switch confirmation modal with mandatory audit justification.
  - Interactive bounded policy modification form.
  - Phase 4 Model Registry viewer.
  - Chronological cryptographic audit log table.
- **`useWebSocket.ts`**:
  - Client-side hook managing auto-reconnect backoff, topic subscription, and 15s ping/pong heartbeat.

---

## 6. Verification and Regression Testing

### 6.1 Backend Pytest Suites
- **Phase 7 Dedicated Tests (`backend/tests/test_phase7_*.py`)**:
  - `test_admin_rbac_protection`: Verified 401/403/200 RBAC security.
  - `test_admin_killswitch_activation_and_audit`: Verified HALT/CLEAR, reason requirement, and audit logging.
  - `test_risk_policy_configuration_management`: Verified bounded updates, version incrementation, and fingerprint generation.
  - `test_admin_models_registry_listing`: Verified Phase 4 model registry queries.
  - `test_lifecycle_pending_creation_and_wait_rejection`: Verified admission gates.
  - `test_buy_lifecycle_activation_and_hit_tp`: Verified Ask entry and Bid TP exit.
  - `test_sell_lifecycle_activation_and_hit_sl`: Verified Bid entry and Ask SL exit.
  - `test_ambiguous_bar_resolves_conservative_stop_first`: Verified stop-first tie breaking.
  - `test_vertical_horizon_expiry`: Verified vertical timeout expiry.
  - `test_lifecycle_rest_api_endpoints`: Verified REST endpoints.
  - `test_websocket_anonymous_and_authenticated_connection`: Verified WebSocket connectivity.
  - `test_websocket_rbac_topic_subscription`: Verified RBAC topic filtering.
  - `test_websocket_envelope_and_broadcast_manager`: Verified envelope and sequencing.
  - **Result: 13 passed in 2.14s**.
- **Phase 5 & 6 Safe Regression Suites**:
  - Ran 290 existing unit and integration tests across risk, sizing, barriers, news blackout, and API routers.
  - **Result: 290 passed in 5.11s**.

### 6.2 Frontend Testing & Build Verification
- **Vitest Unit Test Suites**:
  - 8 test files (`LifecycleMonitor.test.tsx`, `AdminControlPlane.test.tsx`, `DecisionHUD.test.tsx`, `TerminalHeader.test.tsx`, `RiskSizingCalculator.test.tsx`, `NewsMarketQualityHUD.test.tsx`, `RegimeMTFMatrix.test.tsx`, `DrawingToolbar.test.tsx`).
  - **Result: 13 tests passed across 8 test suites**.
- **Next.js Production Build (`next build`)**:
  - Compiled successfully with 0 TypeScript and 0 lint errors.
  - Static and dynamic routes generated cleanly: `/` (Terminal) and `/admin` (Admin Control Plane).

---

## 7. Deliverables Summary

| Capability | Files Created / Modified | Deliverable Summary |
|---|---|---|
| Database Models & Migrations | `backend/app/models/lifecycle.py`<br>`backend/app/models/admin_audit.py`<br>`backend/alembic/versions/2026_11_16_1600-c7d2039e1f82_...py` | 4 relational tables, Alembic migration `c7d2039e1f82` |
| Signal Lifecycle Domain | `backend/app/quant/lifecycle/models.py`<br>`backend/app/quant/lifecycle/service.py`<br>`backend/app/api/v1/lifecycle.py` | State machine, Bid/Ask matching, conservative same-bar resolution, REST API |
| Admin Control Plane | `backend/app/schemas/admin.py`<br>`backend/app/api/v1/admin.py` | RBAC admin router, killswitch with recovery, bounded policy updates, model registry |
| Real-Time WebSocket | `backend/app/realtime/events.py`<br>`backend/app/realtime/connection_manager.py`<br>`backend/app/api/v1/websocket.py` | Authenticated `/api/v1/ws` broadcaster, topic RBAC filtering, `LOCAL_SIMULATION` envelope |
| Frontend Components & UI | `frontend/src/lib/types.ts`<br>`frontend/src/lib/api.ts`<br>`frontend/src/hooks/useWebSocket.ts`<br>`frontend/src/components/terminal/LifecycleMonitor.tsx`<br>`frontend/src/components/terminal/AdminControlPlane.tsx`<br>`frontend/src/components/terminal/TerminalHeader.tsx`<br>`frontend/src/app/page.tsx`<br>`frontend/src/app/admin/page.tsx` | Next.js 15 terminal lifecycle widget, `/admin` control dashboard, real-time connection status |
| Tests & Verification | `backend/tests/test_phase7_*.py`<br>`frontend/src/tests/LifecycleMonitor.test.tsx`<br>`frontend/src/tests/AdminControlPlane.test.tsx` | 13 backend tests, 13 frontend tests, Next.js production build passing |

---

## 8. Transition to Phase 8

Phase 7 is officially COMPLETE and verified. The platform now provides an end-to-end auditable framework ready for Phase 8: **Paper Trading Validation**, where the local simulated execution engine will track forward forward-testing sessions without broker execution.
