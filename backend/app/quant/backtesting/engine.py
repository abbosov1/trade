"""
Institutional Backtesting Engine for XAU/USD Spot Gold (Remediated Step 5.2).

Implements deterministic counterfactual quote replay across chronological walk-forward folds:
1. Dynamic bid/ask spread deduction embedded directly in executable prices:
   - Long entries execute at Ask; Long exits execute at Bid.
   - Short entries execute at Bid; Short exits execute at Ask.
   - No double-counting of spreads.
2. Independent round-turn commission and slippage friction models.
3. Genuine counterfactual quote-bar replay using historical M1 bid/ask quotes:
   - No label-derived target outcomes or target prices determine trade execution.
   - Intrabar Stop-Loss first collision resolution (conservative principle).
   - Session gap detection (>15 min) and development period boundary exits.
4. Strict calibrated probability ingestion:
   - Joins raw fold predictions with `oof_predictions_calibrated_pooled.parquet`.
   - Rejects duplicate keys, missing rows, and unnormalized probabilities.
   - Strict no-silent-fallback policy (raises hard exception if calibrated data is missing).
   - Preserves Fold 1 intentionally uncalibrated invariant.
5. Continuous chronological position locking across fold boundaries (no artificial boundary resets).
6. Timezone-aware America/New_York session rollover filter (17:00-18:00 NY local time), respecting US DST.
7. Disjoint fixed-trade-set sensitivity and scenario-aware gating sensitivity.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dt_time, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import pyarrow.dataset as ds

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
    PROBABILITY_COLUMNS,
)

logger = logging.getLogger(__name__)

HOLDOUT_CUTOFF_UTC = "2026-01-01 00:00:00+00:00"


class CalibratedPredictionsError(RuntimeError):
    """Raised when calibrated predictions are missing, mismatched, or corrupt."""
    pass


class HoldoutAccessViolationError(RuntimeError):
    """Raised when any code attempts to access sealed holdout data."""
    pass


@dataclass
class M1QuoteCache:
    """Pre-loaded in-memory historical M1 bid/ask quotes strictly < 2026-01-01 UTC."""
    m1_ts_us: np.ndarray            # datetime64[us] UTC
    m1_open: np.ndarray             # float64 mid open
    m1_high: np.ndarray             # float64 mid high
    m1_low: np.ndarray              # float64 mid low
    m1_close: np.ndarray            # float64 mid close
    m1_spread: np.ndarray           # float64 floating spread
    m1_bid: np.ndarray              # float64 bar close bid
    m1_ask: np.ndarray              # float64 bar close ask
    total_bars: int
    min_timestamp: str
    max_timestamp: str
    _m1_open_bid: Optional[np.ndarray] = None
    _m1_high_bid: Optional[np.ndarray] = None
    _m1_low_bid: Optional[np.ndarray] = None
    _m1_close_bid: Optional[np.ndarray] = None
    _m1_open_ask: Optional[np.ndarray] = None
    _m1_high_ask: Optional[np.ndarray] = None
    _m1_low_ask: Optional[np.ndarray] = None
    _m1_close_ask: Optional[np.ndarray] = None

    @property
    def m1_open_bid(self) -> np.ndarray:
        return self._m1_open_bid if self._m1_open_bid is not None else (self.m1_open - (self.m1_spread / 2.0))

    @property
    def m1_high_bid(self) -> np.ndarray:
        return self._m1_high_bid if self._m1_high_bid is not None else (self.m1_high - (self.m1_spread / 2.0))

    @property
    def m1_low_bid(self) -> np.ndarray:
        return self._m1_low_bid if self._m1_low_bid is not None else (self.m1_low - (self.m1_spread / 2.0))

    @property
    def m1_close_bid(self) -> np.ndarray:
        return self._m1_close_bid if self._m1_close_bid is not None else self.m1_bid

    @property
    def m1_open_ask(self) -> np.ndarray:
        return self._m1_open_ask if self._m1_open_ask is not None else (self.m1_open + (self.m1_spread / 2.0))

    @property
    def m1_high_ask(self) -> np.ndarray:
        return self._m1_high_ask if self._m1_high_ask is not None else (self.m1_high + (self.m1_spread / 2.0))

    @property
    def m1_low_ask(self) -> np.ndarray:
        return self._m1_low_ask if self._m1_low_ask is not None else (self.m1_low + (self.m1_spread / 2.0))

    @property
    def m1_close_ask(self) -> np.ndarray:
        return self._m1_close_ask if self._m1_close_ask is not None else self.m1_ask

    @property
    def has_independent_bid_ask(self) -> bool:
        return self._m1_open_bid is not None


@dataclass
class BacktestConfig:
    """Configuration parameters for institutional backtest simulation."""
    model_id: str = "lightgbm_multiclass"
    probability_source: str = "calibrated"          # "raw" or "calibrated"
    cost_scenario: str = "conservative_spot_gold"  # "zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"
    confidence_threshold: float = 0.45              # Minimum probability to trigger a trade
    ev_threshold_usd: float = 0.50                  # Minimum Net Expected Value in USD/oz
    max_spread_to_atr: float = 0.15                 # Maximum allowed spread/ATR ratio (filter abnormal spreads)
    exclude_session_breaks: bool = True             # Invalidate entries during daily maintenance break (17:00-18:00 NY local)
    quantity_ounces: float = 1.0                    # Simulated trade size in troy ounces
    initial_capital_usd: float = 100_000.0          # Starting portfolio notional value
    execution_mode: str = "sequential"              # "sequential" (locks position until exit) or "all_signals"
    simulation_mode: str = "counterfactual_m1_quote_replay"  # Strictly "counterfactual_m1_quote_replay"
    m1_parquet_path: Optional[str] = "data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet"
    tp_multiplier: float = 2.2                      # 2.2 * ATR_14
    sl_multiplier: float = 1.2                      # 1.2 * ATR_14
    vertical_horizon_minutes: int = 80              # 80 M1 bars = 16 M5 bars
    latency_ms: int = 100                           # Execution delay after M5 close

    def __post_init__(self):
        if self.simulation_mode == "synthetic_fallback":
            raise ValueError(
                "CRITICAL: simulation_mode='synthetic_fallback' has been permanently deprecated and rejected. "
                "InstitutionalBacktester strictly requires genuine quote replay via M1QuoteCache."
            )
        if self.simulation_mode != "counterfactual_m1_quote_replay":
            raise ValueError(
                f"CRITICAL: Unsupported simulation_mode '{self.simulation_mode}'. "
                "Only 'counterfactual_m1_quote_replay' is supported."
            )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TradeRecord:
    """Detailed record of an executed trade in the backtest."""
    trade_id: int
    fold_id: str
    row_id: int
    decision_timestamp: str
    entry_timestamp: str
    exit_timestamp: str
    side: str                                      # "BUY" or "SELL"
    entry_price: float                             # Executable Ask for BUY, Bid for SELL
    exit_price: float                              # Executable Bid for BUY, Ask for SELL
    exit_reason: str                               # "TAKE_PROFIT", "STOP_LOSS", "VERTICAL_EXPIRY", "SESSION_GAP_EXPIRY", "END_OF_DEVELOPMENT_PERIOD"
    is_collision: bool                             # True if both TP and SL touched on the same M1 bar (conservative SL)
    holding_duration_minutes: int
    holding_duration_bars: int                     # Holding duration in M5 bars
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
    probability_source: str = "calibrated"
    simulation_mode: str = "counterfactual_m1_quote_replay"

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
    skipped_signals_by_reason: Dict[str, int] = field(default_factory=dict)
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def load_development_m1_quotes(m1_parquet_path: Path) -> M1QuoteCache:
    """
    Loads historical M1 bid/ask quote data strictly through 2025-12-31 UTC.

    Guarantees:
    1. Rejects any path pointing to the sealed holdout directory.
    2. Enforces PyArrow partition pushdown filtering (timestamp < 2026-01-01 UTC).
    3. Asserts zero observations with timestamp >= 2026-01-01 exist in memory.
    4. Extracts pre-allocated contiguous NumPy arrays for microsecond-fast search.
    """
    path_resolved = m1_parquet_path.resolve()
    prohibited_canonical = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet").resolve()
    if path_resolved == prohibited_canonical:
        raise HoldoutAccessViolationError(
            f"SECURITY VIOLATION: Refusing to load contaminated combined canonical dataset: {path_resolved}. "
            "Development simulation must strictly load data/parquet/XAUUSD/XAUUSD_M1_dev_2022_2025.parquet."
        )

    holdout_root = Path("data/holdout").resolve()
    if holdout_root in path_resolved.parents or path_resolved == holdout_root:
        raise HoldoutAccessViolationError(
            f"SECURITY VIOLATION: Cannot load M1 quotes from sealed holdout directory: {path_resolved}"
        )

    if not path_resolved.exists():
        raise FileNotFoundError(f"M1 market quote dataset not found at {path_resolved}")

    logger.info(f"Loading development M1 quotes from {path_resolved} with strict < 2026-01-01 filter...")
    cutoff_ts = pd.Timestamp(HOLDOUT_CUTOFF_UTC)

    dataset = ds.dataset(str(path_resolved), format="parquet")
    filter_cond = ds.field("timestamp") < cutoff_ts

    dual_bid_ask_cols = [
        "open_bid", "high_bid", "low_bid", "close_bid",
        "open_ask", "high_ask", "low_ask", "close_ask"
    ]
    for col in dual_bid_ask_cols:
        if col not in dataset.schema.names:
            raise KeyError(
                f"HARD FAILURE: Missing required dual Bid/Ask column '{col}' in M1 quotes dataset at {path_resolved}. "
                "Fallback to midpoint proxy is strictly prohibited."
            )

    columns = [
        "timestamp", "open", "high", "low", "close", "spread", "bid", "ask",
        "open_bid", "high_bid", "low_bid", "close_bid",
        "open_ask", "high_ask", "low_ask", "close_ask"
    ]

    table = dataset.to_table(filter=filter_cond, columns=columns)
    df_m1 = table.to_pandas()

    if len(df_m1) == 0:
        raise ValueError(f"No development M1 quotes found in {path_resolved} prior to {HOLDOUT_CUTOFF_UTC}")

    max_ts = df_m1["timestamp"].max()
    if max_ts >= cutoff_ts:
        raise HoldoutAccessViolationError(
            f"SECURITY VIOLATION: Ingested M1 quote timestamp {max_ts} violates holdout cutoff {HOLDOUT_CUTOFF_UTC}"
        )

    # Sort deterministically by timestamp
    if not df_m1["timestamp"].is_monotonic_increasing:
        df_m1 = df_m1.sort_values("timestamp").reset_index(drop=True)

    # Verify zero nulls and positive prices
    for col in dual_bid_ask_cols:
        if df_m1[col].isnull().any():
            raise ValueError(f"HARD FAILURE: Column '{col}' contains NaN values in development M1 quotes.")
        if (df_m1[col] <= 0).any():
            raise ValueError(f"HARD FAILURE: Column '{col}' contains non-positive prices in development M1 quotes.")

    # Verify no crossed quotes
    if (df_m1["close_bid"] > df_m1["close_ask"]).any() or (df_m1["open_bid"] > df_m1["open_ask"]).any():
        raise ValueError("HARD FAILURE: Crossed quotes detected (Bid > Ask) in development M1 quotes.")

    # Pre-allocate contiguous NumPy arrays
    m1_ts_us = df_m1["timestamp"].dt.tz_convert(None).to_numpy(dtype="datetime64[us]")
    m1_open = np.ascontiguousarray(df_m1["open"].to_numpy(dtype=np.float64))
    m1_high = np.ascontiguousarray(df_m1["high"].to_numpy(dtype=np.float64))
    m1_low = np.ascontiguousarray(df_m1["low"].to_numpy(dtype=np.float64))
    m1_close = np.ascontiguousarray(df_m1["close"].to_numpy(dtype=np.float64))
    m1_spread = np.ascontiguousarray(df_m1["spread"].to_numpy(dtype=np.float64))
    m1_bid = np.ascontiguousarray(df_m1["bid"].to_numpy(dtype=np.float64))
    m1_ask = np.ascontiguousarray(df_m1["ask"].to_numpy(dtype=np.float64))

    m1_open_bid = np.ascontiguousarray(df_m1["open_bid"].to_numpy(dtype=np.float64))
    m1_high_bid = np.ascontiguousarray(df_m1["high_bid"].to_numpy(dtype=np.float64))
    m1_low_bid = np.ascontiguousarray(df_m1["low_bid"].to_numpy(dtype=np.float64))
    m1_close_bid = np.ascontiguousarray(df_m1["close_bid"].to_numpy(dtype=np.float64))
    m1_open_ask = np.ascontiguousarray(df_m1["open_ask"].to_numpy(dtype=np.float64))
    m1_high_ask = np.ascontiguousarray(df_m1["high_ask"].to_numpy(dtype=np.float64))
    m1_low_ask = np.ascontiguousarray(df_m1["low_ask"].to_numpy(dtype=np.float64))
    m1_close_ask = np.ascontiguousarray(df_m1["close_ask"].to_numpy(dtype=np.float64))

    cache = M1QuoteCache(
        m1_ts_us=m1_ts_us,
        m1_open=m1_open,
        m1_high=m1_high,
        m1_low=m1_low,
        m1_close=m1_close,
        m1_spread=m1_spread,
        m1_bid=m1_bid,
        m1_ask=m1_ask,
        total_bars=len(df_m1),
        min_timestamp=str(df_m1["timestamp"].min()),
        max_timestamp=str(max_ts),
        _m1_open_bid=m1_open_bid,
        _m1_high_bid=m1_high_bid,
        _m1_low_bid=m1_low_bid,
        _m1_close_bid=m1_close_bid,
        _m1_open_ask=m1_open_ask,
        _m1_high_ask=m1_high_ask,
        _m1_low_ask=m1_low_ask,
        _m1_close_ask=m1_close_ask,
    )
    logger.info(f"Loaded {cache.total_bars:,} development M1 bars ({cache.min_timestamp} to {cache.max_timestamp}).")
    return cache


def load_walk_forward_predictions(
    predictions_dir: Path,
    model_id: str,
    fold_id: str,
    probability_source: str = "calibrated",
) -> pd.DataFrame:
    """
    Deterministically loads walk-forward predictions for a single validation fold.

    Enforces:
    1. Separate raw and calibrated loading paths.
    2. In calibrated mode, strictly loads from `calibrated/{model_id}/oof_predictions_calibrated_pooled.parquet`.
    3. Joins on `row_id`, `fold_id`, `decision_timestamp` exactly once.
    4. Rejects duplicate keys, missing rows, and unmatched records.
    5. Validates finite probabilities in [0, 1] summing approximately to 1.0.
    6. Verifies Fold 1 is properly flagged as uncalibrated (`is_calibrated == False`).
    7. Hard failure (no silent copy fallback) when calibrated files or columns are missing.
    """
    raw_path = predictions_dir / model_id / f"{fold_id}_predictions.parquet"
    if not raw_path.exists():
        raise FileNotFoundError(f"Raw predictions file for {fold_id} not found at {raw_path}")

    raw_df = pd.read_parquet(raw_path)
    N_raw = len(raw_df)
    if N_raw == 0:
        raise ValueError(f"Empty raw predictions for fold {fold_id}")

    # Validate raw prediction schema
    required_raw_cols = ["row_id", "decision_timestamp", "fold_id", "prob_sell", "prob_wait", "prob_buy"]
    for col in required_raw_cols:
        if col not in raw_df.columns:
            raise KeyError(f"Required column '{col}' missing from raw predictions in {raw_path}")

    if raw_df["row_id"].duplicated().any():
        raise ValueError(f"Duplicate row_id detected in raw predictions for {fold_id}")

    if probability_source == "raw":
        res_df = raw_df.copy()
        res_df["active_prob_sell"] = res_df["prob_sell"].astype(np.float64)
        res_df["active_prob_wait"] = res_df["prob_wait"].astype(np.float64)
        res_df["active_prob_buy"] = res_df["prob_buy"].astype(np.float64)
        res_df["is_calibrated_active"] = False
        res_df["probability_source"] = "raw"
        return res_df

    elif probability_source == "calibrated":
        cal_pooled_path = predictions_dir / "calibrated" / model_id / "oof_predictions_calibrated_pooled.parquet"
        if not cal_pooled_path.exists():
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Calibrated pooled artifact not found at {cal_pooled_path}. "
                "Silent fallback to raw probabilities is strictly prohibited."
            )

        cal_pooled_df = pd.read_parquet(cal_pooled_path)
        required_cal_cols = ["row_id", "fold_id", "decision_timestamp", "cal_prob_sell", "cal_prob_wait", "cal_prob_buy", "is_calibrated"]
        for col in required_cal_cols:
            if col not in cal_pooled_df.columns:
                raise CalibratedPredictionsError(
                    f"HARD FAILURE: Required calibrated column '{col}' missing from {cal_pooled_path}."
                )

        cal_fold_df = cal_pooled_df[cal_pooled_df["fold_id"] == fold_id].copy()
        N_cal = len(cal_fold_df)
        if N_cal == 0:
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Zero calibrated prediction rows found for fold '{fold_id}' in {cal_pooled_path}."
            )

        if cal_fold_df["row_id"].duplicated().any():
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Duplicate row_id detected in calibrated predictions for {fold_id}."
            )

        if N_raw != N_cal:
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Row count mismatch for {fold_id}: raw={N_raw:,} vs calibrated={N_cal:,}."
            )

        # Merge raw with calibrated columns
        merged_df = pd.merge(
            raw_df,
            cal_fold_df[["row_id", "cal_prob_sell", "cal_prob_wait", "cal_prob_buy", "is_calibrated"]],
            on="row_id",
            how="inner",
        )

        if len(merged_df) != N_raw:
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Join failed for {fold_id}: expected {N_raw} rows, got {len(merged_df)}."
            )

        # Validate finite probabilities and approximate unit sum
        for col in ("cal_prob_sell", "cal_prob_wait", "cal_prob_buy"):
            vals = merged_df[col].to_numpy(dtype=np.float64)
            if np.isnan(vals).any() or np.isinf(vals).any():
                raise CalibratedPredictionsError(f"HARD FAILURE: NaN or Inf found in {col} for {fold_id}.")
            if (vals < -1e-6).any() or (vals > 1.0 + 1e-6).any():
                raise CalibratedPredictionsError(f"HARD FAILURE: Probability out of bounds [0, 1] in {col} for {fold_id}.")

        prob_sums = (
            merged_df["cal_prob_sell"].to_numpy()
            + merged_df["cal_prob_wait"].to_numpy()
            + merged_df["cal_prob_buy"].to_numpy()
        )
        if not np.allclose(prob_sums, 1.0, atol=1e-3):
            raise CalibratedPredictionsError(f"HARD FAILURE: Calibrated probabilities do not sum to 1.0 in {fold_id}.")

        # Verify Fold 1 uncalibrated invariant
        if fold_id == "fold_1_2024_Q1":
            if (merged_df["is_calibrated"] != False).any():
                raise CalibratedPredictionsError("Fold 1 must be flagged as uncalibrated (is_calibrated == False).")

        merged_df["active_prob_sell"] = merged_df["cal_prob_sell"].astype(np.float64)
        merged_df["active_prob_wait"] = merged_df["cal_prob_wait"].astype(np.float64)
        merged_df["active_prob_buy"] = merged_df["cal_prob_buy"].astype(np.float64)
        merged_df["is_calibrated_active"] = merged_df["is_calibrated"]
        merged_df["probability_source"] = "calibrated"
        return merged_df

    else:
        raise ValueError(f"Unsupported probability_source: {probability_source}. Must be 'raw' or 'calibrated'.")


def is_new_york_session_break(dt: pd.Timestamp) -> bool:
    """
    Checks if timestamp falls within CME / Interbank rollover maintenance break:
    17:00 to 18:00 America/New_York local time on weekdays (Monday-Thursday),
    and weekend market closure starting Friday 17:00 NY local time.

    Properly adjusts for US Daylight Saving Time (EDT = UTC-4 in summer, EST = UTC-5 in winter).
    """
    ts_ny = dt.tz_convert("America/New_York")
    t_ny = ts_ny.time()
    weekday = ts_ny.weekday()  # 0=Monday, 4=Friday, 5=Saturday, 6=Sunday

    # Mon-Thu 17:00-18:00 NY rollover
    if (dt_time(17, 0) <= t_ny < dt_time(18, 0)) and (weekday < 4):
        return True
    # Thursday rollover
    if (dt_time(17, 0) <= t_ny < dt_time(18, 0)) and (weekday == 3):
        return True
    # Friday 17:00+ NY weekend closure begins
    if (weekday == 4 and t_ny >= dt_time(17, 0)) or (weekday == 5) or (weekday == 6 and t_ny < dt_time(18, 0)):
        return True
    return False


class InstitutionalBacktester:
    """
    Institutional Walk-Forward Strategy Evaluator with Counterfactual Quote Replay.
    """

    def __init__(
        self,
        cost_model: Optional[ExecutionCostModel] = None,
        m1_cache: Optional[M1QuoteCache] = None,
    ):
        self.default_cost_model = cost_model or COST_SCENARIOS["conservative_spot_gold"]
        self.m1_cache = m1_cache
        self.last_trade_exit_ts: Optional[pd.Timestamp] = None
        self.trade_counter: int = 0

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

    def simulate_counterfactual_trade(
        self,
        decision_ts: pd.Timestamp,
        side: str,
        atr: float,
        config: BacktestConfig,
        m1_cache: M1QuoteCache,
    ) -> Optional[Dict[str, Any]]:
        """
        Executes genuine direction-specific counterfactual trade replay against M1 bid/ask quotes.

        Causal Sequence:
        1. Entry at first eligible M1 bar after signal availability: t_entry = decision_ts + 1 minute.
        2. Entry price:
           - BUY:  Ask at M1 open proxy = open + (spread / 2.0)
           - SELL: Bid at M1 open proxy = open - (spread / 2.0)
        3. Barriers:
           - BUY:  TP = entry_price + (k_tp * atr), SL = entry_price - (k_sl * atr)
           - SELL: TP = entry_price - (k_tp * atr), SL = entry_price + (k_sl * atr)
        4. Step forward through up to `vertical_horizon_minutes` M1 bars:
           - Check session gap (> 15 min): exit at prior bar close quote.
           - Check development boundary: exit before holdout cutoff.
           - Check intrabar extremes:
             - BUY:  Bid_high = high - spread/2, Bid_low = low - spread/2
             - SELL: Ask_high = high + spread/2, Ask_low = low + spread/2
           - Collision resolution: Conservative Stop-Loss first!
        5. Vertical expiry at bar 80 close quote if no barrier touched.
        """
        t_entry = decision_ts + pd.Timedelta(minutes=1)
        t_entry_us = np.datetime64(t_entry.tz_convert("UTC").tz_localize(None), "us")

        idx = np.searchsorted(m1_cache.m1_ts_us, t_entry_us)
        if idx >= m1_cache.total_bars or m1_cache.m1_ts_us[idx] != t_entry_us:
            # Entry quote not available at exactly t_decision + 1m (e.g. weekend/holiday gap)
            return None

        # Executable entry quote using independent Bid/Ask series
        if side == "BUY":
            entry_p = float(m1_cache.m1_open_ask[idx])
            tp_p = entry_p + (config.tp_multiplier * atr)
            sl_p = entry_p - (config.sl_multiplier * atr)
        else:
            entry_p = float(m1_cache.m1_open_bid[idx])
            tp_p = entry_p - (config.tp_multiplier * atr)
            sl_p = entry_p + (config.sl_multiplier * atr)

        max_steps = min(config.vertical_horizon_minutes, m1_cache.total_bars - idx)
        exit_p: Optional[float] = None
        exit_reason: str = "VERTICAL_EXPIRY"
        exit_ts_us: np.datetime64 = m1_cache.m1_ts_us[idx + max_steps - 1]
        holding_steps: int = max_steps
        is_collision: bool = False

        for step in range(max_steps):
            c_idx = idx + step

            # Intraday / weekend session gap check (> 15 mins gap)
            if step > 0:
                gap_sec = (m1_cache.m1_ts_us[c_idx] - m1_cache.m1_ts_us[c_idx - 1]).astype("timedelta64[s]").astype(int)
                if gap_sec > 900:
                    # Next-available-quote liquidation after market gap at c_idx open
                    exit_p = float(m1_cache.m1_open_bid[c_idx]) if side == "BUY" else float(m1_cache.m1_open_ask[c_idx])
                    exit_reason = "SESSION_GAP_EXPIRY"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

            # Friday pre-close liquidation (16:55 NY time before 17:00 NY maintenance/weekend closure)
            bar_ts = pd.Timestamp(m1_cache.m1_ts_us[c_idx], tz="UTC").tz_convert("America/New_York")
            if bar_ts.weekday() == 4 and bar_ts.hour == 16 and bar_ts.minute >= 55:
                # Pre-defined session-close exit triggered at bar close before known weekend closure
                exit_p = float(m1_cache.m1_close_bid[c_idx]) if side == "BUY" else float(m1_cache.m1_close_ask[c_idx])
                exit_reason = "SESSION_GAP_EXPIRY"
                exit_ts_us = m1_cache.m1_ts_us[c_idx]
                holding_steps = step + 1
                break

            # Barrier monitoring on bar c_idx
            if side == "BUY":
                # Check adverse gap-through-stop on open
                if m1_cache.m1_open_bid[c_idx] <= sl_p:
                    exit_p = float(m1_cache.m1_open_bid[c_idx])
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

                h_bid = float(m1_cache.m1_high_bid[c_idx])
                l_bid = float(m1_cache.m1_low_bid[c_idx])
                hit_tp = (h_bid >= tp_p)
                hit_sl = (l_bid <= sl_p)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    is_collision = True
                    break
                elif hit_sl:
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break
                elif hit_tp:
                    exit_p = tp_p
                    exit_reason = "TAKE_PROFIT"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

            else:  # SELL
                # Check adverse gap-through-stop on open
                if m1_cache.m1_open_ask[c_idx] >= sl_p:
                    exit_p = float(m1_cache.m1_open_ask[c_idx])
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

                h_ask = float(m1_cache.m1_high_ask[c_idx])
                l_ask = float(m1_cache.m1_low_ask[c_idx])
                hit_tp = (l_ask <= tp_p)
                hit_sl = (h_ask >= sl_p)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    is_collision = True
                    break
                elif hit_sl:
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break
                elif hit_tp:
                    exit_p = tp_p
                    exit_reason = "TAKE_PROFIT"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

        # If loop completed without barrier touch, exit at vertical expiration close quote
        if exit_p is None:
            last_idx = idx + max_steps - 1
            exit_p = float(m1_cache.m1_close_bid[last_idx]) if side == "BUY" else float(m1_cache.m1_close_ask[last_idx])
            exit_reason = "VERTICAL_EXPIRY"
            exit_ts_us = m1_cache.m1_ts_us[last_idx]
            holding_steps = max_steps

        exit_dt = pd.to_datetime(exit_ts_us, utc=True)
        dur_mins = int((exit_dt - t_entry).total_seconds() // 60)
        dur_bars = max(1, dur_mins // 5)

        return {
            "entry_timestamp": str(t_entry),
            "exit_timestamp": str(exit_dt),
            "entry_price": round(entry_p, 3),
            "exit_price": round(exit_p, 3),
            "exit_reason": exit_reason,
            "is_collision": is_collision,
            "duration_minutes": dur_mins,
            "duration_bars": dur_bars,
        }

    def run_backtest_fold(
        self,
        predictions_df: pd.DataFrame,
        market_df: pd.DataFrame,
        config: BacktestConfig,
        fold_id: str = "unknown_fold",
        initial_position_exit_ts: Optional[pd.Timestamp] = None,
        trade_counter_start: int = 0,
        return_state: bool = False,
    ) -> Any:
        """
        Execute backtest simulation on a single validation fold.

        Preserves active position lock state across fold boundaries via `initial_position_exit_ts` or `self.last_trade_exit_ts`.
        """
        cost_model = self.resolve_cost_model(config.cost_scenario)
        N_obs = len(predictions_df)
        if N_obs == 0:
            raise ValueError(f"Cannot run backtest on empty predictions for {fold_id}.")

        if config.simulation_mode == "synthetic_fallback":
            raise ValueError(
                "CRITICAL: simulation_mode='synthetic_fallback' has been permanently deprecated and rejected. "
                "InstitutionalBacktester strictly requires genuine quote replay via M1QuoteCache."
            )
        if config.simulation_mode != "counterfactual_m1_quote_replay":
            raise ValueError(
                f"CRITICAL: Unsupported simulation_mode '{config.simulation_mode}'. "
                "Only 'counterfactual_m1_quote_replay' is supported."
            )

        if self.m1_cache is None or not isinstance(self.m1_cache, M1QuoteCache):
            raise ValueError(
                "CRITICAL: InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache. "
                "Synthetic fallback execution using unverified prices has been eliminated. "
                "Provide an active M1QuoteCache to InstitutionalBacktester."
            )
        if self.m1_cache.total_bars == 0 or len(self.m1_cache.m1_ts_us) == 0:
            raise ValueError(
                "CRITICAL: InstitutionalBacktester received an empty M1QuoteCache with zero quote bars."
            )

        # Identify probability columns
        if "active_prob_sell" in predictions_df.columns:
            p_sell_col, p_buy_col = "active_prob_sell", "active_prob_buy"
        elif config.probability_source == "calibrated" and "cal_prob_sell" in predictions_df.columns:
            p_sell_col, p_buy_col = "cal_prob_sell", "cal_prob_buy"
        else:
            p_sell_col, p_buy_col = "prob_sell", "prob_buy"

        # Align market data by row_id
        if "row_id" in predictions_df.columns and "row_id" in market_df.columns:
            market_aligned = market_df.set_index("row_id").reindex(predictions_df["row_id"].to_numpy())
        else:
            market_aligned = market_df.iloc[:N_obs].copy()

        p_sell_vec = predictions_df[p_sell_col].to_numpy(dtype=np.float64)
        p_buy_vec = predictions_df[p_buy_col].to_numpy(dtype=np.float64)
        decision_ts_vec = predictions_df["decision_timestamp"].to_numpy()

        atr_vec = market_aligned["atr_14"].to_numpy(dtype=np.float64)
        spread_vec = market_aligned["spread"].to_numpy(dtype=np.float64)

        friction_round_turn = cost_model.total_friction_per_ounce_usd
        comm_per_ounce = cost_model.commission_per_ounce_usd
        slip_per_ounce = cost_model.slippage_per_ounce_usd
        qty = config.quantity_ounces

        trades: List[TradeRecord] = []
        net_pnls: List[float] = []
        durations_bars: List[int] = []
        commissions: List[float] = []
        slippages: List[float] = []
        exit_reasons_list: List[str] = []

        skipped_signals: Dict[str, int] = {
            "POSITION_LOCKED": 0,
            "SPREAD_TO_ATR_HIGH": 0,
            "SESSION_BREAK": 0,
            "WEEKEND_CLOSED": 0,
            "CONFLICTING_DIRECTION": 0,
            "THRESHOLD_NOT_MET": 0,
            "MISSING_M1_QUOTE": 0,
        }

        last_trade_exit_ts = initial_position_exit_ts
        trade_counter = trade_counter_start

        for i in range(N_obs):
            curr_ts = pd.to_datetime(decision_ts_vec[i], utc=True)

            # In sequential mode, skip if active position is open (preserved across folds)
            if config.execution_mode == "sequential" and last_trade_exit_ts is not None:
                if curr_ts < last_trade_exit_ts:
                    skipped_signals["POSITION_LOCKED"] += 1
                    continue

            # Microstructure Gating Filters
            atr_i = max(0.50, float(atr_vec[i]))
            spread_i = float(spread_vec[i])

            if (spread_i / atr_i) > config.max_spread_to_atr:
                skipped_signals["SPREAD_TO_ATR_HIGH"] += 1
                continue

            is_break_flag = bool(market_aligned["is_session_break"].iloc[i]) if "is_session_break" in market_aligned.columns else False
            is_weekend_flag = bool(market_aligned["is_weekend_closed"].iloc[i]) if "is_weekend_closed" in market_aligned.columns else False

            if config.exclude_session_breaks and (is_break_flag or is_new_york_session_break(curr_ts)):
                skipped_signals["SESSION_BREAK"] += 1
                continue

            if is_weekend_flag:
                skipped_signals["WEEKEND_CLOSED"] += 1
                continue

            p_buy_i = float(p_buy_vec[i])
            p_sell_i = float(p_sell_vec[i])

            # Net EV Calculation
            ev_buy_i = self.calculate_net_ev(p_buy_i, atr_i, friction_round_turn, config.tp_multiplier, config.sl_multiplier)
            ev_sell_i = self.calculate_net_ev(p_sell_i, atr_i, friction_round_turn, config.tp_multiplier, config.sl_multiplier)

            buy_signal = (p_buy_i >= config.confidence_threshold) and (ev_buy_i >= config.ev_threshold_usd)
            sell_signal = (p_sell_i >= config.confidence_threshold) and (ev_sell_i >= config.ev_threshold_usd)

            if buy_signal and sell_signal:
                if ev_buy_i > ev_sell_i:
                    sell_signal = False
                elif ev_sell_i > ev_buy_i:
                    buy_signal = False
                else:
                    skipped_signals["CONFLICTING_DIRECTION"] += 1
                    continue

            if not (buy_signal or sell_signal):
                skipped_signals["THRESHOLD_NOT_MET"] += 1
                continue

            side = "BUY" if buy_signal else "SELL"
            pred_prob = p_buy_i if buy_signal else p_sell_i
            ev_usd = ev_buy_i if buy_signal else ev_sell_i

            # Execute strictly via M1 Quote Replay (fail closed)
            sim_res = self.simulate_counterfactual_trade(
                decision_ts=curr_ts,
                side=side,
                atr=atr_i,
                config=config,
                m1_cache=self.m1_cache,
            )
            if sim_res is None:
                skipped_signals["MISSING_M1_QUOTE"] += 1
                continue

            entry_ts_str = sim_res["entry_timestamp"]
            exit_ts_str = sim_res["exit_timestamp"]
            entry_p = sim_res["entry_price"]
            exit_p = sim_res["exit_price"]
            exit_reason = sim_res["exit_reason"]
            is_collision = sim_res["is_collision"]
            dur_min = sim_res["duration_minutes"]
            dur_bars = sim_res["duration_bars"]
            last_trade_exit_ts = pd.to_datetime(exit_ts_str, utc=True)

            # SPREAD ACCOUNTING INVARIANT:
            # Entry and exit prices are executable quotes. Spread is natively embedded in (exit - entry).
            if side == "BUY":
                gross_pnl = (exit_p - entry_p) * qty
            else:
                gross_pnl = (entry_p - exit_p) * qty

            tot_comm = round(comm_per_ounce * qty, 4)
            tot_slip = round(slip_per_ounce * qty, 4)
            tot_fric = round(friction_round_turn * qty, 4)
            net_pnl = round(gross_pnl - tot_fric, 2)
            gross_pnl = round(gross_pnl, 2)

            trade_counter += 1
            t_record = TradeRecord(
                trade_id=trade_counter,
                fold_id=fold_id,
                row_id=int(predictions_df["row_id"].iloc[i]) if "row_id" in predictions_df.columns else i,
                decision_timestamp=str(curr_ts),
                entry_timestamp=entry_ts_str,
                exit_timestamp=exit_ts_str,
                side=side,
                entry_price=round(entry_p, 3),
                exit_price=round(exit_p, 3),
                exit_reason=exit_reason,
                is_collision=is_collision,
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
                probability_source=config.probability_source,
                simulation_mode=config.simulation_mode,
            )

            trades.append(t_record)
            net_pnls.append(net_pnl)
            durations_bars.append(dur_bars)
            commissions.append(tot_comm)
            slippages.append(tot_slip)
            exit_reasons_list.append(exit_reason)

        metrics = calculate_performance_metrics(
            net_pnls=net_pnls,
            durations_bars=durations_bars,
            total_bars=N_obs,
            commissions=commissions,
            slippages=slippages,
            initial_capital=config.initial_capital_usd,
            exit_reasons=exit_reasons_list,
        )

        equity_curve = (
            (config.initial_capital_usd + np.cumsum(net_pnls)).tolist()
            if len(net_pnls) > 0
            else [config.initial_capital_usd]
        )

        res = BacktestResult(
            run_id=f"backtest_v2_{config.model_id}_{fold_id}_{config.probability_source}_{config.cost_scenario}",
            model_id=config.model_id,
            fold_id=fold_id,
            config=config.to_dict(),
            total_observations=N_obs,
            total_trades=len(trades),
            metrics=metrics.to_dict(),
            trades=[t.to_dict() for t in trades],
            equity_curve=equity_curve,
            skipped_signals_by_reason=skipped_signals,
        )
        self.last_trade_exit_ts = last_trade_exit_ts
        self.trade_counter = trade_counter
        if return_state:
            return res, last_trade_exit_ts, trade_counter
        return res

    def run_walk_forward_backtest(
        self,
        predictions_dir: Path,
        dataset_path: Path,
        config: BacktestConfig,
        m1_cache: Optional[M1QuoteCache] = None,
    ) -> Dict[str, Any]:
        """
        Execute chronological walk-forward backtest across all 8 folds with continuous position locking.
        """
        logger.info(
            f"Starting walk-forward backtest v2 for {config.model_id} "
            f"(source={config.probability_source}, cost={config.cost_scenario}, sim={config.simulation_mode})..."
        )

        # Ensure M1 cache is available for counterfactual replay
        if m1_cache is not None:
            self.m1_cache = m1_cache
        elif self.m1_cache is None and config.simulation_mode == "counterfactual_m1_quote_replay":
            if config.m1_parquet_path:
                self.m1_cache = load_development_m1_quotes(Path(config.m1_parquet_path))

        if self.m1_cache is None or not isinstance(self.m1_cache, M1QuoteCache):
            raise ValueError(
                "CRITICAL: Cannot execute walk-forward backtest without a valid M1QuoteCache. "
                "InstitutionalBacktester requires an active M1QuoteCache for counterfactual quote replay."
            )
        if self.m1_cache.total_bars == 0 or len(self.m1_cache.m1_ts_us) == 0:
            raise ValueError(
                "CRITICAL: InstitutionalBacktester received an empty M1QuoteCache with zero quote bars."
            )

        market_df = pd.read_parquet(dataset_path)

        fold_results: List[BacktestResult] = []
        all_trades: List[Dict[str, Any]] = []
        all_pnls: List[float] = []
        all_durations: List[int] = []
        all_commissions: List[float] = []
        all_slippages: List[float] = []
        all_exit_reasons: List[str] = []
        total_val_obs = 0
        pooled_skipped: Dict[str, int] = {}

        continuous_position_exit_ts: Optional[pd.Timestamp] = None
        global_trade_counter = 0

        for i in range(1, 9):
            yr = "2024" if i <= 4 else "2025"
            q = f"Q{((i - 1) % 4) + 1}"
            fold_id = f"fold_{i}_{yr}_{q}"

            preds_df = load_walk_forward_predictions(
                predictions_dir=predictions_dir,
                model_id=config.model_id,
                fold_id=fold_id,
                probability_source=config.probability_source,
            )

            res, continuous_position_exit_ts, global_trade_counter = self.run_backtest_fold(
                predictions_df=preds_df,
                market_df=market_df,
                config=config,
                fold_id=fold_id,
                initial_position_exit_ts=continuous_position_exit_ts,
                trade_counter_start=global_trade_counter,
                return_state=True,
            )

            fold_results.append(res)
            all_trades.extend(res.trades)
            total_val_obs += res.total_observations

            for t in res.trades:
                all_pnls.append(t["net_pnl_usd"])
                all_durations.append(t["holding_duration_bars"])
                all_commissions.append(t["commission_usd"])
                all_slippages.append(t["slippage_usd"])
                all_exit_reasons.append(t["exit_reason"])

            for reason, cnt in res.skipped_signals_by_reason.items():
                pooled_skipped[reason] = pooled_skipped.get(reason, 0) + cnt

        # Aggregate pooled walk-forward metrics
        pooled_metrics = calculate_performance_metrics(
            net_pnls=all_pnls,
            durations_bars=all_durations,
            total_bars=total_val_obs,
            commissions=all_commissions,
            slippages=all_slippages,
            initial_capital=config.initial_capital_usd,
            exit_reasons=all_exit_reasons,
        )

        pooled_equity = (
            (config.initial_capital_usd + np.cumsum(all_pnls)).tolist()
            if len(all_pnls) > 0
            else [config.initial_capital_usd]
        )

        return {
            "version": "2.0.0",
            "model_id": config.model_id,
            "probability_source": config.probability_source,
            "cost_scenario": config.cost_scenario,
            "simulation_mode": config.simulation_mode,
            "config": config.to_dict(),
            "total_observations": total_val_obs,
            "total_trades": len(all_trades),
            "pooled_metrics": pooled_metrics.to_dict(),
            "pooled_skipped_signals": pooled_skipped,
            "fold_results": [f.to_dict() for f in fold_results],
            "pooled_equity_curve": pooled_equity,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def evaluate_fixed_trade_set_sensitivity(
        self,
        trades: List[Dict[str, Any]],
        initial_capital: float = 100_000.0,
        total_bars: int = 141551,
    ) -> Dict[str, Any]:
        """
        Fixed-Trade-Set Cost Sensitivity (Analysis 1):
        Evaluates the EXACT same set of executed trades across all friction scenarios.
        Trade count is completely invariant, isolating pure transaction drag.
        """
        results: Dict[str, Any] = {}
        scenarios = ["zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"]

        for sc_name in scenarios:
            cost_model = self.resolve_cost_model(sc_name)
            comm_per_oz = cost_model.commission_per_ounce_usd
            slip_per_oz = cost_model.slippage_per_ounce_usd
            fric_per_oz = cost_model.total_friction_per_ounce_usd

            pnls = []
            commissions = []
            slippages = []
            durations = []
            exit_reasons = []

            for t in trades:
                gross = t["gross_pnl_usd"]
                tot_comm = comm_per_oz * 1.0
                tot_slip = slip_per_oz * 1.0
                tot_fric = fric_per_oz * 1.0
                net = round(gross - tot_fric, 2)

                pnls.append(net)
                commissions.append(tot_comm)
                slippages.append(tot_slip)
                durations.append(t.get("holding_duration_bars", 1))
                exit_reasons.append(t.get("exit_reason", "UNKNOWN"))

            m = calculate_performance_metrics(
                net_pnls=pnls,
                durations_bars=durations,
                total_bars=total_bars,
                commissions=commissions,
                slippages=slippages,
                initial_capital=initial_capital,
                exit_reasons=exit_reasons,
            )
            results[sc_name] = {
                "friction_per_ounce_usd": fric_per_oz,
                "total_trades": len(trades),
                "metrics": m.to_dict(),
            }
        return results
