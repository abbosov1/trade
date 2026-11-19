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
import logging
import math
import statistics
from typing import Deque, List, Optional, Tuple
import uuid

from backend.app.market_data.forward.models import (
    AnomalyRecord,
    ForwardBar,
    ForwardQuote,
    MicrostructureAnomalyType,
    QuoteValidationStatus,
    RegimeShiftRecord,
    RegimeConfidence,
    QuarantineResolutionType,
    QuarantineResolutionRecord,
)
from backend.app.quant.news.spread_surge import SpreadSurgeDetector, SpreadSurgeConfig

logger = logging.getLogger(__name__)


@dataclass
class CandidateObservation:
    """Quarantined candidate quote held in bounded memory awaiting regime-shift confirmation."""
    quote: ForwardQuote
    mid_price: float
    timestamp: datetime
    z_score: float
    deviation: float


@dataclass
class CandidateBucket:
    """Time-bucketed summary of candidate observations in quarantine for strictly bounded window tracking."""
    start_time: datetime
    end_time: datetime
    start_seq: Optional[int]
    end_seq: Optional[int]
    count: int = 0
    sum_price: float = 0.0
    sum_sq_price: float = 0.0
    min_price: float = float("inf")
    max_price: float = float("-inf")
    direction: int = 0  # +1 for positive displacement, -1 for negative, 0 for mixed


@dataclass
class ValidationResult:
    """Outcome of validating an incoming forward market quote."""
    is_valid: bool
    rejection_reasons: List[str] = field(default_factory=list)
    anomalies: List[AnomalyRecord] = field(default_factory=list)
    status: QuoteValidationStatus = QuoteValidationStatus.VALID
    is_quarantined: bool = False
    regime_shift_detected: bool = False
    regime_record: Optional[RegimeShiftRecord] = None
    quarantine_resolution: Optional[QuarantineResolutionRecord] = None


