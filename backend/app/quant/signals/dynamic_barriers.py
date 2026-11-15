"""
Phase 5 Intelligent Signal & Risk Management Engine.
Milestone 2: Dynamic ATR Triple-Barrier Adaptation & Regime-Conditioned Barrier Profiles.

Provides point-in-time, causal, and risk-conditioned calculation of executable triple barriers:
1. Executable-side pricing (BUY: Ask entry, Bid stop/target; SELL: Bid entry, Ask stop/target).
2. Volatility regime-conditioned profiles (LOW, NORMAL, EXPANDING; EXTREME and UNKNOWN rejected).
3. Structural swing pivot anchoring (confirmed swing low for BUY, confirmed swing high for SELL).
4. Decimal-safe directionally conservative tick rounding with post-rounding R:R revalidation.
5. Non-overlapping transaction cost treatment without double-counting bid/ask spread.
6. Timezone-safe vertical barrier expiration timestamps.
7. Strict fail-closed validation with explicit typed rejection reasons.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from enum import Enum
import hashlib
import json
import math
from typing import Any, Dict, List, Literal, Optional, Union

from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.signals.regime_evaluator import (
    MarketQuality,
    RegimeEvaluationResult,
    TrendState,
    VolatilityState,
)


class QuoteSide(str, Enum):
    """Executable quote side provenance."""
    BID = "BID"
    ASK = "ASK"
    MID = "MID"


class PivotType(str, Enum):
    """Structural swing pivot classification."""
    SWING_LOW = "SWING_LOW"
    SWING_HIGH = "SWING_HIGH"


@dataclass(frozen=True)
class StructuralPivot:
    """
    Validated structural price pivot with point-in-time causal verification metadata.
    All timestamps must be timezone-aware UTC datetimes.
    """
    pivot_type: PivotType
    price: float
    pivot_at: datetime
    confirmed_at: datetime
    available_at: datetime
    quote_side: QuoteSide
    is_confirmed: bool = True


@dataclass(frozen=True)
class ExecutableQuote:
    """
    Validated point-in-time executable quote and local volatility snapshot.
    All timestamps must be timezone-aware UTC datetimes.
    """
    timestamp: datetime
    bid: float
    ask: float
    atr_14: float

    @property
    def spread(self) -> float:
        """Observable quote spread in USD/oz."""
        return round(self.ask - self.bid, 6)


@dataclass(frozen=True)
class RegimeBarrierProfile:
    """
    Volatility regime-conditioned barrier profile parameters.
    Values represent quantitative research hypotheses, not empirically optimized trading edges.
    """
    regime: VolatilityState
    atr_stop_multiplier: float
    target_rr_multiplier: float
    structural_buffer_price: float
    max_holding_duration: timedelta
    version: str = "v1.0.0"

    def __init__(
        self,
        regime: VolatilityState,
        atr_stop_multiplier: float,
        target_rr_multiplier: float,
        structural_buffer_price: Optional[float] = None,
        max_holding_duration: timedelta = timedelta(hours=2),
        version: str = "v1.0.0",
        structural_buffer_pts: Optional[float] = None,
    ):
        if structural_buffer_price is not None:
            buf = structural_buffer_price
        elif structural_buffer_pts is not None:
            buf = structural_buffer_pts
        else:
            buf = 0.5
        object.__setattr__(self, "regime", regime)
        object.__setattr__(self, "atr_stop_multiplier", float(atr_stop_multiplier))
        object.__setattr__(self, "target_rr_multiplier", float(target_rr_multiplier))
        object.__setattr__(self, "structural_buffer_price", float(buf))
        object.__setattr__(self, "max_holding_duration", max_holding_duration)
        object.__setattr__(self, "version", version)

    @property
    def structural_buffer_pts(self) -> float:
        """Deprecated backward-compatible alias for structural_buffer_price."""
        return self.structural_buffer_price


@dataclass(frozen=True)
class DynamicBarrierConfig:
    """
    Master configuration for dynamic barrier calculation.
    """
    version: str = "v1.0.0"
    profiles: Dict[VolatilityState, RegimeBarrierProfile] = field(default_factory=lambda: {
        VolatilityState.LOW: RegimeBarrierProfile(
            regime=VolatilityState.LOW,
            atr_stop_multiplier=1.2,
            target_rr_multiplier=1.8,
            structural_buffer_price=0.5,
            max_holding_duration=timedelta(hours=4),
            version="v1.0.0",
        ),
        VolatilityState.NORMAL: RegimeBarrierProfile(
            regime=VolatilityState.NORMAL,
            atr_stop_multiplier=1.5,
            target_rr_multiplier=1.7,
            structural_buffer_price=0.75,
            max_holding_duration=timedelta(hours=2),
            version="v1.0.0",
        ),
        VolatilityState.EXPANDING: RegimeBarrierProfile(
            regime=VolatilityState.EXPANDING,
            atr_stop_multiplier=2.0,
            target_rr_multiplier=1.5,
            structural_buffer_price=1.0,
            max_holding_duration=timedelta(hours=1),
            version="v1.0.0",
        ),
    })
    allow_atr_only_fallback: bool = False
    max_pivot_age_seconds: float = 86400.0          # 24 hours
    max_quote_staleness_seconds: float = 900.0      # 15 minutes
    max_stop_distance_price: float = 50.0           # Policy maximum stop distance in USD/oz

    def __init__(
        self,
        version: str = "v1.0.0",
        profiles: Optional[Dict[VolatilityState, RegimeBarrierProfile]] = None,
        allow_atr_only_fallback: bool = False,
        max_pivot_age_seconds: float = 86400.0,
        max_quote_staleness_seconds: float = 900.0,
        max_stop_distance_price: Optional[float] = None,
        max_stop_distance_pts: Optional[float] = None,
    ):
        if max_stop_distance_price is not None:
            max_p = max_stop_distance_price
        elif max_stop_distance_pts is not None:
            max_p = max_stop_distance_pts
        else:
            max_p = 50.0

        if profiles is None:
            profiles = {
                VolatilityState.LOW: RegimeBarrierProfile(
                    regime=VolatilityState.LOW,
                    atr_stop_multiplier=1.2,
                    target_rr_multiplier=1.8,
                    structural_buffer_price=0.5,
                    max_holding_duration=timedelta(hours=4),
                    version="v1.0.0",
                ),
                VolatilityState.NORMAL: RegimeBarrierProfile(
                    regime=VolatilityState.NORMAL,
                    atr_stop_multiplier=1.5,
                    target_rr_multiplier=1.7,
                    structural_buffer_price=0.75,
                    max_holding_duration=timedelta(hours=2),
                    version="v1.0.0",
                ),
                VolatilityState.EXPANDING: RegimeBarrierProfile(
                    regime=VolatilityState.EXPANDING,
                    atr_stop_multiplier=2.0,
                    target_rr_multiplier=1.5,
                    structural_buffer_price=1.0,
                    max_holding_duration=timedelta(hours=1),
                    version="v1.0.0",
                ),
            }
        object.__setattr__(self, "version", version)
        object.__setattr__(self, "profiles", profiles)
        object.__setattr__(self, "allow_atr_only_fallback", allow_atr_only_fallback)
        object.__setattr__(self, "max_pivot_age_seconds", float(max_pivot_age_seconds))
        object.__setattr__(self, "max_quote_staleness_seconds", float(max_quote_staleness_seconds))
        object.__setattr__(self, "max_stop_distance_price", float(max_p))

    @property
    def max_stop_distance_pts(self) -> float:
        """Deprecated backward-compatible alias for max_stop_distance_price."""
        return self.max_stop_distance_price

    @property
    def config_fingerprint(self) -> str:
        """
        Deterministic canonical SHA-256 fingerprint across all material configuration parameters.
        Returns a 16-character hexadecimal digest.
        """
        canonical_dict = {
            "version": self.version,
            "allow_atr_only_fallback": self.allow_atr_only_fallback,
            "max_pivot_age_seconds": float(self.max_pivot_age_seconds),
            "max_quote_staleness_seconds": float(self.max_quote_staleness_seconds),
            "max_stop_distance_price": float(self.max_stop_distance_price),
            "profiles": {
                regime.value: {
                    "regime": profile.regime.value,
                    "atr_stop_multiplier": float(profile.atr_stop_multiplier),
                    "target_rr_multiplier": float(profile.target_rr_multiplier),
                    "structural_buffer_price": float(profile.structural_buffer_price),
                    "max_holding_duration_seconds": float(profile.max_holding_duration.total_seconds()),
                    "version": profile.version,
                }
                for regime, profile in sorted(self.profiles.items(), key=lambda item: item[0].value)
            },
        }
        canonical_json = json.dumps(canonical_dict, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class DynamicBarrierOutput:
    """
    Complete deterministic output of dynamic barrier calculation.
    """
    is_accepted: bool
    direction: str                                  # "BUY" or "SELL"
    entry_reference_price: float
    stop_loss_price: float
    take_profit_price: float
    vertical_barrier_at: datetime
    trade_stop_risk_price: float                    # USD/oz (P_entry - P_stop for BUY, P_stop - P_entry for SELL)
    trade_target_reward_price: float                # USD/oz (P_target - P_entry for BUY, P_entry - P_target for SELL)
    broker_sl_placement_distance_price: float       # USD/oz (P_exit_quote - P_stop for BUY, P_stop - P_exit_quote for SELL)
    broker_tp_placement_distance_price: float       # USD/oz (P_target - P_exit_quote for BUY, P_exit_quote - P_target for SELL)
    round_turn_friction_usd: float
    gross_reward_to_risk: float
    cost_adjusted_reward_to_risk: Optional[float]
    tick_rounding_details: Dict[str, Any]
    volatility_regime: VolatilityState
    profile_version: str
    config_fingerprint: str
    rejection_reasons: List[str]
    provenance: Dict[str, Any]

    @property
    def stop_distance_price(self) -> float:
        """Alias for trade_stop_risk_price in USD/oz."""
        return self.trade_stop_risk_price

    @property
    def target_distance_price(self) -> float:
        """Alias for trade_target_reward_price in USD/oz."""
        return self.trade_target_reward_price

    @property
    def stop_distance_pts(self) -> float:
        """Deprecated backward-compatible alias for trade_stop_risk_price."""
        return self.trade_stop_risk_price

    @property
    def target_distance_pts(self) -> float:
        """Deprecated backward-compatible alias for trade_target_reward_price."""
        return self.trade_target_reward_price


class DynamicBarrierCalculator:
    """
    Calculates regime-conditioned, executable-side triple barriers with structural anchoring,
    conservative tick rounding, and non-overlapping cost accounting.
    """

    def __init__(self, config: Optional[DynamicBarrierConfig] = None):
        self.config = config or DynamicBarrierConfig()

    def calculate_barriers(
        self,
        direction: Union[str, int],
        decision_at: datetime,
        quote: ExecutableQuote,
        regime: RegimeEvaluationResult,
        spec: BrokerInstrumentSpecification,
        pivot: Optional[StructuralPivot] = None,
        cost_model: Optional[ExecutionCostModel] = None,
        round_turn_cost_override: Optional[float] = None,
    ) -> DynamicBarrierOutput:
        """
        Calculate executable triple barriers at point-in-time decision_at.

        Parameters:
        - direction: Proposed trade direction ("BUY", "SELL", +1, or -1).
        - decision_at: Exact point-in-time timestamp of decision (timezone-aware UTC).
        - quote: Executable bid/ask quote and ATR14 snapshot.
        - regime: Phase 5 Milestone 1 regime evaluation result.
        - spec: Verified broker instrument specification.
        - pivot: Optional confirmed structural swing pivot.
        - cost_model: Optional versioned execution cost model.
        - round_turn_cost_override: Optional explicit round-turn friction in USD/oz.

        Returns:
        - DynamicBarrierOutput containing barrier prices, distances, R:R, and rejection reasons.
        """
        rejection_reasons: List[str] = []
        provenance: Dict[str, Any] = {
            "decision_at": decision_at.isoformat() if decision_at and decision_at.tzinfo else None,
            "config_version": self.config.version,
        }

        # 1. Normalize and Validate Proposed Direction
        norm_dir: Optional[str] = None
        if isinstance(direction, int):
            norm_dir = "BUY" if direction > 0 else ("SELL" if direction < 0 else None)
        elif isinstance(direction, str):
            d_upper = direction.strip().upper()
            if d_upper in ("BUY", "LONG", "+1", "1"):
                norm_dir = "BUY"
            elif d_upper in ("SELL", "SHORT", "-1"):
                norm_dir = "SELL"

        if norm_dir not in ("BUY", "SELL"):
            rejection_reasons.append("DIRECTIONAL_REGIME_CONFLICT")
            norm_dir = "UNKNOWN"

        # 2. Validate Decision Timestamp
        if decision_at is None or decision_at.tzinfo is None or decision_at.tzinfo.utcoffset(decision_at) is None:
            rejection_reasons.append("INVALID_DECISION_TIMESTAMP")

        # 3. Validate Executable Quote
        if quote is None:
            rejection_reasons.append("INVALID_QUOTE")
        else:
            provenance["quote_timestamp"] = quote.timestamp.isoformat() if quote.timestamp and quote.timestamp.tzinfo else None
            # Timezone awareness
            if quote.timestamp is None or quote.timestamp.tzinfo is None or quote.timestamp.tzinfo.utcoffset(quote.timestamp) is None:
                rejection_reasons.append("INVALID_QUOTE")
            elif decision_at and decision_at.tzinfo:
                delta_sec = (decision_at - quote.timestamp).total_seconds()
                if delta_sec < 0:
                    rejection_reasons.append("INVALID_QUOTE")  # Future quote
                elif delta_sec > self.config.max_quote_staleness_seconds:
                    rejection_reasons.append("STALE_QUOTE")

            # Numeric validity
            if not (math.isfinite(quote.bid) and math.isfinite(quote.ask)):
                rejection_reasons.append("INVALID_QUOTE")
            elif quote.bid <= 0 or quote.ask <= 0 or quote.ask < quote.bid:
                rejection_reasons.append("INVALID_QUOTE")

            # ATR validity
            if not math.isfinite(quote.atr_14) or quote.atr_14 <= 0:
                rejection_reasons.append("INVALID_ATR")

        # 4. Validate Regime Evaluation Result (Milestone 1 Reuse)
        vol_regime = VolatilityState.UNKNOWN
        profile: Optional[RegimeBarrierProfile] = None

        if regime is None:
            rejection_reasons.append("REGIME_NOT_TRADEABLE")
        else:
            vol_regime = regime.volatility
            provenance["regime_trend"] = regime.trend.value
            provenance["regime_volatility"] = regime.volatility.value
            provenance["regime_is_tradeable"] = regime.is_tradeable

            # Strict fail-closed tradeability check
            if not regime.is_tradeable:
                rejection_reasons.append("REGIME_NOT_TRADEABLE")

            # Directional trend alignment with proposed direction
            if norm_dir == "BUY" and regime.trend != TrendState.BULLISH:
                rejection_reasons.append("DIRECTIONAL_REGIME_CONFLICT")
            elif norm_dir == "SELL" and regime.trend != TrendState.BEARISH:
                rejection_reasons.append("DIRECTIONAL_REGIME_CONFLICT")

            # Volatility state eligibility
            if regime.volatility in (VolatilityState.UNKNOWN, VolatilityState.EXTREME):
                rejection_reasons.append("UNSUPPORTED_VOLATILITY_REGIME")
            elif regime.volatility not in self.config.profiles:
                rejection_reasons.append("UNSUPPORTED_VOLATILITY_REGIME")
            else:
                profile = self.config.profiles[regime.volatility]

            # Market quality blocking flags check
            disqualifying_quality = {
                MarketQuality.CHOPPY,
                MarketQuality.ABNORMAL_SPREAD,
                MarketQuality.STALE_DATA,
                MarketQuality.CONFLICTING,
                MarketQuality.INVALID_INPUT,
                MarketQuality.INSUFFICIENT_HISTORY,
            }
            if regime.quality.intersection(disqualifying_quality):
                if MarketQuality.ABNORMAL_SPREAD in regime.quality and "ABNORMAL_SPREAD" not in rejection_reasons:
                    rejection_reasons.append("ABNORMAL_SPREAD")
                if "REGIME_NOT_TRADEABLE" not in rejection_reasons:
                    rejection_reasons.append("REGIME_NOT_TRADEABLE")

        # 5. Validate Instrument Specification
        if spec is None:
            rejection_reasons.append("INVALID_INSTRUMENT_SPECIFICATION")
        else:
            if spec.point <= 0 or spec.tick_size <= 0 or spec.digits < 0 or spec.stops_level < 0:
                rejection_reasons.append("INVALID_INSTRUMENT_SPECIFICATION")

        # 6. Validate Structural Pivot
        used_atr_only_fallback = False
        if pivot is None:
            if not self.config.allow_atr_only_fallback:
                rejection_reasons.append("STRUCTURE_UNAVAILABLE")
            else:
                used_atr_only_fallback = True
        else:
            provenance["pivot_price"] = pivot.price
            provenance["pivot_at"] = pivot.pivot_at.isoformat() if pivot.pivot_at and pivot.pivot_at.tzinfo else None
            provenance["pivot_confirmed_at"] = pivot.confirmed_at.isoformat() if pivot.confirmed_at and pivot.confirmed_at.tzinfo else None
            provenance["pivot_quote_side"] = getattr(pivot.quote_side, "value", str(pivot.quote_side))

            # Timezone awareness
            for ts in (pivot.pivot_at, pivot.confirmed_at, pivot.available_at):
                if ts is None or ts.tzinfo is None or ts.tzinfo.utcoffset(ts) is None:
                    rejection_reasons.append("NON_CAUSAL_PIVOT")
                    break

            # Causal integrity: pivot_at <= confirmed_at <= available_at <= decision_at
            if decision_at and decision_at.tzinfo and pivot.pivot_at.tzinfo and pivot.confirmed_at.tzinfo and pivot.available_at.tzinfo:
                if not (pivot.pivot_at <= pivot.confirmed_at <= pivot.available_at <= decision_at):
                    rejection_reasons.append("NON_CAUSAL_PIVOT")
                elif (decision_at - pivot.confirmed_at).total_seconds() > self.config.max_pivot_age_seconds:
                    rejection_reasons.append("STRUCTURE_STALE")

            # Confirmation flag
            if not pivot.is_confirmed:
                rejection_reasons.append("STRUCTURE_NOT_CONFIRMED")

            # Price validity
            if not math.isfinite(pivot.price) or pivot.price <= 0:
                rejection_reasons.append("STRUCTURE_INVALID_PRICE")

            # Directional pivot match
            if norm_dir == "BUY" and pivot.pivot_type != PivotType.SWING_LOW:
                rejection_reasons.append("STRUCTURE_DIRECTION_MISMATCH")
            elif norm_dir == "SELL" and pivot.pivot_type != PivotType.SWING_HIGH:
                rejection_reasons.append("STRUCTURE_DIRECTION_MISMATCH")

            # Executable quote side provenance match
            if norm_dir == "BUY":
                if pivot.quote_side != QuoteSide.BID:
                    rejection_reasons.append("STRUCTURE_QUOTE_SIDE_MISMATCH")
            elif norm_dir == "SELL":
                if pivot.quote_side != QuoteSide.ASK:
                    rejection_reasons.append("STRUCTURE_QUOTE_SIDE_MISMATCH")

        # 7. Validate Transaction Costs
        round_turn_cost: float = 0.0
        if round_turn_cost_override is not None:
            if not math.isfinite(round_turn_cost_override) or round_turn_cost_override < 0:
                rejection_reasons.append("INVALID_COST_INPUT")
            else:
                round_turn_cost = float(round_turn_cost_override)
        elif cost_model is not None:
            c = cost_model.total_friction_per_ounce_usd
            if not math.isfinite(c) or c < 0:
                rejection_reasons.append("INVALID_COST_INPUT")
            else:
                round_turn_cost = float(c)

        # Fail-closed if any input validation defects were detected
        if rejection_reasons or profile is None or quote is None or spec is None or norm_dir not in ("BUY", "SELL"):
            # Provide safe fallback structure
            dummy_ts = decision_at if decision_at and decision_at.tzinfo else datetime(1970, 1, 1, tzinfo=timezone.utc)
            return DynamicBarrierOutput(
                is_accepted=False,
                direction=norm_dir or "UNKNOWN",
                entry_reference_price=quote.ask if (quote and norm_dir == "BUY") else (quote.bid if (quote and norm_dir == "SELL") else 0.0),
                stop_loss_price=0.0,
                take_profit_price=0.0,
                vertical_barrier_at=dummy_ts,
                trade_stop_risk_price=0.0,
                trade_target_reward_price=0.0,
                broker_sl_placement_distance_price=0.0,
                broker_tp_placement_distance_price=0.0,
                round_turn_friction_usd=round_turn_cost,
                gross_reward_to_risk=0.0,
                cost_adjusted_reward_to_risk=None,
                tick_rounding_details={},
                volatility_regime=vol_regime,
                profile_version=profile.version if profile else self.config.version,
                config_fingerprint=self.config.config_fingerprint,
                rejection_reasons=rejection_reasons,
                provenance=provenance,
            )

        # 8. Barrier Price Calculations (Executable Quote Convention)
        if profile.max_holding_duration <= timedelta(0):
            rejection_reasons.append("INVALID_VERTICAL_BARRIER")

        vertical_barrier_at = decision_at + profile.max_holding_duration

        entry_price: float
        raw_atr_stop: float
        raw_stop: float
        raw_target: float

        if norm_dir == "BUY":
            entry_price = quote.ask
            raw_atr_stop = entry_price - (quote.atr_14 * profile.atr_stop_multiplier)

            if pivot is not None and not used_atr_only_fallback:
                raw_struct_stop = pivot.price - profile.structural_buffer_price
                if raw_struct_stop >= entry_price:
                    rejection_reasons.append("STRUCTURE_INVALID_PRICE")
                # Conservative stop respects both ATR distance and structural protection
                raw_stop = min(raw_atr_stop, raw_struct_stop)
            else:
                raw_stop = raw_atr_stop

            raw_stop_distance = entry_price - raw_stop
            raw_target_distance = raw_stop_distance * profile.target_rr_multiplier
            raw_target = entry_price + raw_target_distance

        else:  # SELL
            entry_price = quote.bid
            raw_atr_stop = entry_price + (quote.atr_14 * profile.atr_stop_multiplier)

            if pivot is not None and not used_atr_only_fallback:
                raw_struct_stop = pivot.price + profile.structural_buffer_price
                if raw_struct_stop <= entry_price:
                    rejection_reasons.append("STRUCTURE_INVALID_PRICE")
                # Conservative stop respects both ATR distance and structural resistance
                raw_stop = max(raw_atr_stop, raw_struct_stop)
            else:
                raw_stop = raw_atr_stop

            raw_stop_distance = raw_stop - entry_price
            raw_target_distance = raw_stop_distance * profile.target_rr_multiplier
            raw_target = entry_price - raw_target_distance

        # 9. Decimal-Safe Directionally Conservative Tick Rounding
        d_tick = Decimal(str(spec.tick_size))
        quant_format = Decimal(10) ** -spec.digits

        if norm_dir == "BUY":
            # BUY Stop: round DOWN (floor) to give wider conservative buffer
            d_raw_stop = Decimal(str(round(raw_stop, 8)))
            stop_ticks = (d_raw_stop / d_tick).to_integral_value(rounding=ROUND_FLOOR)
            rounded_stop = float((stop_ticks * d_tick).quantize(quant_format))

            # BUY Target: round UP (ceiling) to conservatively require full reward
            d_raw_target = Decimal(str(round(raw_target, 8)))
            target_ticks = (d_raw_target / d_tick).to_integral_value(rounding=ROUND_CEILING)
            rounded_target = float((target_ticks * d_tick).quantize(quant_format))

        else:  # SELL
            # SELL Stop: round UP (ceiling) to give wider conservative buffer
            d_raw_stop = Decimal(str(round(raw_stop, 8)))
            stop_ticks = (d_raw_stop / d_tick).to_integral_value(rounding=ROUND_CEILING)
            rounded_stop = float((stop_ticks * d_tick).quantize(quant_format))

            # SELL Target: round DOWN (floor) to conservatively require full reward
            d_raw_target = Decimal(str(round(raw_target, 8)))
            target_ticks = (d_raw_target / d_tick).to_integral_value(rounding=ROUND_FLOOR)
            rounded_target = float((target_ticks * d_tick).quantize(quant_format))

        # 10. Post-Rounding Recalculation & Boundary Validation
        if norm_dir == "BUY":
            trade_stop_risk = round(entry_price - rounded_stop, spec.digits)
            trade_target_reward = round(rounded_target - entry_price, spec.digits)
            broker_sl_dist = round(quote.bid - rounded_stop, spec.digits)
            broker_tp_dist = round(rounded_target - quote.bid, spec.digits)
        else:  # SELL
            trade_stop_risk = round(rounded_stop - entry_price, spec.digits)
            trade_target_reward = round(entry_price - rounded_target, spec.digits)
            broker_sl_dist = round(rounded_stop - quote.ask, spec.digits)
            broker_tp_dist = round(quote.ask - rounded_target, spec.digits)

        tick_rounding_details = {
            "tick_size": spec.tick_size,
            "digits": spec.digits,
            "pre_round_stop": raw_stop,
            "pre_round_target": raw_target,
            "rounded_stop": rounded_stop,
            "rounded_target": rounded_target,
            "trade_stop_risk_price": trade_stop_risk,
            "trade_target_reward_price": trade_target_reward,
            "broker_sl_placement_distance_price": broker_sl_dist,
            "broker_tp_placement_distance_price": broker_tp_dist,
        }

        min_broker_dist = spec.min_broker_stop_distance_usd

        # Validate trade stop risk bounds
        if trade_stop_risk <= 0:
            rejection_reasons.append("STOP_DISTANCE_INVALID")
        elif trade_stop_risk > self.config.max_stop_distance_price:
            rejection_reasons.append("STOP_DISTANCE_EXCEEDS_POLICY")

        # Validate trade target reward bounds
        if trade_target_reward <= 0:
            rejection_reasons.append("TARGET_DISTANCE_INVALID")

        # Validate broker placement distances against broker stops_level
        if broker_sl_dist <= 0 or broker_sl_dist < min_broker_dist:
            if "STOP_DISTANCE_BELOW_MINIMUM" not in rejection_reasons:
                rejection_reasons.append("STOP_DISTANCE_BELOW_MINIMUM")

        if broker_tp_dist <= 0 or broker_tp_dist < min_broker_dist:
            if "TARGET_DISTANCE_BELOW_MINIMUM" not in rejection_reasons:
                rejection_reasons.append("TARGET_DISTANCE_BELOW_MINIMUM")

        # 11. Reward-to-Risk Calculations
        gross_rr: float = 0.0
        cost_adjusted_rr: Optional[float] = None

        if trade_stop_risk > 0 and trade_target_reward > 0:
            gross_rr = round(trade_target_reward / trade_stop_risk, 4)

            net_reward = trade_target_reward - round_turn_cost
            net_risk = trade_stop_risk + round_turn_cost

            if net_reward <= 0 or net_risk <= 0:
                rejection_reasons.append("NONPOSITIVE_NET_REWARD")
                cost_adjusted_rr = None
            else:
                cost_adjusted_rr = round(net_reward / net_risk, 4)

        is_accepted = len(rejection_reasons) == 0

        return DynamicBarrierOutput(
            is_accepted=is_accepted,
            direction=norm_dir,
            entry_reference_price=entry_price,
            stop_loss_price=rounded_stop,
            take_profit_price=rounded_target,
            vertical_barrier_at=vertical_barrier_at,
            trade_stop_risk_price=trade_stop_risk,
            trade_target_reward_price=trade_target_reward,
            broker_sl_placement_distance_price=broker_sl_dist,
            broker_tp_placement_distance_price=broker_tp_dist,
            round_turn_friction_usd=round_turn_cost,
            gross_reward_to_risk=gross_rr,
            cost_adjusted_reward_to_risk=cost_adjusted_rr,
            tick_rounding_details=tick_rounding_details,
            volatility_regime=vol_regime,
            profile_version=profile.version,
            config_fingerprint=self.config.config_fingerprint,
            rejection_reasons=rejection_reasons,
            provenance=provenance,
        )
