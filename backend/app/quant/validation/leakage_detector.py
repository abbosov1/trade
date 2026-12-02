"""
Phase 15.4.4: Structural Feature, Label, Preprocessing & Boundary Leakage Detector.

Implements explicit defensive checks for:
1. Missing / timezone-naive information-availability timestamps.
2. Invalid chronological ordering.
3. Duplicate timestamps or malformed/overlapping label intervals.
4. Future timestamps embedded in features.
5. Features generated using future observations (naming & optional causal perturbation probe).
6. Target leakage (reusing Phase 4 ML schema allowlist/target prohibitions & collinearity check).
7. Preprocessing fitted outside training partitions.
8. Non-causal normalization leakage.
9. Data or label intervals crossing partition boundaries.

Methodological Caveat:
Automated structural checks cannot guarantee detection of every subtle semantic or
model-induced form of data leakage (e.g., survivorship bias, regime hand-tuning, or
multiple-testing overfitting across iterations).
"""

from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd

from backend.app.quant.ml.schemas import TARGET_COLUMNS, TargetLeakageError, validate_feature_columns
from backend.app.quant.timing import TimezoneValidationError, validate_decision_timestamp
from backend.app.quant.validation.schemas import (
    LeakageFinding,
    LeakageSeverity,
    ObservationTimestampRecord,
    PreprocessorProvenance,
)


FORBIDDEN_FUTURE_FEATURE_PREFIXES: Tuple[str, ...] = (
    "lead_",
    "future_",
    "next_",
    "forward_",
    "t_plus_",
    "target_",
    "label_",
)

STANDARD_METHODOLOGY_DISCLOSURES: List[str] = [
    "TEMPORAL_DEPENDENCE_DISCLOSURE: Chronological validation preserves time ordering, but financial returns exhibit autocorrelation and volatility clustering; observations are NOT IID.",
    "PURGING_LIMITATION_DISCLOSURE: Purging removes training labels whose intervals overlap evaluation windows, but multi-period features (e.g., long EMAs) carry shared macro state across boundaries.",
    "EMBARGO_LIMITATION_DISCLOSURE: Post-boundary embargo attenuates short-horizon serial correlation; it does not eliminate long-memory regime drift or structural breaks.",
    "AUTOMATED_DETECTION_LIMITATION: Automated structural leakage checks cannot detect every possible form of leakage (such as survivorship bias, researcher hypothesis snooping, or unrecorded external data leakage).",
]


def _normalize_utc(dt_val: Optional[Any], label: str) -> datetime:
    if dt_val is None or (isinstance(dt_val, float) and np.isnan(dt_val)):
        raise ValueError(f"Missing required timestamp '{label}'")
    ts = validate_decision_timestamp(dt_val)
    return ts.to_pydatetime()


