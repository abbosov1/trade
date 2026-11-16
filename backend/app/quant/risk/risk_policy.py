"""
Phase 5 Milestone 4: Risk Parameter Governance & Policy Configuration.
Enforces strict separation between Confirmed Requirements, Unapproved Research
Hypotheses, and Broker-Specific Values.
Fails closed on unapproved or missing configurations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class ParameterGovernanceClass(str, Enum):
    """Parameter governance taxonomy."""
    CONFIRMED_REQUIREMENT = "CONFIRMED_REQUIREMENT"
    UNAPPROVED_RESEARCH_HYPOTHESIS = "UNAPPROVED_RESEARCH_HYPOTHESIS"
    BROKER_SPECIFIC_VALUE = "BROKER_SPECIFIC_VALUE"


class RiskPolicyConfigError(Exception):
    """Raised when risk policy configuration fails validation or uses unapproved hypotheses."""
    pass


@dataclass(frozen=True)
class RiskPolicyConfig:
    """
    Authoritative risk policy configuration.
    All defaults adhere strictly to Confirmed Architectural Requirements.
    """
    # 1. Confirmed Architectural Requirements
    max_per_trade_risk_fraction: float = 0.0100      # 1.0% per-trade risk ceiling
    max_portfolio_heat_fraction: float = 0.0400      # 4.0% total portfolio heat ceiling
    max_symbol_heat_fraction: float = 0.0300         # 3.0% XAU/USD concentration heat ceiling
    max_portfolio_gross_units: float = 500.0000      # 500.0 oz gross underlying exposure ceiling
    max_portfolio_net_units: float = 300.0000        # 300.0 oz net directional exposure ceiling
    max_concurrent_positions: int = 2                # Maximum 2 concurrent positions (Hedging)
    max_margin_allocation_fraction: float = 0.5000   # 50.0% max equity allocation to margin

    # Drawdown Tiers
    drawdown_tier_1_threshold: float = 0.0400        # 4.0% drawdown -> 0.50x risk multiplier
    drawdown_tier_2_threshold: float = 0.0600        # 6.0% drawdown -> 0.25x risk multiplier
    drawdown_tier_3_halt_threshold: float = 0.0800   # 8.0% drawdown -> Latched Halt (0.00x)

    # Loss Streak & Cooldown
    consecutive_loss_limit: int = 3                  # 3 consecutive losses -> Cooldown
    cooldown_duration_seconds: float = 21600.0       # 6 hours cooldown
    probationary_risk_multiplier: float = 0.5000     # 0.50x risk budget during probation
    probation_required_clean_bars: int = 3           # 3 clean closed M15 bars
    probation_required_winning_trades: int = 2       # 2 consecutive winning trades

    # Valuation & Feed Staleness
    max_quote_staleness_seconds: float = 5.0         # 5.0 seconds maximum quote age
    max_fx_staleness_seconds: float = 60.0           # 60.0 seconds maximum FX age

    # High-Impact Economic News Blackout Enforcement (Milestone 5)
    enable_news_blackout: bool = True                # Enable news blackout gating
    news_pre_event_minutes_high: int = 15            # 15 minutes pre-event restriction for High-Impact USD
    news_post_event_minutes_high: int = 15           # 15 minutes post-event cool-off for High-Impact USD
    news_post_event_minutes_fomc: int = 30           # 30 minutes post-event cool-off for FOMC rate decisions
    news_imminent_freeze_minutes: int = 5            # 5 minutes imminent release freeze
    news_max_calendar_staleness_seconds: float = 3600.0  # 1 hour maximum calendar staleness

    # Spread-Surge Protection (Milestone 5)
    enable_spread_surge_protection: bool = True      # Enable executable spread expansion detection
    spread_surge_multiplier: float = 2.0             # 2.0x expansion over causal rolling baseline
    spread_surge_lookback_samples: int = 60          # 60 observations baseline lookback
    spread_surge_min_samples: int = 20               # 20 observations minimum required
    spread_surge_floor_usd: float = 0.20             # 0.20 USD/oz absolute baseline floor
    spread_surge_consecutive_triggers: int = 2       # 2 consecutive elevated spreads to activate
    spread_surge_consecutive_recoveries: int = 3     # 3 consecutive normal spreads to recover

    # 2. Unapproved Research Hypotheses (Must be explicitly approved; fail closed if active in prod)
    enable_adaptive_intraday_volatility: bool = False
    enable_cross_pair_correlation_offset: bool = False
    enable_dynamic_spread_prediction: bool = False

    # Policy Identification & Governance
    policy_name: str = "CONFIRMED_INSTITUTIONAL_XAUUSD_V1"
    policy_version: str = "v1.0"
    is_production_approved: bool = True

    @property
    def max_consecutive_losses(self) -> int:
        return self.consecutive_loss_limit

    @property
    def max_margin_utilization_fraction(self) -> float:
        return self.max_margin_allocation_fraction

    @property
    def daily_drawdown_limit_fraction(self) -> float:
        return self.drawdown_tier_1_threshold

    @property
    def loss_streak_cooldown_hours(self) -> float:
        return self.cooldown_duration_seconds / 3600.0

    @property
    def policy_fingerprint(self) -> str:
        """Deterministic SHA-256 fingerprint of the policy configuration."""
        import hashlib, json
        data = {
            "policy_name": self.policy_name,
            "policy_version": self.policy_version,
            "max_per_trade_risk_fraction": self.max_per_trade_risk_fraction,
            "max_portfolio_heat_fraction": self.max_portfolio_heat_fraction,
            "max_symbol_heat_fraction": self.max_symbol_heat_fraction,
            "max_margin_allocation_fraction": self.max_margin_allocation_fraction,
            "consecutive_loss_limit": self.consecutive_loss_limit,
            "cooldown_duration_seconds": self.cooldown_duration_seconds,
            "max_quote_staleness_seconds": self.max_quote_staleness_seconds,
            "max_fx_staleness_seconds": self.max_fx_staleness_seconds,
            "is_production_approved": self.is_production_approved,
        }
        payload = json.dumps(data, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def validate(self) -> None:
        """Validates policy bounds and rejects unapproved research hypotheses."""
        if not self.is_production_approved:
            raise RiskPolicyConfigError(
                f"Risk policy '{self.policy_name}' is not marked as production-approved."
            )

        # Fail closed if unapproved research hypotheses are activated
        if self.enable_adaptive_intraday_volatility:
            raise RiskPolicyConfigError(
                "Unapproved research hypothesis active: 'enable_adaptive_intraday_volatility'. "
                "Must remain disabled in Phase 5 Milestone 4."
            )
        if self.enable_cross_pair_correlation_offset:
            raise RiskPolicyConfigError(
                "Unapproved research hypothesis active: 'enable_cross_pair_correlation_offset'. "
                "Cross-pair risk offsetting is prohibited."
            )
        if self.enable_dynamic_spread_prediction:
            raise RiskPolicyConfigError(
                "Unapproved research hypothesis active: 'enable_dynamic_spread_prediction'. "
                "Spread must be observed directly from executable quotes."
            )

        # Range checks
        if not (0.001 <= self.max_per_trade_risk_fraction <= 0.05):
            raise RiskPolicyConfigError(
                f"Invalid max_per_trade_risk_fraction: {self.max_per_trade_risk_fraction}"
            )
        if not (self.max_per_trade_risk_fraction <= self.max_symbol_heat_fraction <= self.max_portfolio_heat_fraction):
            raise RiskPolicyConfigError("Heat ceilings must satisfy: per_trade <= symbol_heat <= portfolio_heat")
        if not (0.0 < self.drawdown_tier_1_threshold < self.drawdown_tier_2_threshold < self.drawdown_tier_3_halt_threshold <= 0.20):
            raise RiskPolicyConfigError("Drawdown thresholds must be strictly ascending: Tier1 < Tier2 < Tier3")
        if self.max_concurrent_positions < 1:
            raise RiskPolicyConfigError("max_concurrent_positions must be at least 1")
