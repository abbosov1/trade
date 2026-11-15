from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class ExecutionCostModel:
    """
    Versioned execution cost model for XAU/USD Gold and other instruments.
    
    IMPORTANT SPREAD ACCOUNTING PRINCIPLE:
    When entry and exit prices use actual executable Ask and Bid quotes:
    - Long entry: executable Ask price
    - Long exit: executable Bid price
    - Short entry: executable Bid price
    - Short exit: executable Ask price
    The bid-ask spread is already embedded directly in the price difference:
    Gross PnL (Long)  = (Bid_exit - Ask_entry) * quantity
    Gross PnL (Short) = (Bid_entry - Ask_exit) * quantity
    DO NOT subtract the spread a second time.
    
    COMMISSION AND SLIPPAGE CONVENTIONS:
    All cost figures below represent ROUND-TURN (round-trip) costs per troy ounce:
    - commission_per_ounce_usd: round-turn commission ($5.00/100 oz lot = $0.05/oz round-turn = $0.025/oz per side)
    - slippage_per_ounce_usd: round-turn slippage buffer ($0.10/oz round-turn = $0.05/oz per side)
    
    RESEARCH ASSUMPTION DISCLAIMER:
    These cost figures are quantitative research modeling assumptions designed for historical simulation
    and sensitivity auditing. They do NOT represent verified, live, or broker-guaranteed execution terms on MT5.
    """
    name: str = "conservative_spot_gold_v1"
    version: str = "1.1.0"
    
    # Round-turn costs per troy ounce in USD
    commission_per_ounce_usd: float = 0.05       # $5.00 per 100 oz standard lot = $0.05/oz round-turn
    slippage_per_ounce_usd: float = 0.10         # Conservative 10 cents/oz slippage buffer round-turn
    
    # Metadata on cost origins
    spread_source: Literal["OBSERVED_QUOTE", "M1_BAR_CLOSE_PROXY", "ESTIMATED"] = "M1_BAR_CLOSE_PROXY"
    commission_source: Literal["BROKER_SPECIFIED", "ESTIMATED"] = "BROKER_SPECIFIED"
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
        
        If spread_already_in_prices is True (e.g., Long entered at Ask, exited at Bid):
        Gross PnL = (Bid_exit - Ask_entry) * ounces
        Net PnL = Gross PnL - (commission_round_turn + slippage_round_turn) * ounces
        """
        if side.upper() == "BUY":
            gross_pnl = (exit_price - entry_price) * quantity_ounces
        else:
            gross_pnl = (entry_price - exit_price) * quantity_ounces
            
        friction = self.total_friction_per_ounce_usd * quantity_ounces
        return round(gross_pnl - friction, 2)


# Predefined versioned cost scenarios
# Note: In ALL scenarios, entry and exit prices use actual historical M1 Ask and Bid quotes.
# Therefore, historical bid-ask spread is ALWAYS embedded in price differences.
# "zero_cost_spread_only" means ZERO additional commission and ZERO additional slippage ($0.00 overhead beyond spread).
COST_SCENARIOS = {
    "zero_cost_spread_only": ExecutionCostModel(
        name="zero_cost_spread_only",
        version="1.1.0",
        commission_per_ounce_usd=0.0,
        slippage_per_ounce_usd=0.0,
        slippage_source="ESTIMATED"
    ),
    # Alias for backward compatibility
    "zero_cost_ideal": ExecutionCostModel(
        name="zero_cost_spread_only",
        version="1.1.0",
        commission_per_ounce_usd=0.0,
        slippage_per_ounce_usd=0.0,
        slippage_source="ESTIMATED"
    ),
    "baseline_ecn": ExecutionCostModel(
        name="baseline_ecn",
        version="1.1.0",
        commission_per_ounce_usd=0.035, # $3.50/lot institutional round-turn ($0.0175/side)
        slippage_per_ounce_usd=0.05,    # $0.05/oz round-turn slippage ($0.025/side)
        slippage_source="ESTIMATED"
    ),
    "conservative_spot_gold": ExecutionCostModel(
        name="conservative_spot_gold",
        version="1.1.0",
        commission_per_ounce_usd=0.05,  # $5.00/lot standard round-turn ($0.025/side)
        slippage_per_ounce_usd=0.10,    # $0.10/oz round-turn slippage ($0.05/side)
        slippage_source="ESTIMATED"
    ),
    "stress_test_extreme": ExecutionCostModel(
        name="stress_test_extreme",
        version="1.1.0",
        commission_per_ounce_usd=0.07,  # $7.00/lot elevated retail round-turn ($0.035/side)
        slippage_per_ounce_usd=0.25,    # $0.25/oz round-turn slippage buffer ($0.125/side)
        slippage_source="ESTIMATED"
    )
}
