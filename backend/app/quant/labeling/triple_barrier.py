"""
Institutional Triple-Barrier Labeling Engine for XAU/USD Gold.

Implements rigorous, mutually exclusive three-class labeling with:
1. Strict execution timing: t_entry >= t_avail > t_decision (causal, anti-lookahead, synchronized with backtester).
2. True executable Bid/Ask pricing (Long enters at Open Ask, exits at Bid; Short enters at Open Bid, exits at Ask).
3. Causal intrabar evaluation: movements evaluated after the bar open, eliminating retroactive lookahead.
4. Genuine directional Bid/Ask OHLC (fails closed if directional quotes missing).
5. Synchronized session-gap liquidation (>900s) and Friday 16:55 NY close liquidation.
6. Conservative intrabar collision resolution (stop-loss hit first).
7. Full auditable record of both long and short paths for every eligible bar.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import logging
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.quant.models.cost_model import ExecutionCostModel, COST_SCENARIOS
from backend.app.quant.timing import (
    TimingContractError,
    TimezoneValidationError,
    UnalignedQuoteError,
    is_friday_ny_pre_close,
    resolve_first_eligible_m1_entry,
    validate_decision_timestamp,
)

logger = logging.getLogger("quant.triple_barrier")


@dataclass
class TripleBarrierConfig:
    """Configuration for institutional triple-barrier labeling."""
    tp_multiplier: float = 2.2                # 2.2 * ATR_14
    sl_multiplier: float = 1.2                # 1.2 * ATR_14
    vertical_horizon_bars: int = 16           # 16 M5 bars = 80 minutes
    vertical_horizon_minutes: int = 80        # 80 M1 bars
    latency_ms: int = 100                     # Causal decision processing latency in ms (t_avail = t_decision + latency_ms; fills at first eligible M1 bar at or after t_avail)
    cost_scenario: str = "conservative_spot_gold"
    net_profit_threshold_usd: float = 0.0     # Minimum net USD/oz profit hurdle
    dataset_version: str = "1.0.0"
    feature_version: str = "1.0.0"
    label_version: str = "1.0.0"


class TripleBarrierLabeler:
    """
    Executes triple-barrier path simulation and mutually exclusive 3-class labeling.
    Synchronized with InstitutionalBacktester causal execution contract.
    """

    def __init__(self, config: Optional[TripleBarrierConfig] = None):
        self.config = config or TripleBarrierConfig()
        self.cost_model = COST_SCENARIOS.get(
            self.config.cost_scenario,
            COST_SCENARIOS["conservative_spot_gold"]
        )

    def label_dataset(
        self,
        df_features_m5: pd.DataFrame,
        df_m1: pd.DataFrame
    ) -> pd.DataFrame:
        """
        Label every M5 feature observation using future M1 high-resolution price action.
        """
        logger.info(f"Starting Triple-Barrier Labeling on {len(df_features_m5)} M5 observations...")

        # 1. Validate and extract genuine directional Bid/Ask OHLC series
        if "bid_open" in df_m1.columns:
            m1_open_bid = df_m1["bid_open"].to_numpy(dtype=np.float64)
            m1_high_bid = df_m1["bid_high"].to_numpy(dtype=np.float64)
            m1_low_bid = df_m1["bid_low"].to_numpy(dtype=np.float64)
            m1_close_bid = df_m1["bid_close"].to_numpy(dtype=np.float64)
            m1_open_ask = df_m1["ask_open"].to_numpy(dtype=np.float64)
            m1_high_ask = df_m1["ask_high"].to_numpy(dtype=np.float64)
            m1_low_ask = df_m1["ask_low"].to_numpy(dtype=np.float64)
            m1_close_ask = df_m1["ask_close"].to_numpy(dtype=np.float64)
        elif "open_bid" in df_m1.columns:
            m1_open_bid = df_m1["open_bid"].to_numpy(dtype=np.float64)
            m1_high_bid = df_m1["high_bid"].to_numpy(dtype=np.float64)
            m1_low_bid = df_m1["low_bid"].to_numpy(dtype=np.float64)
            m1_close_bid = df_m1["close_bid"].to_numpy(dtype=np.float64)
            m1_open_ask = df_m1["open_ask"].to_numpy(dtype=np.float64)
            m1_high_ask = df_m1["high_ask"].to_numpy(dtype=np.float64)
            m1_low_ask = df_m1["low_ask"].to_numpy(dtype=np.float64)
            m1_close_ask = df_m1["close_ask"].to_numpy(dtype=np.float64)
        else:
            raise KeyError(
                "CRITICAL: df_m1 is missing genuine directional Bid/Ask OHLC series. "
                "Expected columns (bid_open/open_bid, bid_high/high_bid, etc.). "
                "Reconstructing directional quotes from synthetic mid prices or spread is strictly prohibited."
            )

        n_m1 = len(m1_open_bid)
        if n_m1 == 0:
            raise ValueError("df_m1 cannot be empty (0 rows).")

        # Finite checks on directional quotes
        for name, arr in [
            ("open_bid", m1_open_bid), ("high_bid", m1_high_bid), ("low_bid", m1_low_bid), ("close_bid", m1_close_bid),
            ("open_ask", m1_open_ask), ("high_ask", m1_high_ask), ("low_ask", m1_low_ask), ("close_ask", m1_close_ask),
        ]:
            if np.isnan(arr).any() or np.isinf(arr).any():
                raise ValueError(f"CRITICAL: Array '{name}' contains non-finite values (NaN or Inf).")
            if (arr <= 0.0).any():
                raise ValueError(f"CRITICAL: Array '{name}' contains non-positive values.")

        # 2. Extract and validate M1 quote timestamps
        ts_col = "interval_start" if "interval_start" in df_m1.columns else "timestamp"
        if ts_col not in df_m1.columns:
            raise KeyError("df_m1 is missing timestamp column ('timestamp' or 'interval_start').")

        m1_ts_raw = df_m1[ts_col]
        if hasattr(m1_ts_raw, "dt"):
            if m1_ts_raw.dt.tz is None:
                raise TimezoneValidationError("df_m1 timestamps must be timezone-aware UTC.")
            m1_ts_us = m1_ts_raw.dt.tz_convert("UTC").dt.tz_localize(None).to_numpy(dtype="datetime64[us]")
        else:
            first_ts = m1_ts_raw.iloc[0] if hasattr(m1_ts_raw, "iloc") else m1_ts_raw[0]
            if isinstance(first_ts, (pd.Timestamp, datetime)) and first_ts.tzinfo is None:
                raise TimezoneValidationError("df_m1 timestamps must be timezone-aware UTC.")
            dt_idx = pd.to_datetime(m1_ts_raw)
            if dt_idx.tz is None:
                raise TimezoneValidationError("df_m1 timestamps must be timezone-aware UTC.")
            m1_ts_us = dt_idx.tz_convert("UTC").tz_localize(None).to_numpy(dtype="datetime64[us]")

        # Validate strictly monotonic ordering and uniqueness
        if n_m1 > 1:
            diffs = m1_ts_us[1:] - m1_ts_us[:-1]
            zero_val = np.timedelta64(0, "us")
            if np.any(diffs <= zero_val):
                if np.any(diffs == zero_val):
                    raise UnalignedQuoteError("CRITICAL: Duplicate timestamps detected in df_m1.")
                else:
                    raise UnalignedQuoteError("CRITICAL: Out-of-order timestamps detected in df_m1.")

        # Output columns collection
        records: List[Dict[str, Any]] = []

        m5_timestamps = df_features_m5["timestamp"].tolist()
        atr_series = df_features_m5["atr_14"].to_numpy(dtype=np.float64)
        warmup_flags = df_features_m5["is_warmup"].to_numpy(dtype=np.int32) if "is_warmup" in df_features_m5.columns else np.zeros(len(df_features_m5), dtype=np.int32)

        for i, t_decision in enumerate(m5_timestamps):
            t_decision_utc = validate_decision_timestamp(t_decision)
            atr_val = atr_series[i]
            is_warm = (warmup_flags[i] == 1) or np.isnan(atr_val) or (atr_val <= 0.0)

            # Causal deterministic entry resolution via shared timing contract
            entry_m1_idx, t_avail, t_entry = resolve_first_eligible_m1_entry(
                decision_ts=t_decision_utc,
                m1_timestamps=m1_ts_us,
                latency_ms=self.config.latency_ms,
            )

            # Edge case: Warmup period or missing entry quote (e.g., weekend break)
            if is_warm or entry_m1_idx is None:
                records.append({
                    "decision_timestamp": str(t_decision_utc),
                    "feature_available_at": str(t_avail),
                    "entry_timestamp": str(t_entry),
                    "entry_price": np.nan,
                    "exit_timestamp": None,
                    "exit_price": np.nan,
                    "long_entry_price": np.nan,
                    "long_exit_price": np.nan,
                    "short_entry_price": np.nan,
                    "short_exit_price": np.nan,
                    "long_net_pnl": np.nan,
                    "short_net_pnl": np.nan,
                    "long_net_pnl_ideal": np.nan,
                    "short_net_pnl_ideal": np.nan,
                    "label_ideal": 0,
                    "label_spread_only": 0,
                    "long_net_pnl_baseline": np.nan,
                    "short_net_pnl_baseline": np.nan,
                    "label_baseline": 0,
                    "long_net_pnl_stress": np.nan,
                    "short_net_pnl_stress": np.nan,
                    "label_stress": 0,
                    "label": 0,
                    "label_status": "WARMUP_OR_UNAVAILABLE" if is_warm else "ENTRY_UNAVAILABLE",
                    "barrier_hit": "NONE",
                    "long_barrier_hit": "NONE",
                    "short_barrier_hit": "NONE",
                    "long_collision": False,
                    "short_collision": False,
                    "is_collision": False,
                    "collision_resolved_by": "NONE",
                    "holding_duration_minutes": 0,
                    "event_end_timestamp": None,
                    "execution_cost_model": self.cost_model.name,
                    "dataset_version": self.config.dataset_version,
                    "feature_version": self.config.feature_version,
                    "label_version": self.config.label_version,
                })
                continue

            # 1. Entry Prices: Executable OPEN quotes
            long_entry = float(m1_open_ask[entry_m1_idx])
            short_entry = float(m1_open_bid[entry_m1_idx])

            # 2. Barrier Definitions
            tp_long = long_entry + (self.config.tp_multiplier * atr_val)
            sl_long = long_entry - (self.config.sl_multiplier * atr_val)

            tp_short = short_entry - (self.config.tp_multiplier * atr_val)
            sl_short = short_entry + (self.config.sl_multiplier * atr_val)

            max_steps = min(self.config.vertical_horizon_minutes, n_m1 - entry_m1_idx)

            # Evaluate LONG Path
            long_hit = "VERTICAL_EXPIRY"
            long_exit_p = float(m1_close_bid[entry_m1_idx + max_steps - 1])
            long_exit_idx = entry_m1_idx + max_steps - 1
            long_holding_mins = max_steps
            long_collision = False

            for k in range(max_steps):
                cur_idx = entry_m1_idx + k

                # A. Intraday / weekend session gap (> 900s) -> liquidate at open quote after gap
                if k > 0:
                    gap_sec = (m1_ts_us[cur_idx] - m1_ts_us[cur_idx - 1]).astype("timedelta64[s]").astype(int)
                    if gap_sec > 900:
                        long_exit_p = float(m1_open_bid[cur_idx])
                        long_exit_idx = cur_idx
                        long_holding_mins = k + 1
                        long_hit = "SESSION_GAP_EXPIRY"
                        break

                # B. Friday pre-close liquidation (16:55+ NY time)
                if is_friday_ny_pre_close(m1_ts_us[cur_idx]):
                    long_exit_p = float(m1_close_bid[cur_idx])
                    long_exit_idx = cur_idx
                    long_holding_mins = k + 1
                    long_hit = "SESSION_GAP_EXPIRY"
                    break

                # C. Adverse gap-through-stop on open
                if m1_open_bid[cur_idx] <= sl_long:
                    long_exit_p = float(m1_open_bid[cur_idx])
                    long_exit_idx = cur_idx
                    long_holding_mins = k + 1
                    long_hit = "LOWER_STOP_LOSS"
                    break

                # D. Intrabar Bid Extremes
                h_bid = float(m1_high_bid[cur_idx])
                l_bid = float(m1_low_bid[cur_idx])

                hit_tp = (h_bid >= tp_long)
                hit_sl = (l_bid <= sl_long)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    long_hit = "LOWER_STOP_LOSS"
                    long_exit_p = sl_long
                    long_exit_idx = cur_idx
                    long_holding_mins = k + 1
                    long_collision = True
                    break
                elif hit_sl:
                    long_hit = "LOWER_STOP_LOSS"
                    long_exit_p = sl_long
                    long_exit_idx = cur_idx
                    long_holding_mins = k + 1
                    break
                elif hit_tp:
                    long_hit = "UPPER_TAKE_PROFIT"
                    long_exit_p = tp_long
                    long_exit_idx = cur_idx
                    long_holding_mins = k + 1
                    break

            # Evaluate SHORT Path
            short_hit = "VERTICAL_EXPIRY"
            short_exit_p = float(m1_close_ask[entry_m1_idx + max_steps - 1])
            short_exit_idx = entry_m1_idx + max_steps - 1
            short_holding_mins = max_steps
            short_collision = False

            for k in range(max_steps):
                cur_idx = entry_m1_idx + k

                # A. Intraday / weekend session gap (> 900s) -> liquidate at open quote after gap
                if k > 0:
                    gap_sec = (m1_ts_us[cur_idx] - m1_ts_us[cur_idx - 1]).astype("timedelta64[s]").astype(int)
                    if gap_sec > 900:
                        short_exit_p = float(m1_open_ask[cur_idx])
                        short_exit_idx = cur_idx
                        short_holding_mins = k + 1
                        short_hit = "SESSION_GAP_EXPIRY"
                        break

                # B. Friday pre-close liquidation (16:55+ NY time)
                if is_friday_ny_pre_close(m1_ts_us[cur_idx]):
                    short_exit_p = float(m1_close_ask[cur_idx])
                    short_exit_idx = cur_idx
                    short_holding_mins = k + 1
                    short_hit = "SESSION_GAP_EXPIRY"
                    break

                # C. Adverse gap-through-stop on open
                if m1_open_ask[cur_idx] >= sl_short:
                    short_exit_p = float(m1_open_ask[cur_idx])
                    short_exit_idx = cur_idx
                    short_holding_mins = k + 1
                    short_hit = "UPPER_STOP_LOSS"
                    break

                # D. Intrabar Ask Extremes
                h_ask = float(m1_high_ask[cur_idx])
                l_ask = float(m1_low_ask[cur_idx])

                hit_tp = (l_ask <= tp_short)
                hit_sl = (h_ask >= sl_short)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    short_hit = "UPPER_STOP_LOSS"
                    short_exit_p = sl_short
                    short_exit_idx = cur_idx
                    short_holding_mins = k + 1
                    short_collision = True
                    break
                elif hit_sl:
                    short_hit = "UPPER_STOP_LOSS"
                    short_exit_p = sl_short
                    short_exit_idx = cur_idx
                    short_holding_mins = k + 1
                    break
                elif hit_tp:
                    short_hit = "LOWER_TAKE_PROFIT"
                    short_exit_p = tp_short
                    short_exit_idx = cur_idx
                    short_holding_mins = k + 1
                    break

            # Calculate Net Realized PnL (accounting for commission + slippage)
            long_net_pnl = self.cost_model.calculate_net_pnl("BUY", long_entry, long_exit_p)
            short_net_pnl = self.cost_model.calculate_net_pnl("SELL", short_entry, short_exit_p)

            # Mutually Exclusive 3-Class Decision Policy Threshold
            threshold = self.config.net_profit_threshold_usd

            # Experimental Cost Scenarios Sensitivity Calculation
            cost_ideal = COST_SCENARIOS.get("zero_cost_spread_only", COST_SCENARIOS["zero_cost_ideal"])
            cost_baseline = COST_SCENARIOS["baseline_ecn"]
            cost_stress = COST_SCENARIOS["stress_test_extreme"]

            long_pnl_ideal = cost_ideal.calculate_net_pnl("BUY", long_entry, long_exit_p)
            short_pnl_ideal = cost_ideal.calculate_net_pnl("SELL", short_entry, short_exit_p)
            label_ideal = 1 if (long_pnl_ideal > threshold and short_pnl_ideal <= threshold) else (-1 if (short_pnl_ideal > threshold and long_pnl_ideal <= threshold) else 0)

            long_pnl_baseline = cost_baseline.calculate_net_pnl("BUY", long_entry, long_exit_p)
            short_pnl_baseline = cost_baseline.calculate_net_pnl("SELL", short_entry, short_exit_p)
            label_baseline = 1 if (long_pnl_baseline > threshold and short_pnl_baseline <= threshold) else (-1 if (short_pnl_baseline > threshold and long_pnl_baseline <= threshold) else 0)

            long_pnl_stress = cost_stress.calculate_net_pnl("BUY", long_entry, long_exit_p)
            short_pnl_stress = cost_stress.calculate_net_pnl("SELL", short_entry, short_exit_p)
            label_stress = 1 if (long_pnl_stress > threshold and short_pnl_stress <= threshold) else (-1 if (short_pnl_stress > threshold and long_pnl_stress <= threshold) else 0)

            long_profitable = (long_net_pnl > threshold)
            short_profitable = (short_net_pnl > threshold)

            if long_profitable and not short_profitable:
                label = 1  # BUY
                label_status = "HIT_TARGET" if "TAKE_PROFIT" in long_hit else "VALID"
                primary_entry_p = long_entry
                primary_exit_p = long_exit_p
                primary_hit = long_hit
                primary_exit_ts = str(pd.Timestamp(m1_ts_us[long_exit_idx], tz="UTC"))
                primary_holding = long_holding_mins
            elif short_profitable and not long_profitable:
                label = -1  # SELL
                label_status = "HIT_TARGET" if "TAKE_PROFIT" in short_hit else "VALID"
                primary_entry_p = short_entry
                primary_exit_p = short_exit_p
                primary_hit = short_hit
                primary_exit_ts = str(pd.Timestamp(m1_ts_us[short_exit_idx], tz="UTC"))
                primary_holding = short_holding_mins
            else:
                label = 0  # WAIT
                if long_profitable and short_profitable:
                    label_status = "CONFLICTING"
                elif "STOP_LOSS" in long_hit and "STOP_LOSS" in short_hit:
                    label_status = "STOPPED_OUT"
                else:
                    label_status = "EXPIRED"
                primary_entry_p = long_entry
                primary_exit_p = long_exit_p
                primary_hit = "NO_EDGE"
                exit_idx = max(long_exit_idx, short_exit_idx)
                primary_exit_ts = str(pd.Timestamp(m1_ts_us[exit_idx], tz="UTC"))
                primary_holding = max(long_holding_mins, short_holding_mins)

            is_col = (long_collision or short_collision)
            records.append({
                "decision_timestamp": str(t_decision_utc),
                "feature_available_at": str(t_avail),
                "entry_timestamp": str(t_entry),
                "entry_price": round(primary_entry_p, 3),
                "exit_timestamp": primary_exit_ts,
                "exit_price": round(primary_exit_p, 3),
                "long_entry_price": round(long_entry, 3),
                "long_exit_price": round(long_exit_p, 3),
                "short_entry_price": round(short_entry, 3),
                "short_exit_price": round(short_exit_p, 3),
                "long_net_pnl": long_net_pnl,
                "short_net_pnl": short_net_pnl,
                "long_net_pnl_ideal": long_pnl_ideal,
                "short_net_pnl_ideal": short_pnl_ideal,
                "label_ideal": label_ideal,
                "label_spread_only": label_ideal,
                "long_net_pnl_baseline": long_pnl_baseline,
                "short_net_pnl_baseline": short_pnl_baseline,
                "label_baseline": label_baseline,
                "long_net_pnl_stress": long_pnl_stress,
                "short_net_pnl_stress": short_pnl_stress,
                "label_stress": label_stress,
                "label": label,
                "label_status": label_status,
                "barrier_hit": primary_hit,
                "long_barrier_hit": long_hit,
                "short_barrier_hit": short_hit,
                "long_collision": long_collision,
                "short_collision": short_collision,
                "is_collision": is_col,
                "collision_resolved_by": "STOP_LOSS_PRIORITY" if is_col else "NONE",
                "holding_duration_minutes": primary_holding,
                "event_end_timestamp": primary_exit_ts,
                "execution_cost_model": self.cost_model.name,
                "dataset_version": self.config.dataset_version,
                "feature_version": self.config.feature_version,
                "label_version": self.config.label_version,
            })

        df_labels = pd.DataFrame(records, index=df_features_m5.index)
        return pd.concat([df_features_m5, df_labels], axis=1)
