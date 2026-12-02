"""
Phase 15.5: End-to-End Quantitative Research Workflow Orchestrator & Audit Dossier.

Connects without duplicating core calculation logic:
1. Phase 15.4.3 ResearchDatasetCatalog (dataset allowlist & SHA-256 provenance).
2. Phase 15.4.3 ExperimentManagementService (experiment configuration & fingerprints).
3. Phase 15.4.4 InstitutionalValidationEngine & ExperimentValidationPlan (folds & leakage audit).
4. Phase 15.4.1 InstitutionalTransactionCostEngine / resolve_cost_model_profile (cost & financing assumptions).
5. Phase 15.4.2 InstitutionalStatisticalEngine & StatisticalAnalysisReport (inference uncertainty & cost layers).
6. Results & Execution Evidence schema validation with fail-closed BLOCKED / incomplete-financing controls.

Strict Boundaries:
- Does NOT run strategy backtesting, ML training, parameter optimization, or broker execution.
- All end-to-end execution verification uses explicitly labeled synthetic test fixtures only.
"""

from typing import Any, Dict, List, Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.experiment import ResearchExperiment
from backend.app.models.validation import ExperimentValidationPlan
from backend.app.quant.experiments.dataset_catalog import (
    ResearchDatasetCatalog,
    get_default_dataset_catalog,
)
from backend.app.quant.experiments.manager import (
    ExperimentManagementService,
    ExperimentStatus,
    resolve_cost_model_profile,
)
from backend.app.quant.experiments.provenance import sanitize_json_payload
from backend.app.quant.stats.schemas import StatisticalAnalysisReport
from backend.app.quant.validation.leakage_detector import STANDARD_METHODOLOGY_DISCLOSURES


def statistical_report_to_result_payload(
    report: StatisticalAnalysisReport,
    *,
    cost_model_fingerprint: str,
    stat_config_fingerprint: str,
    validation_plan_id: Optional[str] = None,
    validation_status: str = "VERIFIED_LEAK_FREE",
) -> Dict[str, Any]:
    """
    Canonical Phase 15.4.2 -> Phase 15.4.3/15.5 results schema adapter.
    Strictly preserves fail-closed incomplete-financing semantics (net_pnl_usd=None)
    and full time-series uncertainty diagnostics (HAC CI, Stationary Bootstrap CI, N_eff).
    """
    core = report.core_metrics
    risk = report.risk_adjusted_metrics
    inf = report.statistical_inference
    diag = report.sample_size_diagnostics
    decomp = report.cost_decomposition

    if decomp.is_cost_complete:
        total_costs: Optional[float] = round(
            float(decomp.total_spread_cost_usd)
            + float(decomp.total_commission_usd)
            + float(decomp.total_slippage_usd)
            + float(decomp.total_financing_cost_usd or 0.0),
            2,
        )
        net_pnl = core.net_pnl_usd
    else:
        total_costs = None
        net_pnl = None

    confidence_intervals = {
        "confidence_level": report.inference_config.confidence_level,
        "hac_ci_95": [inf.hac_ci_lower, inf.hac_ci_upper],
        "hac_t_statistic": inf.hac_t_statistic,
        "hac_p_value_two_sided": inf.hac_p_value_two_sided,
        "newey_west_lags_used": inf.newey_west_lags_used,
        "bootstrap_method": inf.bootstrap_method,
        "bootstrap_replications": inf.bootstrap_replications,
        "bootstrap_expectancy_ci": [inf.bootstrap_expectancy_ci_lower, inf.bootstrap_expectancy_ci_upper],
        "bootstrap_sharpe_ci": [inf.bootstrap_sharpe_ci_lower, inf.bootstrap_sharpe_ci_upper],
        "bootstrap_win_rate_ci": [inf.win_rate_ci_lower if inf.bootstrap_win_rate_ci_lower is None else inf.bootstrap_win_rate_ci_lower, inf.bootstrap_win_rate_ci_upper],
        "wilson_score_win_rate_ci": [inf.win_rate_ci_lower, inf.win_rate_ci_upper],
        "sample_adequacy_rating": diag.sample_adequacy_rating.value,
        "first_order_autocorrelation": round(diag.first_order_autocorrelation, 4),
        "effective_sample_size_spectral": round(diag.effective_sample_size_spectral, 2),
        "statistical_report_fingerprint": report.analysis_fingerprint,
        "warnings": list(report.warnings),
    }

    return sanitize_json_payload({
        "gross_pnl_usd": core.gross_pnl_usd,
        "net_pnl_usd": net_pnl,
        "expectancy_usd": core.expectancy_per_trade_usd if decomp.is_cost_complete else None,
        "profit_factor": core.profit_factor if decomp.is_cost_complete else None,
        "profit_factor_status": core.profit_factor_status,
        "win_rate": core.win_rate,
        "max_drawdown_usd": core.max_drawdown_usd,
        "max_drawdown_pct": core.max_drawdown_pct,
        "sharpe_ratio": risk.annualized_sharpe_ratio if decomp.is_cost_complete else None,
        "sortino_ratio": risk.annualized_sortino_ratio if decomp.is_cost_complete else None,
        "calmar_ratio": risk.calmar_ratio if decomp.is_cost_complete else None,
        "confidence_intervals_json": confidence_intervals,
        "effective_sample_size": round(diag.effective_sample_size_neff, 2),
        "trade_count": core.total_trades,
        "total_transaction_costs_usd": total_costs,
        "financing_cost_completeness": decomp.cost_completeness_status,
        "validation_status": validation_status,
        "validation_plan_id": validation_plan_id,
        "cost_model_fingerprint": cost_model_fingerprint,
        "statistical_model_fingerprint": stat_config_fingerprint,
    })


