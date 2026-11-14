# Institutional-Grade AI Quantitative Trading Platform: System Architecture & Assessment
## Primary Target Market: XAU/USD Gold (Spot Metal vs US Dollar)

## Executive Architectural Assessment & Critique

This document provides the foundational engineering, mathematical, and architectural assessment of the Institutional AI Quantitative Trading, Prediction & Charting Platform tailored for **XAU/USD Gold**.

---

### Critical Critique of Specification & Mathematical Adjustments

#### 1. Microstructure Friction vs. Fixed ATR Barriers on Gold ($2.2 \times \text{ATR}$ vs. $1.2 \times \text{ATR}$)
- **The Issue**: On M5 XAU/USD, $ATR(14)$ typically ranges between $2.50 and $6.00 USD per troy ounce during normal market conditions, expanding to $15.00+ during London/NY overlaps and FOMC releases. A $1.2 \times ATR$ stop corresponds to $3.00–$7.20 USD. Typical spot gold spreads range from 0.20 to 0.40 USD (20 to 40 cents), with slippage during volatility spikes reaching 0.20–0.50 USD.
- **Microstructure Impact**: For a long position:
  $$\text{Realized SL Distance} = \text{Mid SL} - \text{Spread} - \text{Slippage}$$
  $$\text{Realized TP Distance} = \text{Mid TP} + \text{Spread} + \text{Slippage}$$
  All price measurements are strictly canonical in USD per troy ounce.
- **Institutional Remedy**:
  1. Dynamic Spread Gating: Invalidate any trade candidate where $\frac{\text{Spread}}{ATR_{M5}} > 0.15$.
  2. Absolute Stop Floor: $SL = \max(1.2 \times ATR, 3.5 \times \text{Spread})$, with a hard floor of at least $1.50 USD/oz.
  3. Session Volatility Filter: Asian consolidation hours or periods of abnormal spread widenings automatically yield `WAIT (UNFAVORABLE_GOLD_REGIME)`.
  4. Daily Rollover Exclusion: Strict no-trade blackout during the daily 22:00-23:00 UTC maintenance roll break.

#### 2. Intrabar Barrier Collision & Pessimistic Execution
- **The Issue**: In historical M5 OHLC data, if both High touches TP and Low touches SL inside the same 5-minute candle, OHLC lacks tick sequence. Assuming TP was touched first leads to catastrophic lookahead bias.
- **Institutional Remedy**:
  1. Two-stage verification: Replay M1/tick bars when available.
  2. If only M5 is available or both hit within the same sub-bar: **The Pessimistic Execution Rule** applies — classify as stop-out ($SL$ hit first) or mark the observation as `AMBIGUOUS_COLLISION` and exclude from training labels.

#### 3. Strict Point-in-Time Multi-Timeframe Alignment
- **The Issue**: Joining higher-timeframe candles (M15, H1, H4) by timestamp often causes future-data leakage (e.g., bar `14:00-15:00` close accessed at `14:15`).
- **Institutional Remedy**:
  At any decision timestamp $t_{decision}$, only finalized candles with timestamp $t_{close} \le t_{decision}$ are joined. The H1 feature for a 14:15 M5 candle is strictly derived from the H1 bar closing at 14:00.

#### 4. Probability Calibration & Asymmetric Expected Value ($EV$)
- **The Issue**: Raw boosted decision tree scores are not calibrated probabilities. A confidence score of 0.70 from LightGBM does not equal a 70% empirical win rate.
- **Institutional Remedy**:
  1. Apply out-of-fold **Platt Scaling** (logistic calibration) or **Isotonic Regression** strictly on the validation fold.
  2. Compute Net Expected Value ($EV_{net}$):
     $$EV_{net} = \hat{P}_{cal}(\text{BUY}) \cdot (\text{Net TP Pips}) - (1 - \hat{P}_{cal}(\text{BUY})) \cdot (\text{Net SL Pips}) - \text{Friction}$$
  3. Emit a trade signal only if $EV_{net} > 0$ and $\hat{P}_{cal} \ge \tau_{threshold}$ and Regime is permissive.

#### 5. Purged Walk-Forward Cross-Validation with Embargo
- **The Issue**: With a vertical horizon of 16 bars (80 minutes on M5), consecutive observations share up to 15 bars of future price trajectory. Standard K-fold CV leads to extreme optimistic leakage.
- **Institutional Remedy**:
  Implement Purged Walk-Forward Cross-Validation with an Embargo buffer of at least 16 bars ($W_{embargo} \ge 16$) between training and validation splits.

---

## 1. System Architecture Diagram

