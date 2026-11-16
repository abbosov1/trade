"""
Phase 8: Versioned Local Paper Execution Policy & Research Assumptions.
Governs simulated latency, adverse slippage, partial fills, liquidity assumptions,
and conservative pricing fallbacks for local paper execution.
Strictly distinct from authoritative Phase 5 risk policy and prohibited from live production approval.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict
from pydantic import BaseModel, Field, field_validator


class PaperExecutionPolicy(BaseModel):
    """
    Local simulation parameter specification.
    All uncalibrated parameters are explicitly labelled UNVALIDATED_RESEARCH_ASSUMPTION.
    """
    version: str = Field(
        default="v1.0.0-paper",
        description="Monotonic execution policy version identifier"
    )
    status: str = Field(
        default="UNVALIDATED_RESEARCH_ASSUMPTION",
        description="Audit status designating research simulation boundaries"
    )
    is_production_approved: bool = Field(
        default=False,
        description="Safety lock: simulated execution policies must NEVER be marked production-approved"
    )

    # Latency model configuration (suggested research range: 50-250 ms)
    min_latency_ms: int = Field(default=50, ge=0, le=5000, description="Minimum causal latency in milliseconds")
    max_latency_ms: int = Field(default=250, ge=0, le=10000, description="Maximum causal latency in milliseconds")
    default_latency_ms: int = Field(default=100, ge=0, le=5000, description="Default latency for deterministic replay")
    deterministic_seed: int = Field(default=42, description="Deterministic seed for PRNG latency replay")

    # Direction-specific adverse slippage configuration
    fixed_slippage_points: float = Field(default=0.05, ge=0.0, description="Baseline fixed adverse slippage in quote points ($0.05/oz)")
    baseline_spread_points: float = Field(default=0.25, ge=0.01, description="Baseline reference spread for Gold ($0.25/oz)")
    spread_expansion_ratio: float = Field(default=1.0, ge=0.0, description="Sensitivity multiplier to observed spread expansion")
    max_excess_spread_ratio: float = Field(default=2.0, ge=0.0, description="Maximum excess spread ratio R_max for exponential clamping")
    volatility_multiplier: float = Field(default=0.05, ge=0.0, description="Volatility coefficient kappa (UNVALIDATED_RESEARCH_ASSUMPTION)")
    volume_impact_factor: float = Field(default=0.0001, ge=0.0, description="Adverse slippage impact per lot of requested volume")
    volume_exponent: float = Field(default=1.0, ge=0.0, description="Volume impact exponent gamma")
    max_slippage_points: float = Field(default=5.0, ge=0.1, description="Hard maximum cap on simulated adverse slippage in quote points")
    gap_slippage_multiplier: float = Field(default=1.5, ge=1.0, description="Adverse multiplier applied during market gap openings")

    # Liquidity and partial fill configuration (labelled research assumptions)
    partial_fill_supported: bool = Field(default=True, description="Whether multi-tranche execution is enabled")
    min_tranche_volume: float = Field(default=0.01, ge=0.001, description="Minimum volume per partial fill tranche")
    synthetic_liquidity_cap_lots: float = Field(
        default=5.0,
        ge=0.01,
        description="Assumed executable depth per quote tranche (UNVALIDATED_RESEARCH_ASSUMPTION)"
    )

    # Quote timing, freshness and fallback parameters
    max_quote_staleness_seconds: float = Field(default=5.0, ge=0.5, description="Maximum allowed age of executable quote before fail-closed")
    conservative_fallback_spread_points: float = Field(
        default=0.40,
        ge=0.01,
        description="Conservative spread assumption ($0.40/oz) when spread observation is unavailable"
    )
    conservative_fallback_volatility: float = Field(
        default=2.50,
        ge=0.01,
        description="Conservative volatility assumption when ATR/volatility observation is unavailable"
    )

    # Fee assumptions
    commission_per_lot: float = Field(default=5.0, ge=0.0, description="Simulated round-turn broker commission per standard lot in USD")

    @field_validator("is_production_approved")
    @classmethod
    def reject_production_approval(cls, v: bool) -> bool:
        if v:
            raise ValueError(
                "CRITICAL GOVERNANCE VIOLATION: PaperExecutionPolicy cannot be marked production-approved! "
                "Simulated parameters are uncalibrated research assumptions."
            )
        return False

    @field_validator("max_latency_ms")
    @classmethod
    def validate_latency_bounds(cls, v: int, info) -> int:
        min_lat = info.data.get("min_latency_ms", 0)
        if v < min_lat:
            raise ValueError(f"max_latency_ms ({v}) cannot be less than min_latency_ms ({min_lat})")
        return v

    def compute_fingerprint(self) -> str:
        """
        Computes canonical SHA-256 fingerprint encompassing all simulation parameters.
        Guarantees zero silent simulation parameter drift.
        """
        payload = {
            "version": self.version,
            "status": self.status,
            "min_latency_ms": self.min_latency_ms,
            "max_latency_ms": self.max_latency_ms,
            "default_latency_ms": self.default_latency_ms,
            "deterministic_seed": self.deterministic_seed,
            "fixed_slippage_points": self.fixed_slippage_points,
            "baseline_spread_points": self.baseline_spread_points,
            "spread_expansion_ratio": self.spread_expansion_ratio,
            "max_excess_spread_ratio": self.max_excess_spread_ratio,
            "volatility_multiplier": self.volatility_multiplier,
            "volume_impact_factor": self.volume_impact_factor,
            "volume_exponent": self.volume_exponent,
            "max_slippage_points": self.max_slippage_points,
            "gap_slippage_multiplier": self.gap_slippage_multiplier,
            "partial_fill_supported": self.partial_fill_supported,
            "min_tranche_volume": self.min_tranche_volume,
            "synthetic_liquidity_cap_lots": self.synthetic_liquidity_cap_lots,
            "max_quote_staleness_seconds": self.max_quote_staleness_seconds,
            "conservative_fallback_spread_points": self.conservative_fallback_spread_points,
            "conservative_fallback_volatility": self.conservative_fallback_volatility,
            "commission_per_lot": self.commission_per_lot,
        }
        canonical_str = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()
