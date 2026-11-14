# Institutional API & WebSocket Protocol Specification (v1)

## 1. Authentication & Security
All authenticated endpoints require a Bearer token in the `Authorization` header:
`Authorization: Bearer <jwt_access_token>`

Roles:
- `admin`: Full configuration, kill switch, model retraining/approval, user management.
- `trader`: Signal viewing, chart analysis, paper trading, drawing persistence.
- `readonly`: Public market data, historical performance reviews.

---

## 2. REST Endpoints (v1)

### 2.1 Authentication (`/api/v1/auth`)
- `POST /api/v1/auth/register`: Register a new trader account.
- `POST /api/v1/auth/token`: Authenticate and obtain JWT access token.
- `GET /api/v1/auth/me`: Get current authenticated user profile & risk preferences.

### 2.2 Market & Candlestick Data (`/api/v1/market`)
- `GET /api/v1/market/candles`:
  - Query params: `symbol` (e.g. `EURUSD`), `timeframe` (`M5`, `H1`), `start_time`, `end_time`, `limit` (max 1000).
  - Returns: Array of normalized OHLCV bars with bid, ask, and spread.
- `GET /api/v1/market/quote`:
  - Query params: `symbol`.
  - Returns: Latest tick / candle, current spread, and market session.
- `GET /api/v1/market/calendar`:
  - Query params: `currencies` (e.g. `USD,EUR`), `days_ahead` (default 3).
  - Returns: High-impact economic calendar events with blackout windows.

### 2.3 Signals & Quantitative Predictions (`/api/v1/signals`)
- `GET /api/v1/signals/latest`:
  - Query params: `symbol`, `timeframe`.
  - Returns: Current decision (`BUY`, `SELL`, `WAIT`), probability breakdown ($P_{buy}, P_{wait}, P_{sell}$), net EV, execution plan (entry, SL, TP), market regime, and model version.
- `GET /api/v1/signals/history`:
  - Query params: `symbol`, `status`, `limit`, `offset`.
  - Returns: Historical signals with realized pips, status (`HIT_TP`, `HIT_SL`, etc.).

### 2.4 Risk & Sizing (`/api/v1/risk`)
- `POST /api/v1/risk/calculate-sizing`:
  - Body: `{ symbol: "EURUSD", entry_price: 1.0850, sl_price: 1.0820, risk_pct: 0.01 }`
  - Returns: `{ lots: 0.33, monetary_risk: 100.0, max_allowed_lots: 2.5, margin_required: 358.05 }`
- `GET /api/v1/risk/status`:
  - Returns: Daily drawdown %, open exposure, streak count, circuit breaker state.

### 2.5 Trades & Execution (`/api/v1/trades`)
- `POST /api/v1/trades`: Submit paper/simulated order based on an active signal.
- `GET /api/v1/trades/open`: List active positions.
- `GET /api/v1/trades/history`: List completed trades with full PnL, fees, and metrics.
- `POST /api/v1/trades/{id}/close`: Manually close active trade.

### 2.6 Quantitative Analytics (`/api/v1/analytics`)
- `GET /api/v1/analytics/performance`:
  - Query params: `mode` (`simulated`, `paper`, `backtest`), `symbol`, `start_date`, `end_date`.
  - Returns: Institutional metrics (Net PnL, Win Rate, Profit Factor, Expected Value, Sharpe, Sortino, Max Drawdown %, Equity Curve).

### 2.7 Model Management & Admin (`/api/v1/admin`)
- `GET /api/v1/admin/models`: List registered models, metrics, and approval status.
- `POST /api/v1/admin/models/{version}/promote`: Promote candidate model to champion.
- `POST /api/v1/admin/killswitch`: Toggle global emergency kill switch.
- `GET /api/v1/admin/system-health`: Detailed health of database, redis, feed, and workers.

---

## 3. WebSocket Real-Time Protocol (`/api/v1/ws`)

### Connection URL:
`ws://localhost:8000/api/v1/ws?token=<jwt_token>`

### Client Subscription Message:
```json
{
  "action": "subscribe",
  "channels": ["candles:EURUSD:M5", "signals:EURUSD", "trades", "system"]
}
```

### Server Real-Time Message Examples:
1. **Candle Stream (`candles:EURUSD:M5`)**:
```json
{
  "type": "candle",
  "symbol": "EURUSD",
  "timeframe": "M5",
  "data": {
    "timestamp": "2026-11-15T03:20:00Z",
    "open": 1.08520,
    "high": 1.08545,
    "low": 1.08510,
    "close": 1.08538,
    "volume": 240,
    "spread": 0.00010
  }
}
```

2. **AI Signal Notification (`signals:EURUSD`)**:
```json
{
  "type": "signal",
  "symbol": "EURUSD",
  "timeframe": "M5",
  "decision": "BUY",
  "confidence": 0.685,
  "probabilities": { "buy": 0.685, "wait": 0.185, "sell": 0.130 },
  "execution_plan": {
    "entry": 1.08540,
    "sl": 1.08440,
    "tp": 1.08720,
    "sl_pips": 10.0,
    "tp_pips": 18.0,
    "expected_value": 7.42,
    "recommended_lots": 0.25
  },
  "regime": "STRONG_TREND_UP"
}
```
