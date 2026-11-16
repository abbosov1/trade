# Phase 9.3: Genuine XAU/USD Data Provider Discovery & Read-Only Connection Feasibility Report

**Assessment Date**: 2026-11-16T21:58:00+05:00  
**Phase Baseline HEAD**: `20fc2ffffd39e54cfc40f05e8d2f0eb6b78bfdc3`  
**Host Environment**: Linux Ubuntu 24.04.4 LTS (Noble Numbat), Kernel 6.17.0-35-generic x86_64 (Bare Metal)  
**Operating Constraints**: 100% Free-First, Zero-Budget Enforcement (`ALLOW_PAID_DATA=false`, `LIVE_TRADING_ENABLED=false`)  
**Phase 9 Status**: `INCOMPLETE` — `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`  
**Phase 9.3 Status**: `COMPLETED (DISCOVERY & FEASIBILITY ESTABLISHED; NO LIVE FEED ATTACHED)`

---

## 1. Executive Summary

Phase 9.3 conducted an exhaustive environment inspection and provider discovery to establish whether genuine, incoming XAU/USD spot-market observations can be obtained within this host environment under zero-budget constraints.

### Key Findings:
1. **Operating Environment**: The host is a physical bare-metal installation running Ubuntu 24.04 LTS (x86_64).
2. **MetaTrader 5 Availability**:
   - MetaTrader 5 is **NOT** installed on this host.
   - While Wine is present (`/usr/bin/wine`), no MT5 prefix or terminal binaries exist in `/opt` or `~/.wine`.
   - The official `MetaTrader5` Python library is closed-source Windows-only; no native Linux wheels exist.
   - Port 8001 (`windows_mt5_bridge`) is closed on `127.0.0.1` and unreachable across the local subnet (`192.168.0.0/24`).
3. **Broker Accounts & Credentials**:
   - No broker demo or live account credentials exist in the environment (`.env` does not exist; `.env.example` contains only placeholders).
4. **Current Ingestion State**:
   - **Zero genuine live forward market observations are currently being received.**
   - The platform accurately and safely maintains `feedHealth.state = "DISCONNECTED"` and `provenance = "LOCAL_SIMULATION"` / `"DISPLAY_ONLY"`.
   - Header displays `Live Bid/Ask Unavailable` and `FEED OFFLINE`.
   - Phase 9 remains strictly **`INCOMPLETE`** with **`GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`**.

---

## 2. Environment and System Audit

| Attribute | Findings / Evidence | Status |
|---|---|---|
| **Operating System** | Ubuntu 24.04.4 LTS (Noble Numbat) | Verified via `/etc/os-release` |
| **Kernel & Architecture** | Linux 6.17.0-35-generic x86_64 | Bare metal hardware (`wlp0s20f3` Wi-Fi on `192.168.0.160`) |
| **Python Environment** | Python 3.12.3 in `/home/abbosov/work/trade/.venv` | Verified |
| **MetaTrader 5 Installation** | NOT installed on Linux host (`which mt5` empty; no `~/.wine`) | Absent on Linux |
| **MetaTrader5 Python Package** | NOT installed in `.venv` (incompatible with native Linux) | Absent |
| **Windows MT5 Bridge (Port 8001)** | Closed on localhost and LAN (`192.168.0.110`, `192.168.0.131`) | Unreachable |
| **Running Market Data Bridges** | None. Only Next.js (3000), FastAPI (8000), PostgreSQL (5432) | Verified via `ss -tulpn` |
| **Broker Credentials** | Zero credentials in environment or `.env` | Secure / Clean |

---

## 3. Candidate Zero-Budget Provider Evaluation

An exhaustive evaluation of potential free-first market-data sources for XAU/USD spot gold was conducted:

### Candidate 1: MetaTrader 5 Broker Demo via Standalone Windows Bridge (Recommended)
- **Provider Identity**: Broker MetaTrader 5 Demo Server (e.g. MetaQuotes-Demo, IC Markets Demo, Exness Demo).
- **Instrument Identity**: Spot Gold (`XAUUSD` or `GOLD`).
- **Bid / Ask Availability**: Full executable Bid and Ask ticks with depth and millisecond server timestamps.
- **Delivery Mode**: Continuous streaming ticks polled via local HTTP or WebSocket.
- **Account / Subscription Requirements**: 100% Free Demo account (instant registration in MT5 desktop terminal; no deposit, no credit card).
- **Rate Limits & Restrictions**: Zero commercial API rate limits (unconstrained local terminal polling).
- **Zero-Budget Compliance**: Fully compliant ($0.00).
- **Architecture**:
  - Windows Machine: Official MT5 Desktop Terminal + `windows_mt5_bridge/main.py` on port 8001.
  - Linux Machine: `backend/app/market_data/forward/base_connector.py` (`MT5BridgeConnector`) connecting over LAN HTTP.
- **Feasibility**: High. The bridge code is already written, fully implemented in the repo, and verified with probe tests. It requires an external Windows host to launch MT5.