def detect_global_dataset_leakage(
    records: Sequence[ObservationTimestampRecord],
    feature_columns: Optional[Sequence[str]] = None,
    feature_source_timestamps: Optional[Sequence[Optional[datetime]]] = None,
    feature_matrix: Optional[np.ndarray] = None,
    target_values: Optional[np.ndarray] = None,
    preprocessor_provenance: Optional[PreprocessorProvenance] = None,
    feature_generator_probe: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    probe_raw_inputs: Optional[np.ndarray] = None,
) -> List[LeakageFinding]:
    """
    Runs dataset-wide structural leakage and temporal integrity checks prior to split acceptance.
    Any CRITICAL or HIGH finding marks the validation plan BLOCKED.
    """
    findings: List[LeakageFinding] = []
    n = len(records)
    if n == 0:
        findings.append(
            LeakageFinding(
                check_code="EMPTY_DATASET",
                severity=LeakageSeverity.CRITICAL,
                message="Dataset contains zero observations; chronological splits cannot be validated.",
                affected_count=0,
            )
        )
        return findings

    # 1. Missing / naive timestamps & causal info-availability checks
    missing_avail_idx: List[int] = []
    future_info_mismatch_idx: List[int] = []
    invalid_label_interval_idx: List[int] = []
    obs_timestamps: List[Optional[datetime]] = []

    for rec in records:
        try:
            obs_dt = _normalize_utc(rec.observation_timestamp_utc, "observation_timestamp_utc")
            obs_timestamps.append(obs_dt)
        except (ValueError, TimezoneValidationError, TypeError):
            missing_avail_idx.append(rec.index)
            obs_timestamps.append(None)
            continue

        # Check information_available_utc
        if rec.information_available_utc is None:
            missing_avail_idx.append(rec.index)
        else:
            try:
                avail_dt = _normalize_utc(rec.information_available_utc, "information_available_utc")
                if avail_dt < obs_dt:
                    # Information availability claiming to precede observation itself is malformed
                    future_info_mismatch_idx.append(rec.index)
            except (ValueError, TimezoneValidationError, TypeError):
                missing_avail_idx.append(rec.index)

        # Check label_start / label_end validity
        if rec.label_start_timestamp_utc is None or rec.label_end_timestamp_utc is None:
            invalid_label_interval_idx.append(rec.index)
        else:
            try:
                lstart = _normalize_utc(rec.label_start_timestamp_utc, "label_start_timestamp_utc")
                lend = _normalize_utc(rec.label_end_timestamp_utc, "label_end_timestamp_utc")
                if lend < lstart or lstart < obs_dt:
                    invalid_label_interval_idx.append(rec.index)
            except (ValueError, TimezoneValidationError, TypeError):
                invalid_label_interval_idx.append(rec.index)

    if missing_avail_idx:
        findings.append(
            LeakageFinding(
                check_code="MISSING_INFO_AVAILABILITY_TIMESTAMPS",
                severity=LeakageSeverity.CRITICAL,
                message=f"{len(missing_avail_idx)} observation(s) lack valid timezone-aware UTC observation/availability timestamps.",
                affected_count=len(missing_avail_idx),
                affected_indices=missing_avail_idx,
            )
        )

    if future_info_mismatch_idx:
        findings.append(
            LeakageFinding(
                check_code="INVALID_INFO_AVAILABILITY_PRECEDES_OBS",
                severity=LeakageSeverity.CRITICAL,
                message=f"{len(future_info_mismatch_idx)} observation(s) have information_available_utc preceding observation_timestamp_utc.",
                affected_count=len(future_info_mismatch_idx),
                affected_indices=future_info_mismatch_idx,
            )
        )

    if invalid_label_interval_idx:
        findings.append(
            LeakageFinding(
                check_code="DUPLICATE_OR_OVERLAPPING_LABELS",
                severity=LeakageSeverity.CRITICAL,
                message=f"{len(invalid_label_interval_idx)} observation(s) have missing, inverted, or backward label intervals (label_end < label_start or label_start < obs_ts).",
                affected_count=len(invalid_label_interval_idx),
                affected_indices=invalid_label_interval_idx,
            )
        )

    # 2. Chronological ordering & Duplicate timestamps check
    valid_pairs = [(rec.index, dt) for rec, dt in zip(records, obs_timestamps) if dt is not None]
    out_of_order_idx: List[int] = []
    duplicate_idx: List[int] = []
    for pos in range(1, len(valid_pairs)):
        prev_idx, prev_dt = valid_pairs[pos - 1]
        curr_idx, curr_dt = valid_pairs[pos]
        if curr_dt < prev_dt:
            out_of_order_idx.append(curr_idx)
        elif curr_dt == prev_dt:
            duplicate_idx.append(curr_idx)

    if out_of_order_idx:
        findings.append(
            LeakageFinding(
                check_code="INVALID_CHRONOLOGICAL_ORDERING",
                severity=LeakageSeverity.CRITICAL,
                message=f"Observations are not strictly chronologically ordered ({len(out_of_order_idx)} backward timestamp transition(s)).",
                affected_count=len(out_of_order_idx),
                affected_indices=out_of_order_idx,
            )
        )

    if duplicate_idx:
        findings.append(
            LeakageFinding(
                check_code="DUPLICATE_OR_OVERLAPPING_LABELS",
                severity=LeakageSeverity.CRITICAL,
                message=f"Detected {len(duplicate_idx)} duplicate observation timestamp(s), indicating unaligned or overlapping sample keys.",
                affected_count=len(duplicate_idx),
                affected_indices=duplicate_idx,
            )
        )

    # 3. Future timestamps in features
    if feature_source_timestamps is not None:
        if len(feature_source_timestamps) != n:
            findings.append(
                LeakageFinding(
                    check_code="FUTURE_TIMESTAMPS_IN_FEATURES",
                    severity=LeakageSeverity.CRITICAL,
                    message=f"feature_source_timestamps length ({len(feature_source_timestamps)}) != records length ({n}).",
                    affected_count=n,
                )
            )
        else:
            future_feat_idx: List[int] = []
            for rec, obs_dt, f_ts in zip(records, obs_timestamps, feature_source_timestamps):
                if obs_dt is None or f_ts is None:
                    continue
                try:
                    f_dt = _normalize_utc(f_ts, "feature_source_timestamp")
                    if f_dt > obs_dt:
                        future_feat_idx.append(rec.index)
                except Exception:
                    future_feat_idx.append(rec.index)
            if future_feat_idx:
                findings.append(
                    LeakageFinding(
                        check_code="FUTURE_TIMESTAMPS_IN_FEATURES",
                        severity=LeakageSeverity.CRITICAL,
                        message=f"Detected {len(future_feat_idx)} observation(s) where feature source timestamp > observation timestamp (lookahead bias).",
                        affected_count=len(future_feat_idx),
                        affected_indices=future_feat_idx,
                    )
                )

    # 4. Target leakage & Future-looking feature column names
    if feature_columns:
        cols_list = list(feature_columns)
        # Check Phase 4 schemas TARGET_COLUMNS reuse
        try:
            validate_feature_columns(cols_list)
        except TargetLeakageError as exc:
            findings.append(
                LeakageFinding(
                    check_code="TARGET_LEAKAGE",
                    severity=LeakageSeverity.CRITICAL,
                    message=f"Forbidden target identifier detected in features: {exc}",
                    affected_count=len(cols_list),
                )
            )
        except Exception:
            # validate_feature_columns checks TARGET_COLUMNS + SchemaViolation; isolate target names explicitly
            bad_targets = [c for c in cols_list if c in TARGET_COLUMNS]
            if bad_targets:
                findings.append(
                    LeakageFinding(
                        check_code="TARGET_LEAKAGE",
                        severity=LeakageSeverity.CRITICAL,
                        message=f"Forbidden target columns in feature matrix: {bad_targets}",
                        affected_count=len(bad_targets),
                    )
                )

        bad_prefixes = [
            c for c in cols_list if any(c.lower().startswith(pref) for pref in FORBIDDEN_FUTURE_FEATURE_PREFIXES)
        ]
        if bad_prefixes:
            findings.append(
                LeakageFinding(
                    check_code="FUTURE_OBSERVATIONS_FEATURE_LOOKAHEAD",
                    severity=LeakageSeverity.CRITICAL,
                    message=f"Feature columns carry lookahead/target naming prefixes: {bad_prefixes}",
                    affected_count=len(bad_prefixes),
                )
            )

    # 5. Degenerate near-exact target collinearity check (if numeric matrix & targets supplied)
    if feature_matrix is not None and target_values is not None and len(target_values) == n and n >= 10:
        if np.std(target_values) > 1e-8:
            leaky_cols: List[int] = []
            for col_i in range(feature_matrix.shape[1]):
                col = feature_matrix[:, col_i]
                if np.all(np.isfinite(col)) and np.std(col) > 1e-8:
                    corr = float(np.corrcoef(col, target_values)[0, 1])
                    if abs(corr) >= 0.999:
                        leaky_cols.append(col_i)
            if leaky_cols:
                findings.append(
                    LeakageFinding(
                        check_code="TARGET_LEAKAGE",
                        severity=LeakageSeverity.HIGH,
                        message=f"Near-exact target correlation (|r| >= 0.999) detected in feature column indices {leaky_cols}.",
                        affected_count=len(leaky_cols),
                        affected_indices=leaky_cols,
                    )
                )

    # 6. Causal Perturbation Probe (verifies mutating future t > k does not mutate features at k)
    if feature_generator_probe is not None and probe_raw_inputs is not None and len(probe_raw_inputs) >= 6:
        baseline_feats = np.asarray(feature_generator_probe(probe_raw_inputs.copy()), dtype=np.float64)
        perturbed = probe_raw_inputs.copy()
        mid_idx = len(probe_raw_inputs) // 2
        perturbed[mid_idx + 1:] = perturbed[mid_idx + 1:] + 50.0  # mutate strictly future bars
        perturbed_feats = np.asarray(feature_generator_probe(perturbed), dtype=np.float64)
        if baseline_feats.shape == perturbed_feats.shape:
            pre_diff = np.nanmax(np.abs(baseline_feats[: mid_idx + 1] - perturbed_feats[: mid_idx + 1]))
            if np.isfinite(pre_diff) and pre_diff > 1e-9:
                findings.append(
                    LeakageFinding(
                        check_code="FUTURE_OBSERVATIONS_FEATURE_LOOKAHEAD",
                        severity=LeakageSeverity.CRITICAL,
                        message=f"Causal perturbation probe failed: mutating future observations altered historical features up to t={mid_idx} (max delta={pre_diff:.6f}).",
                        affected_count=mid_idx + 1,
                    )
                )

    # 7. Preprocessing & Normalization Leakage Checks
    if preprocessor_provenance is not None:
        scope = preprocessor_provenance.fitted_on_partition.upper()
        if scope in ("FULL_DATASET", "VALIDATION", "TEST", "ALL", "TRAIN_AND_VAL"):
            findings.append(
                LeakageFinding(
                    check_code="PREPROCESSING_OUTSIDE_TRAINING",
                    severity=LeakageSeverity.CRITICAL,
                    message=f"Preprocessor '{preprocessor_provenance.scaler_name}' was fitted on '{scope}' instead of strictly 'TRAIN_ONLY'.",
                    affected_count=n,
                )
            )
            findings.append(
                LeakageFinding(
                    check_code="NORMALIZATION_LEAKAGE",
                    severity=LeakageSeverity.HIGH,
                    message=f"Global normalization statistics computed over '{scope}' leak validation/test scale and location parameters into training.",
                    affected_count=n,
                )
            )

    return findings


