"""
Phase 5 Milestone 5: Deterministic News Blackout Window Engine.
Calculates pre-event restrictions, imminent-release freezes, post-event cool-offs,
and union merging of overlapping high-impact macroeconomic events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Dict, List, Optional, Tuple

from backend.app.models.calendar import (
    EconomicCalendarEvent,
    EconomicEventRevision,
)
from backend.app.quant.news.calendar_models import (
    CanonicalEventCode,
    EventStatus,
    ImpactSeverity,
)


class NewsBlackoutState(str, Enum):
    """Deterministic classification of news blackout window status."""
    OUTSIDE_BLACKOUT = "OUTSIDE_BLACKOUT"
    PRE_EVENT_RESTRICTION = "PRE_EVENT_RESTRICTION"
    IMMINENT_RELEASE_FREEZE = "IMMINENT_RELEASE_FREEZE"
    POST_EVENT_COOLOFF = "POST_EVENT_COOLOFF"
    SPREAD_EXTENSION_HOLD = "SPREAD_EXTENSION_HOLD"
    CALENDAR_DATA_UNAVAILABLE = "CALENDAR_DATA_UNAVAILABLE"


@dataclass(frozen=True)
class NewsBlackoutPolicyConfig:
    """
    Configuration parameters for news blackout window intervals.
    All intervals are specified in minutes.
    """
    # High-Impact USD Events (e.g. NFP, CPI, PCE)
    pre_event_minutes_high: int = 15
    post_event_minutes_high: int = 15

    # Extended Events (FOMC Rate Decisions & Fed Chair Press Conferences)
    post_event_minutes_fomc: int = 30

    # Imminent Freeze Threshold inside Pre-Event Window
    imminent_freeze_minutes: int = 5

    # Medium & Low Impact Policy (Default disabled in baseline)
    enable_medium_impact_blackout: bool = False
    pre_event_minutes_medium: int = 5
    post_event_minutes_medium: int = 5

    # Currencies requiring blackout enforcement for gold (XAU/USD is USD-denominated)
    enforced_currencies: Tuple[str, ...] = ("USD",)

    # Max calendar data staleness before failing closed
    max_calendar_staleness_seconds: float = 3600.0


@dataclass(frozen=True)
class EventBlackoutInterval:
    """Calculated point-in-time blackout window for a single economic event."""
    event_id: str
    canonical_event_id: str
    event_name: str
    event_code: str
    currency: str
    impact_severity: str
    scheduled_at_utc: datetime
    blackout_start: datetime
    imminent_freeze_start: datetime
    blackout_end: datetime
    is_fomc_extended: bool

    def contains(self, t: datetime) -> bool:
        """Half-open interval check: blackout_start <= t < blackout_end"""
        return self.blackout_start <= t < self.blackout_end

    def is_in_freeze(self, t: datetime) -> bool:
        """Imminent freeze check: imminent_freeze_start <= t < scheduled_at_utc"""
        return self.imminent_freeze_start <= t < self.scheduled_at_utc

    def is_in_cooloff(self, t: datetime) -> bool:
        """Post-event cooloff check: scheduled_at_utc <= t < blackout_end"""
        return self.scheduled_at_utc <= t < self.blackout_end


@dataclass(frozen=True)
class BlackoutEvaluationResult:
    """Comprehensive result of point-in-time news blackout evaluation."""
    state: NewsBlackoutState
    is_trading_blocked: bool
    decision_time_utc: datetime
    active_intervals: List[EventBlackoutInterval]
    union_start: Optional[datetime]
    union_end: Optional[datetime]
    reason: Optional[str]
    is_spread_surge_active: bool = False


class NewsBlackoutEngine:
    """
    Deterministic news blackout calculation engine.
    Computes exact interval boundaries, handles overlapping multi-event unions,
    and enforces fail-closed behavior on missing or stale calendar feeds.
    """

    @classmethod
    def calculate_event_interval(
        cls,
        event: EconomicCalendarEvent,
        revision: EconomicEventRevision,
        policy: NewsBlackoutPolicyConfig,
    ) -> Optional[EventBlackoutInterval]:
        """
        Calculates the exact UTC blackout interval for an individual event revision.
        Returns None if event is cancelled or currency/severity is filtered out.
        """
        # Skip cancelled events if verified in revision
        if revision.event_status == EventStatus.CANCELLED.value:
            return None

        # Filter by currency
        if event.currency.upper() not in policy.enforced_currencies:
            return None

        # Determine pre/post windows
        is_fomc = event.canonical_event_code in (
            CanonicalEventCode.FOMC_RATE_DECISION.value,
            CanonicalEventCode.FED_CHAIR_PRESS_CONFERENCE.value,
            CanonicalEventCode.FOMC_MINUTES.value,
        )

        if event.impact_severity == ImpactSeverity.HIGH.value:
            pre_mins = policy.pre_event_minutes_high
            post_mins = policy.post_event_minutes_fomc if is_fomc else policy.post_event_minutes_high
        elif event.impact_severity == ImpactSeverity.MEDIUM.value and policy.enable_medium_impact_blackout:
            pre_mins = policy.pre_event_minutes_medium
            post_mins = policy.post_event_minutes_medium
        else:
            return None

        sched_utc = revision.scheduled_at_utc
        b_start = sched_utc - timedelta(minutes=pre_mins)
        freeze_start = sched_utc - timedelta(minutes=policy.imminent_freeze_minutes)
        b_end = sched_utc + timedelta(minutes=post_mins)

        return EventBlackoutInterval(
            event_id=event.id,
            canonical_event_id=event.canonical_event_id,
            event_name=event.event_name,
            event_code=event.canonical_event_code,
            currency=event.currency,
            impact_severity=event.impact_severity,
            scheduled_at_utc=sched_utc,
            blackout_start=b_start,
            imminent_freeze_start=freeze_start,
            blackout_end=b_end,
            is_fomc_extended=is_fomc,
        )

    @classmethod
    def evaluate_blackout_state(
        cls,
        active_event_pairs: List[Tuple[EconomicCalendarEvent, EconomicEventRevision]],
        t_decision: datetime,
        policy: NewsBlackoutPolicyConfig,
        spread_surge_active: bool = False,
        calendar_healthy: bool = True,
        calendar_unhealthy_reason: Optional[str] = None,
    ) -> BlackoutEvaluationResult:
        """
        Evaluates exact blackout state at t_decision across all active event revisions.
        Performs union merging of overlapping intervals.
        """
        # Timezone validation
        if t_decision.tzinfo is None:
            raise ValueError(f"t_decision must be timezone-aware UTC: {t_decision}")

        t_utc = t_decision.astimezone(timezone.utc)

        # 1. Calendar Health Check (Fail Closed)
        if not calendar_healthy:
            return BlackoutEvaluationResult(
                state=NewsBlackoutState.CALENDAR_DATA_UNAVAILABLE,
                is_trading_blocked=True,
                decision_time_utc=t_utc,
                active_intervals=[],
                union_start=None,
                union_end=None,
                reason=calendar_unhealthy_reason or "Calendar data unavailable or stale; failing closed",
                is_spread_surge_active=spread_surge_active,
            )

        # 2. Build All Qualifying Intervals
        qualifying_intervals: List[EventBlackoutInterval] = []
        for event, rev in active_event_pairs:
            interval = cls.calculate_event_interval(event, rev, policy)
            if interval:
                qualifying_intervals.append(interval)

        # 3. Find Intervals Containing t_decision
        active_intervals = [i for i in qualifying_intervals if i.contains(t_utc)]

        # 4. Handle Overlapping Windows (Union of Active Intervals)
        if active_intervals:
            union_start = min(i.blackout_start for i in active_intervals)
            union_end = max(i.blackout_end for i in active_intervals)

            # Determine dominant state inside blackout
            any_freeze = any(i.is_in_freeze(t_utc) for i in active_intervals)
            all_cooloff = all(i.is_in_cooloff(t_utc) for i in active_intervals)

            if any_freeze:
                state = NewsBlackoutState.IMMINENT_RELEASE_FREEZE
                reason = f"Imminent economic release freeze active ({len(active_intervals)} event(s))"
            elif all_cooloff:
                state = NewsBlackoutState.POST_EVENT_COOLOFF
                reason = f"Post-release cool-off window active ({len(active_intervals)} event(s))"
            else:
                state = NewsBlackoutState.PRE_EVENT_RESTRICTION
                reason = f"Pre-release blackout window active ({len(active_intervals)} event(s))"

            return BlackoutEvaluationResult(
                state=state,
                is_trading_blocked=True,
                decision_time_utc=t_utc,
                active_intervals=active_intervals,
                union_start=union_start,
                union_end=union_end,
                reason=reason,
                is_spread_surge_active=spread_surge_active,
            )

        # 5. Check Spread-Surge Hold (If blackout ended but spread remains blown out)
        if spread_surge_active:
            return BlackoutEvaluationResult(
                state=NewsBlackoutState.SPREAD_EXTENSION_HOLD,
                is_trading_blocked=True,
                decision_time_utc=t_utc,
                active_intervals=[],
                union_start=None,
                union_end=None,
                reason="Post-release spread surge active; holding until spread normalizes",
                is_spread_surge_active=True,
            )

        # 6. Outside Blackout
        return BlackoutEvaluationResult(
            state=NewsBlackoutState.OUTSIDE_BLACKOUT,
            is_trading_blocked=False,
            decision_time_utc=t_utc,
            active_intervals=[],
            union_start=None,
            union_end=None,
            reason=None,
            is_spread_surge_active=False,
        )
