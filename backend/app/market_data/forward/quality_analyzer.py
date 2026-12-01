"""
Phase 9.5: Forward Market Data Quality & Feed Reliability Analyzer.
Calculates comprehensive metrics across feed reliability, tick arrival intervals,
timestamp integrity, and quote/spread distributions from collected forward market quotes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import math
from typing import Any, Dict, List, Optional, Sequence


def percentile(data: List[float], p: float) -> float:
    """Compute the p-th percentile (0 <= p <= 100) using linear interpolation."""
    if not data:
        return 0.0
    sorted_data = sorted(data)
    k = (len(sorted_data) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_data[int(k)])
    d0 = sorted_data[int(f)] * (c - k)
    d1 = sorted_data[int(c)] * (k - f)
    return float(d0 + d1)


@dataclass
class FeedReliabilityMetrics:
    uptime_seconds: float = 0.0
    disconnect_count: int = 0
    reconnect_count: int = 0
    longest_disconnect_seconds: float = 0.0
    total_disconnected_seconds: float = 0.0
    stale_duration_seconds: float = 0.0
    app_receive_timeout_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TickArrivalMetrics:
    total_ticks: int = 0
    valid_ticks: int = 0
    rejected_ticks: int = 0
    avg_interval_seconds: float = 0.0
    median_interval_seconds: float = 0.0
    p95_interval_seconds: float = 0.0
    p99_interval_seconds: float = 0.0
    max_interval_seconds: float = 0.0
    min_interval_seconds: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TimestampQualityMetrics:
    provider_timestamp_valid_count: int = 0
    receive_timestamp_valid_count: int = 0
    out_of_order_count: int = 0
    duplicate_timestamp_count: int = 0
    future_timestamp_count: int = 0
    clock_skew_warning_count: int = 0
    min_latency_seconds: float = 0.0
    median_latency_seconds: float = 0.0
    mean_latency_seconds: float = 0.0
    p95_latency_seconds: float = 0.0
    p99_latency_seconds: float = 0.0
    max_latency_seconds: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class QuoteQualityMetrics:
    invalid_bid_ask_count: int = 0
    crossed_quote_count: int = 0
    duplicate_quote_count: int = 0
    stale_quote_count: int = 0
    spread_min: float = 0.0
    spread_median: float = 0.0
    spread_mean: float = 0.0
    spread_p95: float = 0.0
    spread_p99: float = 0.0
    spread_max: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SessionQualityReport:
    session_id: str
    instrument: str
    provider: str
    collection_start: str
    collection_end: str
    duration_seconds: float
    reliability: FeedReliabilityMetrics = field(default_factory=FeedReliabilityMetrics)
    tick_arrival: TickArrivalMetrics = field(default_factory=TickArrivalMetrics)
    timestamp_quality: TimestampQualityMetrics = field(default_factory=TimestampQualityMetrics)
    quote_quality: QuoteQualityMetrics = field(default_factory=QuoteQualityMetrics)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "instrument": self.instrument,
            "provider": self.provider,
            "collection_start": self.collection_start,
            "collection_end": self.collection_end,
            "duration_seconds": round(self.duration_seconds, 3),
            "reliability": self.reliability.to_dict(),
            "tick_arrival": self.tick_arrival.to_dict(),
            "timestamp_quality": self.timestamp_quality.to_dict(),
            "quote_quality": self.quote_quality.to_dict(),
        }

    def to_markdown(self) -> str:
        """Render a Github-flavored markdown summary of the quality report."""
        lines = [
            f"# Forward Market Data Quality Report: Session `{self.session_id}`",
            "",
            f"- **Instrument**: `{self.instrument}`",
            f"- **Provider**: `{self.provider}`",
            f"- **Period**: `{self.collection_start}` to `{self.collection_end}` ({self.duration_seconds:.2f}s)",
            "",
            "## 1. Feed Reliability",
            "| Metric | Value |",
            "|---|---|",
            f"| Uptime | {self.reliability.uptime_seconds:.2f}s |",
            f"| Disconnects | {self.reliability.disconnect_count} |",
            f"| Reconnects | {self.reliability.reconnect_count} |",
            f"| Longest Disconnect | {self.reliability.longest_disconnect_seconds:.2f}s |",
            f"| Total Disconnected Time | {self.reliability.total_disconnected_seconds:.2f}s |",
            f"| Stale Duration | {self.reliability.stale_duration_seconds:.2f}s |",
            "",
            "## 2. Tick Arrival & Frequency",
            "| Metric | Value |",
            "|---|---|",
            f"| Total Ticks Received | {self.tick_arrival.total_ticks} |",
            f"| Valid Ticks | {self.tick_arrival.valid_ticks} ({100.0 * self.tick_arrival.valid_ticks / max(1, self.tick_arrival.total_ticks):.1f}%) |",
            f"| Rejected Ticks | {self.tick_arrival.rejected_ticks} |",
            f"| Min Inter-Tick Interval | {self.tick_arrival.min_interval_seconds:.3f}s |",
            f"| Median Inter-Tick Interval | {self.tick_arrival.median_interval_seconds:.3f}s |",
            f"| Mean Inter-Tick Interval | {self.tick_arrival.avg_interval_seconds:.3f}s |",
            f"| P95 Inter-Tick Interval | {self.tick_arrival.p95_interval_seconds:.3f}s |",
            f"| P99 Inter-Tick Interval | {self.tick_arrival.p99_interval_seconds:.3f}s |",
            f"| Max Inter-Tick Interval | {self.tick_arrival.max_interval_seconds:.3f}s |",
            "",
            "## 3. Timestamp Quality & Latency",
            "| Metric | Value |",
            "|---|---|",
            f"| Valid Provider Timestamps | {self.timestamp_quality.provider_timestamp_valid_count} |",
            f"| Valid Receive Timestamps | {self.timestamp_quality.receive_timestamp_valid_count} |",
            f"| Out-of-Order Timestamps | {self.timestamp_quality.out_of_order_count} |",
            f"| Duplicate Timestamps | {self.timestamp_quality.duplicate_timestamp_count} |",
            f"| Future Timestamps | {self.timestamp_quality.future_timestamp_count} |",
            f"| Clock Skew Warnings | {self.timestamp_quality.clock_skew_warning_count} |",
            f"| Median Transport Latency | {self.timestamp_quality.median_latency_seconds * 1000.0:.1f}ms |",
            f"| Mean Transport Latency | {self.timestamp_quality.mean_latency_seconds * 1000.0:.1f}ms |",
            f"| P95 Transport Latency | {self.timestamp_quality.p95_latency_seconds * 1000.0:.1f}ms |",
            f"| Max Transport Latency | {self.timestamp_quality.max_latency_seconds * 1000.0:.1f}ms |",
            "",
            "## 4. Quote & Spread Quality",
            "| Metric | Value |",
            "|---|---|",
            f"| Invalid Bid/Ask Quotes | {self.quote_quality.invalid_bid_ask_count} |",
            f"| Crossed Quotes (Bid > Ask) | {self.quote_quality.crossed_quote_count} |",
            f"| Duplicate Quotes | {self.quote_quality.duplicate_quote_count} |",
            f"| Stale Quotes (> 5.0s) | {self.quote_quality.stale_quote_count} |",
            f"| Spread Min | ${self.quote_quality.spread_min:.3f} |",
            f"| Spread Median | ${self.quote_quality.spread_median:.3f} |",
            f"| Spread Mean | ${self.quote_quality.spread_mean:.3f} |",
            f"| Spread P95 | ${self.quote_quality.spread_p95:.3f} |",
            f"| Spread P99 | ${self.quote_quality.spread_p99:.3f} |",
            f"| Spread Max | ${self.quote_quality.spread_max:.3f} |",
            "",
        ]
        return "\n".join(lines)


class DataQualityAnalyzer:
    """
    Stateless evaluator that processes a series of recorded quote dictionaries
    and connection events to produce an authoritative SessionQualityReport.
    """

    @staticmethod
    def analyze_session(
        session_id: str,
        instrument: str,
        provider: str,
        quotes: List[Dict[str, Any]],
        connection_events: Optional[List[Dict[str, Any]]] = None,
        stale_events: Optional[List[Dict[str, Any]]] = None,
        collection_start: Optional[datetime] = None,
        collection_end: Optional[datetime] = None,
    ) -> SessionQualityReport:
        connection_events = connection_events or []
        stale_events = stale_events or []

        # Determine start/end times
        if collection_start is None:
            if quotes:
                collection_start = datetime.fromisoformat(quotes[0]["receive_timestamp"])
            else:
                collection_start = datetime.now(timezone.utc)

        if collection_end is None:
            if quotes:
                collection_end = datetime.fromisoformat(quotes[-1]["receive_timestamp"])
            else:
                collection_end = datetime.now(timezone.utc)

        duration = max(0.0, (collection_end - collection_start).total_seconds())

        # 1. Feed Reliability
        disconnect_count = sum(1 for e in connection_events if e.get("event") == "DISCONNECTED")
        reconnect_count = sum(
            1 for e in connection_events
            if e.get("event") == "RECONNECTED"
            or (e.get("event") == "CONNECTED" and e.get("is_reconnect"))
        )
        app_receive_timeout_count = sum(1 for e in connection_events if e.get("event") == "APP_RECEIVE_TIMEOUT")
        
        # Calculate disconnect durations
        disconnected_durations = [
            float(e.get("duration_seconds", 0.0)) for e in connection_events if e.get("event") == "DISCONNECT_RESOLVED"
        ]
        total_disconnected = sum(disconnected_durations)
        longest_disconnect = max(disconnected_durations) if disconnected_durations else 0.0
        stale_duration = sum(float(s.get("duration_seconds", 0.0)) for s in stale_events)

        reliability = FeedReliabilityMetrics(
            uptime_seconds=max(0.0, duration - total_disconnected),
            disconnect_count=disconnect_count,
            reconnect_count=reconnect_count,
            longest_disconnect_seconds=round(longest_disconnect, 3),
            total_disconnected_seconds=round(total_disconnected, 3),
            stale_duration_seconds=round(stale_duration, 3),
            app_receive_timeout_count=app_receive_timeout_count,
        )

        if not quotes:
            return SessionQualityReport(
                session_id=session_id,
                instrument=instrument,
                provider=provider,
                collection_start=collection_start.isoformat(),
                collection_end=collection_end.isoformat(),
                duration_seconds=duration,
                reliability=reliability,
            )

        # 2. Tick arrival and frequency
        total_ticks = len(quotes)
        valid_ticks = sum(1 for q in quotes if q.get("validation_status") == "VALID")
        rejected_ticks = total_ticks - valid_ticks

        intervals: List[float] = []
        prev_receive_time: Optional[datetime] = None

        for q in quotes:
            try:
                r_ts = datetime.fromisoformat(q["receive_timestamp"])
                if prev_receive_time is not None:
                    delta = (r_ts - prev_receive_time).total_seconds()
                    if delta >= 0:
                        intervals.append(delta)
                prev_receive_time = r_ts
            except Exception:
                continue

        tick_arrival = TickArrivalMetrics(
            total_ticks=total_ticks,
            valid_ticks=valid_ticks,
            rejected_ticks=rejected_ticks,
            avg_interval_seconds=round(sum(intervals) / len(intervals), 4) if intervals else 0.0,
            median_interval_seconds=round(percentile(intervals, 50.0), 4) if intervals else 0.0,
            p95_interval_seconds=round(percentile(intervals, 95.0), 4) if intervals else 0.0,
            p99_interval_seconds=round(percentile(intervals, 99.0), 4) if intervals else 0.0,
            max_interval_seconds=round(max(intervals), 4) if intervals else 0.0,
            min_interval_seconds=round(min(intervals), 4) if intervals else 0.0,
        )

        # 3. Timestamp Quality & Latency
        valid_prov_ts = 0
        valid_recv_ts = 0
        out_of_order = 0
        duplicate_ts = 0
        future_ts = 0
        skew_warnings = 0
        latencies: List[float] = []

        seen_provider_timestamps: set[str] = set()
        prev_prov_time: Optional[datetime] = None

        for q in quotes:
            prov_str = q.get("provider_timestamp")
            recv_str = q.get("receive_timestamp")

            p_dt: Optional[datetime] = None
            r_dt: Optional[datetime] = None

            if prov_str:
                try:
                    p_dt = datetime.fromisoformat(prov_str)
                    valid_prov_ts += 1
                except Exception:
                    pass

            if recv_str:
                try:
                    r_dt = datetime.fromisoformat(recv_str)
                    valid_recv_ts += 1
                except Exception:
                    pass

            if prov_str:
                if prov_str in seen_provider_timestamps:
                    duplicate_ts += 1
                else:
                    seen_provider_timestamps.add(prov_str)

            if p_dt and prev_prov_time:
                if p_dt < prev_prov_time:
                    out_of_order += 1
            if p_dt:
                prev_prov_time = p_dt

            if p_dt and r_dt:
                diff = (r_dt - p_dt).total_seconds()
                latencies.append(diff)
                if diff < -0.5:  # Provider timestamp significantly in the future
                    future_ts += 1
                if abs(diff) > 2.0:  # Clock skew > 2 seconds
                    skew_warnings += 1

        timestamp_quality = TimestampQualityMetrics(
            provider_timestamp_valid_count=valid_prov_ts,
            receive_timestamp_valid_count=valid_recv_ts,
            out_of_order_count=out_of_order,
            duplicate_timestamp_count=duplicate_ts,
            future_timestamp_count=future_ts,
            clock_skew_warning_count=skew_warnings,
            min_latency_seconds=round(min(latencies), 4) if latencies else 0.0,
            median_latency_seconds=round(percentile(latencies, 50.0), 4) if latencies else 0.0,
            mean_latency_seconds=round(sum(latencies) / len(latencies), 4) if latencies else 0.0,
            p95_latency_seconds=round(percentile(latencies, 95.0), 4) if latencies else 0.0,
            p99_latency_seconds=round(percentile(latencies, 99.0), 4) if latencies else 0.0,
            max_latency_seconds=round(max(latencies), 4) if latencies else 0.0,
        )

        # 4. Quote & Spread Quality
        invalid_bid_ask = 0
        crossed_quotes = 0
        duplicate_quotes = 0
        stale_quotes = 0
        spreads: List[float] = []

        seen_quote_keys: set[str] = set()

        for q in quotes:
            bid = q.get("bid")
            ask = q.get("ask")
            spread = q.get("spread")

            if bid is None or ask is None or not (isinstance(bid, (int, float)) and isinstance(ask, (int, float))):
                invalid_bid_ask += 1
                continue

            if not math.isfinite(bid) or not math.isfinite(ask) or bid <= 0 or ask <= 0:
                invalid_bid_ask += 1
                continue

            if bid > ask:
                crossed_quotes += 1

            # Check duplicate (exact timestamp + exact bid + exact ask)
            q_key = f"{q.get('provider_timestamp')}_{bid}_{ask}"
            if q_key in seen_quote_keys:
                duplicate_quotes += 1
            else:
                seen_quote_keys.add(q_key)

            if spread is not None and math.isfinite(spread) and spread >= 0:
                spreads.append(float(spread))
            else:
                calc_spread = round(ask - bid, 5)
                if calc_spread >= 0:
                    spreads.append(calc_spread)

            # Check if quote was stale at receipt time (> 5.0 seconds)
            p_str = q.get("provider_timestamp")
            r_str = q.get("receive_timestamp")
            if p_str and r_str:
                try:
                    p_ts = datetime.fromisoformat(p_str)
                    r_ts = datetime.fromisoformat(r_str)
                    if (r_ts - p_ts).total_seconds() > 5.0:
                        stale_quotes += 1
                except Exception:
                    pass

        quote_quality = QuoteQualityMetrics(
            invalid_bid_ask_count=invalid_bid_ask,
            crossed_quote_count=crossed_quotes,
            duplicate_quote_count=duplicate_quotes,
            stale_quote_count=stale_quotes,
            spread_min=round(min(spreads), 4) if spreads else 0.0,
            spread_median=round(percentile(spreads, 50.0), 4) if spreads else 0.0,
            spread_mean=round(sum(spreads) / len(spreads), 4) if spreads else 0.0,
            spread_p95=round(percentile(spreads, 95.0), 4) if spreads else 0.0,
            spread_p99=round(percentile(spreads, 99.0), 4) if spreads else 0.0,
            spread_max=round(max(spreads), 4) if spreads else 0.0,
        )

        return SessionQualityReport(
            session_id=session_id,
            instrument=instrument,
            provider=provider,
            collection_start=collection_start.isoformat(),
            collection_end=collection_end.isoformat(),
            duration_seconds=duration,
            reliability=reliability,
            tick_arrival=tick_arrival,
            timestamp_quality=timestamp_quality,
            quote_quality=quote_quality,
        )


def evaluate_batch_acceptance(
    manifests: Sequence[Dict[str, Any]],
    *,
    expected_sessions: int = 8,
    min_complete_sessions: int = 7,
    min_eligible_m1: int = 1700,
    min_eligible_m5: int = 330,
) -> Dict[str, Any]:
    """
    Evaluate Batch A / campaign acceptance requiring BOTH session completion count
    and aggregate independently research-eligible M1/M5 bar counts.

    Counts only non-partial, non-gap research-eligible bars reported in each
    independent session manifest (never bridging inter-session voids or adding warmup).
    """
    complete_sessions = 0
    total_eligible_m1 = 0
    total_eligible_m5 = 0
    unresolved_quarantines = 0
    crossed_quotes = 0
    failed_gates: List[str] = []

    for m in manifests:
        comp = m.get("session_completeness", {})
        is_complete = (
            m.get("shutdown_reason") == "DURATION_REACHED"
            and bool(comp.get("is_complete_bounded_session", False))
        )
        if is_complete:
            complete_sessions += 1

        qsum = m.get("quality_classification_summary", {})
        total_eligible_m1 += int(qsum.get("research_eligible_m1_bars", 0) or 0)
        total_eligible_m5 += int(qsum.get("research_eligible_m5_bars", 0) or 0)

        qres = m.get("quarantine_resolution_summary", {}).get("counts_by_type", {})
        unresolved_quarantines += int(qres.get("UNRESOLVED_AT_SHUTDOWN", 0) or 0)
        vstats = m.get("validation_stats", {})
        crossed_quotes += int(vstats.get("crossed_quotes", 0) or 0)

    if len(manifests) < min_complete_sessions:
        failed_gates.append(f"MANIFEST_COUNT({len(manifests)}<{min_complete_sessions})")
    if complete_sessions < min_complete_sessions:
        failed_gates.append(f"COMPLETE_SESSIONS({complete_sessions}<{min_complete_sessions})")
    if total_eligible_m1 < min_eligible_m1:
        failed_gates.append(f"ELIGIBLE_M1_BARS({total_eligible_m1}<{min_eligible_m1})")
    if total_eligible_m5 < min_eligible_m5:
        failed_gates.append(f"ELIGIBLE_M5_BARS({total_eligible_m5}<{min_eligible_m5})")
    if unresolved_quarantines > 0:
        failed_gates.append(f"UNRESOLVED_QUARANTINES({unresolved_quarantines}>0)")
    if crossed_quotes > 0:
        failed_gates.append(f"CROSSED_QUOTES({crossed_quotes}>0)")

    return {
        "accepted": len(failed_gates) == 0,
        "expected_sessions": expected_sessions,
        "evaluated_sessions": len(manifests),
        "complete_sessions": complete_sessions,
        "min_complete_sessions": min_complete_sessions,
        "total_eligible_m1": total_eligible_m1,
        "min_eligible_m1": min_eligible_m1,
        "total_eligible_m5": total_eligible_m5,
        "min_eligible_m5": min_eligible_m5,
        "unresolved_quarantines": unresolved_quarantines,
        "crossed_quotes": crossed_quotes,
        "failed_gates": failed_gates,
    }
