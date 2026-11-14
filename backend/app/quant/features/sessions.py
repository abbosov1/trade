from datetime import datetime, time
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo
import pandas as pd

# Standard financial market timezones
TZ_UTC = ZoneInfo("UTC")
TZ_LONDON = ZoneInfo("Europe/London")
TZ_NEW_YORK = ZoneInfo("America/New_York")


class GoldMarketSessionClassifier:
    """
    Timezone-aware market session and institutional gold fixing classifier.
    
    Dynamically accounts for Daylight Saving Time (DST) transitions across
    London (BST/GMT) and New York (EDT/EST) rather than hardcoding static UTC hours.
    """

    def __init__(self, broker_maintenance_window: Optional[Tuple[time, time]] = None):
        # Optional broker-specific daily maintenance window in UTC
        self.broker_maintenance_window = broker_maintenance_window

    def classify_timestamp(self, dt: datetime) -> Dict[str, Any]:
        """
        Classify a single UTC datetime into local session flags and fixing windows.
        """
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_UTC)
        else:
            dt = dt.astimezone(TZ_UTC)

        # Convert to local market financial centers
        dt_london = dt.astimezone(TZ_LONDON)
        dt_ny = dt.astimezone(TZ_NEW_YORK)

        weekday = dt.weekday()  # 0=Monday ... 4=Friday, 5=Saturday, 6=Sunday
        t_utc = dt.time()
        t_lon = dt_london.time()
        t_ny = dt_ny.time()

        # 1. Asian Physical Session: 00:00 to 07:00 UTC (Tokyo, Hong Kong, Singapore)
        is_asian = (time(0, 0) <= t_utc < time(7, 0)) and (weekday < 5)

        # 2. London Core Session: 08:00 to 16:30 local London time
        is_london = (time(8, 0) <= t_lon < time(16, 30)) and (weekday < 5)

        # 3. New York Core Session: 08:00 to 17:00 local New York time
        is_new_york = (time(8, 0) <= t_ny < time(17, 0)) and (weekday < 5)

        # 4. London / New York Overlap (Highest liquidity for Gold)
        is_overlap = is_london and is_new_york

        # 5. LBMA Gold Fixings (Critical institutional benchmark pricing windows)
        # Morning fixing: 10:30 local London time (window 10:25 - 10:45)
        is_lbma_am_fix = (time(10, 25) <= t_lon <= time(10, 45)) and (weekday < 5)
        # Afternoon fixing: 15:00 local London time (window 14:55 - 15:15)
        is_lbma_pm_fix = (time(14, 55) <= t_lon <= time(15, 15)) and (weekday < 5)

        # 6. Broker Maintenance / Rollover Break
        is_maintenance_break = False
        if self.broker_maintenance_window:
            start_b, end_b = self.broker_maintenance_window
            is_maintenance_break = (start_b <= t_utc < end_b)
        else:
            # CME / Interbank typical rollover break: 17:00 to 18:00 NY local time
            is_maintenance_break = (time(17, 0) <= t_ny < time(18, 0)) and (weekday < 5)

        # 7. Weekend closure: Friday 17:00 NY to Sunday 18:00 NY
        is_weekend_closed = (weekday == 5) or (weekday == 4 and t_ny >= time(17, 0)) or (weekday == 6 and t_ny < time(18, 0))

        # Primary descriptive label
        if is_weekend_closed:
            primary_session = "WEEKEND_CLOSED"
        elif is_maintenance_break:
            primary_session = "MAINTENANCE_ROLLOVER_BREAK"
        elif is_overlap:
            primary_session = "LONDON_NY_OVERLAP"
        elif is_london:
            primary_session = "LONDON_CORE"
        elif is_new_york:
            primary_session = "NEW_YORK_CORE"
        elif is_asian:
            primary_session = "ASIAN_CORE"
        else:
            primary_session = "OFF_PEAK_CONSOLIDATION"

        return {
            "session_name": primary_session,
            "is_asian": int(is_asian),
            "is_london": int(is_london),
            "is_new_york": int(is_new_york),
            "is_overlap": int(is_overlap),
            "is_lbma_am_fix": int(is_lbma_am_fix),
            "is_lbma_pm_fix": int(is_lbma_pm_fix),
            "is_maintenance_break": int(is_maintenance_break),
            "is_weekend_closed": int(is_weekend_closed),
            "day_of_week": weekday,
            "hour_utc": dt.hour,
            "hour_london": dt_london.hour,
            "hour_ny": dt_ny.hour
        }

    def add_session_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Vectorized addition of timezone-aware market session features to a DataFrame.
        Requires 'timestamp' column with UTC datetime.
        """
        if "timestamp" not in df.columns:
            raise ValueError("DataFrame must contain 'timestamp' column")

        # Map classify_timestamp row-wise or extract vectorized components
        records = [self.classify_timestamp(ts) for ts in df["timestamp"]]
        session_df = pd.DataFrame(records, index=df.index)
        return pd.concat([df, session_df], axis=1)
