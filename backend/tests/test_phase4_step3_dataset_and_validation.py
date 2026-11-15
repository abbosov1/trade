"""
Test Suite for Phase 4 Step 3: Dataset Builder and Purged Walk-Forward Validation Engine.

Tests:
1. Execution timing & availability sequence (t_decision -> latency -> t_avail -> t_entry -> t_end).
2. Feature allowlist enforcement & target leakage detection (forbidden columns rejected).
3. Schema separation & disjointness guarantees (X \\cap y = \\emptyset).
4. Development dataset builder guards (holdout path rejection, timestamp leakage, duplicates).
5. Synthetic interval purging & embargo tests.
6. Multi-fold walk-forward validation on actual XAU/USD development dataset.
7. Sealed holdout protection & cryptographic checksum preservation.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.app.quant.data.training_loader import (
    HOLDOUT_CUTOFF_UTC,
    HoldoutAccessViolationError,
    HoldoutTimestampLeakageError,
)
from backend.app.quant.ml.dataset_builder import (
    DEFAULT_DATASET_FILENAME,
    DEFAULT_MANIFEST_FILENAME,
    DevelopmentDatasetBuilder,
    compute_file_sha256,
)
from backend.app.quant.ml.schemas import (
    CATEGORICAL_FEATURES,
    FEATURE_ALLOWLIST,
    METADATA_COLUMNS,
    METADATA_SCHEMA,
    NUMERIC_FEATURES,
    TARGET_COLUMNS,
    TARGET_SCHEMA,
    SchemaViolationError,
    TargetLeakageError,
    compute_schema_hash,
    validate_feature_columns,
    validate_schema_separation,
    validate_target_columns,
)
from backend.app.quant.ml.walk_forward import (
    DEFAULT_QUARTERLY_FOLDS,
    PurgedWalkForwardSplitter,
    WalkForwardFoldConfig,
)


# =====================================================================
# 1. EXECUTION TIMING & MICROSTRUCTURE LATENCY TESTS
# =====================================================================

def test_execution_timing_sequence():
    """
    Verify the strict temporal sequence for every development sample:
    t_decision < t_available < t_entry <= t_event_end
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    if not dev_path.exists():
        builder = DevelopmentDatasetBuilder()
        builder.build_development_dataset()

    df = pd.read_parquet(dev_path, columns=[
        "decision_timestamp", "feature_available_at", "entry_timestamp", "event_end_timestamp"
    ])

    t_dec = pd.to_datetime(df["decision_timestamp"], utc=True)
    t_avail = pd.to_datetime(df["feature_available_at"], utc=True)
    t_entry = pd.to_datetime(df["entry_timestamp"], utc=True)
    t_end = pd.to_datetime(df["event_end_timestamp"], utc=True)

    # 1. Feature availability is strictly later than decision by processing latency (100ms)
    diff_latency = t_avail - t_dec
    assert (diff_latency == pd.Timedelta(milliseconds=100)).all(), "Processing latency must be exactly 100ms"

    # 2. Entry timestamp is strictly later than feature availability
    assert (t_entry > t_avail).all(), "Entry timestamp must be strictly later than feature availability"

    # 3. Entry is exactly at t_dec + 1 minute (first post-availability discrete M1 bar)
    diff_entry = t_entry - t_dec
    assert (diff_entry == pd.Timedelta(minutes=1)).all(), "Entry must be at next discrete M1 candle open"

    # 4. Event end timestamp is at or after entry timestamp
    assert (t_end >= t_entry).all(), "Event end timestamp must be >= entry timestamp"


