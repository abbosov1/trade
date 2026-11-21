"""
Institutional Backtesting and Strategy Evaluation Module for XAU/USD Gold.
"""

from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    BacktestResult,
    CalibratedPredictionsError,
    HoldoutAccessViolationError,
    InstitutionalBacktester,
    M1QuoteCache,
    QuoteCacheProvenanceError,
    QuoteCacheSecurityError,
    TradeRecord,
    is_new_york_session_break,
    load_development_m1_quotes,
    load_walk_forward_predictions,
    validate_quote_cache_integrity,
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
    "M1QuoteCache",
    "load_development_m1_quotes",
    "load_walk_forward_predictions",
    "CalibratedPredictionsError",
    "HoldoutAccessViolationError",
    "QuoteCacheSecurityError",
    "QuoteCacheProvenanceError",
    "validate_quote_cache_integrity",
    "is_new_york_session_break",
]
