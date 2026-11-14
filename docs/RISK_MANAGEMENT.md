# Institutional Risk Management & Capital Preservation Specification

## 1. Capital Risk & Position Sizing Engine

The platform operates on a strict **Risk-Budgeting Framework** where position size is dynamically derived from distance to stop-loss, quote currency conversion, and current account equity.

### 1.1 Risk Budget Calculation
$$\text{Risk Budget} = \text{Account Equity} \times r_{risk}$$
where default $r_{risk} = 0.01$ (1.0% maximum risk per trade).

### 1.2 Stop Distance & Monetary Loss per Unit
For EUR/USD:
- Base currency: EUR
- Quote currency: USD
- 1 standard lot = 100,000 EUR
- 1 pip = 0.0001
- Monetary value of 1 pip for 1 standard lot = $100,000 \times 0.0001 = \$10.00 \text{ USD}$.

Let $d_{SL} = |S_{entry} - SL| \text{ in price units}$, and $d_{SL, pips} = \frac{d_{SL}}{0.0001}$.

$$\text{Monetary Risk per Lot} = d_{SL, pips} \times \$10.00 + (\text{Commission per Lot}) + (\text{Slippage Reserve})$$

### 1.3 Position Sizing Formula
$$\text{Raw Lots} = \frac{\text{Risk Budget}}{\text{Monetary Risk per Lot}}$$

### 1.4 Broker Increments & Safety Constraints
- Minimum lot size: 0.01 micro-lot (1,000 units).
- Increment step: 0.01 lot.
- Execution lot size:
  $$\text{Lots}_{exec} = \left\lfloor \frac{\text{Raw Lots}}{0.01} \right\rfloor \times 0.01$$
- Margin Check:
  $$\text{Required Margin} = \frac{\text{Lots}_{exec} \times 100,000 \times S_{entry}}{\text{Account Leverage}}$$
  If $\text{Required Margin} > \text{Free Margin} \times 0.80$, the trade is strictly **REJECTED** with reason `INSUFFICIENT_MARGIN_SAFETY_BUFFER`.

---

## 2. Hard Risk Restrictions & Circuit Breakers

The risk engine enforces five independent layers of account defense:

| Layer | Limit Metric | Default Threshold | Action When Breached |
|---|---|---|---|
| **Trade Level** | Max Risk per Trade | 1.0% of Equity | Reject trade candidate |
| **Exposure Level** | Max Total Open Risk | 4.0% of Equity | Reject new signals |
| **Daily Level** | Max Daily Account Drawdown | 3.0% of Daily Start Equity | Trigger **Daily Circuit Breaker** (halt until next 00:00 UTC) |
| **Weekly Level** | Max Weekly Account Drawdown | 6.0% of Weekly Start Equity | Halt trading until weekly risk review |
| **Streak Level** | Consecutive Realized Losses | 4 consecutive losses | 12-hour mandatory cooling-off freeze |
| **System Level** | Global Emergency Kill Switch | Activated via `/admin/killswitch` | Immediately close or freeze all active orders |

---

## 3. News & Economic Blackout Engine

Trading around high-impact macro events introduces severe slippage and spread widening.
- **Blackout Window**:
  - $t_{event} - 30 \text{ minutes}$ to $t_{event} + 30 \text{ minutes}$.
- **Monitored High-Impact Events**:
  - US Non-Farm Payrolls (NFP)
  - Federal Open Market Committee (FOMC) Rate Decision & Press Conference
  - US Consumer Price Index (CPI)
  - ECB Interest Rate Decision & Press Conference
  - US Gross Domestic Product (GDP)
- **Fallback Rule**:
  If the economic calendar feed is unreachable or disconnected for $> 6$ hours, trading automatically switches to `WAIT (NEWS_CALENDAR_STALE)`.
