"""
Phase 16.0: XAU/USD ML Research Infrastructure Control Plane API.

Exposes:
- Centralized Feature Registry contracts & causal perturbation synthetic audit.
- Target / Label Architecture specifications & interval definitions.
- Supported ML algorithm & fold-aware preprocessing configuration metadata.
- Versioned ML Model Specification registry (CONFIG_ONLY_UNTRAINED / is_trained=False)
  integrated with Phase 15.4.3 ResearchExperiment & Phase 15.4.4 ValidationPlan.

NEVER trains ML models, runs strategy backtests, executes Exness collection,
or accesses protected Phase 4 / holdout / contaminated Parquet data.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_role
from backend.app.models.ml_spec import MLModelSpecification
from backend.app.models.user import User
from backend.app.quant.experiments.provenance import DatasetSecurityError, sanitize_json_payload
from backend.app.quant.ml.evaluation_architecture import EvaluationConfiguration
from backend.app.quant.ml.feature_registry import (
    CausalFeatureComputer,
    FeatureCategory,
    FeatureRegistry,
)
from backend.app.quant.ml.label_architectures import (
    LabelConfiguration,
    LabelGenerationError,
    LabelType,
    list_supported_label_architectures,
)
from backend.app.quant.ml.preprocessing import (
    FeatureSelectionStrategy,
    ImputerStrategy,
    PreprocessingConfig,
    ScalerStrategy,
)
from backend.app.quant.ml.research_registry import (
    MLModelSpecError,
    MLResearchRegistryService,
    SUPPORTED_ALGORITHMS,
)
from backend.app.schemas.ml_research import (
    FeatureAuditSyntheticRequest,
    MLModelSpecCreateRequest,
    MLModelSpecResponse,
)


router = APIRouter(prefix="/ml-research", tags=["Phase 16.0 ML Research Infrastructure"])


def _to_spec_response(row: MLModelSpecification) -> MLModelSpecResponse:
    return MLModelSpecResponse(
        id=row.id,
        model_id=row.model_id,
        algorithm=row.algorithm,
        model_version=row.model_version,
        experiment_id=row.experiment_id,
        validation_plan_id=row.validation_plan_id,
        dataset_id=row.dataset_id,
        dataset_revision=row.dataset_revision,
        dataset_sha256=row.dataset_sha256,
        feature_columns_json=row.feature_columns_json,
        feature_set_fingerprint=row.feature_set_fingerprint,
        label_config_json=row.label_config_json,
        label_config_fingerprint=row.label_config_fingerprint,
        preprocessing_config_json=row.preprocessing_config_json,
        preprocessing_fingerprint=row.preprocessing_fingerprint,
        training_config_json=row.training_config_json,
        evaluation_config_json=row.evaluation_config_json,
        cost_model_fingerprint=row.cost_model_fingerprint,
        stat_config_fingerprint=row.stat_config_fingerprint,
        validation_config_fingerprint=row.validation_config_fingerprint,
        software_version=row.software_version,
        software_git_commit=row.software_git_commit,
        random_seed=row.random_seed,
        spec_fingerprint=row.spec_fingerprint,
        artifact_status=row.artifact_status,
        is_trained=row.is_trained,
        artifact_checksum_sha256=row.artifact_checksum_sha256,
        artifact_uri=row.artifact_uri,
        created_by=row.created_by,
        created_at_utc=row.created_at_utc,
        updated_at_utc=row.updated_at_utc,
    )


@router.get("/features")
async def list_registered_features(
    category: Optional[str] = Query(default=None),
):
    """Lists centralized XAU/USD ML feature contracts, warmup bars, and causality rules."""
    reg = FeatureRegistry()
    cat_enum: Optional[FeatureCategory] = None
    if category:
        try:
            cat_enum = FeatureCategory(category.upper())
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid feature category '{category}'. Valid: {[c.value for c in FeatureCategory]}",
            )
    items = reg.list_features(category=cat_enum)
    return {
        "feature_count": len(items),
        "feature_set_fingerprint": reg.compute_feature_set_fingerprint([f.feature_id for f in items]),
        "features": [f.to_dict() for f in items],
    }


@router.get("/labels")
async def list_label_architectures():
    """Returns supported ML target/label architectures and purging interval contracts."""
    return {
        "supported_architectures": list_supported_label_architectures(),
    }


@router.get("/algorithms")
async def list_supported_algorithms_and_preprocessing():
    """Returns supported model algorithm profiles and fold-aware preprocessing options."""
    return sanitize_json_payload({
        "algorithms": SUPPORTED_ALGORITHMS,
        "imputers": [e.value for e in ImputerStrategy],
        "scalers": [e.value for e in ScalerStrategy],
        "feature_selectors": [e.value for e in FeatureSelectionStrategy],
        "training_authorized": False,
        "policy_notice": "Phase 16.0 provides configuration and infrastructure only; ML training and backtesting remain disabled.",
    })


@router.post("/features/audit-synthetic")
async def audit_synthetic_feature_causality(req: FeatureAuditSyntheticRequest):
    """
    Runs causal feature calculation + Phase 15.4.4 causal perturbation invariance probe
    on a strictly synthetic deterministic XAU/USD price trace (SYNTHETIC_CAUSAL_PROBE_ONLY).
    """
    t0 = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
    n = req.num_bars
    timestamps = [t0 + timedelta(minutes=5 * i) for i in range(n)]
    base_px = 2650.0 + np.cumsum(np.sin(np.arange(n) * 0.2) * 0.4)
    df = pd.DataFrame({
        "timestamp": timestamps,
        "open": base_px - 0.15,
        "high": base_px + 0.45,
        "low": base_px - 0.45,
        "close": base_px,
        "bid": base_px - 0.11,
        "ask": base_px + 0.11,
    })

    computer = CausalFeatureComputer()
    computed = computer.compute_causal_features(df, feature_ids=req.feature_columns)

    def _probe(raw_close: np.ndarray) -> np.ndarray:
        s = pd.Series(raw_close)
        if req.inject_non_causal_lookahead:
            # Deliberate future leak probe test: centered mean peeks at t+1
            return ((s + s.shift(-1).fillna(s)) / 2.0).to_numpy(dtype=np.float64).reshape(-1, 1)
        # Strictly backward 5-bar causal EMA
        return s.ewm(span=5, adjust=False).mean().to_numpy(dtype=np.float64).reshape(-1, 1)

    findings = computer.audit_feature_causality(
        df,
        compute_matrix_fn=_probe,
        feature_columns=req.feature_columns,
    )
    findings_json = [f.to_dict() for f in findings]
    is_causal = len([f for f in findings if f.severity.value in ("CRITICAL", "HIGH")]) == 0
    return sanitize_json_payload({
        "fixture_label": "SYNTHETIC_CAUSAL_PROBE_ONLY",
        "num_bars": n,
        "warmup_excluded_bars": int(computed["is_warmup_excluded"].sum()),
        "max_warmup_required": computer.registry.get_max_warmup_bars(req.feature_columns),
        "feature_set_fingerprint": computer.registry.compute_feature_set_fingerprint(req.feature_columns),
        "is_causal_and_leak_free": is_causal,
        "status": "CAUSAL_VERIFIED" if is_causal else "BLOCKED_LEAKAGE_DETECTED",
        "findings": findings_json,
    })


@router.get("/models", response_model=List[MLModelSpecResponse])
async def list_ml_model_specifications(
    experiment_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Lists registered versioned ML model configurations (distinct from trained artifacts)."""
    rows = await MLResearchRegistryService.list_specifications(db, experiment_id=experiment_id, limit=limit)
    return [_to_spec_response(r) for r in rows]


