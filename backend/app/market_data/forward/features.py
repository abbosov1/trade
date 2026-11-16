"""
Phase 9: Incremental Microstructure & Volatility Feature Pipeline.
Computes causal, point-in-time streaming features (EMA, ATR-14, Parkinson Volatility-14,
Rolling Spread Median Baseline, Spread Expansion Ratio, and Latency Metrics)
matching existing Phase 4/5 mathematical definitions.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import statistics
from typing import Deque, Dict, List, Optional

from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardBar,
    ForwardQuote,
)


@dataclass(frozen=True)
class FeatureObservation:
    """Individual point-in-time computed feature value with full provenance and versioning."""
    feature_name: str
    feature_version: str
    timeframe: str
    value: float
    available_at: datetime
    provenance: DataProvenance
    is_provisional: bool = False
    config_fingerprint: str = "v1.0_default"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "feature_name": self.feature_name,
            "feature_version": self.feature_version,
            "timeframe": self.timeframe,
            "value": round(self.value, 6),
            "available_at": self.available_at.isoformat(),
            "provenance": self.provenance.value,
            "is_provisional": self.is_provisional,
            "config_fingerprint": self.config_fingerprint,
        }


class IncrementalMicrostructurePipeline:
    """
    Causal, streaming feature pipeline.
    Maintains rolling state across incoming forward quotes and completed bars.
    Strictly point-in-time: zero future lookahead.
    """

    def __init__(
        self,
        symbol: str = "XAUUSD",
        atr_period: int = 14,
        parkinson_period: int = 14,
        ema_fast_period: int = 12,
        ema_slow_period: int = 26,
        spread_lookback: int = 60,
    ):
        self.symbol = symbol.upper()
        self.atr_period = atr_period
        self.parkinson_period = parkinson_period
        self.ema_fast_period = ema_fast_period
        self.ema_slow_period = ema_slow_period
        self.spread_lookback = spread_lookback

        # Quote-level rolling state
        self._spread_history: Deque[float] = deque(maxlen=spread_lookback)
        self._quote_timestamps: Deque[datetime] = deque(maxlen=100)
        self._latencies_ms: Deque[float] = deque(maxlen=100)

        # Bar-level rolling state (Finalized bars)
        self._last_close: Optional[float] = None
        self._atr_state: Optional[float] = None
        self._hl_ratio_sq_history: Deque[float] = deque(maxlen=parkinson_period)
        self._ema_fast_state: Optional[float] = None
        self._ema_slow_state: Optional[float] = None

        # Pre-calculated constant factor for Parkinson volatility: 1 / (4 * ln(2))
        self._parkinson_factor = 1.0 / (4.0 * math.log(2.0))

    def update_quote(self, quote: ForwardQuote) -> Dict[str, FeatureObservation]:
        """
        Updates quote-level features on every valid forward quote arrival.
        Returns newly computed quote-level feature observations.
        """
        if quote.normalized_symbol != self.symbol:
            return {}

        now = quote.receipt_timestamp
        self._spread_history.append(quote.spread)
        self._quote_timestamps.append(quote.provider_timestamp)

        latency_ms = (quote.receipt_timestamp - quote.provider_timestamp).total_seconds() * 1000.0
        self._latencies_ms.append(max(0.0, latency_ms))

        # 1. Rolling Spread Median Baseline
        baseline_spread = statistics.median(self._spread_history) if self._spread_history else quote.spread
        baseline_spread = max(0.20, baseline_spread)  # Minimum absolute floor for gold

        # 2. Spread Expansion Ratio
        expansion_ratio = quote.spread / baseline_spread

        # 3. Quote frequency (ticks/sec over last 10 quotes)
        tick_rate = 0.0
        if len(self._quote_timestamps) >= 2:
            dt = (self._quote_timestamps[-1] - self._quote_timestamps[0]).total_seconds()
            if dt > 0.001:
                tick_rate = (len(self._quote_timestamps) - 1) / dt

        avg_latency = statistics.mean(self._latencies_ms) if self._latencies_ms else 0.0

        features: Dict[str, FeatureObservation] = {
            "spread_baseline": FeatureObservation(
                feature_name="spread_baseline",
                feature_version="1.0.0",
                timeframe="TICK",
                value=baseline_spread,
                available_at=now,
                provenance=quote.provenance,
                is_provisional=False,
            ),
            "spread_expansion_ratio": FeatureObservation(
                feature_name="spread_expansion_ratio",
                feature_version="1.0.0",
                timeframe="TICK",
                value=expansion_ratio,
                available_at=now,
                provenance=quote.provenance,
                is_provisional=False,
            ),
            "feed_tick_rate": FeatureObservation(
                feature_name="feed_tick_rate",
                feature_version="1.0.0",
                timeframe="TICK",
                value=tick_rate,
                available_at=now,
                provenance=quote.provenance,
                is_provisional=False,
            ),
            "feed_latency_ms": FeatureObservation(
                feature_name="feed_latency_ms",
                feature_version="1.0.0",
                timeframe="TICK",
                value=avg_latency,
                available_at=now,
                provenance=quote.provenance,
                is_provisional=False,
            ),
        }
        return features

    def update_finalized_bar(self, bar: ForwardBar) -> Dict[str, FeatureObservation]:
        """
        Updates bar-level features upon arrival of a finalized bar.
        Computes exact incremental ATR-14, Parkinson Volatility-14, and EMAs.
        """
        if bar.symbol != self.symbol or not bar.is_finalized:
            return {}

        now = bar.finalized_at or datetime.now(timezone.utc)
        features: Dict[str, FeatureObservation] = {}

        # 1. True Range calculation: max(H-L, |H - prev_C|, |L - prev_C|)
        if self._last_close is not None:
            tr = max(
                bar.high - bar.low,
                abs(bar.high - self._last_close),
                abs(bar.low - self._last_close),
            )
        else:
            tr = bar.high - bar.low

        # 2. Incremental ATR (Wilder's exponential smoothing: alpha = 1 / atr_period)
        alpha_atr = 1.0 / float(self.atr_period)
        if self._atr_state is None:
            self._atr_state = tr
        else:
            self._atr_state = (1.0 - alpha_atr) * self._atr_state + alpha_atr * tr

        features["atr_14"] = FeatureObservation(
            feature_name=f"atr_{self.atr_period}",
            feature_version="1.0.0",
            timeframe=bar.timeframe,
            value=self._atr_state,
            available_at=now,
            provenance=bar.provenance,
            is_provisional=False,
        )

        # 3. Parkinson Volatility: sqrt( factor * mean((ln(H/L))^2) )
        if bar.low > 0.0:
            hl_ratio_sq = (math.log(bar.high / bar.low)) ** 2
            self._hl_ratio_sq_history.append(hl_ratio_sq)
            if len(self._hl_ratio_sq_history) > 0:
                mean_hl = statistics.mean(self._hl_ratio_sq_history)
                parkinson_vol = math.sqrt(self._parkinson_factor * mean_hl)
                features["parkinson_vol_14"] = FeatureObservation(
                    feature_name=f"parkinson_vol_{self.parkinson_period}",
                    feature_version="1.0.0",
                    timeframe=bar.timeframe,
                    value=parkinson_vol,
                    available_at=now,
                    provenance=bar.provenance,
                    is_provisional=False,
                )

        # 4. Exponential Moving Averages (EMA-12, EMA-26)
        alpha_fast = 2.0 / (self.ema_fast_period + 1.0)
        alpha_slow = 2.0 / (self.ema_slow_period + 1.0)

        if self._ema_fast_state is None:
            self._ema_fast_state = bar.close
        else:
            self._ema_fast_state = alpha_fast * bar.close + (1.0 - alpha_fast) * self._ema_fast_state

        if self._ema_slow_state is None:
            self._ema_slow_state = bar.close
        else:
            self._ema_slow_state = alpha_slow * bar.close + (1.0 - alpha_slow) * self._ema_slow_state

        features["ema_12"] = FeatureObservation(
            feature_name="ema_12",
            feature_version="1.0.0",
            timeframe=bar.timeframe,
            value=self._ema_fast_state,
            available_at=now,
            provenance=bar.provenance,
            is_provisional=False,
        )
        features["ema_26"] = FeatureObservation(
            feature_name="ema_26",
            feature_version="1.0.0",
            timeframe=bar.timeframe,
            value=self._ema_slow_state,
            available_at=now,
            provenance=bar.provenance,
            is_provisional=False,
        )

        self._last_close = bar.close
        return features