def detect_fold_boundary_leakage(
    *,
    fold_id: str,
    records: Sequence[ObservationTimestampRecord],
    train_indices: Sequence[int],
    validation_indices: Sequence[int],
    test_indices: Sequence[int],
    preprocessor_provenance: Optional[PreprocessorProvenance] = None,
) -> List[LeakageFinding]:
    """
    Post-split structural verification guaranteeing zero cross-partition index overlaps,
    zero label/availability boundary crossings, and strict preprocessing fit containment.
    """
    findings: List[LeakageFinding] = []
    train_set = set(train_indices)
    val_set = set(validation_indices)
    test_set = set(test_indices)

    # 1. Partition index disjointness
    tv_overlap = sorted(train_set & val_set)
    tt_overlap = sorted(train_set & test_set)
    vt_overlap = sorted(val_set & test_set)

    if tv_overlap or tt_overlap or vt_overlap:
        all_bad = tv_overlap + tt_overlap + vt_overlap
        findings.append(
            LeakageFinding(
                check_code="DATA_CROSSING_PARTITION_BOUNDARIES",
                severity=LeakageSeverity.CRITICAL,
                message=f"Observations appear in multiple partitions in {fold_id}: train∩val={len(tv_overlap)}, train∩test={len(tt_overlap)}, val∩test={len(vt_overlap)}.",
                affected_count=len(all_bad),
                affected_indices=all_bad,
                fold_id=fold_id,
            )
        )

    # 2. Temporal & Label Interval crossing Train -> Validation
    if train_indices and validation_indices:
        val_obs_dts = [
            records[i].observation_timestamp_utc
            for i in validation_indices
            if records[i].observation_timestamp_utc is not None
        ]
        if val_obs_dts:
            min_val_obs = min(dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc) for dt in val_obs_dts)
            crossing_train: List[int] = []
            for i in train_indices:
                rec = records[i]
                t_obs = rec.observation_timestamp_utc
                t_lend = rec.label_end_timestamp_utc
                t_avail = rec.information_available_utc
                if t_obs and t_obs >= min_val_obs:
                    crossing_train.append(i)
                elif t_lend and t_lend >= min_val_obs:
                    crossing_train.append(i)
                elif t_avail and t_avail >= min_val_obs:
                    crossing_train.append(i)

            if crossing_train:
                findings.append(
                    LeakageFinding(
                        check_code="DATA_CROSSING_PARTITION_BOUNDARIES",
                        severity=LeakageSeverity.CRITICAL,
                        message=f"Label or info-availability intervals of {len(crossing_train)} training observation(s) cross into validation boundary ({min_val_obs.isoformat()}).",
                        affected_count=len(crossing_train),
                        affected_indices=crossing_train,
                        fold_id=fold_id,
                    )
                )

            # Check preprocessor fit end timestamp against validation boundary
            if preprocessor_provenance and preprocessor_provenance.fit_end_utc is not None:
                fit_end = _normalize_utc(preprocessor_provenance.fit_end_utc, "fit_end_utc")
                if fit_end >= min_val_obs:
                    findings.append(
                        LeakageFinding(
                            check_code="PREPROCESSING_OUTSIDE_TRAINING",
                            severity=LeakageSeverity.CRITICAL,
                            message=f"Preprocessor fit_end_utc ({fit_end.isoformat()}) reaches/exceeds validation start ({min_val_obs.isoformat()}).",
                            affected_count=len(validation_indices),
                            fold_id=fold_id,
                        )
                    )

    # 3. Temporal & Label Interval crossing Validation -> Test
    if validation_indices and test_indices:
        test_obs_dts = [
            records[i].observation_timestamp_utc
            for i in test_indices
            if records[i].observation_timestamp_utc is not None
        ]
        if test_obs_dts:
            min_test_obs = min(dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc) for dt in test_obs_dts)
            crossing_val: List[int] = []
            for i in validation_indices:
                rec = records[i]
                t_obs = rec.observation_timestamp_utc
                t_lend = rec.label_end_timestamp_utc
                t_avail = rec.information_available_utc
                if (t_obs and t_obs >= min_test_obs) or (t_lend and t_lend >= min_test_obs) or (t_avail and t_avail >= min_test_obs):
                    crossing_val.append(i)
            if crossing_val:
                findings.append(
                    LeakageFinding(
                        check_code="DATA_CROSSING_PARTITION_BOUNDARIES",
                        severity=LeakageSeverity.CRITICAL,
                        message=f"{len(crossing_val)} validation observation(s) overlap into test boundary ({min_test_obs.isoformat()}).",
                        affected_count=len(crossing_val),
                        affected_indices=crossing_val,
                        fold_id=fold_id,
                    )
                )

    return findings
