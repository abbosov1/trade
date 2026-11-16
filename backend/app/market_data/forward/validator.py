"""
Phase 9: Forward Quote Validator & Microstructure Anomaly Detector.
Enforces non-negotiable data integrity checks: finite positive quotes, non-negative spreads,
crossed quote rejection, zero spread detection, clock skew and staleness limits,
Phase 5 spread-surge protection integration, and strictly trailing 5-sigma price spike detection.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import statistics
from typing import Deque, List, Optional
import uuid

from backend.app.market_data.forward.models import (
    AnomalyRecord,
    ForwardQuote,
    MicrostructureAnomalyType,
)
from backend.app.quant.news.spread_surge import SpreadSurgeDetector, SpreadSurgeConfig


@dataclass
class ValidationResult:
    """Outcome of validating an incoming forward market quote."""
    is_valid: bool
    rejection_reasons: List[str] = field(default_factory=list)
    anomalies: List[AnomalyRecord] = field(default_factory=list)


class QuoteValidator:
    """
    Point-in-time deterministic quote validator and microstructure anomaly detector.
    Does not silently repair crossed quotes, interpolate missing sides, or peek into the future.
    """

    def __init__(
        self,
        max_staleness_seconds: float = 30.0,
        max_clock_skew_seconds: float = 10.0,
        spike_sigma_threshold: float = 5.0,
        spike_window_size: int = 50,
        min_spike_samples: int = 15,
        spread_surge_detector: Optional[SpreadSurgeDetector] = None,
    ):
        self.max_staleness_seconds = max_staleness_seconds
        self.max_clock_skew_seconds = max_clock_skew_seconds
        self.spike_sigma_threshold = spike_sigma_threshold
        self.spike_window_size = spike_window_size
        self.min_spike_samples = min_spike_samples
        self._price_history: Deque[float] = deque(maxlen=spike_window_size)

        # Reuse existing Phase 5 spread surge detector
        self.spread_surge_detector = spread_surge_detector or SpreadSurgeDetector(
            config=SpreadSurgeConfig(
                spread_multiplier=2.0,
                lookback_samples=60,
                min_samples_required=20,
                absolute_spread_floor=0.20,
                consecutive_triggers=2,
                consecutive_recoveries=3,
                max_quote_staleness_seconds=max_staleness_seconds,
            )
        )

    def validate_quote(self, quote: ForwardQuote) -> ValidationResult:
        rejections: List[str] = []
        anomalies: List[AnomalyRecord] = []
        now = datetime.now(timezone.utc)

        # 1. Finite Positive Bid and Ask
        if not math.isfinite(quote.bid) or quote.bid <= 0.0:
            rejections.append(f"Invalid non-positive or non-finite Bid: {quote.bid}")
        if not math.isfinite(quote.ask) or quote.ask <= 0.0:
            rejections.append(f"Invalid non-positive or non-finite Ask: {quote.ask}")

        # 2. Crossed Quote Check: Bid > Ask
        # Never silently repair crossed quotes. Reject immediately.
        if math.isfinite(quote.bid) and math.isfinite(quote.ask):
            if quote.bid > quote.ask:
                rejections.append(f"Crossed market quote: Bid {quote.bid:.2f} > Ask {quote.ask:.2f}")
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.CROSSED_QUOTE,
                        symbol=quote.normalized_symbol,
                        detected_at=now,
                        quote_provider_time=quote.provider_timestamp,
                        bid=quote.bid,
                        ask=quote.ask,
                        spread=quote.spread,
                        details=f"Bid ({quote.bid}) strictly exceeds Ask ({quote.ask})",
                        action_taken="REJECTED",
                    )
                )

            # 3. Zero-Spread Microstructure Anomaly
            if abs(quote.ask - quote.bid) < 1e-6:
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.ZERO_SPREAD,
                        symbol=quote.normalized_symbol,
                        detected_at=now,
                        quote_provider_time=quote.provider_timestamp,
                        bid=quote.bid,
                        ask=quote.ask,
                        spread=quote.spread,
                        details="Zero spread observed on spot metal instrument",
                        action_taken="FLAGGED",
                    )
                )

        # 4. Non-Negative Spread
        if quote.spread < 0.0:
            rejections.append(f"Negative spread detected: {quote.spread}")

        # 5. Timezone-Aware UTC Timestamp Checks
        if quote.provider_timestamp.tzinfo is None:
            rejections.append("Provider timestamp must be timezone-aware UTC")
        if quote.receipt_timestamp.tzinfo is None:
            rejections.append("Receipt timestamp must be timezone-aware UTC")

        # 6. Provider/Receipt Clock Skew Check
        skew_seconds = abs((quote.receipt_timestamp - quote.provider_timestamp).total_seconds())
        if skew_seconds > self.max_clock_skew_seconds:
            anomalies.append(
                AnomalyRecord(
                    anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                    anomaly_type=MicrostructureAnomalyType.CLOCK_SKEW,
                    symbol=quote.normalized_symbol,
                    detected_at=now,
                    quote_provider_time=quote.provider_timestamp,
                    bid=quote.bid,
                    ask=quote.ask,
                    spread=quote.spread,
                    threshold_value=self.max_clock_skew_seconds,
                    baseline_value=skew_seconds,
                    details=f"Excessive clock skew: {skew_seconds:.2f}s > {self.max_clock_skew_seconds}s",
                    action_taken="FLAGGED",
                )
            )

        # 7. Quote Staleness Check
        age_seconds = (quote.receipt_timestamp - quote.provider_timestamp).total_seconds()
        if age_seconds > self.max_staleness_seconds:
            rejections.append(f"Quote age {age_seconds:.2f}s exceeds maximum staleness limit of {self.max_staleness_seconds}s")
            anomalies.append(
                AnomalyRecord(
                    anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                    anomaly_type=MicrostructureAnomalyType.STALE_QUOTE,
                    symbol=quote.normalized_symbol,
                    detected_at=now,
                    quote_provider_time=quote.provider_timestamp,
                    bid=quote.bid,
                    ask=quote.ask,
                    spread=quote.spread,
                    threshold_value=self.max_staleness_seconds,
                    baseline_value=age_seconds,
                    details=f"Quote age {age_seconds:.2f}s exceeded staleness threshold",
                    action_taken="REJECTED",
                )
            )

        # If basic sanity checks passed, evaluate dynamic trailing microstructure anomalies
        if not rejections:
            mid = quote.mid_price

            # 8. Extreme Price Spike Detection (Strictly trailing baseline, zero future lookahead)
            if len(self._price_history) >= self.min_spike_samples:
                mean_price = statistics.mean(self._price_history)
                stdev_price = statistics.stdev(self._price_history)
                if stdev_price > 1e-6:
                    z_score = abs(mid - mean_price) / stdev_price
                    if z_score > self.spike_sigma_threshold:
                        rejections.append(
                            f"Extreme price spike: mid {mid:.2f} deviates {z_score:.2f}σ from trailing mean {mean_price:.2f}"
                        )
                        anomalies.append(
                            AnomalyRecord(
                                anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                                anomaly_type=MicrostructureAnomalyType.PRICE_SPIKE,
                                symbol=quote.normalized_symbol,
                                detected_at=now,
                                quote_provider_time=quote.provider_timestamp,
                                bid=quote.bid,
                                ask=quote.ask,
                                spread=quote.spread,
                                baseline_value=round(mean_price, 2),
                                threshold_value=round(self.spike_sigma_threshold, 1),
                                details=f"Price z-score {z_score:.2f} exceeded {self.spike_sigma_threshold}σ",
                                action_taken="REJECTED",
                            )
                        )

            # 9. Phase 5 Spread Surge Evaluation
            try:
                surge_result = self.spread_surge_detector.evaluate_quote(
                    bid=quote.bid,
                    ask=quote.ask,
                    quote_timestamp=quote.provider_timestamp,
                    as_of_time=quote.receipt_timestamp,
                )
                if surge_result.is_surge_active:
                    anomalies.append(
                        AnomalyRecord(
                            anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                            anomaly_type=MicrostructureAnomalyType.SPREAD_SURGE,
                            symbol=quote.normalized_symbol,
                            detected_at=now,
                            quote_provider_time=quote.provider_timestamp,
                            bid=quote.bid,
                            ask=quote.ask,
                            spread=quote.spread,
                            baseline_value=surge_result.baseline_spread,
                            threshold_value=surge_result.threshold_spread,
                            details=f"Causal spread surge active: expansion ratio {surge_result.expansion_ratio:.2f}",
                            action_taken="SURGE_FLAGGED",
                        )
                    )
            except Exception as e:
                # If spread surge evaluation fails integrity check
                rejections.append(f"Spread surge evaluation failed: {e}")

            # Append to trailing baseline ONLY IF valid and non-anomalous (zero future contamination)
            if not rejections:
                self._price_history.append(mid)

        is_valid = len(rejections) == 0
        return ValidationResult(is_valid=is_valid, rejection_reasons=rejections, anomalies=anomalies)
