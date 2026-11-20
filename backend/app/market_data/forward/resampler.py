"""
Phase 9: Causal Streaming Bar Resampler.
Constructs M1 and M5 bars with strict interval semantics [interval_start, interval_end),
watermark-based causal finalization, separate Bid/Ask OHLC tracking, and bar immutability.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Deque, Dict, List, Optional, Tuple

from backend.app.market_data.forward.models import (
    ForwardBar,
    ForwardQuote,
)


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
    """

    def __init__(
        self,
        symbol: str = "XAUUSD",
        late_grace_seconds: float = 1.0,
        max_history_bars: int = 500,
        feed_start_time: Optional[datetime] = None,
    ):
        self.symbol = symbol.upper()
        self.late_grace_seconds = late_grace_seconds
        self.max_history_bars = max_history_bars
        self._feed_start_time: Optional[datetime] = feed_start_time
        self._feed_end_time: Optional[datetime] = None
        self._last_quote_timestamp: Optional[datetime] = None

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

    def _calculate_completeness(
        self,
        interval_start: datetime,
        interval_end: datetime,
        feed_end_time: Optional[datetime] = None,
    ) -> Tuple[bool, float, float, float]:
        """
        Calculate completeness metrics for an interval [interval_start, interval_end).
        Returns: (is_partial, expected_duration_seconds, observed_duration_seconds, completeness_ratio).

        Completeness is calculated using the actual collection coverage window:
        eff_start = max(interval_start, feed_start_time)
        eff_end = min(interval_end, feed_end_time)
        observed_duration = max(0.0, (eff_end - eff_start).total_seconds())
        completeness_ratio = observed_duration / expected_duration
        is_partial = completeness_ratio < 1.0 (with 1e-4 numerical tolerance)
        """
        expected_duration = max(1.0, (interval_end - interval_start).total_seconds())
        feed_start = self._feed_start_time or interval_start

        eff_start = max(interval_start, feed_start)
        if feed_end_time is not None:
            eff_end = min(interval_end, feed_end_time)
        else:
            eff_end = interval_end

        observed_duration = max(0.0, (eff_end - eff_start).total_seconds())
        observed_duration = min(expected_duration, observed_duration)

        completeness_ratio = round(max(0.0, min(1.0, observed_duration / expected_duration)), 6)
        is_partial = completeness_ratio < (1.0 - 1e-4)

        return is_partial, expected_duration, round(observed_duration, 3), completeness_ratio

    def _finalize_bar(self, bar: ForwardBar, feed_end_time: Optional[datetime] = None) -> ForwardBar:
        """Helper to apply completeness calculations and finalize a ForwardBar."""
        is_partial, exp_dur, obs_dur, ratio = self._calculate_completeness(
            bar.interval_start, bar.interval_end, feed_end_time=feed_end_time
        )
        bar.finalize(
            finalized_at=datetime.now(timezone.utc),
            is_partial=is_partial,
            observed_duration_seconds=obs_dur,
            completeness_ratio=ratio,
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
        Never emits empty bars (tick_count == 0).
        Idempotent: calling flush() multiple times returns bars only once.
        """
        flushed: List[ForwardBar] = []
        effective_end = feed_end_time or self._feed_end_time or self._last_quote_timestamp or self._watermark

        # Flush provisional M1
        if self._provisional_m1 is not None:
            if self._provisional_m1.tick_count > 0:
                bar = self._finalize_bar(self._provisional_m1, feed_end_time=effective_end)
                self._finalized_m1.append(bar)
                flushed.append(bar)
            self._provisional_m1 = None

        # Flush provisional M5
        if self._provisional_m5 is not None:
            if self._provisional_m5.tick_count > 0:
                bar = self._finalize_bar(self._provisional_m5, feed_end_time=effective_end)
                self._finalized_m5.append(bar)
                flushed.append(bar)
            self._provisional_m5 = None

        return flushed

    def _create_bar(self, timeframe: str, start: datetime, end: datetime, quote: ForwardQuote) -> ForwardBar:
        mid = quote.mid_price
        is_partial, exp_dur, obs_dur, ratio = self._calculate_completeness(start, end, feed_end_time=None)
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
            is_partial=is_partial,
            expected_duration_seconds=exp_dur,
            observed_duration_seconds=obs_dur,
            completeness_ratio=ratio,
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
