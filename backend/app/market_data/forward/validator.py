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
    ForwardBar,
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

        # 4. Non-Negative Spread & Spread Arithmetic Invariant
        if quote.spread < 0.0:
            rejections.append(f"Negative spread detected: {quote.spread}")
        elif math.isfinite(quote.bid) and math.isfinite(quote.ask):
            computed_spread = round(quote.ask - quote.bid, 4)
            if quote.stated_spread is not None and abs(quote.stated_spread - computed_spread) > 1e-4:
                rejections.append(
                    f"Spread arithmetic mismatch: stated spread {quote.stated_spread} != Ask ({quote.ask}) - Bid ({quote.bid}) = {computed_spread}"
                )
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.SPREAD_ARITHMETIC_MISMATCH,
                        symbol=quote.normalized_symbol,
                        detected_at=now,
                        quote_provider_time=quote.provider_timestamp,
                        bid=quote.bid,
                        ask=quote.ask,
                        spread=quote.stated_spread,
                        details=f"Spread arithmetic mismatch: stated spread {quote.stated_spread} vs computed {computed_spread}",
                        action_taken="REJECTED",
                    )
                )

        # 4b. Spot Gold Price Scale Sanity (USD/oz)
        if quote.normalized_symbol.upper() == "XAUUSD" and math.isfinite(quote.bid):
            if quote.bid < 100.0 or quote.bid > 20000.0:
                rejections.append(
                    f"XAUUSD spot price {quote.bid} out of physical bounds [100.0, 20000.0] USD/oz"
                )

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


class CandleValidator:
    """
    Deterministic validator for streaming and historical market bars.
    Enforces non-negotiable OHLC invariants, timeframe boundary validity,
    Bid/Ask series coherence, and provenance retention.
    """

    @staticmethod
    def validate_bar(bar: ForwardBar) -> ValidationResult:
        rejections: List[str] = []
        anomalies: List[AnomalyRecord] = []
        now = datetime.now(timezone.utc)

        # 1. Finite positive OHLC
        for name, val in [("open", bar.open), ("high", bar.high), ("low", bar.low), ("close", bar.close)]:
            if not math.isfinite(val) or val <= 0.0:
                rejections.append(f"Invalid non-positive or non-finite {name}: {val}")

        # 2. Basic OHLC Invariant: High >= max(Open, Close, Low) and Low <= min(Open, Close, High)
        if math.isfinite(bar.open) and math.isfinite(bar.high) and math.isfinite(bar.low) and math.isfinite(bar.close):
            expected_max = max(bar.open, bar.close, bar.low)
            expected_min = min(bar.open, bar.close, bar.high)
            bid_ref = bar.bid_close if bar.bid_close is not None else bar.close
            ask_ref = bar.ask_close if bar.ask_close is not None else bar.close
            spread_ref = round(ask_ref - bid_ref, 4)

            if bar.high < expected_max - 1e-6:
                rejections.append(f"High ({bar.high}) is lower than max(Open, Close, Low) ({expected_max})")
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.OHLC_INVARIANT_VIOLATION,
                        symbol=bar.symbol,
                        detected_at=now,
                        quote_provider_time=bar.last_observation_timestamp,
                        bid=bid_ref,
                        ask=ask_ref,
                        spread=spread_ref,
                        details=f"Bar high {bar.high} violated maximum boundary {expected_max}",
                        action_taken="REJECTED",
                    )
                )
            if bar.low > expected_min + 1e-6:
                rejections.append(f"Low ({bar.low}) is higher than min(Open, Close, High) ({expected_min})")
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.OHLC_INVARIANT_VIOLATION,
                        symbol=bar.symbol,
                        detected_at=now,
                        quote_provider_time=bar.last_observation_timestamp,
                        bid=bid_ref,
                        ask=ask_ref,
                        spread=spread_ref,
                        details=f"Bar low {bar.low} violated minimum boundary {expected_min}",
                        action_taken="REJECTED",
                    )
                )

        # 3. Interval boundary order: interval_start < interval_end
        if bar.interval_start >= bar.interval_end:
            rejections.append(
                f"Invalid bar interval: start {bar.interval_start} >= end {bar.interval_end}"
            )

        # 4. Bid / Ask OHLC Bounds (if tracked)
        if bar.bid_open is not None and bar.bid_high is not None and bar.bid_low is not None and bar.bid_close is not None:
            bid_max = max(bar.bid_open, bar.bid_close, bar.bid_low)
            bid_min = min(bar.bid_open, bar.bid_close, bar.bid_high)
            if bar.bid_high < bid_max - 1e-6:
                rejections.append(f"Bid High ({bar.bid_high}) is lower than max(Bid Open, Close, Low) ({bid_max})")
            if bar.bid_low > bid_min + 1e-6:
                rejections.append(f"Bid Low ({bar.bid_low}) is higher than min(Bid Open, Close, High) ({bid_min})")

        if bar.ask_open is not None and bar.ask_high is not None and bar.ask_low is not None and bar.ask_close is not None:
            ask_max = max(bar.ask_open, bar.ask_close, bar.ask_low)
            ask_min = min(bar.ask_open, bar.ask_close, bar.ask_high)
            if bar.ask_high < ask_max - 1e-6:
                rejections.append(f"Ask High ({bar.ask_high}) is lower than max(Ask Open, Close, Low) ({ask_max})")
            if bar.ask_low > ask_min + 1e-6:
                rejections.append(f"Ask Low ({bar.ask_low}) is higher than min(Ask Open, Close, High) ({ask_min})")

        # 5. Non-crossed Bid/Ask Close
        if bar.bid_close is not None and bar.ask_close is not None:
            if bar.bid_close > bar.ask_close:
                rejections.append(f"Crossed bar close: Bid Close ({bar.bid_close}) > Ask Close ({bar.ask_close})")

        # 6. Spot Gold price scale sanity (USD/oz)
        if bar.symbol.upper() == "XAUUSD" and math.isfinite(bar.close):
            if bar.close < 100.0 or bar.close > 20000.0:
                rejections.append(f"XAUUSD bar close {bar.close} out of physical bounds [100.0, 20000.0] USD/oz")

        return ValidationResult(is_valid=len(rejections) == 0, rejection_reasons=rejections, anomalies=anomalies)


