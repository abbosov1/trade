"""
Shared Execution Timing and Causal Timestamp Contract Engine (Phase 12.6.1).

Centralizes deterministic decision-to-entry timing selection, signal availability latency,
and session-close liquidation rules shared between InstitutionalBacktester and TripleBarrierLabeler.

Contract Specifications:
1. M5 feature candles are right-labeled at completion boundary t_decision.
2. M1 quote bars are left-labeled at interval_start boundary.
3. Signal availability is t_avail = t_decision + latency_ms (causal model inference delay).
4. Entry occurs at the first eligible M1 interval-start boundary at or after t_avail.
   For t_decision = 10:05:00 and latency_ms = 100ms, t_avail = 10:05:00.100.
   Because 10:05:00 open quote predates t_avail, the first eligible M1 bar is 10:06:00.
5. All decision timestamps must be timezone-aware (UTC). Naive timestamps strictly fail closed.
"""

from datetime import datetime
from typing import Any, List, Optional, Tuple, Union
import numpy as np
import pandas as pd


class TimingContractError(ValueError):
    """Base error for execution timing contract violations."""
    pass


class TimezoneValidationError(TimingContractError):
    """Raised when a timestamp is timezone-naive or fails timezone validation."""
    pass


class UnalignedQuoteError(TimingContractError):
    """Raised when M1 quote timestamps are missing, unaligned, non-monotonic, or duplicated."""
    pass


def validate_decision_timestamp(decision_ts: Union[pd.Timestamp, datetime, str]) -> pd.Timestamp:
    """
    Validates that decision_ts is a timezone-aware timestamp and normalizes it to UTC.
    Fails closed on timezone-naive timestamps or invalid formats.
    """
    if isinstance(decision_ts, str):
        try:
            ts = pd.to_datetime(decision_ts)
        except Exception as e:
            raise TimezoneValidationError(f"Invalid timestamp string '{decision_ts}': {e}")
    elif isinstance(decision_ts, (pd.Timestamp, datetime)):
        ts = pd.Timestamp(decision_ts)
    else:
        raise TypeError(f"Expected pd.Timestamp, datetime, or ISO string, got {type(decision_ts)}")

    if ts.tzinfo is None or ts.tz is None:
        raise TimezoneValidationError(
            f"CRITICAL TIMING CONTRACT VIOLATION: decision_ts '{decision_ts}' is timezone-naive. "
            "All decision timestamps must be explicitly timezone-aware (UTC). "
            "Silent timezone assumption is strictly prohibited."
        )

    return ts.tz_convert("UTC")


def compute_signal_availability(
    decision_ts: Union[pd.Timestamp, datetime, str],
    latency_ms: int = 100,
) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """
    Computes signal availability timestamp and the target eligible M1 interval start.

    Args:
        decision_ts: Timezone-aware M5 candle close boundary.
        latency_ms: Decision processing latency in milliseconds (must be >= 0).

    Returns:
        (t_avail_utc, t_target_entry_utc)
    """
    if latency_ms < 0:
        raise TimingContractError(f"latency_ms cannot be negative, got {latency_ms}")

    t_dec_utc = validate_decision_timestamp(decision_ts)
    t_avail_utc = t_dec_utc + pd.Timedelta(milliseconds=latency_ms)

    # First eligible discrete minute boundary at or after t_avail
    t_target_entry_utc = t_avail_utc.ceil("min")
    return t_avail_utc, t_target_entry_utc


