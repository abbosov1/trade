"""
Phase 15.4.2: Institutional Statistical Analysis Engine.

Orchestrates:
- Research provenance and data integrity validation.
- Execution cost layer decomposition (Phase 15.4.1 cost model integration).
- Core performance metrics (win rate, profit factor, max drawdown, recovery factor, streaks).
- Risk-adjusted return ratios and distribution diagnostics (Sharpe, Sortino, Calmar, VaR/CVaR).
- Rigorous time-series statistical inference (Newey-West HAC, Stationary Block Bootstrap).
- Sample size and uncertainty diagnostics (Effective sample size N_eff, autocorrelation, outlier impact).
- Reusable visualization schemas for equity curves, drawdowns, and rolling metrics.
"""

from datetime import datetime, timezone
import math
from typing import Dict, List, Optional, Tuple, Any, Union
import numpy as np
import scipy.stats as stats

from backend.app.quant.execution.cost_model import FinancingStatus, TradeCostBreakdown
from backend.app.quant.stats.core_metrics import compute_core_metrics
from backend.app.quant.stats.cost_decomposition import decompose_trade_costs
from backend.app.quant.stats.inference import (
    compute_newey_west_hac,
    compute_sample_size_diagnostics,
    compute_stationary_block_bootstrap,
    compute_wilson_score_ci,
)
from backend.app.quant.stats.provenance import (
    build_research_provenance,
    validate_research_dataset_integrity,
)
from backend.app.quant.stats.risk_adjusted import compute_risk_adjusted_metrics
from backend.app.quant.stats.schemas import (
    AnnualizationConfig,
    ConfidenceIntervalReport,
    CorePerformanceMetrics,
    CostLayerDecomposition,
    ResearchProvenance,
    RiskAdjustedMetrics,
    SampleAdequacyRating,
    SampleSizeDiagnostics,
    StatisticalAnalysisReport,
    StatisticalInferenceConfig,
    StatisticalInferenceMetrics,
    TradeRecord,
    VisualizationDataPackage,
)
from backend.app.quant.stats.visualizations import (
    build_distribution_histogram,
    build_drawdown_curve,
    build_equity_curve,
    build_rolling_performance,
    build_win_loss_summary,
)


