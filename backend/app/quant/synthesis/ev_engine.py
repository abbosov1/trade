"""
Phase 5 Milestone 6: Expected Value Engine for XAU/USD.

Implements dimensionally consistent, direction-specific net expected value (EV) evaluation:
- Formula: EV_net(d) = sum_j P(j | d) * G_j(d) - C_unembedded(d)
- Outcome states: TAKE_PROFIT, STOP_LOSS, VERTICAL_EXPIRY.
- No double counting: Executable Ask/Bid prices already incorporate the quote spread.
- Unembedded costs: Commissions and unmodeled execution slippage included exactly once.
- Fail closed with EV_ESTIMATION_UNAVAILABLE when justified conditional payoff estimates are absent.
"""

from __future__ import annotations

import math
from typing import Optional, Tuple

from backend.app.quant.signals.dynamic_barriers import DynamicBarrierOutput
from backend.app.quant.synthesis.models import (
    ExpectedValueResult,
    ModelPredictionPayload,
    PayoffDistribution,
    RejectionReasonCode,
    SynthesisPolicyConfig,
    TradeDirection,
)


class ExpectedValueEngine:
    """
    Evaluates net expected monetary value of trade candidates without double-counting spread or slippage.
    """

    @classmethod
    def calculate_expected_value(
        cls,
        direction: TradeDirection,
        barrier: DynamicBarrierOutput,
        payoff_distribution: Optional[PayoffDistribution],
        config: SynthesisPolicyConfig,
        effective_units: float = 100.0,
        fx_rate: float = 1.0,
    ) -> ExpectedValueResult:
        """
        Calculates Net Expected Value in USD/oz and in account currency.
        Enforces strict conditional outcome probability justification.
        """
        dir_str = direction.value

        # 1. Check for Payoff Distribution Justification
        if payoff_distribution is None or not payoff_distribution.is_justified:
            if config.require_justified_payoff:
                return ExpectedValueResult(
                    direction=dir_str,
                    is_justified=False,
                    ev_net_usd_per_oz=0.0,
                    ev_net_account=0.0,
                    gross_tp_reward_usd_per_oz=0.0,
                    gross_sl_loss_usd_per_oz=0.0,
                    unembedded_costs_usd_per_oz=0.0,
                    total_friction_account=0.0,
                    p_take_profit=0.0,
                    p_stop_loss=0.0,
                    p_vertical_expiry=0.0,
                    rejection_reason=(
                        f"{RejectionReasonCode.EV_ESTIMATION_UNAVAILABLE.value}: "
                        "Direction-specific conditional payoff evidence is absent or unjustified; "
                        "classification probability cannot be mapped to trade outcome"
                    ),
                )

        # 2. Extract Gross Barrier Payoffs (USD per ounce)
        # In DynamicBarrierOutput:
        # trade_target_reward_price is (P_tp - P_entry) for BUY, (P_entry - P_tp) for SELL
        # trade_stop_risk_price is (P_entry - P_sl) for BUY, (P_sl - P_entry) for SELL
        # Both prices use executable Bid/Ask, so spread is already embedded in the gross barrier distance.
        gross_tp = float(barrier.trade_target_reward_price)
        gross_sl = float(barrier.trade_stop_risk_price)
        gross_exp = float(payoff_distribution.expected_expiry_drift_usd_per_oz) if payoff_distribution else 0.0

        p_tp = float(payoff_distribution.p_take_profit) if payoff_distribution else 0.0
        p_sl = float(payoff_distribution.p_stop_loss) if payoff_distribution else 0.0
        p_exp = float(payoff_distribution.p_vertical_expiry) if payoff_distribution else 0.0

        # Validate outcome probabilities sum to 1 within tolerance
        p_sum = p_tp + p_sl + p_exp
        if abs(p_sum - 1.0) > 1e-4:
            return ExpectedValueResult(
                direction=dir_str,
                is_justified=False,
                ev_net_usd_per_oz=0.0,
                ev_net_account=0.0,
                gross_tp_reward_usd_per_oz=gross_tp,
                gross_sl_loss_usd_per_oz=gross_sl,
                unembedded_costs_usd_per_oz=0.0,
                total_friction_account=0.0,
                p_take_profit=p_tp,
                p_stop_loss=p_sl,
                p_vertical_expiry=p_exp,
                rejection_reason=(
                    f"{RejectionReasonCode.PROBABILITY_INVALID_SUM.value}: "
                    f"conditional payoff probabilities sum to {p_sum:.5f} != 1.0"
                ),
            )

        # 3. Compute Unembedded Execution Costs
        # Commissions and unmodeled slippage not already in executable Bid/Ask prices
        c_unembedded_oz = float(config.commission_usd_per_ounce) + float(config.unembedded_slippage_usd_per_ounce)

        # 4. Compute Net Expected Value
        # EV_net = P(TP) * G_TP - P(SL) * G_SL + P(EXP) * G_EXP - C_unembedded
        gross_expected_payoff_oz = (p_tp * gross_tp) - (p_sl * gross_sl) + (p_exp * gross_exp)
        net_ev_usd_per_oz = gross_expected_payoff_oz - c_unembedded_oz

        # Monetary EV in account currency
        net_ev_account = net_ev_usd_per_oz * effective_units * fx_rate
        total_friction_account = c_unembedded_oz * effective_units * fx_rate

        return ExpectedValueResult(
            direction=dir_str,
            is_justified=True,
            ev_net_usd_per_oz=round(net_ev_usd_per_oz, 4),
            ev_net_account=round(net_ev_account, 2),
            gross_tp_reward_usd_per_oz=round(gross_tp, 4),
            gross_sl_loss_usd_per_oz=round(gross_sl, 4),
            unembedded_costs_usd_per_oz=round(c_unembedded_oz, 4),
            total_friction_account=round(total_friction_account, 2),
            p_take_profit=round(p_tp, 4),
            p_stop_loss=round(p_sl, 4),
            p_vertical_expiry=round(p_exp, 4),
            rejection_reason=None,
        )
