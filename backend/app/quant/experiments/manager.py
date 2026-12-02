"""
Phase 15.4.3: Centralized Institutional Quantitative Experiment Management Service.

Provides:
- Canonical configuration serialization and SHA-256 fingerprinting.
- Integration with Phase 15.4.1 InstitutionalTransactionCostEngine and Phase 15.4.2 InstitutionalStatisticalEngine.
- Dataset provenance validation via ResearchDatasetCatalog explicit allowlist.
- Lifecycle state machine (DRAFT, READY, BLOCKED, COMPLETED, FAILED, ARCHIVED) with strict verified-evidence gate for COMPLETED.
- Immutability protection for COMPLETED experiments and append-only revision history.
- Experiment cloning and strict comparability-guarded side-by-side comparison.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.models.experiment import (
    ResearchExperiment,
    ResearchExperimentResult,
    ResearchExperimentRevision,
)
from backend.app.models.validation import ExperimentValidationPlan
from backend.app.quant.execution.cost_model import (
    COST_SCENARIOS,
    ExecutionCostModel,
    InstitutionalTransactionCostEngine,
)
from backend.app.quant.experiments.dataset_catalog import (
    DatasetProvenanceValidationResult,
    ResearchDatasetCatalog,
    get_default_dataset_catalog,
)
from backend.app.quant.experiments.provenance import (
    DatasetSecurityError,
    compute_canonical_config_hash,
    get_software_provenance,
    sanitize_json_payload,
)
from backend.app.quant.experiments.registry import ExperimentImmutabilityViolationError
from backend.app.quant.stats.schemas import (
    AnnualizationConfig,
    AnnualizationMode,
    BootstrapMethod,
    StatisticalInferenceConfig,
)


class ExperimentStatus(str, Enum):
    """Explicit institutional experiment lifecycle states."""
    DRAFT = "DRAFT"
    READY = "READY"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    ARCHIVED = "ARCHIVED"


class ExperimentValidationError(ValueError):
    """Raised when experiment configuration, transition, or state validation fails."""
    pass


# Canonical scenario catalog keys (excluding duplicate alias "zero_cost_ideal")
CANONICAL_COST_SCENARIO_IDS: Tuple[str, ...] = (
    "zero_cost_spread_only",
    "baseline_ecn",
    "conservative_spot_gold",
    "stress_test_extreme",
)


def resolve_cost_model_profile(cost_model_id: str, cost_model_version: Optional[str] = None) -> Dict[str, Any]:
    """
    Resolves a Phase 15.4.1 cost model scenario and computes a canonical SHA-256 fingerprint
    of its exact microstructure cost parameters without duplicating cost logic.
    """
    key = (cost_model_id or "").strip().lower()
    if key not in COST_SCENARIOS:
        raise ExperimentValidationError(
            f"Unsupported cost_model_id '{cost_model_id}'. Approved Phase 15.4.1 scenarios: {list(CANONICAL_COST_SCENARIO_IDS)}"
        )

    legacy_model: ExecutionCostModel = COST_SCENARIOS[key]
    engine: InstitutionalTransactionCostEngine = legacy_model.to_institutional_engine()
    resolved_version = cost_model_version or legacy_model.version

    if resolved_version != legacy_model.version:
        raise ExperimentValidationError(
            f"Cost model version mismatch for '{key}': expected '{legacy_model.version}', got '{resolved_version}'."
        )

    spec_payload = {
        "cost_model_id": legacy_model.name,
        "cost_model_version": resolved_version,
        "commission_per_ounce_usd": legacy_model.commission_per_ounce_usd,
        "slippage_per_ounce_usd": legacy_model.slippage_per_ounce_usd,
        "spread_source": legacy_model.spread_source,
        "commission_source": legacy_model.commission_source,
        "slippage_source": legacy_model.slippage_source,
        "commission_per_lot_round_turn": engine.commission_schedule.commission_per_lot_round_turn,
        "slippage_model_type": engine.slippage_spec.model_type.value,
        "fixed_slippage_points": engine.slippage_spec.fixed_slippage_points,
        "financing_is_configured": engine.financing_schedule.is_configured,
        "financing_calculation_mode": engine.financing_schedule.calculation_mode.value,
        "financing_rollover_hour_utc": engine.financing_schedule.rollover_hour_utc,
        "financing_triple_swap_multiplier": engine.financing_schedule.triple_swap_multiplier,
    }
    fingerprint = compute_canonical_config_hash(spec_payload)
    return {
        "cost_model_id": legacy_model.name,
        "cost_model_version": resolved_version,
        "cost_model_fingerprint": fingerprint,
        "commission_per_ounce_usd": legacy_model.commission_per_ounce_usd,
        "slippage_per_ounce_usd": legacy_model.slippage_per_ounce_usd,
        "total_friction_per_ounce_usd": legacy_model.total_friction_per_ounce_usd,
        "parameters": spec_payload,
    }


def list_approved_cost_models() -> List[Dict[str, Any]]:
    """Lists all canonical Phase 15.4.1 cost models with their deterministic fingerprints."""
    return [resolve_cost_model_profile(cid) for cid in CANONICAL_COST_SCENARIO_IDS]


def normalize_stat_and_annualization_configs(
    stat_config_input: Optional[Dict[str, Any]] = None,
    annualization_input: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], str, Dict[str, Any]]:
    """
    Validates statistical inference and annualization inputs against Phase 15.4.2 schemas,
    rejecting arbitrary/invalid annualization or statistical settings.
    """
    sc = stat_config_input or {}
    bm_raw = sc.get("bootstrap_method", BootstrapMethod.STATIONARY.value)
    bm = BootstrapMethod(bm_raw)
    inf_cfg = StatisticalInferenceConfig(
        confidence_level=float(sc.get("confidence_level", 0.95)),
        newey_west_lags=sc.get("newey_west_lags"),
        bootstrap_method=bm,
        bootstrap_replications=int(sc.get("bootstrap_replications", 1000)),
        bootstrap_mean_block_length=float(sc.get("bootstrap_mean_block_length", 5.0)),
        random_seed=int(sc.get("random_seed", 42)),
        low_sample_threshold=int(sc.get("low_sample_threshold", 30)),
        moderate_sample_threshold=int(sc.get("moderate_sample_threshold", 100)),
    )
    stat_dict = inf_cfg.to_dict()
    stat_fingerprint = inf_cfg.canonical_config_hash()

    ac = annualization_input or {}
    mode_raw = ac.get("mode", AnnualizationMode.DAILY_252.value)
    mode = AnnualizationMode(mode_raw)
    if mode == AnnualizationMode.DAILY_252:
        ann_cfg = AnnualizationConfig.daily_252()
    elif mode == AnnualizationMode.M5_INTRADAY:
        ann_cfg = AnnualizationConfig.m5_intraday(
            trading_days_per_year=int(ac.get("trading_days_per_year", 252)),
            hours_per_day=float(ac.get("trading_hours_per_day", 23.0)),
        )
    else:
        periods = float(ac.get("periods_per_year", 252.0))
        desc = str(ac.get("description", f"Explicit {mode.value} annualization")).strip()
        if not desc:
            raise ExperimentValidationError("Annualization description cannot be empty.")
        ann_cfg = AnnualizationConfig(
            mode=mode,
            periods_per_year=periods,
            description=desc,
            trading_days_per_year=int(ac.get("trading_days_per_year", 252)),
            trading_hours_per_day=float(ac.get("trading_hours_per_day", 24.0)),
        )

    return stat_dict, stat_fingerprint, ann_cfg.to_dict()


def build_canonical_experiment_payload(
    *,
    instrument: str,
    strategy_id: str,
    strategy_version: str,
    timeframe: str,
    dataset_id: str,
    dataset_revision: int,
    dataset_sha256: str,
    sample_start_utc: datetime,
    sample_end_utc: datetime,
    entry_config: Dict[str, Any],
    exit_config: Dict[str, Any],
    risk_config: Dict[str, Any],
    cost_model_id: str,
    cost_model_version: str,
    cost_model_fingerprint: str,
    stat_config: Dict[str, Any],
    annualization_config: Dict[str, Any],
    random_seed: Optional[int],
    software_git_commit: Optional[str],
) -> Dict[str, Any]:
    """Builds the deterministic canonical representation of all material experiment parameters."""
    start_iso = (
        sample_start_utc.replace(tzinfo=timezone.utc).isoformat()
        if sample_start_utc.tzinfo is None
        else sample_start_utc.astimezone(timezone.utc).isoformat()
    )
    end_iso = (
        sample_end_utc.replace(tzinfo=timezone.utc).isoformat()
        if sample_end_utc.tzinfo is None
        else sample_end_utc.astimezone(timezone.utc).isoformat()
    )
    return sanitize_json_payload({
        "instrument": instrument.upper(),
        "strategy_id": strategy_id,
        "strategy_version": strategy_version,
        "timeframe": timeframe.upper(),
        "dataset_id": dataset_id,
        "dataset_revision": int(dataset_revision),
        "dataset_sha256": dataset_sha256.lower(),
        "sample_start_utc": start_iso,
        "sample_end_utc": end_iso,
        "entry_config": entry_config,
        "exit_config": exit_config,
        "risk_config": risk_config,
        "cost_model_id": cost_model_id,
        "cost_model_version": cost_model_version,
        "cost_model_fingerprint": cost_model_fingerprint,
        "stat_config": stat_config,
        "annualization_config": annualization_config,
        "random_seed": random_seed,
        "software_git_commit": software_git_commit,
    })


def compute_experiment_diff(prev_snapshot: Dict[str, Any], next_snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Computes field-level configuration diff between two canonical experiment snapshots."""
    diffs: Dict[str, Any] = {}
    all_keys = sorted(set(prev_snapshot.keys()) | set(next_snapshot.keys()))
    for k in all_keys:
        v_old = prev_snapshot.get(k)
        v_new = next_snapshot.get(k)
        if v_old != v_new:
            diffs[k] = {"from": v_old, "to": v_new}
    return diffs


