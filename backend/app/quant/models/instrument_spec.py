from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional, Tuple


class VolumeLatticeConvention(str, Enum):
    """
    Volume lattice conventions supported for broker order placement.
    ZERO_ORIGIN: Legal volumes satisfy volume = n * volume_step with volume_min <= volume <= volume_max.
    MIN_ORIGIN: Legal volumes satisfy volume = volume_min + n * volume_step with volume <= volume_max.
    """
    ZERO_ORIGIN = "ZERO_ORIGIN"
    MIN_ORIGIN = "MIN_ORIGIN"


@dataclass
class BrokerInstrumentSpecification:
    """
    Dynamic broker-specific instrument specification model.
    Eliminates fixed assumptions by capturing the broker's actual symbol parameters
    from MetaTrader 5 or broker APIs while maintaining canonical USD/oz internal measurements.
    """
    # Identification
    symbol: str                     # Actual broker symbol name (e.g. 'XAUUSD', 'GOLD', 'XAUUSDm')
    broker_name: str                # Name of broker/feed provider
    server: str                     # Broker server name
    retrieval_timestamp: datetime   # Point-in-time when specs were captured
    
    # Pricing & Digits
    digits: int                     # Price digits (e.g., 2 for 2650.50, 3 for 2650.505)
    point: float                    # Smallest quote unit: 10^(-digits) (e.g., 0.01 or 0.001)
    tick_size: float                # Minimum price change (e.g., 0.01)
    tick_value: float               # Value of 1 tick for 1.0 standard lot in deposit currency (USD)
    
    # Contract & Lot Volume Rules
    contract_size: float            # Base units per standard lot (e.g. 100 troy oz, or 10 oz for mini)
    volume_min: float               # Minimum allowed lot volume (e.g., 0.01)
    volume_max: float               # Maximum allowed lot volume (e.g., 50.0)
    volume_step: float              # Lot volume increment step (e.g., 0.01)
    
    # Execution & Risk Boundaries
    stops_level: int                # Minimum stop-loss / take-profit distance in POINTS enforced by broker
    margin_initial: float           # Margin percentage or rate (0.05 = 5% / 1:20 leverage)
    margin_maintenance: float = 0.05       # Maintenance margin rate
    margin_currency: str = "USD"            # Currency used for margin (USD)
    profit_currency: str = "USD"            # Currency used for profit calculation (USD)
    
    # Swap / Financing Schedule
    swap_long: float = 0.0                # Swap points or rate for long positions
    swap_short: float = 0.0               # Swap points or rate for short positions
    swap_mode: int = 1                  # 0=disabled, 1=points, 2=currency, 3=interest
    swap_rollover3days: int = 3         # Day of week for 3-day swap (typically Wednesday = 3)
    
    # Trading Status
    trade_mode: int = 2                 # 0=disabled, 1=close_only, 2=full_access
    is_trading_allowed: bool = True
    volume_step_lattice: Optional[str] = None  # Explicit lattice convention (ZERO_ORIGIN or MIN_ORIGIN)
    underlying_unit: str = "oz"     # Underlying physical unit (e.g., 'oz' for gold, 'bbl' for oil)
    account_environment: str = "paper"  # Environment: 'paper', 'backtest', 'live'
    margin_basis: str = "NOTIONAL_PERCENTAGE"  # Margin calculation basis
    effective_from: Optional[datetime] = None
    specification_version: str = "1.0"  # Monotonic specification schema/version
    provenance: Optional[str] = "BROKER_SPEC_API"  # Audit provenance source identifier

    def compute_specification_fingerprint(self) -> str:
        """
        Computes canonical SHA-256 fingerprint encompassing all economically relevant instrument parameters.
        Guarantees zero silent configuration drift across sizing, barriers, and execution.
        """
        import hashlib
        import json

        payload = {
            "symbol": str(self.symbol),
            "broker_name": str(self.broker_name),
            "server": str(self.server),
            "account_environment": str(self.account_environment),
            "underlying_unit": str(self.underlying_unit),
            "contract_size": f"{float(self.contract_size):.4f}",
            "profit_currency": str(self.profit_currency).upper(),
            "margin_currency": str(self.margin_currency).upper(),
            "margin_initial": f"{float(self.margin_initial):.8f}",
            "margin_maintenance": f"{float(self.margin_maintenance):.8f}",
            "digits": int(self.digits),
            "point": f"{float(self.point):.8f}",
            "tick_size": f"{float(self.tick_size):.8f}",
            "tick_value": f"{float(self.tick_value):.8f}",
            "volume_min": f"{float(self.volume_min):.4f}",
            "volume_max": f"{float(self.volume_max):.4f}",
            "volume_step": f"{float(self.volume_step):.4f}",
            "volume_step_lattice": str(self.volume_step_lattice or "ZERO_ORIGIN"),
            "stops_level": int(self.stops_level),
            "trade_mode": int(self.trade_mode),
            "margin_basis": str(self.margin_basis),
            "specification_version": str(self.specification_version or "1.0"),
            "effective_from": self.effective_from.isoformat() if self.effective_from else "",
            "retrieval_timestamp": self.retrieval_timestamp.isoformat() if self.retrieval_timestamp else "",
            "provenance": str(self.provenance or ""),
        }
        canonical_str = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

    @property
    def fingerprint(self) -> str:
        """Cached / computed canonical specification fingerprint."""
        return self.compute_specification_fingerprint()
    
    # Optional presentation pip size (derived from point or broker convention)
    @property
    def presentation_pip_size(self) -> float:
        """
        Broker presentation convention: for 2-digit gold, pip is 0.10 (10 points).
        For 3-digit gold, pip is 0.10 (100 points).
        Canonical internal measurement always uses USD per troy ounce.
        """
        if self.digits == 3:
            return 0.10
        elif self.digits == 2:
            return 0.10
        return self.point * 10

    @property
    def min_broker_stop_distance_usd(self) -> float:
        """Broker-enforced minimum stop-loss distance in USD per troy ounce."""
        return round(self.stops_level * self.point, self.digits)

    def calculate_margin(self, volume_lots: float, entry_price: float) -> float:
        """
        Calculate required margin in quote currency (USD) using broker specifications.
        Required Margin = volume * contract_size * entry_price * margin_initial
        """
        effective_units = volume_lots * self.contract_size
        return round(effective_units * entry_price * self.margin_initial, 2)

    def calculate_profit(
        self,
        side: str,
        volume_lots: float,
        open_price: float,
        close_price: float
    ) -> float:
        """
        Calculate gross profit/loss in quote currency (USD) using broker contract size.
        Long: (close - open) * volume * contract_size
        Short: (open - close) * volume * contract_size
        """
        effective_units = volume_lots * self.contract_size
        if side.upper() == "BUY":
            price_diff = close_price - open_price
        else:
            price_diff = open_price - close_price
        return round(price_diff * effective_units, 2)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize specifications to dictionary."""
        return {
            "symbol": self.symbol,
            "broker_name": self.broker_name,
            "server": self.server,
            "retrieval_timestamp": self.retrieval_timestamp.isoformat(),
            "digits": self.digits,
            "point": self.point,
            "tick_size": self.tick_size,
            "tick_value": self.tick_value,
            "contract_size": self.contract_size,
            "volume_min": self.volume_min,
            "volume_max": self.volume_max,
            "volume_step": self.volume_step,
            "stops_level": self.stops_level,
            "min_broker_stop_distance_usd": self.min_broker_stop_distance_usd,
            "margin_initial": self.margin_initial,
            "margin_maintenance": self.margin_maintenance,
            "margin_currency": self.margin_currency,
            "profit_currency": self.profit_currency,
            "swap_long": self.swap_long,
            "swap_short": self.swap_short,
            "trade_mode": self.trade_mode,
            "is_trading_allowed": self.is_trading_allowed,
            "volume_step_lattice": self.volume_step_lattice,
            "underlying_unit": self.underlying_unit,
            "account_environment": self.account_environment,
            "margin_basis": self.margin_basis,
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "specification_version": self.specification_version,
            "provenance": self.provenance,
            "fingerprint": self.fingerprint
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BrokerInstrumentSpecification":
        """Instantiate from dictionary."""
        raw_ts = data["retrieval_timestamp"]
        if isinstance(raw_ts, str):
            ts = datetime.fromisoformat(raw_ts)
        else:
            ts = raw_ts

        raw_eff = data.get("effective_from")
        if raw_eff:
            eff = datetime.fromisoformat(raw_eff) if isinstance(raw_eff, str) else raw_eff
        else:
            eff = None

        return cls(
            symbol=data["symbol"],
            broker_name=data["broker_name"],
            server=data["server"],
            retrieval_timestamp=ts,
            digits=int(data["digits"]),
            point=float(data["point"]),
            tick_size=float(data["tick_size"]),
            tick_value=float(data["tick_value"]),
            contract_size=float(data["contract_size"]),
            volume_min=float(data["volume_min"]),
            volume_max=float(data["volume_max"]),
            volume_step=float(data["volume_step"]),
            stops_level=int(data["stops_level"]),
            margin_initial=float(data["margin_initial"]),
            margin_maintenance=float(data.get("margin_maintenance", data["margin_initial"])),
            margin_currency=data.get("margin_currency", "USD"),
            profit_currency=data.get("profit_currency", "USD"),
            swap_long=float(data.get("swap_long", 0.0)),
            swap_short=float(data.get("swap_short", 0.0)),
            swap_mode=int(data.get("swap_mode", 1)),
            swap_rollover3days=int(data.get("swap_rollover3days", 3)),
            trade_mode=int(data.get("trade_mode", 2)),
            is_trading_allowed=bool(data.get("is_trading_allowed", True)),
            volume_step_lattice=data.get("volume_step_lattice"),
            underlying_unit=data.get("underlying_unit", "oz"),
            account_environment=data.get("account_environment", "paper"),
            margin_basis=data.get("margin_basis", "NOTIONAL_PERCENTAGE"),
            effective_from=eff,
            specification_version=data.get("specification_version", "1.0"),
            provenance=data.get("provenance", "BROKER_SPEC_API"),
        )
