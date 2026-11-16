"""
Phase 8: Conservative Bid/Ask Fill Simulation, Partial Fills & Adverse Gap Execution.
Enforces institutional execution conventions:
1. BUY orders execute against Ask (+ adverse entry slippage); exits against Bid (- adverse exit slippage).
2. SELL orders execute against Bid (- adverse entry slippage); exits against Ask (+ adverse exit slippage).
3. Zero spread double-counting: Spread is natively reflected by side selection.
4. Commission applied exactly once per tranche.
5. Adverse gap handling: Gap breaches execute at the opening executable quote plus adverse slippage, NEVER at barrier.
6. Ambiguous intra-bar barriers: Conservative STOP-FIRST resolution.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.slippage_model import SlippageModel


@dataclass
class FillCalculationResult:
    """Detailed result of a single simulated fill calculation."""
    reference_quote_price: float
    simulated_fill_price: float
    adverse_slippage_points: float
    commission_paid: float
    filled_volume: float
    remaining_volume: float
    is_complete: bool
    is_gap_fill: bool
    provenance: Dict[str, Any]


class FillModel:
    """Authoritative conservative fill and pricing engine for local paper execution."""

    @classmethod
    def calculate_entry_fill(
        cls,
        side: str,
        bid: float,
        ask: float,
        requested_volume: float,
        spread_points: Optional[float],
        volatility_atr: Optional[float],
        policy: PaperExecutionPolicy,
        available_liquidity_lots: Optional[float] = None,
    ) -> FillCalculationResult:
        """
        Simulates entry order execution at executable market quote.
        - BUY: executes at Ask + adverse slippage
        - SELL: executes at Bid - adverse slippage
        """
        s = side.upper()
        if s not in ("BUY", "SELL"):
            raise ValueError(f"Invalid order side '{side}'. Must be 'BUY' or 'SELL'.")

        # Determine reference executable quote
        ref_price = ask if s == "BUY" else bid

        # Determine fill volume (support partial fills under synthetic liquidity cap)
        cap = policy.synthetic_liquidity_cap_lots
        if available_liquidity_lots is not None and available_liquidity_lots > 0:
            cap = min(cap, available_liquidity_lots)

        if policy.partial_fill_supported and requested_volume > cap:
            fill_vol = round(cap, 4)
            rem_vol = round(requested_volume - fill_vol, 4)
            is_complete = False
        else:
            fill_vol = round(requested_volume, 4)
            rem_vol = 0.0
            is_complete = True

        # Calculate adverse slippage
        slip_points, prov = SlippageModel.calculate_adverse_slippage_points(
            volume_lots=fill_vol,
            spread_points=spread_points or (ask - bid),
            volatility_atr=volatility_atr,
            policy=policy,
            is_gap=False,
        )

        sim_price = SlippageModel.apply_directional_slippage(
            base_price=ref_price,
            slippage_points=slip_points,
            side=s,
            is_entry=True
        )

        # Commission applied exactly once per fill tranche
        commission = round(fill_vol * policy.commission_per_lot, 4)

        prov.update({
            "order_side": s,
            "executable_reference_price": ref_price,
            "simulated_fill_price": sim_price,
            "bid": bid,
            "ask": ask,
            "fill_volume": fill_vol,
            "remaining_volume": rem_vol,
            "commission": commission,
        })

        return FillCalculationResult(
            reference_quote_price=ref_price,
            simulated_fill_price=sim_price,
            adverse_slippage_points=slip_points,
            commission_paid=commission,
            filled_volume=fill_vol,
            remaining_volume=rem_vol,
            is_complete=is_complete,
            is_gap_fill=False,
            provenance=prov,
        )

    @classmethod
    def calculate_exit_fill(
        cls,
        side: str,
        bid: float,
        ask: float,
        volume_to_close: float,
        spread_points: Optional[float],
        volatility_atr: Optional[float],
        policy: PaperExecutionPolicy,
        is_gap: bool = False,
        gap_opening_quote: Optional[float] = None,
    ) -> FillCalculationResult:
        """
        Simulates position liquidation / exit execution.
        - Long position (BUY): closes at Bid - adverse exit slippage
        - Short position (SELL): closes at Ask + adverse exit slippage
        - Gap stop: uses opening quote, NEVER the barrier price!
        """
        s = side.upper()
        if s not in ("BUY", "SELL"):
            raise ValueError(f"Invalid position side '{side}'. Must be 'BUY' or 'SELL'.")

        if is_gap and gap_opening_quote is not None:
            ref_price = gap_opening_quote
        else:
            # Normal liquidation side: Long closes at Bid, Short closes at Ask
            ref_price = bid if s == "BUY" else ask

        slip_points, prov = SlippageModel.calculate_adverse_slippage_points(
            volume_lots=volume_to_close,
            spread_points=spread_points or (ask - bid),
            volatility_atr=volatility_atr,
            policy=policy,
            is_gap=is_gap,
        )

        sim_price = SlippageModel.apply_directional_slippage(
            base_price=ref_price,
            slippage_points=slip_points,
            side=s,
            is_entry=False
        )

        commission = round(volume_to_close * policy.commission_per_lot, 4)

        prov.update({
            "position_side": s,
            "exit_reference_price": ref_price,
            "simulated_exit_price": sim_price,
            "is_gap": is_gap,
            "gap_opening_quote": gap_opening_quote,
            "volume_closed": volume_to_close,
            "commission": commission,
        })

        return FillCalculationResult(
            reference_quote_price=ref_price,
            simulated_fill_price=sim_price,
            adverse_slippage_points=slip_points,
            commission_paid=commission,
            filled_volume=volume_to_close,
            remaining_volume=0.0,
            is_complete=True,
            is_gap_fill=is_gap,
            provenance=prov,
        )

    @classmethod
    def resolve_ambiguous_intra_bar(
        cls,
        side: str,
        bar_open: float,
        bar_high: float,
        bar_low: float,
        bar_close: float,
        stop_loss_price: float,
        take_profit_price: float,
    ) -> Tuple[str, Optional[float], bool]:
        """
        Conservative barrier resolution when evaluating an OHLC candle.
        Returns (outcome, executable_exit_ref, is_gap):
        - outcome: 'STOP_LOSS', 'TAKE_PROFIT', 'NONE'
        - If BOTH SL and TP are touched in the same bar: STOP-FIRST resolution.
        - Detects adverse gaps where bar_open gaps beyond stop-loss.
        """
        s = side.upper()
        if s == "BUY":
            # Long position: SL is below entry, TP is above entry
            sl_breached = bar_low <= stop_loss_price
            tp_breached = bar_high >= take_profit_price

            if sl_breached and tp_breached:
                # Conservative STOP-FIRST resolution
                is_gap = bar_open < stop_loss_price
                exit_ref = bar_open if is_gap else stop_loss_price
                return "STOP_LOSS", exit_ref, is_gap

            if sl_breached:
                is_gap = bar_open < stop_loss_price
                exit_ref = bar_open if is_gap else stop_loss_price
                return "STOP_LOSS", exit_ref, is_gap

            if tp_breached:
                is_gap = bar_open > take_profit_price
                exit_ref = bar_open if is_gap else take_profit_price
                return "TAKE_PROFIT", exit_ref, is_gap

            return "NONE", None, False

        else:
            # Short position: SL is above entry, TP is below entry
            sl_breached = bar_high >= stop_loss_price
            tp_breached = bar_low <= take_profit_price

            if sl_breached and tp_breached:
                # Conservative STOP-FIRST resolution
                is_gap = bar_open > stop_loss_price
                exit_ref = bar_open if is_gap else stop_loss_price
                return "STOP_LOSS", exit_ref, is_gap

            if sl_breached:
                is_gap = bar_open > stop_loss_price
                exit_ref = bar_open if is_gap else stop_loss_price
                return "STOP_LOSS", exit_ref, is_gap

            if tp_breached:
                is_gap = bar_open < take_profit_price
                exit_ref = bar_open if is_gap else take_profit_price
                return "TAKE_PROFIT", exit_ref, is_gap

            return "NONE", None, False