class ResearchWorkflowService:
    """
    Centralized Phase 15.5 coordinator providing unified end-to-end provenance, validation,
    cost-model, statistical configuration, and readiness gating for quantitative experiments.
    """

    @classmethod
    async def build_experiment_workflow_dossier(
        cls,
        db: AsyncSession,
        experiment_id: str,
        *,
        catalog: Optional[ResearchDatasetCatalog] = None,
    ) -> Optional[Dict[str, Any]]:
        exp: Optional[ResearchExperiment] = await ExperimentManagementService.get_experiment(db, experiment_id)
        if exp is None:
            return None

        # 1. Dataset Metadata & Provenance
        cat = catalog or get_default_dataset_catalog()
        prov_status = str(exp.provenance_validation_status or "UNKNOWN")
        prov_checks = dict(exp.provenance_checks_json or {})
        catalog_entry = cat.get_entry(exp.dataset_id, exp.dataset_revision)
        confirmatory_eligible = (
            catalog_entry.confirmatory_evaluation_eligible
            if catalog_entry is not None
            else bool(prov_checks.get("confirmatory_evaluation_eligible", False))
        )

        # 2. Linked Validation Plans & Leakage Findings (Phase 15.4.4)
        vp_stmt = (
            select(ExperimentValidationPlan)
            .where(ExperimentValidationPlan.experiment_id == exp.id)
            .order_by(ExperimentValidationPlan.created_at_utc.desc())
        )
        plans = list((await db.execute(vp_stmt)).scalars().all())
        latest_plan = plans[0] if plans else None

        stale_plan = False
        has_blocked_plan = False
        has_ready_plan = False
        if latest_plan is not None:
            stale_plan = (
                latest_plan.dataset_sha256 != exp.dataset_sha256
                or latest_plan.dataset_revision != exp.dataset_revision
            )
            has_blocked_plan = (latest_plan.status == "BLOCKED") or (not latest_plan.is_leak_free)
            has_ready_plan = (
                (not stale_plan)
                and (not has_blocked_plan)
                and latest_plan.status in ("READY", "COMPLETED")
            )

        # 3. Cost-Model Profile (Phase 15.4.1)
        cost_profile = resolve_cost_model_profile(exp.cost_model_id, exp.cost_model_version)
        financing_configured = bool(cost_profile["parameters"].get("financing_is_configured", False))
        financing_disclosure = (
            "Explicit swap rates configured on Transaction Cost Engine."
            if financing_configured
            else "NO_SWAP_RATES_CONFIGURED: Overnight rollover positions fail closed to UNAVAILABLE_COST and withhold net performance."
        )

        # 4. Statistical Configuration & Uncertainty (Phase 15.4.2)
        stat_cfg = dict(exp.stat_config or {})
        ann_cfg = dict(exp.annualization_config or {})

        # 5. Readiness & Gate Prerequisites
        blocking_reasons: List[str] = []
        if prov_status != "PASSED":
            blocking_reasons.append(f"DATASET_PROVENANCE_{prov_status}: Dataset provenance validation has not passed.")
        if latest_plan is None:
            blocking_reasons.append("NO_VALIDATION_PLAN: Link a chronological walk-forward validation plan before running execution.")
        elif has_blocked_plan:
            blocking_reasons.append(f"BLOCKED_VALIDATION_PLAN: Validation plan '{latest_plan.id[:8]}' is BLOCKED due to leakage/chronology violations.")
        elif stale_plan:
            blocking_reasons.append("STALE_VALIDATION_PLAN: Experiment dataset checksum/revision diverged from latest validation plan.")

        can_mark_ready = (prov_status == "PASSED") and (not exp.is_locked) and exp.status in (
            ExperimentStatus.DRAFT.value,
            ExperimentStatus.BLOCKED.value,
        )
        can_complete = (
            (exp.status == ExperimentStatus.READY.value)
            and (not exp.is_locked)
            and (prov_status == "PASSED")
            and has_ready_plan
        )

        workflow_gates = [
            {
                "stage": "dataset_metadata",
                "label": "1. Dataset Metadata & SHA-256 Provenance",
                "status": "PASSED" if prov_status == "PASSED" else "BLOCKED",
                "detail": f"{exp.dataset_id} (Rev {exp.dataset_revision}) · Quality: {exp.data_quality_status}",
            },
            {
                "stage": "experiment_config",
                "label": "2. Experiment Config & Canonical Fingerprint",
                "status": "LOCKED" if exp.is_locked else exp.status,
                "detail": f"{exp.experiment_code} · Rev v{exp.current_revision} · FP {exp.config_fingerprint[:12]}",
            },
            {
                "stage": "validation_plan",
                "label": "3. Chronological Walk-Forward & Leakage Guard",
                "status": (
                    "PENDING"
                    if latest_plan is None
                    else ("BLOCKED" if has_blocked_plan else ("STALE" if stale_plan else latest_plan.status))
                ),
                "detail": (
                    "No linked validation plan yet."
                    if latest_plan is None
                    else f"{latest_plan.split_method} ({latest_plan.total_folds} folds) · Embargo FP {latest_plan.embargo_fingerprint[:10]}"
                ),
            },
            {
                "stage": "cost_model",
                "label": "4. Transaction-Cost & Financing Profile (Phase 15.4.1)",
                "status": "CONFIGURED_WITH_FINANCING_CAVEAT" if not financing_configured else "CONFIGURED",
                "detail": f"{cost_profile['cost_model_id']} v{cost_profile['cost_model_version']} · Friction ${cost_profile['total_friction_per_ounce_usd']:.3f}/oz",
            },
            {
                "stage": "statistical_config",
                "label": "5. Statistical Inference & Uncertainty Spec (Phase 15.4.2)",
                "status": "CONFIGURED",
                "detail": f"CI {int(float(stat_cfg.get('confidence_level', 0.95)) * 100)}% · {stat_cfg.get('bootstrap_method', 'STATIONARY')} ({stat_cfg.get('bootstrap_replications', 1000)} reps) · {ann_cfg.get('mode', 'DAILY_252')}",
            },
            {
                "stage": "execution_results",
                "label": "6. Execution Evidence & Approved Research Result",
                "status": "VERIFIED" if (exp.status == ExperimentStatus.COMPLETED.value and exp.result is not None) else "UNEXECUTED",
                "detail": (
                    f"{exp.result.trade_count} verified trades · Financing: {exp.result.financing_cost_completeness}"
                    if exp.result is not None
                    else "NO VERIFIED EXECUTION EVIDENCE (Backtesting & ML training remain disabled)"
                ),
            },
        ]

        res = exp.result
        return sanitize_json_payload({
            "experiment": {
                "id": exp.id,
                "experiment_code": exp.experiment_code,
                "name": exp.name,
                "status": exp.status,
                "is_locked": exp.is_locked,
                "current_revision": exp.current_revision,
                "config_fingerprint": exp.config_fingerprint,
                "software_git_commit": exp.software_git_commit,
                "software_git_branch": exp.software_git_branch,
                "software_git_dirty": exp.software_git_dirty,
                "random_seed": exp.random_seed,
            },
            "dataset_provenance": {
                "dataset_id": exp.dataset_id,
                "dataset_revision": exp.dataset_revision,
                "dataset_sha256": exp.dataset_sha256,
                "instrument": exp.instrument,
                "timeframe": exp.timeframe,
                "sample_start_utc": exp.sample_start_utc.isoformat(),
                "sample_end_utc": exp.sample_end_utc.isoformat(),
                "data_quality_status": exp.data_quality_status,
                "eligibility_status": exp.eligibility_status,
                "provenance_validation_status": prov_status,
                "confirmatory_evaluation_eligible": confirmatory_eligible,
                "checks": prov_checks.get("checks", {}),
            },
            "validation_stage": {
                "linked_plans_count": len(plans),
                "has_ready_leak_free_plan": has_ready_plan,
                "has_blocked_plan": has_blocked_plan,
                "is_stale": stale_plan,
                "latest_plan": (
                    {
                        "id": latest_plan.id,
                        "split_method": latest_plan.split_method,
                        "status": latest_plan.status,
                        "is_leak_free": latest_plan.is_leak_free,
                        "total_folds": latest_plan.total_folds,
                        "config_fingerprint": latest_plan.config_fingerprint,
                        "embargo_fingerprint": latest_plan.embargo_fingerprint,
                        "leakage_findings": latest_plan.leakage_findings_json,
                        "folds_summary": latest_plan.folds_summary_json,
                        "methodology_disclosures": latest_plan.methodology_disclosures_json,
                    }
                    if latest_plan is not None
                    else None
                ),
                "methodology_disclosures": list(STANDARD_METHODOLOGY_DISCLOSURES),
            },
            "cost_model_stage": {
                **cost_profile,
                "financing_is_configured": financing_configured,
                "financing_disclosure": financing_disclosure,
            },
            "statistical_stage": {
                "stat_config": stat_cfg,
                "stat_config_fingerprint": exp.stat_config_fingerprint,
                "annualization_config": ann_cfg,
                "uncertainty_disclosure": "Statistical estimates assume weak stationarity and non-leakage features; naive IID significance tests are rejected in favor of Newey-West HAC and Stationary Block Bootstrap bounds.",
            },
            "results_stage": (
                {
                    "has_verified_result": True,
                    "gross_pnl_usd": res.gross_pnl_usd,
                    "net_pnl_usd": res.net_pnl_usd,
                    "expectancy_usd": res.expectancy_usd,
                    "profit_factor": res.profit_factor,
                    "profit_factor_status": res.profit_factor_status,
                    "win_rate": res.win_rate,
                    "max_drawdown_usd": res.max_drawdown_usd,
                    "max_drawdown_pct": res.max_drawdown_pct,
                    "sharpe_ratio": res.sharpe_ratio,
                    "sortino_ratio": res.sortino_ratio,
                    "calmar_ratio": res.calmar_ratio,
                    "confidence_intervals_json": res.confidence_intervals_json,
                    "effective_sample_size": res.effective_sample_size,
                    "trade_count": res.trade_count,
                    "total_transaction_costs_usd": res.total_transaction_costs_usd,
                    "financing_cost_completeness": res.financing_cost_completeness,
                    "validation_status": res.validation_status,
                    "execution_evidence_hash": res.execution_evidence_hash,
                }
                if res is not None
                else {
                    "has_verified_result": False,
                    "status": "NO_VERIFIED_EXECUTION_EVIDENCE",
                    "disclosure": "No backtests, ML training, or simulated execution runs have populated verified trade results for this experiment.",
                }
            ),
            "workflow_gates": workflow_gates,
            "can_mark_ready": can_mark_ready,
            "can_complete": can_complete,
            "blocking_reasons": blocking_reasons,
        })
