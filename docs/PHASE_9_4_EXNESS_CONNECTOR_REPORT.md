# Phase 9.4: Native Exness Read-Only XAUUSD Market Data Connector Report

**Implementation Date**: 2026-11-17T13:48:00+05:00  
**Phase Baseline HEAD**: `59f5437584babb7ba66770c75df6e113307f2268`  
**Host Environment**: Linux Ubuntu 24.04.4 LTS (Noble Numbat), Kernel 6.17.0-35-generic x86_64 (Bare Metal)  
**Operating Mode**: Native Linux (Zero Wine, Zero Windows, Zero MT5 Bridge dependency)  
**Safety Constraints**: Strictly Read-Only (`ALLOW_PAID_DATA=false`, `LIVE_TRADING_ENABLED=false`, `TRADING_MODE=paper`)  
**Phase 9.4 Classification**: `PHASE_9_4_IMPLEMENTATION_ACCEPTED`  
**Forward Market Validation Status**: `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED` (Preserved until continuous multi-session evaluation)

---

## 1. Executive Summary

Phase 9.4 successfully implemented and integrated a native Linux, strictly read-only market-data connector for the Exness Trader API into the quantitative platform. The connector establishes genuine forward market-data streaming for `XAUUSD` without any external Windows or MetaTrader desktop bridge requirements.

