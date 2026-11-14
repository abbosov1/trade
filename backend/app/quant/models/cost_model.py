from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class ExecutionCostModel:
    """
    Versioned execution cost model for XAU/USD Gold and other instruments.
    
    IMPORTANT SPREAD ACCOUNTING PRINCIPLE:
    When entry and exit prices use actual executable Ask and Bid quotes,
    the bid-ask spread is already embedded directly in the price difference.
    DO NOT double-count spread.
    
    This model explicitly calculates and isolates:
    - Commission in USD per ounce (or per standard lot)
    - Slippage buffer in USD per ounce
    - Classification of cost origins (OBSERVED, BROKER_SPECIFIED, ESTIMATED)
    """
    name: str = "conservative_spot_gold_v1"
    version: str = "1.0.0"
    
    # Costs per troy ounce in USD
    commission_per_ounce_usd: float = 0.05       # $5.00 per 100 oz standard lot = $0.05/oz
    slippage_per_ounce_usd: float = 0.10         # Conservative 10 cents/oz slippage buffer
    
    # Metadata on cost origins
    spread_source: Literal["OBSERVED_QUOTE", "M1_BAR_CLOSE_PROXY", "ESTIMATED"] = "M1_BAR_CLOSE_PROXY"
    commission_source: Literal["BROKER_SPECIFIED", "ESTIMATED"] = "BROKER_SPECIFIED"
    slippage_source: Literal["OBSERVED", "ESTIMATED"] = "ESTIMATED"

    @property
    def total_friction_per_ounce_usd(self) -> float:
        """Total additional friction (commission + slippage) beyond executable bid/ask spread."""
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
        Net PnL = Gross PnL - (commission + slippage) * ounces
        """
        if side.upper() == "BUY":
            gross_pnl = (exit_price - entry_price) * quantity_ounces
        else:
            gross_pnl = (entry_price - exit_price) * quantity_ounces
            
        friction = self.total_friction_per_ounce_usd * quantity_ounces
        return round(gross_pnl - friction, 2)


# Predefined versioned cost scenarios
COST_SCENARIOS = {
    "zero_cost_ideal": ExecutionCostModel(
        name="zero_cost_ideal",
        version="1.0.0",
        commission_per_ounce_usd=0.0,
        slippage_per_ounce_usd=0.0,
        slippage_source="ESTIMATED"
    ),
    "baseline_ecn": ExecutionCostModel(
        name="baseline_ecn",
        version="1.0.0",
        commission_per_ounce_usd=0.035, # $3.50/lot institutional rate
        slippage_per_ounce_usd=0.05,
        slippage_source="ESTIMATED"
    ),
    "conservative_spot_gold": ExecutionCostModel(
        name="conservative_spot_gold",
        version="1.0.0",
        commission_per_ounce_usd=0.05,  # $5.00/lot standard rate
        slippage_per_ounce_usd=0.10,    # 10 cents/oz slippage
        slippage_source="ESTIMATED"
    ),
    "stress_test_extreme": ExecutionCostModel(
        name="stress_test_extreme",
        version="1.0.0",
        commission_per_ounce_usd=0.07,  # $7.00/lot high retail commission
        slippage_per_ounce_usd=0.25,    # 25 cents/oz slippage spike
        slippage_source="ESTIMATED"
    )
}
