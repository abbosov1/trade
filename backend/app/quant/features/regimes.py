"""
Gold Market Regime Detection Engine.

Institutional classification of macro and microstructure regimes for XAU/USD Gold.
Provides:
1. Deterministic primary regime label.
2. Independent multi-factor boolean regime flags.
3. Fully configurable thresholds for quantitative experimentation.
"""

from dataclasses import dataclass
from typing import Dict, Optional
import numpy as np
import pandas as pd


@dataclass
class RegimeConfig:
    """Configurable quantitative thresholds for gold regime detection."""
    adx_trend_threshold: float = 25.0
    adx_strong_trend_threshold: float = 35.0
    ci_choppy_threshold: float = 61.8
    ci_trending_threshold: float = 38.2
    vol_expansion_threshold: float = 1.25
    vol_high_threshold: float = 1.60
    vol_low_threshold: float = 0.70
    spread_friction_threshold: float = 0.40  # Spread / ATR > 40% is abnormal friction


class GoldMarketRegimeDetector:
    """
    Classifies market state into institutional regimes and orthogonal condition flags.
    Operates strictly causally on point-in-time indicators.
    """

    def __init__(self, config: Optional[RegimeConfig] = None):
        self.config = config or RegimeConfig()

    def classify_regimes(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Takes a DataFrame containing calculated indicators and session flags,
        and computes regime columns:
        - market_regime (categorical string)
        - is_trending_up (int 0/1)
        - is_trending_down (int 0/1)
        - is_strong_trend (int 0/1)
        - is_high_volatility (int 0/1)
        - is_low_volatility (int 0/1)
        - is_vol_expansion (int 0/1)
        - is_choppy (int 0/1)
        - is_abnormal_spread (int 0/1)
        - is_session_break (int 0/1)
        """
        res = df.copy()

        # Extract indicators or fallback defaults if warm-up
        adx = res["adx_14"] if "adx_14" in res.columns else pd.Series(0.0, index=res.index)
        plus_di = res["plus_di_14"] if "plus_di_14" in res.columns else pd.Series(0.0, index=res.index)
        minus_di = res["minus_di_14"] if "minus_di_14" in res.columns else pd.Series(0.0, index=res.index)
        ema_stack = res["ema_stack_score"] if "ema_stack_score" in res.columns else pd.Series(0, index=res.index)
        vol_exp = res["vol_expansion_ratio"] if "vol_expansion_ratio" in res.columns else pd.Series(1.0, index=res.index)
        ci = res["choppiness_index_14"] if "choppiness_index_14" in res.columns else pd.Series(50.0, index=res.index)
        spread_to_atr = res["spread_to_atr"] if "spread_to_atr" in res.columns else pd.Series(0.1, index=res.index)

        # Session breaks
        is_break = pd.Series(0, index=res.index)
        if "is_maintenance_break" in res.columns and "is_weekend_closed" in res.columns:
            is_break = (res["is_maintenance_break"] == 1) | (res["is_weekend_closed"] == 1)
        elif "is_maintenance_break" in res.columns:
            is_break = (res["is_maintenance_break"] == 1)

        # 1. Independent Boolean Multi-Factor Flags
        is_trending_up = ((plus_di > minus_di) & (adx >= self.config.adx_trend_threshold) & (ema_stack >= 1))
        is_trending_down = ((minus_di > plus_di) & (adx >= self.config.adx_trend_threshold) & (ema_stack <= -1))
        is_strong_trend = (adx >= self.config.adx_strong_trend_threshold) | (ci <= self.config.ci_trending_threshold)
        is_high_vol = (vol_exp >= self.config.vol_high_threshold)
        is_low_vol = (vol_exp <= self.config.vol_low_threshold)
        is_vol_expansion = (vol_exp >= self.config.vol_expansion_threshold) & ~is_high_vol
        is_choppy = (ci >= self.config.ci_choppy_threshold) & (adx < self.config.adx_trend_threshold)
        is_abnormal_spread = (spread_to_atr >= self.config.spread_friction_threshold)

        res["is_trending_up"] = is_trending_up.astype(int)
        res["is_trending_down"] = is_trending_down.astype(int)
        res["is_strong_trend"] = is_strong_trend.astype(int)
        res["is_high_volatility"] = is_high_vol.astype(int)
        res["is_low_volatility"] = is_low_vol.astype(int)
        res["is_vol_expansion"] = is_vol_expansion.astype(int)
        res["is_choppy"] = is_choppy.astype(int)
        res["is_abnormal_spread"] = is_abnormal_spread.astype(int)
        res["is_session_break"] = is_break.astype(int)

        # 2. Deterministic Primary Regime Classification
        # Hierarchical priority:
        # Break -> Abnormal Spread -> High Vol -> Vol Expansion -> Low Vol -> Strong Trend -> Weak Trend -> Sideways
        regime_conditions = [
            (is_break == 1),
            is_abnormal_spread,
            is_high_vol,
            is_vol_expansion,
            is_low_vol,
            (is_trending_up & (ema_stack >= 2) & is_strong_trend),
            (is_trending_up),
            (is_trending_down & (ema_stack <= -2) & is_strong_trend),
            (is_trending_down),
            is_choppy,
        ]

        regime_labels = [
            "MARKET_CLOSED_OR_BREAK",
            "ABNORMAL_SPREAD",
            "HIGH_VOLATILITY",
            "VOLATILITY_EXPANSION",
            "LOW_VOLATILITY",
            "STRONG_TREND_UP",
            "WEAK_TREND_UP",
            "STRONG_TREND_DOWN",
            "WEAK_TREND_DOWN",
            "SIDEWAYS",
        ]

        res["market_regime"] = np.select(regime_conditions, regime_labels, default="SIDEWAYS")
        return res