```mermaid
flowchart TD
    subgraph DataIngestion ["A. Market Data Ingestion & Storage"]
        HD["HistData M1 / dukascopy Parquet"] --> Normalizer["Timestamp & OHLCV Normalizer (UTC)"]
        Normalizer --> ParquetStore[("Local Parquet Lake /data/parquet")]
        Normalizer --> PG_Candles[("PostgreSQL 16: candles")]
        LiveFeed["WebSocket / Practice Feed"] --> Normalizer
    end

    subgraph QuantEngine ["B. Quantitative Research & Feature Store"]
        ParquetStore --> FeatGen["Feature Pipeline (Trend, Momentum, Volatility, Regime)"]
        FeatGen --> PointInTime["Point-in-Time Multi-TF Merger (M5, M15, H1, H4)"]
        PointInTime --> TripleBarrier["Triple-Barrier Labeler (SL 1.2x, TP 2.2x, H 16)"]
        TripleBarrier --> PurgedCV["Purged Group Walk-Forward CV Engine"]
    end

    subgraph MLService ["C. Machine Learning & Inference Service"]
        PurgedCV --> Trainer["LightGBM Classifier + Platt Scaler"]
        Trainer --> ModelReg[("Model Registry / Local Artifacts")]
        ModelReg --> InferEngine["Real-Time Inference Engine"]
        InferEngine --> Calibrator["Calibrated P(BUY), P(WAIT), P(SELL)"]
    end

    subgraph RiskSignalEngine ["D. Decision, Risk & Sizing Engine"]
        Calibrator --> EV_Calc["Net EV & Microstructure Gate"]
        EV_Calc --> RegimeGate["Market Regime Detector (ADX, ATR, Choppiness)"]
        RegimeGate --> NewsFilter["Macro Calendar & News Blackout Filter"]
        NewsFilter --> Decision{"BUY / SELL / WAIT"}
        Decision -->|BUY or SELL| Sizer["Position Sizer (1% Risk Budget, Dynamic SL/TP)"]
        Decision -->|WAIT| WaitAuditor["Audit Reason Logger"]
        Sizer --> SignalsDB[("PostgreSQL: signals")]
    end

    subgraph MonitoringExec ["E. Monitoring & Simulated Broker"]
        SignalsDB --> Tracker["Signal Lifecycle Worker (PENDING, ACTIVE, HIT_TP, HIT_SL)"]
        Tracker --> SimBroker["LocalSimulatedBrokerAdapter (Zero-Budget Paper Trading)"]
        SimBroker --> TradesDB[("PostgreSQL: trades & risk_events")]
    end

    subgraph Presentation ["F. API & TradingView Dashboard"]
        FastAPI["FastAPI 0.162 Backend (REST & WebSockets)"]
        FastAPI --- PG_Candles
        FastAPI --- SignalsDB
        FastAPI --- TradesDB
        FastAPI --- ModelReg
        FastAPI <--> WS_Feed["Async WebSockets (Price, Prediction HUD, Active Trades)"]
        WS_Feed <--> NextApp["Next.js 15 App (Lightweight Charts + HUD + Risk Calculator)"]
    end
```

---

## 2. Directory & Folder Structure

