"""
Phase 15.4.1: Centralized Institutional Transaction-Cost Calculation Engine.
Authoritative calculation engine for XAU/USD quantitative research and paper simulation.

Guarantees:
1. Accurate Bid/Ask execution accounting: Long entries at Ask, exits at Bid; Short entries at Bid, exits at Ask.
2. Explicit multi-component breakdown: Spread, Commission, Slippage, Financing/Swap, and Other Fees.
3. Strict provenance: Traceable model versions, effective dates, configuration digests, and quote sources.
4. Fail-closed financing: Missing swap rates produce an explicit UNAVAILABLE_COST state (never silent zero).
5. Hypothetical scenario modeling: Allows sensitivity audits without mutating historical datasets.
6. Full backward compatibility with existing ExecutionCostModel and COST_SCENARIOS interfaces.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from enum import Enum
import hashlib
import json
import math
from typing import Any, Dict, List, Literal, Optional, Tuple, Union


class CostScenarioType(str, Enum):
    """Classification of cost calculation scenario."""
    OBSERVED_ACTUAL = "OBSERVED_ACTUAL"
    HYPOTHETICAL_SIMULATION = "HYPOTHETICAL_SIMULATION"
    HYPOTHETICAL_STRESS = "HYPOTHETICAL_STRESS"
    ZERO_OVERHEAD_SPREAD_ONLY = "ZERO_OVERHEAD_SPREAD_ONLY"


class SlippageModelType(str, Enum):
    """Supported slippage modeling conventions."""
    FIXED_POINTS = "FIXED_POINTS"
    PROPORTIONAL_SPREAD = "PROPORTIONAL_SPREAD"
    VOLATILITY_VOLUME_EXPANDED = "VOLATILITY_VOLUME_EXPANDED"
    ZERO_SLIPPAGE = "ZERO_SLIPPAGE"


class SwapCalculationMode(str, Enum):
    """Methodology for overnight financing / rollover swap calculations."""
    POINTS = "POINTS"                 # Points in quote currency per lot per day (MetaTrader standard)
    CURRENCY = "CURRENCY"             # Direct cash amount per lot per day in quote currency
    ANNUAL_PERCENTAGE = "ANNUAL_PERCENTAGE"  # Annual interest percentage rate / 360
    UNCONFIGURED = "UNCONFIGURED"     # No rate configured -> MUST fail closed to UNAVAILABLE_COST


class FinancingStatus(str, Enum):
    """Audit status of overnight financing calculation."""
    CALCULATED = "CALCULATED"         # Holding crossed one or more rollover points and financing was computed
    ZERO_INTRADAY = "ZERO_INTRADAY"   # Trade opened and closed within same session without crossing rollover
    UNAVAILABLE_COST = "UNAVAILABLE_COST"  # Position crossed rollover boundary but swap rates are unconfigured/missing
    EXEMPT = "EXEMPT"                 # Swap-free Islamic account or fee-exempt research environment


@dataclass(frozen=True)
class CommissionSchedule:
    """
    Versioned commission schedule specification with complete provenance.
    """
    commission_per_lot_round_turn: float = 5.00  # Conservative research round-turn assumption ($5.00 per 100 oz lot)
    commission_per_side_fraction: float = 0.5    # 0.5 = 50% charged at entry, 50% at exit
    currency: str = "USD"
    # Phase 16.2.4.2: Label honestly as a conservative research benchmark rather than a broker schedule
    # (Observed Exness Demo Standard #17000732096 broker condition is $0.00/lot commission).
    source: str = "CONSERVATIVE_RESEARCH_BENCHMARK"
    effective_date: str = "2026-11-01"
    version: str = "1.0.0"
    applicable_account_tier: str = "STANDARD"
    applicable_instrument: str = "XAUUSD"

    @property
    def commission_per_lot_open(self) -> float:
        """Commission charged at position opening per standard lot."""
        return round(self.commission_per_lot_round_turn * self.commission_per_side_fraction, 4)

    @property
    def commission_per_lot_close(self) -> float:
        """Commission charged at position closing per standard lot."""
        return round(self.commission_per_lot_round_turn * (1.0 - self.commission_per_side_fraction), 4)

    def calculate_commission(self, volume_lots: float, is_entry: Optional[bool] = None) -> float:
        """
        Calculates commission in currency for given volume in lots.
        If is_entry is None, calculates round-turn commission.
        """
        v = max(0.0, float(volume_lots))
        if is_entry is True:
            return round(v * self.commission_per_lot_open, 4)
        elif is_entry is False:
            return round(v * self.commission_per_lot_close, 4)
        else:
            return round(v * self.commission_per_lot_round_turn, 4)


@dataclass(frozen=True)
class FinancingSchedule:
    """
    Overnight financing and swap schedule specification with triple-swap support.
    """
    is_configured: bool = False
    calculation_mode: SwapCalculationMode = SwapCalculationMode.UNCONFIGURED
    swap_long: Optional[float] = None            # Long swap rate or points per day
    swap_short: Optional[float] = None           # Short swap rate or points per day
    rollover_hour_utc: int = 22                  # Canonical UTC rollover hour (e.g. 21:58 - 22:00 UTC)
    rollover_minute_utc: int = 0
    triple_swap_day_of_week: int = 2             # Day of week for 3-day rollover (2 = Wednesday in Python)
    triple_swap_multiplier: int = 3              # Multiplier applied on triple-swap day
    currency: str = "USD"
    source: str = "UNCONFIGURED"
    effective_date: str = "2026-11-01"
    version: str = "1.0.0"
    is_swap_free: bool = False


@dataclass(frozen=True)
class SlippageSpecification:
    """
    Slippage parameter specification distinguishing observed from hypothetical models.
    """
    model_type: SlippageModelType = SlippageModelType.FIXED_POINTS
    fixed_slippage_points: float = 0.05          # Fixed adverse slippage in quote points ($0.05/oz)
    spread_proportional_factor: float = 0.20     # Proportion of observed spread added as slippage
    volatility_multiplier: float = 0.05          # ATR coefficient kappa
    volume_impact_factor: float = 0.0001         # Impact per lot
    volume_exponent: float = 1.0
    max_slippage_points: float = 5.0             # Hard cap on simulated adverse slippage
    gap_slippage_multiplier: float = 1.5         # Multiplier applied during market gaps
    source: str = "UNVALIDATED_RESEARCH_ASSUMPTION"
    version: str = "1.0.0"
    is_hypothetical: bool = True                 # Invariant: simulated slippage is NEVER presented as historical fact


@dataclass
class TradeCostInput:
    """
    Input parameter bundle for trade cost calculation.
    """
    symbol: str                                  # Instrument symbol (e.g. 'XAUUSD')
    side: str                                    # 'BUY' / 'LONG' or 'SELL' / 'SHORT'
    volume_lots: float                           # Position volume in lots (e.g. 0.10)
    contract_size: float                         # Base units per lot (e.g. 100.0 oz)
    entry_bid: float                             # Executable entry bid quote
    entry_ask: float                             # Executable entry ask quote
    exit_bid: float                              # Executable exit bid quote
    exit_ask: float                              # Executable exit ask quote
    entry_time_utc: datetime                     # Canonical UTC entry execution timestamp
    exit_time_utc: datetime                      # Canonical UTC exit execution timestamp
    account_currency: str = "USD"
    quote_currency: str = "USD"
    point_size: float = 0.01                     # Smallest quote point (0.01 for XAUUSD)
    pip_size: float = 0.10                       # Standard pip size (0.10 for XAUUSD)
    volatility_atr: Optional[float] = None       # ATR observation at execution
    is_entry_gap: bool = False                   # Whether entry occurred over a market gap
    is_exit_gap: bool = False                    # Whether exit occurred over a market gap
    quote_source: str = "GENUINE_FORWARD_QUOTE" # Provenance of market quotes


@dataclass
class TradeCostBreakdown:
    """
    Comprehensive, auditable transaction-cost breakdown for a single trade.
    """
    # Core Trade Identification
    symbol: str
    side: str
    volume_lots: float
    contract_size: float
    quantity_units: float                        # Total physical units (e.g. volume_lots * contract_size)
    currency: str

    # Executable Market Quotes
    entry_bid: float
    entry_ask: float
    entry_mid: float
    entry_spread_points: float
    exit_bid: float
    exit_ask: float
    exit_mid: float
    exit_spread_points: float

    # Executed Fill Prices (incorporating directional adverse slippage)
    entry_fill_price: float
    exit_fill_price: float

    # 1. Spread Costs Breakdown
    entry_spread_cost_usd: float
    exit_spread_cost_usd: float
    total_spread_cost_usd: float
    spread_relative_bps: float                   # Basis points of entry notional

    # 2. Commission Breakdown
    commission_open_usd: float
    commission_close_usd: float
    commission_total_usd: float

    # 3. Slippage Breakdown
    slippage_entry_points: float
    slippage_entry_usd: float
    slippage_exit_points: float
    slippage_exit_usd: float
    slippage_total_usd: float

    # 4. Overnight Financing / Swap Breakdown
    nights_held: int
    rollover_dates: List[str]
    financing_status: FinancingStatus
    financing_cost_usd: Optional[float]          # None if UNAVAILABLE_COST
    financing_details: Dict[str, Any]

    # 5. Other Fees
    other_fees_usd: float

    # 6. P&L Accounting
    gross_realized_pnl_usd: float                # PnL strictly from executable fill prices
    mid_to_mid_gross_pnl_usd: float              # Theoretical mid-to-mid PnL before any frictions
    total_transaction_costs_usd: Optional[float] # Sum of all friction components (None if financing is UNAVAILABLE)
    net_realized_pnl_usd: Optional[float]        # Gross PnL - Total Costs (None if financing is UNAVAILABLE)
    effective_cost_per_unit_usd: Optional[float] # Friction per troy ounce / base unit
    effective_cost_basis_points: Optional[float] # Friction relative to entry notional

    # 7. Research Provenance & Governance
    cost_model_id: str
    cost_model_version: str
    scenario_name: str
    scenario_type: CostScenarioType
    instrument_fingerprint: str
    calculated_at_utc: str
    is_hypothetical: bool
    provenance_details: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        """Convert breakdown to structured dictionary for JSON telemetry or reporting."""
        return {
            "symbol": self.symbol,
            "side": self.side,
            "volume_lots": self.volume_lots,
            "contract_size": self.contract_size,
            "quantity_units": self.quantity_units,
            "currency": self.currency,
            "quotes": {
                "entry_bid": self.entry_bid,
                "entry_ask": self.entry_ask,
                "entry_mid": self.entry_mid,
                "entry_spread_points": self.entry_spread_points,
                "exit_bid": self.exit_bid,
                "exit_ask": self.exit_ask,
                "exit_mid": self.exit_mid,
                "exit_spread_points": self.exit_spread_points,
                "entry_fill_price": self.entry_fill_price,
                "exit_fill_price": self.exit_fill_price,
            },
            "costs": {
                "entry_spread_cost_usd": self.entry_spread_cost_usd,
                "exit_spread_cost_usd": self.exit_spread_cost_usd,
                "total_spread_cost_usd": self.total_spread_cost_usd,
                "spread_relative_bps": self.spread_relative_bps,
                "commission_open_usd": self.commission_open_usd,
                "commission_close_usd": self.commission_close_usd,
                "commission_total_usd": self.commission_total_usd,
                "slippage_entry_points": self.slippage_entry_points,
                "slippage_entry_usd": self.slippage_entry_usd,
                "slippage_exit_points": self.slippage_exit_points,
                "slippage_exit_usd": self.slippage_exit_usd,
                "slippage_total_usd": self.slippage_total_usd,
                "nights_held": self.nights_held,
                "financing_status": self.financing_status.value,
                "financing_cost_usd": self.financing_cost_usd,
                "other_fees_usd": self.other_fees_usd,
                "total_transaction_costs_usd": self.total_transaction_costs_usd,
            },
            "returns": {
                "mid_to_mid_gross_pnl_usd": self.mid_to_mid_gross_pnl_usd,
                "gross_realized_pnl_usd": self.gross_realized_pnl_usd,
                "net_realized_pnl_usd": self.net_realized_pnl_usd,
                "effective_cost_per_unit_usd": self.effective_cost_per_unit_usd,
                "effective_cost_basis_points": self.effective_cost_basis_points,
            },
            "provenance": {
                "cost_model_id": self.cost_model_id,
                "cost_model_version": self.cost_model_version,
                "scenario_name": self.scenario_name,
                "scenario_type": self.scenario_type.value,
                "instrument_fingerprint": self.instrument_fingerprint,
                "calculated_at_utc": self.calculated_at_utc,
                "is_hypothetical": self.is_hypothetical,
            }
        }


class InstitutionalTransactionCostEngine:
    """
    Centralized, deterministic institutional transaction-cost calculation engine.
    Computes exact spread, commission, adverse slippage, and overnight financing costs.
    """

    def __init__(
        self,
        commission_schedule: Optional[CommissionSchedule] = None,
        financing_schedule: Optional[FinancingSchedule] = None,
        slippage_spec: Optional[SlippageSpecification] = None,
        scenario_name: str = "conservative_spot_gold",
        scenario_type: CostScenarioType = CostScenarioType.OBSERVED_ACTUAL,
        cost_model_id: str = "institutional_cost_engine_v1",
        version: str = "2.0.0",
    ):
        self.commission_schedule = commission_schedule or CommissionSchedule()
        self.financing_schedule = financing_schedule or FinancingSchedule()
        self.slippage_spec = slippage_spec or SlippageSpecification()
        self.scenario_name = scenario_name
        self.scenario_type = scenario_type
        self.cost_model_id = cost_model_id
        self.version = version

    # -------------------------------------------------------------------------
    # 1. Slippage Calculation Helper
    # -------------------------------------------------------------------------
    def calculate_slippage_points(
        self,
        volume_lots: float,
        spread_points: float,
        volatility_atr: Optional[float] = None,
        is_gap: bool = False,
    ) -> float:
        """
        Computes adverse slippage points according to configured SlippageSpecification.
        """
        spec = self.slippage_spec
        if spec.model_type == SlippageModelType.ZERO_SLIPPAGE:
            return 0.0

        if spec.model_type == SlippageModelType.FIXED_POINTS:
            slip = max(0.0, float(spec.fixed_slippage_points))
            if is_gap:
                slip *= spec.gap_slippage_multiplier
            return round(min(slip, spec.max_slippage_points), 5)

        if spec.model_type == SlippageModelType.PROPORTIONAL_SPREAD:
            slip = max(0.0, float(spread_points) * spec.spread_proportional_factor)
            if is_gap:
                slip *= spec.gap_slippage_multiplier
            return round(min(slip, spec.max_slippage_points), 5)

        if spec.model_type == SlippageModelType.VOLATILITY_VOLUME_EXPANDED:
            fixed = max(0.0, float(spec.fixed_slippage_points))
            vol_comp = max(0.0, (volatility_atr or 2.0) * spec.volatility_multiplier)
            vol_lots = max(0.0, float(volume_lots))
            volume_comp = max(0.0, spec.volume_impact_factor * (vol_lots ** spec.volume_exponent))
            spread_comp = max(0.0, float(spread_points) * 0.1)
            slip = fixed + vol_comp + volume_comp + spread_comp
            if is_gap:
                slip *= spec.gap_slippage_multiplier
            return round(min(slip, spec.max_slippage_points), 5)

        return round(spec.fixed_slippage_points, 5)

    # -------------------------------------------------------------------------
    # 2. Overnight Financing & Rollover Calculation
    # -------------------------------------------------------------------------
    def calculate_financing(
        self,
        side: str,
        volume_lots: float,
        contract_size: float,
        point_size: float,
        entry_time_utc: datetime,
        exit_time_utc: datetime,
        entry_price: float,
    ) -> Tuple[FinancingStatus, Optional[float], int, List[str], Dict[str, Any]]:
        """
        Calculates overnight holding financing (swap) with triple-swap day handling.
        Fails closed with UNAVAILABLE_COST if holding crosses a rollover boundary and rates are missing.
        """
        schedule = self.financing_schedule
        if schedule.is_swap_free:
            return (FinancingStatus.EXEMPT, 0.0, 0, [], {"reason": "Swap-free account / exempt"})

        # Normalize UTC timezones
        t_entry = entry_time_utc if entry_time_utc.tzinfo else entry_time_utc.replace(tzinfo=timezone.utc)
        t_exit = exit_time_utc if exit_time_utc.tzinfo else exit_time_utc.replace(tzinfo=timezone.utc)

        if t_exit < t_entry:
            raise ValueError(f"Exit time {t_exit} cannot be earlier than entry time {t_entry}.")

        # Determine rollover boundary crossings
        roll_hour = schedule.rollover_hour_utc
        roll_minute = schedule.rollover_minute_utc
        triple_day = schedule.triple_swap_day_of_week
        triple_mult = schedule.triple_swap_multiplier

        cur_date = t_entry.date()
        end_date = t_exit.date() + timedelta(days=1)
        total_nights = 0
        rollover_records = []

        while cur_date <= end_date:
            rollover_dt = datetime.combine(cur_date, time(roll_hour, roll_minute), tzinfo=timezone.utc)
            if t_entry < rollover_dt <= t_exit:
                # Crossed rollover
                is_triple = (rollover_dt.weekday() == triple_day)
                nights = triple_mult if is_triple else 1
                total_nights += nights
                rollover_records.append({
                    "rollover_utc": rollover_dt.isoformat(),
                    "weekday": rollover_dt.strftime("%A"),
                    "is_triple_swap": is_triple,
                    "nights_counted": nights,
                })
            cur_date += timedelta(days=1)

        # Intraday holding (zero rollover crossings)
        if total_nights == 0:
            return (
                FinancingStatus.ZERO_INTRADAY,
                0.0,
                0,
                [],
                {"message": "Intraday position - zero rollover crossings occurred"}
            )

        # Overnight holding with unconfigured swap schedule -> MUST fail closed!
        if not schedule.is_configured or schedule.calculation_mode == SwapCalculationMode.UNCONFIGURED:
            return (
                FinancingStatus.UNAVAILABLE_COST,
                None,
                total_nights,
                [r["rollover_utc"] for r in rollover_records],
                {
                    "error": "Financing rates are unconfigured or unavailable for this instrument/account.",
                    "nights_held": total_nights,
                    "rollovers": rollover_records,
                }
            )

        # Rate lookup based on trade direction
        is_buy = side.upper() in ("BUY", "LONG")
        swap_rate = schedule.swap_long if is_buy else schedule.swap_short

        if swap_rate is None or not math.isfinite(swap_rate):
            return (
                FinancingStatus.UNAVAILABLE_COST,
                None,
                total_nights,
                [r["rollover_utc"] for r in rollover_records],
                {
                    "error": f"Swap rate for side '{side}' is None or non-finite.",
                    "nights_held": total_nights,
                }
            )

        # Compute swap amount in currency
        # Convention: Negative swap rate in broker specs is a COST to the trader (reduces P&L).
        # When expressing as a positive transaction cost: Cost = -1.0 * swap_amount
        if schedule.calculation_mode == SwapCalculationMode.POINTS:
            # Swap USD = volume_lots * contract_size * point_size * swap_rate * nights
            daily_swap = float(volume_lots) * float(contract_size) * float(point_size) * float(swap_rate)
            total_swap = daily_swap * total_nights
            # Monetary cost to trader (positive number represents cost)
            monetary_cost = round(-total_swap, 4)
        elif schedule.calculation_mode == SwapCalculationMode.CURRENCY:
            # Swap USD = volume_lots * swap_rate * nights
            daily_swap = float(volume_lots) * float(swap_rate)
            total_swap = daily_swap * total_nights
            monetary_cost = round(-total_swap, 4)
        elif schedule.calculation_mode == SwapCalculationMode.ANNUAL_PERCENTAGE:
            # Swap USD = notional_usd * (swap_rate / 36000) * nights
            notional = float(volume_lots) * float(contract_size) * float(entry_price)
            daily_swap = notional * (float(swap_rate) / 36000.0)
            total_swap = daily_swap * total_nights
            monetary_cost = round(-total_swap, 4)
        else:
            raise ValueError(f"Unsupported SwapCalculationMode: {schedule.calculation_mode}")

        details = {
            "calculation_mode": schedule.calculation_mode.value,
            "swap_rate": swap_rate,
            "nights_held": total_nights,
            "broker_swap_amount_usd": round(total_swap, 4),
            "rollover_records": rollover_records,
        }
        return (
            FinancingStatus.CALCULATED,
            monetary_cost,
            total_nights,
            [r["rollover_utc"] for r in rollover_records],
            details
        )

    # -------------------------------------------------------------------------
    # 3. Complete Unified Trade Cost Accounting
    # -------------------------------------------------------------------------
    def calculate_trade_costs(self, trade: TradeCostInput) -> TradeCostBreakdown:
        """
        Executes complete, auditable transaction-cost calculation for a trade.
        """
        is_buy = trade.side.upper() in ("BUY", "LONG")
        side_norm = "BUY" if is_buy else "SELL"
        qty_units = round(float(trade.volume_lots) * float(trade.contract_size), 4)

        # 1. Quote validation & mid-price computation
        if trade.entry_ask < trade.entry_bid or trade.exit_ask < trade.exit_bid:
            raise ValueError(
                f"Crossed quote rejected: Entry Bid={trade.entry_bid}/Ask={trade.entry_ask}, "
                f"Exit Bid={trade.exit_bid}/Ask={trade.exit_ask}"
            )
        entry_mid = round((trade.entry_bid + trade.entry_ask) / 2.0, 5)
        exit_mid = round((trade.exit_bid + trade.exit_ask) / 2.0, 5)
        entry_spread_pts = round(trade.entry_ask - trade.entry_bid, 5)
        exit_spread_pts = round(trade.exit_ask - trade.exit_bid, 5)

        # 2. Spread Cost Component:
        # Long entry executes at Ask (entry_mid + 0.5*spread); exit at Bid (exit_mid - 0.5*spread)
        # Short entry executes at Bid (entry_mid - 0.5*spread); exit at Ask (exit_mid + 0.5*spread)
        entry_spread_cost = round(0.5 * entry_spread_pts * qty_units, 4)
        exit_spread_cost = round(0.5 * exit_spread_pts * qty_units, 4)
        total_spread_cost = round(entry_spread_cost + exit_spread_cost, 4)
        spread_bps = round((entry_spread_pts / entry_mid) * 10000.0, 2) if entry_mid > 0 else 0.0

        # 3. Slippage Component:
        # Adverse slippage moves execution price further away from trader
        slip_entry_pts = self.calculate_slippage_points(
            volume_lots=trade.volume_lots,
            spread_points=entry_spread_pts,
            volatility_atr=trade.volatility_atr,
            is_gap=trade.is_entry_gap,
        )
        slip_exit_pts = self.calculate_slippage_points(
            volume_lots=trade.volume_lots,
            spread_points=exit_spread_pts,
            volatility_atr=trade.volatility_atr,
            is_gap=trade.is_exit_gap,
        )

        slip_entry_usd = round(slip_entry_pts * qty_units, 4)
        slip_exit_usd = round(slip_exit_pts * qty_units, 4)
        total_slip_usd = round(slip_entry_usd + slip_exit_usd, 4)

        # Directional execution prices
        if is_buy:
            entry_fill = round(trade.entry_ask + slip_entry_pts, 5)
            exit_fill = round(trade.exit_bid - slip_exit_pts, 5)
            gross_pnl = round((exit_fill - entry_fill) * qty_units, 4)
            mid_pnl = round((exit_mid - entry_mid) * qty_units, 4)
        else:
            entry_fill = round(trade.entry_bid - slip_entry_pts, 5)
            exit_fill = round(trade.exit_ask + slip_exit_pts, 5)
            gross_pnl = round((entry_fill - exit_fill) * qty_units, 4)
            mid_pnl = round((entry_mid - exit_mid) * qty_units, 4)

        # 4. Commission Component:
        comm_open = self.commission_schedule.calculate_commission(trade.volume_lots, is_entry=True)
        comm_close = self.commission_schedule.calculate_commission(trade.volume_lots, is_entry=False)
        comm_total = round(comm_open + comm_close, 4)

        # 5. Financing / Rollover Swap Component:
        fin_status, fin_cost, nights, roll_dates, fin_details = self.calculate_financing(
            side=side_norm,
            volume_lots=trade.volume_lots,
            contract_size=trade.contract_size,
            point_size=trade.point_size,
            entry_time_utc=trade.entry_time_utc,
            exit_time_utc=trade.exit_time_utc,
            entry_price=entry_fill,
        )

        # 6. Unified Total Costs & Net P&L:
        # Fails closed if financing is UNAVAILABLE_COST
        other_fees = 0.0
        if fin_status == FinancingStatus.UNAVAILABLE_COST:
            total_costs = None
            net_pnl = None
            effective_cost_per_unit = None
            effective_cost_bps = None
        else:
            actual_fin_cost = fin_cost or 0.0
            # Total costs encompass: spread + commission + slippage + financing + other fees
            total_costs = round(total_spread_cost + comm_total + total_slip_usd + actual_fin_cost + other_fees, 4)
            # Net PnL = mid_to_mid_pnl - total_costs == gross_realized_pnl - comm_total - fin_cost - other_fees
            net_pnl = round(gross_pnl - comm_total - actual_fin_cost - other_fees, 2)
            effective_cost_per_unit = round(total_costs / qty_units, 4) if qty_units > 0 else 0.0
            notional = round(entry_fill * qty_units, 2)
            effective_cost_bps = round((total_costs / notional) * 10000.0, 2) if notional > 0 else 0.0

        # Deterministic fingerprint
        spec_fingerprint = hashlib.sha256(
            f"{trade.symbol}:{trade.contract_size}:{trade.point_size}".encode("utf-8")
        ).hexdigest()[:16]

        now_str = datetime.now(timezone.utc).isoformat()

        return TradeCostBreakdown(
            symbol=trade.symbol,
            side=side_norm,
            volume_lots=trade.volume_lots,
            contract_size=trade.contract_size,
            quantity_units=qty_units,
            currency=trade.account_currency,
            entry_bid=trade.entry_bid,
            entry_ask=trade.entry_ask,
            entry_mid=entry_mid,
            entry_spread_points=entry_spread_pts,
            exit_bid=trade.exit_bid,
            exit_ask=trade.exit_ask,
            exit_mid=exit_mid,
            exit_spread_points=exit_spread_pts,
            entry_fill_price=entry_fill,
            exit_fill_price=exit_fill,
            entry_spread_cost_usd=entry_spread_cost,
            exit_spread_cost_usd=exit_spread_cost,
            total_spread_cost_usd=total_spread_cost,
            spread_relative_bps=spread_bps,
            commission_open_usd=comm_open,
            commission_close_usd=comm_close,
            commission_total_usd=comm_total,
            slippage_entry_points=slip_entry_pts,
            slippage_entry_usd=slip_entry_usd,
            slippage_exit_points=slip_exit_pts,
            slippage_exit_usd=slip_exit_usd,
            slippage_total_usd=total_slip_usd,
            nights_held=nights,
            rollover_dates=roll_dates,
            financing_status=fin_status,
            financing_cost_usd=fin_cost,
            financing_details=fin_details,
            other_fees_usd=other_fees,
            gross_realized_pnl_usd=round(gross_pnl, 2),
            mid_to_mid_gross_pnl_usd=round(mid_pnl, 2),
            total_transaction_costs_usd=round(total_costs, 2) if total_costs is not None else None,
            net_realized_pnl_usd=net_pnl,
            effective_cost_per_unit_usd=effective_cost_per_unit,
            effective_cost_basis_points=effective_cost_bps,
            cost_model_id=self.cost_model_id,
            cost_model_version=self.version,
            scenario_name=self.scenario_name,
            scenario_type=self.scenario_type,
            instrument_fingerprint=spec_fingerprint,
            calculated_at_utc=now_str,
            is_hypothetical=(self.scenario_type != CostScenarioType.OBSERVED_ACTUAL or self.slippage_spec.is_hypothetical),
            provenance_details={
                "commission_source": self.commission_schedule.source,
                "commission_version": self.commission_schedule.version,
                "financing_source": self.financing_schedule.source,
                "slippage_model": self.slippage_spec.model_type.value,
                "quote_source": trade.quote_source,
            }
        )

    # -------------------------------------------------------------------------
    # 4. Multi-Scenario Sensitivity Analysis
    # -------------------------------------------------------------------------
    @classmethod
    def create_scenario_engine(cls, scenario_key: str) -> "InstitutionalTransactionCostEngine":
        """Factory creating versioned institutional cost engines for scenario analysis."""
        key = scenario_key.lower().strip()

        if key in ("zero_cost_spread_only", "zero_cost_ideal"):
            return cls(
                commission_schedule=CommissionSchedule(
                    commission_per_lot_round_turn=0.0,
                    source="RESEARCH_HYPOTHESIS_ZERO_COMMISSION"
                ),
                slippage_spec=SlippageSpecification(
                    model_type=SlippageModelType.ZERO_SLIPPAGE,
                    fixed_slippage_points=0.0
                ),
                scenario_name="zero_cost_spread_only",
                scenario_type=CostScenarioType.ZERO_OVERHEAD_SPREAD_ONLY,
            )

        if key == "baseline_ecn":
            return cls(
                commission_schedule=CommissionSchedule(
                    commission_per_lot_round_turn=3.50, # $3.50/lot institutional ECN ($0.035/oz)
                    source="INSTITUTIONAL_ECN_BENCHMARK"
                ),
                slippage_spec=SlippageSpecification(
                    model_type=SlippageModelType.FIXED_POINTS,
                    fixed_slippage_points=0.05 # $0.05/oz
                ),
                scenario_name="baseline_ecn",
                scenario_type=CostScenarioType.HYPOTHETICAL_SIMULATION,
            )

        if key == "conservative_spot_gold":
            return cls(
                commission_schedule=CommissionSchedule(
                    commission_per_lot_round_turn=5.00, # $5.00/lot standard ($0.05/oz)
                    source="CONSERVATIVE_SPOT_GOLD_BENCHMARK"
                ),
                slippage_spec=SlippageSpecification(
                    model_type=SlippageModelType.FIXED_POINTS,
                    fixed_slippage_points=0.10 # $0.10/oz round-turn slippage buffer
                ),
                scenario_name="conservative_spot_gold",
                scenario_type=CostScenarioType.HYPOTHETICAL_SIMULATION,
            )

        if key == "elevated_spread":
            return cls(
                commission_schedule=CommissionSchedule(commission_per_lot_round_turn=5.00),
                slippage_spec=SlippageSpecification(fixed_slippage_points=0.15),
                scenario_name="elevated_spread",
                scenario_type=CostScenarioType.HYPOTHETICAL_STRESS,
            )

        if key in ("stress_test_extreme", "stress_spread"):
            return cls(
                commission_schedule=CommissionSchedule(
                    commission_per_lot_round_turn=7.00, # $7.00/lot ($0.07/oz)
                    source="STRESS_TEST_EXTREME_SCENARIO"
                ),
                slippage_spec=SlippageSpecification(
                    model_type=SlippageModelType.FIXED_POINTS,
                    fixed_slippage_points=0.25 # $0.25/oz
                ),
                scenario_name="stress_test_extreme",
                scenario_type=CostScenarioType.HYPOTHETICAL_STRESS,
            )

        raise ValueError(f"Unknown cost scenario key: '{scenario_key}'")

    @classmethod
    def evaluate_all_scenarios(
        cls,
        trade_input: TradeCostInput,
        scenario_keys: Optional[List[str]] = None,
    ) -> Dict[str, TradeCostBreakdown]:
        """
        Evaluates sensitivity of a single trade across multiple cost scenarios without modifying source data.
        """
        keys = scenario_keys or [
            "zero_cost_spread_only",
            "baseline_ecn",
            "conservative_spot_gold",
            "stress_test_extreme",
        ]
        results = {}
        for k in keys:
            engine = cls.create_scenario_engine(k)
            # If stress spread scenario, apply elevated spread multiplier
            if k in ("elevated_spread", "stress_spread", "stress_test_extreme") and k == "stress_spread":
                elevated_input = TradeCostInput(
                    symbol=trade_input.symbol,
                    side=trade_input.side,
                    volume_lots=trade_input.volume_lots,
                    contract_size=trade_input.contract_size,
                    entry_bid=trade_input.entry_bid - 0.20,
                    entry_ask=trade_input.entry_ask + 0.20,
                    exit_bid=trade_input.exit_bid - 0.20,
                    exit_ask=trade_input.exit_ask + 0.20,
                    entry_time_utc=trade_input.entry_time_utc,
                    exit_time_utc=trade_input.exit_time_utc,
                    account_currency=trade_input.account_currency,
                    quote_currency=trade_input.quote_currency,
                    point_size=trade_input.point_size,
                    pip_size=trade_input.pip_size,
                    volatility_atr=trade_input.volatility_atr,
                    quote_source=f"HYPOTHETICAL_STRESS_SPREAD({trade_input.quote_source})",
                )
                results[k] = engine.calculate_trade_costs(elevated_input)
            else:
                results[k] = engine.calculate_trade_costs(trade_input)
        return results


# =============================================================================
# Backward Compatibility Facade: ExecutionCostModel
# =============================================================================

@dataclass(frozen=True)
class ExecutionCostModel:
    """
    Versioned execution cost model for XAU/USD Gold and other instruments.
    Preserves existing API surface while delegating to InstitutionalTransactionCostEngine.
    """
    name: str = "conservative_spot_gold_v1"
    version: str = "2.0.0"

    # Round-turn costs per troy ounce in USD
    commission_per_ounce_usd: float = 0.05       # $5.00 per 100 oz standard lot = $0.05/oz round-turn
    slippage_per_ounce_usd: float = 0.10         # Conservative 10 cents/oz slippage buffer round-turn

    # Metadata on cost origins
    spread_source: Literal["OBSERVED_QUOTE", "M1_BAR_CLOSE_PROXY", "ESTIMATED"] = "M1_BAR_CLOSE_PROXY"
    commission_source: Literal["CONSERVATIVE_RESEARCH_BENCHMARK", "BROKER_SPECIFIED", "ESTIMATED"] = "CONSERVATIVE_RESEARCH_BENCHMARK"
    slippage_source: Literal["OBSERVED", "ESTIMATED"] = "ESTIMATED"

    @property
    def commission_per_side_usd(self) -> float:
        """Commission per side in USD per troy ounce (half of round-turn)."""
        return round(self.commission_per_ounce_usd / 2.0, 4)

    @property
    def commission_round_turn_usd(self) -> float:
        """Total round-turn commission in USD per troy ounce."""
        return self.commission_per_ounce_usd

    @property
    def slippage_per_side_usd(self) -> float:
        """Slippage buffer per side in USD per troy ounce (half of round-turn)."""
        return round(self.slippage_per_ounce_usd / 2.0, 4)

    @property
    def slippage_round_turn_usd(self) -> float:
        """Total round-turn slippage buffer in USD per troy ounce."""
        return self.slippage_per_ounce_usd

    @property
    def total_friction_per_ounce_usd(self) -> float:
        """Total additional round-turn friction (commission + slippage) beyond executable bid/ask spread."""
        return round(self.commission_per_ounce_usd + self.slippage_per_ounce_usd, 4)

    def calculate_net_pnl(
        self,
        side: str,
        entry_price: float,
        exit_price: float,
        quantity_ounces: float = 1.0,
        spread_already_in_prices: bool = True
    ) -> float:
        """
        Calculate realized net PnL in USD.
        Gross PnL = (Bid_exit - Ask_entry) * ounces (for Long)
        Net PnL = Gross PnL - (commission_round_turn + slippage_round_turn) * ounces
        """
        s = side.upper()
        if s in ("BUY", "LONG"):
            gross_pnl = (exit_price - entry_price) * quantity_ounces
        else:
            gross_pnl = (entry_price - exit_price) * quantity_ounces

        friction = self.total_friction_per_ounce_usd * quantity_ounces
        return round(gross_pnl - friction, 2)

    def to_institutional_engine(self) -> InstitutionalTransactionCostEngine:
        """Converts this model into a configured InstitutionalTransactionCostEngine instance."""
        comm_per_lot = round(self.commission_per_ounce_usd * 100.0, 4)
        comm_sched = CommissionSchedule(
            commission_per_lot_round_turn=comm_per_lot,
            source=f"EXECUTION_COST_MODEL_{self.name.upper()}",
            version=self.version,
        )
        slip_spec = SlippageSpecification(
            model_type=SlippageModelType.FIXED_POINTS if self.slippage_per_ounce_usd > 0 else SlippageModelType.ZERO_SLIPPAGE,
            fixed_slippage_points=self.slippage_per_side_usd, # half applied to entry, half to exit
            source=self.slippage_source,
            version=self.version,
        )
        return InstitutionalTransactionCostEngine(
            commission_schedule=comm_sched,
            slippage_spec=slip_spec,
            scenario_name=self.name,
            version=self.version,
        )


# Canonical Predefined Cost Scenarios
COST_SCENARIOS: Dict[str, ExecutionCostModel] = {
    "zero_cost_spread_only": ExecutionCostModel(
        name="zero_cost_spread_only",
        version="2.0.0",
        commission_per_ounce_usd=0.0,
        slippage_per_ounce_usd=0.0,
        slippage_source="ESTIMATED"
    ),
    "zero_cost_ideal": ExecutionCostModel(
        name="zero_cost_spread_only",
        version="2.0.0",
        commission_per_ounce_usd=0.0,
        slippage_per_ounce_usd=0.0,
        slippage_source="ESTIMATED"
    ),
    "baseline_ecn": ExecutionCostModel(
        name="baseline_ecn",
        version="2.0.0",
        commission_per_ounce_usd=0.035, # $3.50/lot institutional round-turn ($0.0175/side)
        slippage_per_ounce_usd=0.05,    # $0.05/oz round-turn slippage ($0.025/side)
        slippage_source="ESTIMATED"
    ),
    "conservative_spot_gold": ExecutionCostModel(
        name="conservative_spot_gold",
        version="2.0.0",
        commission_per_ounce_usd=0.05,  # $5.00/lot standard round-turn ($0.025/side)
        slippage_per_ounce_usd=0.10,    # $0.10/oz round-turn slippage ($0.05/side)
        slippage_source="ESTIMATED"
    ),
    "stress_test_extreme": ExecutionCostModel(
        name="stress_test_extreme",
        version="2.0.0",
        commission_per_ounce_usd=0.07,  # $7.00/lot elevated retail round-turn ($0.035/side)
        slippage_per_ounce_usd=0.25,    # $0.25/oz round-turn slippage buffer ($0.125/side)
        slippage_source="ESTIMATED"
    )
}

DEFAULT_COST_MODEL = COST_SCENARIOS["conservative_spot_gold"]