VALID_FINANCING_COMPLETENESS: Tuple[str, ...] = (
    "COMPLETE",
    "PARTIAL",
    "UNAVAILABLE_COST",
    "INCOMPLETE_MISSING_FINANCING_RATES",
    "NO_COST_DATA",
    "NO_TRADES",
    "ZERO_INTRADAY",
    "EXEMPT",
)

INCOMPLETE_FINANCING_STATES: Tuple[str, ...] = (
    "PARTIAL",
    "UNAVAILABLE_COST",
    "INCOMPLETE_MISSING_FINANCING_RATES",
    "NO_COST_DATA",
)


def _validate_execution_evidence(
    evidence: Optional[Dict[str, Any]],
    result_data: Optional[Dict[str, Any]],
    exp: ResearchExperiment,
) -> Tuple[str, Dict[str, Any]]:
    """
    Validates verified execution evidence required before an experiment can transition to COMPLETED.
    Prevents marking COMPLETED without genuine verified execution evidence, matching fingerprints,
    valid financing completeness rules, and non-blocked validation status.
    """
    if not evidence or not isinstance(evidence, dict):
        raise ExperimentValidationError(
            "COMPLETED_REQUIRES_VERIFIED_EVIDENCE: Cannot mark experiment COMPLETED without execution_evidence."
        )
    if not result_data or not isinstance(result_data, dict):
        raise ExperimentValidationError(
            "COMPLETED_REQUIRES_RESULTS_RECORD: Cannot mark experiment COMPLETED without verified standardized result metrics."
        )

    required_ev_fields = ("runner_id", "execution_timestamp_utc", "execution_evidence_hash", "verified_trade_count")
    missing = [f for f in required_ev_fields if not evidence.get(f) and evidence.get(f) != 0]
    if missing:
        raise ExperimentValidationError(
            f"INCOMPLETE_EXECUTION_EVIDENCE: Missing required evidence fields: {missing}."
        )

    ev_hash = str(evidence["execution_evidence_hash"]).strip()
    if len(ev_hash) < 16:
        raise ExperimentValidationError("INVALID_EVIDENCE_HASH: execution_evidence_hash must be at least 16 hex chars.")

    # Ensure results retain matching cost and statistical model fingerprints
    res_cost_fp = result_data.get("cost_model_fingerprint") or exp.cost_model_fingerprint
    res_stat_fp = result_data.get("statistical_model_fingerprint") or exp.stat_config_fingerprint
    if res_cost_fp != exp.cost_model_fingerprint:
        raise ExperimentValidationError(
            f"FINGERPRINT_MISMATCH: Result cost_model_fingerprint '{res_cost_fp}' != experiment '{exp.cost_model_fingerprint}'."
        )
    if res_stat_fp != exp.stat_config_fingerprint:
        raise ExperimentValidationError(
            f"FINGERPRINT_MISMATCH: Result statistical_model_fingerprint '{res_stat_fp}' != experiment '{exp.stat_config_fingerprint}'."
        )

    # Enforce validation_status != BLOCKED in results schema
    res_val_status = str(result_data.get("validation_status", "VERIFIED")).upper()
    if res_val_status == "BLOCKED":
        raise ExperimentValidationError(
            "BLOCKED_VALIDATION_RESULT: A BLOCKED validation state cannot produce an approved COMPLETED research result."
        )

    # Enforce canonical Phase 15.4.1/15.4.2 incomplete-financing integrity
    fin_comp = str(result_data.get("financing_cost_completeness", "UNAVAILABLE_COST")).upper()
    if fin_comp not in VALID_FINANCING_COMPLETENESS:
        raise ExperimentValidationError(
            f"INVALID_FINANCING_COMPLETENESS: '{fin_comp}' not in {VALID_FINANCING_COMPLETENESS}."
        )
    if fin_comp in INCOMPLETE_FINANCING_STATES and result_data.get("net_pnl_usd") is not None:
        raise ExperimentValidationError(
            f"INCOMPLETE_FINANCING_NET_PNL_FORBIDDEN: financing_cost_completeness='{fin_comp}' must withhold net_pnl_usd (None) to prevent misleading net performance."
        )

    return ev_hash, sanitize_json_payload(evidence)


