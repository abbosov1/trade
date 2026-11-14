# Market Data Provider Comparison Audit: Dukascopy vs. MetaTrader 5

- **Target Instrument**: XAUUSD
- **Audit Timestamp**: `2026-11-14T23:01:35.913035+00:00`
- **Overlapping Samples Evaluated**: 100

---

### 1. Close Price Difference (MT5 Broker Quote - Dukascopy Spot)
- **Mean Difference**: $383.037 / oz
- **Mean Absolute Error (MAE)**: $383.037 / oz
- **Standard Deviation**: $9.472
- **Maximum Deviation**: $405.452 / oz

### 2. Bid-Ask Spread Comparison (USD/oz)
- **Dukascopy Median Spread**: $0.356
- **MT5 Broker Median Spread**: $0.250
- **Mean Spread Markup**: $-0.104

### 3. Execution & Strategy Directives
- **Zero-Contamination Invariant**: Dukascopy historical data and MT5 broker data are stored in isolated namespaces (`data/raw/dukascopy/` vs `data/raw/mt5/`).
- **Execution Priority**: In-sample research models may be trained on long-range Dukascopy data, but execution validation and forward testing must strictly evaluate against the actual broker's MT5 feed.