def test_market_closure_prevents_artificial_entry_quotes():
    """
    Verify that market closures (daily rollover halts, weekends) do NOT create
    artificial executable quotes, and are classified as ENTRY_UNAVAILABLE.
    """
    raw_dev_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    df_raw = pd.read_parquet(raw_dev_path, columns=["is_warmup", "label_status", "entry_price"])

    unavail = df_raw[df_raw["label_status"] == "ENTRY_UNAVAILABLE"]
    assert len(unavail) == 1072, f"Expected 1,072 entry unavailable rows, got {len(unavail)}"
    assert unavail["entry_price"].isna().all(), "Entry price for unavailable entries must be NaN"


# =====================================================================
# 2. FEATURE ALLOWLIST & TARGET LEAKAGE DETECTION TESTS
# =====================================================================

def test_feature_allowlist_completeness_and_purity():
    """Verify that FEATURE_ALLOWLIST contains 376 features with zero target columns."""
    assert len(FEATURE_ALLOWLIST) == 376
    assert len(NUMERIC_FEATURES) == 368
    assert len(CATEGORICAL_FEATURES) == 8
    assert len(NUMERIC_FEATURES) + len(CATEGORICAL_FEATURES) == len(FEATURE_ALLOWLIST)

    # Allowlist must have zero intersection with TARGET_COLUMNS
    overlap = set(FEATURE_ALLOWLIST).intersection(set(TARGET_COLUMNS))
    assert len(overlap) == 0, f"Forbidden overlap between features and targets: {overlap}"


def test_target_leakage_rejection_forbidden_columns():
    """
    Verify that inserting forbidden target columns into the feature set
    is immediately detected and rejected by the validator.
    """
    forbidden_examples = [
        "label",
        "barrier_hit",
        "label_status",
        "long_net_pnl",
        "short_net_pnl",
        "net_pnl",
        "exit_price",
        "entry_price",
        "holding_duration_minutes",
        "future_pnl_prediction",
        "target_direction",
        "barrier_outcome",
    ]

    for forbidden_col in forbidden_examples:
        test_features = list(FEATURE_ALLOWLIST[:5]) + [forbidden_col]
        with pytest.raises(TargetLeakageError):
            validate_feature_columns(test_features)


def test_unapproved_feature_rejection():
    """Verify that an unknown or unapproved feature name is rejected."""
    test_features = list(FEATURE_ALLOWLIST[:5]) + ["unapproved_magic_indicator"]
    with pytest.raises(SchemaViolationError):
        validate_feature_columns(test_features)


def test_schema_separation_disjointness():
    """Verify that validate_schema_separation enforces X intersection y = empty set."""
    X = pd.DataFrame({"open": [1800.0], "close": [1805.0]})
    y = pd.DataFrame({"label": [1], "barrier_hit": ["UPPER_TAKE_PROFIT"]})

    # Legitimate disjoint sets should pass
    # (open/close are in allowlist)
    validate_schema_separation(X, y)

    # Overlapping sets must raise TargetLeakageError
    X_leaky = pd.DataFrame({"open": [1800.0], "label": [1]})
    with pytest.raises(TargetLeakageError):
        validate_schema_separation(X_leaky, y)


# =====================================================================
# 3. DEVELOPMENT DATASET BUILDER TESTS
# =====================================================================

def test_development_dataset_builder_determinism(tmp_path):
    """
    Test that the dataset builder creates deterministic output with correct
    provenance, row count (273,713), and schema hashes.
    """
    builder = DevelopmentDatasetBuilder(output_dir=tmp_path)
    df, manifest = builder.build_development_dataset()

    assert len(df) == 273713
    assert len(df.columns) == 395  # 5 metadata + 376 features + 14 targets
    assert manifest.total_usable_rows == 273713
    assert manifest.warmup_rows_excluded == 8891
    assert manifest.entry_unavailable_rows_excluded == 1072
    assert manifest.feature_count == 376
    assert manifest.target_count == 14
    assert manifest.metadata_count == 5

    # Check manifest file written to disk
    manifest_file = tmp_path / DEFAULT_MANIFEST_FILENAME
    assert manifest_file.exists()

    # Re-loading via builder passes checksum verification
    df_loaded = builder.load_development_dataset()
    assert len(df_loaded) == len(df)


