"""
Phase 5 Milestone 5: Economic Calendar Ingestion & Event Schema Models.
Defines canonical event codes, severity enums, and normalized event representations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any, Dict, Optional


class ImpactSeverity(str, Enum):
    """Macroeconomic release impact severity tier."""
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class EventStatus(str, Enum):
    """Lifecycle status of a scheduled economic release."""
    SCHEDULED = "SCHEDULED"
    RESCHEDULED = "RESCHEDULED"
    CANCELLED = "CANCELLED"
    RELEASED = "RELEASED"
    UNKNOWN = "UNKNOWN"


class CanonicalEventCode(str, Enum):
    """Typed canonical codes for high-impact USD and global releases."""
    # Labor Market
    NON_FARM_PAYROLLS = "NON_FARM_PAYROLLS"
    UNEMPLOYMENT_RATE = "UNEMPLOYMENT_RATE"
    INITIAL_JOBLESS_CLAIMS = "INITIAL_JOBLESS_CLAIMS"
    AVERAGE_HOURLY_EARNINGS = "AVERAGE_HOURLY_EARNINGS"

    # Inflation & Price Indices
    CPI_MOM = "CPI_MOM"
    CPI_YOY = "CPI_YOY"
    CORE_CPI_MOM = "CORE_CPI_MOM"
    CORE_CPI_YOY = "CORE_CPI_YOY"
    PPI_MOM = "PPI_MOM"
    PPI_YOY = "PPI_YOY"
    CORE_PCE_PRICE_INDEX_MOM = "CORE_PCE_PRICE_INDEX_MOM"
    CORE_PCE_PRICE_INDEX_YOY = "CORE_PCE_PRICE_INDEX_YOY"

    # Monetary Policy & Central Banks
    FOMC_RATE_DECISION = "FOMC_RATE_DECISION"
    FED_CHAIR_PRESS_CONFERENCE = "FED_CHAIR_PRESS_CONFERENCE"
    FOMC_MINUTES = "FOMC_MINUTES"
    ECB_RATE_DECISION = "ECB_RATE_DECISION"

    # Economic Growth & Activity
    GDP_QOQ_ADVANCE = "GDP_QOQ_ADVANCE"
    GDP_QOQ = "GDP_QOQ"
    ISM_MANUFACTURING_PMI = "ISM_MANUFACTURING_PMI"
    ISM_SERVICES_PMI = "ISM_SERVICES_PMI"
    RETAIL_SALES_MOM = "RETAIL_SALES_MOM"

    # Fallback / Generic
    GENERIC_HIGH_IMPACT = "GENERIC_HIGH_IMPACT"
    GENERIC_MEDIUM_IMPACT = "GENERIC_MEDIUM_IMPACT"
    GENERIC_LOW_IMPACT = "GENERIC_LOW_IMPACT"


# Title Normalization Rules (Pattern -> CanonicalEventCode)
EVENT_TITLE_PATTERNS = [
    (r"(?i)\bnon[- ]?farm\b.*\b(payrolls?|employment)\b", CanonicalEventCode.NON_FARM_PAYROLLS),
    (r"(?i)\bunemployment rate\b", CanonicalEventCode.UNEMPLOYMENT_RATE),
    (r"(?i)\binitial jobless claims\b", CanonicalEventCode.INITIAL_JOBLESS_CLAIMS),
    (r"(?i)\bcore cpi\b.*\bm/?m\b", CanonicalEventCode.CORE_CPI_MOM),
    (r"(?i)\bcore cpi\b.*\by/?y\b", CanonicalEventCode.CORE_CPI_YOY),
    (r"(?i)\bcpi\b.*\bm/?m\b", CanonicalEventCode.CPI_MOM),
    (r"(?i)\bcpi\b.*\by/?y\b", CanonicalEventCode.CPI_YOY),
    (r"(?i)\bcore pce\b", CanonicalEventCode.CORE_PCE_PRICE_INDEX_MOM),
    (r"(?i)\bppi\b.*\bm/?m\b", CanonicalEventCode.PPI_MOM),
    (r"(?i)\bfed(eral reserve)? interest rate decision\b|\bfomc statement\b|\bfed funds rate\b", CanonicalEventCode.FOMC_RATE_DECISION),
    (r"(?i)\bfomc press conference\b|\bfed chair.*press conference\b", CanonicalEventCode.FED_CHAIR_PRESS_CONFERENCE),
    (r"(?i)\bfomc meeting minutes\b", CanonicalEventCode.FOMC_MINUTES),
    (r"(?i)\bgdp\b.*\b(advance|preliminary|q/?q)\b", CanonicalEventCode.GDP_QOQ_ADVANCE),
    (r"(?i)\bism manufacturing\b", CanonicalEventCode.ISM_MANUFACTURING_PMI),
    (r"(?i)\bism (services|non-manufacturing)\b", CanonicalEventCode.ISM_SERVICES_PMI),
    (r"(?i)\bretail sales\b", CanonicalEventCode.RETAIL_SALES_MOM),
]


def normalize_event_code(event_name: str, impact: ImpactSeverity = ImpactSeverity.HIGH) -> str:
    """
    Deterministically maps human-readable release titles to standardized CanonicalEventCode.
    If no pattern matches, returns a descriptive or generic code.
    """
    for pattern, code in EVENT_TITLE_PATTERNS:
        if re.search(pattern, event_name):
            return code.value

    # Fallback to normalized slug or generic code
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", event_name.strip()).upper().strip("_")
    if cleaned:
        return cleaned[:80]
    return f"GENERIC_{impact.value}_IMPACT"


@dataclass(frozen=True)
class NormalizedCalendarEvent:
    """
    Normalized, validated point-in-time economic event ready for durable persistence.
    All timestamps MUST be timezone-aware UTC.
    """
    provider_event_id: str
    provider_name: str
    event_name: str
    canonical_event_code: str
    currency: str
    impact_severity: ImpactSeverity
    scheduled_at_utc: datetime
    country: str = "US"
    event_status: EventStatus = EventStatus.SCHEDULED
    actual_value: Optional[str] = None
    forecast_value: Optional[str] = None
    previous_value: Optional[str] = None
    source_url: Optional[str] = None
    source_timezone: Optional[str] = None
    source_published_at: Optional[datetime] = None
    ingested_at: Optional[datetime] = None
    raw_payload: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        # Validate timezone awareness
        if self.scheduled_at_utc.tzinfo is None:
            raise ValueError(f"scheduled_at_utc must be timezone-aware: {self.scheduled_at_utc}")

        if self.source_published_at and self.source_published_at.tzinfo is None:
            raise ValueError(f"source_published_at must be timezone-aware: {self.source_published_at}")

        if self.ingested_at and self.ingested_at.tzinfo is None:
            raise ValueError(f"ingested_at must be timezone-aware: {self.ingested_at}")

        # Validate Currency code
        if not re.match(r"^[A-Z]{3}$", self.currency.upper()):
            raise ValueError(f"Invalid currency code: '{self.currency}'")

    @property
    def canonical_event_id(self) -> str:
        """Deterministic canonical event identity: {currency}_{event_code}_{scheduled_iso}"""
        ts_str = self.scheduled_at_utc.strftime("%Y%m%d_%H%M")
        return f"{self.currency.upper()}_{self.canonical_event_code}_{ts_str}"