class ExperimentManagementService:
    """Service layer managing experiment creation, revisions, provenance checks, immutability, cloning, and comparison."""

    @staticmethod
    async def _generate_experiment_code(db: AsyncSession, instrument: str) -> str:
        date_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
        count_stmt = select(func.count()).select_from(ResearchExperiment)
        total = int((await db.execute(count_stmt)).scalar_one() or 0) + 1
        suffix = uuid.uuid4().hex[:4].upper()
        return f"EXP-{instrument.upper()}-{date_tag}-{total:04d}-{suffix}"

    @classmethod
    async def create_experiment(
        cls,
        db: AsyncSession,
        *,
        name: str,
        strategy_id: str,
        strategy_version: str,
        timeframe: str,
        dataset_id: str,
        dataset_revision: int,
        dataset_sha256: str,
        sample_start_utc: datetime,
        sample_end_utc: datetime,
        entry_config: Dict[str, Any],
        exit_config: Dict[str, Any],
        risk_config: Dict[str, Any],
        cost_model_id: str,
        actor: str,
        instrument: str = "XAUUSD",
        description: Optional[str] = None,
        cost_model_version: Optional[str] = None,
        stat_config: Optional[Dict[str, Any]] = None,
        annualization_config: Optional[Dict[str, Any]] = None,
        random_seed: Optional[int] = None,
        initial_status: str = ExperimentStatus.DRAFT.value,
        software_git_commit_override: Optional[str] = None,
        dataset_path_hint: Optional[str] = None,
        catalog: Optional[ResearchDatasetCatalog] = None,
        change_reason: Optional[str] = None,
    ) -> ResearchExperiment:
        """
        Creates a new research experiment after validating dataset provenance,
        transaction-cost configuration, and statistical configuration.
        """
        clean_name = (name or "").strip()
        if not clean_name:
            raise ExperimentValidationError("Experiment name cannot be empty.")

        req_status = initial_status.upper()
        if req_status not in (ExperimentStatus.DRAFT.value, ExperimentStatus.READY.value, ExperimentStatus.BLOCKED.value):
            raise ExperimentValidationError(
                f"Cannot create experiment directly in state '{req_status}'. Allowed initial states: DRAFT, READY, BLOCKED."
            )

        cat = catalog or get_default_dataset_catalog()
        prov_result: DatasetProvenanceValidationResult = cat.validate_dataset_provenance(
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256,
            instrument=instrument,
            timeframe=timeframe,
            sample_start_utc=sample_start_utc,
            sample_end_utc=sample_end_utc,
            dataset_path_hint=dataset_path_hint,
        )

        # Reject invalid or unapproved dataset references cleanly
        if not prov_result.is_valid:
            if req_status == ExperimentStatus.READY.value or not prov_result.checks.get("allowlist_match"):
                raise ExperimentValidationError(
                    "DATASET_PROVENANCE_REJECTED: " + "; ".join(prov_result.errors)
                )
            # If allowlisted but date/sha/tf mismatch and user asked for BLOCKED/DRAFT tracking:
            raise ExperimentValidationError(
                "DATASET_PROVENANCE_FAILED: " + "; ".join(prov_result.errors)
            )

        cost_profile = resolve_cost_model_profile(cost_model_id, cost_model_version)
        stat_dict, stat_fp, ann_dict = normalize_stat_and_annualization_configs(
            stat_config_input=stat_config,
            annualization_input=annualization_config,
        )

        sw_prov = get_software_provenance(app_version="15.4.3")
        git_commit = software_git_commit_override if software_git_commit_override is not None else sw_prov.git_commit

        canonical_payload = build_canonical_experiment_payload(
            instrument=instrument,
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            timeframe=timeframe,
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256,
            sample_start_utc=sample_start_utc,
            sample_end_utc=sample_end_utc,
            entry_config=entry_config,
            exit_config=exit_config,
            risk_config=risk_config,
            cost_model_id=cost_profile["cost_model_id"],
            cost_model_version=cost_profile["cost_model_version"],
            cost_model_fingerprint=cost_profile["cost_model_fingerprint"],
            stat_config=stat_dict,
            annualization_config=ann_dict,
            random_seed=random_seed,
            software_git_commit=git_commit,
        )
        config_fp = compute_canonical_config_hash(canonical_payload)

        now_utc = datetime.now(timezone.utc)
        exp_id = str(uuid.uuid4())
        exp_code = await cls._generate_experiment_code(db, instrument)

        exp = ResearchExperiment(
            id=exp_id,
            experiment_code=exp_code,
            name=clean_name,
            description=description,
            status=req_status,
            instrument=instrument.upper(),
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            timeframe=timeframe.upper(),
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256.lower(),
            sample_start_utc=sample_start_utc if sample_start_utc.tzinfo else sample_start_utc.replace(tzinfo=timezone.utc),
            sample_end_utc=sample_end_utc if sample_end_utc.tzinfo else sample_end_utc.replace(tzinfo=timezone.utc),
            data_quality_status=prov_result.data_quality_status,
            eligibility_status=prov_result.eligibility_status,
            provenance_validation_status=prov_result.validation_status,
            provenance_checks_json=prov_result.to_dict(),
            entry_config=sanitize_json_payload(entry_config),
            exit_config=sanitize_json_payload(exit_config),
            risk_config=sanitize_json_payload(risk_config),
            cost_model_id=cost_profile["cost_model_id"],
            cost_model_version=cost_profile["cost_model_version"],
            cost_model_fingerprint=cost_profile["cost_model_fingerprint"],
            stat_config=stat_dict,
            stat_config_fingerprint=stat_fp,
            annualization_config=ann_dict,
            random_seed=random_seed,
            software_git_commit=git_commit,
            software_git_branch=sw_prov.git_branch,
            software_git_dirty=sw_prov.git_is_dirty,
            config_fingerprint=config_fp,
            current_revision=1,
            parent_experiment_id=None,
            execution_evidence_json=None,
            is_locked=False,
            created_by=actor,
            updated_by=actor,
            created_at_utc=now_utc,
            updated_at_utc=now_utc,
        )
        db.add(exp)

        rev = ResearchExperimentRevision(
            id=str(uuid.uuid4()),
            experiment_id=exp_id,
            revision_number=1,
            action="CREATED",
            previous_status=None,
            new_status=req_status,
            config_fingerprint=config_fp,
            configuration_snapshot=canonical_payload,
            diff_summary=None,
            change_reason=change_reason or "Initial experiment configuration created",
            actor=actor,
            created_at_utc=now_utc,
        )
        db.add(rev)
        await db.flush()
        return await cls.get_experiment(db, exp_id)  # type: ignore

    @classmethod
    async def get_experiment(cls, db: AsyncSession, experiment_id: str) -> Optional[ResearchExperiment]:
        stmt = (
            select(ResearchExperiment)
            .options(
                selectinload(ResearchExperiment.revisions),
                selectinload(ResearchExperiment.result),
            )
            .execution_options(populate_existing=True)
            .where(ResearchExperiment.id == experiment_id)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    @classmethod
    async def list_experiments(
        cls,
        db: AsyncSession,
        *,
        status: Optional[str] = None,
        instrument: Optional[str] = None,
        strategy_id: Optional[str] = None,
        dataset_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[ResearchExperiment]:
        stmt = (
            select(ResearchExperiment)
            .options(selectinload(ResearchExperiment.result))
            .order_by(ResearchExperiment.updated_at_utc.desc())
            .limit(limit)
        )
        if status:
            stmt = stmt.where(ResearchExperiment.status == status.upper())
        if instrument:
            stmt = stmt.where(ResearchExperiment.instrument == instrument.upper())
        if strategy_id:
            stmt = stmt.where(ResearchExperiment.strategy_id == strategy_id)
        if dataset_id:
            stmt = stmt.where(ResearchExperiment.dataset_id == dataset_id)
        return list((await db.execute(stmt)).scalars().all())

    @classmethod
    async def update_experiment(
        cls,
        db: AsyncSession,
        experiment_id: str,
        *,
        updates: Dict[str, Any],
        actor: str,
        change_reason: Optional[str] = None,
        catalog: Optional[ResearchDatasetCatalog] = None,
    ) -> ResearchExperiment:
        """
        Updates an editable experiment configuration (DRAFT, BLOCKED, READY).
        Strictly rejects edits to COMPLETED, ARCHIVED, or locked experiments.
        Appends an immutable ResearchExperimentRevision record.
        """
        exp = await cls.get_experiment(db, experiment_id)
        if not exp:
            raise ExperimentValidationError(f"Experiment '{experiment_id}' not found.")

        if exp.is_locked or exp.status in (ExperimentStatus.COMPLETED.value, ExperimentStatus.ARCHIVED.value):
            raise ExperimentImmutabilityViolationError(
                f"IMMUTABILITY_VIOLATION: Experiment '{exp.experiment_code}' is in immutable state '{exp.status}' and cannot be edited."
            )

        prev_snapshot = exp.revisions[-1].configuration_snapshot if exp.revisions else {}
        prev_status = exp.status

        # Resolve updated fields falling back to existing values
        new_name = str(updates.get("name", exp.name)).strip()
        if not new_name:
            raise ExperimentValidationError("Experiment name cannot be empty.")

        instrument = str(updates.get("instrument", exp.instrument)).upper()
        strategy_id = str(updates.get("strategy_id", exp.strategy_id))
        strategy_version = str(updates.get("strategy_version", exp.strategy_version))
        timeframe = str(updates.get("timeframe", exp.timeframe)).upper()
        dataset_id = str(updates.get("dataset_id", exp.dataset_id))
        dataset_revision = int(updates.get("dataset_revision", exp.dataset_revision))
        dataset_sha256 = str(updates.get("dataset_sha256", exp.dataset_sha256))
        sample_start = updates.get("sample_start_utc", exp.sample_start_utc)
        sample_end = updates.get("sample_end_utc", exp.sample_end_utc)
        entry_config = updates.get("entry_config", exp.entry_config)
        exit_config = updates.get("exit_config", exp.exit_config)
        risk_config = updates.get("risk_config", exp.risk_config)
        cost_model_id = str(updates.get("cost_model_id", exp.cost_model_id))
        cost_model_version = updates.get("cost_model_version", None)
        stat_config_in = updates.get("stat_config", exp.stat_config)
        ann_config_in = updates.get("annualization_config", exp.annualization_config)
        random_seed = updates.get("random_seed", exp.random_seed)
        description = updates.get("description", exp.description)

        cat = catalog or get_default_dataset_catalog()
        prov_result = cat.validate_dataset_provenance(
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256,
            instrument=instrument,
            timeframe=timeframe,
            sample_start_utc=sample_start,
            sample_end_utc=sample_end,
            dataset_path_hint=updates.get("dataset_path_hint"),
        )
        if not prov_result.is_valid:
            raise ExperimentValidationError(
                "DATASET_PROVENANCE_REJECTED: " + "; ".join(prov_result.errors)
            )

        cost_profile = resolve_cost_model_profile(cost_model_id, cost_model_version)
        stat_dict, stat_fp, ann_dict = normalize_stat_and_annualization_configs(
            stat_config_input=stat_config_in,
            annualization_input=ann_config_in,
        )

        next_payload = build_canonical_experiment_payload(
            instrument=instrument,
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            timeframe=timeframe,
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256,
            sample_start_utc=sample_start,
            sample_end_utc=sample_end,
            entry_config=entry_config,
            exit_config=exit_config,
            risk_config=risk_config,
            cost_model_id=cost_profile["cost_model_id"],
            cost_model_version=cost_profile["cost_model_version"],
            cost_model_fingerprint=cost_profile["cost_model_fingerprint"],
            stat_config=stat_dict,
            annualization_config=ann_dict,
            random_seed=random_seed,
            software_git_commit=exp.software_git_commit,
        )
        new_fp = compute_canonical_config_hash(next_payload)
        diff_summary = compute_experiment_diff(prev_snapshot, next_payload)
        now_utc = datetime.now(timezone.utc)

        # If edited while READY, revert to DRAFT until explicitly re-validated as READY
        new_status = ExperimentStatus.DRAFT.value if exp.status == ExperimentStatus.READY.value else exp.status

        exp.name = new_name
        exp.description = description
        exp.status = new_status
        exp.instrument = instrument
        exp.strategy_id = strategy_id
        exp.strategy_version = strategy_version
        exp.timeframe = timeframe
        exp.dataset_id = dataset_id
        exp.dataset_revision = dataset_revision
        exp.dataset_sha256 = dataset_sha256.lower()
        exp.sample_start_utc = sample_start if sample_start.tzinfo else sample_start.replace(tzinfo=timezone.utc)
        exp.sample_end_utc = sample_end if sample_end.tzinfo else sample_end.replace(tzinfo=timezone.utc)
        exp.data_quality_status = prov_result.data_quality_status
        exp.eligibility_status = prov_result.eligibility_status
        exp.provenance_validation_status = prov_result.validation_status
        exp.provenance_checks_json = prov_result.to_dict()
        exp.entry_config = sanitize_json_payload(entry_config)
        exp.exit_config = sanitize_json_payload(exit_config)
        exp.risk_config = sanitize_json_payload(risk_config)
        exp.cost_model_id = cost_profile["cost_model_id"]
        exp.cost_model_version = cost_profile["cost_model_version"]
        exp.cost_model_fingerprint = cost_profile["cost_model_fingerprint"]
        exp.stat_config = stat_dict
        exp.stat_config_fingerprint = stat_fp
        exp.annualization_config = ann_dict
        exp.random_seed = random_seed
        exp.config_fingerprint = new_fp
        exp.current_revision += 1
        exp.updated_by = actor
        exp.updated_at_utc = now_utc

        rev = ResearchExperimentRevision(
            id=str(uuid.uuid4()),
            experiment_id=exp.id,
            revision_number=exp.current_revision,
            action="UPDATED",
            previous_status=prev_status,
            new_status=new_status,
            config_fingerprint=new_fp,
            configuration_snapshot=next_payload,
            diff_summary=diff_summary,
            change_reason=change_reason or "Configuration edited",
            actor=actor,
            created_at_utc=now_utc,
        )
        db.add(rev)
        await db.flush()
        return await cls.get_experiment(db, exp.id)  # type: ignore

    @classmethod
    async def clone_experiment(
        cls,
        db: AsyncSession,
        source_experiment_id: str,
        *,
        new_name: Optional[str],
        actor: str,
        catalog: Optional[ResearchDatasetCatalog] = None,
    ) -> ResearchExperiment:
        """Clones an existing experiment's configuration into a new DRAFT experiment."""
        src = await cls.get_experiment(db, source_experiment_id)
        if not src:
            raise ExperimentValidationError(f"Source experiment '{source_experiment_id}' not found.")

        clone_name = (new_name or f"{src.name} (Clone)").strip()
        cloned = await cls.create_experiment(
            db,
            name=clone_name,
            description=src.description,
            instrument=src.instrument,
            strategy_id=src.strategy_id,
            strategy_version=src.strategy_version,
            timeframe=src.timeframe,
            dataset_id=src.dataset_id,
            dataset_revision=src.dataset_revision,
            dataset_sha256=src.dataset_sha256,
            sample_start_utc=src.sample_start_utc,
            sample_end_utc=src.sample_end_utc,
            entry_config=dict(src.entry_config),
            exit_config=dict(src.exit_config),
            risk_config=dict(src.risk_config),
            cost_model_id=src.cost_model_id,
            cost_model_version=src.cost_model_version,
            stat_config=dict(src.stat_config),
            annualization_config=dict(src.annualization_config),
            random_seed=src.random_seed,
            initial_status=ExperimentStatus.DRAFT.value,
            software_git_commit_override=src.software_git_commit,
            actor=actor,
            catalog=catalog,
            change_reason=f"Cloned from experiment {src.experiment_code} ({src.id})",
        )
        cloned.parent_experiment_id = src.id
        if cloned.revisions:
            # Record action context without mutating revision row directly;
            # parent_experiment_id is persisted on cloned experiment header.
            pass
        await db.flush()
        return await cls.get_experiment(db, cloned.id)  # type: ignore

    @classmethod
    async def transition_experiment(
        cls,
        db: AsyncSession,
        experiment_id: str,
        *,
        target_status: str,
        actor: str,
        reason: Optional[str] = None,
        execution_evidence: Optional[Dict[str, Any]] = None,
        result_data: Optional[Dict[str, Any]] = None,
        catalog: Optional[ResearchDatasetCatalog] = None,
        require_validation_plan: bool = False,
    ) -> ResearchExperiment:
        """
        Transitions experiment status according to institutional governance rules:
        - DRAFT cannot skip READY to COMPLETED.
        - COMPLETED strictly requires verified execution evidence + matching model fingerprints +
          zero BLOCKED validation plans (and a leak-free validation plan when linked/required), then locks record.
        - READY requires passing provenance validation.
        - COMPLETED records are strictly immutable and cannot transition back or be altered.
        """
        exp = await cls.get_experiment(db, experiment_id)
        if not exp:
            raise ExperimentValidationError(f"Experiment '{experiment_id}' not found.")

        if exp.is_locked or exp.status == ExperimentStatus.COMPLETED.value:
            raise ExperimentImmutabilityViolationError(
                f"IMMUTABILITY_VIOLATION: Completed experiment '{exp.experiment_code}' is immutable and cannot change state."
            )

        if exp.status == ExperimentStatus.ARCHIVED.value:
            raise ExperimentImmutabilityViolationError(
                f"IMMUTABILITY_VIOLATION: Archived experiment '{exp.experiment_code}' cannot transition state."
            )

        target = target_status.upper()
        try:
            ExperimentStatus(target)
        except ValueError:
            raise ExperimentValidationError(f"Invalid experiment state '{target_status}'.")

        allowed_map = {
            ExperimentStatus.DRAFT.value: {ExperimentStatus.READY.value, ExperimentStatus.BLOCKED.value, ExperimentStatus.ARCHIVED.value, ExperimentStatus.FAILED.value},
            ExperimentStatus.READY.value: {ExperimentStatus.DRAFT.value, ExperimentStatus.BLOCKED.value, ExperimentStatus.COMPLETED.value, ExperimentStatus.FAILED.value, ExperimentStatus.ARCHIVED.value},
            ExperimentStatus.BLOCKED.value: {ExperimentStatus.DRAFT.value, ExperimentStatus.READY.value, ExperimentStatus.FAILED.value, ExperimentStatus.ARCHIVED.value},
            ExperimentStatus.FAILED.value: {ExperimentStatus.DRAFT.value, ExperimentStatus.ARCHIVED.value},
        }
        if target not in allowed_map.get(exp.status, set()):
            raise ExperimentValidationError(
                f"INVALID_TRANSITION: Cannot transition from '{exp.status}' to '{target}'."
            )

        if target == ExperimentStatus.READY.value:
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
                raise ExperimentValidationError(
                    "READY_BLOCKED_PROVENANCE: " + "; ".join(prov.errors)
                )

        now_utc = datetime.now(timezone.utc)
        if target == ExperimentStatus.COMPLETED.value:
            ev_hash, sanitized_ev = _validate_execution_evidence(execution_evidence, result_data, exp)

            # Cross-Engine Gate (Phase 15.5): enforce linked Validation Plan integrity
            val_plan_id = sanitized_ev.get("validation_plan_id") or result_data.get("validation_plan_id")  # type: ignore
            if val_plan_id:
                vp_stmt = select(ExperimentValidationPlan).where(ExperimentValidationPlan.id == str(val_plan_id))
                vp = (await db.execute(vp_stmt)).scalar_one_or_none()
                if not vp or vp.experiment_id != exp.id:
                    raise ExperimentValidationError(
                        f"VALIDATION_PLAN_MISMATCH: Validation plan '{val_plan_id}' does not belong to experiment '{exp.experiment_code}'."
                    )
            else:
                vp_stmt = (
                    select(ExperimentValidationPlan)
                    .where(ExperimentValidationPlan.experiment_id == exp.id)
                    .order_by(ExperimentValidationPlan.created_at_utc.desc())
                    .limit(1)
                )
                vp = (await db.execute(vp_stmt)).scalar_one_or_none()

            if vp is not None:
                if vp.status == "BLOCKED" or not vp.is_leak_free:
                    raise ExperimentValidationError(
                        f"BLOCKED_VALIDATION_PLAN: Linked validation plan '{vp.id}' is BLOCKED or has leakage findings and cannot produce an approved result."
                    )
                if vp.dataset_sha256 != exp.dataset_sha256 or vp.dataset_revision != exp.dataset_revision:
                    raise ExperimentValidationError(
                        "STALE_VALIDATION_PLAN: Linked validation plan dataset SHA-256 or revision no longer matches experiment configuration."
                    )
            elif require_validation_plan:
                raise ExperimentValidationError(
                    "VALIDATION_PLAN_REQUIRED: End-to-end completion requires an approved leak-free validation plan."
                )

            exp.execution_evidence_json = sanitized_ev
            exp.is_locked = True

            # Persist standardized verified result record
            res_row = ResearchExperimentResult(
                id=str(uuid.uuid4()),
                experiment_id=exp.id,
                gross_pnl_usd=result_data.get("gross_pnl_usd"),
                net_pnl_usd=result_data.get("net_pnl_usd"),
                expectancy_usd=result_data.get("expectancy_usd"),
                profit_factor=result_data.get("profit_factor"),
                profit_factor_status=result_data.get("profit_factor_status"),
                win_rate=result_data.get("win_rate"),
                max_drawdown_usd=result_data.get("max_drawdown_usd"),
                max_drawdown_pct=result_data.get("max_drawdown_pct"),
                sharpe_ratio=result_data.get("sharpe_ratio"),
                sortino_ratio=result_data.get("sortino_ratio"),
                calmar_ratio=result_data.get("calmar_ratio"),
                confidence_intervals_json=sanitize_json_payload(result_data.get("confidence_intervals_json")),
                effective_sample_size=result_data.get("effective_sample_size"),
                trade_count=int(result_data.get("trade_count", 0)),
                total_transaction_costs_usd=result_data.get("total_transaction_costs_usd"),
                financing_cost_completeness=str(result_data.get("financing_cost_completeness", "UNAVAILABLE_COST")),
                validation_status=str(result_data.get("validation_status", "VERIFIED")),
                cost_model_fingerprint=exp.cost_model_fingerprint,
                statistical_model_fingerprint=exp.stat_config_fingerprint,
                execution_evidence_hash=ev_hash,
                recorded_at_utc=now_utc,
            )
            db.add(res_row)

        prev_status = exp.status
        exp.status = target
        exp.current_revision += 1
        exp.updated_by = actor
        exp.updated_at_utc = now_utc

        latest_snap = exp.revisions[-1].configuration_snapshot if exp.revisions else {}
        rev = ResearchExperimentRevision(
            id=str(uuid.uuid4()),
            experiment_id=exp.id,
            revision_number=exp.current_revision,
            action="ARCHIVED" if target == ExperimentStatus.ARCHIVED.value else "TRANSITIONED",
            previous_status=prev_status,
            new_status=target,
            config_fingerprint=exp.config_fingerprint,
            configuration_snapshot=latest_snap,
            diff_summary={"status": {"from": prev_status, "to": target}},
            change_reason=reason or f"State transition {prev_status} -> {target}",
            actor=actor,
            created_at_utc=now_utc,
        )
        db.add(rev)
        await db.flush()
        return await cls.get_experiment(db, exp.id)  # type: ignore

    @classmethod
    async def compare_experiments(
        cls,
        db: AsyncSession,
        experiment_ids: List[str],
    ) -> Dict[str, Any]:
        """
        Compares 2+ experiments across configuration diffs, dataset provenance,
        cost sensitivity, statistical uncertainty, sample size, and verified results.
        Never ranks incomplete or statistically incomparable experiments as equivalent.
        """
        unique_ids = list(dict.fromkeys(experiment_ids))
        if len(unique_ids) < 2:
            raise ExperimentValidationError("At least 2 distinct experiments are required for comparison.")

        experiments: List[ResearchExperiment] = []
        for eid in unique_ids:
            exp = await cls.get_experiment(db, eid)
            if not exp:
                raise ExperimentValidationError(f"Experiment '{eid}' not found.")
            experiments.append(exp)

        incomparability_reasons: List[str] = []
        instruments = {e.instrument for e in experiments}
        timeframes = {e.timeframe for e in experiments}
        datasets = {(e.dataset_id, e.dataset_revision, e.dataset_sha256) for e in experiments}
        date_ranges = {(e.sample_start_utc.isoformat(), e.sample_end_utc.isoformat()) for e in experiments}
        cost_models = {(e.cost_model_id, e.cost_model_fingerprint) for e in experiments}

        if len(instruments) > 1:
            incomparability_reasons.append(f"MISMATCHED_INSTRUMENTS: {sorted(instruments)}")
        if len(timeframes) > 1:
            incomparability_reasons.append(f"MISMATCHED_TIMEFRAMES: {sorted(timeframes)}")
        if len(datasets) > 1:
            incomparability_reasons.append("MISMATCHED_DATASET_PROVENANCE: Experiments reference different dataset revisions or checksums.")
        if len(date_ranges) > 1:
            incomparability_reasons.append("MISMATCHED_SAMPLE_WINDOWS: Sample start/end boundaries differ across experiments.")

        incomplete_results = [e.experiment_code for e in experiments if e.status != ExperimentStatus.COMPLETED.value or e.result is None]
        if incomplete_results:
            incomparability_reasons.append(
                f"NO_VERIFIED_RESULTS: Ranking disabled because experiments lack verified execution results: {incomplete_results}."
            )

        incomplete_financing = [
            e.experiment_code
            for e in experiments
            if e.result is not None and e.result.financing_cost_completeness != "COMPLETE"
        ]
        if incomplete_financing:
            incomparability_reasons.append(
                f"INCOMPLETE_FINANCING_COSTS: Net performance ranking disabled due to incomplete financing costs in: {incomplete_financing}."
            )

        baseline = experiments[0]
        base_snap = baseline.revisions[-1].configuration_snapshot if baseline.revisions else {}

        items: List[Dict[str, Any]] = []
        for exp in experiments:
            snap = exp.revisions[-1].configuration_snapshot if exp.revisions else {}
            diff_vs_base = {} if exp.id == baseline.id else compute_experiment_diff(base_snap, snap)
            cost_prof = resolve_cost_model_profile(exp.cost_model_id, exp.cost_model_version)
            res = exp.result
            items.append({
                "experiment_id": exp.id,
                "experiment_code": exp.experiment_code,
                "name": exp.name,
                "status": exp.status,
                "config_fingerprint": exp.config_fingerprint,
                "provenance": {
                    "instrument": exp.instrument,
                    "timeframe": exp.timeframe,
                    "dataset_id": exp.dataset_id,
                    "dataset_revision": exp.dataset_revision,
                    "dataset_sha256": exp.dataset_sha256,
                    "sample_start_utc": exp.sample_start_utc.isoformat(),
                    "sample_end_utc": exp.sample_end_utc.isoformat(),
                    "data_quality_status": exp.data_quality_status,
                    "eligibility_status": exp.eligibility_status,
                },
                "cost_model": cost_prof,
                "statistical_config": exp.stat_config,
                "annualization_config": exp.annualization_config,
                "diff_vs_baseline": diff_vs_base,
                "verified_result": (
                    {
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
                        "cost_model_fingerprint": res.cost_model_fingerprint,
                        "statistical_model_fingerprint": res.statistical_model_fingerprint,
                    }
                    if res is not None
                    else None
                ),
            })

        is_comparable = len(incomparability_reasons) == 0
        ranking_permitted = is_comparable and all(
            e.status == ExperimentStatus.COMPLETED.value and e.result is not None for e in experiments
        )

        return {
            "baseline_experiment_id": baseline.id,
            "is_comparable": is_comparable,
            "ranking_permitted": ranking_permitted,
            "cost_models_differ": len(cost_models) > 1,
            "incomparability_reasons": incomparability_reasons,
            "experiments": items,
        }