@router.post("/models", response_model=MLModelSpecResponse, status_code=status.HTTP_201_CREATED)
async def create_ml_model_specification(
    req: MLModelSpecCreateRequest,
    current_user: User = Depends(require_role(["admin", "trader"])),
    db: AsyncSession = Depends(get_db),
):
    """
    Registers a versioned ML model configuration (CONFIG_ONLY_UNTRAINED / is_trained=False)
    bound to a Phase 15.4.3 ResearchExperiment and optional Phase 15.4.4 ValidationPlan.
    """
    try:
        lbl_cfg = LabelConfiguration(
            label_id=req.label_config.label_id,
            label_type=LabelType(req.label_config.label_type.upper()),
            version=req.label_config.version,
            horizon_bars=req.label_config.horizon_bars,
            bar_duration_seconds=req.label_config.bar_duration_seconds,
            entry_latency_ms=req.label_config.entry_latency_ms,
            positive_threshold_bps=req.label_config.positive_threshold_bps,
            neutral_band_bps=req.label_config.neutral_band_bps,
            tp_atr_multiplier=req.label_config.tp_atr_multiplier,
            sl_atr_multiplier=req.label_config.sl_atr_multiplier,
            cost_scenario_id=req.label_config.cost_scenario_id,
        )
        prep_cfg = PreprocessingConfig(
            config_id=req.preprocessing_config.config_id,
            version=req.preprocessing_config.version,
            numeric_imputer=ImputerStrategy(req.preprocessing_config.numeric_imputer.upper()),
            categorical_imputer=ImputerStrategy(req.preprocessing_config.categorical_imputer.upper()),
            scaler=ScalerStrategy(req.preprocessing_config.scaler.upper()),
            feature_selection=FeatureSelectionStrategy(req.preprocessing_config.feature_selection.upper()),
            variance_threshold=req.preprocessing_config.variance_threshold,
        )
        eval_cfg = (
            EvaluationConfiguration(
                eval_config_id=req.evaluation_config.eval_config_id,
                version=req.evaluation_config.version,
                calibration_bins=req.evaluation_config.calibration_bins,
                cost_model_id=req.evaluation_config.cost_model_id,
                compute_feature_importance=req.evaluation_config.compute_feature_importance,
                importance_permutations=req.evaluation_config.importance_permutations,
            )
            if req.evaluation_config
            else None
        )
        row = await MLResearchRegistryService.register_model_specification(
            db,
            experiment_id=req.experiment_id,
            validation_plan_id=req.validation_plan_id,
            model_id=req.model_id,
            algorithm=req.algorithm,
            model_version=req.model_version,
            feature_columns=req.feature_columns,
            label_config=lbl_cfg,
            preprocessing_config=prep_cfg,
            training_hyperparameters=req.training_hyperparameters,
            evaluation_config=eval_cfg,
            random_seed=req.random_seed,
            actor=current_user.email,
        )
        await db.commit()
        await db.refresh(row)
        return _to_spec_response(row)
    except DatasetSecurityError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except (MLModelSpecError, LabelGenerationError, ValueError) as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(status_code=code, detail=detail)
