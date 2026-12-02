"""
Phase 15.4.4: Chronological Walk-Forward Split, Purging, and Embargo Engine.

Implements:
- Expanding-window, Rolling-window, and Fixed-duration chronological splits.
- Strict Train / Validation / optional Test partitioning with configurable gaps.
- Label-interval-aware purging (feature obs, label start, label end, info availability).
- Configurable post-boundary embargo (TIME_BASED, OBSERVATION_BASED, LABEL_HORIZON_AWARE).
- Comprehensive structural leakage checks blocking invalid or leaky plans.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import uuid
import numpy as np

from backend.app.quant.experiments.provenance import (
    compute_canonical_config_hash,
    get_software_provenance,
)
from backend.app.quant.validation.leakage_detector import (
    STANDARD_METHODOLOGY_DISCLOSURES,
    detect_fold_boundary_leakage,
    detect_global_dataset_leakage,
)
from backend.app.quant.validation.schemas import (
    EmbargoConfig,
    EmbargoMode,
    FoldIntegrityManifest,
    LeakageFinding,
    LeakageSeverity,
    ObservationTimestampRecord,
    PreprocessorProvenance,
    PurgeConfig,
    SplitConfiguration,
    SplitMethod,
    ValidationPlanReport,
)


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def generate_synthetic_timeline(
    *,
    start_utc: datetime,
    num_observations: int,
    step_seconds: float = 300.0,
    label_horizon_seconds: float = 1200.0,
    info_latency_seconds: float = 0.1,
) -> List[ObservationTimestampRecord]:
    """
    Helper generating clean, timezone-aware synthetic time-series observation records
    strictly labeled for validation infrastructure testing and previews.
    """
    base = _to_utc(start_utc)
    records: List[ObservationTimestampRecord] = []
    for i in range(num_observations):
        obs_dt = base + timedelta(seconds=i * step_seconds)
        lstart = obs_dt + timedelta(seconds=60.0)
        lend = obs_dt + timedelta(seconds=label_horizon_seconds)
        avail = lend + timedelta(seconds=info_latency_seconds)
        records.append(
            ObservationTimestampRecord(
                index=i,
                observation_timestamp_utc=obs_dt,
                label_start_timestamp_utc=lstart,
                label_end_timestamp_utc=lend,
                information_available_utc=avail,
            )
        )
    return records


class InstitutionalValidationEngine:
    """
    Chronological validation planner enforcing label-interval purging, post-boundary embargo,
    leakage detection, and deterministic SHA-256 configuration fingerprinting.
    """

    SOFTWARE_VERSION = "15.4.4"

    @classmethod
    def resolve_embargo_timedelta(
        cls,
        embargo_config: EmbargoConfig,
        records: Sequence[ObservationTimestampRecord],
    ) -> Tuple[timedelta, Optional[int]]:
        """
        Resolves effective post-boundary embargo duration (timedelta) or observation count.
        """
        if embargo_config.mode == EmbargoMode.TIME_BASED:
            return timedelta(seconds=embargo_config.embargo_duration_seconds), None

        if embargo_config.mode == EmbargoMode.OBSERVATION_BASED:
            return timedelta(seconds=0.0), int(embargo_config.embargo_observations or 0)

        # LABEL_HORIZON_AWARE: derive from maximum observed label horizon
        max_horizon_sec = 0.0
        for rec in records:
            if rec.observation_timestamp_utc and rec.label_end_timestamp_utc:
                obs = _to_utc(rec.observation_timestamp_utc)
                lend = _to_utc(rec.label_end_timestamp_utc)
                h = max(0.0, (lend - obs).total_seconds())
                if h > max_horizon_sec:
                    max_horizon_sec = h
        effective_sec = max_horizon_sec * float(embargo_config.label_horizon_multiplier)
        return timedelta(seconds=effective_sec), None

    @classmethod
    def build_validation_plan(
        cls,
        *,
        records: Sequence[ObservationTimestampRecord],
        split_config: SplitConfiguration,
        dataset_id: str,
        dataset_revision: int,
        dataset_sha256: str,
        experiment_id: Optional[str] = None,
        feature_columns: Optional[Sequence[str]] = None,
        feature_source_timestamps: Optional[Sequence[Optional[datetime]]] = None,
        feature_matrix: Optional[np.ndarray] = None,
        target_values: Optional[np.ndarray] = None,
        preprocessor_provenance: Optional[PreprocessorProvenance] = None,
        feature_generator_probe: Optional[Callable[[np.ndarray], np.ndarray]] = None,
        probe_raw_inputs: Optional[np.ndarray] = None,
        software_git_commit_override: Optional[str] = None,
    ) -> ValidationPlanReport:
        """
        Audits dataset causal integrity, builds chronological purged/embargoed folds,
        and emits an immutable cryptographic ValidationPlanReport.
        """
        sw_prov = get_software_provenance(app_version=cls.SOFTWARE_VERSION)
        git_commit = software_git_commit_override if software_git_commit_override is not None else sw_prov.git_commit

        split_fp = split_config.compute_fingerprint()
        embargo_fp = split_config.embargo_config.compute_fingerprint()
        dataset_fp = compute_canonical_config_hash({
            "dataset_id": dataset_id,
            "dataset_revision": dataset_revision,
            "dataset_sha256": dataset_sha256,
        })

        # 1. Run global dataset & preprocessing leakage checks
        global_findings = detect_global_dataset_leakage(
            records=records,
            feature_columns=feature_columns,
            feature_source_timestamps=feature_source_timestamps,
            feature_matrix=feature_matrix,
            target_values=target_values,
            preprocessor_provenance=preprocessor_provenance,
            feature_generator_probe=feature_generator_probe,
            probe_raw_inputs=probe_raw_inputs,
        )

        # If timestamps are fundamentally missing/corrupt/unsorted, fail closed as BLOCKED immediately
        fatal_temporal_codes = {
            "EMPTY_DATASET",
            "MISSING_INFO_AVAILABILITY_TIMESTAMPS",
            "INVALID_CHRONOLOGICAL_ORDERING",
            "INVALID_INFO_AVAILABILITY_PRECEDES_OBS",
        }
        if any(f.check_code in fatal_temporal_codes for f in global_findings):
            return ValidationPlanReport(
                validation_id=str(uuid.uuid4()),
                experiment_id=experiment_id,
                dataset_id=dataset_id,
                dataset_revision=dataset_revision,
                dataset_sha256=dataset_sha256,
                split_config=split_config,
                split_config_fingerprint=split_fp,
                embargo_fingerprint=embargo_fp,
                software_version=cls.SOFTWARE_VERSION,
                software_git_commit=git_commit,
                overall_status="BLOCKED",
                is_leak_free=False,
                total_observations=len(records),
                folds=[],
                global_leakage_findings=global_findings,
                methodology_disclosures=list(STANDARD_METHODOLOGY_DISCLOSURES),
            )

        # Extract sorted UTC timestamps
        n = len(records)
        obs_dts = [_to_utc(r.observation_timestamp_utc) for r in records]  # type: ignore
        lstart_dts = [_to_utc(r.label_start_timestamp_utc) if r.label_start_timestamp_utc else obs_dts[i] for i, r in enumerate(records)]
        lend_dts = [_to_utc(r.label_end_timestamp_utc) if r.label_end_timestamp_utc else obs_dts[i] for i, r in enumerate(records)]
        avail_dts = [_to_utc(r.information_available_utc) if r.information_available_utc else lend_dts[i] for i, r in enumerate(records)]

        t_min = obs_dts[0]
        t_max = obs_dts[-1]

        train_td = timedelta(seconds=split_config.train_window_seconds)
        val_td = timedelta(seconds=split_config.validation_window_seconds)
        test_td = timedelta(seconds=split_config.test_window_seconds)
        tv_gap_td = timedelta(seconds=split_config.train_val_gap_seconds)
        vt_gap_td = timedelta(seconds=split_config.val_test_gap_seconds)
        embargo_td, embargo_obs_count = cls.resolve_embargo_timedelta(split_config.embargo_config, records)

        if split_config.step_seconds is not None:
            step_td = timedelta(seconds=split_config.step_seconds)
        elif split_config.split_method == SplitMethod.FIXED_DURATION:
            total_block = train_td + tv_gap_td + val_td + (vt_gap_td + test_td if test_td.total_seconds() > 0 else timedelta(0)) + embargo_td
            step_td = total_block
        elif test_td.total_seconds() > 0:
            step_td = test_td
        else:
            step_td = val_td

        purge_cfg = split_config.purge_config
        margin_td = timedelta(seconds=purge_cfg.safety_margin_seconds)

        # 2. Construct candidate folds
        folds: List[FoldIntegrityManifest] = []
        fold_idx = 0
        prior_eval_end: Optional[datetime] = None

        while True:
            if split_config.max_folds is not None and fold_idx >= split_config.max_folds:
                break

            if split_config.split_method == SplitMethod.EXPANDING_WINDOW:
                raw_train_start = t_min
                raw_train_end = t_min + train_td + (fold_idx * step_td)
                val_start = raw_train_end + tv_gap_td
            elif split_config.split_method == SplitMethod.ROLLING_WINDOW:
                raw_train_end = t_min + train_td + (fold_idx * step_td)
                raw_train_start = raw_train_end - train_td
                val_start = raw_train_end + tv_gap_td
            else:  # FIXED_DURATION
                raw_train_start = t_min + (fold_idx * step_td)
                raw_train_end = raw_train_start + train_td
                val_start = raw_train_end + tv_gap_td

            val_end = val_start + val_td
            has_test = test_td.total_seconds() > 0

            if has_test:
                test_start = val_end + vt_gap_td
                test_end = test_start + test_td
                eval_horizon_end = test_end
            else:
                test_start = None
                test_end = None
                eval_horizon_end = val_end

            # Stop once the evaluation window starts past t_max (or no validation observations remain)
            if val_start > t_max:
                break
            if has_test and test_start is not None and test_start > t_max and fold_idx > 0:
                break

            # Raw candidate selections
            raw_train_indices = [i for i in range(n) if raw_train_start <= obs_dts[i] < raw_train_end]
            val_indices_raw = [i for i in range(n) if val_start <= obs_dts[i] < val_end]

            if len(val_indices_raw) == 0:
                break

            # If we are doing 3-way splits and there are no test observations left when rolling past end, stop
            if has_test and test_start is not None and test_end is not None:
                test_indices_raw = [i for i in range(n) if test_start <= obs_dts[i] < test_end]
            else:
                test_indices_raw = []

            # 3. Apply post-boundary embargo BEFORE / AFTER evaluation partitions
            embargoed_indices: List[int] = []
            embargo_start_dt: Optional[datetime] = None
            embargo_end_dt: Optional[datetime] = None

            # 3a. Between Val end and Test start (if test_window > 0)
            if has_test and test_indices_raw:
                if embargo_obs_count is not None and embargo_obs_count > 0:
                    emb_from_test = test_indices_raw[:embargo_obs_count]
                    test_indices_after_emb = test_indices_raw[embargo_obs_count:]
                    embargoed_indices.extend(emb_from_test)
                    if emb_from_test:
                        embargo_start_dt = obs_dts[emb_from_test[0]]
                        embargo_end_dt = obs_dts[emb_from_test[-1]]
                elif embargo_td.total_seconds() > 0:
                    emb_cut = val_end + embargo_td
                    emb_from_test = [i for i in test_indices_raw if obs_dts[i] < emb_cut]
                    test_indices_after_emb = [i for i in test_indices_raw if obs_dts[i] >= emb_cut]
                    embargoed_indices.extend(emb_from_test)
                    if emb_from_test:
                        embargo_start_dt = obs_dts[emb_from_test[0]]
                        embargo_end_dt = obs_dts[emb_from_test[-1]]
                else:
                    test_indices_after_emb = test_indices_raw
            else:
                test_indices_after_emb = []
                # Record post-validation embargo buffer zone following val_end
                if embargo_obs_count is not None and embargo_obs_count > 0:
                    post_val = [i for i in range(n) if obs_dts[i] >= val_end]
                    emb_zone = post_val[:embargo_obs_count]
                    embargoed_indices.extend(emb_zone)
                    if emb_zone:
                        embargo_start_dt = obs_dts[emb_zone[0]]
                        embargo_end_dt = obs_dts[emb_zone[-1]]
                elif embargo_td.total_seconds() > 0:
                    emb_cut = val_end + embargo_td
                    emb_zone = [i for i in range(n) if val_end <= obs_dts[i] < emb_cut]
                    embargoed_indices.extend(emb_zone)
                    if emb_zone:
                        embargo_start_dt = obs_dts[emb_zone[0]]
                        embargo_end_dt = obs_dts[emb_zone[-1]]

            # Also exclude any training indices falling inside embargo immediately following previous fold's eval_end
            embargo_train_excluded: set[int] = set()
            if prior_eval_end is not None:
                if embargo_obs_count is not None and embargo_obs_count > 0:
                    after_prev = [i for i in raw_train_indices if obs_dts[i] >= prior_eval_end]
                    for idx_ex in after_prev[:embargo_obs_count]:
                        embargo_train_excluded.add(idx_ex)
                elif embargo_td.total_seconds() > 0:
                    prev_cut = prior_eval_end + embargo_td
                    for idx_ex in raw_train_indices:
                        if prior_eval_end <= obs_dts[idx_ex] < prev_cut:
                            embargo_train_excluded.add(idx_ex)

            for ex_idx in sorted(embargo_train_excluded):
                if ex_idx not in embargoed_indices:
                    embargoed_indices.append(ex_idx)

            # 4. Apply Label-Interval-Aware Purging on Training vs Validation
            purged_indices: List[int] = []
            overlapping_train_count = 0
            final_train_indices: List[int] = []

            for i in raw_train_indices:
                if i in embargo_train_excluded:
                    continue
                label_overlaps = (lend_dts[i] + margin_td) >= val_start
                info_overlaps = (avail_dts[i] + margin_td) >= val_start
                is_overlap = (
                    (purge_cfg.purge_on_label_overlap and label_overlaps)
                    or (purge_cfg.purge_on_info_availability and info_overlaps)
                )
                if is_overlap:
                    overlapping_train_count += 1
                    if purge_cfg.enabled:
                        purged_indices.append(i)
                        continue
                final_train_indices.append(i)

            # Also apply label-interval-aware purging on Validation vs Test (if test_window > 0)
            final_val_indices: List[int] = []
            if has_test and test_indices_after_emb:
                eff_test_start = obs_dts[test_indices_after_emb[0]]
                for i in val_indices_raw:
                    label_overlaps_test = (lend_dts[i] + margin_td) >= eff_test_start
                    info_overlaps_test = (avail_dts[i] + margin_td) >= eff_test_start
                    is_v_overlap = (
                        (purge_cfg.purge_on_label_overlap and label_overlaps_test)
                        or (purge_cfg.purge_on_info_availability and info_overlaps_test)
                    )
                    if is_v_overlap:
                        overlapping_train_count += 1
                        if purge_cfg.enabled:
                            purged_indices.append(i)
                            continue
                    final_val_indices.append(i)
            else:
                final_val_indices = val_indices_raw

            # 5. Fold-level structural leakage & boundary checks
            fold_id = f"fold_{fold_idx + 1}_{split_config.split_method.value.lower()}"
            fold_findings = detect_fold_boundary_leakage(
                fold_id=fold_id,
                records=records,
                train_indices=final_train_indices,
                validation_indices=final_val_indices,
                test_indices=test_indices_after_emb,
                preprocessor_provenance=preprocessor_provenance,
            )

            if len(final_train_indices) == 0:
                fold_findings.append(
                    LeakageFinding(
                        check_code="EMPTY_TRAINING_PARTITION",
                        severity=LeakageSeverity.CRITICAL,
                        message=f"Fold {fold_id} has 0 training observations remaining after purging/embargo.",
                        affected_count=0,
                        fold_id=fold_id,
                    )
                )

            fold_has_blocking = any(
                f.severity in (LeakageSeverity.CRITICAL, LeakageSeverity.HIGH)
                for f in fold_findings
            )
            global_has_blocking = any(
                f.severity in (LeakageSeverity.CRITICAL, LeakageSeverity.HIGH)
                for f in global_findings
            )
            fold_leak_free = (not fold_has_blocking) and (not global_has_blocking)

            train_interval = (
                (obs_dts[final_train_indices[0]].isoformat(), obs_dts[final_train_indices[-1]].isoformat())
                if final_train_indices
                else (raw_train_start.isoformat(), raw_train_end.isoformat())
            )
            val_interval = (
                (obs_dts[final_val_indices[0]].isoformat(), obs_dts[final_val_indices[-1]].isoformat())
                if final_val_indices
                else (val_start.isoformat(), val_end.isoformat())
            )
            test_interval = (
                (obs_dts[test_indices_after_emb[0]].isoformat(), obs_dts[test_indices_after_emb[-1]].isoformat())
                if test_indices_after_emb
                else None
            )
            purged_interval = (
                (obs_dts[min(purged_indices)].isoformat(), obs_dts[max(purged_indices)].isoformat())
                if purged_indices
                else None
            )
            embargo_interval = (
                (embargo_start_dt.isoformat(), embargo_end_dt.isoformat())
                if embargo_start_dt and embargo_end_dt
                else None
            )

            folds.append(
                FoldIntegrityManifest(
                    fold_id=fold_id,
                    fold_index=fold_idx + 1,
                    split_method=split_config.split_method.value,
                    train_interval_utc=train_interval,
                    validation_interval_utc=val_interval,
                    test_interval_utc=test_interval,
                    raw_train_count=len(raw_train_indices),
                    train_count=len(final_train_indices),
                    validation_count=len(final_val_indices),
                    test_count=len(test_indices_after_emb),
                    purged_count=len(purged_indices),
                    embargoed_count=len(embargoed_indices),
                    label_overlap_count=overlapping_train_count,
                    purged_interval_utc=purged_interval,
                    embargoed_interval_utc=embargo_interval,
                    leakage_findings=fold_findings,
                    is_leak_free=fold_leak_free,
                    status="VALID" if fold_leak_free else "BLOCKED",
                    dataset_fingerprint=dataset_fp,
                    split_config_fingerprint=split_fp,
                    train_indices=final_train_indices,
                    validation_indices=final_val_indices,
                    test_indices=test_indices_after_emb,
                    purged_indices=sorted(purged_indices),
                    embargoed_indices=sorted(embargoed_indices),
                )
            )

            prior_eval_end = eval_horizon_end
            fold_idx += 1

        if len(folds) == 0:
            global_findings.append(
                LeakageFinding(
                    check_code="INSUFFICIENT_TIMELINE_FOR_SPLITS",
                    severity=LeakageSeverity.CRITICAL,
                    message="Dataset timeline is too short to form a complete Train + Validation (+ Test) chronological fold.",
                    affected_count=n,
                )
            )

        any_global_block = any(
            f.severity in (LeakageSeverity.CRITICAL, LeakageSeverity.HIGH) for f in global_findings
        )
        any_fold_block = any(not fld.is_leak_free for fld in folds)
        overall_clean = (len(folds) > 0) and (not any_global_block) and (not any_fold_block)

        return ValidationPlanReport(
            validation_id=str(uuid.uuid4()),
            experiment_id=experiment_id,
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256,
            split_config=split_config,
            split_config_fingerprint=split_fp,
            embargo_fingerprint=embargo_fp,
            software_version=cls.SOFTWARE_VERSION,
            software_git_commit=git_commit,
            overall_status="READY" if overall_clean else "BLOCKED",
            is_leak_free=overall_clean,
            total_observations=n,
            folds=folds,
            global_leakage_findings=global_findings,
            methodology_disclosures=list(STANDARD_METHODOLOGY_DISCLOSURES),
        )
