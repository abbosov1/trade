# Institutional-Grade AI Quantitative Trading, Prediction & Charting Platform

An institutional-grade systematic trading technology platform combining financial econometrics, statistical machine learning (LightGBM with Platt probability calibration), triple-barrier labeling, point-in-time multi-timeframe synchronization, real-time risk budgeting, and a TradingView-grade analytical terminal.

---

## 🏛️ Core Architecture Principles

1. **Zero-Budget & Local-First**: Designed to operate 100% on local hardware using free datasets (HistData, Dukascopy, FRED), local Parquet lakes, local PostgreSQL / SQLite, and local Redis.
2. **Mathematical Correctness & Zero Data Leakage**:
   - Strict point-in-time higher-timeframe alignment (no future candle lookahead).
   - Intrabar barrier collisions resolved conservatively using the **Pessimistic Execution Rule** (SL hit first).
   - Purged Walk-Forward Cross-Validation with an embargo period equal to the maximum holding horizon.
   - Platt Scaling / Isotonic Calibration to guarantee predicted probabilities correspond to empirical frequencies.
   - Signal decisions gated by net expected value after deducting point-in-time spread, commission, and slippage.
3. **Institutional Capital Preservation**:
   - Dynamic position sizing pegged to 1% risk budget.
   - Multi-tiered circuit breakers: max daily loss (3%), max drawdown (6%), consecutive-loss streak freeze, news blackout filters ($\pm 30$ min from high-impact releases), and global emergency kill switch.

---

## 📁 Repository Structure

- [`PROJECT_ARCHITECTURE.md`](file:///home/abbosov/work/trade/PROJECT_ARCHITECTURE.md): System architecture, microservice separation, critique of mathematical specifications.
- [`DEVELOPMENT_ROADMAP.md`](file:///home/abbosov/work/trade/DEVELOPMENT_ROADMAP.md): Detailed 10-phase execution plan and acceptance gates.
- [`QUANTITATIVE_METHODOLOGY.md`](file:///home/abbosov/work/trade/QUANTITATIVE_METHODOLOGY.md): Mathematical formulation of triple barrier, regime detection, calibration, and net expected value.
- [`RISK_MANAGEMENT.md`](file:///home/abbosov/work/trade/RISK_MANAGEMENT.md): Lot sizing mathematics, currency conversions, and circuit breaker specifications.
- [`DATABASE_SCHEMA.md`](file:///home/abbosov/work/trade/DATABASE_SCHEMA.md): Complete PostgreSQL schema, constraints, and indices.
- [`API_DOCUMENTATION.md`](file:///home/abbosov/work/trade/API_DOCUMENTATION.md): REST v1 endpoints and WebSocket protocols.
- [`PROJECT_STATUS.md`](file:///home/abbosov/work/trade/PROJECT_STATUS.md): Current phase status and audit checklist.
- `backend/`: FastAPI application, async SQLAlchemy 2.0 database engine, quantitative library, and test suites.
- `frontend/`: Next.js 15 App Router trading terminal and AI Signal HUD.
- `data/`: Local immutable raw datasets and optimized Parquet storage.

---

## 🚀 Quickstart (Local-First Zero-Budget Execution)

### 1. Requirements
- Python 3.12+ (or `.venv` virtual environment)
- Node.js 20+ & pnpm
- Docker & Docker Compose (optional for PostgreSQL & Redis)

### 2. Environment Setup
```bash
cp .env.example .env
```

### 3. Backend Execution
```bash
source .venv/bin/activate
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 4. Running Verification Test Suite
```bash
pytest backend/tests/ -v
```
