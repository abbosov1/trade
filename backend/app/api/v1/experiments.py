"""
Phase 15.4.3: Institutional Quantitative Experiment Management API Endpoints.

Provides:
- Dataset provenance allowlist catalog (Phase 14 manifests metadata only, zero Parquet reads).
- Cost model scenario catalog (Phase 15.4.1 InstitutionalTransactionCostEngine).
- Experiment CRUD (Draft/Ready/Blocked creation, editing, cloning, archiving, transitions).
- Strict immutability enforcement for COMPLETED experiments and append-only revision history.
- Verified execution evidence gate before allowing COMPLETED transitions.
- Side-by-side comparability-guarded experiment comparison.
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_role
from backend.app.models.experiment import ResearchExperiment, ResearchExperimentResult
from backend.app.models.user import User
from backend.app.quant.experiments.dataset_catalog import get_default_dataset_catalog
from backend.app.quant.experiments.manager import (
    ExperimentManagementService,
    ExperimentStatus,
    ExperimentValidationError,
    list_approved_cost_models,
)
from backend.app.quant.experiments.provenance import DatasetSecurityError
from backend.app.quant.experiments.registry import ExperimentImmutabilityViolationError
from backend.app.quant.experiments.workflow import ResearchWorkflowService
from backend.app.schemas.experiment import (
    ExperimentArchiveRequest,
    ExperimentCloneRequest,
    ExperimentCompareRequest,
    ExperimentCreateRequest,
    ExperimentResponse,
    ExperimentResultResponse,
    ExperimentRevisionResponse,
    ExperimentTransitionRequest,
    ExperimentUpdateRequest,
)

router = APIRouter(prefix="/experiments", tags=["Phase 15.4.3 Experiment Management"])


def _to_result_response(res: Optional[ResearchExperimentResult]) -> Optional[ExperimentResultResponse]:
    if res is None:
        return None
    return ExperimentResultResponse(
        id=res.id,
        experiment_id=res.experiment_id,
        gross_pnl_usd=res.gross_pnl_usd,
        net_pnl_usd=res.net_pnl_usd,
        expectancy_usd=res.expectancy_usd,
        profit_factor=res.profit_factor,
        profit_factor_status=res.profit_factor_status,
        win_rate=res.win_rate,
        max_drawdown_usd=res.max_drawdown_usd,
        max_drawdown_pct=res.max_drawdown_pct,
        sharpe_ratio=res.sharpe_ratio,
        sortino_ratio=res.sortino_ratio,
        calmar_ratio=res.calmar_ratio,
        confidence_intervals_json=res.confidence_intervals_json,
        effective_sample_size=res.effective_sample_size,
        trade_count=res.trade_count,
        total_transaction_costs_usd=res.total_transaction_costs_usd,
        financing_cost_completeness=res.financing_cost_completeness,
        validation_status=res.validation_status,
        cost_model_fingerprint=res.cost_model_fingerprint,
        statistical_model_fingerprint=res.statistical_model_fingerprint,
        execution_evidence_hash=res.execution_evidence_hash,
        recorded_at_utc=res.recorded_at_utc,
    )


def _to_experiment_response(exp: ResearchExperiment) -> ExperimentResponse:
    return ExperimentResponse(
        id=exp.id,
        experiment_code=exp.experiment_code,
        name=exp.name,
        description=exp.description,
        status=exp.status,
        instrument=exp.instrument,
        strategy_id=exp.strategy_id,
        strategy_version=exp.strategy_version,
        timeframe=exp.timeframe,
        dataset_id=exp.dataset_id,
        dataset_revision=exp.dataset_revision,
        dataset_sha256=exp.dataset_sha256,
        sample_start_utc=exp.sample_start_utc,
        sample_end_utc=exp.sample_end_utc,
        data_quality_status=exp.data_quality_status,
        eligibility_status=exp.eligibility_status,
        provenance_validation_status=exp.provenance_validation_status,
        provenance_checks_json=exp.provenance_checks_json,
        entry_config=exp.entry_config,
        exit_config=exp.exit_config,
        risk_config=exp.risk_config,
        cost_model_id=exp.cost_model_id,
        cost_model_version=exp.cost_model_version,
        cost_model_fingerprint=exp.cost_model_fingerprint,
        stat_config=exp.stat_config,
        stat_config_fingerprint=exp.stat_config_fingerprint,
        annualization_config=exp.annualization_config,
        random_seed=exp.random_seed,
        software_git_commit=exp.software_git_commit,
        software_git_branch=exp.software_git_branch,
        software_git_dirty=exp.software_git_dirty,
        config_fingerprint=exp.config_fingerprint,
        current_revision=exp.current_revision,
        parent_experiment_id=exp.parent_experiment_id,
        execution_evidence_json=exp.execution_evidence_json,
        is_locked=exp.is_locked,
        created_by=exp.created_by,
        updated_by=exp.updated_by,
        created_at_utc=exp.created_at_utc,
        updated_at_utc=exp.updated_at_utc,
        result=_to_result_response(exp.result),
    )


@router.get("/catalog/datasets")
async def get_allowlisted_datasets():
    """Returns metadata for explicitly allowlisted Phase 14 research datasets (never accesses Parquet files)."""
    catalog = get_default_dataset_catalog()
    return [entry.to_dict() for entry in catalog.list_entries()]


@router.get("/catalog/cost-models")
async def get_approved_cost_models():
    """Returns canonical Phase 15.4.1 transaction-cost models and their deterministic fingerprints."""
    return list_approved_cost_models()


@router.get("", response_model=List[ExperimentResponse])
async def list_experiments(
    exp_status: Optional[str] = Query(default=None, alias="status"),
    instrument: Optional[str] = Query(default=None),
    strategy_id: Optional[str] = Query(default=None),
    dataset_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Lists registered research experiments ordered by latest update."""
    exps = await ExperimentManagementService.list_experiments(
        db,
        status=exp_status,
        instrument=instrument,
        strategy_id=strategy_id,
        dataset_id=dataset_id,
        limit=limit,
    )
    return [_to_experiment_response(e) for e in exps]


