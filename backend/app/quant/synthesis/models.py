"""
Phase 5 Milestone 6: Pre-Trade Decision Synthesizer Data Contracts & Schemas.

Defines the core data models, enums, configuration payloads, and audit structures
for synthesizing ML model predictions, market regimes, multi-timeframe confirmation,
dynamic barriers, position sizing, portfolio risk, and news blackout status.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple


class DecisionStatus(str, Enum):
    """Authoritative decision status produced by the synthesizer."""
    APPROVED = "APPROVED"
    WAIT = "WAIT"
    REJECTED = "REJECTED"


class TradeDirection(str, Enum):
    """Directional intention of candidate decision."""
    BUY = "BUY"
    SELL = "SELL"
    WAIT = "WAIT"


class RejectionReasonCode(str, Enum):
    """Standardized, typed rejection reason codes."""
    TIMESTAMP_NON_CAUSAL = "TIMESTAMP_NON_CAUSAL"
    CONFIGURATION_INVALID = "CONFIGURATION_INVALID"
    UNAPPROVED_SYNTHESIS_POLICY = "UNAPPROVED_SYNTHESIS_POLICY"
    PROBABILITY_INVALID_SUM = "PROBABILITY_INVALID_SUM"
    PROBABILITY_NON_FINITE = "PROBABILITY_NON_FINITE"
    PROBABILITY_OUT_OF_BOUNDS = "PROBABILITY_OUT_OF_BOUNDS"
    PREDICTION_MISSING = "PREDICTION_MISSING"
    PREDICTION_STALE = "PREDICTION_STALE"
    PREDICTION_PROVENANCE_MISMATCH = "PREDICTION_PROVENANCE_MISMATCH"
    CALIBRATION_PROVENANCE_MISMATCH = "CALIBRATION_PROVENANCE_MISMATCH"
    LABEL_SEMANTICS_UNMAPPED = "LABEL_SEMANTICS_UNMAPPED"
    REGIME_INCOMPATIBLE = "REGIME_INCOMPATIBLE"
    REGIME_UNKNOWN = "REGIME_UNKNOWN"
    MARKET_QUALITY_INSUFFICIENT = "MARKET_QUALITY_INSUFFICIENT"
    MTF_CONFLICT = "MTF_CONFLICT"
    MTF_TIMEFRAME_MISSING = "MTF_TIMEFRAME_MISSING"
    MTF_TIMEFRAME_STALE = "MTF_TIMEFRAME_STALE"
    NEWS_BLACKOUT_ACTIVE = "NEWS_BLACKOUT_ACTIVE"
    NEWS_IMMINENT_FREEZE = "NEWS_IMMINENT_FREEZE"
    NEWS_CALENDAR_UNAVAILABLE = "NEWS_CALENDAR_UNAVAILABLE"
    SPREAD_SURGE_ACTIVE = "SPREAD_SURGE_ACTIVE"
    BARRIER_INVALID = "BARRIER_INVALID"
    BARRIER_INVERTED = "BARRIER_INVERTED"
    BARRIER_STALE = "BARRIER_STALE"
    BARRIER_FINGERPRINT_MISMATCH = "BARRIER_FINGERPRINT_MISMATCH"
    EV_ESTIMATION_UNAVAILABLE = "EV_ESTIMATION_UNAVAILABLE"
    EV_BELOW_THRESHOLD = "EV_BELOW_THRESHOLD"
    PROBABILITY_BELOW_THRESHOLD = "PROBABILITY_BELOW_THRESHOLD"
    PROBABILITY_MARGIN_INSUFFICIENT = "PROBABILITY_MARGIN_INSUFFICIENT"
    POSITION_SIZING_REJECTED = "POSITION_SIZING_REJECTED"
    POSITION_VOLUME_ZERO = "POSITION_VOLUME_ZERO"
    SPECIFICATION_FINGERPRINT_MISMATCH = "SPECIFICATION_FINGERPRINT_MISMATCH"
    RISK_GATE_REJECTED = "RISK_GATE_REJECTED"
    PLATFORM_HALTED = "PLATFORM_HALTED"
    RESERVATION_FAILED = "RESERVATION_FAILED"


@dataclass(frozen=True)
class ModelPredictionPayload:
    """
    Validated calibrated model prediction output.
    Must contain valid P_BUY, P_SELL, and P_WAIT probabilities summing to 1.
    All timestamps must be timezone-aware UTC.
    """
    p_buy: float
    p_sell: float
    p_wait: float
    prediction_timestamp: datetime
    model_version: str
    calibration_version: str
    feature_version: str
    row_id: Optional[int] = None
    symbol: str = "XAUUSD"

    @property
    def predicted_action(self) -> TradeDirection:
        """Determines plurality action based on raw maximum probability."""
        if self.p_buy > self.p_sell and self.p_buy > self.p_wait:
            return TradeDirection.BUY
        elif self.p_sell > self.p_buy and self.p_sell > self.p_wait:
            return TradeDirection.SELL
        else:
            return TradeDirection.WAIT


@dataclass(frozen=True)
class PayoffDistribution:
    """
    Direction-specific conditional outcome distribution: P(j | d).
    Represents probabilities over mutually exclusive barrier outcomes:
    TAKE_PROFIT, STOP_LOSS, VERTICAL_EXPIRY.
    """
    p_take_profit: float
    p_stop_loss: float
    p_vertical_expiry: float
    is_justified: bool
    evidence_source: str
    expected_expiry_drift_usd_per_oz: float = 0.0


@dataclass(frozen=True)
class ExpectedValueResult:
    """
    Dimensionally consistent net expected value calculation results.
    """
    direction: str
    is_justified: bool
    ev_net_usd_per_oz: float
    ev_net_account: float
    gross_tp_reward_usd_per_oz: float
    gross_sl_loss_usd_per_oz: float
    unembedded_costs_usd_per_oz: float
    total_friction_account: float
    p_take_profit: float
    p_stop_loss: float
    p_vertical_expiry: float
    rejection_reason: Optional[str] = None


@dataclass(frozen=True)
class SynthesisPolicyConfig:
    """
    Authoritative quantitative synthesis policy and thresholds.
    Numerical hurdles are treated as research hypotheses until is_production_approved is True.
    """
    version: str = "v1.0.0"
    is_production_approved: bool = True
    min_net_ev_usd_per_oz: float = 0.0
    min_directional_probability: float = 0.45
    min_probability_margin: float = 0.05
    max_prediction_staleness_seconds: float = 600.0   # 10 minutes
    max_barrier_staleness_seconds: float = 300.0      # 5 minutes
    probability_sum_tolerance: float = 1e-4
    commission_usd_per_ounce: float = 0.04            # $4.00 per standard 100oz lot
    unembedded_slippage_usd_per_ounce: float = 0.0
    permitted_volatility_regimes: Tuple[str, ...] = ("LOW", "NORMAL", "EXPANDING")
    require_justified_payoff: bool = True

    @property
    def config_fingerprint(self) -> str:
        """Deterministic SHA-256 fingerprint of synthesis policy configuration."""
        d = {
            "version": self.version,
            "is_production_approved": self.is_production_approved,
            "min_net_ev_usd_per_oz": float(self.min_net_ev_usd_per_oz),
            "min_directional_probability": float(self.min_directional_probability),
            "min_probability_margin": float(self.min_probability_margin),
            "max_prediction_staleness_seconds": float(self.max_prediction_staleness_seconds),
            "max_barrier_staleness_seconds": float(self.max_barrier_staleness_seconds),
            "probability_sum_tolerance": float(self.probability_sum_tolerance),
            "commission_usd_per_ounce": float(self.commission_usd_per_ounce),
            "unembedded_slippage_usd_per_ounce": float(self.unembedded_slippage_usd_per_ounce),
            "permitted_volatility_regimes": sorted(list(self.permitted_volatility_regimes)),
            "require_justified_payoff": self.require_justified_payoff,
        }
        raw_json = json.dumps(d, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw_json.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class TradeDecisionCandidate:
    """
    Complete, immutable trade decision candidate output contract.
    Contains exhaustive audit provenance and reproducible decision fingerprint.
    Does NOT contain an executable broker order.
    """
    decision_id: str
    symbol: str
    decision_timestamp: datetime
    decision_status: DecisionStatus
    direction: Optional[TradeDirection]
    rejection_reasons: List[str]
    model_probabilities: Dict[str, float]
    model_provenance: Dict[str, Any]
    regime_info: Dict[str, Any]
    mtf_confirmation: Dict[str, Any]
    news_restriction_status: Dict[str, Any]
    spread_surge_status: Dict[str, Any]
    barrier_details: Dict[str, Any]
    ev_calculation: Dict[str, Any]
    position_sizing: Dict[str, Any]
    risk_engine_result: Dict[str, Any]
    instrument_fingerprint: str
    configuration_fingerprint: str
    decision_fingerprint: str
    reservation_reference: Optional[str] = None
    order_reference: Optional[str] = None

    @property
    def is_approved(self) -> bool:
        return self.decision_status == DecisionStatus.APPROVED
