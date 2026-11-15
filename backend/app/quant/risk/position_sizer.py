"""
Phase 5 Intelligent Signal & Risk Management Engine.
Milestone 3 & 3.1: Institutional Volatility-Adjusted Position Sizing & Margin Risk Budgeting.

Calculates deterministic, risk-budgeted lot sizes and margin requirements using
accepted Dynamic ATR Triple-Barrier outputs and broker instrument specifications:
1. Strict risk budget enforcement with configurable per-trade risk ceiling (default <= 1.0%).
2. Canonical price-distance stop risk consumption without double-counting spread.
3. Explicit volume lattice conventions (ZERO_ORIGIN vs MIN_ORIGIN) with exact step quantization.
4. Two-leg dimensionally verified margin calculation and foreign exchange conversion.
5. Strict timezone-aware UTC timestamp validation and causal foreign exchange ordering.
6. Post-rounding monetary loss and actual risk fraction recalculation.
7. Independent margin headroom and equity allocation limit verification.
8. Explicit typed fail-closed rejection taxonomy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from enum import Enum
import math
from typing import Any, Dict, List, Optional, Tuple, Union

from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.models.instrument_spec import (
    BrokerInstrumentSpecification,
    VolumeLatticeConvention,
)
from backend.app.quant.signals.dynamic_barriers import DynamicBarrierOutput
from backend.app.quant.signals.regime_evaluator import VolatilityState


class PositionSizerRejectionReason(str, Enum):
    """Explicit typed rejection taxonomy for position sizing."""
    INVALID_BARRIER_OUTPUT = "INVALID_BARRIER_OUTPUT"
    BARRIER_NOT_ACCEPTED = "BARRIER_NOT_ACCEPTED"
    INVALID_ACCOUNT_EQUITY = "INVALID_ACCOUNT_EQUITY"
    INVALID_ACCOUNT_CURRENCY = "INVALID_ACCOUNT_CURRENCY"
    INVALID_RISK_FRACTION = "INVALID_RISK_FRACTION"
    RISK_FRACTION_EXCEEDS_LIMIT = "RISK_FRACTION_EXCEEDS_LIMIT"
    INVALID_INSTRUMENT_SPECIFICATION = "INVALID_INSTRUMENT_SPECIFICATION"
    INVALID_CONTRACT_SIZE = "INVALID_CONTRACT_SIZE"
    INVALID_TICK_VALUE = "INVALID_TICK_VALUE"
    INVALID_VOLUME_CONSTRAINTS = "INVALID_VOLUME_CONSTRAINTS"
    INVALID_VOLUME_LATTICE = "INVALID_VOLUME_LATTICE"
    RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME = "RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME"
    CURRENCY_CONVERSION_UNAVAILABLE = "CURRENCY_CONVERSION_UNAVAILABLE"
    CURRENCY_CONVERSION_STALE = "CURRENCY_CONVERSION_STALE"
    CURRENCY_CONVERSION_NON_CAUSAL = "CURRENCY_CONVERSION_NON_CAUSAL"
    COST_INPUT_INVALID = "COST_INPUT_INVALID"
    MARGIN_REQUIREMENT_UNAVAILABLE = "MARGIN_REQUIREMENT_UNAVAILABLE"
    INSUFFICIENT_AVAILABLE_MARGIN = "INSUFFICIENT_AVAILABLE_MARGIN"
    MARGIN_ALLOCATION_LIMIT_EXCEEDED = "MARGIN_ALLOCATION_LIMIT_EXCEEDED"
    POST_ROUNDING_RISK_EXCEEDED = "POST_ROUNDING_RISK_EXCEEDED"
    INVALID_INPUT_TIMESTAMP = "INVALID_INPUT_TIMESTAMP"


@dataclass(frozen=True)
class CurrencyConversionRate:
    """
    Point-in-time causal foreign exchange conversion rate.
    Convention: 'rate' represents units of to_currency per 1 unit of from_currency.
    amount_in_to_currency = amount_in_from_currency * rate.
    """
    from_currency: str
    to_currency: str
    rate: float
    quote_convention: str  # e.g., "TARGET_PER_SOURCE", "TO_PER_FROM"
    observed_at: datetime
    available_at: datetime


@dataclass(frozen=True)
class PositionSizerConfig:
    """Master configuration for volatility-adjusted position sizing & margin risk budgeting."""
    maximum_per_trade_risk_fraction: float = 0.01  # 1.0% per-trade risk ceiling
    max_margin_allocation_fraction: float = 0.50   # 50.0% max equity allocation to single trade margin
    max_conversion_staleness_seconds: float = 3600.0  # 1 hour
    version: str = "v1.1.0"


@dataclass(frozen=True)
class PositionSizingOutput:
    """
    Complete deterministic output of institutional position sizing & margin budgeting.
    """
    is_accepted: bool
    requested_risk_fraction: float
    configured_maximum_risk_fraction: float
    effective_risk_fraction: float
    actual_risk_fraction: float
    risk_budget_account: float
    trade_stop_risk_price: float
    loss_per_lot_account: float
    raw_lots: float
    final_lots: float
    effective_units: float
    actual_stop_loss_account: float
    required_margin_account: float
    available_margin: float
    margin_utilization: float
    remaining_risk_budget: float
    remaining_margin_headroom: float
    instrument_symbol: str
    barrier_config_fingerprint: str
    rejection_reasons: List[str]
    metadata: Dict[str, Any]
    version: str = "v1.1.0"

    @property
    def estimated_monetary_loss(self) -> float:
        """Alias for actual_stop_loss_account in account currency."""
        return self.actual_stop_loss_account

    @property
    def estimated_loss_per_lot_account(self) -> float:
        """Alias for loss_per_lot_account in account currency."""
        return self.loss_per_lot_account

    @property
    def estimated_required_margin(self) -> float:
        """Alias for required_margin_account in account currency."""
        return self.required_margin_account


def validate_and_normalize_utc(dt: Any) -> Tuple[Optional[datetime], bool]:
    """
    Validates that dt is a valid datetime and is timezone-aware.
    Returns (normalized_utc_datetime, is_valid).
    If naive or not a datetime, returns (None, False).
    """
    if dt is None or not isinstance(dt, datetime):
        return None, False
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return None, False
    return dt.astimezone(timezone.utc), True


def quantize_volume_to_lattice(
    raw_lots: Decimal,
    lattice: VolumeLatticeConvention,
    v_min: Decimal,
    v_max: Decimal,
    v_step: Decimal,
) -> Tuple[Optional[Decimal], Optional[Decimal], Optional[Decimal]]:
    """
    Quantize raw lots downwards to the nearest valid lattice volume.
    Returns:
    (quantized_volume, v_first_legal, v_last_legal)
    If no legal volume exists on the lattice within bounds, returns (None, None, None).
    """
    if lattice == VolumeLatticeConvention.ZERO_ORIGIN:
        # Legal volumes: n * v_step such that v_min <= n * v_step <= v_max
        n_first = (v_min / v_step).to_integral_value(rounding=ROUND_CEILING)
        v_first = n_first * v_step

        n_last = (v_max / v_step).to_integral_value(rounding=ROUND_FLOOR)
        v_last = n_last * v_step

        if v_first > v_last:
            return None, None, None

        if raw_lots < v_first:
            return None, v_first, v_last

        n_raw = (raw_lots / v_step).to_integral_value(rounding=ROUND_FLOOR)
        v_selected = n_raw * v_step
        if v_selected > v_last:
            v_selected = v_last
        return v_selected, v_first, v_last

    elif lattice == VolumeLatticeConvention.MIN_ORIGIN:
        # Legal volumes: v_min + n * v_step such that v <= v_max, n >= 0
        v_first = v_min
        if v_max < v_min:
            return None, None, None

        n_last = ((v_max - v_min) / v_step).to_integral_value(rounding=ROUND_FLOOR)
        v_last = v_min + n_last * v_step

        if raw_lots < v_first:
            return None, v_first, v_last

        n_raw = ((raw_lots - v_min) / v_step).to_integral_value(rounding=ROUND_FLOOR)
        v_selected = v_min + n_raw * v_step
        if v_selected > v_last:
            v_selected = v_last
        return v_selected, v_first, v_last

    return None, None, None


def resolve_currency_conversion(
    from_curr: str,
    to_curr: str,
    conv_map: Dict[Tuple[str, str], CurrencyConversionRate],
    decision_at: datetime,
    max_staleness_seconds: float,
    rejection_reasons: List[str],
) -> Decimal:
    """
    Resolves causal exchange rate from from_curr to to_curr.
    Returns Decimal rate.
    Appends rejection reasons if conversion is missing, invalid, non-causal, or stale.
    """
    if from_curr == to_curr:
        return Decimal("1.0")

    key = (from_curr, to_curr)
    if key not in conv_map:
        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value)
        return Decimal("1.0")

    conv = conv_map[key]
    if not math.isfinite(conv.rate) or conv.rate <= 0:
        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value)
        return Decimal("1.0")

    # Timezone-awareness checks
    norm_obs, obs_valid = validate_and_normalize_utc(conv.observed_at)
    norm_avail, avail_valid = validate_and_normalize_utc(conv.available_at)
    norm_dec, dec_valid = validate_and_normalize_utc(decision_at)

    if not obs_valid or not avail_valid or not dec_valid:
        if PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value not in rejection_reasons:
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value)
        return Decimal("1.0")

    # Causal ordering check (guaranteed safe comparison normalized to UTC)
    if not (norm_obs <= norm_avail <= norm_dec):
        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_NON_CAUSAL.value)
        return Decimal("1.0")

    # Staleness check
    staleness = (norm_dec - norm_avail).total_seconds()
    if staleness > max_staleness_seconds:
        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_STALE.value)
        return Decimal("1.0")

    return Decimal(str(conv.rate))


class PositionSizer:
    """
    Institutional volatility-adjusted position sizing and margin risk budgeting engine.
    Calculates broker-executable volume from monetary risk budgets and dynamic barriers.
    """

    def __init__(self, config: Optional[PositionSizerConfig] = None):
        self.config = config or PositionSizerConfig()

    def calculate_size(
        self,
        barrier: DynamicBarrierOutput,
        account_equity: float,
        account_currency: str,
        requested_risk_fraction: float,
        spec: BrokerInstrumentSpecification,
        available_margin: float,
        decision_at: datetime,
        conversions: Optional[Union[Dict[Tuple[str, str], CurrencyConversionRate], List[CurrencyConversionRate]]] = None,
        cost_model: Optional[ExecutionCostModel] = None,
        round_turn_cost_override: Optional[float] = None,
        max_margin_allocation_fraction_override: Optional[float] = None,
        volume_lattice_override: Optional[Union[str, VolumeLatticeConvention]] = None,
    ) -> PositionSizingOutput:
        """
        Calculate risk-budgeted lot size and margin requirements at decision_at.

        Parameters:
        - barrier: Validated DynamicBarrierOutput from Milestone 2.
        - account_equity: Total account equity in account_currency.
        - account_currency: ISO currency symbol of the account (e.g. 'USD', 'EUR').
        - requested_risk_fraction: Requested risk fraction of equity (e.g. 0.005 = 0.5%).
        - spec: Verified BrokerInstrumentSpecification.
        - available_margin: Current free margin in account_currency.
        - decision_at: Point-in-time timestamp (timezone-aware UTC).
        - conversions: Optional conversion rates for profit/margin currencies to account currency.
        - cost_model: Optional execution cost model.
        - round_turn_cost_override: Optional explicit round-turn friction in USD/oz.
        - max_margin_allocation_fraction_override: Optional override for max margin equity fraction.
        - volume_lattice_override: Optional explicit lattice convention override.

        Returns:
        - PositionSizingOutput with calculated volume, monetary risk, and margin allocation.
        """
        rejection_reasons: List[str] = []
        configured_max_risk = self.config.maximum_per_trade_risk_fraction

        norm_decision_at, dec_valid = validate_and_normalize_utc(decision_at)
        metadata: Dict[str, Any] = {
            "sizer_version": self.config.version,
            "decision_at": norm_decision_at.isoformat() if norm_decision_at else None,
        }

        # -------------------------------------------------------------------
        # 1. Validate Decision Timestamp
        # -------------------------------------------------------------------
        if not dec_valid:
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value)

        # -------------------------------------------------------------------
        # 2. Validate Account Inputs
        # -------------------------------------------------------------------
        if not math.isfinite(account_equity) or account_equity <= 0:
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_ACCOUNT_EQUITY.value)

        if not account_currency or not isinstance(account_currency, str) or not account_currency.strip():
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_ACCOUNT_CURRENCY.value)
            norm_acct_curr = "UNKNOWN"
        else:
            norm_acct_curr = account_currency.strip().upper()

        if not math.isfinite(requested_risk_fraction) or requested_risk_fraction <= 0:
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_RISK_FRACTION.value)
        elif requested_risk_fraction > configured_max_risk:
            rejection_reasons.append(PositionSizerRejectionReason.RISK_FRACTION_EXCEEDS_LIMIT.value)

        if not math.isfinite(available_margin) or available_margin <= 0:
            rejection_reasons.append(PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value)

        # -------------------------------------------------------------------
        # 3. Validate Dynamic Barrier Output
        # -------------------------------------------------------------------
        barrier_fp = ""
        stop_risk_price = 0.0
        friction_cost = 0.0

        if barrier is None or not isinstance(barrier, DynamicBarrierOutput):
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
        else:
            barrier_fp = barrier.config_fingerprint or ""
            metadata["barrier_direction"] = barrier.direction
            metadata["barrier_fingerprint"] = barrier_fp

            if not barrier_fp:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)

            if not barrier.is_accepted:
                rejection_reasons.append(PositionSizerRejectionReason.BARRIER_NOT_ACCEPTED.value)

            if barrier.volatility_regime in (VolatilityState.EXTREME, VolatilityState.UNKNOWN):
                rejection_reasons.append(PositionSizerRejectionReason.BARRIER_NOT_ACCEPTED.value)

            if not math.isfinite(barrier.entry_reference_price) or barrier.entry_reference_price <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            if not math.isfinite(barrier.stop_loss_price) or barrier.stop_loss_price <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            if not math.isfinite(barrier.trade_stop_risk_price) or barrier.trade_stop_risk_price <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            else:
                stop_risk_price = barrier.trade_stop_risk_price

            norm_vert_at, vert_valid = validate_and_normalize_utc(barrier.vertical_barrier_at)
            if not vert_valid:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value)

            if round_turn_cost_override is not None:
                if not math.isfinite(round_turn_cost_override) or round_turn_cost_override < 0:
                    rejection_reasons.append(PositionSizerRejectionReason.COST_INPUT_INVALID.value)
                else:
                    friction_cost = float(round_turn_cost_override)
            elif cost_model is not None:
                c = cost_model.total_friction_per_ounce_usd
                if not math.isfinite(c) or c < 0:
                    rejection_reasons.append(PositionSizerRejectionReason.COST_INPUT_INVALID.value)
                else:
                    friction_cost = float(c)
            else:
                f = barrier.round_turn_friction_usd
                if not math.isfinite(f) or f < 0:
                    rejection_reasons.append(PositionSizerRejectionReason.COST_INPUT_INVALID.value)
                else:
                    friction_cost = float(f)

        # -------------------------------------------------------------------
        # 4. Validate Instrument Specification & Volume Lattice Convention
        # -------------------------------------------------------------------
        symbol = "UNKNOWN"
        profit_curr = "USD"
        margin_curr = "USD"
        lattice_enum: Optional[VolumeLatticeConvention] = None

        raw_lattice = (
            volume_lattice_override
            if volume_lattice_override is not None
            else (spec.volume_step_lattice if spec else None)
        )
        if raw_lattice is not None:
            if isinstance(raw_lattice, VolumeLatticeConvention):
                lattice_enum = raw_lattice
            elif isinstance(raw_lattice, str):
                cleaned_lattice = raw_lattice.strip().upper()
                if cleaned_lattice in (VolumeLatticeConvention.ZERO_ORIGIN.value, "ZERO_ORIGIN"):
                    lattice_enum = VolumeLatticeConvention.ZERO_ORIGIN
                elif cleaned_lattice in (VolumeLatticeConvention.MIN_ORIGIN.value, "MIN_ORIGIN"):
                    lattice_enum = VolumeLatticeConvention.MIN_ORIGIN
                else:
                    rejection_reasons.append(PositionSizerRejectionReason.INVALID_VOLUME_LATTICE.value)
            else:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_VOLUME_LATTICE.value)
        else:
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_VOLUME_LATTICE.value)

        d_first_legal: Optional[Decimal] = None
        d_last_legal: Optional[Decimal] = None

        if spec is None or not isinstance(spec, BrokerInstrumentSpecification):
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_INSTRUMENT_SPECIFICATION.value)
        else:
            symbol = spec.symbol
            profit_curr = (spec.profit_currency or "USD").strip().upper()
            margin_curr = (spec.margin_currency or "USD").strip().upper()
            metadata["instrument_symbol"] = symbol
            metadata["profit_currency"] = profit_curr
            metadata["margin_currency"] = margin_curr

            if not math.isfinite(spec.contract_size) or spec.contract_size <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_CONTRACT_SIZE.value)

            if not math.isfinite(spec.tick_size) or spec.tick_size <= 0 or not math.isfinite(spec.point) or spec.point <= 0 or spec.digits < 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_INSTRUMENT_SPECIFICATION.value)

            if not math.isfinite(spec.tick_value) or spec.tick_value <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_TICK_VALUE.value)

            if (
                not math.isfinite(spec.volume_min) or spec.volume_min <= 0 or
                not math.isfinite(spec.volume_max) or spec.volume_max < spec.volume_min or
                not math.isfinite(spec.volume_step) or spec.volume_step <= 0
            ):
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_VOLUME_CONSTRAINTS.value)
            elif lattice_enum is not None:
                d_test_min = Decimal(str(spec.volume_min))
                d_test_max = Decimal(str(spec.volume_max))
                d_test_step = Decimal(str(spec.volume_step))
                _, d_first_legal, d_last_legal = quantize_volume_to_lattice(
                    raw_lots=d_test_max,
                    lattice=lattice_enum,
                    v_min=d_test_min,
                    v_max=d_test_max,
                    v_step=d_test_step,
                )
                if d_first_legal is None or d_last_legal is None or d_first_legal > d_last_legal:
                    rejection_reasons.append(PositionSizerRejectionReason.INVALID_VOLUME_CONSTRAINTS.value)

            if not math.isfinite(spec.margin_initial) or spec.margin_initial <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.MARGIN_REQUIREMENT_UNAVAILABLE.value)

        # Index available conversions by (FROM, TO)
        conv_map: Dict[Tuple[str, str], CurrencyConversionRate] = {}
        if conversions:
            if isinstance(conversions, dict):
                conv_map = {k: v for k, v in conversions.items()}
            elif isinstance(conversions, list):
                for c in conversions:
                    if isinstance(c, CurrencyConversionRate):
                        conv_map[(c.from_currency.strip().upper(), c.to_currency.strip().upper())] = c

        # -------------------------------------------------------------------
        # 5. Currency Conversions (3 Dimensionally Resolved Legs)
        # -------------------------------------------------------------------
        profit_to_acct_rate = Decimal("1.0")
        profit_to_margin_rate = Decimal("1.0")
        margin_to_acct_rate = Decimal("1.0")

        if norm_acct_curr != "UNKNOWN" and dec_valid:
            profit_to_acct_rate = resolve_currency_conversion(
                from_curr=profit_curr,
                to_curr=norm_acct_curr,
                conv_map=conv_map,
                decision_at=norm_decision_at,
                max_staleness_seconds=self.config.max_conversion_staleness_seconds,
                rejection_reasons=rejection_reasons,
            )

            profit_to_margin_rate = resolve_currency_conversion(
                from_curr=profit_curr,
                to_curr=margin_curr,
                conv_map=conv_map,
                decision_at=norm_decision_at,
                max_staleness_seconds=self.config.max_conversion_staleness_seconds,
                rejection_reasons=rejection_reasons,
            )

            margin_to_acct_rate = resolve_currency_conversion(
                from_curr=margin_curr,
                to_curr=norm_acct_curr,
                conv_map=conv_map,
                decision_at=norm_decision_at,
                max_staleness_seconds=self.config.max_conversion_staleness_seconds,
                rejection_reasons=rejection_reasons,
            )

        # -------------------------------------------------------------------
        # 6. Fail-Closed Early Return on Input Flaws
        # -------------------------------------------------------------------
        if rejection_reasons:
            safe_budget = 0.0
            if math.isfinite(account_equity) and account_equity > 0 and math.isfinite(requested_risk_fraction) and requested_risk_fraction > 0:
                safe_budget = round(account_equity * requested_risk_fraction, 4)

            return PositionSizingOutput(
                is_accepted=False,
                requested_risk_fraction=requested_risk_fraction if math.isfinite(requested_risk_fraction) else 0.0,
                configured_maximum_risk_fraction=configured_max_risk,
                effective_risk_fraction=0.0,
                actual_risk_fraction=0.0,
                risk_budget_account=safe_budget,
                trade_stop_risk_price=stop_risk_price,
                loss_per_lot_account=0.0,
                raw_lots=0.0,
                final_lots=0.0,
                effective_units=0.0,
                actual_stop_loss_account=0.0,
                required_margin_account=0.0,
                available_margin=available_margin if math.isfinite(available_margin) else 0.0,
                margin_utilization=0.0,
                remaining_risk_budget=safe_budget,
                remaining_margin_headroom=available_margin if math.isfinite(available_margin) else 0.0,
                instrument_symbol=symbol,
                barrier_config_fingerprint=barrier_fp,
                rejection_reasons=rejection_reasons,
                metadata=metadata,
                version=self.config.version,
            )

        # -------------------------------------------------------------------
        # 7. Risk Budget & Loss Per Lot Calculations
        # -------------------------------------------------------------------
        d_equity = Decimal(str(round(account_equity, 8)))
        d_risk_frac = Decimal(str(round(requested_risk_fraction, 8)))
        d_risk_budget = d_equity * d_risk_frac

        d_stop_dist = Decimal(str(round(stop_risk_price, 8)))
        d_friction = Decimal(str(round(friction_cost, 8)))
        d_loss_per_unit = d_stop_dist + d_friction

        d_contract_size = Decimal(str(round(spec.contract_size, 8)))
        d_loss_per_lot_profit = d_loss_per_unit * d_contract_size
        d_loss_per_lot_account = d_loss_per_lot_profit * profit_to_acct_rate

        if d_loss_per_lot_account <= Decimal("0"):
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            return PositionSizingOutput(
                is_accepted=False,
                requested_risk_fraction=requested_risk_fraction,
                configured_maximum_risk_fraction=configured_max_risk,
                effective_risk_fraction=0.0,
                actual_risk_fraction=0.0,
                risk_budget_account=float(d_risk_budget),
                trade_stop_risk_price=stop_risk_price,
                loss_per_lot_account=0.0,
                raw_lots=0.0,
                final_lots=0.0,
                effective_units=0.0,
                actual_stop_loss_account=0.0,
                required_margin_account=0.0,
                available_margin=available_margin,
                margin_utilization=0.0,
                remaining_risk_budget=float(d_risk_budget),
                remaining_margin_headroom=available_margin,
                instrument_symbol=symbol,
                barrier_config_fingerprint=barrier_fp,
                rejection_reasons=rejection_reasons,
                metadata=metadata,
                version=self.config.version,
            )

        # -------------------------------------------------------------------
        # 8. Raw Lots & Volume Lattice Downward Quantization
        # -------------------------------------------------------------------
        d_raw_risk_lots = d_risk_budget / d_loss_per_lot_account
        raw_lots = float(d_raw_risk_lots)

        d_step = Decimal(str(spec.volume_step))
        d_min = Decimal(str(spec.volume_min))
        d_max = Decimal(str(spec.volume_max))

        d_risk_lots, d_first_legal, d_last_legal = quantize_volume_to_lattice(
            raw_lots=d_raw_risk_lots,
            lattice=lattice_enum,
            v_min=d_min,
            v_max=d_max,
            v_step=d_step,
        )

        if d_risk_lots is None:
            rejection_reasons.append(PositionSizerRejectionReason.RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME.value)

        # -------------------------------------------------------------------
        # 9. Margin Calculation & Headroom Constraints (Two-Leg Conversion)
        # -------------------------------------------------------------------
        d_entry = Decimal(str(round(barrier.entry_reference_price, 8)))
        d_margin_rate = Decimal(str(round(spec.margin_initial, 8)))

        # 1. Notional in profit currency
        d_notional_profit = d_contract_size * d_entry
        # 2. Required margin per lot in profit currency
        d_margin_amount_profit = d_notional_profit * d_margin_rate
        # 3. Required margin per lot in margin currency
        d_margin_amount_margin = d_margin_amount_profit * profit_to_margin_rate
        # 4. Required margin per lot in account currency
        d_margin_per_lot_account = d_margin_amount_margin * margin_to_acct_rate

        max_margin_pct = (
            max_margin_allocation_fraction_override
            if max_margin_allocation_fraction_override is not None
            else self.config.max_margin_allocation_fraction
        )
        if not math.isfinite(max_margin_pct) or max_margin_pct <= 0:
            max_margin_pct = self.config.max_margin_allocation_fraction

        d_avail_margin = Decimal(str(round(available_margin, 8)))
        d_margin_ceiling = d_equity * Decimal(str(round(max_margin_pct, 8)))
        d_effective_margin_budget = min(d_avail_margin, d_margin_ceiling)

        d_margin_lots: Optional[Decimal] = None
        if d_margin_per_lot_account > Decimal("0"):
            d_raw_margin_lots = d_effective_margin_budget / d_margin_per_lot_account
            d_margin_lots, _, _ = quantize_volume_to_lattice(
                raw_lots=d_raw_margin_lots,
                lattice=lattice_enum,
                v_min=d_min,
                v_max=d_max,
                v_step=d_step,
            )

        min_margin_needed = (d_first_legal or d_min) * d_margin_per_lot_account
        if d_avail_margin < min_margin_needed:
            if PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value not in rejection_reasons:
                rejection_reasons.append(PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value)

        if d_margin_ceiling < min_margin_needed:
            if PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value not in rejection_reasons:
                rejection_reasons.append(PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value)

        # -------------------------------------------------------------------
        # 10. Combine Risk & Margin Constraints (Independent Intersect)
        # -------------------------------------------------------------------
        if d_risk_lots is not None and d_margin_lots is not None:
            d_final_lots = min(d_risk_lots, d_margin_lots)
        else:
            d_final_lots = Decimal("0")

        # -------------------------------------------------------------------
        # 11. Post-Rounding Recalculation & Risk Budget Enforcement
        # -------------------------------------------------------------------
        d_actual_loss = Decimal("0")
        d_required_margin = Decimal("0")
        v_min_threshold = d_first_legal if d_first_legal is not None else d_min

        if d_final_lots >= v_min_threshold and not rejection_reasons:
            d_actual_loss = d_final_lots * d_loss_per_lot_account

            if d_actual_loss > d_risk_budget:
                d_final_lots = d_final_lots - d_step
                if d_final_lots < v_min_threshold:
                    rejection_reasons.append(PositionSizerRejectionReason.POST_ROUNDING_RISK_EXCEEDED.value)
                    d_final_lots = Decimal("0")
                    d_actual_loss = Decimal("0")
                else:
                    d_actual_loss = d_final_lots * d_loss_per_lot_account

            d_required_margin = d_final_lots * d_margin_per_lot_account

            if d_required_margin > d_avail_margin:
                rejection_reasons.append(PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value)

            if d_required_margin > d_margin_ceiling:
                rejection_reasons.append(PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value)

        is_accepted = len(rejection_reasons) == 0

        final_lots_float = float(d_final_lots) if is_accepted else 0.0
        actual_loss_float = float(d_actual_loss) if is_accepted else 0.0
        required_margin_float = float(d_required_margin) if is_accepted else 0.0
        effective_units_float = float(d_final_lots * d_contract_size) if is_accepted else 0.0

        actual_risk_frac_float = float(actual_loss_float / account_equity) if (is_accepted and account_equity > 0) else 0.0
        margin_util_float = float(required_margin_float / account_equity) if (is_accepted and account_equity > 0) else 0.0
        rem_budget_float = float(float(d_risk_budget) - actual_loss_float) if is_accepted else float(d_risk_budget)
        rem_margin_float = float(available_margin - required_margin_float) if is_accepted else available_margin

        metadata["loss_per_unit_profit"] = float(d_loss_per_unit)
        metadata["loss_per_lot_profit"] = float(d_loss_per_lot_profit)
        metadata["profit_to_account_rate"] = float(profit_to_acct_rate)
        metadata["profit_to_margin_rate"] = float(profit_to_margin_rate)
        metadata["margin_to_account_rate"] = float(margin_to_acct_rate)
        metadata["notional_profit"] = float(d_notional_profit)
        metadata["margin_amount_profit"] = float(d_margin_amount_profit)
        metadata["margin_amount_margin"] = float(d_margin_amount_margin)
        metadata["margin_per_lot_account"] = float(d_margin_per_lot_account)
        metadata["margin_ceiling_account"] = float(d_margin_ceiling)
        metadata["volume_lattice_convention"] = lattice_enum.value if lattice_enum else "UNKNOWN"
        metadata["first_legal_volume"] = float(d_first_legal) if d_first_legal is not None else None
        metadata["last_legal_volume"] = float(d_last_legal) if d_last_legal is not None else None

        return PositionSizingOutput(
            is_accepted=is_accepted,
            requested_risk_fraction=requested_risk_fraction,
            configured_maximum_risk_fraction=configured_max_risk,
            effective_risk_fraction=requested_risk_fraction if is_accepted else 0.0,
            actual_risk_fraction=actual_risk_frac_float,
            risk_budget_account=float(d_risk_budget),
            trade_stop_risk_price=stop_risk_price,
            loss_per_lot_account=float(d_loss_per_lot_account),
            raw_lots=raw_lots,
            final_lots=final_lots_float,
            effective_units=effective_units_float,
            actual_stop_loss_account=actual_loss_float,
            required_margin_account=required_margin_float,
            available_margin=available_margin,
            margin_utilization=margin_util_float,
            remaining_risk_budget=rem_budget_float,
            remaining_margin_headroom=rem_margin_float,
            instrument_symbol=symbol,
            barrier_config_fingerprint=barrier_fp,
            rejection_reasons=rejection_reasons,
            metadata=metadata,
            version=self.config.version,
        )
