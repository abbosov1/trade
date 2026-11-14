# Relational Database Schema Specification (PostgreSQL 16)

## 1. Schema Design Principles
- **Point-in-Time Integrity**: Market candles, predictions, and signals have immutable timestamps in UTC (`TIMESTAMPTZ`).
- **Normalized Architecture**: Clean separation between users, market data, AI signals, paper/live trades, and audit events.
- **Indexing Strategy**: Composite B-Tree indexes on `(symbol, timeframe, timestamp DESC)` for $O(\log n)$ candle queries.

---

## 2. Table Definitions

### 2.1 `users`
```sql
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    hashed_password VARCHAR(255) NOT NULL,
    role VARCHAR(50) NOT NULL DEFAULT 'trader', -- 'admin', 'trader', 'readonly'
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    default_balance NUMERIC(14, 2) NOT NULL DEFAULT 10000.00,
    default_risk_pct NUMERIC(5, 4) NOT NULL DEFAULT 0.0100, -- 1.0%
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_users_email ON users(email);
```

### 2.2 `candles`
```sql
CREATE TABLE candles (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL, -- 'M1', 'M5', 'M15', 'H1', 'H4', 'D1'
    timestamp TIMESTAMPTZ NOT NULL,
    open NUMERIC(12, 6) NOT NULL,
    high NUMERIC(12, 6) NOT NULL,
    low NUMERIC(12, 6) NOT NULL,
    close NUMERIC(12, 6) NOT NULL,
    volume NUMERIC(16, 2) DEFAULT 0,
    bid NUMERIC(12, 6),
    ask NUMERIC(12, 6),
    spread NUMERIC(10, 6),
    data_source VARCHAR(50) NOT NULL, -- 'histdata', 'dukascopy', 'simulated'
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_candles_sym_tf_time UNIQUE (symbol, timeframe, timestamp)
);
CREATE INDEX idx_candles_lookup ON candles(symbol, timeframe, timestamp DESC);
```

### 2.3 `signals`
```sql
CREATE TABLE signals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    signal_type VARCHAR(20) NOT NULL, -- 'BUY', 'SELL', 'WAIT'
    reason VARCHAR(100),
    p_buy NUMERIC(6, 5) NOT NULL,
    p_sell NUMERIC(6, 5) NOT NULL,
    p_wait NUMERIC(6, 5) NOT NULL,
    confidence NUMERIC(6, 5) NOT NULL,
    entry_price NUMERIC(12, 6),
    sl_price NUMERIC(12, 6),
    tp_price NUMERIC(12, 6),
    sl_pips NUMERIC(8, 2),
    tp_pips NUMERIC(8, 2),
    rr_ratio NUMERIC(6, 3),
    estimated_costs NUMERIC(8, 4),
    expected_value NUMERIC(8, 4),
    market_regime VARCHAR(50) NOT NULL,
    model_version VARCHAR(50) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING', -- 'PENDING', 'ACTIVE', 'HIT_TP', 'HIT_SL', 'EXPIRED', 'CANCELLED'
    realized_pips NUMERIC(8, 2),
    closed_at TIMESTAMPTZ,
    metadata JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_signals_sym_status ON signals(symbol, status, timestamp DESC);
```

### 2.4 `trades`
```sql
CREATE TABLE trades (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    signal_id UUID REFERENCES signals(id) ON DELETE SET NULL,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    symbol VARCHAR(20) NOT NULL,
    side VARCHAR(10) NOT NULL, -- 'BUY', 'SELL'
    quantity_lots NUMERIC(10, 2) NOT NULL,
    entry_price NUMERIC(12, 6) NOT NULL,
    exit_price NUMERIC(12, 6),
    sl_price NUMERIC(12, 6) NOT NULL,
    tp_price NUMERIC(12, 6) NOT NULL,
    realized_pnl NUMERIC(14, 2) DEFAULT 0.0,
    realized_pips NUMERIC(8, 2) DEFAULT 0.0,
    commission NUMERIC(10, 2) DEFAULT 0.0,
    slippage_pips NUMERIC(6, 2) DEFAULT 0.0,
    execution_status VARCHAR(30) NOT NULL DEFAULT 'OPEN', -- 'OPEN', 'CLOSED', 'REJECTED'
    execution_mode VARCHAR(30) NOT NULL DEFAULT 'SIMULATED', -- 'SIMULATED', 'ALPACA_PAPER', 'OANDA_PRACTICE'
    opened_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at TIMESTAMPTZ
);
CREATE INDEX idx_trades_user_status ON trades(user_id, execution_status, opened_at DESC);
```

### 2.5 `model_registry`
```sql
CREATE TABLE model_registry (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_version VARCHAR(50) UNIQUE NOT NULL,
    model_type VARCHAR(50) NOT NULL, -- 'LightGBM_Classifier', 'Logistic_Baseline'
    dataset_version VARCHAR(50) NOT NULL,
    feature_version VARCHAR(50) NOT NULL,
    hyperparameters JSONB NOT NULL DEFAULT '{}'::jsonb,
    validation_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    artifact_path VARCHAR(500) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    is_champion BOOLEAN NOT NULL DEFAULT FALSE,
    approval_status VARCHAR(30) NOT NULL DEFAULT 'CANDIDATE', -- 'CANDIDATE', 'APPROVED', 'REJECTED', 'DEPRECATED'
    trained_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deployed_at TIMESTAMPTZ
);
```

### 2.6 `risk_events`
```sql
CREATE TABLE risk_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    event_type VARCHAR(50) NOT NULL, -- 'DRAWDOWN_BREACH', 'EXCESSIVE_SPREAD', 'MARGIN_CALL', 'KILL_SWITCH'
    severity VARCHAR(20) NOT NULL DEFAULT 'WARNING', -- 'INFO', 'WARNING', 'CRITICAL'
    reason TEXT NOT NULL,
    snapshot_data JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### 2.7 `user_drawings`
```sql
CREATE TABLE user_drawings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    drawing_data JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_drawings_user_sym_tf UNIQUE (user_id, symbol, timeframe)
);
```
