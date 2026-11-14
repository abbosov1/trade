# Institutional Risk Management & Capital Preservation Specification
## Primary Instrument: XAU/USD Gold against US Dollar

## 1. Capital Risk & Gold Position Sizing Engine

The platform operates on a strict **Risk-Budgeting Framework** where position size is dynamically derived from canonical distance to stop-loss in USD per troy ounce, account equity, and regulatory margin requirements.

### 1.1 Instrument Specifications (XAU/USD Spot Metal)
- **Base Asset**: XAU (Gold)
- **Quote Currency**: USD
- **Price Quote**: USD per troy ounce ($/oz), e.g., $2650.50
- **Contract Size**: 1 standard lot = 100 troy ounces
- **Volume Increments**: 0.01 lot = 1 troy ounce (micro-lot)
- **Pip Size**: $0.10 (10 cents = 1 standard gold pip)
- **Tick Size**: $0.01 (1 cent = 1 price tick / pipette)
- **Margin Requirement**: 5.0% (1:20 leverage standard for spot gold under FCA/ESMA)
- **Typical Spread**: $0.20 to $0.35 per ounce

---

### 1.2 Risk Budget Calculation
$$\text{Risk Budget (USD)} = \text{Account Equity} \times r_{risk}$$
where default $r_{risk} = 0.01$ (1.0% maximum risk per trade).

---

### 1.3 Price Distance & Monetary Risk per Ounce
Let $S_{entry}$ be the executable entry price and $SL$ be the stop-loss price in USD per ounce:
$$d_{SL} = |S_{entry} - SL| \quad (\text{USD per troy ounce})$$

Total monetary risk per troy ounce incorporates friction:
$$\text{Monetary Risk per Ounce} = d_{SL} + \text{Spread Reserve} + \text{Slippage Reserve} + \text{Commission per Ounce}$$
where:
- $\text{Spread Reserve} = \$0.25/\text{oz}$ (or point-in-time observed spread)
- $\text{Slippage Reserve} = \$0.10/\text{oz}$ (conservative gold execution buffer)
- $\text{Commission per Ounce} = \frac{\$5.00}{100 \text{ oz}} = \$0.05/\text{oz}$

---

### 1.4 Position Sizing Formula
$$\text{Budgeted Position Ounces} = \frac{\text{Risk Budget}}{\text{Monetary Risk per Ounce}}$$
$$\text{Raw Lots} = \frac{\text{Budgeted Position Ounces}}{\text{Contract Size (100 oz)}}$$

### 1.5 Broker Increments & Safety Constraints
- Minimum lot size: 0.01 lot (1 troy ounce).
- Execution lot size rounded down:
  $$\text{Lots}_{exec} = \left\lfloor \frac{\text{Raw Lots}}{0.01} \right\rfloor \times 0.01$$
- Minimum Stop Distance Guard:
  $$d_{SL} \ge \$1.50/\text{oz} \quad (\approx 15 \text{ pips})$$
  Stops narrower than \$1.50/oz are strictly rejected with `STOP_LOSS_TOO_CLOSE_TO_ENTRY` to prevent premature noise stop-outs.
- Margin Safety Check:
  $$\text{Required Margin} = \text{Lots}_{exec} \times 100 \times S_{entry} \times 0.05$$
  If $\text{Required Margin} > \text{Free Margin} \times 0.80$, trade is rejected with `INSUFFICIENT_MARGIN_SAFETY_BUFFER`.

---

## 2. Hard Risk Restrictions & Circuit Breakers

| Layer | Limit Metric | Default Threshold | Action When Breached |
|---|---|---|---|
| **Trade Level** | Max Risk per Trade | 1.0% of Equity | Reject trade candidate |
| **Exposure Level** | Max Total Open Risk | 4.0% of Equity | Reject new signals |
| **Daily Level** | Max Daily Account Drawdown | 3.0% of Daily Start Equity | Trigger **Daily Circuit Breaker** (halt until next 00:00 UTC) |
| **Weekly Level** | Max Weekly Account Drawdown | 6.0% of Weekly Start Equity | Halt trading until weekly risk review |
| **Streak Level** | Consecutive Realized Losses | 4 consecutive losses | 12-hour mandatory cooling-off freeze |
| **System Level** | Global Emergency Kill Switch | Activated via `/admin/killswitch` | Immediately freeze all order executions |

---

## 3. Gold Session Breaks & Macroeconomic Blackouts

1. **Daily Maintenance Roll Break**:
   - Trading is blocked from **22:00 UTC to 23:00 UTC** daily during bank rollover when liquidity collapses and spreads widen abnormally.
2. **High-Impact News Blackout**:
   - $\pm 30 \text{ minutes}$ around US Non-Farm Payrolls (NFP), FOMC rate decisions and press conferences, and US CPI releases.
