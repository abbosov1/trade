"""
Phase 15.4.2: Data Contracts, Schemas, and Provenance Models for Institutional Statistical Analysis.

Defines:
- Explicit Annualization Configurations (prohibits arbitrary annualization factors).
- Trade and Cost Decomposition Records.
- Statistical Inference Configurations and Results (Newey-West HAC, Stationary Bootstrap, CIs).
- Sample Size and Uncertainty Diagnostics (N_eff, autocorrelation, outlier impact).
- Reusable Visualization Output Models (Equity curves, Drawdowns, Histograms, Rolling series).
- Master Statistical Analysis Report.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple


class AnnualizationMode(str, Enum):
    """Explicit annualization mode based on verifiable return frequency."""
    DAILY_252 = "DAILY_252"
    HOURLY_TRADING = "HOURLY_TRADING"
    M5_INTRADAY = "M5_INTRADAY"
    M1_INTRADAY = "M1_INTRADAY"
    TRADE_FREQUENCY_SCALED = "TRADE_FREQUENCY_SCALED"
    CUSTOM = "CUSTOM"


@dataclass(frozen=True)
class AnnualizationConfig:
    """
    Explicit annualization configuration.
    Requires clear mathematical rationale and frequency assumptions; arbitrary constants prohibited.
    """
    mode: AnnualizationMode
    periods_per_year: float
    description: str
    trading_days_per_year: int = 252
    trading_hours_per_day: float = 24.0

    def __post_init__(self) -> None:
        if self.periods_per_year <= 0:
            raise ValueError(f"periods_per_year must be strictly positive, got {self.periods_per_year}")

    @classmethod
    def daily_252(cls) -> "AnnualizationConfig":
        return cls(
            mode=AnnualizationMode.DAILY_252,
            periods_per_year=252.0,
            description="Daily calendar returns assuming 252 trading days per year.",
            trading_days_per_year=252,
        )

    @classmethod
    def m5_intraday(cls, trading_days_per_year: int = 252, hours_per_day: float = 23.0) -> "AnnualizationConfig":
        # 12 bars/hour * 23 active trading hours/day * 252 days = 69,552 bars/year
        bars_per_day = 12.0 * hours_per_day
        periods = bars_per_day * trading_days_per_year
        return cls(
            mode=AnnualizationMode.M5_INTRADAY,
            periods_per_year=float(periods),
            description=f"M5 intraday bars ({bars_per_day:.0f} bars/day across {trading_days_per_year} days).",
            trading_days_per_year=trading_days_per_year,
            trading_hours_per_day=hours_per_day,
        )

    @classmethod
    def trade_frequency_scaled(
        cls,
        total_trades: int,
        total_calendar_days: float,
        trading_days_per_year: int = 252,
    ) -> "AnnualizationConfig":
        if total_calendar_days <= 0 or total_trades <= 0:
            trades_per_year = float(total_trades)
        else:
            trades_per_year = (total_trades / total_calendar_days) * trading_days_per_year
        return cls(
            mode=AnnualizationMode.TRADE_FREQUENCY_SCALED,
            periods_per_year=max(1.0, float(trades_per_year)),
            description=f"Empirical trade frequency ({trades_per_year:.2f} trades/year).",
            trading_days_per_year=trading_days_per_year,
        )

    @classmethod
    def custom(cls, periods_per_year: float, description: str) -> "AnnualizationConfig":
        return cls(
            mode=AnnualizationMode.CUSTOM,
            periods_per_year=float(periods_per_year),
            description=description,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode.value,
            "periods_per_year": round(self.periods_per_year, 4),
            "description": self.description,
            "trading_days_per_year": self.trading_days_per_year,
            "trading_hours_per_day": self.trading_hours_per_day,
        }


class BootstrapMethod(str, Enum):
    """Time-series bootstrap resampling algorithms preserving serial dependence."""
    STATIONARY = "STATIONARY"          # Politis & Romano (1994) geometric block lengths
    CIRCULAR_BLOCK = "CIRCULAR_BLOCK"  # Kunsch (1989) / Politis & Romano fixed block circular wrap


@dataclass(frozen=True)
class StatisticalInferenceConfig:
    """Configuration for rigorous statistical inference and time-series resampling."""
    confidence_level: float = 0.95
    newey_west_lags: Optional[int] = None  # None = automatic rule: floor(4 * (T/100)^(2/9))
    bootstrap_method: BootstrapMethod = BootstrapMethod.STATIONARY
    bootstrap_replications: int = 1000
    bootstrap_mean_block_length: float = 5.0  # Average block size for stationary bootstrap
    random_seed: int = 42
    low_sample_threshold: int = 30
    moderate_sample_threshold: int = 100

    def __post_init__(self) -> None:
        if not (0.5 < self.confidence_level < 1.0):
            raise ValueError(f"confidence_level must be between 0.5 and 1.0, got {self.confidence_level}")
        if self.bootstrap_replications < 100:
            raise ValueError(f"bootstrap_replications must be >= 100, got {self.bootstrap_replications}")
        if self.bootstrap_mean_block_length <= 0:
            raise ValueError("bootstrap_mean_block_length must be positive")

    def compute_fingerprint(self) -> str:
        payload = json.dumps({
            "confidence_level": self.confidence_level,
            "newey_west_lags": self.newey_west_lags,
            "bootstrap_method": self.bootstrap_method.value,
            "bootstrap_replications": self.bootstrap_replications,
            "bootstrap_mean_block_length": self.bootstrap_mean_block_length,
            "random_seed": self.random_seed,
        }, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def canonical_config_hash(self) -> str:
        """Full 64-char canonical SHA-256 hash aligned with Phase 15.4.3/15.5 provenance hashing."""
        return hashlib.sha256(
            json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "confidence_level": self.confidence_level,
            "newey_west_lags": self.newey_west_lags,
            "bootstrap_method": self.bootstrap_method.value,
            "bootstrap_replications": self.bootstrap_replications,
            "bootstrap_mean_block_length": self.bootstrap_mean_block_length,
            "random_seed": self.random_seed,
            "low_sample_threshold": self.low_sample_threshold,
            "moderate_sample_threshold": self.moderate_sample_threshold,
            "config_fingerprint": self.compute_fingerprint(),
        }


@dataclass
class ResearchProvenance:
    """Canonical research provenance tracking ensuring reproducibility and data safety."""
    dataset_id: str
    dataset_revision: Optional[int]
    dataset_checksum_sha256: Optional[str]
    instrument: str
    timeframe: str
    sample_start_utc: Optional[datetime]
    sample_end_utc: Optional[datetime]
    cost_model_fingerprint: Optional[str]
    statistical_config_fingerprint: str
    software_version: str = "15.4.2"
    calculation_timestamp_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "dataset_revision": self.dataset_revision,
            "dataset_checksum_sha256": self.dataset_checksum_sha256,
            "instrument": self.instrument,
            "timeframe": self.timeframe,
            "sample_start_utc": self.sample_start_utc.isoformat() if self.sample_start_utc else None,
            "sample_end_utc": self.sample_end_utc.isoformat() if self.sample_end_utc else None,
            "cost_model_fingerprint": self.cost_model_fingerprint,
            "statistical_config_fingerprint": self.statistical_config_fingerprint,
            "software_version": self.software_version,
            "calculation_timestamp_utc": self.calculation_timestamp_utc.isoformat(),
        }


@dataclass
class TradeRecord:
    """Individual trade record with explicit cost layer decomposition."""
    trade_id: str
    side: str  # "BUY" or "SELL"
    volume_lots: float
    contract_size: float
    entry_time_utc: datetime
    exit_time_utc: datetime
    holding_duration_seconds: float
    entry_price: float
    exit_price: float
    gross_pnl_usd: float
    # Cost decomposition
    spread_cost_usd: float = 0.0
    commission_usd: float = 0.0
    slippage_usd: float = 0.0
    financing_cost_usd: Optional[float] = 0.0
    financing_status: str = "ZERO_INTRADAY"  # "ZERO_INTRADAY", "ACCRUED", "UNAVAILABLE_COST"
    net_pnl_usd: Optional[float] = None
    cost_fingerprint: Optional[str] = None
    exit_reason: str = "TAKE_PROFIT"

    @property
    def is_cost_complete(self) -> bool:
        return self.financing_status != "UNAVAILABLE_COST" and self.net_pnl_usd is not None


@dataclass
class CorePerformanceMetrics:
    """Core trade-level performance metrics."""
    total_trades: int
    winning_trades: int
    losing_trades: int
    breakeven_trades: int
    win_rate: float
    average_win_usd: float
    average_loss_usd: float
    reward_to_risk_ratio: float  # avg_win / avg_loss payout ratio
    gross_pnl_usd: float
    net_pnl_usd: Optional[float]  # None if cost is incomplete
    expectancy_per_trade_usd: Optional[float]
    profit_factor: Optional[float]
    profit_factor_status: str  # "DEFINED", "UNBOUNDED_NO_LOSSES", "NO_TRADES"
    max_drawdown_usd: float
    max_drawdown_pct: float
    max_drawdown_duration_trades: int
    max_drawdown_duration_seconds: float
    recovery_factor: Optional[float]  # net_pnl / max_dd_usd (None if max_dd == 0)
    max_consecutive_wins: int
    max_consecutive_losses: int
    current_streak: int  # Positive for win streak, negative for loss streak

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RiskAdjustedMetrics:
    """Risk-adjusted performance metrics and return distribution statistics."""
    annualization_config: Dict[str, Any]
    sharpe_ratio_unannualized: float
    annualized_sharpe_ratio: float
    annualized_sortino_ratio: float
    calmar_ratio: Optional[float]  # None if max drawdown == 0 with positive return (unbounded)
    annualized_volatility: float
    downside_deviation: float
    # Distribution moments and quantiles
    mean_return: float
    std_return: float
    skewness: float
    kurtosis_excess: float
    jarque_bera_stat: float
    jarque_bera_p_value: float
    is_normal_distribution: bool
    # Percentiles
    percentiles: Dict[str, float]  # "p1", "p5", "p25", "p50", "p75", "p95", "p99"
    var_95_pct: float
    var_99_pct: float
    cvar_95_pct: float  # Expected shortfall
    cvar_99_pct: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class StatisticalInferenceMetrics:
    """Rigorous time-series statistical inference avoiding naive IID assumptions."""
    # Newey-West HAC covariance diagnostics
    newey_west_lags_used: int
    hac_variance: float
    hac_standard_error: float
    hac_t_statistic: Optional[float]
    hac_p_value_two_sided: Optional[float]
    hac_ci_lower: Optional[float]
    hac_ci_upper: Optional[float]
    # Classical Student-t (for comparison/disclosure)
    classical_stderr: Optional[float]
    classical_ci_lower: Optional[float]
    classical_ci_upper: Optional[float]
    # Wilson Score Interval for Win Rate
    win_rate_ci_lower: Optional[float]
    win_rate_ci_upper: Optional[float]
    # Stationary Block Bootstrap Results
    bootstrap_method: str
    bootstrap_replications: int
    bootstrap_mean_block_length: float
    bootstrap_mean_return_ci_lower: Optional[float]
    bootstrap_mean_return_ci_upper: Optional[float]
    bootstrap_expectancy_ci_lower: Optional[float]
    bootstrap_expectancy_ci_upper: Optional[float]
    bootstrap_sharpe_ci_lower: Optional[float]
    bootstrap_sharpe_ci_upper: Optional[float]
    bootstrap_win_rate_ci_lower: Optional[float]
    bootstrap_win_rate_ci_upper: Optional[float]
    bootstrap_profit_factor_ci_lower: Optional[float]
    bootstrap_profit_factor_ci_upper: Optional[float]
    bootstrap_sharpe_median: Optional[float]
    bootstrap_sharpe_stderr: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class SampleAdequacyRating(str, Enum):
    """Sample size statistical adequacy rating."""
    INSUFFICIENT = "INSUFFICIENT"  # N < 30: asymptotic CLT invalid, extreme uncertainty
    MODERATE = "MODERATE"          # 30 <= N < 100: usable with wide error bounds
    ADEQUATE = "ADEQUATE"          # N >= 100: reliable time-series estimation


@dataclass
class SampleSizeDiagnostics:
    """Sample size, effective degrees of freedom, and sensitivity diagnostics."""
    total_observations: int
    effective_sample_size_neff: float  # Adjusted for serial correlation rho_1 (AR1 parametric)
    effective_sample_size_spectral: float  # Non-parametric HAC spectral density approach (T * gamma_0 / Omega_HAC)
    first_order_autocorrelation: float  # rho_1
    spectral_density_ratio: float      # gamma_0 / Omega_HAC
    sample_adequacy_rating: SampleAdequacyRating
    confidence_interval_width: Optional[float]
    # Outlier Sensitivity
    trimmed_mean_5pct_usd: float
    max_win_usd: float
    max_loss_usd: float
    impact_of_removing_max_win_pnl_usd: float
    impact_of_removing_max_win_sharpe: float
    impact_of_removing_max_loss_pnl_usd: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_observations": self.total_observations,
            "effective_sample_size_neff": round(self.effective_sample_size_neff, 2),
            "effective_sample_size_spectral": round(self.effective_sample_size_spectral, 2),
            "first_order_autocorrelation": round(self.first_order_autocorrelation, 4),
            "spectral_density_ratio": round(self.spectral_density_ratio, 4),
            "sample_adequacy_rating": self.sample_adequacy_rating.value,
            "confidence_interval_width": round(self.confidence_interval_width, 4) if self.confidence_interval_width is not None else None,
            "trimmed_mean_5pct_usd": round(self.trimmed_mean_5pct_usd, 2),
            "max_win_usd": round(self.max_win_usd, 2),
            "max_loss_usd": round(self.max_loss_usd, 2),
            "impact_of_removing_max_win_pnl_usd": round(self.impact_of_removing_max_win_pnl_usd, 2),
            "impact_of_removing_max_win_sharpe": round(self.impact_of_removing_max_win_sharpe, 4),
            "impact_of_removing_max_loss_pnl_usd": round(self.impact_of_removing_max_loss_pnl_usd, 2),
        }


@dataclass
class CostLayerDecomposition:
    """Decomposition of performance across individual execution cost layers."""
    is_cost_complete: bool
    cost_completeness_status: str  # "COMPLETE", "INCOMPLETE_MISSING_FINANCING_RATES", "NO_COST_DATA"
    total_trades_evaluated: int
    incomplete_trades_count: int
    gross_mid_to_mid_pnl_usd: float
    total_spread_cost_usd: float
    spread_adjusted_pnl_usd: float  # Mid-to-mid minus spread = Gross quotes PnL
    total_commission_usd: float
    commission_adjusted_pnl_usd: float
    total_slippage_usd: float
    slippage_adjusted_pnl_usd: float
    total_financing_cost_usd: Optional[float]
    financing_adjusted_pnl_usd: Optional[float]
    final_net_realized_pnl_usd: Optional[float]
    friction_drag_pct_of_gross: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_cost_complete": self.is_cost_complete,
            "cost_completeness_status": self.cost_completeness_status,
            "total_trades_evaluated": self.total_trades_evaluated,
            "incomplete_trades_count": self.incomplete_trades_count,
            "gross_mid_to_mid_pnl_usd": round(self.gross_mid_to_mid_pnl_usd, 2),
            "total_spread_cost_usd": round(self.total_spread_cost_usd, 2),
            "spread_adjusted_pnl_usd": round(self.spread_adjusted_pnl_usd, 2),
            "total_commission_usd": round(self.total_commission_usd, 2),
            "commission_adjusted_pnl_usd": round(self.commission_adjusted_pnl_usd, 2),
            "total_slippage_usd": round(self.total_slippage_usd, 2),
            "slippage_adjusted_pnl_usd": round(self.slippage_adjusted_pnl_usd, 2),
            "total_financing_cost_usd": round(self.total_financing_cost_usd, 2) if self.total_financing_cost_usd is not None else None,
            "financing_adjusted_pnl_usd": round(self.financing_adjusted_pnl_usd, 2) if self.financing_adjusted_pnl_usd is not None else None,
            "final_net_realized_pnl_usd": round(self.final_net_realized_pnl_usd, 2) if self.final_net_realized_pnl_usd is not None else None,
            "friction_drag_pct_of_gross": round(self.friction_drag_pct_of_gross, 2) if self.friction_drag_pct_of_gross is not None else None,
        }


# --- Visualization Integration Schemas ---

@dataclass
class EquityCurvePoint:
    """Individual data point in the multi-layer equity curve trajectory."""
    index: int
    timestamp_utc: Optional[str]
    gross_equity_usd: float
    spread_adjusted_equity_usd: float
    commission_adjusted_equity_usd: float
    slippage_adjusted_equity_usd: float
    financing_adjusted_equity_usd: Optional[float]
    net_equity_usd: Optional[float]


@dataclass
class DrawdownPoint:
    """Individual data point in the drawdown trajectory."""
    index: int
    timestamp_utc: Optional[str]
    drawdown_usd: float
    drawdown_pct: float
    peak_equity_usd: float


@dataclass
class DistributionHistogram:
    """Histogram representation for return and PnL distributions."""
    bin_edges: List[float]
    counts: List[int]
    densities: List[float]
    bin_centers: List[float]


@dataclass
class RollingPerformancePoint:
    """Rolling window performance metrics point."""
    index: int
    timestamp_utc: Optional[str]
    rolling_win_rate: float
    rolling_sharpe: float
    rolling_max_drawdown_usd: float


@dataclass
class ConfidenceIntervalReport:
    """Standardized confidence interval representation."""
    metric_name: str
    point_estimate: float
    ci_lower: Optional[float]
    ci_upper: Optional[float]
    confidence_level: float
    estimation_method: str  # "NEWEY_WEST_HAC", "STATIONARY_BOOTSTRAP", "WILSON_SCORE", "STUDENT_T"
    assumptions_disclosure: str


@dataclass
class VisualizationDataPackage:
    """Container for cleanly serialized frontend and charting visualizations."""
    equity_curve: List[Dict[str, Any]]
    drawdown_curve: List[Dict[str, Any]]
    return_distribution: Dict[str, Any]
    rolling_performance: List[Dict[str, Any]]
    confidence_intervals: List[Dict[str, Any]]
    win_loss_summary: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "equity_curve": self.equity_curve,
            "drawdown_curve": self.drawdown_curve,
            "return_distribution": self.return_distribution,
            "rolling_performance": self.rolling_performance,
            "confidence_intervals": self.confidence_intervals,
            "win_loss_summary": self.win_loss_summary,
        }


@dataclass
class StatisticalAnalysisReport:
    """Master institutional statistical analysis report aggregating all metrics, diagnostics, and provenance."""
    provenance: ResearchProvenance
    inference_config: StatisticalInferenceConfig
    annualization_config: AnnualizationConfig
    cost_decomposition: CostLayerDecomposition
    core_metrics: CorePerformanceMetrics
    risk_adjusted_metrics: RiskAdjustedMetrics
    statistical_inference: StatisticalInferenceMetrics
    sample_size_diagnostics: SampleSizeDiagnostics
    visualization: VisualizationDataPackage
    warnings: List[str] = field(default_factory=list)
    analysis_fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.analysis_fingerprint:
            # Generate deterministic fingerprint from core outputs
            summary = {
                "dataset_id": self.provenance.dataset_id,
                "total_trades": self.core_metrics.total_trades,
                "win_rate": self.core_metrics.win_rate,
                "gross_pnl": self.core_metrics.gross_pnl_usd,
                "net_pnl": self.core_metrics.net_pnl_usd,
                "sharpe": self.risk_adjusted_metrics.annualized_sharpe_ratio,
                "hac_se": self.statistical_inference.hac_standard_error,
            }
            self.analysis_fingerprint = hashlib.sha256(json.dumps(summary, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provenance": self.provenance.to_dict(),
            "inference_config": self.inference_config.to_dict(),
            "annualization_config": self.annualization_config.to_dict(),
            "cost_decomposition": self.cost_decomposition.to_dict(),
            "core_metrics": self.core_metrics.to_dict(),
            "risk_adjusted_metrics": self.risk_adjusted_metrics.to_dict(),
            "statistical_inference": self.statistical_inference.to_dict(),
            "sample_size_diagnostics": self.sample_size_diagnostics.to_dict(),
            "visualization": self.visualization.to_dict(),
            "warnings": self.warnings,
            "analysis_fingerprint": self.analysis_fingerprint,
        }