class QuoteValidator:
    """
    Point-in-time deterministic quote validator and microstructure anomaly detector.
    Does not silently repair crossed quotes, interpolate missing sides, or peek into the future.
    Maintains a bounded causal quarantine buffer with regime-shift recovery to avoid persistent lockout.
    Hardened for high-frequency burst rates (up to 200 quotes/sec) and auditable quarantine outcomes.
    """

    def __init__(
        self,
        max_staleness_seconds: float = 30.0,
        max_clock_skew_seconds: float = 10.0,
        spike_sigma_threshold: float = 5.0,
        spike_window_size: int = 50,
        min_spike_samples: int = 15,
        min_regime_samples: int = 15,
        min_regime_duration_seconds: float = 2.0,
        max_candidate_cluster_stdev: float = 3.0,
        max_quarantine_capacity: int = 50,
        max_quarantine_age_seconds: float = 60.0,
        min_stdev_floor: float = 0.25,
        min_abs_price_deviation: float = 1.00,
        enforce_monotonic_timestamp: bool = False,
        enforce_monotonic_sequence: bool = False,
        spread_surge_detector: Optional[SpreadSurgeDetector] = None,
    ):
        self.max_staleness_seconds = max_staleness_seconds
        self.max_clock_skew_seconds = max_clock_skew_seconds
        self.spike_sigma_threshold = spike_sigma_threshold
        self.spike_window_size = spike_window_size
        self.min_spike_samples = min_spike_samples
        self.min_regime_samples = min_regime_samples
        self.min_regime_duration_seconds = min_regime_duration_seconds
        self.max_candidate_cluster_stdev = max_candidate_cluster_stdev
        self.max_quarantine_capacity = max_quarantine_capacity
        self.max_quarantine_age_seconds = max_quarantine_age_seconds
        self.min_stdev_floor = min_stdev_floor
        self.min_abs_price_deviation = min_abs_price_deviation
        self.enforce_monotonic_timestamp = enforce_monotonic_timestamp
        self.enforce_monotonic_sequence = enforce_monotonic_sequence

        self._price_history: Deque[float] = deque(maxlen=spike_window_size)
        self._quarantine_buffer: List[CandidateObservation] = []
        self._quarantine_start_time: Optional[datetime] = None
        self._quarantine_start_seq: Optional[int] = None
        self._quarantine_run_count: int = 0
        self._total_evicted_count: int = 0

        # Bounded time-bucketed summary for high-frequency coherent regime tracking
        self._bucket_duration_seconds: float = 0.1  # 100ms time slices
        self._bucket_buffer: Deque[CandidateBucket] = deque(maxlen=600)  # Max 60 seconds of history
        self._current_bucket: Optional[CandidateBucket] = None

        self.regime_shift_history: List[RegimeShiftRecord] = []
        self.quarantine_resolutions: List[QuarantineResolutionRecord] = []
        self._last_valid_provider_timestamp: Optional[datetime] = None
        self._last_provider_sequence: Optional[int] = None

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

    def reset_sequence_tracker(self) -> None:
        """Allows feed supervisors to causally reset sequence and timestamp tracking across reconnects."""
        self._last_valid_provider_timestamp = None
        self._last_provider_sequence = None

    def _prune_quarantine_buffer(self, as_of: datetime) -> Optional[QuarantineResolutionRecord]:
        """Prune expired candidates from bounded quarantine buffer and record resolution if expired."""
        if self._quarantine_start_time is not None:
            age = (as_of - self._quarantine_start_time).total_seconds()
            if age > self.max_quarantine_age_seconds:
                # Excursion expired without confirmation
                res_rec = None
                if self._quarantine_buffer:
                    last_cand = self._quarantine_buffer[-1]
                    mean_p = round(statistics.mean(self._price_history) if self._price_history else 0.0, 2)
                    stdev_p = round(statistics.stdev(self._price_history) if len(self._price_history) >= 2 else 0.0, 3)
                    res_rec = QuarantineResolutionRecord(
                        resolution_id=f"qres_{uuid.uuid4().hex[:12]}",
                        symbol=last_cand.quote.normalized_symbol,
                        resolution_type=QuarantineResolutionType.EXPIRED,
                        resolved_at=as_of,
                        quarantine_start_time=self._quarantine_start_time,
                        quarantine_end_time=last_cand.timestamp,
                        start_sequence=self._quarantine_start_seq,
                        end_sequence=last_cand.quote.provider_sequence,
                        candidate_count=self._quarantine_run_count,
                        duration_seconds=age,
                        prior_baseline_mean=mean_p,
                        prior_baseline_stdev=stdev_p,
                        new_baseline_mean=None,
                        new_baseline_stdev=None,
                        resolution_price=last_cand.mid_price,
                        confidence=RegimeConfidence.SINGLE_PROVIDER_COHERENT,
                        details=f"Quarantine run expired after {age:.2f}s > {self.max_quarantine_age_seconds}s limit",
                    )
                    self.quarantine_resolutions.append(res_rec)
                self._quarantine_buffer.clear()
                self._bucket_buffer.clear()
                self._current_bucket = None
                self._quarantine_start_time = None
                self._quarantine_start_seq = None
                self._quarantine_run_count = 0
                return res_rec
        return None

    def resolve_active_quarantine_on_shutdown(self) -> Optional[QuarantineResolutionRecord]:
        """Explicitly resolves any active ongoing quarantine excursion when collection session shuts down."""
        if self._quarantine_start_time is None or self._quarantine_run_count == 0:
            return None

        now = datetime.now(timezone.utc)
        duration = (now - self._quarantine_start_time).total_seconds()
        last_cand = self._quarantine_buffer[-1] if self._quarantine_buffer else None
        last_price = last_cand.mid_price if last_cand else 0.0
        end_seq = last_cand.quote.provider_sequence if last_cand else None
        symbol = last_cand.quote.normalized_symbol if last_cand else "XAUUSD"
        mean_p = round(statistics.mean(self._price_history) if self._price_history else 0.0, 2)
        stdev_p = round(statistics.stdev(self._price_history) if len(self._price_history) >= 2 else 0.0, 3)

        record = QuarantineResolutionRecord(
            resolution_id=f"qres_{uuid.uuid4().hex[:12]}",
            symbol=symbol,
            resolution_type=QuarantineResolutionType.UNRESOLVED_AT_SHUTDOWN,
            resolved_at=now,
            quarantine_start_time=self._quarantine_start_time,
            quarantine_end_time=now,
            start_sequence=self._quarantine_start_seq,
            end_sequence=end_seq,
            candidate_count=self._quarantine_run_count,
            duration_seconds=round(duration, 3),
            prior_baseline_mean=mean_p,
            prior_baseline_stdev=stdev_p,
            new_baseline_mean=None,
            new_baseline_stdev=None,
            resolution_price=round(last_price, 2),
            confidence=RegimeConfidence.SINGLE_PROVIDER_COHERENT,
            details=f"Quarantine run of {self._quarantine_run_count} ticks ({duration:.2f}s) unresolved at session shutdown",
        )
        self.quarantine_resolutions.append(record)
        self._quarantine_buffer.clear()
        self._bucket_buffer.clear()
        self._current_bucket = None
        self._quarantine_start_time = None
        self._quarantine_start_seq = None
        self._quarantine_run_count = 0
        return record

    def _evaluate_coherent_window(
        self,
        current_quote: ForwardQuote,
        baseline_mean: float,
    ) -> Tuple[bool, float, float, float, int, datetime, Optional[int]]:
        """
        Evaluates candidate observations backward from the current quote.
        Establishes whether a coherent candidate cluster has persisted for
        at least min_regime_duration_seconds, with count >= min_regime_samples,
        dispersion <= max_candidate_cluster_stdev, and identical directional sign.

        Returns:
            (is_confirmed, cand_mean, cand_stdev, coherent_duration, coherent_count, coherent_start_time, coherent_start_seq)
        """
        all_buckets: List[CandidateBucket] = []
        if self._current_bucket is not None and self._current_bucket.count > 0:
            all_buckets.append(self._current_bucket)
        all_buckets.extend(reversed(self._bucket_buffer))

        acc_count = 0
        acc_sum = 0.0
        acc_sum_sq = 0.0
        target_direction = 1 if (current_quote.mid_price >= baseline_mean) else -1
        coherent_start_time = current_quote.provider_timestamp
        coherent_start_seq = current_quote.provider_sequence

        for b in all_buckets:
            # 1. Directional consistency check: bucket must share the same direction
            if b.direction != target_direction:
                break

            # 2. Internal bucket dispersion check (if bucket had >= 2 quotes)
            if b.count >= 2:
                b_var = max(0.0, (b.sum_sq_price - (b.sum_price ** 2) / b.count) / (b.count - 1))
                if b_var > (self.max_candidate_cluster_stdev ** 2):
                    break

            # 3. Test combined variance including this bucket
            new_count = acc_count + b.count
            new_sum = acc_sum + b.sum_price
            new_sum_sq = acc_sum_sq + b.sum_sq_price

            if new_count >= 2:
                combined_var = max(0.0, (new_sum_sq - (new_sum ** 2) / new_count) / (new_count - 1))
                if combined_var > (self.max_candidate_cluster_stdev ** 2):
                    break

            acc_count = new_count
            acc_sum = new_sum
            acc_sum_sq = new_sum_sq
            coherent_start_time = b.start_time
            if b.start_seq is not None:
                coherent_start_seq = b.start_seq

            coherent_duration = (current_quote.provider_timestamp - coherent_start_time).total_seconds()
            if coherent_duration >= self.min_regime_duration_seconds and acc_count >= self.min_regime_samples:
                cand_mean = acc_sum / acc_count
                cand_var = max(0.0, (acc_sum_sq - (acc_sum ** 2) / acc_count) / (acc_count - 1)) if acc_count >= 2 else 0.0
                cand_stdev = math.sqrt(cand_var)
                return True, cand_mean, cand_stdev, coherent_duration, acc_count, coherent_start_time, coherent_start_seq

        cand_mean = (acc_sum / acc_count) if acc_count > 0 else 0.0
        cand_var = max(0.0, (acc_sum_sq - (acc_sum ** 2) / acc_count) / (acc_count - 1)) if acc_count >= 2 else 0.0
        cand_stdev = math.sqrt(cand_var)
        coherent_duration = (current_quote.provider_timestamp - coherent_start_time).total_seconds()
        return False, cand_mean, cand_stdev, coherent_duration, acc_count, coherent_start_time, coherent_start_seq

    def _evaluate_spread_surge(self, quote: ForwardQuote, anomalies: List[AnomalyRecord], now: datetime) -> None:
        """Helper to evaluate Phase 5 spread surge without duplicate code."""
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
            logger.warning(f"Spread surge evaluation encountered error: {e}")

    def validate_quote(self, quote: ForwardQuote) -> ValidationResult:
        rejections: List[str] = []
        anomalies: List[AnomalyRecord] = []
        now = datetime.now(timezone.utc)

        # ----------------------------------------------------------------------
        # STAGE 1: STRUCTURAL QUOTE VALIDITY
        # Physical, numerical, timestamp, and protocol format invariants.
        # Any failure here is STRUCTURALLY_INVALID and never enters quarantine.
        # ----------------------------------------------------------------------

        # 1. Finite Positive Bid and Ask
        if not math.isfinite(quote.bid) or quote.bid <= 0.0:
            rejections.append(f"Invalid non-positive or non-finite Bid: {quote.bid}")
        if not math.isfinite(quote.ask) or quote.ask <= 0.0:
            rejections.append(f"Invalid non-positive or non-finite Ask: {quote.ask}")

        # 2. Crossed Quote Check: Bid > Ask (Never silently repair. Reject immediately.)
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

            # 3. Zero-Spread Microstructure Anomaly (flagged, non-fatal unless bid > ask)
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
        if quote.provider_timestamp is None:
            rejections.append("Missing provider timestamp")
        elif quote.provider_timestamp.tzinfo is None:
            rejections.append("Provider timestamp must be timezone-aware UTC")

        if quote.receipt_timestamp is None:
            rejections.append("Missing receipt timestamp")
        elif quote.receipt_timestamp.tzinfo is None:
            rejections.append("Receipt timestamp must be timezone-aware UTC")

        # 5b. Sequence and Monotonicity Checks (when enforced)
        if self.enforce_monotonic_timestamp and quote.provider_timestamp is not None and quote.provider_timestamp.tzinfo is not None:
            if self._last_valid_provider_timestamp is not None and quote.provider_timestamp < self._last_valid_provider_timestamp:
                rejections.append(
                    f"Out-of-order provider timestamp: {quote.provider_timestamp.isoformat()} strictly precedes previous valid {self._last_valid_provider_timestamp.isoformat()}"
                )
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.OUT_OF_ORDER,
                        symbol=quote.normalized_symbol,
                        detected_at=now,
                        quote_provider_time=quote.provider_timestamp,
                        bid=quote.bid,
                        ask=quote.ask,
                        spread=quote.spread,
                        details="Quote provider timestamp arrived out of chronological order",
                        action_taken="REJECTED",
                    )
                )

        if self.enforce_monotonic_sequence and quote.provider_sequence is not None and self._last_provider_sequence is not None:
            if quote.provider_sequence <= self._last_provider_sequence:
                rejections.append(
                    f"Duplicate or non-increasing provider sequence: {quote.provider_sequence} <= last processed {self._last_provider_sequence}"
                )
                anomalies.append(
                    AnomalyRecord(
                        anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                        anomaly_type=MicrostructureAnomalyType.SEQUENCE_GAP,
                        symbol=quote.normalized_symbol,
                        detected_at=now,
                        quote_provider_time=quote.provider_timestamp,
                        bid=quote.bid,
                        ask=quote.ask,
                        spread=quote.spread,
                        details="Duplicate or regressional sequence number received",
                        action_taken="REJECTED",
                    )
                )

        # 6. Provider/Receipt Clock Skew Check
        if quote.provider_timestamp is not None and quote.receipt_timestamp is not None:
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

        # If any structural check failed, return STRUCTURALLY_INVALID immediately.
        if rejections:
            return ValidationResult(
                is_valid=False,
                rejection_reasons=rejections,
                anomalies=anomalies,
                status=QuoteValidationStatus.STRUCTURALLY_INVALID,
                is_quarantined=False,
                regime_shift_detected=False,
            )

        # ----------------------------------------------------------------------
        # STAGE 2: STATISTICAL ANOMALY DETECTION & BOUNDED REGIME RECOVERY
        # Evaluates statistical price deviations against trailing baseline.
        # Bounded candidate quarantine buffer prevents persistent lockout.
        # ----------------------------------------------------------------------
        mid = quote.mid_price
        expired_resolution: Optional[QuarantineResolutionRecord] = None
        if quote.provider_timestamp is not None:
            expired_resolution = self._prune_quarantine_buffer(quote.provider_timestamp)

        # If baseline is warming up, accept quotes to form initial baseline
        if len(self._price_history) < self.min_spike_samples:
            self._price_history.append(mid)
            self._last_valid_provider_timestamp = quote.provider_timestamp
            if quote.provider_sequence is not None:
                self._last_provider_sequence = quote.provider_sequence
            self._evaluate_spread_surge(quote, anomalies, now)
            return ValidationResult(
                is_valid=True,
                rejection_reasons=[],
                anomalies=anomalies,
                status=QuoteValidationStatus.VALID,
                is_quarantined=False,
                regime_shift_detected=False,
                quarantine_resolution=expired_resolution,
            )

        mean_price = statistics.mean(self._price_history)
        stdev_price = statistics.stdev(self._price_history)
        eff_stdev = max(stdev_price, self.min_stdev_floor)
        price_diff = abs(mid - mean_price)
        z_score = price_diff / eff_stdev

        is_spike = (z_score > self.spike_sigma_threshold) and (price_diff >= self.min_abs_price_deviation)

        # CASE 2A: Quote conforms to trailing baseline (NOT a statistical anomaly)
        if not is_spike:
            # If candidate observations were in quarantine, a normal quote signifies
            # that the candidate excursion has reverted. Record resolution and clear buffer.
            resolution_record: Optional[QuarantineResolutionRecord] = expired_resolution
            if self._quarantine_start_time is not None and (self._quarantine_buffer or self._quarantine_run_count > 0):
                duration = (quote.provider_timestamp - self._quarantine_start_time).total_seconds()
                resolution_record = QuarantineResolutionRecord(
                    resolution_id=f"qres_{uuid.uuid4().hex[:12]}",
                    symbol=quote.normalized_symbol,
                    resolution_type=QuarantineResolutionType.REVERTED_EXCURSION,
                    resolved_at=now,
                    quarantine_start_time=self._quarantine_start_time,
                    quarantine_end_time=quote.provider_timestamp,
                    start_sequence=self._quarantine_start_seq,
                    end_sequence=quote.provider_sequence,
                    candidate_count=self._quarantine_run_count,
                    duration_seconds=duration,
                    prior_baseline_mean=round(mean_price, 2),
                    prior_baseline_stdev=round(stdev_price, 3),
                    new_baseline_mean=None,
                    new_baseline_stdev=None,
                    resolution_price=mid,
                    confidence=RegimeConfidence.SINGLE_PROVIDER_COHERENT,
                    details=f"Excursion of {self._quarantine_run_count} ticks reverted to baseline at price {mid:.2f}",
                )
                self.quarantine_resolutions.append(resolution_record)

            self._quarantine_buffer.clear()
            self._bucket_buffer.clear()
            self._current_bucket = None
            self._quarantine_start_time = None
            self._quarantine_start_seq = None
            self._quarantine_run_count = 0

            self._price_history.append(mid)
            self._last_valid_provider_timestamp = quote.provider_timestamp
            if quote.provider_sequence is not None:
                self._last_provider_sequence = quote.provider_sequence
            self._evaluate_spread_surge(quote, anomalies, now)

            return ValidationResult(
                is_valid=True,
                rejection_reasons=[],
                anomalies=anomalies,
                status=QuoteValidationStatus.VALID,
                is_quarantined=False,
                regime_shift_detected=False,
                quarantine_resolution=resolution_record,
            )

        # CASE 2B: Statistically anomalous price move (> 5σ and >= absolute floor)
        # Track excursion start timestamp and cumulative count across FIFO evictions
        if self._quarantine_start_time is None:
            self._quarantine_start_time = quote.provider_timestamp
            self._quarantine_start_seq = quote.provider_sequence
            self._quarantine_run_count = 0

        self._quarantine_run_count += 1

        # Enforce strictly bounded FIFO capacity on memory buffer
        if len(self._quarantine_buffer) >= self.max_quarantine_capacity:
            self._quarantine_buffer.pop(0)
            self._total_evicted_count += 1

        cand = CandidateObservation(
            quote=quote,
            mid_price=mid,
            timestamp=quote.provider_timestamp,
            z_score=z_score,
            deviation=mid - mean_price,
        )
        self._quarantine_buffer.append(cand)

        # Update bounded time-bucketed summary for high-frequency coherent regime tracking
        cand_dir = 1 if (mid >= mean_price) else -1
        if self._current_bucket is None:
            self._current_bucket = CandidateBucket(
                start_time=quote.provider_timestamp,
                end_time=quote.provider_timestamp,
                start_seq=quote.provider_sequence,
                end_seq=quote.provider_sequence,
                count=1,
                sum_price=mid,
                sum_sq_price=mid * mid,
                min_price=mid,
                max_price=mid,
                direction=cand_dir,
            )
        else:
            elapsed_bucket = (quote.provider_timestamp - self._current_bucket.start_time).total_seconds()
            if elapsed_bucket < self._bucket_duration_seconds:
                self._current_bucket.count += 1
                self._current_bucket.sum_price += mid
                self._current_bucket.sum_sq_price += mid * mid
                self._current_bucket.min_price = min(self._current_bucket.min_price, mid)
                self._current_bucket.max_price = max(self._current_bucket.max_price, mid)
                self._current_bucket.end_time = quote.provider_timestamp
                if quote.provider_sequence is not None:
                    self._current_bucket.end_seq = quote.provider_sequence
                if cand_dir != self._current_bucket.direction:
                    self._current_bucket.direction = 0
            else:
                self._bucket_buffer.append(self._current_bucket)
                self._current_bucket = CandidateBucket(
                    start_time=quote.provider_timestamp,
                    end_time=quote.provider_timestamp,
                    start_seq=quote.provider_sequence,
                    end_seq=quote.provider_sequence,
                    count=1,
                    sum_price=mid,
                    sum_sq_price=mid * mid,
                    min_price=mid,
                    max_price=mid,
                    direction=cand_dir,
                )

        # Evaluate candidate observations backward for sustained coherent cluster confirmation
        (
            confirmed_regime_shift,
            cand_mean,
            cand_stdev,
            coherent_duration,
            coherent_count,
            coherent_start_time,
            coherent_start_seq,
        ) = self._evaluate_coherent_window(quote, mean_price)

        if confirmed_regime_shift:
            # REGIME SHIFT CONFIRMED:
            # Causally re-baseline to the validated new market price level
            total_duration = (quote.provider_timestamp - self._quarantine_start_time).total_seconds()
            regime_record = RegimeShiftRecord(
                event_id=f"regime_{uuid.uuid4().hex[:12]}",
                symbol=quote.normalized_symbol,
                detected_at=now,
                previous_mean=round(mean_price, 2),
                previous_stdev=round(stdev_price, 3),
                new_mean=round(cand_mean, 2),
                new_stdev=round(cand_stdev, 3),
                candidate_count=self._quarantine_run_count,
                quarantine_start_seq=self._quarantine_start_seq,
                quarantine_end_seq=quote.provider_sequence,
                quarantine_duration_seconds=round(coherent_duration, 3),
                price_delta=round(cand_mean - mean_price, 2),
                z_score_at_shift=round(z_score, 2),
                confidence=RegimeConfidence.SINGLE_PROVIDER_COHERENT,
            )
            self.regime_shift_history.append(regime_record)

            resolution_record = QuarantineResolutionRecord(
                resolution_id=f"qres_{uuid.uuid4().hex[:12]}",
                symbol=quote.normalized_symbol,
                resolution_type=QuarantineResolutionType.CONFIRMED_REGIME_SHIFT,
                resolved_at=now,
                quarantine_start_time=self._quarantine_start_time,
                quarantine_end_time=quote.provider_timestamp,
                start_sequence=self._quarantine_start_seq,
                end_sequence=quote.provider_sequence,
                candidate_count=self._quarantine_run_count,
                duration_seconds=round(total_duration, 3),
                prior_baseline_mean=round(mean_price, 2),
                prior_baseline_stdev=round(stdev_price, 3),
                new_baseline_mean=round(cand_mean, 2),
                new_baseline_stdev=round(cand_stdev, 3),
                resolution_price=round(cand_mean, 2),
                confidence=RegimeConfidence.SINGLE_PROVIDER_COHERENT,
                details=(
                    f"Regime shift confirmed: coherent for {coherent_duration:.2f}s ({coherent_count} ticks) "
                    f"out of {self._quarantine_run_count} run ticks to new mean {cand_mean:.2f}"
                ),
            )
            self.quarantine_resolutions.append(resolution_record)

            # Seed trailing baseline strictly with coherent candidate cluster observations
            coherent_prices = [
                c.mid_price for c in self._quarantine_buffer
                if coherent_start_time is None or c.timestamp >= coherent_start_time
            ]
            if not coherent_prices:
                coherent_prices = [c.mid_price for c in self._quarantine_buffer]

            self._price_history.clear()
            self._price_history.extend(coherent_prices)

            self._quarantine_buffer.clear()
            self._bucket_buffer.clear()
            self._current_bucket = None
            self._quarantine_start_time = None
            self._quarantine_start_seq = None
            self._quarantine_run_count = 0

            self._last_valid_provider_timestamp = quote.provider_timestamp
            if quote.provider_sequence is not None:
                self._last_provider_sequence = quote.provider_sequence

            anomalies.append(
                AnomalyRecord(
                    anomaly_id=f"anom_{uuid.uuid4().hex[:12]}",
                    anomaly_type=MicrostructureAnomalyType.REGIME_SHIFT_CONFIRMED,
                    symbol=quote.normalized_symbol,
                    detected_at=now,
                    quote_provider_time=quote.provider_timestamp,
                    bid=quote.bid,
                    ask=quote.ask,
                    spread=quote.spread,
                    baseline_value=round(mean_price, 2),
                    threshold_value=round(cand_mean, 2),
                    details=(
                        f"Regime shift confirmed: mean {mean_price:.2f} -> {cand_mean:.2f} "
                        f"(delta {cand_mean - mean_price:+.2f}, coherent {coherent_duration:.2f}s, "
                        f"{self._quarantine_run_count} run ticks, confidence=SINGLE_PROVIDER_COHERENT)"
                    ),
                    action_taken="ACCEPTED_REGIME_SHIFT",
                )
            )
            self._evaluate_spread_surge(quote, anomalies, now)

            return ValidationResult(
                is_valid=True,
                rejection_reasons=[],
                anomalies=anomalies,
                status=QuoteValidationStatus.VALID,
                is_quarantined=False,
                regime_shift_detected=True,
                regime_record=regime_record,
                quarantine_resolution=resolution_record,
            )

        # Sub-case: Anomaly not yet confirmed as regime shift; hold in quarantine
        quarantine_reason = (
            f"Extreme price spike: mid {mid:.2f} deviates {z_score:.2f}σ from trailing mean {mean_price:.2f} "
            f"(held in quarantine buffer, coherent_ticks={coherent_count}/{self.min_regime_samples}, coherent_dur={coherent_duration:.2f}s/{self.min_regime_duration_seconds:.1f}s)"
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
                details=f"Price z-score {z_score:.2f} exceeded {self.spike_sigma_threshold}σ (quarantined)",
                action_taken="QUARANTINED",
            )
        )

        return ValidationResult(
            is_valid=False,
            rejection_reasons=[quarantine_reason],
            anomalies=anomalies,
            status=QuoteValidationStatus.QUARANTINED,
            is_quarantined=True,
            regime_shift_detected=False,
        )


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