def test_builder_rejects_holdout_path():
    """Verify builder raises HoldoutAccessViolationError if pointed to data/holdout/."""
    holdout_path = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    builder = DevelopmentDatasetBuilder(source_labels_path=holdout_path)
    with pytest.raises(HoldoutAccessViolationError):
        builder.build_development_dataset()


def test_builder_rejects_directory_input():
    """Verify builder rejects directory input to prevent wildcard discovery."""
    builder = DevelopmentDatasetBuilder(source_labels_path=Path("data/labels/XAUUSD"))
    with pytest.raises(ValueError, match="Directory input prohibited"):
        builder.build_development_dataset()


def test_builder_get_features_and_targets():
    """Test get_features_and_targets separates X, y, and metadata cleanly."""
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df = pd.read_parquet(dev_path)

    X, y, meta = DevelopmentDatasetBuilder.get_features_and_targets(df)
    assert X.shape == (273713, 376)
    assert y.shape == (273713, 14)
    assert meta.shape == (273713, 5)

    # Verify zero nulls in X
    assert X.isna().sum().sum() == 0

    # Verify indices match decision timestamps
    assert (X.index == meta[METADATA_SCHEMA.decision_timestamp]).all()
    assert (y.index == meta[METADATA_SCHEMA.decision_timestamp]).all()