@router.post("", response_model=ExperimentResponse, status_code=status.HTTP_201_CREATED)
async def create_experiment(
    req: ExperimentCreateRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """Creates a new research experiment configuration with strict dataset provenance validation."""
    try:
        exp = await ExperimentManagementService.create_experiment(
            db,
            name=req.name,
            description=req.description,
            instrument=req.instrument,
            strategy_id=req.strategy_id,
            strategy_version=req.strategy_version,
            timeframe=req.timeframe,
            dataset_id=req.dataset_id,
            dataset_revision=req.dataset_revision,
            dataset_sha256=req.dataset_sha256,
            sample_start_utc=req.sample_start_utc,
            sample_end_utc=req.sample_end_utc,
            entry_config=req.entry_config,
            exit_config=req.exit_config,
            risk_config=req.risk_config,
            cost_model_id=req.cost_model_id,
            cost_model_version=req.cost_model_version,
            stat_config=req.stat_config,
            annualization_config=req.annualization_config,
            random_seed=req.random_seed,
            initial_status=req.initial_status,
            dataset_path_hint=req.dataset_path_hint,
            actor=current_user.email,
            change_reason=req.change_reason,
        )
        await db.commit()
        return _to_experiment_response(exp)
    except DatasetSecurityError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ExperimentValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/{experiment_id}", response_model=ExperimentResponse)
async def get_experiment_detail(
    experiment_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieves full details of a registered experiment."""
    exp = await ExperimentManagementService.get_experiment(db, experiment_id)
    if not exp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experiment not found")
    return _to_experiment_response(exp)


@router.get("/{experiment_id}/workflow")
async def get_experiment_workflow_dossier(
    experiment_id: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Phase 15.5 End-to-End Research Workflow Dossier uniting Dataset Provenance,
    Experiment Config & Fingerprints, Walk-Forward Validation & Leakage Findings,
    Phase 15.4.1 Cost/Financing Assumptions, Phase 15.4.2 Statistical Uncertainty Config,
    and Results/Readiness Gates.
    """
    dossier = await ResearchWorkflowService.build_experiment_workflow_dossier(db, experiment_id)
    if dossier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experiment not found")
    return dossier


@router.get("/{experiment_id}/history", response_model=List[ExperimentRevisionResponse])
async def get_experiment_history(
    experiment_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieves the append-only configuration revision history for an experiment."""
    exp = await ExperimentManagementService.get_experiment(db, experiment_id)
    if not exp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experiment not found")
    return [
        ExperimentRevisionResponse(
            id=r.id,
            experiment_id=r.experiment_id,
            revision_number=r.revision_number,
            action=r.action,
            previous_status=r.previous_status,
            new_status=r.new_status,
            config_fingerprint=r.config_fingerprint,
            configuration_snapshot=r.configuration_snapshot,
            diff_summary=r.diff_summary,
            change_reason=r.change_reason,
            actor=r.actor,
            created_at_utc=r.created_at_utc,
        )
        for r in exp.revisions
    ]


@router.patch("/{experiment_id}", response_model=ExperimentResponse)
async def update_experiment(
    experiment_id: str,
    req: ExperimentUpdateRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """Updates an editable experiment configuration. Completed and archived records are strictly immutable."""
    updates = req.model_dump(exclude_unset=True, exclude={"change_reason"})
    try:
        exp = await ExperimentManagementService.update_experiment(
            db,
            experiment_id,
            updates=updates,
            actor=current_user.email,
            change_reason=req.change_reason,
        )
        await db.commit()
        return _to_experiment_response(exp)
    except ExperimentImmutabilityViolationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except DatasetSecurityError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ExperimentValidationError as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail=detail)


@router.post("/{experiment_id}/clone", response_model=ExperimentResponse, status_code=status.HTTP_201_CREATED)
async def clone_experiment(
    experiment_id: str,
    req: ExperimentCloneRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """Clones an experiment configuration into a new DRAFT experiment."""
    try:
        exp = await ExperimentManagementService.clone_experiment(
            db,
            experiment_id,
            new_name=req.new_name,
            actor=current_user.email,
        )
        await db.commit()
        return _to_experiment_response(exp)
    except ExperimentValidationError as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail=detail)


@router.post("/{experiment_id}/transition", response_model=ExperimentResponse)
async def transition_experiment(
    experiment_id: str,
    req: ExperimentTransitionRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """Transitions experiment lifecycle state. COMPLETED requires verified execution evidence."""
    try:
        exp = await ExperimentManagementService.transition_experiment(
            db,
            experiment_id,
            target_status=req.target_status,
            actor=current_user.email,
            reason=req.reason,
            execution_evidence=req.execution_evidence,
            result_data=req.result_data,
        )
        await db.commit()
        return _to_experiment_response(exp)
    except ExperimentImmutabilityViolationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ExperimentValidationError as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail=detail)


@router.post("/{experiment_id}/archive", response_model=ExperimentResponse)
async def archive_experiment(
    experiment_id: str,
    req: ExperimentArchiveRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """Archives an experiment (non-completed only; COMPLETED records remain immutable)."""
    try:
        exp = await ExperimentManagementService.transition_experiment(
            db,
            experiment_id,
            target_status=ExperimentStatus.ARCHIVED.value,
            actor=current_user.email,
            reason=req.reason,
        )
        await db.commit()
        return _to_experiment_response(exp)
    except ExperimentImmutabilityViolationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ExperimentValidationError as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail=detail)


@router.post("/compare")
async def compare_experiments(
    req: ExperimentCompareRequest,
    db: AsyncSession = Depends(get_db),
):
    """Compares 2+ experiments side-by-side with explicit comparability and ranking governance."""
    try:
        return await ExperimentManagementService.compare_experiments(db, req.experiment_ids)
    except ExperimentValidationError as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail=detail)
