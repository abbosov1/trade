"""
Institutional Triple-Barrier Labeling Engine for XAU/USD Gold.

Implements rigorous, mutually exclusive three-class labeling with:
1. Strict execution timing: t_entry > t_decision (causal, anti-lookahead).
2. True executable Bid/Ask pricing (Long enters at Ask, exits at Bid; Short enters at Bid, exits at Ask).
3. Realistic execution cost friction (no double-counting of spread).
4. Conservative intrabar collision resolution (stop-loss hit first).
5. Full auditable record of both long and short paths for every eligible bar.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import logging
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.quant.models.cost_model import ExecutionCostModel, COST_SCENARIOS

logger = logging.getLogger("quant.triple_barrier")


@dataclass
class TripleBarrierConfig:
    """Configuration for institutional triple-barrier labeling."""
    tp_multiplier: float = 2.2                # 2.2 * ATR_14
    sl_multiplier: float = 1.2                # 1.2 * ATR_14
    vertical_horizon_bars: int = 16           # 16 M5 bars = 80 minutes
    vertical_horizon_minutes: int = 80        # 80 M1 bars
    latency_ms: int = 100                     # Decision processing delay
    cost_scenario: str = "conservative_spot_gold"
    net_profit_threshold_usd: float = 0.0     # Minimum net USD/oz profit hurdle
    dataset_version: str = "1.0.0"
    feature_version: str = "1.0.0"
    label_version: str = "1.0.0"


class TripleBarrierLabeler:
    """
    Executes triple-barrier path simulation and mutually exclusive 3-class labeling.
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

        # Build fast lookup structures for M1 dataset
        m1_ts_list = df_m1["timestamp"].tolist()
        m1_ts_to_idx = {ts: idx for idx, ts in enumerate(m1_ts_list)}

        m1_high = df_m1["high"].to_numpy(dtype=np.float64)
        m1_low = df_m1["low"].to_numpy(dtype=np.float64)
        m1_bid = df_m1["bid"].to_numpy(dtype=np.float64)
        m1_ask = df_m1["ask"].to_numpy(dtype=np.float64)
        m1_spread = df_m1["spread"].to_numpy(dtype=np.float64)
        n_m1 = len(m1_high)

        # Output columns collection
        records: List[Dict[str, Any]] = []

        m5_timestamps = df_features_m5["timestamp"].tolist()
        atr_series = df_features_m5["atr_14"].to_numpy(dtype=np.float64)
        warmup_flags = df_features_m5["is_warmup"].to_numpy(dtype=np.int32) if "is_warmup" in df_features_m5.columns else np.zeros(len(df_features_m5), dtype=np.int32)

        for i, t_decision in enumerate(m5_timestamps):
            atr_val = atr_series[i]
            is_warm = (warmup_flags[i] == 1) or np.isnan(atr_val) or (atr_val <= 0.0)

            # Execution timing sequence
            t_avail = t_decision + pd.Timedelta(milliseconds=self.config.latency_ms)
            t_entry = t_decision + pd.Timedelta(minutes=1)

            entry_m1_idx = m1_ts_to_idx.get(t_entry)

            # Edge case: Warmup period or missing entry quote (e.g., weekend break)
            if is_warm or entry_m1_idx is None:
                records.append({
                    "decision_timestamp": t_decision,
                    "feature_available_at": t_avail,
                    "entry_timestamp": t_entry,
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

            # 1. Entry Prices
            long_entry = m1_ask[entry_m1_idx]
            short_entry = m1_bid[entry_m1_idx]

            # 2. Barrier Definitions
            tp_long = long_entry + (self.config.tp_multiplier * atr_val)
            sl_long = long_entry - (self.config.sl_multiplier * atr_val)

            tp_short = short_entry - (self.config.tp_multiplier * atr_val)
            sl_short = short_entry + (self.config.sl_multiplier * atr_val)

            max_steps = min(self.config.vertical_horizon_minutes, n_m1 - entry_m1_idx)

            # Evaluate LONG Path
            long_hit = "VERTICAL_EXPIRY"
            long_exit_p = m1_bid[entry_m1_idx + max_steps - 1]
            long_exit_idx = entry_m1_idx + max_steps - 1
            long_holding_mins = max_steps
            long_collision = False

            for k in range(max_steps):
                cur_idx = entry_m1_idx + k
                # If there is an intraday session gap > 15 mins, exit at prior bar
                if k > 0 and (m1_ts_list[cur_idx] - m1_ts_list[cur_idx - 1]).total_seconds() > 900:
                    long_exit_p = m1_bid[cur_idx - 1]
                    long_exit_idx = cur_idx - 1
                    long_holding_mins = k
                    break

                h_bid = m1_high[cur_idx] - (m1_spread[cur_idx] / 2.0)
                l_bid = m1_low[cur_idx] - (m1_spread[cur_idx] / 2.0)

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
            short_exit_p = m1_ask[entry_m1_idx + max_steps - 1]
            short_exit_idx = entry_m1_idx + max_steps - 1
            short_holding_mins = max_steps
            short_collision = False

            for k in range(max_steps):
                cur_idx = entry_m1_idx + k
                if k > 0 and (m1_ts_list[cur_idx] - m1_ts_list[cur_idx - 1]).total_seconds() > 900:
                    short_exit_p = m1_ask[cur_idx - 1]
                    short_exit_idx = cur_idx - 1
                    short_holding_mins = k
                    break

                h_ask = m1_high[cur_idx] + (m1_spread[cur_idx] / 2.0)
                l_ask = m1_low[cur_idx] + (m1_spread[cur_idx] / 2.0)

                hit_tp = (l_ask <= tp_short)
                hit_sl = (h_ask >= sl_short)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    # For SHORT, the adverse barrier (stop-loss) is physically UPPER (sl_short > short_entry)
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
                    # For SHORT, the favorable barrier (take-profit) is physically LOWER (tp_short < short_entry)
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
                primary_exit_ts = m1_ts_list[long_exit_idx]
                primary_holding = long_holding_mins
            elif short_profitable and not long_profitable:
                label = -1  # SELL
                label_status = "HIT_TARGET" if "TAKE_PROFIT" in short_hit else "VALID"
                primary_entry_p = short_entry
                primary_exit_p = short_exit_p
                primary_hit = short_hit
                primary_exit_ts = m1_ts_list[short_exit_idx]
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
                primary_exit_ts = m1_ts_list[max(long_exit_idx, short_exit_idx)]
                primary_holding = max(long_holding_mins, short_holding_mins)

            is_col = (long_collision or short_collision)
            records.append({
                "decision_timestamp": t_decision,
                "feature_available_at": t_avail,
                "entry_timestamp": t_entry,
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