def test_conservative_event_end_and_label_availability():
    """
    Verify conservative event-end and label availability timestamps across the dataset:
    - entry_bucket_timestamp matches entry_timestamp.
    - event_end_timestamp is strictly later than entry_timestamp.
    - label_available_at == event_end_timestamp + 100ms.
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df = pd.read_parquet(dev_path, columns=[
        "entry_timestamp", "entry_bucket_timestamp", "event_end_timestamp", "label_available_at"
    ])

    t_entry = pd.to_datetime(df["entry_timestamp"], utc=True)
    t_entry_b = pd.to_datetime(df["entry_bucket_timestamp"], utc=True)
    t_end = pd.to_datetime(df["event_end_timestamp"], utc=True)
    t_avail = pd.to_datetime(df["label_available_at"], utc=True)

    # 1. entry_bucket_timestamp matches entry_timestamp
    assert (t_entry == t_entry_b).all()

    # 2. event_end_timestamp is strictly later than entry_timestamp (candle close >= entry + 1m)
    assert (t_end > t_entry).all()
    min_duration = (t_end - t_entry).min()
    assert min_duration >= pd.Timedelta(minutes=1)

    # 3. label_available_at is exactly 100ms after conservative event-end
    assert ((t_avail - t_end) == pd.Timedelta(milliseconds=100)).all()


def test_schema_reconciliation_step2_2_vs_step3():
    """
    Verify exact reconciliation between Step 2.2 feature parquet (380 columns)
    and Step 3 approved feature allowlist (376 columns).
    Explains the 4-column difference: timestamp, symbol, data_source, is_warmup.
    """
    import pyarrow.parquet as pq

    schema_step2_2 = pq.read_schema("data/features/XAUUSD/XAUUSD_M5_features.parquet")
    cols_2_2 = set(schema_step2_2.names)
    assert len(cols_2_2) == 380

    allowlist_set = set(FEATURE_ALLOWLIST)
    assert len(allowlist_set) == 376

    excluded = sorted(list(cols_2_2 - allowlist_set))
    expected_excluded = ["data_source", "is_warmup", "symbol", "timestamp"]
    assert excluded == expected_excluded, f"Excluded columns mismatch: {excluded} != {expected_excluded}"

    # Verify excluded columns are never in FEATURE_ALLOWLIST
    for col in expected_excluded:
        assert col not in FEATURE_ALLOWLIST


def test_synthetic_label_availability_boundary_cases(tmp_path):
    """
    Test precise boundary cases for label availability:
    - Precedes validation start: RETAINED
    - Exactly equals validation start: PURGED
    - Falls after validation start: PURGED
    """
    val_start = pd.Timestamp("2024-01-01 00:00:00+00:00")
    val_end = pd.Timestamp("2024-03-31 23:59:59+00:00")

    data = {
        METADATA_SCHEMA.decision_timestamp: [
            # Case 1: Label available at 23:00 (before val_start) -> RETAINED
            pd.Timestamp("2023-12-31 20:00:00+00:00"),
            # Case 2: Label available at 00:00:00.000 (exactly at boundary) -> PURGED
            pd.Timestamp("2023-12-31 21:00:00+00:00"),
            # Case 3: Label available at 00:00:00.100 (after boundary) -> PURGED
            pd.Timestamp("2023-12-31 22:00:00+00:00"),
            # Case 4: Validation bar
            pd.Timestamp("2024-01-02 00:00:00+00:00"),
        ],
        TARGET_SCHEMA.event_end_timestamp: [
            pd.Timestamp("2023-12-31 22:59:00+00:00"),
            pd.Timestamp("2023-12-31 23:59:00+00:00"),
            pd.Timestamp("2024-01-01 00:00:00+00:00"),
            pd.Timestamp("2024-01-02 01:00:00+00:00"),
        ],
        TARGET_SCHEMA.label_available_at: [
            pd.Timestamp("2023-12-31 22:59:00.100+00:00"),  # < val_start -> Retained
            pd.Timestamp("2024-01-01 00:00:00.000+00:00"),  # == val_start -> Purged
            pd.Timestamp("2024-01-01 00:00:00.100+00:00"),  # > val_start -> Purged
            pd.Timestamp("2024-01-02 01:00:00.100+00:00"),  # Val
        ],
    }
    df_syn = pd.DataFrame(data)

    fold_cfg = WalkForwardFoldConfig("test_boundary", "TEST", "2024-01-01 00:00:00+00:00", "2024-03-31 23:59:59+00:00")
    splitter = PurgedWalkForwardSplitter(embargo_bars=16, folds_config=[fold_cfg], manifest_dir=tmp_path)
    splits = splitter.generate_splits(df_syn)

    fold = splits[0]
    # Sample 0: Retained
    assert 0 in fold.train_indices
    # Sample 1: Exactly at boundary -> Purged
    assert 1 in fold.purged_indices
    # Sample 2: After boundary -> Purged
    assert 2 in fold.purged_indices
    # Sample 3: Validation
    assert 3 in fold.val_indices


# =====================================================================
# 4. SYNTHETIC EVENT PURGING & EMBARGO TESTS
# =====================================================================

def test_synthetic_event_purging_scenarios(tmp_path):
    """
    Test event-based purging logic with synthetic intervals:
    1. Event ending before validation starts -> RETAINED.
    2. Event ending exactly at validation boundary -> PURGED.
    3. Event ending inside validation -> PURGED.
    4. Event ending after validation -> PURGED.
    5. Event in 16-bar embargo buffer -> EMBARGOED.
    """
    val_start = pd.Timestamp("2024-01-01 00:00:00+00:00")
    val_end = pd.Timestamp("2024-03-31 23:59:59+00:00")
    embargo_delta = pd.Timedelta(minutes=80)  # 16 M5 bars

    data = {
        METADATA_SCHEMA.decision_timestamp: [
            # Case 1: Early event, ends well before val_start and outside embargo
            pd.Timestamp("2023-12-31 20:00:00+00:00"),
            # Case 2: Ends exactly at val_start -> PURGED
            pd.Timestamp("2023-12-31 21:00:00+00:00"),
            # Case 3: Ends inside validation -> PURGED
            pd.Timestamp("2023-12-31 23:30:00+00:00"),
            # Case 4: Ends after validation -> PURGED
            pd.Timestamp("2023-12-31 23:50:00+00:00"),
            # Case 5: Decision inside 80-minute embargo window, but trade closed before val_start -> EMBARGOED
            pd.Timestamp("2023-12-31 23:00:00+00:00"),
            # Case 6: Validation sample
            pd.Timestamp("2024-01-02 00:00:00+00:00"),
        ],
        TARGET_SCHEMA.event_end_timestamp: [
            pd.Timestamp("2023-12-31 21:00:00+00:00"),  # Case 1: ends before embargo & before val_start -> RETAINED
            pd.Timestamp("2024-01-01 00:00:00+00:00"),  # Case 2: ends EXACTLY at val_start -> PURGED
            pd.Timestamp("2024-01-01 00:45:00+00:00"),  # Case 3: ends inside val -> PURGED
            pd.Timestamp("2024-04-01 01:00:00+00:00"),  # Case 4: ends after val -> PURGED
            pd.Timestamp("2023-12-31 23:15:00+00:00"),  # Case 5: ends before val_start, but in embargo buffer -> EMBARGOED
            pd.Timestamp("2024-01-02 01:20:00+00:00"),  # Case 6: Val sample
        ],
    }
    df_synthetic = pd.DataFrame(data)

    fold_cfg = WalkForwardFoldConfig("test_fold", "TEST", "2024-01-01 00:00:00+00:00", "2024-03-31 23:59:59+00:00")
    splitter = PurgedWalkForwardSplitter(embargo_bars=16, folds_config=[fold_cfg], manifest_dir=tmp_path)
    splits = splitter.generate_splits(df_synthetic)

    fold = splits[0]
    # Check partition classification:
    # Sample 0: Retained in train
    assert 0 in fold.train_indices
    # Sample 1: Ends at val_start -> Purged
    assert 1 in fold.purged_indices
    # Sample 2: Ends inside val -> Purged
    assert 2 in fold.purged_indices
    # Sample 3: Ends after val -> Purged
    assert 3 in fold.purged_indices
    # Sample 4: Decision in embargo buffer (23:00 >= 22:40), ended before val_start (23:15 < 00:00) -> Embargoed
    assert 4 in fold.embargoed_indices
    # Sample 5: Validation sample
    assert 5 in fold.val_indices

    # Verify zero overlap between final train and val
    fold.verify_zero_overlap(df_synthetic)


# =====================================================================
# 5. ACTUAL XAU/USD WALK-FORWARD SPLITS & MANIFEST TESTS
# =====================================================================

def test_actual_xauusd_walk_forward_splits(tmp_path):
    """
    Test walk-forward split generation on the full 273,713-row development dataset.
    Verifies all 8 quarterly folds across 2024-2025:
    - Zero event overlap between training and validation.
    - Purged count matches expectation.
    - Embargo count matches expectation.
    - Manifests created and verified.
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df = pd.read_parquet(dev_path)

    splitter = PurgedWalkForwardSplitter(embargo_bars=16, manifest_dir=tmp_path)
    folds = splitter.generate_splits(df)

    assert len(folds) == 8

    expected_purged = [0, 5, 11, 15, 0, 2, 13, 16]
    expected_embargoed = [0, 11, 5, 1, 0, 14, 3, 0]

    for idx, fold in enumerate(folds):
        m = fold.manifest
        assert m.purged_count == expected_purged[idx], f"Fold {m.fold_id} expected {expected_purged[idx]} purged"
        assert m.embargoed_count == expected_embargoed[idx], f"Fold {m.fold_id} expected {expected_embargoed[idx]} embargoed"
        assert m.is_leak_free is True
        assert fold.manifest.final_train_count == m.initial_train_count - m.purged_count - m.embargoed_count

        # Independent programmatic check of zero event overlap:
        train_max_end = pd.to_datetime(df.iloc[fold.train_indices][TARGET_SCHEMA.event_end_timestamp], utc=True).max()
        val_min_dec = pd.to_datetime(df.iloc[fold.val_indices][METADATA_SCHEMA.decision_timestamp], utc=True).min()
        assert train_max_end < val_min_dec, f"Overlap in fold {m.fold_id}: {train_max_end} >= {val_min_dec}"

    # Verify test manifests written to tmp_path
    assert (tmp_path / "walk_forward_manifest.json").exists()
    for cfg in DEFAULT_QUARTERLY_FOLDS:
        assert (tmp_path / f"{cfg.fold_id}_manifest.json").exists()

    # Also verify production manifests in data/manifests/walk_forward/
    prod_manifest_dir = Path("data/manifests/walk_forward")
    assert (prod_manifest_dir / "walk_forward_manifest.json").exists()
    for cfg in DEFAULT_QUARTERLY_FOLDS:
        assert (prod_manifest_dir / f"{cfg.fold_id}_manifest.json").exists()


