"""
Phase 8: Deterministic Direction-Specific Adverse Slippage Modeling.
Calculates strictly adverse execution slippage under varying market spread, volatility, and order volume.
Guarantees:
1. Directional correctness: Slippage is strictly adverse (BUY entry increases fill price, SELL entry decreases fill price;
   BUY exit decreases realized price, SELL exit increases realized price).
2. Monotonicity: Worse market conditions (wider spread, higher volatility, larger volume) NEVER improve simulated fill prices.
3. Fallback transparency: Unavailable spread or volatility observations trigger explicitly recorded conservative assumptions.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple
from backend.app.execution.policy import PaperExecutionPolicy


class SlippageModel:
    """
    Deterministic adverse slippage calculator for XAU/USD gold trading.
    All calculations operate in quote points (e.g., $1.00 = 1.00 USD/oz).
    """

    @classmethod
    def calculate_adverse_slippage_points(
        cls,
        volume_lots: float,
        spread_points: Optional[float],
        volatility_atr: Optional[float],
        policy: PaperExecutionPolicy,
        is_gap: bool = False,
    ) -> Tuple[float, Dict[str, Any]]:
        """
        Computes the absolute adverse slippage magnitude in quote points.
        Returns (slippage_points, provenance_dict).
        """
        provenance: Dict[str, Any] = {
            "policy_version": policy.version,
            "status": policy.status,
            "is_gap": is_gap,
            "used_spread_fallback": False,
            "used_volatility_fallback": False,
        }

        # 1. Spread observation & non-negative ratio clamping
        if spread_points is None or spread_points < 0.0001:
            eff_spread = policy.conservative_fallback_spread_points
            provenance["used_spread_fallback"] = True
            provenance["fallback_reason"] = "Spread observation missing or invalid"
        else:
            eff_spread = max(0.0, float(spread_points))

        # 2. Volatility observation & validation
        if volatility_atr is None or volatility_atr < 0.0001:
            eff_vol = policy.conservative_fallback_volatility
            provenance["used_volatility_fallback"] = True
            provenance["fallback_vol_reason"] = "Volatility observation missing or invalid"
        else:
            eff_vol = max(0.0, float(volatility_atr))

        eff_lots = max(0.0, float(volume_lots))
        provenance["effective_spread"] = round(eff_spread, 4)
        provenance["effective_volatility"] = round(eff_vol, 4)
        provenance["effective_lots"] = round(eff_lots, 4)

        # 3. Spread expansion calculation with strict non-negative clamping:
        #    Ratio = (eff_spread / baseline_spread) * spread_expansion_ratio
        #    E(Ratio) = max(0.0, min(Ratio - 1.0, R_max))
        #    spread_component = 0.5 * eff_spread * (exp(E(Ratio)) - 1.0)
        baseline = max(0.001, policy.baseline_spread_points)
        raw_ratio = (eff_spread / baseline) * policy.spread_expansion_ratio
        clamped_excess_ratio = max(0.0, min(raw_ratio - 1.0, policy.max_excess_spread_ratio))
        import math
        spread_component = 0.5 * eff_spread * (math.exp(clamped_excess_ratio) - 1.0)

        # 4. Volatility component: kappa * sigma_ATR
        vol_component = policy.volatility_multiplier * eff_vol

        # 5. Volume impact component: lambda * Lots^gamma
        vol_impact_component = policy.volume_impact_factor * (eff_lots ** policy.volume_exponent)

        # 6. Fixed component
        fixed_component = max(0.0, policy.fixed_slippage_points)

        adverse_slip = fixed_component + spread_component + vol_component + vol_impact_component

        if is_gap:
            adverse_slip *= policy.gap_slippage_multiplier

        # 7. Clamp between 0.0 and max_slippage_points (strictly adverse, non-negative)
        clamped_slip = min(max(0.0, adverse_slip), policy.max_slippage_points)
        final_slip = round(clamped_slip, 4)

        provenance["fixed_component"] = round(fixed_component, 4)
        provenance["spread_component"] = round(spread_component, 4)
        provenance["excess_ratio_clamped"] = round(clamped_excess_ratio, 4)
        provenance["volatility_component"] = round(vol_component, 4)
        provenance["volume_component"] = round(vol_impact_component, 4)
        provenance["adverse_slippage_points"] = final_slip

        return final_slip, provenance

    @classmethod
    def apply_directional_slippage(
        cls,
        base_price: float,
        slippage_points: float,
        side: str,
        is_entry: bool = True
    ) -> float:
        """
        Applies adverse slippage to the reference executable quote.
        - BUY Entry: executes above Ask (base_price + slippage)
        - SELL Entry: executes below Bid (base_price - slippage)
        - BUY Exit: liquidates below Bid (base_price - slippage)
        - SELL Exit: liquidates above Ask (base_price + slippage)
        """
        s = side.upper()
        if is_entry:
            if s == "BUY":
                return round(base_price + slippage_points, 5)
            elif s == "SELL":
                return round(base_price - slippage_points, 5)
            else:
                raise ValueError(f"Unknown side '{side}' for entry slippage.")
        else:
            # Position exit (liquidation)
            if s == "BUY":
                # Closing long: liquidating at Bid minus slippage
                return round(base_price - slippage_points, 5)
            elif s == "SELL":
                # Closing short: liquidating at Ask plus slippage
                return round(base_price + slippage_points, 5)
            else:
                raise ValueError(f"Unknown side '{side}' for exit slippage.")
