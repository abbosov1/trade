"""
Institutional Backtesting Engine for XAU/USD Spot Gold.

Implements realistic trade simulation on chronological walk-forward out-of-fold data:
1. Dynamic bid/ask spread deduction embedded directly in executable prices.
2. Independent round-turn commission and slippage friction models.
3. Strict non-double-counting of spreads.
4. Net Expected Value (EV_net) threshold gating and confidence threshold gating.
5. Microstructure spread-to-ATR ratio filters and session break exclusions.
6. Support for both sequential single-position execution and discrete signal evaluation.
7. Conservative Stop-Loss first collision resolution matching Phase 3 ground truth.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from backend.app.quant.backtesting.metrics import (
    PerformanceMetrics,
    calculate_performance_metrics,
)
from backend.app.quant.models.cost_model import (
    COST_SCENARIOS,
    ExecutionCostModel,
)
from backend.app.quant.ml.schemas import (
    CALIBRATED_PROBABILITY_COLUMNS,
    METADATA_SCHEMA,
    PROBABILITY_COLUMNS,
    TARGET_SCHEMA,
)

logger = logging.getLogger(__name__)


@dataclass
class BacktestConfig:
    """Configuration parameters for institutional backtest simulation."""
    model_id: str = "lightgbm_multiclass"
    probability_source: str = "calibrated"  # "raw" or "calibrated"
    cost_scenario: str = "conservative_spot_gold"  # "zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"
    confidence_threshold: float = 0.45      # Minimum probability to trigger a trade
    ev_threshold_usd: float = 0.50          # Minimum Net Expected Value in USD/oz
    max_spread_to_atr: float = 0.15         # Maximum allowed spread/ATR ratio (filter abnormal spreads)
    exclude_session_breaks: bool = True     # Invalidate entries during daily maintenance break (22:00-23:00 UTC)
    quantity_ounces: float = 1.0            # Simulated trade size in troy ounces
    initial_capital_usd: float = 100_000.0  # Starting portfolio notional value
    execution_mode: str = "sequential"      # "sequential" (locks position until exit) or "all_signals"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TradeRecord:
    """Detailed record of an executed trade in the backtest."""
    trade_id: int
    fold_id: str
    row_id: int
    decision_timestamp: str
    exit_timestamp: str
    side: str                          # "BUY" or "SELL"
    entry_price: float                 # Ask for BUY, Bid for SELL
    exit_price: float                  # Bid for BUY, Ask for SELL
    barrier_hit: str                   # "UPPER_TAKE_PROFIT", "LOWER_TAKE_PROFIT", "STOPPED_OUT", "VERTICAL_EXPIRY"
    holding_duration_minutes: int
    holding_duration_bars: int
    gross_pnl_usd: float
    commission_usd: float
    slippage_usd: float
    total_friction_usd: float
    net_pnl_usd: float
    predicted_prob: float
    expected_value_usd: float
    atr_usd: float
    spread_usd: float
    is_win: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestResult:
    """Consolidated backtest outcome for a validation fold or multi-fold run."""
    run_id: str
    model_id: str
    fold_id: str
    config: Dict[str, Any]
    total_observations: int
    total_trades: int
    metrics: Dict[str, Any]
    trades: List[Dict[str, Any]]
    equity_curve: List[float]
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class InstitutionalBacktester:
    """
    Simulates realistic execution against walk-forward out-of-fold validation data.
    """

    def __init__(self, cost_model: Optional[ExecutionCostModel] = None):
        self.default_cost_model = cost_model or COST_SCENARIOS["conservative_spot_gold"]

    def resolve_cost_model(self, scenario_name: str) -> ExecutionCostModel:
        """Resolve cost scenario from predefined registry with alias support."""
        aliases = {
            "conservative_spot_gold_v1": "conservative_spot_gold",
            "stress_high_slippage": "stress_test_extreme",
            "stress_test": "stress_test_extreme",
        }
        canonical_name = aliases.get(scenario_name, scenario_name)
        if canonical_name in COST_SCENARIOS:
            return COST_SCENARIOS[canonical_name]
        logger.warning(f"Unknown cost scenario '{scenario_name}', defaulting to conservative_spot_gold")
        return self.default_cost_model

    def calculate_net_ev(
        self,
        p_directional: float,
        atr: float,
        friction_per_ounce: float,
        k_tp: float = 2.2,
        k_sl: float = 1.2,
    ) -> float:
        """
        Calculate Net Expected Value (EV_net) in USD/oz for a trade candidate.

        EV_net = P(win) * (TP_dist - friction) - P(loss) * (SL_dist + friction)
        Where P(loss) = 1.0 - P(win).
        """
        tp_dist = k_tp * atr
        sl_dist = k_sl * atr
        p_loss = max(0.0, 1.0 - p_directional)

        ev = (p_directional * (tp_dist - friction_per_ounce)) - (p_loss * (sl_dist + friction_per_ounce))
        return round(float(ev), 4)

    def run_backtest_fold(
        self,
        predictions_df: pd.DataFrame,
        market_df: pd.DataFrame,
        config: BacktestConfig,
        fold_id: str = "unknown_fold",
    ) -> BacktestResult:
        """
        Execute backtest simulation on a single validation fold.

        Args:
            predictions_df: Predictions DataFrame containing probability columns.
            market_df: Ground truth market DataFrame with execution prices and ATR.
            config: BacktestConfig specification.
            fold_id: Identifier of the walk-forward fold.
        """
        cost_model = self.resolve_cost_model(config.cost_scenario)
        N_obs = len(predictions_df)
        if N_obs == 0:
            raise ValueError(f"Cannot run backtest on empty predictions for {fold_id}.")

        # Determine probability columns
        if config.probability_source == "raw":
            p_sell_col, p_wait_col, p_buy_col = PROBABILITY_COLUMNS
        elif config.probability_source == "calibrated":
            p_sell_col, p_wait_col, p_buy_col = CALIBRATED_PROBABILITY_COLUMNS
        else:
            raise ValueError(f"Unsupported probability_source: {config.probability_source}")

        for col in (p_sell_col, p_wait_col, p_buy_col):
            if col not in predictions_df.columns:
                raise KeyError(f"Required probability column '{col}' missing from predictions DataFrame.")

        # Align market data by row_id
        if "row_id" in predictions_df.columns and "row_id" in market_df.columns:
            market_aligned = market_df.set_index("row_id").reindex(predictions_df["row_id"].to_numpy())
        else:
            market_aligned = market_df.iloc[:N_obs].copy()

        # Extract market vectors
        p_sell_vec = predictions_df[p_sell_col].to_numpy(dtype=np.float64)
        p_buy_vec = predictions_df[p_buy_col].to_numpy(dtype=np.float64)
        decision_ts_vec = predictions_df["decision_timestamp"].to_numpy()

        atr_vec = market_aligned["atr_14"].to_numpy(dtype=np.float64)
        spread_vec = market_aligned["spread"].to_numpy(dtype=np.float64)

        # Optional filters
        is_break_vec = (
            market_aligned["is_session_break"].to_numpy(dtype=bool)
            if "is_session_break" in market_aligned.columns
            else np.zeros(N_obs, dtype=bool)
        )
        is_weekend_vec = (
            market_aligned["is_weekend_closed"].to_numpy(dtype=bool)
            if "is_weekend_closed" in market_aligned.columns
            else np.zeros(N_obs, dtype=bool)
        )

        # Ground truth prices and outcomes
        entry_price_vec = market_aligned["entry_price"].to_numpy(dtype=np.float64)
        exit_price_vec = market_aligned["exit_price"].to_numpy(dtype=np.float64)
        barrier_hit_vec = market_aligned["barrier_hit"].to_numpy()
        duration_min_vec = market_aligned["holding_duration_minutes"].to_numpy()
        exit_ts_vec = (
            market_aligned["event_end_timestamp"].to_numpy()
            if "event_end_timestamp" in market_aligned.columns
            else market_aligned["exit_timestamp"].to_numpy()
        )

        friction_round_turn = cost_model.total_friction_per_ounce_usd
        comm_per_ounce = cost_model.commission_per_ounce_usd
        slip_per_ounce = cost_model.slippage_per_ounce_usd

        trades: List[TradeRecord] = []
        net_pnls: List[float] = []
        durations_bars: List[int] = []
        commissions: List[float] = []
        slippages: List[float] = []

        last_trade_exit_ts = None
        trade_counter = 0

        for i in range(N_obs):
            curr_ts = pd.to_datetime(decision_ts_vec[i], utc=True)

            # In sequential mode, skip if an active position is still open
            if config.execution_mode == "sequential" and last_trade_exit_ts is not None:
                if curr_ts < last_trade_exit_ts:
                    continue  # Position locked

            # Microstructure Gating Filters
            atr_i = max(0.50, float(atr_vec[i]))
            spread_i = float(spread_vec[i])

            if (spread_i / atr_i) > config.max_spread_to_atr:
                continue  # Abnormal spread friction

            if config.exclude_session_breaks and is_break_vec[i]:
                continue  # Maintenance break blackout

            if is_weekend_vec[i]:
                continue  # Weekend market closure

            p_buy_i = float(p_buy_vec[i])
            p_sell_i = float(p_sell_vec[i])

            # Net EV Calculation
            ev_buy_i = self.calculate_net_ev(p_buy_i, atr_i, friction_round_turn)
            ev_sell_i = self.calculate_net_ev(p_sell_i, atr_i, friction_round_turn)

            # Signal Decision Logic
            buy_signal = (p_buy_i >= config.confidence_threshold) and (ev_buy_i >= config.ev_threshold_usd)
            sell_signal = (p_sell_i >= config.confidence_threshold) and (ev_sell_i >= config.ev_threshold_usd)

            if buy_signal and sell_signal:
                # If conflicting signals, pick highest EV or WAIT
                if ev_buy_i > ev_sell_i:
                    sell_signal = False
                elif ev_sell_i > ev_buy_i:
                    buy_signal = False
                else:
                    continue  # Conflicting signals -> WAIT

            if not (buy_signal or sell_signal):
                continue  # WAIT

            # Execute Trade
            trade_counter += 1
            side = "BUY" if buy_signal else "SELL"
            pred_prob = p_buy_i if buy_signal else p_sell_i
            ev_usd = ev_buy_i if buy_signal else ev_sell_i

            entry_p = float(entry_price_vec[i])
            exit_p = float(exit_price_vec[i])
            b_hit = str(barrier_hit_vec[i])
            dur_min = int(duration_min_vec[i])
            dur_bars = max(1, dur_min // 5)
            exit_ts = str(exit_ts_vec[i])

            qty = config.quantity_ounces
            tot_comm = round(comm_per_ounce * qty, 4)
            tot_slip = round(slip_per_ounce * qty, 4)
            tot_fric = round(friction_round_turn * qty, 4)

            # SPREAD ACCOUNTING PRINCIPLE:
            # entry_price and exit_price are executable quotes (Ask for Long entry, Bid for Long exit;
            # Bid for Short entry, Ask for Short exit).
            # Spread is ALREADY embedded in (exit_p - entry_p); do NOT subtract spread a second time.
            if side == "BUY":
                gross_pnl = (exit_p - entry_p) * qty
            else:
                gross_pnl = (entry_p - exit_p) * qty

            net_pnl = round(gross_pnl - tot_fric, 2)
            gross_pnl = round(gross_pnl, 2)

            t_record = TradeRecord(
                trade_id=trade_counter,
                fold_id=fold_id,
                row_id=int(predictions_df["row_id"].iloc[i]) if "row_id" in predictions_df.columns else i,
                decision_timestamp=str(curr_ts),
                exit_timestamp=exit_ts,
                side=side,
                entry_price=round(entry_p, 3),
                exit_price=round(exit_p, 3),
                barrier_hit=b_hit,
                holding_duration_minutes=dur_min,
                holding_duration_bars=dur_bars,
                gross_pnl_usd=gross_pnl,
                commission_usd=tot_comm,
                slippage_usd=tot_slip,
                total_friction_usd=tot_fric,
                net_pnl_usd=net_pnl,
                predicted_prob=round(pred_prob, 4),
                expected_value_usd=round(ev_usd, 2),
                atr_usd=round(atr_i, 3),
                spread_usd=round(spread_i, 3),
                is_win=(net_pnl > 0),
            )

            trades.append(t_record)
            net_pnls.append(net_pnl)
            durations_bars.append(dur_bars)
            commissions.append(tot_comm)
            slippages.append(tot_slip)

            last_trade_exit_ts = pd.to_datetime(exit_ts, utc=True)

        # Performance Metrics Calculation
        metrics = calculate_performance_metrics(
            net_pnls=net_pnls,
            durations_bars=durations_bars,
            total_bars=N_obs,
            commissions=commissions,
            slippages=slippages,
            initial_capital=config.initial_capital_usd,
        )

        equity_curve = (
            (config.initial_capital_usd + np.cumsum(net_pnls)).tolist()
            if len(net_pnls) > 0
            else [config.initial_capital_usd]
        )

        return BacktestResult(
            run_id=f"backtest_{config.model_id}_{fold_id}_{config.probability_source}_{config.cost_scenario}",
            model_id=config.model_id,
            fold_id=fold_id,
            config=config.to_dict(),
            total_observations=N_obs,
            total_trades=len(trades),
            metrics=metrics.to_dict(),
            trades=[t.to_dict() for t in trades],
            equity_curve=equity_curve,
        )

    def run_walk_forward_backtest(
        self,
        predictions_dir: Path,
        dataset_path: Path,
        config: BacktestConfig,
    ) -> Dict[str, Any]:
        """
        Execute chronological walk-forward backtest across all 8 folds for a model.

        Args:
            predictions_dir: Base directory for predictions (e.g. data/predictions/walk_forward).
            dataset_path: Path to development_dataset.parquet.
            config: BacktestConfig specification.
        """
        logger.info(f"Starting walk-forward backtest for {config.model_id} (source={config.probability_source}, cost={config.cost_scenario})...")

        # Load market development dataset
        market_df = pd.read_parquet(dataset_path)

        # Determine predictions path
        if config.probability_source == "raw":
            model_pred_dir = predictions_dir / config.model_id
        else:
            cal_dir = predictions_dir / "calibrated" / config.model_id
            model_pred_dir = cal_dir if cal_dir.exists() else predictions_dir / config.model_id

        if not model_pred_dir.exists():
            raise FileNotFoundError(f"Predictions directory not found: {model_pred_dir}")

        # Check for pooled file or individual fold files
        fold_results: List[BacktestResult] = []
        all_trades: List[Dict[str, Any]] = []
        all_pnls: List[float] = []
        all_durations: List[int] = []
        all_commissions: List[float] = []
        all_slippages: List[float] = []
        total_val_obs = 0

        # Discover 8 folds
        for i in range(1, 9):
            yr = "2024" if i <= 4 else "2025"
            q = f"Q{((i-1)%4)+1}"
            fold_id = f"fold_{i}_{yr}_{q}"

            # Prediction file path
            pred_file = model_pred_dir / f"{fold_id}_predictions.parquet"
            if not pred_file.exists():
                # Check under raw dir for calibrated fold 1
                pred_file = predictions_dir / config.model_id / f"{fold_id}_predictions.parquet"

            if not pred_file.exists():
                logger.warning(f"Prediction file for {fold_id} not found at {pred_file}, skipping.")
                continue

            preds_df = pd.read_parquet(pred_file)

            # If calibrated evaluation is requested but fold 1 lacks cal_prob_*, copy raw probs (Fold 1 uncalibrated invariant)
            if config.probability_source == "calibrated" and "cal_prob_sell" not in preds_df.columns:
                preds_df["cal_prob_sell"] = preds_df["prob_sell"]
                preds_df["cal_prob_wait"] = preds_df["prob_wait"]
                preds_df["cal_prob_buy"] = preds_df["prob_buy"]

            res = self.run_backtest_fold(preds_df, market_df, config, fold_id=fold_id)
            fold_results.append(res)
            all_trades.extend(res.trades)
            total_val_obs += res.total_observations

            for t in res.trades:
                all_pnls.append(t["net_pnl_usd"])
                all_durations.append(t["holding_duration_bars"])
                all_commissions.append(t["commission_usd"])
                all_slippages.append(t["slippage_usd"])

        # Aggregate pooled walk-forward metrics across all folds
        pooled_metrics = calculate_performance_metrics(
            net_pnls=all_pnls,
            durations_bars=all_durations,
            total_bars=total_val_obs,
            commissions=all_commissions,
            slippages=all_slippages,
            initial_capital=config.initial_capital_usd,
        )

        pooled_equity = (
            (config.initial_capital_usd + np.cumsum(all_pnls)).tolist()
            if len(all_pnls) > 0
            else [config.initial_capital_usd]
        )

        return {
            "model_id": config.model_id,
            "probability_source": config.probability_source,
            "cost_scenario": config.cost_scenario,
            "config": config.to_dict(),
            "total_observations": total_val_obs,
            "total_trades": len(all_trades),
            "pooled_metrics": pooled_metrics.to_dict(),
            "fold_results": [f.to_dict() for f in fold_results],
            "pooled_equity_curve": pooled_equity,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
        }