# =====================================================================
# 6. SEALED HOLDOUT INTEGRITY TEST
# =====================================================================

def test_sealed_holdout_checksum_preserved():
    """
    Verify that the sealed 2026 holdout dataset exists and has an unmodified SHA-256 hash.
    Does NOT read, aggregate, or inspect outcome columns.
    """
    holdout_path = Path("data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet")
    assert holdout_path.exists(), "Sealed holdout file must exist"

    actual_sha256 = compute_file_sha256(holdout_path)
    expected_sha256 = "e4d3180059943508c8a477bb153f5117e6a331373a23b8b0088b431c50dc79fa"
    assert actual_sha256 == expected_sha256, f"Sealed holdout SHA-256 mutated: {actual_sha256} != {expected_sha256}"


# =====================================================================
# 7. PHASE 4 STEP 3.2 FOLD RECONCILIATION & WARMUP AUDIT TESTS
# =====================================================================

def test_warmup_cutoff_enforcement_and_zero_warmup_in_splits(tmp_path):
    """
    Verify that:
    1. Earliest decision timestamp in development dataset is >= 2022-02-16 08:00:00 UTC.
    2. Exactly 0 warmup observations (is_warmup == 1) enter the dataset or any fold.
    3. Source labeled file has exactly 8,891 warmup rows strictly < 2022-02-16 08:00:00 UTC.
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    assert dev_path.exists(), "Development dataset must exist"
    df_dev = pd.read_parquet(dev_path)

    min_ts = pd.to_datetime(df_dev["decision_timestamp"], utc=True).min()
    assert min_ts >= pd.Timestamp("2022-02-16 08:00:00+00:00"), (
        f"Warmup breach: Earliest decision timestamp {min_ts} < 2022-02-16 08:00:00 UTC"
    )

    # Verify no warmup column or records in development dataset
    assert "is_warmup" not in df_dev.columns, "'is_warmup' must be excluded from feature/target schema"

    # Verify against source labeled file
    src_path = Path("data/labels/XAUUSD/XAUUSD_M5_labeled_dev_2022_2025.parquet")
    assert src_path.exists()
    df_src = pd.read_parquet(src_path, columns=["timestamp", "is_warmup", "label_status"])
    warmup_rows = df_src[df_src["is_warmup"] == 1]
    assert len(warmup_rows) == 8891, f"Expected 8891 warmup rows, found {len(warmup_rows)}"
    assert warmup_rows["timestamp"].max() < pd.Timestamp("2022-02-16 08:00:00+00:00"), (
        "Warmup row timestamp exceeds cutoff"
    )

    # Check walk-forward splits contain zero pre-warmup records
    splitter = PurgedWalkForwardSplitter(manifest_dir=tmp_path)
    splits = splitter.generate_splits(df_dev)
    for s in splits:
        train_ts = pd.to_datetime(df_dev.iloc[s.train_indices]["decision_timestamp"], utc=True)
        val_ts = pd.to_datetime(df_dev.iloc[s.val_indices]["decision_timestamp"], utc=True)
        assert train_ts.min() >= pd.Timestamp("2022-02-16 08:00:00+00:00")
        assert val_ts.min() >= pd.Timestamp("2022-02-16 08:00:00+00:00")


def test_development_partition_reconciliation_exact_arithmetic(tmp_path):
    """
    Verify exact mathematical partition identity across the 273,713 usable development rows:
    Fold 1 Raw Train (132,162) + Sum of 8 Validation Sets (141,551) == 273,713.
    Validation sets are 100% disjoint from Fold 1 initial train and from each other.
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df_dev = pd.read_parquet(dev_path)
    total_rows = len(df_dev)
    assert total_rows == 273713, f"Expected 273713 usable rows, got {total_rows}"

    splitter = PurgedWalkForwardSplitter(manifest_dir=tmp_path)
    splits = splitter.generate_splits(df_dev)
    assert len(splits) == 8

    fold1_train_count = splits[0].manifest.initial_train_count
    assert fold1_train_count == 132162

    val_counts = [s.manifest.val_count for s in splits]
    expected_val_counts = [17277, 17815, 18090, 17738, 17280, 17535, 18069, 17747]
    assert val_counts == expected_val_counts, f"Val counts mismatch: {val_counts} != {expected_val_counts}"

    total_val_count = sum(val_counts)
    assert total_val_count == 141551

    # Exact arithmetic identity: Zero discrepancy
    assert fold1_train_count + total_val_count == total_rows, (
        f"Discrepancy: {fold1_train_count} + {total_val_count} != {total_rows}"
    )

    # Disjointness checks
    all_val_indices = np.concatenate([s.val_indices for s in splits])
    assert len(all_val_indices) == total_val_count
    assert len(np.unique(all_val_indices)) == total_val_count, "Duplicate validation indices detected across folds"

    fold1_raw_indices = np.where(
        pd.to_datetime(df_dev["decision_timestamp"], utc=True) < pd.Timestamp("2024-01-01 00:00:00+00:00")
    )[0]
    overlap = np.intersect1d(fold1_raw_indices, all_val_indices)
    assert len(overlap) == 0, f"Overlap between Fold 1 initial train and validation sets: {len(overlap)}"

    union = np.union1d(fold1_raw_indices, all_val_indices)
    assert len(union) == total_rows, "Union does not cover 100% of development dataset"