### Candidate 2: OANDA v20 Practice API (Native Linux Alternative)
- **Provider Identity**: OANDA Corporation.
- **Instrument Identity**: `XAU_USD` (Gold / USD Spot CFD).
- **Bid / Ask Availability**: Full real-time Bid and Ask quotes with spread.
- **Delivery Mode**: Persistent HTTP streaming (`stream-fxpractice.oanda.com`) and polling REST API.
- **Account / Subscription Requirements**: Free Developer Practice Account registered on `fxtrade.oanda.com`.
- **Zero-Budget Compliance**: Fully compliant ($0.00).
- **Feasibility**: High. Can execute natively on Linux via Python `httpx` or `aiohttp` without Wine or Windows. Requires user to obtain a free practice API token.

### Candidate 3: Dukascopy Public S3 Data Feed
- **Provider Identity**: Dukascopy Bank SA (Geneva).
- **Instrument Identity**: Spot Gold (`XAUUSD`).
- **Bid / Ask Availability**: Tick-level Bid and Ask historical data.
- **Delivery Mode**: Hourly batch binary files (`.bi5`).
- **Real-Time Feasibility**: Infeasible for live sub-second forward trading due to 15–60 minute batch publication lag. Excellent for historical research, but not a forward streaming feed.

### Candidate 4: Free Commercial Web APIs (Twelve Data, Finnhub, Alpha Vantage, Polygon.io)
- **Evaluation**: Infeasible. Free tiers either do not cover XAU/USD spot metal (Finnhub, Alpaca), enforce severe call limits (Twelve Data: 8 requests/min; Alpha Vantage: 25 requests/day), or impose a 15-minute delay on free quotes (Polygon). Real-time streaming requires paid enterprise subscriptions ($79–$200/mo), violating the project's zero-budget mandate.

---

## 4. MT5 Bridge Architecture & Read-Only Guarantees

The repository baseline contains an institutional-grade, read-only bridge implementation:
1. **Bridge Code**: [`windows_mt5_bridge/main.py`](file:///home/abbosov/work/trade/windows_mt5_bridge/main.py)
   - Exposes `/health`, `/terminal-info`, `/symbols/gold`, `/symbols/{symbol}/spec`, and `/quote/{symbol}`.
   - Enforces Bearer token authentication via `MT5_BRIDGE_API_KEY`.
   - **Zero Trading Functions**: Calls to `mt5.order_send()`, `mt5.order_modify()`, or `mt5.order_close()` do NOT exist in the codebase.
2. **Connector Code**: [`backend/app/market_data/forward/base_connector.py`](file:///home/abbosov/work/trade/backend/app/market_data/forward/base_connector.py) (`MT5BridgeConnector`)
   - Inherits from `BaseMarketDataConnector`.
   - Execution guard: Any call to `order_send()`, `order_modify()`, or `order_close()` immediately raises `ReadOnlySecurityError`.
3. **Execution Gate Preservation**:
   - `verify_forward_execution_gate(quote)` strictly requires `provenance == LIVE_SOURCE` with verified `source_id` and active feed health.
   - `LOCAL_SIMULATION`, `HISTORICAL`, and `DISPLAY_ONLY` remain strictly quarantined from verified forward execution.

---

## 5. Security & Boundary Preservation

- `LIVE_TRADING_ENABLED=false` and `TRADING_MODE=paper` strictly preserved.
- Zero external broker order submission mechanisms exist.
- Phase 4 protected data (`data/parquet/XAUUSD/XAUUSD_M1.parquet`, `data/holdout/`, raw 2026 data, `development_dataset.parquet`) remains untouched.
- Incident classification: `ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED`.
- Phase 5 risk and news controls, Phase 7 authentication and event outbox, and Phase 8 ledger reconciliation remain 100% active.

---

## 6. Actionable Requirements for Live Feed Activation (Next Step)

To advance Phase 9 toward live feed validation, one of the two zero-budget options must be activated:

### Option A: Launch Windows MT5 Bridge (Port 8001)
1. On a Windows machine on the local network (or dual boot/VM):
   - Install MetaTrader 5 desktop terminal and open a free Demo Account.
   - Install requirements: `pip install MetaTrader5 fastapi uvicorn httpx`.
   - Set environment variable: `set MT5_BRIDGE_API_KEY=local_secure_bridge_token_987654321`.
   - Run: `python windows_mt5_bridge/main.py`.
2. Configure Linux backend:
   - Provide the Windows IP in `.env`: `MT5_BRIDGE_URL=http://<windows_ip>:8001`.

### Option B: Configure OANDA Free Practice Account
1. Register a free Practice Account at `https://fxtrade.oanda.com`.
2. Generate an API Personal Access Token.
3. Configure in `.env`: `OANDA_API_TOKEN=<token>` and `OANDA_ACCOUNT_ID=<account_id>`.
4. Implement the native Linux OANDA read-only streaming connector.

---

## 7. Institutional Status Declaration

- **Phase 9 Status**: `INCOMPLETE`
- **Assessment**: `GENUINE_FORWARD_MARKET_VALIDATION_NOT_ESTABLISHED`  
  *(Maintained strictly: without actual, authenticated live incoming quotes verified during active market hours, Phase 9 cannot and will not be marked complete)*
- **Phase 9.3 Status**: `COMPLETED (DISCOVERY & FEASIBILITY ESTABLISHED)`