```text
trade/
├── .env.example
├── docker-compose.yml
├── README.md
├── PROJECT_ARCHITECTURE.md
├── DEVELOPMENT_ROADMAP.md
├── DATABASE_SCHEMA.md
├── API_DOCUMENTATION.md
├── QUANTITATIVE_METHODOLOGY.md
├── RISK_MANAGEMENT.md
├── PROJECT_STATUS.md
│
├── backend/
│   ├── alembic/
│   │   ├── env.py
│   │   ├── script.py.mako
│   │   └── versions/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── core/
│   │   │   ├── config.py
│   │   │   ├── security.py
│   │   │   └── exceptions.py
│   │   ├── db/
│   │   │   ├── __init__.py
│   │   │   ├── session.py
│   │   │   └── base.py
│   │   ├── models/
│   │   │   ├── __init__.py
│   │   │   ├── user.py
│   │   │   ├── candle.py
│   │   │   ├── signal.py
│   │   │   ├── trade.py
│   │   │   ├── model_registry.py
│   │   │   ├── risk_event.py
│   │   │   └── market_event.py
│   │   ├── schemas/
│   │   │   ├── __init__.py
│   │   │   ├── auth.py
│   │   │   ├── market.py
│   │   │   ├── signal.py
│   │   │   ├── risk.py
│   │   │   ├── trade.py
│   │   │   └── model.py
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── deps.py
│   │   │   └── v1/
│   │   │       ├── __init__.py
│   │   │       ├── auth.py
│   │   │       ├── candles.py
│   │   │       ├── indicators.py
│   │   │       ├── signals.py
│   │   │       ├── risk.py
│   │   │       ├── trades.py
│   │   │       ├── analytics.py
│   │   │       ├── drawings.py
│   │   │       ├── models.py
│   │   │       ├── admin.py
│   │   │       └── ws.py
│   │   ├── quant/
│   │   │   ├── __init__.py
│   │   │   ├── data/
│   │   │   │   ├── histdata_adapter.py
│   │   │   │   ├── dukascopy_adapter.py
│   │   │   │   ├── fred_adapter.py
│   │   │   │   ├── parquet_manager.py
│   │   │   │   └── validator.py
│   │   │   ├── features/
│   │   │   │   ├── indicators.py
│   │   │   │   ├── regimes.py
│   │   │   │   ├── sessions.py
│   │   │   │   ├── alignment.py
│   │   │   │   └── engine.py
│   │   │   ├── labeling/
│   │   │   │   ├── triple_barrier.py
│   │   │   │   └── sample_weights.py
│   │   │   ├── models/
│   │   │   │   ├── base.py
│   │   │   │   ├── lgbm_classifier.py
│   │   │   │   ├── calibrator.py
│   │   │   │   └── registry.py
│   │   │   ├── validation/
│   │   │   │   ├── purged_walk_forward.py
│   │   │   │   ├── metrics.py
│   │   │   │   └── backtester.py
│   │   │   └── execution/
│   │   │       ├── sizing.py
│   │   │       ├── simulator.py
│   │   │       └── lifecycle.py
│   │   └── services/
│   │       ├── market_service.py
│   │       ├── prediction_service.py
│   │       ├── risk_service.py
│   │       └── monitoring_service.py
│   ├── tests/
│   │   ├── __init__.py
│   │   ├── conftest.py
│   │   ├── test_auth.py
│   │   ├── test_config.py
│   │   ├── test_database.py
│   │   ├── test_indicators.py
│   │   ├── test_triple_barrier.py
│   │   ├── test_point_in_time.py
│   │   ├── test_position_sizing.py
│   │   └── test_api.py
│   ├── requirements.txt
│   └── Dockerfile
│
├── frontend/
│   ├── package.json
│   ├── tsconfig.json
│   ├── next.config.ts
│   ├── tailwind.config.ts
│   ├── src/
│   │   ├── app/
│   │   │   ├── layout.tsx
│   │   │   ├── page.tsx
│   │   │   ├── login/
│   │   │   ├── terminal/
│   │   │   ├── signals/
│   │   │   ├── history/
│   │   │   ├── analytics/
│   │   │   ├── risk/
│   │   │   ├── models/
│   │   │   └── admin/
│   │   ├── components/
│   │   │   ├── chart/
│   │   │   │   ├── TradingChart.tsx
│   │   │   │   ├── DrawingToolbar.tsx
│   │   │   │   ├── IndicatorSelector.tsx
│   │   │   │   └── SignalOverlays.tsx
│   │   │   ├── hud/
│   │   │   │   ├── SignalHUD.tsx
│   │   │   │   ├── MultiTFMatrix.tsx
│   │   │   │   └── XAIExplanation.tsx
│   │   │   ├── risk/
│   │   │   │   ├── CalculatorModal.tsx
│   │   │   │   └── ExposureMeter.tsx
│   │   │   └── layout/
│   │   │       ├── Navbar.tsx
│   │   │       └── Sidebar.tsx
│   │   ├── lib/
│   │   │   ├── api.ts
│   │   │   ├── websocket.ts
│   │   │   ├── store.ts
│   │   │   └── formatters.ts
│   │   └── types/
│   │       └── index.ts
│   └── Dockerfile
│
└── data/
    ├── raw/
    ├── processed/
    └── parquet/
```

---

## 3. Database Schema Overview (PostgreSQL 16)

```mermaid
erDiagram
    users ||--o{ signals : receives
    users ||--o{ trades : owns
    users ||--o{ user_drawings : creates
    users ||--o{ accounts : manages

    candles {
        bigint id PK
        varchar symbol
        varchar timeframe
        timestamptz timestamp
        numeric open
        numeric high
        numeric low
        numeric close
        numeric volume
        numeric bid
        numeric ask
        numeric spread
        varchar data_source
    }

    signals {
        uuid id PK
        uuid user_id FK
        varchar symbol
        varchar timeframe
        timestamptz timestamp
        varchar signal_type
        numeric p_buy
        numeric p_sell
        numeric p_wait
        numeric confidence
        numeric entry_price
        numeric sl_price
        numeric tp_price
        numeric sl_pips
        numeric tp_pips
        numeric rr_ratio
        numeric estimated_costs
        numeric expected_value
        varchar market_regime
        varchar model_version
        varchar status
        numeric realized_pips
        timestamptz closed_at
        jsonb metadata
    }

    trades {
        uuid id PK
        uuid signal_id FK
        uuid account_id FK
        varchar symbol
        varchar side
        numeric quantity
        numeric entry_price
        numeric exit_price
        numeric sl_price
        numeric tp_price
        numeric realized_pnl
        numeric commission
        numeric slippage
        varchar execution_status
        varchar broker_order_id
        timestamptz opened_at
        timestamptz closed_at
    }

    model_registry {
        uuid id PK
        varchar model_version UK
        varchar model_type
        varchar dataset_version
        varchar feature_version
        jsonb hyperparameters
        jsonb validation_metrics
        varchar artifact_path
        boolean is_active
        boolean is_champion
        timestamptz trained_at
        timestamptz deployed_at
    }

    risk_events {
        uuid id PK
        uuid account_id FK
        varchar event_type
        varchar reason
        numeric severity
        jsonb snapshot_data
        timestamptz created_at
    }
```