### Key Deliverables:
1. **Ed25519 Request Signing (`ExnessSigner`)**: Full implementation of official Exness Ed25519 asymmetric signature authentication supporting 128-hex character private keys, unpadded base64url payload encoding, exact path/query signing, fresh millisecond timestamping, and SHA-256 body hashing (`EMPTY_BODY_HASH`).
2. **Strictly Read-Only REST Client (`ExnessReadOnlyRestClient`)**: Enforces an explicit regex path allowlist for read-only configuration, limits, conditions, and candle endpoints. Any invocation of `POST`, `PUT`, `PATCH`, or `DELETE`, or access to execution endpoints (`/orders`, `/positions`, `/transfers`) immediately raises `ReadOnlySecurityError`.
3. **Dynamic Access Point Discovery**: Implements runtime resolution of account-assigned Access Points (`GET /v1/trading/access-point?account_id={account_id}`) against the configurable DNS gateway host (`https://api.exness-api.com`), caching the result in memory for the application lifecycle.
4. **Native WebSocket Live Tick Connector (`ExnessWebSocketConnector`)**: Connects to `wss://{access_point}/v1/server-events/accounts/{account_id}/ws/ticks` with subprotocol `exness-ws-protocol`, authenticates via signed GET handshake, subscribes to `XAUUSD`, parses incoming ticks, normalizes to canonical `ForwardQuote` with `provenance=DataProvenance.LIVE_SOURCE`, and dispatches quotes to subscribers.
5. **Pipeline Integration**: Ingested ticks flow directly through [`QuoteValidator`](file:///home/abbosov/work/trade/backend/app/market_data/forward/validator.py), [`ObservationDeduplicator`](file:///home/abbosov/work/trade/backend/app/market_data/forward/deduplicator.py), [`CausalBarResampler`](file:///home/abbosov/work/trade/backend/app/market_data/forward/resampler.py), and the Phase 8 paper execution admission gate.

---

## 2. Real Exness Integration Smoke Test Evidence

A bounded real connectivity test was executed against the Exness Trader API using the verified Demo Standard account:

```text
==================================================
PHASE 9.4 REAL EXNESS INTEGRATION SMOKE TEST
==================================================

1. Gateway & Access Point Discovery:
   Discovered Access Point: https://ap-58ee8e27.exness-api.com

2. Account Verification:
   Account ID: 17000732096
   Is Demo: True
   Account Name: Works

3. XAUUSD Availability:
   Total instruments: 337
   Exact 'XAUUSD' present: True

4. Instrument Conditions:
   Instrument: XAUUSD
   Contract size: 100
   Volume min/max/step: 0.01/200/0.01
   Point digits: 3

5. Historical M1 Candles:
   Candles returned: 16
   Latest candle close: Bid=3867.367, Ask=3867.607, Time=2026-11-17T08:43:00+00:00

6. Live XAUUSD WebSocket Ingestion & Pipeline Integration:
   Starting connector asynchronously...
   Listening for live WebSocket ticks...
   Test elapsed: 17.0s
   Total live ticks received: 20
   First tick time: 2026-11-17T08:43:08.755000+00:00
   Last tick time:  2026-11-17T08:43:23.728000+00:00
   Latest Bid/Ask:  Bid=3867.395, Ask=3867.635
   Calculated spread: 0.240 USD
   Average inter-tick interval: 0.759s
   Maximum inter-tick interval: 1.511s
   Quote Provenance: LIVE_SOURCE

7. Platform Service State:
   Service latest quote: Bid=3867.395, Ask=3867.635
   Feed health state: HEALTHY
   Feed provenance: LIVE_SOURCE
   Forward execution gate admission: eligible=True, reason=None

   Stopping connector...
   Connector stopped cleanly.
==================================================
```

---

## 3. Architecture & Data Flow

```
┌──────────────────────────────────────────────────────────────────┐
│                   Exness Trader API Gateway                      │
│                  (https://api.exness-api.com)                    │
└─────────────────────────────────┬────────────────────────────────┘
                                  │ GET /v1/trading/access-point
                                  ▼
┌──────────────────────────────────────────────────────────────────┐
│             Resolved Dynamic Access Point Endpoint               │
│               (https://ap-58ee8e27.exness-api.com)               │
└────────────────┬─────────────────────────────────┬───────────────┘
                 │                                 │
     Signed HTTP GET Handshake                     │ Signed REST GET
  (exness-ws-protocol subprotocol)                 │ (Historical M1 Candles & Specs)
                 ▼                                 ▼
┌─────────────────────────────────┐   ┌────────────────────────────┐
│    ExnessWebSocketConnector     │   │  ExnessReadOnlyRestClient  │
│  (BaseMarketDataConnector)      │   │  (Strict Path Allowlist)   │
│  - is_read_only = True          │   │  - Rejects POST/PUT/DELETE │
│  - Zero Order Methods           │   │  - Rejects /orders, /pos   │
└────────────────┬────────────────┘   └────────────────────────────┘
                 │
                 │ Normalized ForwardQuote (LIVE_SOURCE)
                 ▼
┌──────────────────────────────────────────────────────────────────┐
│                     QuoteValidator & Deduplicator                │
│  - Validates Ask > Bid, non-zero, positive, finite, freshness    │
│  - Detects sequence gaps, clock skew, price spikes, anomalies    │
└────────────────────────────────┬─────────────────────────────────┘
                                 │
                                 ▼
┌──────────────────────────────────────────────────────────────────┐
│                    CausalBarResampler (M1 / M5)                  │
│  - Forms causal forward bars with dual Bid/Ask OHLC bounds       │
│  - Incremental Microstructure Pipeline (Spread, ATR, Parkinson)  │
└────────────────────────────────┬─────────────────────────────────┘
                                 │
                                 ▼
┌──────────────────────────────────────────────────────────────────┐
│                 Forward Execution Gate (Phase 8)                 │
│  - Strictly requires LIVE_SOURCE and HEALTHY/DEGRADED state      │
│  - Fails closed on feed drop; preserves paper positions intact   │
└────────────────────────────────┬─────────────────────────────────┘
                                 │
                                 ▼
┌──────────────────────────────────────────────────────────────────┐
│             Frontend UI & Authenticated Outbox Streams           │
│  - Real-time Bid/Ask, Spread, and LIVE SOURCE badge display      │
│  - Clean transition to FEED OFFLINE upon disconnect              │
└──────────────────────────────────────────────────────────────────┘
```

---

## 4. Contract Specifications & Physical Units

| Specification Parameter | Verified API Value | Platform Physical Meaning |
|---|---|---|
| **Instrument Symbol** | `XAUUSD` | Spot Gold vs US Dollar |
| **Contract Size** | `100` | 1.00 lot = 100 troy ounces of Gold |
| **Minimum Volume** | `0.01` | 0.01 lot = 1.0 troy ounce |
| **Maximum Volume** | `200` | 200.00 lots = 20,000 troy ounces |
| **Volume Step** | `0.01` | 0.01 lot step increments (1.0 oz) |
| **Price Precision** | `point_digits = 3` | 3 decimal places ($0.001 USD tick size) |
| **Calculation Mode** | `forex` | Notional = $\text{Volume} \times 100 \times \text{Price}$ |
| **Account Tier** | `Demo Standard` | 0.00 commission / lot (pure spread remuneration) |

---

## 5. Security & Boundary Compliance

1. **Broker Execution Incapability**: The Exness connector codebase contains **zero** order-submission methods. Calls to `order_send()`, `order_modify()`, or `order_close()` raise `ReadOnlySecurityError`.
2. **REST Allowlist Security**: Any HTTP method other than `GET`, or any path outside `/v1/trading/access-point`, `/v1/configuration/...`, or `/v1/market-data/candles`, is fatally rejected by `ExnessReadOnlyRestClient`.
3. **Live Trading Protection**: `LIVE_TRADING_ENABLED=false` remains strictly enforced via Pydantic validator in `backend/app/core/config.py`.
4. **Data Isolation**: Persistent forward market data is routed to PostgreSQL `forward_market_quotes` and isolated local store `data/forward_market/exness/XAUUSD/`.
5. **Phase 4 Data Protection**: Zero read, write, or query access made to protected Phase 4 data (`data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, raw 2026 data, `development_dataset.parquet`). Incident classification maintained: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
6. **Docker & Host Isolation**: The adjacent `royal_tashkent_hotel_web` Docker containers were untouched and undisturbed.
7. **Zero-Budget Compliance**: Operates completely under free demo access; zero paid data or API subscriptions required ($0.00).

---

## 6. Verification Metrics

- **Dedicated Phase 9.4 Backend Tests**: **11 / 11 passed (100%)** in 0.55s.
- **Full Phase 9 Backend Test Suite**: **54 / 54 passed (100%)** in 2.08s.
- **Full Backend Regression Test Suite**: **949 / 949 passed (100%)** in 252.09s.
- **Frontend Test Suite (Vitest)**: **28 / 28 passed (100%)** in 4.79s across 11 test files.
- **Next.js 15 Production Build**: Compiled successfully (0 errors) in 4.0s.
- **Real Exness Integration Smoke Test**: 20 live ticks ingested, verified, and gated.

---

## 7. Status Declaration

- **Phase 9.4 Classification**: **`PHASE_9_4_IMPLEMENTATION_ACCEPTED`**
- **Forward Market Validation Status**: **`GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`**  
  *(Preserved institutional integrity: Implementation of the native connector is accepted; formal validation will follow once extended multi-session live forward observations are recorded and verified)*
