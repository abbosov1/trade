# Institutional-Grade AI Quantitative Trading, Prediction & Charting Platform
## Primary Focus: XAU/USD Gold against US Dollar

An institutional-grade systematic trading technology platform combining financial econometrics, statistical machine learning (LightGBM with Platt probability calibration), triple-barrier labeling, point-in-time multi-timeframe synchronization, real-time risk budgeting, and a TradingView-grade analytical terminal tailored for **XAU/USD Gold**.

---

## 🏛️ Core Architecture Principles

1. **Primary Instrument Focus**: **XAU/USD (Spot Gold)** quoted in USD per troy ounce ($/oz).
   - 1 Standard Lot = 100 troy ounces.
   - Price movements measured canonically in USD/oz and 10-cent pips.
   - Integrated Dukascopy real tick and M1 historical data pipeline.
   - Gold-specific session mechanics: Asian physical flow, London LBMA fixings (10:30 & 15:00 UTC), NY COMEX settlement, and daily 22:00-23:00 UTC maintenance closures.
2. **Zero-Budget & Local-First**: Operates 100% on local hardware using free datasets (Dukascopy, FRED), local Parquet lakes, local PostgreSQL / SQLite, and local Redis.
3. **Mathematical Correctness & Zero Data Leakage**:
   - Strict point-in-time higher-timeframe alignment (no future candle lookahead).
   - Intrabar barrier collisions resolved conservatively using the **Pessimistic Execution Rule** (SL hit first).
   - Purged Walk-Forward Cross-Validation with an embargo period equal to the maximum holding horizon.
   - Platt Scaling / Isotonic Calibration to guarantee predicted probabilities correspond to empirical frequencies.
   - Signal decisions gated by net expected value after deducting point-in-time spread, commission, and slippage.
4. **Institutional Capital Preservation**:
   - Dynamic position sizing in troy ounces and micro-lots pegged to a 1% risk budget.
   - Multi-tiered circuit breakers: max daily loss (3%), max drawdown (6%), consecutive-loss streak freeze, news blackout filters ($\pm 30$ min from high-impact releases), and global emergency kill switch.

---

## 📁 Repository Structure

- [`docs/PROJECT_MASTER_SPEC.md`](file:///home/abbosov/work/trade/docs/PROJECT_MASTER_SPEC.md): Full institutional architecture, C4 service breakdown, and mathematical critique.
- [`docs/DEVELOPMENT_ROADMAP.md`](file:///home/abbosov/work/trade/docs/DEVELOPMENT_ROADMAP.md): Detailed 10-phase execution plan and quality acceptance gates.
- [`docs/QUANTITATIVE_METHODOLOGY.md`](file:///home/abbosov/work/trade/docs/QUANTITATIVE_METHODOLOGY.md): Mathematical formulation of triple barrier, regime detection, calibration, and net expected value for gold.
- [`docs/RISK_MANAGEMENT.md`](file:///home/abbosov/work/trade/docs/RISK_MANAGEMENT.md): XAU/USD lot sizing mathematics, troy ounce conversions, and circuit breaker specifications.
- [`docs/DATABASE_SCHEMA.md`](file:///home/abbosov/work/trade/docs/DATABASE_SCHEMA.md): Complete PostgreSQL schema, constraints, and indices.
- [`docs/API_DOCUMENTATION.md`](file:///home/abbosov/work/trade/docs/API_DOCUMENTATION.md): REST v1 endpoints and WebSocket protocols.
- [`docs/PROJECT_STATUS.md`](file:///home/abbosov/work/trade/docs/PROJECT_STATUS.md): Current phase status and audit checklist.
- `backend/`: FastAPI application, async SQLAlchemy 2.0 database engine, quantitative library, and test suites.
- `frontend/`: Next.js 15 App Router trading terminal and AI Signal HUD.
- `data/`: Local immutable raw datasets and optimized Parquet storage.

---

## 🚀 Quickstart & Local Runtime Architecture

### 1. Service Port Separation
- **Port 3000**: Next.js 15 Frontend TradingView Terminal & HUD (`http://localhost:3000`).
- **Port 8000**: FastAPI Backend Quantitative & Execution Engine (`http://127.0.0.1:8000`).
- **Port 8001**: Optional Windows-hosted MetaTrader 5 Read-Only Companion Bridge (`http://127.0.0.1:8001`). Note: Port 8001 is strictly a companion bridge and never a substitute for the main backend on port 8000.

---

### 2. Startup Instructions

#### Terminal 1 — Backend FastAPI Quantitative Engine (Port 8000):
```bash
# From repository root:
PYTHONPATH=. .venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

#### Terminal 2 — Frontend TradingView Terminal (Port 3000):
```bash
# In frontend directory:
cd frontend
pnpm dev
```

---

### 3. Diagnostics & Health Verification

- **Backend Health Check**:
  ```bash
  curl -s http://127.0.0.1:8000/api/v1/health
  # Expected: {"status":"online","app_name":"...","trading_mode":"paper",...}
  ```

- **Market Candles & Display-Only Fallback**:
  ```bash
  curl -s "http://127.0.0.1:8000/api/v1/market/candles?symbol=XAUUSD&timeframe=M5&limit=150"
  # When database has no historical bars, returns 150 deterministic candles tagged data_source="DISPLAY_ONLY" and execution_eligible=false.
  ```

- **Forward Feed Health Status**:
  ```bash
  curl -s http://127.0.0.1:8000/api/v1/market/forward/health
  # When MT5 bridge is offline, returns state="DISCONNECTED" and provenance="LOCAL_SIMULATION" (never LIVE_SOURCE).
  ```

---

### 4. Troubleshooting `ECONNREFUSED 127.0.0.1:8000`

If the frontend receives `ECONNREFUSED 127.0.0.1:8000`:
1. **Verify Backend Process**: Ensure Terminal 1 is running `uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`.
2. **Check Port Conflicts**: Run `ss -tulpn | grep 8000` or `lsof -i :8000`. Ensure no third-party container or background service is binding port 8000.
3. **Docker Auto-Restart Containers**: If an external Docker container (e.g. `royal_tashkent_hotel_web`) bound port 8000 with `restart: always`, update its restart policy to prevent reboot conflicts:
   ```bash
   docker update --restart=no <container_id_or_name>
   docker stop <container_id_or_name>
   ```

---

### 5. Running Verification Test Suites

- **Backend Pytest Suite (931 tests)**:
  ```bash
  PYTHONPATH=. .venv/bin/pytest backend/tests/ -v
  ```

- **Frontend Vitest Suite (26 tests)**:
  ```bash
  cd frontend && pnpm test
  ```

- **Frontend Production Build**:
  ```bash
  cd frontend && pnpm build
  ```