def resolve_first_eligible_m1_entry(
    decision_ts: Union[pd.Timestamp, datetime, str],
    m1_timestamps: Union[np.ndarray, pd.Series, pd.DatetimeIndex, List[Any]],
    latency_ms: int = 100,
) -> Tuple[Optional[int], pd.Timestamp, pd.Timestamp]:
    """
    Deterministically resolves the first eligible M1 entry row index from a quote series.

    Enforces:
    1. Timezone-aware UTC normalization.
    2. Exact signal availability calculation: t_avail = t_decision + latency_ms.
    3. Minute-boundary ceiling for discrete M1 interval start.
    4. Strict quote timestamp ordering and uniqueness.
    5. Exact timestamp alignment (returns None if target quote is missing).

    Args:
        decision_ts: Timezone-aware decision timestamp.
        m1_timestamps: Series, array, or index of M1 interval-start timestamps.
        latency_ms: Decision processing latency in milliseconds.

    Returns:
        (eligible_index, t_avail_utc, t_target_entry_utc)
        where eligible_index is int if exact quote exists, or None if quote is missing.
    """
    t_avail_utc, t_target_entry_utc = compute_signal_availability(decision_ts, latency_ms)

    # Convert m1_timestamps to numpy datetime64[us] array for high-performance exact lookup
    if isinstance(m1_timestamps, np.ndarray):
        if m1_timestamps.dtype == np.dtype("datetime64[us]"):
            ts_us_arr = m1_timestamps
        elif np.issubdtype(m1_timestamps.dtype, np.datetime64):
            ts_us_arr = m1_timestamps.astype("datetime64[us]")
        else:
            raise TypeError(f"Unsupported numpy dtype '{m1_timestamps.dtype}' for m1_timestamps")
    elif isinstance(m1_timestamps, (pd.Series, pd.DatetimeIndex)):
        # Normalize pandas DatetimeIndex/Series to UTC then strip timezone to datetime64[us]
        if m1_timestamps.tz is None:
            # Check if all elements are naive
            raise TimezoneValidationError("m1_timestamps in pandas series/index must be timezone-aware UTC")
        ts_us_arr = m1_timestamps.tz_convert("UTC").tz_localize(None).to_numpy(dtype="datetime64[us]")
    elif isinstance(m1_timestamps, list):
        if len(m1_timestamps) == 0:
            return None, t_avail_utc, t_target_entry_utc
        first_el = m1_timestamps[0]
        if isinstance(first_el, (pd.Timestamp, datetime)):
            for el in m1_timestamps:
                if el.tzinfo is None:
                    raise TimezoneValidationError("m1_timestamps list contains timezone-naive timestamps")
            dt_idx = pd.DatetimeIndex([el for el in m1_timestamps]).tz_convert("UTC").tz_localize(None)
            ts_us_arr = dt_idx.to_numpy(dtype="datetime64[us]")
        elif isinstance(first_el, np.datetime64):
            ts_us_arr = np.array(m1_timestamps, dtype="datetime64[us]")
        else:
            raise TypeError(f"Unsupported timestamp element type in list: {type(first_el)}")
    else:
        raise TypeError(f"Unsupported m1_timestamps type '{type(m1_timestamps)}'")

    n_bars = len(ts_us_arr)
    if n_bars == 0:
        return None, t_avail_utc, t_target_entry_utc

    # Strict monotonicity and uniqueness check
    if n_bars > 1:
        diffs = ts_us_arr[1:] - ts_us_arr[:-1]
        zero_val = np.timedelta64(0, "us")
        if np.any(diffs <= zero_val):
            # Check whether duplicate or out of order
            if np.any(diffs == zero_val):
                raise UnalignedQuoteError("CRITICAL: Duplicate timestamps detected in M1 quotes.")
            else:
                raise UnalignedQuoteError("CRITICAL: Out-of-order timestamps detected in M1 quotes.")

    # Target timestamp in datetime64[us]
    t_target_us = np.datetime64(t_target_entry_utc.tz_localize(None), "us")

    idx = int(np.searchsorted(ts_us_arr, t_target_us))
    if idx >= n_bars or ts_us_arr[idx] != t_target_us:
        # Quote missing at exact target boundary (e.g. gap, weekend, holiday)
        return None, t_avail_utc, t_target_entry_utc

    return idx, t_avail_utc, t_target_entry_utc


def is_friday_ny_pre_close(ts: Union[pd.Timestamp, datetime, np.datetime64]) -> bool:
    """
    Checks if timestamp falls within Friday pre-close liquidation window (16:55+ America/New_York local time).
    Properly adjusts for US Daylight Saving Time (EDT vs EST).
    """
    if isinstance(ts, np.datetime64):
        dt_ny = pd.Timestamp(ts, tz="UTC").tz_convert("America/New_York")
    elif isinstance(ts, (pd.Timestamp, datetime)):
        if ts.tzinfo is None:
            raise TimezoneValidationError("Timestamp must be timezone-aware for Friday pre-close check.")
        dt_ny = pd.Timestamp(ts).tz_convert("America/New_York")
    else:
        raise TypeError(f"Unsupported timestamp type '{type(ts)}'")

    return dt_ny.weekday() == 4 and dt_ny.hour == 16 and dt_ny.minute >= 55
