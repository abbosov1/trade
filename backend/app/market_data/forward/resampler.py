"""
Phase 9: Causal Streaming Bar Resampler.
Constructs M1 and M5 bars with strict interval semantics [interval_start, interval_end),
watermark-based causal finalization, separate Bid/Ask OHLC tracking, and bar immutability.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
    ForwardQuote,
)


@dataclass
class FeedGapRecord:
    """Audit record of an identified feed gap (outage, disconnect, silence, or uncertainty)."""
    start_time: datetime
    end_time: datetime
    gap_type: str = "FEED_GAP"  # "DISCONNECT", "INTERNAL_GAP", "QUOTE_SILENCE", "UNCERTAIN"
    description: Optional[str] = None

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end_time - self.start_time).total_seconds())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat(),
            "gap_type": self.gap_type,
            "duration_seconds": round(self.duration_seconds, 3),
            "description": self.description,
        }


def get_m1_bounds(dt: datetime) -> Tuple[datetime, datetime]:
    """Calculate [start, end) for 1-minute interval: [MM:00.000, MM+1:00.000)."""
    start = dt.replace(second=0, microsecond=0)
    end = start + timedelta(minutes=1)
    return start, end


def get_m5_bounds(dt: datetime) -> Tuple[datetime, datetime]:
    """Calculate [start, end) for 5-minute interval: [floor(MM/5)*5:00.000, +5min)."""
    minute = (dt.minute // 5) * 5
    start = dt.replace(minute=minute, second=0, microsecond=0)
    end = start + timedelta(minutes=5)
    return start, end


class CausalBarResampler:
    """
    Streaming causal bar resampler for M1 and M5 timeframes.
    Advances event-time watermark monotonically and finalizes bars without lookahead.
    Tracks feed lifecycle boundaries to compute accurate interval completeness metadata.

    Note on quote silence detection:
        `quote_gap_threshold_seconds` flags intervals where no quotes arrive exceeding the threshold.
        This detects silence in quote arrivals, not confirmed network failure. In low-liquidity conditions
        or quiet market hours (e.g., rollover), quiet periods may also trigger silence gaps.
    """

    def __init__(
        self,
        symbol: str = "XAUUSD",
        late_grace_seconds: float = 1.0,
        max_history_bars: int = 500,
        feed_start_time: Optional[datetime] = None,
        quote_gap_threshold_seconds: Optional[float] = None,
        min_research_coverage_ratio: float = 0.95,
        min_confidence_coverage_ratio: float = 0.80,
    ):
        self.symbol = symbol.upper()
        self.late_grace_seconds = late_grace_seconds
        self.max_history_bars = max_history_bars
        self._feed_start_time: Optional[datetime] = feed_start_time
        self._feed_end_time: Optional[datetime] = None
        self._last_quote_timestamp: Optional[datetime] = None

        # Gap detection and research quality parameters
        self._quote_gap_threshold_seconds: Optional[float] = (
            float(quote_gap_threshold_seconds) if quote_gap_threshold_seconds is not None else None
        )
        self._min_research_coverage_ratio: float = float(min_research_coverage_ratio)
        self._min_confidence_coverage_ratio: float = float(min_confidence_coverage_ratio)
        self._gap_records: List[FeedGapRecord] = []
        self._active_disconnect_start: Optional[datetime] = None
        self._active_disconnect_reason: Optional[str] = None

        # Active provisional bars: timeframe -> ForwardBar
        self._provisional_m1: Optional[ForwardBar] = None
        self._provisional_m5: Optional[ForwardBar] = None

        # Monotonic event-time watermark
        self._watermark: Optional[datetime] = None

        # Historical finalized bars: timeframe -> deque
        self._finalized_m1: Deque[ForwardBar] = deque(maxlen=max_history_bars)
        self._finalized_m5: Deque[ForwardBar] = deque(maxlen=max_history_bars)

    @property
    def watermark(self) -> Optional[datetime]:
        return self._watermark

    @property
    def feed_start_time(self) -> Optional[datetime]:
        return self._feed_start_time

    @feed_start_time.setter
    def feed_start_time(self, dt: Optional[datetime]) -> None:
        self._feed_start_time = dt

    @property
    def feed_end_time(self) -> Optional[datetime]:
        return self._feed_end_time

    @feed_end_time.setter
    def feed_end_time(self, dt: Optional[datetime]) -> None:
        self._feed_end_time = dt

    @property
    def gap_records(self) -> List[FeedGapRecord]:
        return list(self._gap_records)

    def register_disconnect(self, disconnect_time: Optional[datetime] = None, reason: str = "WEBSOCKET_DISCONNECT") -> None:
        """Record the start of a feed disconnect event."""
        if self._active_disconnect_start is None:
            self._active_disconnect_start = disconnect_time or datetime.now(timezone.utc)
            self._active_disconnect_reason = reason

    def register_reconnect(self, reconnect_time: Optional[datetime] = None) -> Optional[FeedGapRecord]:
        """Record the end of a feed disconnect event."""
        if self._active_disconnect_start is not None:
            rec_time = reconnect_time or datetime.now(timezone.utc)
            gap = FeedGapRecord(
                start_time=self._active_disconnect_start,
                end_time=rec_time,
                gap_type="DISCONNECT",
                description=self._active_disconnect_reason or "Reconnection confirmed",
            )
            self._gap_records.append(gap)
            self._active_disconnect_start = None
            self._active_disconnect_reason = None
            return gap
        return None

    def register_gap(
        self,
        start_time: datetime,
        end_time: datetime,
        gap_type: str = "FEED_GAP",
        description: Optional[str] = None,
    ) -> FeedGapRecord:
        """Explicitly record an internal feed gap interval."""
        gap = FeedGapRecord(start_time=start_time, end_time=end_time, gap_type=gap_type, description=description)
        self._gap_records.append(gap)
        return gap

    def register_coverage_uncertainty(
        self,
        start_time: datetime,
        end_time: datetime,
        description: Optional[str] = None,
    ) -> FeedGapRecord:
        """Explicitly record an interval with unresolved coverage uncertainty."""
        return self.register_gap(start_time, end_time, gap_type="UNCERTAIN", description=description)

    @property
    def provisional_m1(self) -> Optional[ForwardBar]:
        return self._provisional_m1

    @property
    def provisional_m5(self) -> Optional[ForwardBar]:
        return self._provisional_m5

    def get_finalized_bars(self, timeframe: str = "M1") -> List[ForwardBar]:
        if timeframe.upper() == "M1":
            return list(self._finalized_m1)
        elif timeframe.upper() == "M5":
            return list(self._finalized_m5)
        return []

    def _calculate_completeness_and_quality(
        self,
        interval_start: datetime,
        interval_end: datetime,
        feed_end_time: Optional[datetime] = None,
        is_trailing_partial: bool = False,
        provenance: DataProvenance = DataProvenance.LIVE_SOURCE,
    ) -> Tuple[bool, float, float, float, BarQualityClassification, bool, int, float]:
        """
        Calculate completeness and quality metrics for an interval [interval_start, interval_end).
        Returns:
            (is_partial, expected_duration_seconds, observed_duration_seconds, completeness_ratio,
             quality_classification, is_research_eligible, gap_count, uncovered_gap_seconds)
        """
        expected_duration = max(1.0, (interval_end - interval_start).total_seconds())
        feed_start = self._feed_start_time or interval_start

        eff_start = max(interval_start, feed_start)
        if feed_end_time is not None:
            eff_end = min(interval_end, feed_end_time)
        else:
            eff_end = interval_end

        raw_duration = max(0.0, (eff_end - eff_start).total_seconds())

        is_initial = (self._feed_start_time is not None and self._feed_start_time > interval_start + timedelta(seconds=1e-4))
        is_trailing = is_trailing_partial or (feed_end_time is not None and feed_end_time < interval_end - timedelta(seconds=1e-4))

        # Collect all candidate gaps including active disconnect if applicable
        candidate_gaps: List[FeedGapRecord] = list(self._gap_records)
        if self._active_disconnect_start is not None and self._active_disconnect_start < interval_end:
            act_end = min(interval_end, feed_end_time or datetime.now(timezone.utc))
            if act_end > self._active_disconnect_start:
                candidate_gaps.append(
                    FeedGapRecord(
                        start_time=self._active_disconnect_start,
                        end_time=act_end,
                        gap_type="DISCONNECT",
                        description="Active unresolved disconnect",
                    )
                )

        overlapping_gaps = [
            g for g in candidate_gaps
            if max(g.start_time, interval_start) < min(g.end_time, interval_end)
        ]

        has_disconnect = any(g.gap_type == "DISCONNECT" for g in overlapping_gaps)
        has_internal_gap = any(g.gap_type in ("INTERNAL_GAP", "QUOTE_SILENCE", "FEED_GAP") for g in overlapping_gaps)
        has_uncertainty = any(g.gap_type == "UNCERTAIN" for g in overlapping_gaps)
        gap_count = len(overlapping_gaps)

        # Deduplicate overlapping gaps strictly within the active collection window [eff_start, eff_end]
        raw_intervals: List[Tuple[datetime, datetime]] = []
        for g in overlapping_gaps:
            c_start = max(g.start_time, eff_start)
            c_end = min(g.end_time, eff_end)
            if c_start < c_end:
                raw_intervals.append((c_start, c_end))

        merged_intervals: List[Tuple[datetime, datetime]] = []
        for s, e in sorted(raw_intervals, key=lambda x: x[0]):
            if not merged_intervals:
                merged_intervals.append((s, e))
            else:
                last_s, last_e = merged_intervals[-1]
                if s <= last_e:
                    merged_intervals[-1] = (last_s, max(last_e, e))
                else:
                    merged_intervals.append((s, e))

        uncovered_gap_seconds = sum((e - s).total_seconds() for s, e in merged_intervals)
        uncovered_gap_seconds = round(max(0.0, min(expected_duration, uncovered_gap_seconds)), 6)

        observed_duration = max(0.0, raw_duration - uncovered_gap_seconds)
        observed_duration = min(expected_duration, observed_duration)

        completeness_ratio = round(max(0.0, min(1.0, observed_duration / expected_duration)), 6)
        is_partial = completeness_ratio < (1.0 - 1e-4)

        # Quality classification hierarchy
        if has_disconnect:
            quality = BarQualityClassification.DISCONNECTED
        elif has_internal_gap:
            quality = BarQualityClassification.INTERNAL_GAP
        elif has_uncertainty or (completeness_ratio < self._min_confidence_coverage_ratio and not is_initial and not is_trailing):
            quality = BarQualityClassification.INSUFFICIENT_COVERAGE
        elif is_trailing:
            quality = BarQualityClassification.TRAILING_PARTIAL
        elif is_initial:
            quality = BarQualityClassification.INITIAL_PARTIAL
        elif is_partial:
            quality = BarQualityClassification.INSUFFICIENT_COVERAGE
        else:
            quality = BarQualityClassification.COMPLETE

        # Conservative research eligibility
        is_eligible = (
            quality == BarQualityClassification.COMPLETE
            and not is_partial
            and completeness_ratio >= self._min_research_coverage_ratio
            and gap_count == 0
            and uncovered_gap_seconds == 0.0
            and provenance in (DataProvenance.LIVE_SOURCE, DataProvenance.HISTORICAL)
        )

        return (
            is_partial,
            expected_duration,
            round(observed_duration, 3),
            completeness_ratio,
            quality,
            is_eligible,
            gap_count,
            round(uncovered_gap_seconds, 3),
        )

    def _calculate_completeness(
        self,
        interval_start: datetime,
        interval_end: datetime,
        feed_end_time: Optional[datetime] = None,
    ) -> Tuple[bool, float, float, float]:
        """
        Calculate completeness metrics for an interval [interval_start, interval_end).
        Returns: (is_partial, expected_duration_seconds, observed_duration_seconds, completeness_ratio).
        """
        is_part, exp_dur, obs_dur, ratio, _, _, _, _ = self._calculate_completeness_and_quality(
            interval_start, interval_end, feed_end_time=feed_end_time
        )
        return is_part, exp_dur, obs_dur, ratio

    def _finalize_bar(
        self,
        bar: ForwardBar,
        feed_end_time: Optional[datetime] = None,
        is_trailing_partial: bool = False,
    ) -> ForwardBar:
        """Helper to apply completeness calculations and finalize a ForwardBar."""
        is_part, exp_dur, obs_dur, ratio, quality, eligible, gap_cnt, gap_sec = (
            self._calculate_completeness_and_quality(
                bar.interval_start,
                bar.interval_end,
                feed_end_time=feed_end_time,
                is_trailing_partial=is_trailing_partial,
                provenance=bar.provenance,
            )
        )
        bar.finalize(
            finalized_at=datetime.now(timezone.utc),
            is_partial=is_part,
            observed_duration_seconds=obs_dur,
            completeness_ratio=ratio,
            quality_classification=quality,
            is_research_eligible=eligible,
            gap_count=gap_cnt,
            uncovered_gap_seconds=gap_sec,
        )
        return bar

    def ingest_quote(self, quote: ForwardQuote) -> List[ForwardBar]:
        """
        Processes a causal point quote observation, updates provisional bars,
        advances the event-time watermark, and finalizes completed bars.
        Returns any newly finalized ForwardBars.
        """
        if quote.normalized_symbol != self.symbol:
            return []

        ts = quote.provider_timestamp
        finalized_bars: List[ForwardBar] = []

        if self._feed_start_time is None:
            self._feed_start_time = ts

        # Check for quote arrival silence exceeding threshold
        if self._quote_gap_threshold_seconds is not None and self._last_quote_timestamp is not None:
            silence_delta = (ts - self._last_quote_timestamp).total_seconds()
            if silence_delta > self._quote_gap_threshold_seconds:
                # Only record quote silence if no explicit active disconnect covers it
                if not (self._active_disconnect_start is not None and self._active_disconnect_start <= self._last_quote_timestamp):
                    self.register_gap(
                        start_time=self._last_quote_timestamp,
                        end_time=ts,
                        gap_type="QUOTE_SILENCE",
                        description=f"Quote arrival silence gap {silence_delta:.1f}s > threshold {self._quote_gap_threshold_seconds}s (internal feed gap, cause uncertain)",
                    )

        # If feed was in active disconnect and quote arrives, automatically resolve reconnect
        if self._active_disconnect_start is not None:
            self.register_reconnect(reconnect_time=ts)

        self._last_quote_timestamp = ts

        # Advance watermark monotonically
        if self._watermark is None or ts > self._watermark:
            self._watermark = ts

        # Check and finalize existing provisional bars against advanced watermark
        finalized_m1 = self._check_finalization_m1()
        if finalized_m1:
            finalized_bars.append(finalized_m1)

        finalized_m5 = self._check_finalization_m5()
        if finalized_m5:
            finalized_bars.append(finalized_m5)

        # Update or open provisional M1 bar
        m1_start, m1_end = get_m1_bounds(ts)
        if self._provisional_m1 is None:
            self._provisional_m1 = self._create_bar("M1", m1_start, m1_end, quote)
        else:
            if ts < self._provisional_m1.interval_start:
                # Late tick arriving after bar boundary or for past bar: do not silently alter past finalized bar
                pass
            elif ts >= self._provisional_m1.interval_end:
                # Quote crossed into next M1 interval
                # Finalize the active provisional M1 bar immediately
                self._finalize_bar(self._provisional_m1, feed_end_time=None)
                self._finalized_m1.append(self._provisional_m1)
                finalized_bars.append(self._provisional_m1)
                # Open new provisional M1 bar
                self._provisional_m1 = self._create_bar("M1", m1_start, m1_end, quote)
            else:
                # Normal update within interval [start, end)
                self._provisional_m1.update_quote(quote)

        # Update or open provisional M5 bar
        m5_start, m5_end = get_m5_bounds(ts)
        if self._provisional_m5 is None:
            self._provisional_m5 = self._create_bar("M5", m5_start, m5_end, quote)
        else:
            if ts < self._provisional_m5.interval_start:
                # Late tick: ignore for current provisional bar
                pass
            elif ts >= self._provisional_m5.interval_end:
                # Quote crossed into next M5 interval
                self._finalize_bar(self._provisional_m5, feed_end_time=None)
                self._finalized_m5.append(self._provisional_m5)
                finalized_bars.append(self._provisional_m5)
                # Open new provisional M5 bar
                self._provisional_m5 = self._create_bar("M5", m5_start, m5_end, quote)
            else:
                self._provisional_m5.update_quote(quote)

        return finalized_bars

    def flush(self, feed_end_time: Optional[datetime] = None) -> List[ForwardBar]:
        """
        Finalize and return any open provisional M1 and M5 bars at collector shutdown.
        Calculates trailing partiality based on feed_end_time (or last quote timestamp).
        Registers any trailing quote silence gap prior to bar finalization if silence > threshold.
        Never emits empty bars (tick_count == 0).
        Idempotent: calling flush() multiple times returns bars only once.
        """
        flushed: List[ForwardBar] = []
        effective_end = feed_end_time or self._feed_end_time or self._last_quote_timestamp or self._watermark

        # Register trailing quote silence gap if interval exceeds threshold
        if (
            self._quote_gap_threshold_seconds is not None
            and self._last_quote_timestamp is not None
            and effective_end is not None
            and effective_end > self._last_quote_timestamp
        ):
            silence_delta = (effective_end - self._last_quote_timestamp).total_seconds()
            if silence_delta > self._quote_gap_threshold_seconds:
                # Idempotency check: verify gap not already registered
                already_registered = any(
                    g.gap_type == "QUOTE_SILENCE"
                    and g.start_time == self._last_quote_timestamp
                    and g.end_time == effective_end
                    for g in self._gap_records
                )
                if not already_registered:
                    self.register_gap(
                        start_time=self._last_quote_timestamp,
                        end_time=effective_end,
                        gap_type="QUOTE_SILENCE",
                        description=f"Quote arrival silence gap {silence_delta:.1f}s > threshold {self._quote_gap_threshold_seconds}s (internal feed gap, cause uncertain)",
                    )

        # Flush provisional M1
        if self._provisional_m1 is not None:
            if self._provisional_m1.tick_count > 0:
                is_trailing = (effective_end is not None and effective_end < self._provisional_m1.interval_end - timedelta(seconds=1e-4))
                bar = self._finalize_bar(self._provisional_m1, feed_end_time=effective_end, is_trailing_partial=is_trailing)
                self._finalized_m1.append(bar)
                flushed.append(bar)
            self._provisional_m1 = None

        # Flush provisional M5
        if self._provisional_m5 is not None:
            if self._provisional_m5.tick_count > 0:
                is_trailing = (effective_end is not None and effective_end < self._provisional_m5.interval_end - timedelta(seconds=1e-4))
                bar = self._finalize_bar(self._provisional_m5, feed_end_time=effective_end, is_trailing_partial=is_trailing)
                self._finalized_m5.append(bar)
                flushed.append(bar)
            self._provisional_m5 = None

        return flushed

    def _create_bar(self, timeframe: str, start: datetime, end: datetime, quote: ForwardQuote) -> ForwardBar:
        mid = quote.mid_price
        is_part, exp_dur, obs_dur, ratio, quality, eligible, gap_cnt, gap_sec = (
            self._calculate_completeness_and_quality(
                start, end, feed_end_time=None, is_trailing_partial=False, provenance=quote.provenance
            )
        )
        return ForwardBar(
            symbol=self.symbol,
            timeframe=timeframe,
            interval_start=start,
            interval_end=end,
            first_observation_timestamp=quote.provider_timestamp,
            last_observation_timestamp=quote.provider_timestamp,
            bid_open=quote.bid,
            bid_high=quote.bid,
            bid_low=quote.bid,
            bid_close=quote.bid,
            ask_open=quote.ask,
            ask_high=quote.ask,
            ask_low=quote.ask,
            ask_close=quote.ask,
            open=mid,
            high=mid,
            low=mid,
            close=mid,
            tick_count=1,
            tick_volume=1.0,
            provenance=quote.provenance,
            feed_session_id=quote.feed_session_id,
            is_finalized=False,
            finalized_at=None,
            is_partial=is_part,
            expected_duration_seconds=exp_dur,
            observed_duration_seconds=obs_dur,
            completeness_ratio=ratio,
            quality_classification=quality,
            is_research_eligible=eligible,
            gap_count=gap_cnt,
            uncovered_gap_seconds=gap_sec,
        )

    def _check_finalization_m1(self) -> Optional[ForwardBar]:
        if self._provisional_m1 and self._watermark:
            grace = timedelta(seconds=self.late_grace_seconds)
            if self._watermark >= self._provisional_m1.interval_end + grace:
                bar = self._finalize_bar(self._provisional_m1, feed_end_time=None)
                self._finalized_m1.append(bar)
                self._provisional_m1 = None
                return bar
        return None

    def _check_finalization_m5(self) -> Optional[ForwardBar]:
        if self._provisional_m5 and self._watermark:
            grace = timedelta(seconds=self.late_grace_seconds)
            if self._watermark >= self._provisional_m5.interval_end + grace:
                bar = self._finalize_bar(self._provisional_m5, feed_end_time=None)
                self._finalized_m5.append(bar)
                self._provisional_m5 = None
                return bar
        return None