def validate_quote_candle_consistency(quote: ForwardQuote, bar: ForwardBar) -> ValidationResult:
    """
    Validates temporal and logical consistency between a quote and a candle.
    For genuine quotes and candles derived from the same verified source:
    - Quotes within [interval_start, interval_end) must be bounded by finalized extremes.
    - A quote arriving after interval_end is causal forward market progression, not corruption.
    - Quotes and candles with mismatched provenance are rejected from cross-comparison.
    """
    rejections: List[str] = []
    anomalies: List[AnomalyRecord] = []

    # 1. Symbol matching
    if quote.normalized_symbol.upper() != bar.symbol.upper():
        rejections.append(f"Symbol mismatch: quote '{quote.normalized_symbol}' != bar '{bar.symbol}'")
        return ValidationResult(is_valid=False, rejection_reasons=rejections, anomalies=anomalies)

    # 2. Strict Provenance Alignment: do not compare unrelated source provenances
    if quote.provenance != bar.provenance:
        rejections.append(
            f"Provenance mismatch: quote is '{quote.provenance.value}' but bar is '{bar.provenance.value}'. "
            "Cross-provenance consistency comparison forbidden."
        )
        return ValidationResult(is_valid=False, rejection_reasons=rejections, anomalies=anomalies)

    # 3. Temporal Relationship Validation
    if quote.provider_timestamp < bar.interval_start:
        rejections.append(
            f"Quote provider timestamp ({quote.provider_timestamp}) strictly precedes bar interval start ({bar.interval_start})"
        )

    # 4. Intrabar Quote Extreme Bounds Verification
    if bar.interval_start <= quote.provider_timestamp < bar.interval_end and bar.is_finalized:
        # Quote fell inside the bar interval; its price must not exceed finalized bar bounds (within 0.01 tolerance)
        if quote.mid_price > bar.high + 0.01 or quote.mid_price < bar.low - 0.01:
            rejections.append(
                f"Quote mid price {quote.mid_price:.2f} outside finalized bar range [{bar.low:.2f}, {bar.high:.2f}]"
            )

    return ValidationResult(is_valid=len(rejections) == 0, rejection_reasons=rejections, anomalies=anomalies)
