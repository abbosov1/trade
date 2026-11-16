"""
Phase 5 Milestone 4: Multi-Dimensional Portfolio Risk Engine.
Evaluates portfolio heat, drawdown throttling, volatility circuit breakers,
streak recovery multipliers, and physical exposure headroom under local simulation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

from backend.app.models.risk_state import (
    AccountSnapshot,
    PlatformRiskState,
)
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.recovery_manager import RiskStateEnum
from backend.app.quant.risk.risk_policy import RiskPolicyConfig, RiskPolicyConfigError


class RiskRejectionCode(str, Enum):
    """Explicit typed rejection codes for pre-trade risk gates."""
    PLATFORM_HALTED = "PLATFORM_HALTED"
    COOLDOWN_ACTIVE = "COOLDOWN_ACTIVE"
    UNAPPROVED_RISK_POLICY = "UNAPPROVED_RISK_POLICY"
    POSITION_CAPACITY_EXCEEDED = "POSITION_CAPACITY_EXCEEDED"
    PER_TRADE_RISK_BUDGET_EXCEEDED = "PER_TRADE_RISK_BUDGET_EXCEEDED"
    PORTFOLIO_HEAT_EXCEEDED = "PORTFOLIO_HEAT_EXCEEDED"
    SYMBOL_HEAT_EXCEEDED = "SYMBOL_HEAT_EXCEEDED"
    INSUFFICIENT_MARGIN_HEADROOM = "INSUFFICIENT_MARGIN_HEADROOM"
    GROSS_EXPOSURE_LIMIT_EXCEEDED = "GROSS_EXPOSURE_LIMIT_EXCEEDED"
    NET_EXPOSURE_LIMIT_EXCEEDED = "NET_EXPOSURE_LIMIT_EXCEEDED"
    INVALID_STOP_DISTANCE = "INVALID_STOP_DISTANCE"
    INVALID_PROPOSED_VOLUME = "INVALID_PROPOSED_VOLUME"
    SPECIFICATION_FINGERPRINT_MISMATCH = "SPECIFICATION_FINGERPRINT_MISMATCH"
    # Milestone 5: Economic News Blackout & Spread Surge Codes
    NEWS_BLACKOUT_ACTIVE = "NEWS_BLACKOUT_ACTIVE"
    NEWS_CALENDAR_UNAVAILABLE = "NEWS_CALENDAR_UNAVAILABLE"
    NEWS_CALENDAR_STALE = "NEWS_CALENDAR_STALE"
    NEWS_EVENT_REVISION_INVALID = "NEWS_EVENT_REVISION_INVALID"
    NEWS_EVENT_TIME_INVALID = "NEWS_EVENT_TIME_INVALID"
    NEWS_SPREAD_SURGE = "NEWS_SPREAD_SURGE"
    NEWS_EVENT_OVERLAP_RESTRICTION = "NEWS_EVENT_OVERLAP_RESTRICTION"


@dataclass(frozen=True)
class RiskGateEvaluationResult:
    """Deterministic result of pre-trade risk gate evaluation."""
    is_accepted: bool
    rejection_reasons: List[str]
    effective_risk_fraction: float
    stop_risk_account: float
    required_margin_account: float
    gross_units: float
    signed_net_units: float
    drawdown_multiplier: float
    volatility_multiplier: float
    streak_multiplier: float


class MultiDimensionalRiskEngine:
    """Pre-trade gatekeeper enforcing dimensional risk constraints."""

    @staticmethod
    def calculate_drawdown_multiplier(
        current_drawdown: float,
        policy: RiskPolicyConfig,
    ) -> Tuple[float, int]:
        """
        Calculates drawdown tier and corresponding risk multiplier.
        Returns (multiplier, tier).
        """
        if current_drawdown < policy.drawdown_tier_1_threshold:
            return 1.00, 0
        elif current_drawdown < policy.drawdown_tier_2_threshold:
            return 0.50, 1
        elif current_drawdown < policy.drawdown_tier_3_halt_threshold:
            return 0.25, 2
        else:
            return 0.00, 3

    @staticmethod
    def calculate_volatility_multiplier(volatility_regime: str) -> float:
        """Calculates risk scaling multiplier from canonical Milestone 1 volatility state."""
        regime = str(volatility_regime).upper()
        if regime in ("LOW", "NORMAL"):
            return 1.00
        elif regime == "ELEVATED":
            return 0.75
        elif regime == "HIGH":
            return 0.50
        elif regime in ("EXTREME", "UNKNOWN"):
            return 0.00
        return 0.00

    @staticmethod
    def calculate_streak_multiplier(
        consecutive_losses: int,
        cooldown_probation_active: bool,
        policy: RiskPolicyConfig,
    ) -> float:
        """
        Calculates streak risk multiplier, resolving the probationary recovery deadlock.
        When consecutive_losses >= 3:
        - If cooldown_probation_active == False (cooldown running): 0.00
        - If cooldown_probation_active == True (probation running): 0.50
        """
        if consecutive_losses < policy.consecutive_loss_limit:
            return 1.00
        elif cooldown_probation_active:
            return policy.probationary_risk_multiplier
        else:
            return 0.00

    @classmethod
    def evaluate_pre_trade_gates(
        cls,
        account_risk_state: PlatformRiskState,
        snapshot: AccountSnapshot,
        spec: BrokerInstrumentSpecification,
        policy: RiskPolicyConfig,
        proposed_volume_lots: float,
        entry_price_target: float,
        stop_loss_price: float,
        side: str,
        expected_spec_fingerprint: Optional[str] = None,
        news_blackout_result: Optional[Any] = None,
    ) -> RiskGateEvaluationResult:
        """
        Evaluates all pre-trade risk gates against the point-in-time valuation snapshot.
        """
        rejections: List[str] = []

        # 0. Policy Validation
        try:
            policy.validate()
        except RiskPolicyConfigError as e:
            rejections.append(f"{RiskRejectionCode.UNAPPROVED_RISK_POLICY.value}: {e}")
            return RiskGateEvaluationResult(
                is_accepted=False,
                rejection_reasons=rejections,
                effective_risk_fraction=0.0,
                stop_risk_account=0.0,
                required_margin_account=0.0,
                gross_units=0.0,
                signed_net_units=0.0,
                drawdown_multiplier=0.0,
                volatility_multiplier=0.0,
                streak_multiplier=0.0,
            )

        # 0.1 Fingerprint Validation (Drift Prevention)
        if expected_spec_fingerprint and spec.fingerprint != expected_spec_fingerprint:
            rejections.append(
                f"{RiskRejectionCode.SPECIFICATION_FINGERPRINT_MISMATCH.value}: "
                f"spec changed from {expected_spec_fingerprint} to {spec.fingerprint}"
            )

        # 1. State Machine Blockers
        if account_risk_state.is_halted or account_risk_state.state_machine_enum == RiskStateEnum.HALTED.value:
            rejections.append(RiskRejectionCode.PLATFORM_HALTED.value)
        if account_risk_state.state_machine_enum == RiskStateEnum.COOLDOWN.value:
            rejections.append(RiskRejectionCode.COOLDOWN_ACTIVE.value)

        # 1.1 High-Impact Economic News Blackout & Spread Surge Gate (Milestone 5)
        if policy.enable_news_blackout and news_blackout_result is not None:
            state_val = getattr(news_blackout_result.state, "value", str(news_blackout_result.state))
            if state_val == "CALENDAR_DATA_UNAVAILABLE":
                rejections.append(
                    f"{RiskRejectionCode.NEWS_CALENDAR_UNAVAILABLE.value}: {news_blackout_result.reason}"
                )
            elif state_val in ("PRE_EVENT_RESTRICTION", "IMMINENT_RELEASE_FREEZE", "POST_EVENT_COOLOFF"):
                if hasattr(news_blackout_result, "active_intervals") and len(news_blackout_result.active_intervals) > 1:
                    rejections.append(
                        f"{RiskRejectionCode.NEWS_EVENT_OVERLAP_RESTRICTION.value}: {news_blackout_result.reason}"
                    )
                else:
                    rejections.append(
                        f"{RiskRejectionCode.NEWS_BLACKOUT_ACTIVE.value}: {news_blackout_result.reason}"
                    )
            elif state_val == "SPREAD_EXTENSION_HOLD" or getattr(news_blackout_result, "is_spread_surge_active", False):
                rejections.append(
                    f"{RiskRejectionCode.NEWS_SPREAD_SURGE.value}: {news_blackout_result.reason}"
                )

        # 2. Position Capacity Gate
        active_count = snapshot.open_positions_count + snapshot.pending_orders_count
        max_allowed_pos = 1 if account_risk_state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value else policy.max_concurrent_positions
        if active_count >= max_allowed_pos:
            rejections.append(
                f"{RiskRejectionCode.POSITION_CAPACITY_EXCEEDED.value}: "
                f"active_count={active_count} >= max_allowed={max_allowed_pos}"
            )

        # 3. Input Validation
        if proposed_volume_lots <= 0.0:
            rejections.append(f"{RiskRejectionCode.INVALID_PROPOSED_VOLUME.value}: {proposed_volume_lots}")
        stop_dist = abs(entry_price_target - stop_loss_price)
        if stop_dist <= 0.0:
            rejections.append(f"{RiskRejectionCode.INVALID_STOP_DISTANCE.value}: distance={stop_dist}")

        # 4. Multipliers & Effective Risk Fraction
        m_dd, _ = cls.calculate_drawdown_multiplier(
            current_drawdown=float(snapshot.current_drawdown_fraction or 0.0),
            policy=policy,
        )
        vol_regime = str(account_risk_state.volatility_regime or "NORMAL")
        m_vol = cls.calculate_volatility_multiplier(vol_regime)
        cons_losses = int(account_risk_state.consecutive_losses or 0)
        prob_active = bool(account_risk_state.cooldown_probation_active or False)
        m_streak = cls.calculate_streak_multiplier(
            consecutive_losses=cons_losses,
            cooldown_probation_active=prob_active,
            policy=policy,
        )

        min_multiplier = min(m_dd, m_vol, m_streak)
        effective_risk_fraction = policy.max_per_trade_risk_fraction * min_multiplier

        # Additional probation cap: max 0.50% risk
        if account_risk_state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value:
            effective_risk_fraction = min(effective_risk_fraction, policy.max_per_trade_risk_fraction * 0.50)

        # 5. Proposed Trade Monetary Risk & Margin
        fx_rate = float(snapshot.fx_rate)
        proposed_units = proposed_volume_lots * float(spec.contract_size)
        signed_units = proposed_units if side.upper() == "BUY" else -proposed_units

        stop_risk_account = stop_dist * proposed_units * fx_rate
        required_margin_account = (
            proposed_units * entry_price_target * float(spec.margin_initial) * fx_rate
        )

        equity = max(1.0, float(snapshot.total_equity))
        risk_budget = equity * effective_risk_fraction

        # Gate A: Per-trade risk budget
        if stop_risk_account > risk_budget:
            rejections.append(
                f"{RiskRejectionCode.PER_TRADE_RISK_BUDGET_EXCEEDED.value}: "
                f"stop_risk={stop_risk_account:.2f} > budget={risk_budget:.2f} "
                f"(eff_frac={effective_risk_fraction:.4f})"
            )

        # Gate B: Portfolio Heat
        projected_heat = float(snapshot.committed_portfolio_heat) + stop_risk_account
        projected_heat_fraction = projected_heat / equity
        if projected_heat_fraction > policy.max_portfolio_heat_fraction:
            rejections.append(
                f"{RiskRejectionCode.PORTFOLIO_HEAT_EXCEEDED.value}: "
                f"proj_heat={projected_heat_fraction:.4f} > max={policy.max_portfolio_heat_fraction:.4f}"
            )

        # Gate C: Symbol Heat (for XAU/USD)
        if projected_heat_fraction > policy.max_symbol_heat_fraction:
            rejections.append(
                f"{RiskRejectionCode.SYMBOL_HEAT_EXCEEDED.value}: "
                f"proj_symbol_heat={projected_heat_fraction:.4f} > max={policy.max_symbol_heat_fraction:.4f}"
            )

        # Gate D: Margin Headroom
        if required_margin_account > float(snapshot.margin_headroom):
            rejections.append(
                f"{RiskRejectionCode.INSUFFICIENT_MARGIN_HEADROOM.value}: "
                f"req_margin={required_margin_account:.2f} > headroom={snapshot.margin_headroom:.2f}"
            )

        # Gate E: Gross Physical Exposure
        projected_gross = float(snapshot.gross_exposure_units) + proposed_units
        if projected_gross > policy.max_portfolio_gross_units:
            rejections.append(
                f"{RiskRejectionCode.GROSS_EXPOSURE_LIMIT_EXCEEDED.value}: "
                f"proj_gross={projected_gross:.2f} > max={policy.max_portfolio_gross_units:.2f}"
            )

        # Gate F: Net Directional Exposure
        projected_net = float(snapshot.net_exposure_units) + signed_units
        if abs(projected_net) > policy.max_portfolio_net_units:
            rejections.append(
                f"{RiskRejectionCode.NET_EXPOSURE_LIMIT_EXCEEDED.value}: "
                f"proj_net={projected_net:.2f} exceeds limit +/-{policy.max_portfolio_net_units:.2f}"
            )

        is_accepted = (len(rejections) == 0)

        return RiskGateEvaluationResult(
            is_accepted=is_accepted,
            rejection_reasons=rejections,
            effective_risk_fraction=round(effective_risk_fraction, 6),
            stop_risk_account=round(stop_risk_account, 4),
            required_margin_account=round(required_margin_account, 4),
            gross_units=round(proposed_units, 4),
            signed_net_units=round(signed_units, 4),
            drawdown_multiplier=round(m_dd, 4),
            volatility_multiplier=round(m_vol, 4),
            streak_multiplier=round(m_streak, 4),
        )
