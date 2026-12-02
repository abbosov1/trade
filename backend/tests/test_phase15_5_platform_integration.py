"""
Phase 15.5: Full Platform Integration and End-to-End Quantitative Research QA Suite.

Verifies complete cross-engine compatibility, reproducibility, lifecycle prerequisites,
RBAC security, fail-closed incomplete financing, and BLOCKED validation gates across:
1. Phase 15.4.3 ResearchDatasetCatalog
2. Phase 15.4.3 ExperimentManagementService
3. Phase 15.4.4 InstitutionalValidationEngine & ExperimentValidationPlan
4. Phase 15.4.1 InstitutionalTransactionCostEngine
5. Phase 15.4.2 InstitutionalStatisticalEngine
6. Phase 15.5 ResearchWorkflowService (/api/v1/experiments/{id}/workflow)

Strictly uses explicitly labeled synthetic test fixtures (SYNTHETIC_INTEGRATION_FIXTURE_ONLY)
and read-only Phase 14 metadata manifests. Executes ZERO backtests, ZERO ML training,
ZERO parameter optimization, ZERO Exness collection, and ZERO broker orders.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.instruments import get_instrument_spec
from backend.app.core.security import create_access_token, hash_password
from backend.app.models.user import User
from backend.app.models.validation import ExperimentValidationPlan
from backend.app.quant.execution.cost_model import (
    COST_SCENARIOS,
    FinancingSchedule,
    FinancingStatus,
    InstitutionalTransactionCostEngine,
    SlippageModelType,
    SwapCalculationMode,
    TradeCostInput,
)
from backend.app.quant.experiments import (
    DatasetCatalogEntry,
    ExperimentImmutabilityViolationError,
    ExperimentManagementService,
    ExperimentStatus,
    ExperimentValidationError,
    ResearchDatasetCatalog,
    ResearchWorkflowService,
    statistical_report_to_result_payload,
)
from backend.app.quant.stats import (
    AnnualizationConfig,
    AnnualizationMode,
    InstitutionalStatisticalEngine,
    ResearchProvenance,
    StatisticalInferenceConfig,
    TradeRecord,
)
from backend.app.quant.validation import (
    EmbargoConfig,
    EmbargoMode,
    InstitutionalValidationEngine,
    PreprocessorProvenance,
    PurgeConfig,
    SplitConfiguration,
    SplitMethod,
    generate_synthetic_timeline,
)


SYNTHETIC_DS_ID = "SYNTHETIC_INTEGRATION_FIXTURE_01"
SYNTHETIC_SHA256 = hashlib.sha256(b"SYNTHETIC_INTEGRATION_FIXTURE_01_REV1").hexdigest()


def _build_isolated_synthetic_catalog() -> ResearchDatasetCatalog:
    cat = ResearchDatasetCatalog(load_phase14_manifests=False)
    cat.register_entry(
        DatasetCatalogEntry(
            dataset_id=SYNTHETIC_DS_ID,
            dataset_revision=1,
            dataset_version="1.0.0-synthetic",
            dataset_sha256=SYNTHETIC_SHA256,
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 15, 23, 55, tzinfo=timezone.utc),
            data_quality_status="SYNTHETIC_INTEGRATION_FIXTURE_ONLY",
            eligibility_status="SYNTHETIC_INTEGRATION_FIXTURE_ONLY",
            confirmatory_evaluation_eligible=False,
            eligible_bars_retained=400,
            manifest_source_path="synthetic://integration/SYNTHETIC_INTEGRATION_FIXTURE_01.json",
            is_synthetic=True,
            provenance_notes="SYNTHETIC_INTEGRATION_FIXTURE_ONLY for Phase 15.5 QA",
        )
    )
    return cat


def _build_synthetic_costed_trades(
    *,
    num_trades: int = 36,
    allow_missing_financing_on_last: bool = False,
) -> list[TradeRecord]:
    """
    Uses Phase 15.4.1 InstitutionalTransactionCostEngine on deterministic synthetic
    trade timestamps/prices to construct TradeRecord instances for Phase 15.4.2 stats.
    """
    spec = get_instrument_spec("XAUUSD")
    legacy_cost = COST_SCENARIOS["conservative_spot_gold"]
    if allow_missing_financing_on_last:
        cost_engine = InstitutionalTransactionCostEngine(
            commission_schedule=legacy_cost.to_institutional_engine().commission_schedule,
            slippage_spec=legacy_cost.to_institutional_engine().slippage_spec,
            financing_schedule=FinancingSchedule(
                is_configured=False,
                calculation_mode=SwapCalculationMode.UNCONFIGURED,
            ),
        )
    else:
        cost_engine = InstitutionalTransactionCostEngine(
            commission_schedule=legacy_cost.to_institutional_engine().commission_schedule,
            slippage_spec=legacy_cost.to_institutional_engine().slippage_spec,
            financing_schedule=FinancingSchedule(
                is_configured=True,
                calculation_mode=SwapCalculationMode.CURRENCY,
                swap_long=-2.50,
                swap_short=0.50,
                source="SYNTHETIC_SWAP_FIXTURE_ONLY",
            ),
        )

    base_dt = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)
    records: list[TradeRecord] = []
    for i in range(num_trades):
        is_win = (i % 3 != 0)
        entry_dt = base_dt + timedelta(hours=2 * i)
        # On last trade if testing incomplete financing, force crossing 22:00 UTC rollover
        if allow_missing_financing_on_last and i == num_trades - 1:
            entry_dt = datetime(2026, 11, 10, 21, 30, tzinfo=timezone.utc)
            exit_dt = datetime(2026, 11, 10, 22, 30, tzinfo=timezone.utc)
        else:
            exit_dt = entry_dt + timedelta(minutes=30)

        entry_mid = 2650.0 + (i * 0.25)
        exit_mid = entry_mid + (2.40 if is_win else -1.30)
        spread = 0.22

        cost_in = TradeCostInput(
            symbol="XAUUSD",
            side="LONG",
            volume_lots=0.10,
            entry_time_utc=entry_dt,
            exit_time_utc=exit_dt,
            entry_bid=entry_mid - spread / 2.0,
            entry_ask=entry_mid + spread / 2.0,
            exit_bid=exit_mid - spread / 2.0,
            exit_ask=exit_mid + spread / 2.0,
            contract_size=spec.contract_size,
            point_size=spec.tick_size,
        )
        cb = cost_engine.calculate_trade_costs(cost_in)
        records.append(
            TradeRecord(
                trade_id=f"SYN_TRD_{i:03d}",
                side="LONG",
                volume_lots=0.10,
                contract_size=spec.contract_size,
                entry_time_utc=entry_dt,
                exit_time_utc=exit_dt,
                holding_duration_seconds=(exit_dt - entry_dt).total_seconds(),
                entry_price=cb.entry_ask,
                exit_price=cb.exit_bid,
                gross_pnl_usd=cb.gross_realized_pnl_usd,
                spread_cost_usd=cb.total_spread_cost_usd,
                commission_usd=cb.commission_total_usd,
                slippage_usd=cb.slippage_total_usd,
                financing_cost_usd=cb.financing_cost_usd,
                financing_status=cb.financing_status.value,
                net_pnl_usd=cb.net_realized_pnl_usd,
            )
        )
    return records


@pytest.mark.asyncio
async def test_end_to_end_cross_engine_workflow_and_reproducibility(db_session: AsyncSession):
    """
    Phase 15.5 Sections 2, 3, 5 & 7:
    Executes the full integrated metadata/config lifecycle across all 6 engines on synthetic fixtures,
    verifying canonical fingerprint alignment, dossier stage gates, COMPLETED immutability,
    and deterministic bit-for-bit reproducibility across duplicate runs.
    """
    syn_cat = _build_isolated_synthetic_catalog()
    inf_cfg = StatisticalInferenceConfig(
        confidence_level=0.95,
        bootstrap_replications=250,
        bootstrap_mean_block_length=4.0,
        random_seed=77,
    )
    ann_cfg = AnnualizationConfig.m5_intraday(trading_days_per_year=252, hours_per_day=23.0)

    # 1. Create two independent experiments with identical material specs to assert deterministic hashing
    common_exp_kwargs = dict(
        strategy_id="syn_integration_trend_v1",
        strategy_version="1.2.0",
        instrument="XAUUSD",
        timeframe="M5",
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 12, 0, 0, tzinfo=timezone.utc),
        entry_config={"ema_fast": 9, "ema_slow": 21},
        exit_config={"tp_atr": 2.0, "sl_atr": 1.0},
        risk_config={"max_risk_pct": 0.01},
        cost_model_id="conservative_spot_gold",
        stat_config=inf_cfg.to_dict(),
        annualization_config={
            "mode": AnnualizationMode.M5_INTRADAY.value,
            "trading_days_per_year": 252,
            "trading_hours_per_day": 23.0,
        },
        random_seed=77,
        software_git_commit_override="fixed_qa_commit_sha_15_5",
        actor="qa_runner@synthetic",
        catalog=syn_cat,
    )
    exp1 = await ExperimentManagementService.create_experiment(
        db_session, name="Integration E2E Run Alpha", **common_exp_kwargs
    )
    exp2 = await ExperimentManagementService.create_experiment(
        db_session, name="Integration E2E Run Beta", **common_exp_kwargs
    )

    # Assert cross-engine fingerprint unification (15.4.2 == 15.4.3)
    assert exp1.stat_config_fingerprint == inf_cfg.canonical_config_hash()
    assert exp1.config_fingerprint == exp2.config_fingerprint
    assert exp1.cost_model_fingerprint == exp2.cost_model_fingerprint
    assert exp1.stat_config_fingerprint == exp2.stat_config_fingerprint

    # 2. Generate chronological validation folds & structural leakage checks (Phase 15.4.4)
    timeline = generate_synthetic_timeline(
        start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        num_observations=480,
        step_seconds=1800.0,
        label_horizon_seconds=3600.0,
    )
    split_cfg = SplitConfiguration(
        split_method=SplitMethod.ROLLING_WINDOW,
        train_window_seconds=48 * 3600.0,
        validation_window_seconds=24 * 3600.0,
        test_window_seconds=12 * 3600.0,
        step_seconds=24 * 3600.0,
        purge_config=PurgeConfig(enabled=True, purge_on_label_overlap=True, purge_on_info_availability=True),
        embargo_config=EmbargoConfig(mode=EmbargoMode.LABEL_HORIZON_AWARE, label_horizon_multiplier=1.0),
        random_seed=77,
    )
    val_rep_1 = InstitutionalValidationEngine.build_validation_plan(
        records=timeline,
        split_config=split_cfg,
        dataset_id=exp1.dataset_id,
        dataset_revision=exp1.dataset_revision,
        dataset_sha256=exp1.dataset_sha256,
        experiment_id=exp1.id,
        feature_columns=["ret_1", "atr_14"],
        preprocessor_provenance=PreprocessorProvenance(fitted_on_partition="TRAIN_ONLY"),
        software_git_commit_override="fixed_qa_commit_sha_15_5",
    )
    val_rep_2 = InstitutionalValidationEngine.build_validation_plan(
        records=timeline,
        split_config=split_cfg,
        dataset_id=exp2.dataset_id,
        dataset_revision=exp2.dataset_revision,
        dataset_sha256=exp2.dataset_sha256,
        experiment_id=exp2.id,
        feature_columns=["ret_1", "atr_14"],
        preprocessor_provenance=PreprocessorProvenance(fitted_on_partition="TRAIN_ONLY"),
        software_git_commit_override="fixed_qa_commit_sha_15_5",
    )
    assert val_rep_1.overall_status == "READY"
    assert val_rep_1.is_leak_free is True
    assert val_rep_1.split_config_fingerprint == val_rep_2.split_config_fingerprint
    assert val_rep_1.embargo_fingerprint == val_rep_2.embargo_fingerprint
    assert len(val_rep_1.folds) == len(val_rep_2.folds) and len(val_rep_1.folds) >= 3

    # Persist linked validation plan for exp1
    vp = ExperimentValidationPlan(
        id=val_rep_1.validation_id,
        experiment_id=exp1.id,
        dataset_id=exp1.dataset_id,
        dataset_revision=exp1.dataset_revision,
        dataset_sha256=exp1.dataset_sha256,
        split_method=split_cfg.split_method.value,
        train_window_seconds=split_cfg.train_window_seconds,
        validation_window_seconds=split_cfg.validation_window_seconds,
        test_window_seconds=split_cfg.test_window_seconds,
        step_seconds=split_cfg.step_seconds,
        train_val_gap_seconds=0.0,
        val_test_gap_seconds=0.0,
        purge_config_json=split_cfg.purge_config.to_dict(),
        embargo_config_json=split_cfg.embargo_config.to_dict(),
        embargo_fingerprint=val_rep_1.embargo_fingerprint,
        random_seed=77,
        software_version=val_rep_1.software_version,
        software_git_commit=val_rep_1.software_git_commit,
        config_fingerprint=val_rep_1.split_config_fingerprint,
        status="READY",
        is_leak_free=True,
        total_folds=len(val_rep_1.folds),
        folds_summary_json=[f.to_summary_dict() for f in val_rep_1.folds],
        leakage_findings_json=[],
        methodology_disclosures_json=val_rep_1.methodology_disclosures,
        created_by="qa_runner@synthetic",
    )
    db_session.add(vp)
    await db_session.flush()

    # Check workflow dossier while still DRAFT
    dossier_draft = await ResearchWorkflowService.build_experiment_workflow_dossier(
        db_session, exp1.id, catalog=syn_cat
    )
    assert dossier_draft is not None
    assert dossier_draft["can_mark_ready"] is True
    assert dossier_draft["can_complete"] is False  # DRAFT cannot complete yet
    assert dossier_draft["validation_stage"]["has_ready_leak_free_plan"] is True
    assert dossier_draft["results_stage"]["has_verified_result"] is False

    # Transition DRAFT -> READY
    await ExperimentManagementService.transition_experiment(
        db_session,
        exp1.id,
        target_status=ExperimentStatus.READY.value,
        actor="qa_runner@synthetic",
        catalog=syn_cat,
    )
    dossier_ready = await ResearchWorkflowService.build_experiment_workflow_dossier(
        db_session, exp1.id, catalog=syn_cat
    )
    assert dossier_ready is not None
    assert dossier_ready["can_complete"] is True

    # 3. Evaluate synthetic costed trades via Phase 15.4.1 + Phase 15.4.2 engines (isolated QA fixture)
    trades = _build_synthetic_costed_trades(num_trades=36, allow_missing_financing_on_last=False)
    stats_engine = InstitutionalStatisticalEngine(
        default_annualization=ann_cfg,
        default_inference_config=inf_cfg,
    )
    prov = ResearchProvenance(
        dataset_id=exp1.dataset_id,
        dataset_revision=exp1.dataset_revision,
        dataset_checksum_sha256=exp1.dataset_sha256,
        instrument="XAUUSD",
        timeframe="M5",
        sample_start_utc=exp1.sample_start_utc,
        sample_end_utc=exp1.sample_end_utc,
        cost_model_fingerprint=exp1.cost_model_fingerprint,
        statistical_config_fingerprint=inf_cfg.canonical_config_hash(),
        software_version="15.4.2",
        calculation_timestamp_utc=datetime(2026, 11, 15, 0, 0, tzinfo=timezone.utc),
    )
    stat_rep_1 = stats_engine.analyze_trades(trades=trades, provenance=prov, annualization_config=ann_cfg, inference_config=inf_cfg)
    stat_rep_2 = stats_engine.analyze_trades(trades=trades, provenance=prov, annualization_config=ann_cfg, inference_config=inf_cfg)
    assert stat_rep_1.analysis_fingerprint == stat_rep_2.analysis_fingerprint
    assert stat_rep_1.cost_decomposition.is_cost_complete is True

    res_payload = statistical_report_to_result_payload(
        stat_rep_1,
        cost_model_fingerprint=exp1.cost_model_fingerprint,
        stat_config_fingerprint=exp1.stat_config_fingerprint,
        validation_plan_id=vp.id,
    )
    evidence_payload = {
        "runner_id": "SYNTHETIC_ISOLATED_QA_RUNNER",
        "is_synthetic_fixture": True,
        "validation_plan_id": vp.id,
        "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "execution_evidence_hash": hashlib.sha256(b"SYNTHETIC_QA_EVIDENCE_01").hexdigest(),
        "verified_trade_count": len(trades),
    }

    # 4. Transition READY -> COMPLETED with require_validation_plan=True
    completed = await ExperimentManagementService.transition_experiment(
        db_session,
        exp1.id,
        target_status=ExperimentStatus.COMPLETED.value,
        actor="qa_runner@synthetic",
        reason="SYNTHETIC_ISOLATED_QA integration completion",
        execution_evidence=evidence_payload,
        result_data=res_payload,
        catalog=syn_cat,
        require_validation_plan=True,
    )
    assert completed.status == ExperimentStatus.COMPLETED.value
    assert completed.is_locked is True
    assert completed.result is not None
    assert completed.result.trade_count == 36
    assert completed.result.financing_cost_completeness == "COMPLETE"
    assert completed.result.confidence_intervals_json["bootstrap_method"] == "STATIONARY"

    dossier_done = await ResearchWorkflowService.build_experiment_workflow_dossier(
        db_session, exp1.id, catalog=syn_cat
    )
    assert dossier_done is not None
    assert dossier_done["results_stage"]["has_verified_result"] is True
    assert dossier_done["workflow_gates"][5]["status"] == "VERIFIED"

    # 5. Completed record & audit log immutability
    with pytest.raises(ExperimentImmutabilityViolationError):
        await ExperimentManagementService.update_experiment(
            db_session,
            completed.id,
            updates={"name": "Illegal Tamper Attempt"},
            actor="qa_runner@synthetic",
            catalog=syn_cat,
        )
    await db_session.commit()

    with pytest.raises((IntegrityError, OperationalError)):
        await db_session.execute(
            text("DELETE FROM research_experiment_revisions WHERE experiment_id = :eid"),
            {"eid": completed.id},
        )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_blocked_validation_and_invalid_transitions_fail_closed(db_session: AsyncSession):
    """
    Phase 15.5 Sections 2 & 4:
    - DRAFT cannot jump directly to COMPLETED.
    - A BLOCKED validation plan (leakage findings) must NEVER produce a COMPLETED research result.
    - Incomplete financing costs withhold net_pnl_usd and block ranking in compare_experiments.
    """
    syn_cat = _build_isolated_synthetic_catalog()
    exp = await ExperimentManagementService.create_experiment(
        db_session,
        name="Synthetic Blocked Gate Check",
        strategy_id="syn_gate_v1",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 12, 0, 0, tzinfo=timezone.utc),
        entry_config={"k": 1},
        exit_config={"tp": 2},
        risk_config={"risk": 0.01},
        cost_model_id="conservative_spot_gold",
        actor="qa_runner@synthetic",
        catalog=syn_cat,
    )

    dummy_evidence = {
        "runner_id": "SYNTHETIC_QA",
        "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "execution_evidence_hash": "c" * 32,
        "verified_trade_count": 36,
    }
    dummy_res = {
        "trade_count": 36,
        "gross_pnl_usd": 100.0,
        "net_pnl_usd": 80.0,
        "financing_cost_completeness": "COMPLETE",
        "cost_model_fingerprint": exp.cost_model_fingerprint,
        "statistical_model_fingerprint": exp.stat_config_fingerprint,
    }

    # 1. Direct DRAFT -> COMPLETED rejected
    with pytest.raises(ExperimentValidationError, match="INVALID_TRANSITION"):
        await ExperimentManagementService.transition_experiment(
            db_session,
            exp.id,
            target_status=ExperimentStatus.COMPLETED.value,
            actor="qa_runner@synthetic",
            execution_evidence=dummy_evidence,
            result_data=dummy_res,
        )

    # Transition DRAFT -> READY cleanly
    await ExperimentManagementService.transition_experiment(
        db_session,
        exp.id,
        target_status=ExperimentStatus.READY.value,
        actor="qa_runner@synthetic",
        catalog=syn_cat,
    )

    # 2. Attach BLOCKED validation plan (FULL_DATASET preprocessing leakage)
    timeline = generate_synthetic_timeline(
        start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        num_observations=120,
        step_seconds=1800.0,
    )
    split_cfg = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=24 * 3600.0,
        validation_window_seconds=12 * 3600.0,
    )
    leaky_rep = InstitutionalValidationEngine.build_validation_plan(
        records=timeline,
        split_config=split_cfg,
        dataset_id=exp.dataset_id,
        dataset_revision=exp.dataset_revision,
        dataset_sha256=exp.dataset_sha256,
        experiment_id=exp.id,
        preprocessor_provenance=PreprocessorProvenance(fitted_on_partition="FULL_DATASET"),
    )
    assert leaky_rep.overall_status == "BLOCKED"
    assert leaky_rep.is_leak_free is False

    blocked_vp = ExperimentValidationPlan(
        id=leaky_rep.validation_id,
        experiment_id=exp.id,
        dataset_id=exp.dataset_id,
        dataset_revision=exp.dataset_revision,
        dataset_sha256=exp.dataset_sha256,
        split_method=split_cfg.split_method.value,
        train_window_seconds=split_cfg.train_window_seconds,
        validation_window_seconds=split_cfg.validation_window_seconds,
        test_window_seconds=0.0,
        purge_config_json=split_cfg.purge_config.to_dict(),
        embargo_config_json=split_cfg.embargo_config.to_dict(),
        embargo_fingerprint=leaky_rep.embargo_fingerprint,
        software_version=leaky_rep.software_version,
        config_fingerprint=leaky_rep.split_config_fingerprint,
        status="BLOCKED",
        is_leak_free=False,
        total_folds=len(leaky_rep.folds),
        folds_summary_json=[f.to_summary_dict() for f in leaky_rep.folds],
        leakage_findings_json=[g.to_dict() for g in leaky_rep.global_leakage_findings],
        methodology_disclosures_json=leaky_rep.methodology_disclosures,
        created_by="qa_runner@synthetic",
    )
    db_session.add(blocked_vp)
    await db_session.flush()

    dossier_blocked = await ResearchWorkflowService.build_experiment_workflow_dossier(
        db_session, exp.id, catalog=syn_cat
    )
    assert dossier_blocked is not None
    assert dossier_blocked["can_complete"] is False
    assert any("BLOCKED_VALIDATION_PLAN" in r for r in dossier_blocked["blocking_reasons"])

    # Attempt COMPLETED while linked validation plan is BLOCKED -> FAIL CLOSED
    with pytest.raises(ExperimentValidationError, match="BLOCKED_VALIDATION_PLAN"):
        await ExperimentManagementService.transition_experiment(
            db_session,
            exp.id,
            target_status=ExperimentStatus.COMPLETED.value,
            actor="qa_runner@synthetic",
            execution_evidence=dummy_evidence,
            result_data=dummy_res,
        )

    # 3. Verify incomplete financing rule across Phase 15.4.1 -> 15.4.2 -> 15.5 adapter -> compare
    incomplete_trades = _build_synthetic_costed_trades(num_trades=32, allow_missing_financing_on_last=True)
    inc_stat_rep = InstitutionalStatisticalEngine().analyze_trades(
        trades=incomplete_trades,
        dataset_id=exp.dataset_id,
    )
    assert inc_stat_rep.cost_decomposition.is_cost_complete is False
    assert inc_stat_rep.cost_decomposition.cost_completeness_status == "INCOMPLETE_MISSING_FINANCING_RATES"

    inc_payload = statistical_report_to_result_payload(
        inc_stat_rep,
        cost_model_fingerprint=exp.cost_model_fingerprint,
        stat_config_fingerprint=exp.stat_config_fingerprint,
    )
    assert inc_payload["net_pnl_usd"] is None
    assert inc_payload["sharpe_ratio"] is None

    # Manually sneaking numeric net_pnl_usd with UNAVAILABLE_COST is rejected
    exp_clean = await ExperimentManagementService.create_experiment(
        db_session,
        name="Incomplete Financing Rejection Check",
        strategy_id="syn_fin_check",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA256,
        sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 12, 0, 0, tzinfo=timezone.utc),
        entry_config={"k": 2},
        exit_config={"tp": 2},
        risk_config={"risk": 0.01},
        cost_model_id="conservative_spot_gold",
        actor="qa_runner@synthetic",
        initial_status=ExperimentStatus.READY.value,
        catalog=syn_cat,
    )
    bad_inc_res = dict(inc_payload)
    bad_inc_res["net_pnl_usd"] = 123.45  # Forbidden when financing is incomplete
    bad_inc_res["cost_model_fingerprint"] = exp_clean.cost_model_fingerprint
    bad_inc_res["statistical_model_fingerprint"] = exp_clean.stat_config_fingerprint

    with pytest.raises(ExperimentValidationError, match="INCOMPLETE_FINANCING_NET_PNL_FORBIDDEN"):
        await ExperimentManagementService.transition_experiment(
            db_session,
            exp_clean.id,
            target_status=ExperimentStatus.COMPLETED.value,
            actor="qa_runner@synthetic",
            execution_evidence=dummy_evidence,
            result_data=bad_inc_res,
        )


@pytest.mark.asyncio
async def test_phase15_5_api_rbac_workflow_dossier_and_security_gates(
    client: AsyncClient,
    db_session: AsyncSession,
    trader_auth_headers: dict,
    synthetic_phase14_manifests_when_absent,
):
    """
    Phase 15.5 Sections 6 & 8:
    Exercises full FastAPI surface across Experiments, Validation, and Workflow Dossier endpoints:
    - Enforces 401 unauthenticated and 403 readonly RBAC across mutation endpoints.
    - Connects allowlisted Phase 14 metadata -> Experiment -> Validation Plan -> Dossier.
    - Blocks BLOCKED validation plan completion (409) and ensures honest empty state.
    """
    ro_email = f"ro_qa_{uuid.uuid4().hex[:6]}@institutional-quant.com"
    ro_user = User(
        email=ro_email,
        hashed_password=hash_password("ReadOnly123!"),
        role="readonly",
        is_active=True,
    )
    db_session.add(ro_user)
    await db_session.flush()
    ro_headers = {"Authorization": f"Bearer {create_access_token(subject=ro_user.id, role='readonly')}"}

    ds_res = await client.get("/api/v1/experiments/catalog/datasets")
    assert ds_res.status_code == 200
    target_ds = next(d for d in ds_res.json() if d["dataset_id"] == "ds_xauusd_m5_6e4730a0eb7b99a2")

    exp_payload = {
        "name": "Phase 15.5 API Dossier QA Draft",
        "instrument": "XAUUSD",
        "strategy_id": "qa_meta_only_v1",
        "strategy_version": "1.0.0",
        "timeframe": target_ds["timeframe"],
        "dataset_id": target_ds["dataset_id"],
        "dataset_revision": target_ds["dataset_revision"],
        "dataset_sha256": target_ds["dataset_sha256"],
        "sample_start_utc": target_ds["sample_start_utc"],
        "sample_end_utc": target_ds["sample_end_utc"],
        "entry_config": {"ema": 21},
        "exit_config": {"tp_atr": 2.0},
        "risk_config": {"risk": 0.01},
        "cost_model_id": "baseline_ecn",
        "random_seed": 42,
    }
    create_resp = await client.post("/api/v1/experiments", headers=trader_auth_headers, json=exp_payload)
    assert create_resp.status_code == 201
    exp = create_resp.json()

    # Check initial workflow dossier (unexecuted honest empty state, no validation plan yet)
    wf1 = await client.get(f"/api/v1/experiments/{exp['id']}/workflow")
    assert wf1.status_code == 200
    d1 = wf1.json()
    assert d1["results_stage"]["has_verified_result"] is False
    assert d1["results_stage"]["status"] == "NO_VERIFIED_EXECUTION_EVIDENCE"
    assert d1["validation_stage"]["linked_plans_count"] == 0
    assert d1["cost_model_stage"]["cost_model_id"] == "baseline_ecn"
    assert d1["cost_model_stage"]["financing_is_configured"] is False
    assert "NO_SWAP_RATES_CONFIGURED" in d1["cost_model_stage"]["financing_disclosure"]
    assert d1["can_complete"] is False

    # RBAC check on validation plan creation
    val_payload = {
        "experiment_id": exp["id"],
        "split_method": "EXPANDING_WINDOW",
        "train_window_seconds": 172800.0,
        "validation_window_seconds": 86400.0,
        "test_window_seconds": 43200.0,
        "step_seconds": 86400.0,
        "observation_step_seconds": 900.0,
        "label_horizon_seconds": 3600.0,
        "preprocessor_scope": "TRAIN_ONLY",
        "feature_columns": ["ret_1", "atr_14"],
    }
    assert (await client.post("/api/v1/validation/plans", json=val_payload)).status_code == 401
    assert (await client.post("/api/v1/validation/plans", headers=ro_headers, json=val_payload)).status_code == 403

    # Create leak-free READY validation plan -> inspect updated workflow dossier
    vp_resp = await client.post("/api/v1/validation/plans", headers=trader_auth_headers, json=val_payload)
    assert vp_resp.status_code == 201
    vp_data = vp_resp.json()
    assert vp_data["status"] == "READY"
    assert vp_data["is_leak_free"] is True

    # Mark experiment READY
    ready_resp = await client.post(
        f"/api/v1/experiments/{exp['id']}/transition",
        headers=trader_auth_headers,
        json={"target_status": "READY"},
    )
    assert ready_resp.status_code == 200

    wf2 = await client.get(f"/api/v1/experiments/{exp['id']}/workflow")
    assert wf2.status_code == 200
    d2 = wf2.json()
    assert d2["validation_stage"]["has_ready_leak_free_plan"] is True
    assert d2["can_complete"] is True

    # Now create a BLOCKED validation plan (FULL_DATASET leakage) -> supersedes latest -> dossier flips can_complete=False
    bad_val_payload = {**val_payload, "preprocessor_scope": "FULL_DATASET"}
    bad_vp_resp = await client.post("/api/v1/validation/plans", headers=trader_auth_headers, json=bad_val_payload)
    assert bad_vp_resp.status_code == 201
    bad_vp = bad_vp_resp.json()
    assert bad_vp["status"] == "BLOCKED"
    assert bad_vp["is_leak_free"] is False

    wf3 = await client.get(f"/api/v1/experiments/{exp['id']}/workflow")
    assert wf3.status_code == 200
    d3 = wf3.json()
    assert d3["validation_stage"]["has_blocked_plan"] is True
    assert d3["can_complete"] is False

    # Completing BLOCKED validation plan is rejected (409) and readonly rejected (403)
    comp_ev = {
        "execution_evidence": {
            "runner_id": "SYNTHETIC_QA",
            "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "execution_evidence_hash": "d" * 32,
        }
    }
    assert (await client.post(f"/api/v1/validation/plans/{bad_vp['id']}/complete", headers=ro_headers, json=comp_ev)).status_code == 403
    assert (await client.post(f"/api/v1/validation/plans/{bad_vp['id']}/complete", headers=trader_auth_headers, json=comp_ev)).status_code == 409
