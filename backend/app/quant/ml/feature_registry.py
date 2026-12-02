"""
Phase 16.0: Centralized Feature Registry & Causal Feature Computation Engine.

Provides:
- Canonical FeatureDefinition metadata registry across all XAU/USD feature families
  (Price, Volatility, Momentum, Trend, Volume/Activity, Spread/Market-Quality, Multi-Timeframe).
- Explicit warmup requirements, lookback windows, observation/availability timestamp contracts,
  missing-data behavior, and causal validity rules.
- CausalFeatureComputer enforcing strictly past-only computation, zero future shifting/backfilling,
  explicit warmup NaN masking, and multi-timeframe completion-boundary alignment.
- Direct integration with Phase 15.4.4 detect_global_dataset_leakage and causal perturbation probes.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd

from backend.app.quant.experiments.provenance import compute_canonical_config_hash, sanitize_json_payload
from backend.app.quant.features.alignment import MultiTimeframeAligner
from backend.app.quant.features.sessions import GoldMarketSessionClassifier
from backend.app.quant.ml.schemas import CATEGORICAL_FEATURES, FEATURE_ALLOWLIST, NUMERIC_FEATURES, validate_feature_columns
from backend.app.quant.timing import validate_decision_timestamp
from backend.app.quant.validation.schemas import (
    LeakageFinding,
    ObservationTimestampRecord,
)


class FeatureCategory(str, Enum):
    """Canonical quantitative feature taxonomy."""
    PRICE = "PRICE"
    VOLATILITY = "VOLATILITY"
    MOMENTUM = "MOMENTUM"
    TREND = "TREND"
    VOLUME_ACTIVITY = "VOLUME_ACTIVITY"
    SPREAD_MARKET_QUALITY = "SPREAD_MARKET_QUALITY"
    MULTI_TIMEFRAME = "MULTI_TIMEFRAME"
    SESSION_REGIME = "SESSION_REGIME"


class MissingDataPolicy(str, Enum):
    """Explicit missing-data behavior preventing accidental forward/backward lookahead."""
    PROPAGATE_NAN = "PROPAGATE_NAN"
    FORWARD_FILL_CAUSAL_BOUNDED = "FORWARD_FILL_CAUSAL_BOUNDED"
    REJECT_MISSING = "REJECT_MISSING"
    NAN_IF_NO_GENUINE_VOLUME = "NAN_IF_NO_GENUINE_VOLUME"


class CausalityViolationError(ValueError):
    """Raised when non-causal shifting, lookahead naming, or availability violations occur."""
    pass


@dataclass(frozen=True)
class FeatureDefinition:
    """Complete governance and mathematical contract for a single ML feature."""
    feature_id: str
    name: str
    version: str
    category: FeatureCategory
    mathematical_definition: str
    input_dependencies: Tuple[str, ...]
    lookback_window_bars: int
    timeframe: str
    observation_timestamp_contract: str
    information_availability_rule: str
    warmup_bars: int
    missing_data_policy: MissingDataPolicy
    causal_validity_rules: Tuple[str, ...]
    is_categorical: bool = False
    requires_genuine_volume: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_json_payload({
            **asdict(self),
            "category": self.category.value,
            "missing_data_policy": self.missing_data_policy.value,
            "input_dependencies": list(self.input_dependencies),
            "causal_validity_rules": list(self.causal_validity_rules),
        })


class FeatureRegistry:
    """Centralized catalog of versioned, causal XAU/USD ML feature definitions."""

    def __init__(self, load_defaults: bool = True) -> None:
        self._features: Dict[str, FeatureDefinition] = {}
        if load_defaults:
            self._register_default_xauusd_features()

    def register_feature(self, feat: FeatureDefinition) -> None:
        if feat.warmup_bars < 0 or feat.lookback_window_bars < 0:
            raise ValueError(f"Negative lookback/warmup forbidden for feature '{feat.feature_id}'.")
        if feat.warmup_bars < feat.lookback_window_bars:
            raise ValueError(
                f"warmup_bars ({feat.warmup_bars}) cannot be less than lookback_window_bars ({feat.lookback_window_bars}) for '{feat.feature_id}'."
            )
        # Validate name against Phase 4 target/lookahead prohibitions where applicable
        if feat.feature_id not in CATEGORICAL_FEATURES and feat.feature_id not in NUMERIC_FEATURES:
            # Non-allowlisted custom research feature still validated against target leakage
            validate_feature_columns([feat.feature_id])
        self._features[feat.feature_id] = feat

    def get(self, feature_id: str) -> Optional[FeatureDefinition]:
        return self._features.get(feature_id)

    def list_features(self, category: Optional[FeatureCategory] = None) -> List[FeatureDefinition]:
        items = list(self._features.values())
        if category is not None:
            items = [f for f in items if f.category == category]
        return sorted(items, key=lambda x: (x.category.value, x.feature_id))

    def compute_feature_set_fingerprint(self, feature_ids: Sequence[str]) -> str:
        """Deterministic 64-hex SHA-256 fingerprint across ordered feature specs and versions."""
        specs: List[Dict[str, Any]] = []
        for fid in sorted(set(feature_ids)):
            f = self._features.get(fid)
            if f is None:
                specs.append({"feature_id": fid, "status": "UNREGISTERED_CUSTOM"})
            else:
                specs.append(f.to_dict())
        return compute_canonical_config_hash({"features": specs})

    def get_max_warmup_bars(self, feature_ids: Sequence[str]) -> int:
        if not feature_ids:
            return 0
        return max(
            (self._features[fid].warmup_bars for fid in feature_ids if fid in self._features),
            default=0,
        )

    def _register_default_xauusd_features(self) -> None:
        base_obs = "Bar close timestamp t_obs in canonical UTC (timezone-aware)"
        base_avail = "Available immediately at bar completion (t_avail >= t_obs); zero lookahead"
        htf_avail = "Available strictly after HTF bar completion (tau_HTF <= t_obs) via backward asof"
        past_only = ("Uses strictly observations <= t_obs", "Zero negative shifts or centered windows")

        defaults: List[FeatureDefinition] = [
            # PRICE
            FeatureDefinition(
                feature_id="close",
                name="Bar Close Price",
                version="1.0.0",
                category=FeatureCategory.PRICE,
                mathematical_definition="C_t = closing mid/quote price at bar t",
                input_dependencies=("close",),
                lookback_window_bars=1,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=1,
                missing_data_policy=MissingDataPolicy.REJECT_MISSING,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="log_ret_1",
                name="1-Bar Log Return",
                version="1.0.0",
                category=FeatureCategory.PRICE,
                mathematical_definition="r_t^(1) = ln(C_t / C_{t-1})",
                input_dependencies=("close",),
                lookback_window_bars=2,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=2,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="log_ret_12",
                name="12-Bar Log Return (1H on M5)",
                version="1.0.0",
                category=FeatureCategory.PRICE,
                mathematical_definition="r_t^(12) = ln(C_t / C_{t-12})",
                input_dependencies=("close",),
                lookback_window_bars=13,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=13,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="candle_body",
                name="Candle Real Body",
                version="1.0.0",
                category=FeatureCategory.PRICE,
                mathematical_definition="Body_t = |C_t - O_t|",
                input_dependencies=("open", "close"),
                lookback_window_bars=1,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=1,
                missing_data_policy=MissingDataPolicy.REJECT_MISSING,
                causal_validity_rules=past_only,
            ),
            # VOLATILITY
            FeatureDefinition(
                feature_id="atr_14",
                name="Average True Range (14)",
                version="1.0.0",
                category=FeatureCategory.VOLATILITY,
                mathematical_definition="SMA 14-bar causal rolling mean of TR_t = max(H_t-L_t, |H_t-C_{t-1}|, |L_t-C_{t-1}|)",
                input_dependencies=("high", "low", "close"),
                lookback_window_bars=14,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=15,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="realized_vol_12",
                name="Realized Rolling Volatility (12 Bars)",
                version="1.0.0",
                category=FeatureCategory.VOLATILITY,
                mathematical_definition="sigma_t^(12) = sqrt((1/11) * sum_{k=0..11} (r_{t-k} - rbar)^2)",
                input_dependencies=("close",),
                lookback_window_bars=13,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=14,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="parkinson_vol_14",
                name="Parkinson Range Volatility Estimator (14)",
                version="1.0.0",
                category=FeatureCategory.VOLATILITY,
                mathematical_definition="sqrt((1/(4*14*ln(2))) * sum_{k=0..13} (ln(H_{t-k}/L_{t-k}))^2)",
                input_dependencies=("high", "low"),
                lookback_window_bars=14,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=14,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="bb_bandwidth_20",
                name="Bollinger Band Width (20, 2.0)",
                version="1.0.0",
                category=FeatureCategory.VOLATILITY,
                mathematical_definition="4 * std_20(C_t) / sma_20(C_t)",
                input_dependencies=("close",),
                lookback_window_bars=20,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=20,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            # MOMENTUM
            FeatureDefinition(
                feature_id="rsi_14",
                name="Relative Strength Index (14)",
                version="1.0.0",
                category=FeatureCategory.MOMENTUM,
                mathematical_definition="100 - 100 / (1 + RS_14) via causal Wilder/EMA gain-loss ratio",
                input_dependencies=("close",),
                lookback_window_bars=15,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=28,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="macd_hist",
                name="MACD Histogram (12, 26, 9)",
                version="1.0.0",
                category=FeatureCategory.MOMENTUM,
                mathematical_definition="MACD_t = EMA_12(C_t) - EMA_26(C_t); Hist_t = MACD_t - EMA_9(MACD_t)",
                input_dependencies=("close",),
                lookback_window_bars=35,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=35,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="roc_6",
                name="6-Bar Rate of Change",
                version="1.0.0",
                category=FeatureCategory.MOMENTUM,
                mathematical_definition="ROC_t^(6) = (C_t - C_{t-6}) / C_{t-6}",
                input_dependencies=("close",),
                lookback_window_bars=7,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=7,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            # TREND
            FeatureDefinition(
                feature_id="ema_9",
                name="Exponential Moving Average (9)",
                version="1.0.0",
                category=FeatureCategory.TREND,
                mathematical_definition="EMA_t^(9) = alpha * C_t + (1 - alpha) * EMA_{t-1}^(9), alpha=2/10",
                input_dependencies=("close",),
                lookback_window_bars=9,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=9,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="ema_50",
                name="Exponential Moving Average (50)",
                version="1.0.0",
                category=FeatureCategory.TREND,
                mathematical_definition="EMA_t^(50) causal recursive filter",
                input_dependencies=("close",),
                lookback_window_bars=50,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=50,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="ema_200",
                name="Exponential Moving Average (200)",
                version="1.0.0",
                category=FeatureCategory.TREND,
                mathematical_definition="EMA_t^(200) causal recursive filter",
                input_dependencies=("close",),
                lookback_window_bars=200,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=200,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            FeatureDefinition(
                feature_id="adx_14",
                name="Average Directional Index (14)",
                version="1.0.0",
                category=FeatureCategory.TREND,
                mathematical_definition="Wilder smoothed DX_14 from +DM/-DM directional movement",
                input_dependencies=("high", "low", "close"),
                lookback_window_bars=28,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=28,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            # VOLUME & ACTIVITY (strictly when genuine tick/volume exists)
            FeatureDefinition(
                feature_id="volume",
                name="Genuine Tick/Trade Activity Volume",
                version="1.0.0",
                category=FeatureCategory.VOLUME_ACTIVITY,
                mathematical_definition="V_t = genuine observed tick or exchange activity count in bar t (never synthetic)",
                input_dependencies=("volume",),
                lookback_window_bars=1,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=1,
                missing_data_policy=MissingDataPolicy.NAN_IF_NO_GENUINE_VOLUME,
                causal_validity_rules=("Never manufactured if provider lacks volume feed",),
                requires_genuine_volume=True,
            ),
            # SPREAD & MARKET QUALITY
            FeatureDefinition(
                feature_id="spread",
                name="Quoted Bid/Ask Spread (USD/oz)",
                version="1.0.0",
                category=FeatureCategory.SPREAD_MARKET_QUALITY,
                mathematical_definition="S_t = Ask_t - Bid_t using genuine two-sided quotes",
                input_dependencies=("bid", "ask"),
                lookback_window_bars=1,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=1,
                missing_data_policy=MissingDataPolicy.REJECT_MISSING,
                causal_validity_rules=("Requires genuine Bid & Ask >= 0 spread invariant",),
            ),
            FeatureDefinition(
                feature_id="spread_to_atr",
                name="Spread Normalized by ATR(14)",
                version="1.0.0",
                category=FeatureCategory.SPREAD_MARKET_QUALITY,
                mathematical_definition="S_t / max(ATR_14(t), eps)",
                input_dependencies=("bid", "ask", "high", "low", "close"),
                lookback_window_bars=14,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=15,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=past_only,
            ),
            # MULTI-TIMEFRAME
            FeatureDefinition(
                feature_id="m15_atr_14",
                name="M15 Completed-Bar ATR(14)",
                version="1.0.0",
                category=FeatureCategory.MULTI_TIMEFRAME,
                mathematical_definition="Last closed M15 ATR(14) matched backward at tau_M15 <= t_M5",
                input_dependencies=("m15_high", "m15_low", "m15_close"),
                lookback_window_bars=14,
                timeframe="M15->M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=htf_avail,
                warmup_bars=45,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=("Reuses MultiTimeframeAligner backward merge", "Zero intra-bar HTF peek"),
            ),
            FeatureDefinition(
                feature_id="h1_ema_50",
                name="H1 Completed-Bar EMA(50)",
                version="1.0.0",
                category=FeatureCategory.MULTI_TIMEFRAME,
                mathematical_definition="Last closed H1 EMA(50) matched backward at tau_H1 <= t_M5",
                input_dependencies=("h1_close",),
                lookback_window_bars=50,
                timeframe="H1->M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=htf_avail,
                warmup_bars=200,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=("Reuses MultiTimeframeAligner backward merge", "Zero intra-bar HTF peek"),
            ),
            FeatureDefinition(
                feature_id="h4_market_regime",
                name="H4 Completed-Bar Market Regime",
                version="1.0.0",
                category=FeatureCategory.MULTI_TIMEFRAME,
                mathematical_definition="Last closed H4 regime classification matched backward at tau_H4 <= t_M5",
                input_dependencies=("h4_market_regime",),
                lookback_window_bars=1,
                timeframe="H4->M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=htf_avail,
                warmup_bars=1,
                missing_data_policy=MissingDataPolicy.PROPAGATE_NAN,
                causal_validity_rules=("Point-in-time completed HTF candle boundary only",),
                is_categorical=True,
            ),
            FeatureDefinition(
                feature_id="session_name",
                name="Gold Market Session Classification",
                version="1.0.0",
                category=FeatureCategory.SESSION_REGIME,
                mathematical_definition="Deterministic UTC/London/NY calendar classification of t_obs",
                input_dependencies=("timestamp",),
                lookback_window_bars=1,
                timeframe="M5",
                observation_timestamp_contract=base_obs,
                information_availability_rule=base_avail,
                warmup_bars=1,
                missing_data_policy=MissingDataPolicy.REJECT_MISSING,
                causal_validity_rules=("Pure deterministic function of observation timestamp",),
                is_categorical=True,
            ),
        ]
        for fd in defaults:
            self._features[fd.feature_id] = fd


class CausalFeatureComputer:
    """
    Causal feature evaluation wrapper enforcing:
    - Monotonic timezone-aware UTC timestamps.
    - Strictly backward-looking indicator math (zero centered/future windows).
    - Explicit warmup NaN exclusions.
    - Point-in-time MTF alignment via MultiTimeframeAligner.
    - Direct verification against Phase 15.4.4 leakage detector.
    """

    _TIMEFRAME_DELTAS: Dict[str, timedelta] = {
        "M1": timedelta(minutes=1),
        "M5": timedelta(minutes=5),
        "M15": timedelta(minutes=15),
        "M30": timedelta(minutes=30),
        "H1": timedelta(hours=1),
        "H4": timedelta(hours=4),
        "D1": timedelta(days=1),
    }

    def __init__(self, registry: Optional[FeatureRegistry] = None) -> None:
        self.registry = registry or FeatureRegistry()
        self.aligner = MultiTimeframeAligner(base_tf="M5")
        self.session_classifier = GoldMarketSessionClassifier()

    @staticmethod
    def _validate_ohlc_integrity(
        open_px: pd.Series,
        high: pd.Series,
        low: pd.Series,
        close: pd.Series,
    ) -> None:
        for col_name, series in (("open", open_px), ("high", high), ("low", low), ("close", close)):
            arr = series.to_numpy(dtype=np.float64)
            if np.isinf(arr).any():
                raise CausalityViolationError(f"Non-finite +/-inf detected in OHLC column '{col_name}'.")
            finite_vals = arr[np.isfinite(arr)]
            if (finite_vals <= 0.0).any():
                raise CausalityViolationError(f"Non-positive price (<= 0) detected in OHLC column '{col_name}'.")
        valid_hl = high.notna() & low.notna()
        if (high[valid_hl] < low[valid_hl]).any():
            raise CausalityViolationError("Invalid candle geometry: high < low detected.")

    @staticmethod
    def _compute_causal_wilder_adx(
        high: pd.Series,
        low: pd.Series,
        close: pd.Series,
        tr: pd.Series,
    ) -> pd.Series:
        """Causal Wilder 14-period ADX matching TechnicalIndicatorEngine smoothing without future leakage."""
        prev_high = high.shift(1)
        prev_low = low.shift(1)
        up_move = high - prev_high
        down_move = prev_low - low

        plus_dm = pd.Series(
            np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
            index=close.index,
            dtype=np.float64,
        )
        minus_dm = pd.Series(
            np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
            index=close.index,
            dtype=np.float64,
        )
        # Preserve NaN where directional inputs are uninitialized/missing
        invalid_dm = prev_high.isna() | prev_low.isna() | high.isna() | low.isna()
        plus_dm[invalid_dm] = np.nan
        minus_dm[invalid_dm] = np.nan

        tr_smooth = tr.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()
        plus_dm_smooth = plus_dm.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()
        minus_dm_smooth = minus_dm.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()

        denom_tr = tr_smooth.clip(lower=1e-8)
        plus_di = 100.0 * (plus_dm_smooth / denom_tr)
        minus_di = 100.0 * (minus_dm_smooth / denom_tr)
        dx = 100.0 * ((plus_di - minus_di).abs() / (plus_di + minus_di).clip(lower=1e-8))
        return dx.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()

    @staticmethod
    def validate_utc_chronology(df: pd.DataFrame, ts_col: str = "timestamp") -> pd.Series:
        if ts_col not in df.columns:
            raise CausalityViolationError(f"Missing required timestamp column '{ts_col}'.")
        if df.empty:
            raise CausalityViolationError("Input DataFrame cannot be empty.")

        parsed = [validate_decision_timestamp(v) for v in df[ts_col].tolist()]
        ts_series = pd.Series(parsed, index=df.index)
        if not ts_series.is_monotonic_increasing:
            raise CausalityViolationError("Timestamps must be strictly monotonically increasing in UTC.")
        if ts_series.duplicated().any():
            raise CausalityViolationError("Duplicate observation timestamps detected.")
        return ts_series

    def compute_causal_features(
        self,
        df_base: pd.DataFrame,
        *,
        feature_ids: Optional[Sequence[str]] = None,
        htf_data: Optional[Dict[str, pd.DataFrame]] = None,
        htf_timestamp_convention: str = "bar_close",
        htf_timestamp_conventions: Optional[Dict[str, str]] = None,
        allow_partial_htf: bool = False,
        apply_warmup_mask: bool = True,
        require_genuine_volume: bool = False,
    ) -> pd.DataFrame:
        """
        Computes registered causal features from OHLC / bid-ask series without lookahead.
        Marks warmup rows explicitly via `is_warmup_excluded`.

        `htf_timestamp_convention` / `htf_timestamp_conventions` accepts:
        - `"bar_close"` (default): HTF timestamps already mark completed candle close times.
        - `"interval_start"`: HTF timestamps mark candle open time and are shifted forward by
          candle duration (`M1`/`M5`/`M15`/`M30`/`H1`/`H4`/`D1`) to true completion availability
          before causal backward as-of merge.
        """
        ts_series = self.validate_utc_chronology(df_base, "timestamp")
        out = df_base.copy()
        out["timestamp"] = ts_series

        close = pd.to_numeric(out["close"], errors="coerce")
        high = pd.to_numeric(out["high"], errors="coerce")
        low = pd.to_numeric(out["low"], errors="coerce")
        open_px = pd.to_numeric(out["open"], errors="coerce")
        self._validate_ohlc_integrity(open_px, high, low, close)

        # Strict causal core indicators
        prev_close = close.shift(1)
        out["log_ret_1"] = np.log(close / prev_close)
        out["log_ret_12"] = np.log(close / close.shift(12))
        out["candle_body"] = (close - open_px).abs()

        tr = pd.concat(
            [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
            axis=1,
        ).max(axis=1)
        out["atr_14"] = tr.rolling(window=14, min_periods=14).mean()
        out["realized_vol_12"] = out["log_ret_1"].rolling(window=12, min_periods=12).std(ddof=1)
        log_hl = np.log(high / low)
        out["parkinson_vol_14"] = np.sqrt(
            (1.0 / (4.0 * 14.0 * np.log(2.0))) * (log_hl ** 2).rolling(window=14, min_periods=14).sum()
        )
        sma20 = close.rolling(window=20, min_periods=20).mean()
        std20 = close.rolling(window=20, min_periods=20).std(ddof=0)
        out["bb_bandwidth_20"] = (4.0 * std20) / sma20.replace(0.0, np.nan)

        delta = close.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        # Boundary limits where EWM avg_loss == 0 once warmup satisfied
        flat_zero = gain.notna() & loss.notna() & (gain == 0.0) & (loss == 0.0)
        pure_gain = gain.notna() & loss.notna() & (gain > 0.0) & (loss == 0.0)
        rsi = rsi.mask(flat_zero, 50.0).mask(pure_gain, 100.0)
        out["rsi_14"] = rsi

        ema12 = close.ewm(span=12, adjust=False, min_periods=12).mean()
        ema26 = close.ewm(span=26, adjust=False, min_periods=26).mean()
        macd_line = ema12 - ema26
        macd_sig = macd_line.ewm(span=9, adjust=False, min_periods=9).mean()
        out["macd_hist"] = macd_line - macd_sig
        out["roc_6"] = (close - close.shift(6)) / close.shift(6).replace(0.0, np.nan)

        out["ema_9"] = close.ewm(span=9, adjust=False, min_periods=9).mean()
        out["ema_50"] = close.ewm(span=50, adjust=False, min_periods=50).mean()
        out["ema_200"] = close.ewm(span=200, adjust=False, min_periods=200).mean()
        out["adx_14"] = self._compute_causal_wilder_adx(high, low, close, tr)
        out["session_name"] = [
            self.session_classifier.classify_timestamp(
                ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
            )["session_name"]
            for ts in ts_series
        ]

        if "bid" in out.columns and "ask" in out.columns:
            bid_px = pd.to_numeric(out["bid"], errors="coerce")
            ask_px = pd.to_numeric(out["ask"], errors="coerce")
            if np.isinf(bid_px.to_numpy(dtype=np.float64)).any() or np.isinf(ask_px.to_numpy(dtype=np.float64)).any():
                raise CausalityViolationError("Non-finite +/-inf detected in bid/ask quote series.")
            spread = ask_px - bid_px
            if (spread.dropna() < 0).any():
                raise CausalityViolationError("Crossed bid/ask spread (ask < bid) detected.")
            out["spread"] = spread
            out["spread_to_atr"] = spread / out["atr_14"].clip(lower=1e-8)

        # Do not manufacture volume if missing
        if "volume" not in out.columns:
            if require_genuine_volume:
                raise CausalityViolationError("Volume feature requested without genuine volume observations.")
            out["volume"] = np.nan

        # Multi-timeframe point-in-time completion-boundary alignment (tau_HTF_available <= t_obs)
        if htf_data:
            validated_htf: Dict[str, pd.DataFrame] = {}
            for tf, hdf in htf_data.items():
                htf_ts = self.validate_utc_chronology(hdf, "timestamp")
                hdf_clean = hdf.copy()
                hdf_clean["timestamp"] = htf_ts

                if not allow_partial_htf:
                    if "is_partial" in hdf_clean.columns and bool(hdf_clean["is_partial"].fillna(False).astype(bool).any()):
                        raise CausalityViolationError(
                            f"Partial/incomplete higher-timeframe candle rejected for '{tf}'."
                        )
                    if "is_complete" in hdf_clean.columns and not bool(hdf_clean["is_complete"].fillna(False).astype(bool).all()):
                        raise CausalityViolationError(
                            f"Incomplete higher-timeframe candle rejected for '{tf}'."
                        )

                conv = (htf_timestamp_conventions or {}).get(tf, htf_timestamp_convention)
                if "available_at_utc" in hdf_clean.columns:
                    avail_ts = self.validate_utc_chronology(hdf_clean, "available_at_utc")
                    if (avail_ts < htf_ts).any():
                        raise CausalityViolationError(
                            f"HTF availability timestamp precedes candle timestamp for '{tf}'."
                        )
                    hdf_clean["timestamp"] = avail_ts
                elif conv == "interval_start":
                    tf_key = tf.upper()
                    if tf_key not in self._TIMEFRAME_DELTAS:
                        raise CausalityViolationError(
                            f"Unknown HTF timeframe '{tf}' for interval_start completion shift."
                        )
                    hdf_clean["timestamp"] = htf_ts + self._TIMEFRAME_DELTAS[tf_key]
                elif conv != "bar_close":
                    raise CausalityViolationError(
                        f"Unsupported htf_timestamp_convention '{conv}' (expected 'bar_close' or 'interval_start')."
                    )
                validated_htf[tf] = hdf_clean
            out = self.aligner.align(out, validated_htf)

        selected_ids = list(feature_ids) if feature_ids else [
            c for c in ("close", "log_ret_1", "log_ret_12", "atr_14", "realized_vol_12", "rsi_14", "ema_9")
            if c in out.columns
        ]
        max_warmup = self.registry.get_max_warmup_bars(selected_ids)
        out["observation_timestamp_utc"] = out["timestamp"]
        out["information_available_utc"] = out["timestamp"]
        out["is_warmup_excluded"] = False
        if apply_warmup_mask and max_warmup > 1:
            warmup_cutoff = min(len(out), max_warmup - 1)
            if warmup_cutoff > 0:
                out.loc[out.index[:warmup_cutoff], "is_warmup_excluded"] = True
                for fid in selected_ids:
                    if fid in out.columns and fid not in ("close", "open", "high", "low", "spread", "volume", "session_name"):
                        out.loc[out.index[:warmup_cutoff], fid] = np.nan

        return out

    @staticmethod
    def audit_feature_causality(
        df_base: pd.DataFrame,
        compute_matrix_fn: Callable[[np.ndarray], np.ndarray],
        *,
        feature_columns: Sequence[str],
        label_horizon_seconds: float = 1200.0,
    ) -> List[LeakageFinding]:
        """
        Integrates Phase 16.0 feature computation with Phase 15.4.4 detect_global_dataset_leakage,
        evaluating causal perturbation invariance (mutating strictly future t > k must NOT alter features <= k).
        """
        from backend.app.quant.validation.leakage_detector import detect_global_dataset_leakage

        ts_list = [validate_decision_timestamp(t).to_pydatetime() for t in df_base["timestamp"].tolist()]
        records = [
            ObservationTimestampRecord(
                index=i,
                observation_timestamp_utc=dt,
                label_start_timestamp_utc=dt + timedelta(seconds=60.0),
                label_end_timestamp_utc=dt + timedelta(seconds=label_horizon_seconds),
                information_available_utc=dt + timedelta(seconds=label_horizon_seconds),
            )
            for i, dt in enumerate(ts_list)
        ]
        raw_close = pd.to_numeric(df_base["close"], errors="coerce").to_numpy(dtype=np.float64)
        return detect_global_dataset_leakage(
            records=records,
            feature_columns=list(feature_columns),
            feature_source_timestamps=ts_list,
            feature_generator_probe=compute_matrix_fn,
            probe_raw_inputs=raw_close,
        )
