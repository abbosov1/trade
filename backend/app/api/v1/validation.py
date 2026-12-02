"""
Phase 15.4.4: Walk-Forward Validation & Leakage Prevention API Endpoints.

Provides:
- Read-only structural fold timeline & leakage preview on synthetic schedules (no Parquet reads, no metrics).
- Persistent ExperimentValidationPlan creation bound to Phase 15.4.3 ResearchExperiment records.
- Strict BLOCKED classification on structural leakage or provenance violations.
- Verified execution evidence requirement before marking any plan COMPLETED.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_role
from backend.app.models.validation import ExperimentValidationPlan
from backend.app.models.user import User
from backend.app.quant.experiments.dataset_catalog import get_default_dataset_catalog
from backend.app.quant.experiments.manager import ExperimentManagementService
from backend.app.quant.experiments.provenance import DatasetSecurityError, sanitize_json_payload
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
from backend.app.schemas.validation import (
    ValidationPlanCompleteRequest,
    ValidationPlanCreateRequest,
    ValidationPlanPreviewRequest,
    ValidationPlanResponse,
)

router = APIRouter(prefix="/validation", tags=["Phase 15.4.4 Walk-Forward Validation"])


def _to_plan_response(plan: ExperimentValidationPlan) -> ValidationPlanResponse:
    return ValidationPlanResponse(
        id=plan.id,
        experiment_id=plan.experiment_id,
        dataset_id=plan.dataset_id,
        dataset_revision=plan.dataset_revision,
        dataset_sha256=plan.dataset_sha256,
        split_method=plan.split_method,
        train_window_seconds=plan.train_window_seconds,
        validation_window_seconds=plan.validation_window_seconds,
        test_window_seconds=plan.test_window_seconds,
        step_seconds=plan.step_seconds,
        train_val_gap_seconds=plan.train_val_gap_seconds,
        val_test_gap_seconds=plan.val_test_gap_seconds,
        purge_config_json=plan.purge_config_json,
        embargo_config_json=plan.embargo_config_json,
        embargo_fingerprint=plan.embargo_fingerprint,
        random_seed=plan.random_seed,
        software_version=plan.software_version,
        software_git_commit=plan.software_git_commit,
        config_fingerprint=plan.config_fingerprint,
        status=plan.status,
        is_leak_free=plan.is_leak_free,
        total_folds=plan.total_folds,
        folds_summary_json=plan.folds_summary_json,
        leakage_findings_json=plan.leakage_findings_json,
        methodology_disclosures_json=plan.methodology_disclosures_json,
        execution_evidence_json=plan.execution_evidence_json,
        created_by=plan.created_by,
        created_at_utc=plan.created_at_utc,
        updated_at_utc=plan.updated_at_utc,
    )


def _build_split_config(
    *,
    split_method: str,
    train_window_seconds: float,
    validation_window_seconds: float,
    test_window_seconds: float,
    step_seconds: Optional[float],
    train_val_gap_seconds: float,
    val_test_gap_seconds: float,
    max_folds: Optional[int],
    shuffle: bool,
    purge_payload: Any,
    embargo_payload: Any,
    random_seed: Optional[int],
) -> SplitConfiguration:
    try:
        sm = SplitMethod(split_method.upper())
        em = EmbargoMode(embargo_payload.mode.upper())
        purge_cfg = PurgeConfig(
            enabled=purge_payload.enabled,
            purge_on_label_overlap=purge_payload.purge_on_label_overlap,
            purge_on_info_availability=purge_payload.purge_on_info_availability,
            safety_margin_seconds=purge_payload.safety_margin_seconds,
        )
        embargo_cfg = EmbargoConfig(
            mode=em,
            embargo_duration_seconds=embargo_payload.embargo_duration_seconds,
            embargo_observations=embargo_payload.embargo_observations,
            label_horizon_multiplier=embargo_payload.label_horizon_multiplier,
            justification=embargo_payload.justification,
        )
        return SplitConfiguration(
            split_method=sm,
            train_window_seconds=train_window_seconds,
            validation_window_seconds=validation_window_seconds,
            test_window_seconds=test_window_seconds,
            step_seconds=step_seconds,
            train_val_gap_seconds=train_val_gap_seconds,
            val_test_gap_seconds=val_test_gap_seconds,
            max_folds=max_folds,
            shuffle=shuffle,
            purge_config=purge_cfg,
            embargo_config=embargo_cfg,
            random_seed=random_seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/plans", response_model=List[ValidationPlanResponse])
async def list_validation_plans(
    experiment_id: Optional[str] = Query(default=None),
    plan_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Lists registered chronological walk-forward validation plans."""
    stmt = select(ExperimentValidationPlan).order_by(ExperimentValidationPlan.created_at_utc.desc()).limit(limit)
    if experiment_id:
        stmt = stmt.where(ExperimentValidationPlan.experiment_id == experiment_id)
    if plan_status:
        stmt = stmt.where(ExperimentValidationPlan.status == plan_status.upper())
    rows = (await db.execute(stmt)).scalars().all()
    return [_to_plan_response(r) for r in rows]