class InstitutionalStatisticalEngine:
    """
    Centralized quantitative statistical analysis engine for XAU/USD trading strategies.
    Guarantees deterministic, reproducible, and audit-grade statistical evaluation.
    """

    def __init__(
        self,
        default_annualization: Optional[AnnualizationConfig] = None,
        default_inference_config: Optional[StatisticalInferenceConfig] = None,
    ) -> None:
        self.default_annualization = default_annualization or AnnualizationConfig.daily_252()
        self.default_inference_config = default_inference_config or StatisticalInferenceConfig()

    def analyze_trades(
        self,
        trades: List[TradeRecord],
        provenance: Optional[ResearchProvenance] = None,
        dataset_id: str = "synthetic_evaluation_run",
        annualization_config: Optional[AnnualizationConfig] = None,
        inference_config: Optional[StatisticalInferenceConfig] = None,
        initial_capital: float = 100_000.0,
        returns: Optional[List[float]] = None,
    ) -> StatisticalAnalysisReport:
        """
        Executes complete institutional statistical evaluation over a series of trade records.
        """
        ann_config = annualization_config or self.default_annualization
        inf_config = inference_config or self.default_inference_config

        # 1. Provenance & Research Boundary Validation
        if provenance is not None:
            validate_research_dataset_integrity(
                dataset_id=provenance.dataset_id,
                dataset_checksum_sha256=provenance.dataset_checksum_sha256,
            )
            prov = provenance
        else:
            prov = build_research_provenance(
                dataset_id=dataset_id,
                instrument="XAUUSD",
                timeframe="M5",
                inference_config=inf_config,
            )

        N = len(trades)
        warnings: List[str] = []

        # 2. Transaction Cost Layer Decomposition
        cost_decomp = decompose_trade_costs(trades)
        if not cost_decomp.is_cost_complete:
            warnings.append(
                f"INCOMPLETE_COST_WARNING: {cost_decomp.incomplete_trades_count} trade(s) have incomplete transaction costs "
                f"({cost_decomp.cost_completeness_status}). Net performance metrics are withheld (None) to prevent misleading results."
            )

        # Extract PnL series
        gross_pnls = [t.gross_pnl_usd for t in trades]
        net_pnls = [t.net_pnl_usd for t in trades]
        durations = [t.holding_duration_seconds for t in trades]
        timestamps = [t.exit_time_utc.isoformat() if t.exit_time_utc else None for t in trades]

        # 3. Core Performance Metrics
        core_mets = compute_core_metrics(
            gross_pnls=gross_pnls,
            net_pnls=net_pnls if cost_decomp.is_cost_complete else None,
            durations_seconds=durations,
            initial_capital=initial_capital,
            is_cost_complete=cost_decomp.is_cost_complete,
        )

        # Determine effective return series for risk ratios
        if returns is not None and len(returns) == N:
            eff_returns = returns
        elif initial_capital > 0 and N > 0:
            if cost_decomp.is_cost_complete and all(p is not None for p in net_pnls):
                eff_returns = [float(p / initial_capital) for p in net_pnls]  # type: ignore
            else:
                eff_returns = [float(p / initial_capital) for p in gross_pnls]
        else:
            eff_returns = []

        # 4. Risk-Adjusted Metrics & Distribution Statistics
        risk_mets = compute_risk_adjusted_metrics(
            returns=eff_returns,
            annualization_config=ann_config,
            max_drawdown_pct=core_mets.max_drawdown_pct,
        )

        # 5. Statistical Inference (Newey-West HAC & Stationary Bootstrap)
        analysis_arr = np.array(net_pnls if (cost_decomp.is_cost_complete and all(p is not None for p in net_pnls)) else gross_pnls, dtype=np.float64)

        lags_used, omega_hac, se_hac, t_stat, p_val, hac_lower, hac_upper = compute_newey_west_hac(
            series=analysis_arr,
            max_lags=inf_config.newey_west_lags,
            confidence_level=inf_config.confidence_level,
        )

        # Classical Student-t SE for comparison
        if N > 1:
            class_std = float(np.std(analysis_arr, ddof=1))
            class_se = class_std / math.sqrt(N)
            t_crit = float(stats.t.ppf(1.0 - (1.0 - inf_config.confidence_level) / 2.0, df=N - 1))
            mean_a = float(np.mean(analysis_arr))
            class_lower = mean_a - t_crit * class_se
            class_upper = mean_a + t_crit * class_se
        else:
            class_se = None
            class_lower = None
            class_upper = None

        # Wilson score interval for win rate
        n_wins = int(np.sum(analysis_arr > 0)) if N > 0 else 0
        wr_lower, wr_upper = compute_wilson_score_ci(
            wins=n_wins,
            total=N,
            confidence_level=inf_config.confidence_level,
        )

        # Stationary Block Bootstrap
        boot_res = compute_stationary_block_bootstrap(
            pnls=analysis_arr,
            config=inf_config,
        )

        stat_inf = StatisticalInferenceMetrics(
            newey_west_lags_used=lags_used,
            hac_variance=omega_hac,
            hac_standard_error=se_hac,
            hac_t_statistic=t_stat,
            hac_p_value_two_sided=p_val,
            hac_ci_lower=hac_lower,
            hac_ci_upper=hac_upper,
            classical_stderr=round(class_se, 6) if class_se is not None else None,
            classical_ci_lower=round(class_lower, 4) if class_lower is not None else None,
            classical_ci_upper=round(class_upper, 4) if class_upper is not None else None,
            win_rate_ci_lower=wr_lower,
            win_rate_ci_upper=wr_upper,
            bootstrap_method=inf_config.bootstrap_method.value,
            bootstrap_replications=inf_config.bootstrap_replications,
            bootstrap_mean_block_length=inf_config.bootstrap_mean_block_length,
            bootstrap_mean_return_ci_lower=boot_res["mean_ci_lower"],
            bootstrap_mean_return_ci_upper=boot_res["mean_ci_upper"],
            bootstrap_expectancy_ci_lower=boot_res["expectancy_ci_lower"],
            bootstrap_expectancy_ci_upper=boot_res["expectancy_ci_upper"],
            bootstrap_sharpe_ci_lower=boot_res["sharpe_ci_lower"],
            bootstrap_sharpe_ci_upper=boot_res["sharpe_ci_upper"],
            bootstrap_win_rate_ci_lower=boot_res["win_rate_ci_lower"],
            bootstrap_win_rate_ci_upper=boot_res["win_rate_ci_upper"],
            bootstrap_profit_factor_ci_lower=boot_res["profit_factor_ci_lower"],
            bootstrap_profit_factor_ci_upper=boot_res["profit_factor_ci_upper"],
            bootstrap_sharpe_median=boot_res["sharpe_median"],
            bootstrap_sharpe_stderr=boot_res["sharpe_stderr"],
        )

        # 6. Sample Size and Uncertainty Diagnostics
        sample_diag = compute_sample_size_diagnostics(
            pnls=analysis_arr,
            config=inf_config,
            omega_hac=omega_hac,
        )
        if hac_lower is not None and hac_upper is not None:
            sample_diag.confidence_interval_width = round(hac_upper - hac_lower, 4)

        # Research Caveats and Diagnostic Warnings
        if sample_diag.sample_adequacy_rating == SampleAdequacyRating.INSUFFICIENT:
            warnings.append(
                f"INSUFFICIENT_SAMPLE_SIZE: N={N} trades is below {inf_config.low_sample_threshold}. "
                "Central limit theorem approximations fail. High estimation variance."
            )
        elif sample_diag.sample_adequacy_rating == SampleAdequacyRating.MODERATE:
            warnings.append(
                f"MODERATE_SAMPLE_SIZE: N={N} trades has moderate sampling uncertainty ({inf_config.low_sample_threshold} <= N < {inf_config.moderate_sample_threshold})."
            )

        if p_val is not None and p_val >= 0.05:
            warnings.append(
                f"INCONCLUSIVE_EXPECTANCY: Two-sided Newey-West HAC p-value is {p_val:.4f} >= 0.05. "
                "Expectancy is not statistically distinguishable from zero at the configured confidence level."
            )

        if sample_diag.first_order_autocorrelation > 0.2:
            warnings.append(
                f"SERIAL_CORRELATION_DETECTED: First-order autocorrelation rho_1={sample_diag.first_order_autocorrelation:.2f} > 0.20. "
                f"Effective sample size reduced from {N} to {sample_diag.effective_sample_size_neff:.1f} trades. Naive IID tests overstate precision."
            )

        warnings.append(
            "INFERENCE_UNCERTAINTY_DISCLOSURE: Small positive sample means or short winning sequences do not establish statistical significance "
            "or genuine trading edge. All inferential estimates assume weak stationarity and non-leakage point-in-time features."
        )

        # 7. Visualization Data Package
        eq_curve = build_equity_curve(
            trades=trades,
            initial_capital=initial_capital,
            is_cost_complete=cost_decomp.is_cost_complete,
        )
        dd_curve = build_drawdown_curve(
            pnls=analysis_arr,
            initial_capital=initial_capital,
            timestamps=timestamps,
        )
        ret_hist = build_distribution_histogram(analysis_arr)
        roll_perf = build_rolling_performance(analysis_arr, timestamps=timestamps)
        win_loss_sum = build_win_loss_summary(trades)

        ci_reports = [
            {
                "metric_name": "Mean Return / Expectancy (USD)",
                "point_estimate": round(float(np.mean(analysis_arr)), 4) if N > 0 else 0.0,
                "ci_lower": hac_lower,
                "ci_upper": hac_upper,
                "confidence_level": inf_config.confidence_level,
                "estimation_method": "NEWEY_WEST_HAC",
                "assumptions_disclosure": f"Heteroskedasticity and autocorrelation consistent with Bartlett kernel (lags={lags_used}).",
            },
            {
                "metric_name": "Mean Return / Expectancy (USD)",
                "point_estimate": round(float(np.mean(analysis_arr)), 4) if N > 0 else 0.0,
                "ci_lower": boot_res["expectancy_ci_lower"],
                "ci_upper": boot_res["expectancy_ci_upper"],
                "confidence_level": inf_config.confidence_level,
                "estimation_method": "STATIONARY_BOOTSTRAP",
                "assumptions_disclosure": f"Politis & Romano (1994) stationary bootstrap with {inf_config.bootstrap_replications} replications.",
            },
            {
                "metric_name": "Win Rate (Wilson Score)",
                "point_estimate": core_mets.win_rate,
                "ci_lower": wr_lower,
                "ci_upper": wr_upper,
                "confidence_level": inf_config.confidence_level,
                "estimation_method": "WILSON_SCORE",
                "assumptions_disclosure": "Exact binomial Wilson score interval. Assumes independent Bernoulli trials; undercovers when returns exhibit serial correlation.",
            },
            {
                "metric_name": "Win Rate (Stationary Bootstrap)",
                "point_estimate": core_mets.win_rate,
                "ci_lower": boot_res["win_rate_ci_lower"],
                "ci_upper": boot_res["win_rate_ci_upper"],
                "confidence_level": inf_config.confidence_level,
                "estimation_method": "STATIONARY_BOOTSTRAP",
                "assumptions_disclosure": "Politis & Romano (1994) block bootstrap. Preserves temporal dependence and streak clustering (Recommended under autocorrelation).",
            },
        ]

        vis_package = VisualizationDataPackage(
            equity_curve=eq_curve,
            drawdown_curve=dd_curve,
            return_distribution=ret_hist,
            rolling_performance=roll_perf,
            confidence_intervals=ci_reports,
            win_loss_summary=win_loss_sum,
        )

        return StatisticalAnalysisReport(
            provenance=prov,
            inference_config=inf_config,
            annualization_config=ann_config,
            cost_decomposition=cost_decomp,
            core_metrics=core_mets,
            risk_adjusted_metrics=risk_mets,
            statistical_inference=stat_inf,
            sample_size_diagnostics=sample_diag,
            visualization=vis_package,
            warnings=warnings,
        )

    def analyze_pnls(
        self,
        pnls: List[float],
        dataset_id: str = "synthetic_pnls_test",
        annualization_config: Optional[AnnualizationConfig] = None,
        inference_config: Optional[StatisticalInferenceConfig] = None,
        initial_capital: float = 100_000.0,
    ) -> StatisticalAnalysisReport:
        """
        Convenience evaluator for arrays of raw PnL numbers (creates minimal synthetic TradeRecords).
        """
        records: List[TradeRecord] = []
        for i, p in enumerate(pnls):
            records.append(TradeRecord(
                trade_id=f"trade_{i}",
                side="BUY" if p >= 0 else "SELL",
                volume_lots=1.0,
                contract_size=100.0,
                entry_time_utc=datetime.now(timezone.utc),
                exit_time_utc=datetime.now(timezone.utc),
                holding_duration_seconds=300.0,
                entry_price=2650.0,
                exit_price=2650.0 + (p / 100.0),
                gross_pnl_usd=float(p),
                spread_cost_usd=0.0,
                commission_usd=0.0,
                slippage_usd=0.0,
                financing_cost_usd=0.0,
                financing_status="ZERO_INTRADAY",
                net_pnl_usd=float(p),
            ))

        return self.analyze_trades(
            trades=records,
            dataset_id=dataset_id,
            annualization_config=annualization_config,
            inference_config=inference_config,
            initial_capital=initial_capital,
        )
