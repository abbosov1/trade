"""
Phase 5 Intelligent Signal & Risk Management Engine - Signals Package.
Provides multi-dimensional regime evaluation, causal multi-timeframe confirmation,
and disciplined pre-trade decision synthesis.
"""

from backend.app.quant.signals.regime_evaluator import (
    MarketQuality,
    RegimeEvaluatorConfig,
    RegimeEvaluationResult,
    RegimeHysteresisState,
    RegimeIndicatorsSnapshot,
    ThreeDimensionalRegimeEvaluator,
    TrendState,
    VolatilityState,
)
from backend.app.quant.signals.mtf_confirmation import (
    CausalMultiTimeframeConfirmationEvaluator,
    MTFConfirmationConfig,
    MTFConfirmationOutput,
    MTFConfirmationResult,
    Timeframe,
    TimeframeSnapshot,
)
from backend.app.quant.signals.dynamic_barriers import (
    DynamicBarrierCalculator,
    DynamicBarrierConfig,
    DynamicBarrierOutput,
    ExecutableQuote,
    PivotType,
    QuoteSide,
    RegimeBarrierProfile,
    StructuralPivot,
)

__all__ = [
    "TrendState",
    "VolatilityState",
    "MarketQuality",
    "RegimeIndicatorsSnapshot",
    "RegimeEvaluatorConfig",
    "RegimeHysteresisState",
    "RegimeEvaluationResult",
    "ThreeDimensionalRegimeEvaluator",
    "Timeframe",
    "MTFConfirmationResult",
    "TimeframeSnapshot",
    "MTFConfirmationConfig",
    "MTFConfirmationOutput",
    "CausalMultiTimeframeConfirmationEvaluator",
    "QuoteSide",
    "PivotType",
    "StructuralPivot",
    "ExecutableQuote",
    "RegimeBarrierProfile",
    "DynamicBarrierConfig",
    "DynamicBarrierOutput",
    "DynamicBarrierCalculator",
]
