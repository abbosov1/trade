"""
Phase 15.4.2: Institutional Statistical Analysis Package for Quantitative Trading Evaluation.

Exports:
- InstitutionalStatisticalEngine
- Schemas & Configurations: AnnualizationConfig, AnnualizationMode, StatisticalInferenceConfig, BootstrapMethod, ResearchProvenance, TradeRecord, CorePerformanceMetrics, RiskAdjustedMetrics, StatisticalInferenceMetrics, SampleSizeDiagnostics, CostLayerDecomposition, StatisticalAnalysisReport
- Metrics & Diagnostics: compute_core_metrics, compute_risk_adjusted_metrics, compute_newey_west_hac, compute_stationary_block_bootstrap, compute_sample_size_diagnostics, decompose_trade_costs
- Governance: build_research_provenance, validate_research_dataset_integrity, SecurityIntegrityViolationError
"""

from backend.app.quant.stats.schemas import (
    AnnualizationConfig,
    AnnualizationMode,
    BootstrapMethod,
    ConfidenceIntervalReport,
    CorePerformanceMetrics,
    CostLayerDecomposition,
    DistributionHistogram,
    DrawdownPoint,
    EquityCurvePoint,
    ResearchProvenance,
    RiskAdjustedMetrics,
    RollingPerformancePoint,
    SampleAdequacyRating,
    SampleSizeDiagnostics,
    StatisticalAnalysisReport,
    StatisticalInferenceConfig,
    StatisticalInferenceMetrics,
    TradeRecord,
    VisualizationDataPackage,
)

from backend.app.quant.stats.core_metrics import (
    compute_core_metrics,
    compute_drawdown_metrics,
    compute_streaks,
    resolve_profit_factor,
)

from backend.app.quant.stats.risk_adjusted import (
    compute_distribution_moments,
    compute_risk_adjusted_metrics,
    compute_tail_risk,
)

from backend.app.quant.stats.inference import (
    compute_newey_west_hac,
    compute_sample_size_diagnostics,
    compute_stationary_block_bootstrap,
    compute_wilson_score_ci,
    estimate_optimal_block_length,
)

from backend.app.quant.stats.cost_decomposition import (
    decompose_trade_costs,
)

from backend.app.quant.stats.provenance import (
    build_research_provenance,
    validate_research_dataset_integrity,
    SecurityIntegrityViolationError,
)

from backend.app.quant.stats.visualizations import (
    build_distribution_histogram,
    build_drawdown_curve,
    build_equity_curve,
    build_rolling_performance,
    build_win_loss_summary,
)

from backend.app.quant.stats.engine import (
    InstitutionalStatisticalEngine,
)

__all__ = [
    "AnnualizationConfig",
    "AnnualizationMode",
    "BootstrapMethod",
    "ConfidenceIntervalReport",
    "CorePerformanceMetrics",
    "CostLayerDecomposition",
    "DistributionHistogram",
    "DrawdownPoint",
    "EquityCurvePoint",
    "InstitutionalStatisticalEngine",
    "ResearchProvenance",
    "RiskAdjustedMetrics",
    "RollingPerformancePoint",
    "SampleAdequacyRating",
    "SampleSizeDiagnostics",
    "SecurityIntegrityViolationError",
    "StatisticalAnalysisReport",
    "StatisticalInferenceConfig",
    "StatisticalInferenceMetrics",
    "TradeRecord",
    "VisualizationDataPackage",
    "build_distribution_histogram",
    "build_drawdown_curve",
    "build_equity_curve",
    "build_research_provenance",
    "build_rolling_performance",
    "build_win_loss_summary",
    "compute_core_metrics",
    "compute_distribution_moments",
    "compute_drawdown_metrics",
    "compute_newey_west_hac",
    "compute_risk_adjusted_metrics",
    "compute_sample_size_diagnostics",
    "compute_stationary_block_bootstrap",
    "compute_streaks",
    "compute_tail_risk",
    "compute_wilson_score_ci",
    "decompose_trade_costs",
    "estimate_optimal_block_length",
    "resolve_profit_factor",
    "validate_research_dataset_integrity",
]