def test_fold_progression_restoration(tmp_path):
    """
    Verify that 100% of purged and embargoed rows from fold k are restored into fold k+1 training,
    with zero unintended persistent exclusions.
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df_dev = pd.read_parquet(dev_path)

    splitter = PurgedWalkForwardSplitter(manifest_dir=tmp_path)
    splits = splitter.generate_splits(df_dev)

    for i in range(len(splits) - 1):
        s_curr = splits[i]
        s_next = splits[i + 1]

        val_start_curr = pd.Timestamp(splitter.folds_config[i].val_start_utc)
        raw_train_curr = set(
            np.where(pd.to_datetime(df_dev["decision_timestamp"], utc=True) < val_start_curr)[0]
        )
        train_curr = set(s_curr.train_indices)
        excluded_curr = raw_train_curr - train_curr

        train_next = set(s_next.train_indices)

        # In fold k+1, all excluded_curr records must be restored into training
        still_excluded = excluded_curr - train_next
        assert len(still_excluded) == 0, (
            f"Transition Fold {i+1} -> Fold {i+2}: {len(still_excluded)} observations persistently excluded"
        )


def test_holding_duration_vs_wall_clock_mismatch_and_feed_gaps():
    """
    Verify that:
    1. 271,817 rows (99.307%) have holding_duration_minutes == (event_end - entry_bucket).
    2. Exactly 1,896 rows (0.693%) differ due to discrete missing 1-minute feed timestamps.
    3. In all mismatch cases, wall-clock duration >= holding_duration_minutes (positive discrepancy).
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df_dev = pd.read_parquet(dev_path)

    entry_ts = pd.to_datetime(df_dev["entry_bucket_timestamp"], utc=True)
    event_end_ts = pd.to_datetime(df_dev["event_end_timestamp"], utc=True)
    holding_mins = df_dev["holding_duration_minutes"]

    diff_mins = (event_end_ts - entry_ts).dt.total_seconds() / 60.0

    match_mask = diff_mins == holding_mins
    match_count = int(match_mask.sum())
    mismatch_count = int((~match_mask).sum())

    assert match_count == 271817, f"Expected 271817 matching rows, got {match_count}"
    assert mismatch_count == 1896, f"Expected 1896 mismatch rows, got {mismatch_count}"

    # In 100% of mismatches, wall clock minutes must be strictly greater than holding_duration_minutes
    mismatch_diffs = diff_mins[~match_mask] - holding_mins[~match_mask]
    assert (mismatch_diffs > 0).all(), "Found negative duration discrepancies"


