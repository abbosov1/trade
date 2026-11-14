"""
Institutional-Grade Vectorized Technical Indicator Engine for XAU/USD Gold.

Calculates trend, momentum, volatility, and price-action features.
STRICT INVARIANTS:
1. Zero lookahead: all calculations are strictly causal, using only observations tau <= t.
2. Vectorized pandas/numpy computation for maximum performance.
3. Scale-independent normalized features alongside raw price-denominated values.
"""

from typing import Optional
import numpy as np
import pandas as pd


class TechnicalIndicatorEngine:
    """
    Computes a comprehensive suite of institutional quantitative features
    from OHLCV and Bid/Ask market data.
    """

    def __init__(self, prefix: str = ""):
        """
        Optional prefix for multi-timeframe feature names (e.g. 'm15_', 'h1_').
        """
        self.prefix = prefix

    def _col(self, name: str) -> str:
        return f"{self.prefix}{name}" if self.prefix else name

    def compute_all_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Compute full feature set on a DataFrame containing columns:
        ['open', 'high', 'low', 'close', 'volume', 'spread']
        Returns a new DataFrame with all features attached.
        """
        res = df.copy()
        res = self.compute_volatility_features(res)
        res = self.compute_trend_features(res)
        res = self.compute_momentum_features(res)
        res = self.compute_price_action_features(res)
        return res

    def compute_volatility_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        True Range, ATR (14, 21), Parkinson, Garman-Klass, Bollinger Bands,
        Realized Volatility, Volatility Expansion Ratio, and Spread-to-ATR ratio.
        """
        high = df["high"]
        low = df["low"]
        close = df["close"]
        open_p = df["open"]
        prev_close = close.shift(1)

        # 1. True Range
        tr1 = high - low
        tr2 = (high - prev_close).abs()
        tr3 = (low - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        df[self._col("true_range")] = tr

        # 2. Average True Range (Wilder's Exponential Smoothing)
        atr_14 = tr.ewm(alpha=1.0 / 14.0, adjust=False).mean()
        atr_21 = tr.ewm(alpha=1.0 / 21.0, adjust=False).mean()
        df[self._col("atr_14")] = atr_14
        df[self._col("atr_21")] = atr_21
        df[self._col("atr_pct")] = (atr_14 / close) * 100.0

        # 3. Rolling Realized Volatility of 1-bar log returns
        log_ret = np.log(close / prev_close)
        df[self._col("realized_vol_12")] = log_ret.rolling(12).std()
        df[self._col("realized_vol_36")] = log_ret.rolling(36).std()
        df[self._col("realized_vol_72")] = log_ret.rolling(72).std()

        # 4. Parkinson Volatility (High/Low extreme value estimator)
        hl_ratio_sq = (np.log(high / low.replace(0, np.nan))) ** 2
        factor_p = 1.0 / (4.0 * np.log(2.0))
        df[self._col("parkinson_vol_14")] = np.sqrt(factor_p * hl_ratio_sq.rolling(14).mean())

        # 5. Garman-Klass Volatility (Open, High, Low, Close efficient estimator)
        co_ratio_sq = (np.log(close / open_p.replace(0, np.nan))) ** 2
        gk_component = 0.5 * hl_ratio_sq - (2.0 * np.log(2.0) - 1.0) * co_ratio_sq
        gk_mean = gk_component.rolling(14).mean()
        df[self._col("garman_klass_vol_14")] = np.sqrt(np.maximum(gk_mean, 0.0))

        # 6. Bollinger Bands (20 period, 2.0 standard deviations)
        bb_middle = close.rolling(20).mean()
        bb_std = close.rolling(20).std()
        bb_upper = bb_middle + 2.0 * bb_std
        bb_lower = bb_middle - 2.0 * bb_std
        bb_width = bb_upper - bb_lower
        df[self._col("bb_middle_20")] = bb_middle
        df[self._col("bb_upper_20")] = bb_upper
        df[self._col("bb_lower_20")] = bb_lower
        df[self._col("bb_bandwidth_20")] = bb_width / bb_middle
        df[self._col("bb_percent_b_20")] = (close - bb_lower) / (bb_width + 1e-8)

        # 7. Volatility Expansion Ratio (Current ATR_14 vs 72-bar ATR baseline)
        atr_baseline = atr_14.rolling(72).mean()
        df[self._col("vol_expansion_ratio")] = atr_14 / (atr_baseline + 1e-8)

        # 8. Spread Friction Relative to Volatility (Critical for Execution Filtering)
        if "spread" in df.columns:
            df[self._col("spread_to_atr")] = df["spread"] / (atr_14 + 1e-8)
        else:
            df[self._col("spread_to_atr")] = 0.0

        return df

    def compute_trend_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        EMAs (9, 20, 50, 100, 200), SMAs (50, 200), normalized slopes,
        EMA distances in ATR units, and EMA stack alignment score.
        """
        close = df["close"]
        atr = df[self._col("atr_14")] if self._col("atr_14") in df.columns else (df["high"] - df["low"])

        # 1. Exponential Moving Averages
        ema_9 = close.ewm(span=9, adjust=False).mean()
        ema_20 = close.ewm(span=20, adjust=False).mean()
        ema_50 = close.ewm(span=50, adjust=False).mean()
        ema_100 = close.ewm(span=100, adjust=False).mean()
        ema_200 = close.ewm(span=200, adjust=False).mean()

        df[self._col("ema_9")] = ema_9
        df[self._col("ema_20")] = ema_20
        df[self._col("ema_50")] = ema_50
        df[self._col("ema_100")] = ema_100
        df[self._col("ema_200")] = ema_200

        # 2. Simple Moving Averages
        sma_50 = close.rolling(50).mean()
        sma_200 = close.rolling(200).mean()
        df[self._col("sma_50")] = sma_50
        df[self._col("sma_200")] = sma_200

        # 3. Normalized EMA Slopes (Delta over 3 bars in ATR units)
        df[self._col("ema_9_slope_atr")] = (ema_9 - ema_9.shift(3)) / (3.0 * atr + 1e-8)
        df[self._col("ema_20_slope_atr")] = (ema_20 - ema_20.shift(3)) / (3.0 * atr + 1e-8)
        df[self._col("ema_50_slope_atr")] = (ema_50 - ema_50.shift(5)) / (5.0 * atr + 1e-8)
        df[self._col("ema_200_slope_atr")] = (ema_200 - ema_200.shift(10)) / (10.0 * atr + 1e-8)

        # 4. Price Distance to Moving Averages in ATR Units
        df[self._col("dist_ema_9_atr")] = (close - ema_9) / (atr + 1e-8)
        df[self._col("dist_ema_20_atr")] = (close - ema_20) / (atr + 1e-8)
        df[self._col("dist_ema_50_atr")] = (close - ema_50) / (atr + 1e-8)
        df[self._col("dist_ema_200_atr")] = (close - ema_200) / (atr + 1e-8)

        # 5. EMA Stack Alignment Score (-3 to +3)
        # +3: EMA9 > EMA20 > EMA50 > EMA200
        # +2: EMA9 > EMA20 > EMA50
        # +1: EMA9 > EMA20
        # -1: EMA9 < EMA20
        # -2: EMA9 < EMA20 < EMA50
        # -3: EMA9 < EMA20 < EMA50 < EMA200
        cond_bull_3 = (ema_9 > ema_20) & (ema_20 > ema_50) & (ema_50 > ema_200)
        cond_bull_2 = (ema_9 > ema_20) & (ema_20 > ema_50)
        cond_bull_1 = (ema_9 > ema_20)
        cond_bear_3 = (ema_9 < ema_20) & (ema_20 < ema_50) & (ema_50 < ema_200)
        cond_bear_2 = (ema_9 < ema_20) & (ema_20 < ema_50)
        cond_bear_1 = (ema_9 < ema_20)

        conditions = [
            cond_bull_3,
            cond_bull_2,
            cond_bull_1,
            cond_bear_3,
            cond_bear_2,
            cond_bear_1,
        ]
        choices = [3, 2, 1, -3, -2, -1]
        df[self._col("ema_stack_score")] = np.select(conditions, choices, default=0)

        # 6. Directional Movement Index & ADX (14 period)
        prev_high = df["high"].shift(1)
        prev_low = df["low"].shift(1)
        up_move = df["high"] - prev_high
        down_move = prev_low - df["low"]

        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

        tr = df[self._col("true_range")] if self._col("true_range") in df.columns else atr
        tr_smooth = pd.Series(tr, index=df.index).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        plus_di = 100.0 * (pd.Series(plus_dm, index=df.index).ewm(alpha=1.0 / 14.0, adjust=False).mean() / (tr_smooth + 1e-8))
        minus_di = 100.0 * (pd.Series(minus_dm, index=df.index).ewm(alpha=1.0 / 14.0, adjust=False).mean() / (tr_smooth + 1e-8))

        dx = 100.0 * ((plus_di - minus_di).abs() / ((plus_di + minus_di) + 1e-8))
        adx_14 = dx.ewm(alpha=1.0 / 14.0, adjust=False).mean()

        df[self._col("plus_di_14")] = plus_di
        df[self._col("minus_di_14")] = minus_di
        df[self._col("adx_14")] = adx_14

        # 7. Return Persistence (fraction of positive bars over rolling 12 bars)
        is_pos = (close > close.shift(1)).astype(float)
        df[self._col("return_persistence_12")] = is_pos.rolling(12).mean()

        return df

    def compute_momentum_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        RSI (7, 14), MACD (12, 26, 9), Stochastic Oscillator (14, 3, 3),
        Williams %R, ROC (1, 3, 6, 12), and Log Returns (1, 3, 6, 12).
        """
        close = df["close"]
        high = df["high"]
        low = df["low"]
        atr = df[self._col("atr_14")] if self._col("atr_14") in df.columns else 1.0

        # 1. Relative Strength Index (RSI 7 and 14)
        delta = close.diff()
        gain = delta.clip(lower=0.0)
        loss = -delta.clip(upper=0.0)

        for period in (7, 14):
            avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
            avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
            rs = avg_gain / (avg_loss + 1e-8)
            df[self._col(f"rsi_{period}")] = 100.0 - (100.0 / (1.0 + rs))

        # 2. MACD (12, 26, 9)
        ema_12 = close.ewm(span=12, adjust=False).mean()
        ema_26 = close.ewm(span=26, adjust=False).mean()
        macd_line = ema_12 - ema_26
        macd_signal = macd_line.ewm(span=9, adjust=False).mean()
        macd_hist = macd_line - macd_signal

        df[self._col("macd_line")] = macd_line
        df[self._col("macd_signal")] = macd_signal
        df[self._col("macd_hist")] = macd_hist
        df[self._col("macd_hist_slope_atr")] = (macd_hist - macd_hist.shift(1)) / (atr + 1e-8)

        # 3. Stochastic Oscillator (14, 3, 3)
        lowest_14 = low.rolling(14).min()
        highest_14 = high.rolling(14).max()
        range_14 = highest_14 - lowest_14 + 1e-8
        fast_k = 100.0 * (close - lowest_14) / range_14
        stoch_k = fast_k.rolling(3).mean()
        stoch_d = stoch_k.rolling(3).mean()

        df[self._col("stoch_k_14")] = stoch_k
        df[self._col("stoch_d_14")] = stoch_d

        # 4. Williams %R (14)
        df[self._col("williams_r_14")] = -100.0 * (highest_14 - close) / range_14

        # 5. Rate of Change (ROC % over 1, 3, 6, 12 bars)
        for k in (1, 3, 6, 12):
            df[self._col(f"roc_{k}")] = ((close - close.shift(k)) / (close.shift(k) + 1e-8)) * 100.0

        # 6. Log Returns (1, 3, 6, 12 bars)
        for k in (1, 3, 6, 12):
            df[self._col(f"log_ret_{k}")] = np.log(close / close.shift(k))

        return df

    def compute_price_action_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Candle geometry, wick ratios, breakout distances from rolling 20-bar extremes,
        and Choppiness Index.
        """
        open_p = df["open"]
        high = df["high"]
        low = df["low"]
        close = df["close"]
        atr = df[self._col("atr_14")] if self._col("atr_14") in df.columns else 1.0

        candle_range = (high - low).clip(lower=1e-8)
        body = (close - open_p).abs()
        upper_wick = high - np.maximum(open_p, close)
        lower_wick = np.minimum(open_p, close) - low

        df[self._col("candle_range")] = candle_range
        df[self._col("candle_body")] = body
        df[self._col("candle_upper_wick")] = upper_wick
        df[self._col("candle_lower_wick")] = lower_wick
        df[self._col("body_to_range_ratio")] = body / candle_range
        df[self._col("upper_rejection_ratio")] = upper_wick / candle_range
        df[self._col("lower_rejection_ratio")] = lower_wick / candle_range

        # Breakout distances from rolling 20-bar High and Low
        rolling_high_20 = high.rolling(20).max()
        rolling_low_20 = low.rolling(20).min()
        df[self._col("breakout_dist_high_atr")] = (close - rolling_high_20) / (atr + 1e-8)
        df[self._col("breakout_dist_low_atr")] = (close - rolling_low_20) / (atr + 1e-8)

        # Choppiness Index (14 period)
        # CI = 100 * LOG10( SUM(TrueRange, 14) / (MaxHigh(14) - MinLow(14)) ) / LOG10(14)
        tr = df[self._col("true_range")] if self._col("true_range") in df.columns else (high - low)
        tr_sum_14 = tr.rolling(14).sum()
        hh_14 = high.rolling(14).max()
        ll_14 = low.rolling(14).min()
        range_hh_ll = hh_14 - ll_14 + 1e-8
        ci = 100.0 * np.log10(tr_sum_14 / range_hh_ll) / np.log10(14.0)
        df[self._col("choppiness_index_14")] = ci.clip(lower=0.0, upper=100.0)

        return df
