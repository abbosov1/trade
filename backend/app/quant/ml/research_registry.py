"""
Phase 16.0: Institutional ML Model Specification Registry & Experiment Binding Service.

Enforces:
- Strict separation between versioned model specifications (CONFIG_ONLY_UNTRAINED, is_trained=False)
  and genuinely trained artifacts (artifact_status="TRAINED_VERIFIED", requires SHA-256 checksum & URI).
- Direct binding to Phase 15.4.3 ResearchExperiment, Phase 15.4.4 ExperimentValidationPlan,
  Phase 15.4.1 Cost Model fingerprint, Phase 15.4.2 Statistical fingerprint,
  FeatureRegistry fingerprint, LabelConfiguration fingerprint, and PreprocessingConfig fingerprint.
- Dataset allowlist & security enforcement (forbidding Phase 4, holdout, contaminated, raw_2026).
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.experiment import ResearchExperiment
from backend.app.models.ml_spec import MLModelSpecification
from backend.app.models.validation import ExperimentValidationPlan
from backend.app.quant.experiments.dataset_catalog import ResearchDatasetCatalog, get_default_dataset_catalog
from backend.app.quant.experiments.manager import ExperimentManagementService, ExperimentValidationError
from backend.app.quant.experiments.provenance import (
    compute_canonical_config_hash,
    get_software_provenance,
    sanitize_json_payload,
)
from backend.app.quant.ml.evaluation_architecture import EvaluationConfiguration
from backend.app.quant.ml.feature_registry import FeatureRegistry
from backend.app.quant.ml.label_architectures import LabelConfiguration, LabelType
from backend.app.quant.ml.preprocessing import PreprocessingConfig
from backend.app.quant.ml.schemas import validate_feature_columns


class ModelArtifactStatus(str, Enum):
    """Explicit lifecycle distinction between configuration-only specs and verified artifacts."""
    CONFIG_ONLY_UNTRAINED = "CONFIG_ONLY_UNTRAINED"
    TRAINING_BLOCKED = "TRAINING_BLOCKED"
    TRAINED_VERIFIED = "TRAINED_VERIFIED"


class MLModelSpecError(ValueError):
    """Raised when ML model specification contracts or training boundaries fail."""
    pass


SUPPORTED_ALGORITHMS: Dict[str, Dict[str, Any]] = {
    "prior_dummy": {
        "family": "baseline",
        "supports_regression": False,
        "supports_classification": True,
        "default_hyperparameters": {"strategy": "prior"},
    },
    "multinomial_logistic_regression": {
        "family": "linear",
        "supports_regression": False,
        "supports_classification": True,
        "default_hyperparameters": {"solver": "lbfgs", "max_iter": 200, "C": 1.0},
    },
    "ridge_regression": {
        "family": "linear",
        "supports_regression": True,
        "supports_classification": False,
        "default_hyperparameters": {"alpha": 1.0},
    },
    "lightgbm_multiclass": {
        "family": "gradient_boosted_trees",
        "supports_regression": False,
        "supports_classification": True,
        "default_hyperparameters": {
            "objective": "multiclass",
            "num_class": 3,
            "n_estimators": 100,
            "learning_rate": 0.05,
            "num_leaves": 31,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
        },
    },
    "lightgbm_regressor": {
        "family": "gradient_boosted_trees",
        "supports_regression": True,
        "supports_classification": False,
        "default_hyperparameters": {
            "objective": "regression",
            "n_estimators": 100,
            "learning_rate": 0.05,
            "num_leaves": 31,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
        },
    },
}


@dataclass(frozen=True)
class ModelSpecificationContract:
    """In-memory canonical representation of an ML experiment model specification."""
    model_id: str
    algorithm: str
    model_version: str
    feature_columns: List[str]
    label_config: LabelConfiguration
    preprocessing_config: PreprocessingConfig
    training_hyperparameters: Dict[str, Any]
    evaluation_config: EvaluationConfiguration
    experiment_id: str
    dataset_id: str
    dataset_revision: int
    dataset_sha256: str
    cost_model_fingerprint: str
    stat_config_fingerprint: str
    validation_plan_id: Optional[str] = None
    validation_config_fingerprint: Optional[str] = None
    software_git_commit: Optional[str] = None
    random_seed: int = 42

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise MLModelSpecError("model_id cannot be empty.")
        if self.algorithm not in SUPPORTED_ALGORITHMS:
            raise MLModelSpecError(
                f"Unsupported algorithm '{self.algorithm}'. Supported: {sorted(SUPPORTED_ALGORITHMS.keys())}"
            )
        if not self.feature_columns:
            raise MLModelSpecError("feature_columns cannot be empty.")
        validate_feature_columns(self.feature_columns)

    def compute_feature_set_fingerprint(self, registry: Optional[FeatureRegistry] = None) -> str:
        reg = registry or FeatureRegistry()
        return reg.compute_feature_set_fingerprint(self.feature_columns)

    def compute_spec_fingerprint(self, registry: Optional[FeatureRegistry] = None) -> str:
        payload = {
            "model_id": self.model_id,
            "algorithm": self.algorithm,
            "model_version": self.model_version,
            "feature_set_fingerprint": self.compute_feature_set_fingerprint(registry),
            "feature_columns": sorted(self.feature_columns),
            "label_config_fingerprint": self.label_config.compute_fingerprint(),
            "preprocessing_fingerprint": self.preprocessing_config.compute_fingerprint(),
            "training_hyperparameters": self.training_hyperparameters,
            "evaluation_config_fingerprint": self.evaluation_config.compute_fingerprint(),
            "experiment_id": self.experiment_id,
            "dataset_id": self.dataset_id,
            "dataset_revision": int(self.dataset_revision),
            "dataset_sha256": self.dataset_sha256.lower(),
            "cost_model_fingerprint": self.cost_model_fingerprint,
            "stat_config_fingerprint": self.stat_config_fingerprint,
            "validation_config_fingerprint": self.validation_config_fingerprint,
            "software_git_commit": self.software_git_commit,
            "random_seed": int(self.random_seed),
        }
        return compute_canonical_config_hash(sanitize_json_payload(payload))


class MLResearchRegistryService:
    """
    Service managing versioned ML Model Specifications linked to Phase 15.4.3 Experiments
    and Phase 15.4.4 Walk-Forward Validation Plans without permitting unverified trained claims.
    """

    SOFTWARE_VERSION = "16.0.0"

    @classmethod
    async def register_model_specification(
        cls,
        db: AsyncSession,
        *,
        experiment_id: str,
        model_id: str,
        algorithm: str,
        model_version: str,
        feature_columns: Sequence[str],
        label_config: LabelConfiguration,
        preprocessing_config: PreprocessingConfig,
        training_hyperparameters: Optional[Dict[str, Any]] = None,
        evaluation_config: Optional[EvaluationConfiguration] = None,
        validation_plan_id: Optional[str] = None,
        random_seed: Optional[int] = None,
        actor: str,
        feature_registry: Optional[FeatureRegistry] = None,
        catalog: Optional[ResearchDatasetCatalog] = None,
        software_git_commit_override: Optional[str] = None,
    ) -> MLModelSpecification:
        exp: Optional[ResearchExperiment] = await ExperimentManagementService.get_experiment(db, experiment_id)
        if exp is None:
            raise MLModelSpecError(f"Experiment '{experiment_id}' not found.")

        # Re-validate dataset provenance against explicit allowlist
        cat = catalog or get_default_dataset_catalog()
        prov = cat.validate_dataset_provenance(
            dataset_id=exp.dataset_id,
            dataset_revision=exp.dataset_revision,
            dataset_sha256=exp.dataset_sha256,
            instrument=exp.instrument,
            timeframe=exp.timeframe,
            sample_start_utc=exp.sample_start_utc,
            sample_end_utc=exp.sample_end_utc,
        )
        if not prov.is_valid:
            raise MLModelSpecError("DATASET_PROVENANCE_BLOCKED: " + "; ".join(prov.errors))

        # Check linked validation plan (if explicitly specified OR latest)
        vp: Optional[ExperimentValidationPlan] = None
        if validation_plan_id:
            vp_stmt = select(ExperimentValidationPlan).where(ExperimentValidationPlan.id == validation_plan_id)
            vp = (await db.execute(vp_stmt)).scalar_one_or_none()
            if vp is None or vp.experiment_id != exp.id:
                raise MLModelSpecError(
                    f"Validation plan '{validation_plan_id}' does not belong to experiment '{exp.experiment_code}'."
                )
        else:
            vp_stmt = (
                select(ExperimentValidationPlan)
                .where(ExperimentValidationPlan.experiment_id == exp.id)
                .order_by(ExperimentValidationPlan.created_at_utc.desc())
                .limit(1)
            )
            vp = (await db.execute(vp_stmt)).scalar_one_or_none()

        is_blocked = False
        if vp is not None:
            if vp.status == "BLOCKED" or not vp.is_leak_free:
                is_blocked = True
            if vp.dataset_sha256 != exp.dataset_sha256 or vp.dataset_revision != exp.dataset_revision:
                raise MLModelSpecError(
                    "STALE_VALIDATION_PLAN: Linked validation plan checksum/revision differs from experiment."
                )

        if algorithm not in SUPPORTED_ALGORITHMS:
            raise MLModelSpecError(f"Unsupported algorithm '{algorithm}'.")

        algo_meta = SUPPORTED_ALGORITHMS[algorithm]
        is_regression_task = label_config.label_type in (LabelType.REGRESSION, LabelType.TIME_TO_EVENT)
        if is_regression_task and not algo_meta["supports_regression"]:
            raise MLModelSpecError(
                f"ALGORITHM_TASK_MISMATCH: Algorithm '{algorithm}' does not support continuous label type '{label_config.label_type.value}'."
            )
        if not is_regression_task and not algo_meta["supports_classification"]:
            raise MLModelSpecError(
                f"ALGORITHM_TASK_MISMATCH: Algorithm '{algorithm}' does not support classification label type '{label_config.label_type.value}'."
            )

        eval_cfg = evaluation_config or EvaluationConfiguration(cost_model_id=exp.cost_model_id)
        if eval_cfg.cost_model_id != exp.cost_model_id:
            raise MLModelSpecError(
                f"COST_MODEL_MISMATCH: Evaluation cost model '{eval_cfg.cost_model_id}' must match experiment cost model '{exp.cost_model_id}'."
            )
        if training_hyperparameters is not None:
            hp = dict(training_hyperparameters)
        else:
            hp = dict(SUPPORTED_ALGORITHMS[algorithm]["default_hyperparameters"])

        sw_prov = get_software_provenance(app_version=cls.SOFTWARE_VERSION)
        git_commit = software_git_commit_override if software_git_commit_override is not None else sw_prov.git_commit
        seed = int(random_seed if random_seed is not None else (exp.random_seed or 42))

        contract = ModelSpecificationContract(
            model_id=model_id.strip(),
            algorithm=algorithm,
            model_version=model_version.strip(),
            feature_columns=list(feature_columns),
            label_config=label_config,
            preprocessing_config=preprocessing_config,
            training_hyperparameters=hp,
            evaluation_config=eval_cfg,
            experiment_id=exp.id,
            dataset_id=exp.dataset_id,
            dataset_revision=exp.dataset_revision,
            dataset_sha256=exp.dataset_sha256,
            cost_model_fingerprint=exp.cost_model_fingerprint,
            stat_config_fingerprint=exp.stat_config_fingerprint,
            validation_plan_id=vp.id if vp else None,
            validation_config_fingerprint=vp.config_fingerprint if vp else None,
            software_git_commit=git_commit,
            random_seed=seed,
        )

        f_reg = feature_registry or FeatureRegistry()
        feat_fp = contract.compute_feature_set_fingerprint(f_reg)
        spec_fp = contract.compute_spec_fingerprint(f_reg)
        now_utc = datetime.now(timezone.utc)

        row = MLModelSpecification(
            id=str(uuid.uuid4()),
            model_id=contract.model_id,
            algorithm=contract.algorithm,
            model_version=contract.model_version,
            experiment_id=exp.id,
            validation_plan_id=vp.id if vp else None,
            dataset_id=exp.dataset_id,
            dataset_revision=exp.dataset_revision,
            dataset_sha256=exp.dataset_sha256,
            feature_columns_json=list(feature_columns),
            feature_set_fingerprint=feat_fp,
            label_config_json=label_config.to_dict(),
            label_config_fingerprint=label_config.compute_fingerprint(),
            preprocessing_config_json=preprocessing_config.to_dict(),
            preprocessing_fingerprint=preprocessing_config.compute_fingerprint(),
            training_config_json=sanitize_json_payload({"algorithm": algorithm, "hyperparameters": hp, "random_seed": seed}),
            evaluation_config_json=eval_cfg.to_dict(),
            cost_model_fingerprint=exp.cost_model_fingerprint,
            stat_config_fingerprint=exp.stat_config_fingerprint,
            validation_config_fingerprint=vp.config_fingerprint if vp else None,
            software_version=cls.SOFTWARE_VERSION,
            software_git_commit=git_commit,
            random_seed=seed,
            spec_fingerprint=spec_fp,
            artifact_status=(
                ModelArtifactStatus.TRAINING_BLOCKED.value
                if is_blocked
                else ModelArtifactStatus.CONFIG_ONLY_UNTRAINED.value
            ),
            is_trained=False,
            artifact_checksum_sha256=None,
            artifact_uri=None,
            created_by=actor,
            created_at_utc=now_utc,
            updated_at_utc=now_utc,
        )
        db.add(row)
        await db.flush()
        return row

    @staticmethod
    def assert_cannot_claim_trained_without_artifact(spec: MLModelSpecification) -> None:
        """Governance invariant guard: raises if any record marks is_trained=True without artifact checksum."""
        if spec.is_trained and (not spec.artifact_checksum_sha256 or not spec.artifact_uri or spec.artifact_status != ModelArtifactStatus.TRAINED_VERIFIED.value):
            raise MLModelSpecError(
                "GOVERNANCE_VIOLATION: Model cannot claim is_trained=True without TRAINED_VERIFIED status, artifact URI, and SHA-256 checksum."
            )

    @classmethod
    async def list_specifications(
        cls,
        db: AsyncSession,
        *,
        experiment_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[MLModelSpecification]:
        stmt = (
            select(MLModelSpecification)
            .order_by(MLModelSpecification.created_at_utc.desc())
            .limit(limit)
        )
        if experiment_id:
            stmt = stmt.where(MLModelSpecification.experiment_id == experiment_id)
        return list((await db.execute(stmt)).scalars().all())
