# Institutional Quantitative Methodology & Mathematical Formulations
## Primary Instrument: XAU/USD Gold against US Dollar

## 1. Triple-Barrier Method Formulation for Spot Gold

For any decision timestamp $t_0$, let $S_{t_0}$ denote the reference price in USD per troy ounce (executable Ask for BUY, executable Bid for SELL). Let $ATR_{t_0}$ denote the 14-period Average True Range calculated in USD/oz on the base decision timeframe (e.g., M5).

The three barriers are defined as follows:

### 1.1 Profit-Taking Barrier (Upper Barrier for Long, Lower for Short)
$$TP_{long} = S_{t_0} + k_{TP} \cdot ATR_{t_0}, \quad k_{TP} = 2.2$$
$$TP_{short} = S_{t_0} - k_{TP} \cdot ATR_{t_0}$$

### 1.2 Stop-Loss Barrier (Lower Barrier for Long, Upper for Short)
$$SL_{long} = S_{t_0} - k_{SL} \cdot ATR_{t_0}, \quad k_{SL} = 1.2$$
$$SL_{short} = S_{t_0} + k_{SL} \cdot ATR_{t_0}$$
with a minimum stop distance floor:
$$|S_{t_0} - SL| \ge \max(1.2 \cdot ATR_{t_0}, 3.5 \cdot \text{Spread}, \$1.50/\text{oz})$$

### 1.3 Vertical Time Horizon Barrier
$$T_{horizon} = t_0 + H \cdot \Delta t, \quad H = 16 \text{ bars (80 minutes on M5)}$$

### 1.4 Intrabar Collision & Pessimistic Execution Rule
If at bar $t \in (t_0, T_{horizon}]$, we observe both:
$$High_t \ge TP_{long} \quad \text{and} \quad Low_t \le SL_{long}$$
and sub-bar tick data is unavailable:
$$\text{Exit Event} = \mathbf{SL\_HIT} \quad (\text{Conservative Pessimistic Principle})$$
This prevents optimistic labeling bias from inflating model training performance.

### 1.5 Label Assignment
$$y(t_0) = \begin{cases}
+1 & \text{if } TP \text{ touched before } SL \text{ and before } T_{horizon} \\
-1 & \text{if } SL \text{ touched before } TP \text{ and before } T_{horizon} \\
0 & \text{if } T_{horizon} \text{ reached without touching either barrier (or return inside friction band)}
\end{cases}$$

---

## 2. Leakage-Proof Multi-Timeframe Alignment

Let $\mathcal{T}_{M5} = \{t_1, t_2, \dots\}$ be the timestamps of M5 candle closes.
Let $\mathcal{T}_{H1} = \{\tau_1, \tau_2, \dots\}$ be the timestamps of H1 candle closes.

At decision time $t \in \mathcal{T}_{M5}$, any feature $f_{H1}(t)$ derived from the H1 series must satisfy:
$$f_{H1}(t) = g\left(\{ C_\tau, H_\tau, L_\tau, O_\tau \}_{\tau \le \text{as\_of}(t)}\right)$$
where:
$$\text{as\_of}(t) = \max \{ \tau \in \mathcal{T}_{H1} \mid \tau \le t \}$$

**Invariant**: At $t = \text{14:05 UTC}$, the current H1 bar (which ends at 15:00 UTC) is strictly forbidden from entering any calculation. The latest admissible H1 bar is the one that finalized at 14:00 UTC.

---

## 3. Probability Calibration & Expected Value ($EV$)

Gradient boosted decision trees output score vectors $\mathbf{z}(x) = (z_{buy}, z_{wait}, z_{sell})$ which are transformed via softmax:
$$\hat{p}_k = \frac{e^{z_k}}{\sum_{j} e^{z_j}}$$
Because softmax outputs from trees tend to be overconfident or poorly calibrated near decision boundaries, we apply **Platt Scaling** or **Isotonic Calibration** fitted exclusively on out-of-fold validation predictions:
$$P_{cal}(y = k \mid x) = \sigma(a_k z_k + b_k)$$

