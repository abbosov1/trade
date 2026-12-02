"""
Phase 15.4.2: Transaction Cost Layer Decomposition Module.

Decomposes trading performance across individual microstructure cost layers:
1. Gross Mid-to-Mid Performance.
2. Quoted Spread Impact.
3. Broker Commissions (opening & closing).
4. Adverse Execution Slippage.
5. Holding-Period Financing & Swap Rollovers.
6. Final Realized Net Performance.

Fail-Closed Cost Integrity:
If any trade has missing or unavailable financing rates (FinancingStatus.UNAVAILABLE_COST),
the entire net performance is flagged as incomplete (is_cost_complete=False) and net metrics
are strictly withheld (None) rather than reporting misleading, inflated profits.
"""

from typing import List, Optional, Tuple, Dict, Any
import numpy as np

from backend.app.quant.stats.schemas import CostLayerDecomposition, TradeRecord
from backend.app.quant.execution.cost_model import FinancingStatus, TradeCostBreakdown


def decompose_trade_costs(
    trades: List[TradeRecord],
) -> CostLayerDecomposition:
    """
    Aggregates trade-level cost items into an institutional 6-layer decomposition.
    Enforces fail-closed protection for incomplete financing or uncosted executions.
    """
    total_trades = len(trades)
    if total_trades == 0:
        return CostLayerDecomposition(
            is_cost_complete=True,
            cost_completeness_status="NO_TRADES",
            total_trades_evaluated=0,
            incomplete_trades_count=0,
            gross_mid_to_mid_pnl_usd=0.0,
            total_spread_cost_usd=0.0,
            spread_adjusted_pnl_usd=0.0,
            total_commission_usd=0.0,
            commission_adjusted_pnl_usd=0.0,
            total_slippage_usd=0.0,
            slippage_adjusted_pnl_usd=0.0,
            total_financing_cost_usd=0.0,
            financing_adjusted_pnl_usd=0.0,
            final_net_realized_pnl_usd=0.0,
            friction_drag_pct_of_gross=0.0,
        )

    gross_mid_to_mid = 0.0
    total_spread = 0.0
    total_commission = 0.0
    total_slippage = 0.0
    total_financing: float = 0.0

    incomplete_count = 0
    missing_reasons: List[str] = []

    for t in trades:
        # Check if trade has incomplete financing or missing cost
        if t.financing_status == FinancingStatus.UNAVAILABLE_COST.value or t.financing_cost_usd is None:
            incomplete_count += 1
            missing_reasons.append(f"Trade {t.trade_id} missing financing rate across rollover")
        elif t.net_pnl_usd is None:
            incomplete_count += 1
            missing_reasons.append(f"Trade {t.trade_id} has undefined net realized PnL")
        else:
            total_financing += t.financing_cost_usd

        # Mid-to-mid is Gross Quote PnL + Spread Cost
        # Since Spread-Adjusted PnL = Mid-to-Mid - Spread Cost == Gross Quote PnL
        gross_quote = t.gross_pnl_usd
        spread_c = t.spread_cost_usd
        mid_to_mid = gross_quote + spread_c

        gross_mid_to_mid += mid_to_mid
        total_spread += spread_c
        total_commission += t.commission_usd
        total_slippage += t.slippage_usd

    # Layer trajectories
    spread_adjusted_pnl = gross_mid_to_mid - total_spread
    commission_adjusted_pnl = spread_adjusted_pnl - total_commission
    slippage_adjusted_pnl = commission_adjusted_pnl - total_slippage

    if incomplete_count > 0:
        # Fail-closed: Net metrics cannot be honestly reported
        return CostLayerDecomposition(
            is_cost_complete=False,
            cost_completeness_status="INCOMPLETE_MISSING_FINANCING_RATES",
            total_trades_evaluated=total_trades,
            incomplete_trades_count=incomplete_count,
            gross_mid_to_mid_pnl_usd=round(gross_mid_to_mid, 2),
            total_spread_cost_usd=round(total_spread, 2),
            spread_adjusted_pnl_usd=round(spread_adjusted_pnl, 2),
            total_commission_usd=round(total_commission, 2),
            commission_adjusted_pnl_usd=round(commission_adjusted_pnl, 2),
            total_slippage_usd=round(total_slippage, 2),
            slippage_adjusted_pnl_usd=round(slippage_adjusted_pnl, 2),
            total_financing_cost_usd=None,
            financing_adjusted_pnl_usd=None,
            final_net_realized_pnl_usd=None,
            friction_drag_pct_of_gross=None,
        )

    financing_adjusted_pnl = slippage_adjusted_pnl - total_financing
    final_net_pnl = financing_adjusted_pnl

    total_friction = total_spread + total_commission + total_slippage + total_financing
    if gross_mid_to_mid > 1e-4:
        drag_pct = (total_friction / gross_mid_to_mid) * 100.0
    else:
        drag_pct = None

    return CostLayerDecomposition(
        is_cost_complete=True,
        cost_completeness_status="COMPLETE",
        total_trades_evaluated=total_trades,
        incomplete_trades_count=0,
        gross_mid_to_mid_pnl_usd=round(gross_mid_to_mid, 2),
        total_spread_cost_usd=round(total_spread, 2),
        spread_adjusted_pnl_usd=round(spread_adjusted_pnl, 2),
        total_commission_usd=round(total_commission, 2),
        commission_adjusted_pnl_usd=round(commission_adjusted_pnl, 2),
        total_slippage_usd=round(total_slippage, 2),
        slippage_adjusted_pnl_usd=round(slippage_adjusted_pnl, 2),
        total_financing_cost_usd=round(total_financing, 2),
        financing_adjusted_pnl_usd=round(financing_adjusted_pnl, 2),
        final_net_realized_pnl_usd=round(final_net_pnl, 2),
        friction_drag_pct_of_gross=round(drag_pct, 2) if drag_pct is not None else None,
    )
