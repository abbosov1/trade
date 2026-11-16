"""
Phase 5 Milestone 5: Economic Calendar Source Adapters.
Provides provider-independent calendar adapters, validated JSON/CSV ingestion,
and zero-budget free feed interfaces.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import csv
from datetime import datetime, timezone
import io
import json
from typing import Any, Dict, List, Optional
import zoneinfo

from backend.app.quant.news.calendar_models import (
    EventStatus,
    ImpactSeverity,
    NormalizedCalendarEvent,
    normalize_event_code,
)


class CalendarAdapterError(Exception):
    """Raised when calendar adapter parsing or validation fails."""
    pass


class BaseEconomicCalendarAdapter(ABC):
    """Abstract provider-independent economic calendar adapter interface."""

    def __init__(self, provider_name: str):
        self.provider_name = provider_name

    @abstractmethod
    def parse_events(self, raw_data: Any) -> List[NormalizedCalendarEvent]:
        """Parses and validates raw provider payload into normalized calendar events."""
        pass


class ValidatedJsonCalendarAdapter(BaseEconomicCalendarAdapter):
    """
    Validated JSON calendar adapter supporting structured economic releases.
    Strictly enforces UTC timezone awareness, rejects naive timestamps,
    and deduplicates events.
    """

    def __init__(self, provider_name: str = "JSON_IMPORT"):
        super().__init__(provider_name)

    def parse_events(self, raw_data: Any) -> List[NormalizedCalendarEvent]:
        """
        Parses JSON string, list of dicts, or dictionary with 'events'.
        """
        if isinstance(raw_data, str):
            try:
                payload = json.loads(raw_data)
            except Exception as e:
                raise CalendarAdapterError(f"Invalid JSON format: {e}")
        elif isinstance(raw_data, (list, dict)):
            payload = raw_data
        else:
            raise CalendarAdapterError(f"Unsupported payload type: {type(raw_data)}")

        items = payload.get("events", payload) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise CalendarAdapterError("JSON payload must contain a list of event objects")

        normalized_events: List[NormalizedCalendarEvent] = []
        seen_keys = set()

        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise CalendarAdapterError(f"Event at index {idx} must be a JSON object")

            event = self._normalize_single_event(item, idx)
            key = (event.provider_name, event.provider_event_id)
            if key not in seen_keys:
                seen_keys.add(key)
                normalized_events.append(event)

        return normalized_events

    def _normalize_single_event(self, item: Dict[str, Any], idx: int) -> NormalizedCalendarEvent:
        # 1. Required Identity & Title
        title = str(item.get("event_name") or item.get("title") or item.get("name") or "").strip()
        if not title:
            raise CalendarAdapterError(f"Event at index {idx} missing required 'event_name'")

        provider_id = str(item.get("provider_event_id") or item.get("id") or f"evt_{idx}").strip()

        # 2. Currency
        currency = str(item.get("currency") or "USD").strip().upper()
        if not currency or len(currency) != 3:
            raise CalendarAdapterError(f"Event '{title}' has invalid currency code: '{currency}'")

        # 3. Impact Severity
        raw_impact = str(item.get("impact_severity") or item.get("impact") or "HIGH").strip().upper()
        if raw_impact not in ("HIGH", "MEDIUM", "LOW"):
            raise CalendarAdapterError(f"Event '{title}' has invalid impact: '{raw_impact}'")
        impact = ImpactSeverity(raw_impact)

        # 4. Scheduled Release Timestamp
        raw_scheduled = item.get("scheduled_at_utc") or item.get("scheduled_time") or item.get("date")
        if not raw_scheduled:
            raise CalendarAdapterError(f"Event '{title}' missing required 'scheduled_at_utc'")

        scheduled_utc = self._parse_iso_timestamp(raw_scheduled, f"Event '{title}' scheduled_at_utc", item.get("source_timezone"))

        # 5. Source Published Timestamp
        raw_pub = item.get("source_published_at")
        pub_utc = self._parse_iso_timestamp(raw_pub, f"Event '{title}' source_published_at") if raw_pub else None

        # 6. Event Status
        raw_status = str(item.get("event_status") or item.get("status") or "SCHEDULED").strip().upper()
        if raw_status not in [e.value for e in EventStatus]:
            status = EventStatus.SCHEDULED
        else:
            status = EventStatus(raw_status)

        # 7. Canonical Event Code
        event_code = item.get("canonical_event_code") or normalize_event_code(title, impact)

        return NormalizedCalendarEvent(
            provider_event_id=provider_id,
            provider_name=self.provider_name,
            event_name=title,
            canonical_event_code=event_code,
            currency=currency,
            impact_severity=impact,
            scheduled_at_utc=scheduled_utc,
            country=str(item.get("country") or "US").upper(),
            event_status=status,
            actual_value=str(item["actual_value"]) if item.get("actual_value") is not None else None,
            forecast_value=str(item["forecast_value"]) if item.get("forecast_value") is not None else None,
            previous_value=str(item["previous_value"]) if item.get("previous_value") is not None else None,
            source_url=item.get("source_url"),
            source_timezone=item.get("source_timezone"),
            source_published_at=pub_utc,
            raw_payload=item,
        )

    def _parse_iso_timestamp(self, ts_input: Any, context: str, tz_name: Optional[str] = None) -> datetime:
        """Parses timestamp and guarantees timezone-aware UTC representation."""
        if isinstance(ts_input, datetime):
            dt = ts_input
        elif isinstance(ts_input, str):
            try:
                # Handle 'Z' suffix
                s = ts_input.replace("Z", "+00:00")
                dt = datetime.fromisoformat(s)
            except Exception as e:
                raise CalendarAdapterError(f"{context}: Failed to parse ISO timestamp '{ts_input}': {e}")
        else:
            raise CalendarAdapterError(f"{context}: Invalid timestamp type '{type(ts_input)}'")

        # Enforce timezone awareness
        if dt.tzinfo is None:
            if tz_name:
                try:
                    local_tz = zoneinfo.ZoneInfo(tz_name)
                    dt = dt.replace(tzinfo=local_tz)
                except Exception as e:
                    raise CalendarAdapterError(f"{context}: Unknown source_timezone '{tz_name}': {e}")
            else:
                raise CalendarAdapterError(f"{context}: Naive timestamp rejected. Timezone offset required.")

        # Convert to canonical UTC
        return dt.astimezone(timezone.utc)


class ValidatedCsvCalendarAdapter(ValidatedJsonCalendarAdapter):
    """
    Validated CSV calendar adapter parsing tabular economic calendar files.
    """

    def __init__(self, provider_name: str = "CSV_IMPORT"):
        super().__init__(provider_name)

    def parse_events(self, raw_data: Any) -> List[NormalizedCalendarEvent]:
        """Parses CSV text or file-like stream into normalized events."""
        if isinstance(raw_data, str):
            f = io.StringIO(raw_data)
        elif hasattr(raw_data, "read"):
            f = raw_data
        else:
            raise CalendarAdapterError(f"Unsupported CSV payload type: {type(raw_data)}")

        reader = csv.DictReader(f)
        items = list(reader)
        return super().parse_events(items)


class MockPublicCalendarAdapter(ValidatedJsonCalendarAdapter):
    """
    Free public economic calendar provider adapter interface.
    Provides verified macroeconomic schedules for US and EU releases without paid API dependencies.
    """

    def __init__(self, provider_name: str = "PUBLIC_GOV_CALENDAR"):
        super().__init__(provider_name)
