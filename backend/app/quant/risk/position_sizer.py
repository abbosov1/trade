"""
Phase 5 Intelligent Signal & Risk Management Engine.
Milestone 3: Institutional Volatility-Adjusted Position Sizing & Margin Risk Budgeting.

Calculates deterministic, risk-budgeted lot sizes and margin requirements using
accepted Dynamic ATR Triple-Barrier outputs and broker instrument specifications:
1. Strict risk budget enforcement with configurable per-trade risk ceiling (default <= 1.0%).
2. Canonical price-distance stop risk consumption without double-counting spread.
3. Contract size and causal point-in-time account currency conversion.
4. Decimal-safe downward volume-step quantization respecting broker min/max bounds.
5. Post-rounding monetary loss and actual risk fraction recalculation.
6. Independent margin headroom and equity allocation limit verification.
7. Explicit typed fail-closed rejection taxonomy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR
from enum import Enum
import math
from typing import Any, Dict, List, Optional, Tuple, Union

from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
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
    quote_convention: str  # e.g., "ACCOUNT_PER_PROFIT", "DIRECT"
    observed_at: datetime
    available_at: datetime


@dataclass(frozen=True)
class PositionSizerConfig:
    """Master configuration for volatility-adjusted position sizing & margin risk budgeting."""
    maximum_per_trade_risk_fraction: float = 0.01  # 1.0% per-trade risk ceiling
    max_margin_allocation_fraction: float = 0.50   # 50.0% max equity allocation to single trade margin
    max_conversion_staleness_seconds: float = 3600.0  # 1 hour
    version: str = "v1.0.0"


@dataclass(frozen=True)
class PositionSizingOutput:
    """
    Complete deterministic output of institutional position sizing & margin budgeting.
    """
    is_accepted: bool
    requested_risk_fraction: float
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
    version: str = "v1.0.0"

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

        Returns:
        - PositionSizingOutput with calculated volume, monetary risk, and margin allocation.
        """
        rejection_reasons: List[str] = []
        metadata: Dict[str, Any] = {
            "sizer_version": self.config.version,
            "decision_at": decision_at.isoformat() if decision_at and decision_at.tzinfo else None,
        }

        # -------------------------------------------------------------------
        # 1. Validate Decision Timestamp
        # -------------------------------------------------------------------
        if decision_at is None or decision_at.tzinfo is None or decision_at.tzinfo.utcoffset(decision_at) is None:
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
        elif requested_risk_fraction > self.config.maximum_per_trade_risk_fraction:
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

            # Validate prices
            if not math.isfinite(barrier.entry_reference_price) or barrier.entry_reference_price <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            if not math.isfinite(barrier.stop_loss_price) or barrier.stop_loss_price <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            if not math.isfinite(barrier.trade_stop_risk_price) or barrier.trade_stop_risk_price <= 0:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            else:
                stop_risk_price = barrier.trade_stop_risk_price

            # Validate barrier timestamps
            if barrier.vertical_barrier_at is None or barrier.vertical_barrier_at.tzinfo is None:
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value)

            # Determine round-turn transaction friction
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
        # 4. Validate Instrument Specification
        # -------------------------------------------------------------------
        symbol = "UNKNOWN"
        profit_curr = "USD"
        margin_curr = "USD"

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

            # Volume constraint lattice validation
            if (
                not math.isfinite(spec.volume_min) or spec.volume_min <= 0 or
                not math.isfinite(spec.volume_max) or spec.volume_max < spec.volume_min or
                not math.isfinite(spec.volume_step) or spec.volume_step <= 0
            ):
                rejection_reasons.append(PositionSizerRejectionReason.INVALID_VOLUME_CONSTRAINTS.value)

            # Margin initial validation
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
        # 5. Currency Conversions
        # -------------------------------------------------------------------
        profit_to_acct_rate = Decimal("1.0")
        if profit_curr != norm_acct_curr and norm_acct_curr != "UNKNOWN":
            key = (profit_curr, norm_acct_curr)
            if key not in conv_map:
                rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value)
            else:
                conv = conv_map[key]
                if not math.isfinite(conv.rate) or conv.rate <= 0:
                    rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value)
                elif decision_at and decision_at.tzinfo and conv.observed_at and conv.available_at:
                    if not (conv.observed_at <= conv.available_at <= decision_at):
                        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_NON_CAUSAL.value)
                    elif (decision_at - conv.available_at).total_seconds() > self.config.max_conversion_staleness_seconds:
                        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_STALE.value)
                    else:
                        profit_to_acct_rate = Decimal(str(conv.rate))
                else:
                    rejection_reasons.append(PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value)

        margin_to_acct_rate = Decimal("1.0")
        if margin_curr != norm_acct_curr and norm_acct_curr != "UNKNOWN":
            key = (margin_curr, norm_acct_curr)
            if key not in conv_map:
                rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value)
            else:
                conv = conv_map[key]
                if not math.isfinite(conv.rate) or conv.rate <= 0:
                    rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_UNAVAILABLE.value)
                elif decision_at and decision_at.tzinfo and conv.observed_at and conv.available_at:
                    if not (conv.observed_at <= conv.available_at <= decision_at):
                        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_NON_CAUSAL.value)
                    elif (decision_at - conv.available_at).total_seconds() > self.config.max_conversion_staleness_seconds:
                        rejection_reasons.append(PositionSizerRejectionReason.CURRENCY_CONVERSION_STALE.value)
                    else:
                        margin_to_acct_rate = Decimal(str(conv.rate))
                else:
                    rejection_reasons.append(PositionSizerRejectionReason.INVALID_INPUT_TIMESTAMP.value)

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

        # Loss per underlying unit (e.g. per oz) in profit currency
        d_stop_dist = Decimal(str(round(stop_risk_price, 8)))
        d_friction = Decimal(str(round(friction_cost, 8)))
        d_loss_per_unit = d_stop_dist + d_friction

        # Loss per standard lot in profit currency
        d_contract_size = Decimal(str(round(spec.contract_size, 8)))
        d_loss_per_lot_profit = d_loss_per_unit * d_contract_size

        # Loss per standard lot in account currency
        d_loss_per_lot_account = d_loss_per_lot_profit * profit_to_acct_rate

        if d_loss_per_lot_account <= Decimal("0"):
            rejection_reasons.append(PositionSizerRejectionReason.INVALID_BARRIER_OUTPUT.value)
            return PositionSizingOutput(
                is_accepted=False,
                requested_risk_fraction=requested_risk_fraction,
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
        # 8. Raw Lots & Volume Step Downward Rounding
        # -------------------------------------------------------------------
        d_raw_risk_lots = d_risk_budget / d_loss_per_lot_account
        raw_lots = float(d_raw_risk_lots)

        d_step = Decimal(str(spec.volume_step))
        d_min = Decimal(str(spec.volume_min))
        d_max = Decimal(str(spec.volume_max))

        # Downward rounding to volume step
        risk_step_count = (d_raw_risk_lots / d_step).to_integral_value(rounding=ROUND_FLOOR)
        d_risk_lots = risk_step_count * d_step

        if d_risk_lots < d_min:
            rejection_reasons.append(PositionSizerRejectionReason.RISK_BUDGET_TOO_SMALL_FOR_MIN_VOLUME.value)
        elif d_risk_lots > d_max:
            d_risk_lots = d_max

        # -------------------------------------------------------------------
        # 9. Margin Calculation & Headroom Constraints
        # -------------------------------------------------------------------
        d_entry = Decimal(str(round(barrier.entry_reference_price, 8)))
        d_margin_rate = Decimal(str(round(spec.margin_initial, 8)))

        # Required margin per standard lot in margin currency = contract_size * entry_price * margin_rate
        d_margin_per_lot_margin = d_contract_size * d_entry * d_margin_rate
        # Required margin per standard lot in account currency
        d_margin_per_lot_account = d_margin_per_lot_margin * margin_to_acct_rate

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

        # Max lots permitted by margin
        d_margin_lots = d_max
        if d_margin_per_lot_account > Decimal("0"):
            d_raw_margin_lots = d_effective_margin_budget / d_margin_per_lot_account
            margin_step_count = (d_raw_margin_lots / d_step).to_integral_value(rounding=ROUND_FLOOR)
            d_margin_lots = margin_step_count * d_step
            if d_margin_lots > d_max:
                d_margin_lots = d_max

        # Margin bound checks
        min_margin_needed = d_min * d_margin_per_lot_account
        if d_avail_margin < min_margin_needed:
            if PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value not in rejection_reasons:
                rejection_reasons.append(PositionSizerRejectionReason.INSUFFICIENT_AVAILABLE_MARGIN.value)

        if d_margin_ceiling < min_margin_needed:
            if PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value not in rejection_reasons:
                rejection_reasons.append(PositionSizerRejectionReason.MARGIN_ALLOCATION_LIMIT_EXCEEDED.value)

        # -------------------------------------------------------------------
        # 10. Combine Risk & Margin Constraints (Independent Intersect)
        # -------------------------------------------------------------------
        d_final_lots = min(d_risk_lots, d_margin_lots)

        if d_final_lots < d_min:
            # Rejection reason already flagged by risk or margin checks above
            pass

        # -------------------------------------------------------------------
        # 11. Post-Rounding Recalculation & Risk Budget Enforcement
        # -------------------------------------------------------------------
        d_actual_loss = Decimal("0")
        d_required_margin = Decimal("0")

        if d_final_lots >= d_min and not rejection_reasons:
            d_actual_loss = d_final_lots * d_loss_per_lot_account

            # Rigorous check: actual monetary loss must never breach risk budget
            if d_actual_loss > d_risk_budget:
                d_final_lots = d_final_lots - d_step
                if d_final_lots < d_min:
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
        metadata["margin_to_account_rate"] = float(margin_to_acct_rate)
        metadata["margin_per_lot_account"] = float(d_margin_per_lot_account)
        metadata["margin_ceiling_account"] = float(d_margin_ceiling)

        return PositionSizingOutput(
            is_accepted=is_accepted,
            requested_risk_fraction=requested_risk_fraction,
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
