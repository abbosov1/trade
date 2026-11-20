"""
Phase 9: Forward Market Data Ingestion Models & Microstructure Taxonomy.
Defines immutable data provenance, feed health states, normalized forward quotes,
causal forward bars, feed health snapshots, and microstructure anomaly records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import math
from typing import Any, Dict, Optional


class DataProvenance(str, Enum):
    """
    Authoritative taxonomy for market data provenance.
    LIVE_SOURCE: Genuine, authenticated forward incoming market feed.
    LOCAL_SIMULATION: Deterministic or generated simulation quotes/candles.
    HISTORICAL: Stored historical database candles.
    DISPLAY_ONLY: Synthesized UI demonstration data with zero execution eligibility.
    """
    LIVE_SOURCE = "LIVE_SOURCE"
    LOCAL_SIMULATION = "LOCAL_SIMULATION"
    HISTORICAL = "HISTORICAL"
    DISPLAY_ONLY = "DISPLAY_ONLY"


class FeedHealthState(str, Enum):
    """Feed health status state machine values."""
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    DISCONNECTED = "DISCONNECTED"
    UNAVAILABLE = "UNAVAILABLE"
    INVALID = "INVALID"


class MicrostructureAnomalyType(str, Enum):
    """Classifies anomalous microstructure quotes and feed conditions."""
    CROSSED_QUOTE = "CROSSED_QUOTE"
    ZERO_SPREAD = "ZERO_SPREAD"
    SPREAD_SURGE = "SPREAD_SURGE"
    SPREAD_ARITHMETIC_MISMATCH = "SPREAD_ARITHMETIC_MISMATCH"
    OHLC_INVARIANT_VIOLATION = "OHLC_INVARIANT_VIOLATION"
    PRICE_SPIKE = "PRICE_SPIKE"
    STALE_QUOTE = "STALE_QUOTE"
    CLOCK_SKEW = "CLOCK_SKEW"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    SEQUENCE_GAP = "SEQUENCE_GAP"
    INVALID_DATA = "INVALID_DATA"
    REGIME_SHIFT_CANDIDATE = "REGIME_SHIFT_CANDIDATE"
    REGIME_SHIFT_CONFIRMED = "REGIME_SHIFT_CONFIRMED"


class QuoteValidationStatus(str, Enum):
    """
    Authoritative point-in-time quote validation state taxonomy.
    Distinguishes structural validity from statistical anomalies and quarantined regimes.
    """
    VALID = "VALID"                              # Structurally sound, statistically normal or confirmed post-recovery
    QUARANTINED = "QUARANTINED"                  # Structurally sound, but statistical price move > 5σ held in candidate buffer
    STATISTICAL_ANOMALY = "STATISTICAL_ANOMALY"  # Structurally sound, but isolated price spike / quick reversion
    STRUCTURALLY_INVALID = "STRUCTURALLY_INVALID"# Non-positive, crossed bid/ask, bad spread, invalid timestamp, stale, etc.


class RegimeConfidence(str, Enum):
    """Authoritative taxonomy for regime shift cross-venue confidence."""
    SINGLE_PROVIDER_COHERENT = "SINGLE_PROVIDER_COHERENT"  # Coherent within single broker feed; no cross-venue confirmation
    CROSS_VALIDATED = "CROSS_VALIDATED"                    # Independently confirmed across multiple venues
    SUSPICIOUS_UNCONFIRMED = "SUSPICIOUS_UNCONFIRMED"      # Discrepant or unconfirmed feed behavior


class QuarantineResolutionType(str, Enum):
    """Outcome taxonomy for quarantined candidate observation runs."""
    CONFIRMED_REGIME_SHIFT = "CONFIRMED_REGIME_SHIFT"  # Promoted to new baseline after satisfying all recovery criteria
    REVERTED_EXCURSION = "REVERTED_EXCURSION"          # Price returned to existing baseline; candidate buffer cleared
    EXPIRED = "EXPIRED"                                # Candidates exceeded max_quarantine_age_seconds without confirmation
    CAPACITY_EVICTED = "CAPACITY_EVICTED"              # Candidate dropped from FIFO buffer to enforce memory capacity
    UNRESOLVED_AT_SHUTDOWN = "UNRESOLVED_AT_SHUTDOWN"  # Excursion was still in quarantine when collection session stopped


@dataclass(frozen=True)
class QuarantineResolutionRecord:
    """Audit record capturing the terminal resolution of a quarantine candidate run."""
    resolution_id: str
    symbol: str
    resolution_type: QuarantineResolutionType
    resolved_at: datetime
    quarantine_start_time: datetime
    quarantine_end_time: datetime
    start_sequence: Optional[int]
    end_sequence: Optional[int]
    candidate_count: int
    duration_seconds: float
    prior_baseline_mean: float
    resolution_price: float
    prior_baseline_stdev: Optional[float] = None
    new_baseline_mean: Optional[float] = None
    new_baseline_stdev: Optional[float] = None
    confidence: RegimeConfidence = RegimeConfidence.SINGLE_PROVIDER_COHERENT
    details: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "resolution_id": self.resolution_id,
            "symbol": self.symbol,
            "resolution_type": self.resolution_type.value,
            "resolved_at": self.resolved_at.isoformat(),
            "quarantine_start_time": self.quarantine_start_time.isoformat(),
            "quarantine_end_time": self.quarantine_end_time.isoformat(),
            "start_sequence": self.start_sequence,
            "end_sequence": self.end_sequence,
            "candidate_count": self.candidate_count,
            "duration_seconds": round(self.duration_seconds, 3),
            "prior_baseline_mean": round(self.prior_baseline_mean, 2),
            "prior_baseline_stdev": round(self.prior_baseline_stdev, 3) if self.prior_baseline_stdev is not None else None,
            "new_baseline_mean": round(self.new_baseline_mean, 2) if self.new_baseline_mean is not None else None,
            "new_baseline_stdev": round(self.new_baseline_stdev, 3) if self.new_baseline_stdev is not None else None,
            "resolution_price": round(self.resolution_price, 2),
            "confidence": self.confidence.value,
            "details": self.details,
        }


@dataclass(frozen=True)
class RegimeShiftRecord:
    """Audit record of a causally confirmed market price regime shift."""
    event_id: str
    symbol: str
    detected_at: datetime
    previous_mean: float
    previous_stdev: float
    new_mean: float
    new_stdev: float
    candidate_count: int
    quarantine_start_seq: Optional[int]
    quarantine_end_seq: Optional[int]
    quarantine_duration_seconds: float
    price_delta: float
    z_score_at_shift: float
    confidence: RegimeConfidence = RegimeConfidence.SINGLE_PROVIDER_COHERENT

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "symbol": self.symbol,
            "detected_at": self.detected_at.isoformat(),
            "previous_mean": self.previous_mean,
            "previous_stdev": self.previous_stdev,
            "new_mean": self.new_mean,
            "new_stdev": self.new_stdev,
            "candidate_count": self.candidate_count,
            "quarantine_start_seq": self.quarantine_start_seq,
            "quarantine_end_seq": self.quarantine_end_seq,
            "quarantine_duration_seconds": self.quarantine_duration_seconds,
            "price_delta": self.price_delta,
            "z_score_at_shift": self.z_score_at_shift,
            "confidence": self.confidence.value,
        }


@dataclass(frozen=True)
class ForwardQuote:
    """
    Normalized, point-in-time point quote observation for forward market ingestion.
    Preserves separate Bid and Ask quotes, dual provider and receipt timestamps,
    monotonic provider sequence, feed session identity, and provenance.
    """
    instrument: str
    provider_symbol: str
    normalized_symbol: str
    bid: float
    ask: float
    provider_timestamp: datetime
    receipt_timestamp: datetime
    provider_sequence: Optional[int] = None
    source_id: str = "unknown_source"
    source_type: str = "MT5_BRIDGE"
    feed_session_id: str = "session_0"
    provenance: DataProvenance = DataProvenance.LOCAL_SIMULATION
    execution_eligible: bool = True
    data_quality_status: str = "VALID"
    stated_spread: Optional[float] = None
    audit_metadata: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        if self.provider_timestamp.tzinfo is None:
            raise ValueError("provider_timestamp must be timezone-aware (UTC)")
        if self.receipt_timestamp.tzinfo is None:
            raise ValueError("receipt_timestamp must be timezone-aware (UTC)")

    @property
    def spread(self) -> float:
        """Point-in-time executable spread."""
        return round(self.ask - self.bid, 5)

    @property
    def mid_price(self) -> float:
        """Midpoint of bid and ask."""
        return round((self.bid + self.ask) / 2.0, 5)

    def fingerprint(self) -> str:
        """Deterministic cryptographic content fingerprint for idempotent deduplication."""
        payload = f"{self.normalized_symbol}:{self.provider_timestamp.isoformat()}:{self.bid:.5f}:{self.ask:.5f}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "instrument": self.instrument,
            "provider_symbol": self.provider_symbol,
            "normalized_symbol": self.normalized_symbol,
            "bid": self.bid,
            "ask": self.ask,
            "spread": self.spread,
            "mid_price": self.mid_price,
            "provider_timestamp": self.provider_timestamp.isoformat(),
            "receipt_timestamp": self.receipt_timestamp.isoformat(),
            "provider_sequence": self.provider_sequence,
            "source_id": self.source_id,
            "source_type": self.source_type,
            "feed_session_id": self.feed_session_id,
            "provenance": self.provenance.value,
            "execution_eligible": self.execution_eligible,
            "data_quality_status": self.data_quality_status,
            "audit_metadata": self.audit_metadata or {},
        }


class BarQualityClassification(str, Enum):
    """
    Authoritative quality taxonomy for causal streaming forward bars.
    - COMPLETE: Full collection window with zero significant internal gaps or disconnects.
    - INITIAL_PARTIAL: Collection began mid-interval.
    - TRAILING_PARTIAL: Collection terminated mid-interval at collector shutdown.
    - INTERNAL_GAP: Feed experienced internal quote arrival silence exceeding documented threshold.
    - DISCONNECTED: Overlapped confirmed transport/WebSocket disconnect or reconnect event.
    - INSUFFICIENT_COVERAGE: Completeness ratio below research confidence threshold or coverage uncertain.
    """
    COMPLETE = "COMPLETE"
    INITIAL_PARTIAL = "INITIAL_PARTIAL"
    TRAILING_PARTIAL = "TRAILING_PARTIAL"
    INTERNAL_GAP = "INTERNAL_GAP"
    DISCONNECTED = "DISCONNECTED"
    INSUFFICIENT_COVERAGE = "INSUFFICIENT_COVERAGE"


@dataclass
class ForwardBar:
    """
    Causal forward streaming bar (M1 or M5).
    Strict interval semantics: [interval_start, interval_end).
    Preserves separate Bid and Ask OHLC, volume accumulation, and finalization watermark.

    Metadata semantics:
    - is_finalized: True indicates the bar has been emitted and closed by the collector/resampler.
    - is_partial: True indicates the collector/feed did not cover the entire intended market interval.
    - expected_duration_seconds: Nominal interval duration in seconds (60.0 for M1, 300.0 for M5).
    - observed_duration_seconds: Duration of the interval covered by active collection.
    - completeness_ratio: observed_duration_seconds / expected_duration_seconds, strictly in [0.0, 1.0].
    - quality_classification: Enum classifying bar completeness and feed continuity.
    - is_research_eligible: Conservative boolean flag indicating suitability for downstream quantitative research.
    - gap_count: Count of confirmed disconnects or internal gaps affecting this interval.
    - uncovered_gap_seconds: Cumulative non-overlapping uncovered duration inside this interval in seconds.
    """
    symbol: str
    timeframe: str
    interval_start: datetime
    interval_end: datetime
    first_observation_timestamp: datetime
    last_observation_timestamp: datetime
    bid_open: float
    bid_high: float
    bid_low: float
    bid_close: float
    ask_open: float
    ask_high: float
    ask_low: float
    ask_close: float
    open: float
    high: float
    low: float
    close: float
    tick_count: int
    tick_volume: float = 0.0
    provenance: DataProvenance = DataProvenance.LOCAL_SIMULATION
    feed_session_id: str = "session_0"
    is_finalized: bool = False
    finalized_at: Optional[datetime] = None
    is_partial: bool = False
    expected_duration_seconds: float = 60.0
    observed_duration_seconds: float = 60.0
    completeness_ratio: float = 1.0
    quality_classification: BarQualityClassification = BarQualityClassification.COMPLETE
    is_research_eligible: bool = True
    gap_count: int = 0
    uncovered_gap_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.expected_duration_seconds <= 0.0 or not math.isfinite(self.expected_duration_seconds):
            if self.interval_end and self.interval_start:
                self.expected_duration_seconds = max(1.0, (self.interval_end - self.interval_start).total_seconds())
            else:
                self.expected_duration_seconds = 60.0 if self.timeframe == "M1" else 300.0

        if math.isnan(self.completeness_ratio) or self.completeness_ratio < -1e-6 or self.completeness_ratio > 1.0 + 1e-6:
            raise ValueError(f"completeness_ratio must be in [0.0, 1.0], got {self.completeness_ratio}")

        self.completeness_ratio = round(max(0.0, min(1.0, float(self.completeness_ratio))), 6)
        self.observed_duration_seconds = round(max(0.0, min(self.expected_duration_seconds, float(self.observed_duration_seconds))), 6)

        if isinstance(self.quality_classification, str):
            try:
                self.quality_classification = BarQualityClassification(self.quality_classification)
            except ValueError:
                self.quality_classification = BarQualityClassification.COMPLETE

        self.gap_count = max(0, int(self.gap_count))
        self.uncovered_gap_seconds = round(max(0.0, min(self.expected_duration_seconds, float(self.uncovered_gap_seconds))), 6)

        # Conservative research eligibility invariant:
        # Initial/trailing partial bars, disconnected bars, internal gaps, low coverage bars,
        # or synthetic/demo provenance MUST NEVER silently become research eligible.
        if (
            self.quality_classification != BarQualityClassification.COMPLETE
            or self.is_partial
            or self.completeness_ratio < 0.95
            or self.gap_count > 0
            or self.uncovered_gap_seconds > 0.0
            or self.provenance in (DataProvenance.LOCAL_SIMULATION, DataProvenance.DISPLAY_ONLY)
        ):
            self.is_research_eligible = False

    def update_quote(self, quote: ForwardQuote) -> None:
        """Incorporate a new causal point quote observation into this bar."""
        if self.is_finalized:
            raise ValueError(f"Cannot update finalized bar {self.timeframe} [{self.interval_start} - {self.interval_end})")

        self.tick_count += 1
        self.last_observation_timestamp = quote.provider_timestamp

        # Update Bid OHLC
        if quote.bid > self.bid_high:
            self.bid_high = quote.bid
        if quote.bid < self.bid_low:
            self.bid_low = quote.bid
        self.bid_close = quote.bid

        # Update Ask OHLC
        if quote.ask > self.ask_high:
            self.ask_high = quote.ask
        if quote.ask < self.ask_low:
            self.ask_low = quote.ask
        self.ask_close = quote.ask

        # Update Mid OHLC
        mid = quote.mid_price
        if mid > self.high:
            self.high = mid
        if mid < self.low:
            self.low = mid
        self.close = mid

    def finalize(
        self,
        finalized_at: Optional[datetime] = None,
        is_partial: Optional[bool] = None,
        observed_duration_seconds: Optional[float] = None,
        completeness_ratio: Optional[float] = None,
        quality_classification: Optional[BarQualityClassification] = None,
        is_research_eligible: Optional[bool] = None,
        gap_count: Optional[int] = None,
        uncovered_gap_seconds: Optional[float] = None,
    ) -> None:
        """Mark bar as finalized and immutable, with optional completeness and quality updates."""
        self.is_finalized = True
        self.finalized_at = finalized_at or datetime.now(timezone.utc)
        if is_partial is not None:
            self.is_partial = is_partial
        if observed_duration_seconds is not None:
            self.observed_duration_seconds = round(max(0.0, min(self.expected_duration_seconds, float(observed_duration_seconds))), 6)
        if completeness_ratio is not None:
            if math.isnan(completeness_ratio) or completeness_ratio < -1e-6 or completeness_ratio > 1.0 + 1e-6:
                raise ValueError(f"completeness_ratio must be in [0.0, 1.0], got {completeness_ratio}")
            self.completeness_ratio = round(max(0.0, min(1.0, float(completeness_ratio))), 6)
        if quality_classification is not None:
            if isinstance(quality_classification, str):
                try:
                    quality_classification = BarQualityClassification(quality_classification)
                except ValueError:
                    quality_classification = BarQualityClassification.COMPLETE
            self.quality_classification = quality_classification
        if gap_count is not None:
            self.gap_count = max(0, int(gap_count))
        if uncovered_gap_seconds is not None:
            self.uncovered_gap_seconds = round(max(0.0, min(self.expected_duration_seconds, float(uncovered_gap_seconds))), 6)

        if is_research_eligible is not None:
            self.is_research_eligible = is_research_eligible

        # Enforce conservative research eligibility invariant on finalization
        if (
            self.quality_classification != BarQualityClassification.COMPLETE
            or self.is_partial
            or self.completeness_ratio < 0.95
            or self.gap_count > 0
            or self.uncovered_gap_seconds > 0.0
            or self.provenance in (DataProvenance.LOCAL_SIMULATION, DataProvenance.DISPLAY_ONLY)
        ):
            self.is_research_eligible = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "interval_start": self.interval_start.isoformat(),
            "interval_end": self.interval_end.isoformat(),
            "first_observation_timestamp": self.first_observation_timestamp.isoformat(),
            "last_observation_timestamp": self.last_observation_timestamp.isoformat(),
            "bid_open": self.bid_open,
            "bid_high": self.bid_high,
            "bid_low": self.bid_low,
            "bid_close": self.bid_close,
            "ask_open": self.ask_open,
            "ask_high": self.ask_high,
            "ask_low": self.ask_low,
            "ask_close": self.ask_close,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "tick_count": self.tick_count,
            "tick_volume": self.tick_volume,
            "provenance": self.provenance.value if hasattr(self.provenance, "value") else str(self.provenance),
            "feed_session_id": self.feed_session_id,
            "is_finalized": self.is_finalized,
            "finalized_at": self.finalized_at.isoformat() if self.finalized_at else None,
            "is_partial": self.is_partial,
            "expected_duration_seconds": self.expected_duration_seconds,
            "observed_duration_seconds": self.observed_duration_seconds,
            "completeness_ratio": self.completeness_ratio,
            "quality_classification": self.quality_classification.value if hasattr(self.quality_classification, "value") else str(self.quality_classification),
            "is_research_eligible": self.is_research_eligible,
            "gap_count": self.gap_count,
            "uncovered_gap_seconds": self.uncovered_gap_seconds,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ForwardBar:
        """
        Construct ForwardBar from dictionary with strict coverage measurement validation
        and safe backwards compatibility for legacy records.

        Enforces:
        1. A complete coverage measurement tuple is required:
           ('is_partial', 'observed_duration_seconds', 'completeness_ratio').
           Partial or fragmented coverage keys are rejected as unmeasured.
        2. Expected duration is either validly provided or safely derived from valid interval bounds.
        3. Coverage measurements must be finite, non-negative, and internally consistent:
           - observed_duration <= expected_duration (within tolerance)
           - completeness_ratio ~= observed_duration / expected_duration (within tolerance)
           - is_partial agrees with completeness_ratio
           - partial coverage cannot retain COMPLETE classification
           - COMPLETE classification cannot coexist with gap/disconnect metadata.
        4. Research eligibility is derived conservatively; serialized True flags are never trusted alone.
        5. Unmeasured legacy records or invalid/inconsistent records safely fall back to:
           is_partial=True, completeness_ratio=0.0, observed_duration_seconds=0.0,
           quality_classification=INSUFFICIENT_COVERAGE, is_research_eligible=False.
        6. Historical OHLC, timestamps, tick count, and valid provenance are preserved.
        """
        # 1. Provenance validation (positive allowlist)
        prov_raw = data.get("provenance", DataProvenance.LOCAL_SIMULATION.value)
        try:
            provenance = DataProvenance(prov_raw)
        except ValueError:
            provenance = DataProvenance.LOCAL_SIMULATION

        # 2. Interval boundaries validation
        valid_interval = False
        nominal_dur = 60.0
        istart: Optional[datetime] = None
        iend: Optional[datetime] = None
        try:
            if "interval_start" in data and "interval_end" in data:
                istart = datetime.fromisoformat(data["interval_start"])
                iend = datetime.fromisoformat(data["interval_end"])
                if iend > istart:
                    nominal_dur = (iend - istart).total_seconds()
                    if nominal_dur > 0 and math.isfinite(nominal_dur):
                        valid_interval = True
        except Exception:
            valid_interval = False

        if not valid_interval:
            # Fallback timestamps if missing or invalid
            now_dt = datetime.now(timezone.utc)
            istart = istart or now_dt
            iend = iend or (istart + timedelta(seconds=nominal_dur))

        # 3. Check for the complete coverage measurement tuple
        COVERAGE_TOLERANCE = 1e-3  # 1 ms tolerance

        has_complete_coverage_tuple = (
            "is_partial" in data
            and "observed_duration_seconds" in data
            and "completeness_ratio" in data
        )

        is_valid_and_consistent = False
        is_part = True
        obs_dur = 0.0
        c_ratio = 0.0
        exp_dur = nominal_dur

        if has_complete_coverage_tuple:
            try:
                raw_is_part = data["is_partial"]
                raw_obs_dur = float(data["observed_duration_seconds"])
                raw_c_ratio = float(data["completeness_ratio"])

                # is_partial must be boolean
                if isinstance(raw_is_part, bool):
                    is_part_candidate = raw_is_part
                else:
                    is_part_candidate = None

                # Check expected duration
                if "expected_duration_seconds" in data:
                    raw_exp = float(data["expected_duration_seconds"])
                    if math.isfinite(raw_exp) and raw_exp > 0.0:
                        exp_dur_candidate = raw_exp
                    else:
                        exp_dur_candidate = None
                else:
                    exp_dur_candidate = nominal_dur if valid_interval else None

                if (
                    is_part_candidate is not None
                    and exp_dur_candidate is not None
                    and math.isfinite(raw_obs_dur)
                    and math.isfinite(raw_c_ratio)
                    and raw_obs_dur >= -COVERAGE_TOLERANCE
                    and raw_c_ratio >= -COVERAGE_TOLERANCE
                    and raw_c_ratio <= 1.0 + COVERAGE_TOLERANCE
                ):
                    # Clamp candidate values to valid numerical ranges
                    exp_dur_val = round(max(1.0, exp_dur_candidate), 6)
                    obs_dur_val = round(max(0.0, min(exp_dur_val, raw_obs_dur)), 6)
                    c_ratio_val = round(max(0.0, min(1.0, raw_c_ratio)), 6)

                    # Consistency check 1: observed duration cannot exceed expected duration
                    dur_ok = (raw_obs_dur <= exp_dur_val + COVERAGE_TOLERANCE)

                    # Consistency check 2: completeness ratio must agree with obs_dur / exp_dur
                    expected_ratio = obs_dur_val / exp_dur_val if exp_dur_val > 0 else 0.0
                    ratio_ok = (abs(c_ratio_val - expected_ratio) <= COVERAGE_TOLERANCE)

                    # Consistency check 3: is_partial must agree with measured coverage
                    # If coverage is strictly less than 1.0 (with margin), is_partial must be True
                    if c_ratio_val < (1.0 - 1e-4) and not is_part_candidate:
                        partial_ok = False
                    else:
                        partial_ok = True

                    if dur_ok and ratio_ok and partial_ok:
                        is_valid_and_consistent = True
                        is_part = is_part_candidate
                        obs_dur = obs_dur_val
                        c_ratio = c_ratio_val
                        exp_dur = exp_dur_val
            except Exception:
                is_valid_and_consistent = False

        if not is_valid_and_consistent:
            # Unmeasured legacy record, or missing/fragmented/inconsistent coverage metadata
            is_part = True
            obs_dur = 0.0
            c_ratio = 0.0
            exp_dur = nominal_dur if valid_interval else 60.0
            qc = BarQualityClassification.INSUFFICIENT_COVERAGE
            research_eligible = False
            gap_cnt = int(data.get("gap_count", 0))
            uncovered_gap_sec = float(data.get("uncovered_gap_seconds", 0.0))
        else:
            # Valid, consistent coverage measurements present
            gap_cnt = max(0, int(data.get("gap_count", 0)))
            uncovered_gap_sec = max(0.0, float(data.get("uncovered_gap_seconds", 0.0)))

            qc_raw = data.get("quality_classification")
            if qc_raw is not None:
                try:
                    qc = BarQualityClassification(qc_raw)
                except ValueError:
                    qc = BarQualityClassification.INSUFFICIENT_COVERAGE if is_part else BarQualityClassification.COMPLETE

                # Consistency check 4: Partial coverage cannot retain COMPLETE classification
                if is_part and qc == BarQualityClassification.COMPLETE:
                    qc = BarQualityClassification.INSUFFICIENT_COVERAGE

                # Consistency check 5: COMPLETE classification cannot coexist with gap/disconnect metadata
                if (gap_cnt > 0 or uncovered_gap_sec > 0.0) and qc == BarQualityClassification.COMPLETE:
                    qc = BarQualityClassification.INTERNAL_GAP
            else:
                # Legitimate Phase 10.1 record with valid complete coverage tuple but no quality classification
                if is_part or c_ratio < 0.95:
                    qc = BarQualityClassification.INITIAL_PARTIAL if is_part else BarQualityClassification.INSUFFICIENT_COVERAGE
                else:
                    qc = BarQualityClassification.COMPLETE

            # Conservative research eligibility: never trust serialized True flag alone
            is_eligible_flag = bool(data.get("is_research_eligible", True))
            research_eligible = (
                is_eligible_flag
                and not is_part
                and c_ratio >= 0.95
                and qc == BarQualityClassification.COMPLETE
                and gap_cnt == 0
                and uncovered_gap_sec == 0.0
                and provenance in (DataProvenance.LIVE_SOURCE, DataProvenance.HISTORICAL)
            )

        # Parse observation timestamps safely
        first_obs = (
            datetime.fromisoformat(data["first_observation_timestamp"])
            if "first_observation_timestamp" in data
            else istart
        )
        last_obs = (
            datetime.fromisoformat(data["last_observation_timestamp"])
            if "last_observation_timestamp" in data
            else iend
        )

        return cls(
            symbol=data["symbol"],
            timeframe=data["timeframe"],
            interval_start=istart,
            interval_end=iend,
            first_observation_timestamp=first_obs,
            last_observation_timestamp=last_obs,
            bid_open=float(data["bid_open"]),
            bid_high=float(data["bid_high"]),
            bid_low=float(data["bid_low"]),
            bid_close=float(data["bid_close"]),
            ask_open=float(data["ask_open"]),
            ask_high=float(data["ask_high"]),
            ask_low=float(data["ask_low"]),
            ask_close=float(data["ask_close"]),
            open=float(data["open"]),
            high=float(data["high"]),
            low=float(data["low"]),
            close=float(data["close"]),
            tick_count=int(data["tick_count"]),
            tick_volume=float(data.get("tick_volume", 0.0)),
            provenance=provenance,
            feed_session_id=data.get("feed_session_id", "session_0"),
            is_finalized=bool(data.get("is_finalized", False)),
            finalized_at=datetime.fromisoformat(data["finalized_at"]) if data.get("finalized_at") else None,
            is_partial=is_part,
            expected_duration_seconds=exp_dur,
            observed_duration_seconds=obs_dur,
            completeness_ratio=c_ratio,
            quality_classification=qc,
            is_research_eligible=research_eligible,
            gap_count=gap_cnt,
            uncovered_gap_seconds=uncovered_gap_sec,
        )


@dataclass(frozen=True)
class AnomalyRecord:
    """Audit record of a detected microstructure or feed health anomaly."""
    anomaly_id: str
    anomaly_type: MicrostructureAnomalyType
    symbol: str
    detected_at: datetime
    quote_provider_time: datetime
    bid: float
    ask: float
    spread: float
    baseline_value: Optional[float] = None
    threshold_value: Optional[float] = None
    details: str = ""
    action_taken: str = "REJECTED"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "anomaly_id": self.anomaly_id,
            "anomaly_type": self.anomaly_type.value,
            "symbol": self.symbol,
            "detected_at": self.detected_at.isoformat(),
            "quote_provider_time": self.quote_provider_time.isoformat(),
            "bid": self.bid,
            "ask": self.ask,
            "spread": self.spread,
            "baseline_value": self.baseline_value,
            "threshold_value": self.threshold_value,
            "details": self.details,
            "action_taken": self.action_taken,
        }


@dataclass
class FeedHealthSnapshot:
    """Snapshot of real-time feed connectivity, latency, and quality state."""
    state: FeedHealthState
    source_id: str
    feed_session_id: str
    is_connected: bool
    last_observation_timestamp: Optional[datetime] = None
    last_receipt_timestamp: Optional[datetime] = None
    data_age_seconds: float = 0.0
    receipt_latency_ms: float = 0.0
    clock_skew_ms: float = 0.0
    current_sequence: int = 0
    sequence_gaps: int = 0
    reconnect_count: int = 0
    invalid_quote_count: int = 0
    dropped_duplicates_count: int = 0
    out_of_order_count: int = 0
    spread_status: str = "NORMAL"
    surge_active: bool = False
    spike_anomaly_active: bool = False
    provenance: DataProvenance = DataProvenance.LOCAL_SIMULATION
    details: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state.value,
            "source_id": self.source_id,
            "feed_session_id": self.feed_session_id,
            "is_connected": self.is_connected,
            "last_observation_timestamp": self.last_observation_timestamp.isoformat() if self.last_observation_timestamp else None,
            "last_receipt_timestamp": self.last_receipt_timestamp.isoformat() if self.last_receipt_timestamp else None,
            "data_age_seconds": round(self.data_age_seconds, 3),
            "receipt_latency_ms": round(self.receipt_latency_ms, 2),
            "clock_skew_ms": round(self.clock_skew_ms, 2),
            "current_sequence": self.current_sequence,
            "sequence_gaps": self.sequence_gaps,
            "reconnect_count": self.reconnect_count,
            "invalid_quote_count": self.invalid_quote_count,
            "dropped_duplicates_count": self.dropped_duplicates_count,
            "out_of_order_count": self.out_of_order_count,
            "spread_status": self.spread_status,
            "surge_active": self.surge_active,
            "spike_anomaly_active": self.spike_anomaly_active,
            "provenance": self.provenance.value,
            "details": self.details,
        }
