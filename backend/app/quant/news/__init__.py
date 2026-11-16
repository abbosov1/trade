"""
Phase 5 Milestone 5: Economic News Blackout & Spread-Surge Package.
"""

from backend.app.quant.news.calendar_models import (
    ImpactSeverity,
    EventStatus,
    CanonicalEventCode,
    NormalizedCalendarEvent,
    normalize_event_code,
)
from backend.app.quant.news.calendar_adapter import (
    BaseEconomicCalendarAdapter,
    ValidatedJsonCalendarAdapter,
    ValidatedCsvCalendarAdapter,
    MockPublicCalendarAdapter,
    CalendarAdapterError,
)
from backend.app.quant.news.calendar_service import (
    EconomicCalendarService,
    CalendarIngestionResult,
)
from backend.app.quant.news.blackout_engine import (
    NewsBlackoutState,
    NewsBlackoutPolicyConfig,
    EventBlackoutInterval,
    BlackoutEvaluationResult,
    NewsBlackoutEngine,
)
from backend.app.quant.news.spread_surge import (
    SpreadSurgeConfig,
    SpreadObservation,
    SpreadSurgeEvaluationResult,
    SpreadSurgeDetector,
    SpreadSurgeError,
)

__all__ = [
    "ImpactSeverity",
    "EventStatus",
    "CanonicalEventCode",
    "NormalizedCalendarEvent",
    "normalize_event_code",
    "BaseEconomicCalendarAdapter",
    "ValidatedJsonCalendarAdapter",
    "ValidatedCsvCalendarAdapter",
    "MockPublicCalendarAdapter",
    "CalendarAdapterError",
    "EconomicCalendarService",
    "CalendarIngestionResult",
    "NewsBlackoutState",
    "NewsBlackoutPolicyConfig",
    "EventBlackoutInterval",
    "BlackoutEvaluationResult",
    "NewsBlackoutEngine",
    "SpreadSurgeConfig",
    "SpreadObservation",
    "SpreadSurgeEvaluationResult",
    "SpreadSurgeDetector",
    "SpreadSurgeError",
]
