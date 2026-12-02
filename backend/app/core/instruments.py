from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class InstrumentSpecification:
    """
    Comprehensive financial instrument specification model.
    Guarantees asset-specific risk, precision, and margin calculations.
    """
    symbol: str
    name: str
    product_type: str  # 'SPOT_METAL', 'FOREX', 'COMMODITY_CFD', 'CRYPTO'
    base_asset: str    # e.g., 'XAU', 'EUR', 'BTC'
    quote_currency: str  # e.g., 'USD'
    
    # Pricing & Precision
    price_precision: int       # Decimals in price quote (e.g., 2 or 3 for Gold, 5 for EURUSD)
    tick_size: float           # Minimum price movement (e.g., 0.01 for Gold)
    pip_size: float            # Standard pip movement (e.g., 0.10 for Gold, 0.0001 for EURUSD)
    
    # Contract & Lot Sizing
    contract_size: float       # Quantity of base asset per standard lot (e.g., 100 troy oz for Gold)
    contract_unit: str         # 'troy_ounce', 'currency_units', 'coins'
    min_volume: float          # Minimum order volume in lots (e.g., 0.01 lot = 1 troy oz)
    max_volume: float          # Maximum order volume in lots
    volume_step: float         # Lot increment step (e.g., 0.01)
    
    # Margin & Leverage
    margin_ratio: float        # Required margin fraction (0.05 = 5% margin / 1:20 leverage for spot metals)
    
    # Transaction Friction Defaults
    commission_per_lot_usd: float  # Round-turn commission per 1.0 standard lot
    typical_spread_usd: float      # Normal expected spread in quote currency
    min_stop_distance_usd: float   # Minimum required distance from entry to stop loss
    
    # Trading Schedule
    daily_break_utc: Optional[Tuple[int, int]] = (22, 23)  # Daily maintenance closure (22:00-23:00 UTC)

    @property
    def tick_value_usd(self) -> float:
        """Monetary value of a 1-tick price movement per 1.0 standard lot in quote currency."""
        return round(self.tick_size * self.contract_size, 6)

    @property
    def fingerprint(self) -> str:
        """Deterministic canonical fingerprint of instrument specification."""
        import hashlib
        raw = f"{self.symbol}:{self.contract_size}:{self.tick_size}:{self.pip_size}:{self.min_volume}:{self.max_volume}:{self.volume_step}:{self.margin_ratio}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# Canonical Institutional Registry
INSTRUMENT_REGISTRY: Dict[str, InstrumentSpecification] = {
    "XAUUSD": InstrumentSpecification(
        symbol="XAUUSD",
        name="Gold vs US Dollar (Spot Metal)",
        product_type="SPOT_METAL",
        base_asset="XAU",
        quote_currency="USD",
        price_precision=2,
        tick_size=0.01,
        pip_size=0.10,                     # 1 pip = 10 cents ($0.10/oz)
        contract_size=100.0,                # 1 standard lot = 100 troy ounces
        contract_unit="troy_ounce",
        min_volume=0.01,                    # 0.01 lot = 1 troy ounce
        max_volume=50.0,
        volume_step=0.01,
        margin_ratio=0.05,                  # 1:20 leverage standard
        commission_per_lot_usd=5.00,        # $5.00 per standard lot
        typical_spread_usd=0.25,            # $0.25 typical spread (2.5 pips)
        min_stop_distance_usd=1.50,         # Minimum $1.50 stop distance (15 pips) to clear market noise
        daily_break_utc=(22, 23)
    ),
    "EURUSD": InstrumentSpecification(
        symbol="EURUSD",
        name="Euro vs US Dollar (Forex)",
        product_type="FOREX",
        base_asset="EUR",
        quote_currency="USD",
        price_precision=5,
        tick_size=0.00001,
        pip_size=0.00010,
        contract_size=100000.0,
        contract_unit="currency_units",
        min_volume=0.01,
        max_volume=100.0,
        volume_step=0.01,
        margin_ratio=0.0333,                # 1:30 leverage standard
        commission_per_lot_usd=5.00,
        typical_spread_usd=0.00010,         # 1.0 pip
        min_stop_distance_usd=0.00030,      # 3.0 pips
        daily_break_utc=None
    )
}


def get_instrument_spec(symbol: str, strict: bool = False) -> InstrumentSpecification:
    """
    Retrieve verified instrument specification.
    When strict=True, fails closed on unknown/unconfigured symbols instead of guessing XAUUSD.
    """
    cleaned_symbol = (symbol or "").upper().replace("/", "").replace("_", "").strip()
    if cleaned_symbol in INSTRUMENT_REGISTRY:
        return INSTRUMENT_REGISTRY[cleaned_symbol]

    if strict:
        raise ValueError(
            f"UNKNOWN_INSTRUMENT_SPECIFICATION: Symbol '{symbol}' is not registered in canonical instrument registry."
        )

    # Default fallback for legacy non-strict callers
    return INSTRUMENT_REGISTRY["XAUUSD"]