### Net Expected Value ($EV_{net}$) Calculation
For a BUY opportunity:
$$EV_{net}^{BUY} = P_{cal}(BUY) \cdot (TP_{pips} - c_{spread} - c_{slip}) - P_{cal}(SELL \cup SL) \cdot (SL_{pips} + c_{spread} + c_{slip})$$
where:
- $TP_{pips} = 2.2 \times ATR_{pips}$
- $SL_{pips} = 1.2 \times ATR_{pips}$
- $c_{spread}$ is current observed bid-ask spread in pips.
- $c_{slip}$ is conservative slippage buffer in pips (default 0.2 pips).

**Trade Decision Rule**:
$$\text{Decision} = \begin{cases}
\text{BUY} & \text{if } P_{cal}(BUY) \ge \tau_{conf} \land EV_{net}^{BUY} \ge EV_{min} \land \text{Regime} \in \mathcal{R}_{valid} \land \text{RiskOK} \\
\text{SELL} & \text{if } P_{cal}(SELL) \ge \tau_{conf} \land EV_{net}^{SELL} \ge EV_{min} \land \text{Regime} \in \mathcal{R}_{valid} \land \text{RiskOK} \\
\text{WAIT} & \text{otherwise}
\end{cases}$$
Default parameters: $\tau_{conf} = 0.60$, $EV_{min} = 1.0 \text{ pip}$.

---

## 4. Market Regime Detection Formulation

The regime detection layer synthesizes four orthogonal market dimensions:
1. **Trend Strength**: Calculated via $ADX(14)$. If $ADX > 25$, market is in a directional regime; if $ADX < 20$, market is sideways/choppy.
2. **Choppiness Index ($CI$)**:
   $$CI = 100 \cdot \frac{\log_{10}\left(\frac{\sum_{i=1}^{n} ATR_1(i)}{\max(High_n) - \min(Low_n)}\right)}{\log_{10}(n)}$$
   - $CI > 61.8 \implies$ Choppy / Mean-Reverting.
   - $CI < 38.2 \implies$ Strong Trend.
3. **Volatility Ratio**:
   $$VR = \frac{ATR(14)}{\text{EMA}(ATR(14), 100)}$$
   - $VR > 1.5 \implies$ High Volatility / Expansion.
   - $VR < 0.7 \implies$ Low Volatility / Squeeze.
4. **Moving Average Structure**:
   - Bullish Stack: $EMA(20) > EMA(50) > EMA(200)$ and Slope($EMA(50)) > 0$.
   - Bearish Stack: $EMA(20) < EMA(50) < EMA(200)$ and Slope($EMA(50)) < 0$.

### Discrete Output States:
- `STRONG_TREND_UP`
- `WEAK_TREND_UP`
- `STRONG_TREND_DOWN`
- `WEAK_TREND_DOWN`
- `SIDEWAYS`
- `HIGH_VOLATILITY`
- `LOW_VOLATILITY`
- `ABNORMAL_CONDITIONS`

---

## 5. Purged Walk-Forward Cross-Validation with Embargo

Given $N$ chronological observations, walk-forward validation divides time into sequential rolling windows:
$$\mathcal{W}_k = [\text{Train}_k, \text{Purge}_k, \text{Val}_k, \text{Embargo}_k]$$
1. **Train Window**: Fixed historical length or expanding window.
2. **Purge Buffer**: Any training observation whose triple-barrier evaluation horizon $[t, t + 16 \text{ bars}]$ overlaps with $\text{Val}_k$ is dropped from the training set.
3. **Val Window**: Out-of-sample forward evaluation block.
4. **Embargo Buffer**: An embargo of 16 bars is enforced immediately following the validation set to eliminate serial correlation leakage.

```text
[   Training Fold   ] [Purge] [  Validation Fold  ] [Embargo] [ Next Fold ... ]
```
