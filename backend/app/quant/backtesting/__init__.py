"""
Institutional Backtesting and Strategy Evaluation Module for XAU/USD Gold.
"""

from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    BacktestResult,
    InstitutionalBacktester,
    TradeRecord,
)
from backend.app.quant.backtesting.metrics import (
    PerformanceMetrics,
    calculate_performance_metrics,
)

__all__ = [
    "BacktestConfig",
    "TradeRecord",
    "BacktestResult",
    "InstitutionalBacktester",
    "PerformanceMetrics",
    "calculate_performance_metrics",
]