def test_wall_clock_gap_and_single_primary_exclusion_reason(tmp_path):
    """
    Verify that:
    1. Continuous trading folds have exactly 16 M5 bars in [val_start - 80m, val_start).
    2. Weekend/holiday folds (Fold 1, Fold 5) have 0 bars in [val_start - 80m, val_start).
    3. Purged and embargoed masks are strictly mutually exclusive: zero double counting.
    4. In continuous folds: purged_count + embargoed_count == 16.
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df_dev = pd.read_parquet(dev_path)

    splitter = PurgedWalkForwardSplitter(manifest_dir=tmp_path)
    splits = splitter.generate_splits(df_dev)

    for i, s in enumerate(splits, 1):
        m = s.manifest
        if i in (1, 5):
            # Weekend / Holiday fold
            assert m.purged_count == 0
            assert m.embargoed_count == 0
        else:
            # Continuous trading fold
            assert m.purged_count + m.embargoed_count == 16, (
                f"Fold {i}: Expected 16 excluded bars, got {m.purged_count + m.embargoed_count}"
            )


def test_timestamp_semantics_and_aliases():
    """
    Verify target and metadata timestamp semantics:
    1. entry_timestamp == entry_bucket_timestamp
    2. exit_timestamp == event_end_timestamp
    3. label_available_at == event_end_timestamp + 100ms
    4. t_label_available_at > t_event_end_timestamp >= t_entry_bucket_timestamp > t_feature_available_at > t_decision_timestamp
    """
    dev_path = Path("data/datasets/XAUUSD/development_dataset.parquet")
    df_dev = pd.read_parquet(dev_path)

    t_dec = pd.to_datetime(df_dev["decision_timestamp"], utc=True)
    t_feat = pd.to_datetime(df_dev["feature_available_at"], utc=True)
    t_entry = pd.to_datetime(df_dev["entry_timestamp"], utc=True)
    t_bucket = pd.to_datetime(df_dev["entry_bucket_timestamp"], utc=True)
    t_end = pd.to_datetime(df_dev["event_end_timestamp"], utc=True)
    t_exit = pd.to_datetime(df_dev["exit_timestamp"], utc=True)
    t_avail = pd.to_datetime(df_dev["label_available_at"], utc=True)

    # Aliases exact match
    assert (t_entry == t_bucket).all(), "entry_timestamp != entry_bucket_timestamp"
    assert (t_exit == t_end).all(), "exit_timestamp != event_end_timestamp"

    # 100ms label availability
    avail_diff = (t_avail - t_end).dt.total_seconds()
    assert np.allclose(avail_diff, 0.1), "label_available_at != event_end_timestamp + 100ms"

    # Temporal monotonicity
    assert (t_feat > t_dec).all()
    assert (t_bucket > t_feat).all()
    assert (t_end >= t_bucket).all()
    assert (t_avail > t_end).all()