@router.get("/plans/{plan_id}", response_model=ValidationPlanResponse)
async def get_validation_plan(
    plan_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieves full details of a validation plan."""
    stmt = select(ExperimentValidationPlan).where(ExperimentValidationPlan.id == plan_id)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Validation plan not found")
    return _to_plan_response(row)


@router.post("/plans/preview-synthetic")
async def preview_synthetic_validation_plan(req: ValidationPlanPreviewRequest):
    """
    Generates a read-only structural fold timeline preview from a synthetic observation schedule.
    Does NOT touch protected files, does NOT train models, and does NOT generate performance metrics.
    """
    start_dt = req.sample_start_utc if req.sample_start_utc.tzinfo else req.sample_start_utc.replace(tzinfo=timezone.utc)
    end_dt = req.sample_end_utc if req.sample_end_utc.tzinfo else req.sample_end_utc.replace(tzinfo=timezone.utc)
    total_sec = (end_dt - start_dt).total_seconds()
    if total_sec <= 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="sample_end_utc must exceed sample_start_utc")

    num_obs = min(5000, max(1, int(total_sec / req.observation_step_seconds)))
    records = generate_synthetic_timeline(
        start_utc=start_dt,
        num_observations=num_obs,
        step_seconds=req.observation_step_seconds,
        label_horizon_seconds=req.label_horizon_seconds,
    )

    split_cfg = _build_split_config(
        split_method=req.split_method,
        train_window_seconds=req.train_window_seconds,
        validation_window_seconds=req.validation_window_seconds,
        test_window_seconds=req.test_window_seconds,
        step_seconds=req.step_seconds,
        train_val_gap_seconds=req.train_val_gap_seconds,
        val_test_gap_seconds=req.val_test_gap_seconds,
        max_folds=req.max_folds,
        shuffle=req.shuffle,
        purge_payload=req.purge_config,
        embargo_payload=req.embargo_config,
        random_seed=req.random_seed,
    )

    prep_prov = PreprocessorProvenance(fitted_on_partition=req.preprocessor_scope)
    report = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=split_cfg,
        dataset_id=req.dataset_id,
        dataset_revision=req.dataset_revision,
        dataset_sha256=req.dataset_sha256,
        feature_columns=req.feature_columns,
        preprocessor_provenance=prep_prov,
    )
    out = report.to_dict()
    out["is_synthetic_schedule_preview"] = True
    return out


@router.post("/plans", response_model=ValidationPlanResponse, status_code=status.HTTP_201_CREATED)
async def create_validation_plan(
    req: ValidationPlanCreateRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """
    Creates and binds a chronological validation plan to an existing Phase 15.4.3 ResearchExperiment.
    Enforces dataset provenance allowlist validation and structural leakage checks.
    Plans with detected leakage or provenance errors are marked BLOCKED.
    """
    exp = await ExperimentManagementService.get_experiment(db, req.experiment_id)
    if not exp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experiment not found")

    # Re-verify dataset provenance against explicit Phase 14 allowlist
    try:
        cat = get_default_dataset_catalog()
        prov = cat.validate_dataset_provenance(
            dataset_id=exp.dataset_id,
            dataset_revision=exp.dataset_revision,
            dataset_sha256=exp.dataset_sha256,
            instrument=exp.instrument,
            timeframe=exp.timeframe,
            sample_start_utc=exp.sample_start_utc,
            sample_end_utc=exp.sample_end_utc,
        )
    except DatasetSecurityError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

    split_cfg = _build_split_config(
        split_method=req.split_method,
        train_window_seconds=req.train_window_seconds,
        validation_window_seconds=req.validation_window_seconds,
        test_window_seconds=req.test_window_seconds,
        step_seconds=req.step_seconds,
        train_val_gap_seconds=req.train_val_gap_seconds,
        val_test_gap_seconds=req.val_test_gap_seconds,
        max_folds=req.max_folds,
        shuffle=req.shuffle,
        purge_payload=req.purge_config,
        embargo_payload=req.embargo_config,
        random_seed=req.random_seed,
    )

    start_dt = exp.sample_start_utc if exp.sample_start_utc.tzinfo else exp.sample_start_utc.replace(tzinfo=timezone.utc)
    end_dt = exp.sample_end_utc if exp.sample_end_utc.tzinfo else exp.sample_end_utc.replace(tzinfo=timezone.utc)
    total_sec = max(0.0, (end_dt - start_dt).total_seconds())
    num_obs = min(5000, max(1, int(total_sec / req.observation_step_seconds)))
    records = generate_synthetic_timeline(
        start_utc=start_dt,
        num_observations=num_obs,
        step_seconds=req.observation_step_seconds,
        label_horizon_seconds=req.label_horizon_seconds,
    )

    prep_prov = PreprocessorProvenance(fitted_on_partition=req.preprocessor_scope)
    report = InstitutionalValidationEngine.build_validation_plan(
        records=records,
        split_config=split_cfg,
        dataset_id=exp.dataset_id,
        dataset_revision=exp.dataset_revision,
        dataset_sha256=exp.dataset_sha256,
        experiment_id=exp.id,
        feature_columns=req.feature_columns,
        preprocessor_provenance=prep_prov,
    )

    findings = [f.to_dict() for f in report.global_leakage_findings]
    if not prov.is_valid:
        findings.append({
            "check_code": "DATASET_PROVENANCE_BLOCKED",
            "severity": "CRITICAL",
            "message": "; ".join(prov.errors),
            "affected_count": num_obs,
            "affected_indices": [],
            "fold_id": None,
        })

    is_clean = report.is_leak_free and prov.is_valid
    plan_status = "READY" if is_clean else "BLOCKED"
    now_utc = datetime.now(timezone.utc)

    plan = ExperimentValidationPlan(
        id=report.validation_id,
        experiment_id=exp.id,
        dataset_id=exp.dataset_id,
        dataset_revision=exp.dataset_revision,
        dataset_sha256=exp.dataset_sha256,
        split_method=split_cfg.split_method.value,
        train_window_seconds=split_cfg.train_window_seconds,
        validation_window_seconds=split_cfg.validation_window_seconds,
        test_window_seconds=split_cfg.test_window_seconds,
        step_seconds=split_cfg.step_seconds,
        train_val_gap_seconds=split_cfg.train_val_gap_seconds,
        val_test_gap_seconds=split_cfg.val_test_gap_seconds,
        purge_config_json=split_cfg.purge_config.to_dict(),
        embargo_config_json=split_cfg.embargo_config.to_dict(),
        embargo_fingerprint=report.embargo_fingerprint,
        random_seed=split_cfg.random_seed,
        software_version=report.software_version,
        software_git_commit=report.software_git_commit,
        config_fingerprint=report.split_config_fingerprint,
        status=plan_status,
        is_leak_free=is_clean,
        total_folds=len(report.folds),
        folds_summary_json=[f.to_summary_dict() for f in report.folds],
        leakage_findings_json=findings,
        methodology_disclosures_json=report.methodology_disclosures,
        execution_evidence_json=None,
        created_by=current_user.email,
        created_at_utc=now_utc,
        updated_at_utc=now_utc,
    )
    db.add(plan)
    await db.commit()
    await db.refresh(plan)
    return _to_plan_response(plan)


@router.post("/plans/{plan_id}/complete", response_model=ValidationPlanResponse)
async def complete_validation_plan(
    plan_id: str,
    req: ValidationPlanCompleteRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """
    Marks a validation plan COMPLETED strictly when verified execution evidence is supplied
    and the plan is leak-free (BLOCKED plans cannot be completed).
    """
    stmt = select(ExperimentValidationPlan).where(ExperimentValidationPlan.id == plan_id)
    plan = (await db.execute(stmt)).scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Validation plan not found")

    if plan.status == "BLOCKED" or not plan.is_leak_free:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="BLOCKED_PLAN_CANNOT_COMPLETE: Resolve all leakage and provenance violations before completion.",
        )

    ev = req.execution_evidence or {}
    req_fields = ("runner_id", "execution_timestamp_utc", "execution_evidence_hash")
    missing = [f for f in req_fields if not ev.get(f)]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"COMPLETED_REQUIRES_VERIFIED_EVIDENCE: Missing required evidence fields: {missing}",
        )
    if len(str(ev.get("execution_evidence_hash", "")).strip()) < 16:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="INVALID_EVIDENCE_HASH: execution_evidence_hash must be at least 16 characters.",
        )
    exp = await ExperimentManagementService.get_experiment(db, plan.experiment_id)
    if exp and (exp.dataset_sha256 != plan.dataset_sha256 or exp.dataset_revision != plan.dataset_revision):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="STALE_VALIDATION_PLAN: Experiment dataset provenance changed since validation plan creation.",
        )

    plan.status = "COMPLETED"
    plan.execution_evidence_json = sanitize_json_payload({
        **ev,
        "notes": req.notes,
        "verified_by": current_user.email,
    })
    plan.updated_at_utc = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(plan)
    return _to_plan_response(plan)
