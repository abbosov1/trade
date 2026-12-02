"""
Phase 16.0: XAU/USD ML Research Infrastructure Comprehensive Test Suite.

Uses strictly labeled synthetic mathematical fixtures (SYNTHETIC_ML_INFRA_FIXTURE)
and read-only Phase 14 metadata manifests. Executes ZERO actual ML model training,
ZERO strategy backtesting, ZERO parameter optimization, ZERO Exness collection,
and ZERO access to protected Phase 4 / holdout / contaminated / Rev4 files.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import uuid
import numpy as np
import pandas as pd
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.instruments import get_instrument_spec
from backend.app.core.security import create_access_token, hash_password
from backend.app.models.user import User
from backend.app.quant.execution.cost_model import (
    COST_SCENARIOS,
    FinancingSchedule,
    InstitutionalTransactionCostEngine,
    SwapCalculationMode,
    TradeCostInput,
)
from backend.app.quant.experiments import (
    DatasetCatalogEntry,
    ExperimentManagementService,
    ResearchDatasetCatalog,
)
from backend.app.quant.experiments.provenance import DatasetSecurityError
from backend.app.quant.ml import (
    CausalFeatureComputer,
    CausalityViolationError,
    EvaluationConfiguration,
    FeatureCategory,
    FeatureRegistry,
    FoldAwarePreprocessorPipeline,
    ImputerStrategy,
    InstitutionalEvaluationSuite,
    InstitutionalLabelEngine,
    LabelConfiguration,
    LabelType,
    MLModelSpecError,
    MLResearchRegistryService,
    ModelArtifactStatus,
    PreprocessingConfig,
    PreprocessingLeakageError,
    ScalerStrategy,
)
from backend.app.quant.validation import (
    EmbargoConfig,
    EmbargoMode,
    InstitutionalValidationEngine,
    PurgeConfig,
    SplitConfiguration,
    SplitMethod,
)


SYNTHETIC_DS_ID = "SYNTHETIC_ML_INFRA_FIXTURE"
SYNTHETIC_SHA = hashlib.sha256(b"SYNTHETIC_ML_INFRA_FIXTURE_V1").hexdigest()


def _synthetic_ohlcv_df(num_bars: int = 80) -> pd.DataFrame:
    t0 = datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc)
    ts = [t0 + timedelta(minutes=5 * i) for i in range(num_bars)]
    close = 2650.0 + np.cumsum(np.cos(np.arange(num_bars) * 0.25) * 0.6)
    return pd.DataFrame({
        "timestamp": ts,
        "open": close - 0.12,
        "high": close + 0.50,
        "low": close - 0.50,
        "close": close,
        "bid": close - 0.11,
        "ask": close + 0.11,
    })


def _build_synthetic_catalog() -> ResearchDatasetCatalog:
    cat = ResearchDatasetCatalog(load_phase14_manifests=False)
    cat.register_entry(
        DatasetCatalogEntry(
            dataset_id=SYNTHETIC_DS_ID,
            dataset_revision=1,
            dataset_version="1.0.0-synthetic",
            dataset_sha256=SYNTHETIC_SHA,
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 15, 23, 55, tzinfo=timezone.utc),
            data_quality_status="SYNTHETIC_ML_INFRA_FIXTURE",
            eligibility_status="SYNTHETIC_ML_INFRA_FIXTURE",
            confirmatory_evaluation_eligible=False,
            eligible_bars_retained=80,
            manifest_source_path="synthetic://ml/SYNTHETIC_ML_INFRA_FIXTURE.json",
            is_synthetic=True,
        )
    )
    return cat


def test_feature_registry_and_causal_computation():
    """Verify rich feature metadata, warmup masking, genuine volume rule, and causal MTF alignment."""
    reg = FeatureRegistry()
    for cat in (
        FeatureCategory.PRICE,
        FeatureCategory.VOLATILITY,
        FeatureCategory.MOMENTUM,
        FeatureCategory.TREND,
        FeatureCategory.VOLUME_ACTIVITY,
        FeatureCategory.SPREAD_MARKET_QUALITY,
        FeatureCategory.MULTI_TIMEFRAME,
    ):
        assert len(reg.list_features(cat)) >= 1, f"Missing feature family {cat.value}"

    df = _synthetic_ohlcv_df(60)
    # Build HTF M15 synthetic completed bars strictly every 15 mins
    htf_m15 = pd.DataFrame({
        "timestamp": df["timestamp"].iloc[::3].tolist(),
        "atr_14": np.linspace(1.1, 2.5, len(df.iloc[::3])),
    })

    computer = CausalFeatureComputer(reg)
    # Volume missing -> remains NaN cleanly (never manufactured); require_genuine_volume fails closed
    with pytest.raises(CausalityViolationError, match="genuine volume"):
        computer.compute_causal_features(df, require_genuine_volume=True)

    feat_df = computer.compute_causal_features(
        df,
        feature_ids=["log_ret_1", "atr_14", "rsi_14"],
        htf_data={"M15": htf_m15},
        apply_warmup_mask=True,
    )
    # Warmup for rsi_14 is 28 -> first 27 bars masked NaN and flagged
    assert feat_df["volume"].isna().all()
    assert int(feat_df["is_warmup_excluded"].sum()) == 27
    assert feat_df.loc[:26, "rsi_14"].isna().all()
    assert pd.notna(feat_df.loc[30, "rsi_14"])
    assert "m15_atr_14" in feat_df.columns
    # Verify MTF backward alignment: bar t=10m cannot see HTF t=15m
    assert feat_df.loc[0, "m15_atr_14"] == pytest.approx(htf_m15.iloc[0]["atr_14"])
    assert feat_df.loc[2, "m15_atr_14"] == pytest.approx(htf_m15.iloc[0]["atr_14"])

    # Unsorted timestamps rejected
    bad_df = df.iloc[::-1].reset_index(drop=True)
    with pytest.raises(CausalityViolationError, match="monotonically"):
        computer.compute_causal_features(bad_df)


def test_causal_perturbation_and_lookahead_detection():
    """Verify Phase 15.4.4 perturbation probe accepts causal features and BLOCKS centered lookahead."""
    df = _synthetic_ohlcv_df(40)
    computer = CausalFeatureComputer()

    def causal_probe(raw_close: np.ndarray) -> np.ndarray:
        return pd.Series(raw_close).ewm(span=6, adjust=False).mean().to_numpy(dtype=np.float64).reshape(-1, 1)

    def leaky_probe(raw_close: np.ndarray) -> np.ndarray:
        s = pd.Series(raw_close)
        return ((s + s.shift(-1).fillna(s)) / 2.0).to_numpy(dtype=np.float64).reshape(-1, 1)

    clean_findings = computer.audit_feature_causality(df, causal_probe, feature_columns=["log_ret_1", "atr_14"])
    assert len(clean_findings) == 0

    leaky_findings = computer.audit_feature_causality(df, leaky_probe, feature_columns=["log_ret_1", "atr_14"])
    assert any(f.check_code == "FUTURE_OBSERVATIONS_FEATURE_LOOKAHEAD" for f in leaky_findings)


def test_label_architectures_intervals_and_purging_integration():
    """Verify all 5 target interfaces, interval integrity, purging integration, and security blocks."""
    df = _synthetic_ohlcv_df(60)
    for ltype in (
        LabelType.BINARY_CLASSIFICATION,
        LabelType.MULTICLASS_CLASSIFICATION,
        LabelType.REGRESSION,
        LabelType.TIME_TO_EVENT,
        LabelType.TRIPLE_BARRIER,
    ):
        lcfg = LabelConfiguration(
            label_id=f"test_{ltype.value.lower()}",
            label_type=ltype,
            horizon_bars=8,
            bar_duration_seconds=300.0,
        )
        intervals = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df, lcfg)
        assert len(intervals) == len(df)
        # Verify tail horizon bars are censored cleanly rather than fabricated
        assert intervals[-1].is_censored is True
        if ltype in (LabelType.BINARY_CLASSIFICATION, LabelType.REGRESSION, LabelType.TRIPLE_BARRIER):
            assert intervals[-1].target_value is None

        # Verify every record obeys causal interval inequality
        for rec in intervals:
            assert rec.label_start_timestamp_utc >= rec.observation_timestamp_utc
            assert rec.label_end_timestamp_utc >= rec.label_start_timestamp_utc
            assert rec.information_available_utc >= rec.label_end_timestamp_utc

    # Integrate Triple Barrier intervals directly with Phase 15.4.4 purging
    tb_cfg = LabelConfiguration(
        label_id="tb_purge_integration",
        label_type=LabelType.TRIPLE_BARRIER,
        horizon_bars=8,
        bar_duration_seconds=300.0,
    )
    tb_intervals = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df, tb_cfg)
    obs_records = [iv.to_observation_timestamp_record() for iv in tb_intervals]
    split_cfg = SplitConfiguration(
        split_method=SplitMethod.EXPANDING_WINDOW,
        train_window_seconds=3600.0,
        validation_window_seconds=1800.0,
        purge_config=PurgeConfig(enabled=True, purge_on_label_overlap=True, purge_on_info_availability=True),
        embargo_config=EmbargoConfig(mode=EmbargoMode.TIME_BASED, embargo_duration_seconds=300.0),
    )
    val_report = InstitutionalValidationEngine.build_validation_plan(
        records=obs_records,
        split_config=split_cfg,
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert val_report.is_leak_free is True
    assert val_report.folds[0].purged_count > 0

    # Protected Phase 4 / holdout datasets rejected fail-closed
    syn_cat = _build_synthetic_catalog()
    for bad in ("data/holdout/XAUUSD/XAUUSD_M5.parquet", "data/parquet/XAUUSD/XAUUSD_M1.parquet", "development_dataset"):
        with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
            InstitutionalLabelEngine.verify_dataset_authorization(
                dataset_id="holdout_bad",
                dataset_revision=1,
                dataset_sha256=SYNTHETIC_SHA,
                instrument="XAUUSD",
                timeframe="M5",
                sample_start_utc=datetime(2026, 11, 2, tzinfo=timezone.utc),
                sample_end_utc=datetime(2026, 11, 5, tzinfo=timezone.utc),
                dataset_path_hint=bad,
                catalog=syn_cat,
            )


def test_fold_aware_preprocessing_isolation():
    """Verify training-only fit isolation, invariant scaler parameters, and overlap rejection."""
    rng = np.random.default_rng(42)
    df = pd.DataFrame({
        "f1": np.concatenate([rng.normal(0.0, 1.0, 40), rng.normal(50.0, 10.0, 20)]),
        "f2": [np.nan if i % 7 == 0 else float(i) for i in range(60)],
        "session_name": ["LONDON" if i < 30 else "NEW_YORK" for i in range(60)],
    })
    t0 = datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc)
    cfg = PreprocessingConfig(
        numeric_imputer=ImputerStrategy.MEDIAN,
        scaler=ScalerStrategy.STANDARD,
    )
    pipe = FoldAwarePreprocessorPipeline(
        cfg,
        numeric_columns=["f1", "f2"],
        categorical_columns=["session_name"],
    )

    # Transform before fit fails closed
    with pytest.raises(PreprocessingLeakageError, match="UNFITTED_PIPELINE"):
        pipe.transform(df.iloc[40:], indices=list(range(40, 60)))

    pipe.fit(
        df.iloc[:40],
        fold_id="fold_1",
        train_indices=list(range(40)),
        fit_start_utc=t0,
        fit_end_utc=t0 + timedelta(hours=3),
    )
    fp_before = pipe.fitted_params_fingerprint
    X_val = pipe.transform(df.iloc[40:], indices=list(range(40, 60)), partition_name="VALIDATION")
    assert X_val.shape[0] == 20
    assert not np.isnan(X_val).any()
    # Fitted parameters remained strictly immutable (val extreme mean=50 did NOT alter scaler)
    assert pipe.fitted_params_fingerprint == fp_before
    # With train mean~0, std~1, val centered around 50 transforms cleanly far from 0 (not re-standardized to 0!)
    assert abs(float(np.mean(X_val[:, 0]))) > 10.0

    # Overlapping indices fail closed
    with pytest.raises(PreprocessingLeakageError, match="INDEX_CONTAMINATION"):
        pipe.transform(df.iloc[35:45], indices=list(range(35, 45)), partition_name="VALIDATION")

    # Attempting to re-fit same fold pipeline fails closed
    with pytest.raises(PreprocessingLeakageError, match="IMMUTABLE_FOLD_PIPELINE"):
        pipe.fit(
            df.iloc[40:],
            fold_id="fold_1_refit",
            train_indices=list(range(40, 60)),
            fit_start_utc=t0,
            fit_end_utc=t0 + timedelta(hours=5),
        )

    prov = pipe.to_validation_provenance()
    assert prov.fitted_on_partition == "TRAIN_ONLY"


@pytest.mark.asyncio
async def test_model_registry_fingerprints_untrained_separation_and_experiment_binding(db_session: AsyncSession):
    """Verify MLModelSpecification versioning, SHA-256 determinism, experiment binding, and untrained status enforcement."""
    syn_cat = _build_synthetic_catalog()
    exp = await ExperimentManagementService.create_experiment(
        db_session,
        name="Phase 16 ML Spec Experiment",
        strategy_id="syn_ml_infra_check",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
        sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc),
        entry_config={"features": ["log_ret_1", "atr_14", "rsi_14"]},
        exit_config={"tp_atr": 2.2, "sl_atr": 1.2},
        risk_config={"risk": 0.01},
        cost_model_id="conservative_spot_gold",
        actor="ml_qa@synthetic",
        catalog=syn_cat,
    )

    lbl = LabelConfiguration(label_id="tb_v1", label_type=LabelType.TRIPLE_BARRIER, horizon_bars=16)
    prep = PreprocessingConfig(scaler=ScalerStrategy.STANDARD)
    ev_cfg = EvaluationConfiguration(cost_model_id=exp.cost_model_id)

    spec1 = await MLResearchRegistryService.register_model_specification(
        db_session,
        experiment_id=exp.id,
        model_id="xauusd_logreg_spec",
        algorithm="multinomial_logistic_regression",
        model_version="1.0.0",
        feature_columns=["log_ret_1", "atr_14", "rsi_14"],
        label_config=lbl,
        preprocessing_config=prep,
        evaluation_config=ev_cfg,
        random_seed=42,
        actor="ml_qa@synthetic",
        catalog=syn_cat,
        software_git_commit_override="fixed_commit_16_0",
    )
    spec2 = await MLResearchRegistryService.register_model_specification(
        db_session,
        experiment_id=exp.id,
        model_id="xauusd_logreg_spec",
        algorithm="multinomial_logistic_regression",
        model_version="1.0.0",
        feature_columns=["log_ret_1", "atr_14", "rsi_14"],
        label_config=lbl,
        preprocessing_config=prep,
        evaluation_config=ev_cfg,
        random_seed=42,
        actor="ml_qa@synthetic",
        catalog=syn_cat,
        software_git_commit_override="fixed_commit_16_0",
    )

    assert spec1.artifact_status == ModelArtifactStatus.CONFIG_ONLY_UNTRAINED.value
    assert spec1.is_trained is False
    assert spec1.artifact_checksum_sha256 is None
    assert spec1.cost_model_fingerprint == exp.cost_model_fingerprint
    assert spec1.stat_config_fingerprint == exp.stat_config_fingerprint
    assert spec1.spec_fingerprint == spec2.spec_fingerprint
    assert spec1.feature_set_fingerprint == spec2.feature_set_fingerprint

    # Tampering is_trained without verified artifact fails governance check
    spec1.is_trained = True
    with pytest.raises(MLModelSpecError, match="GOVERNANCE_VIOLATION"):
        MLResearchRegistryService.assert_cannot_claim_trained_without_artifact(spec1)


def test_evaluation_architecture_interfaces_with_cost_and_stats():
    """Verify classification, regression, calibration, permutation importance, stability, and Phase 15.4.1/15.4.2 bridge."""
    y_cls = np.array([-1, 0, 1, -1, 1, 0, 1, -1, 0, 1])
    probs = np.array([
        [0.7, 0.2, 0.1],
        [0.1, 0.7, 0.2],
        [0.1, 0.2, 0.7],
        [0.6, 0.3, 0.1],
        [0.2, 0.2, 0.6],
        [0.2, 0.6, 0.2],
        [0.1, 0.1, 0.8],
        [0.8, 0.1, 0.1],
        [0.2, 0.5, 0.3],
        [0.1, 0.3, 0.6],
    ])
    cls_rep = InstitutionalEvaluationSuite.evaluate_classification(y_cls, probs)
    assert cls_rep.accuracy == 1.0
    assert cls_rep.macro_f1 == 1.0
    cal_rep = InstitutionalEvaluationSuite.evaluate_calibration(y_cls, probs, n_bins=5)
    assert cal_rep.ece >= 0.0

    y_reg = np.array([1.2, -0.5, 2.0, -1.1, 0.4])
    y_hat = np.array([1.1, -0.4, 1.9, -1.0, 0.5])
    reg_rep = InstitutionalEvaluationSuite.evaluate_regression(y_reg, y_hat)
    assert reg_rep.directional_accuracy == 1.0
    assert reg_rep.mae == pytest.approx(0.1, abs=1e-4)

    X_val = np.column_stack([y_reg * 2.0, np.zeros_like(y_reg)])
    imp = InstitutionalEvaluationSuite.compute_permutation_importance(
        predict_fn=lambda X: X[:, 0] * 0.5,
        score_fn=lambda yt, yp: -float(np.mean((yt - yp) ** 2)),
        X_val=X_val,
        y_val=y_reg,
        feature_names=["informative_f", "noise_f"],
        n_repeats=3,
    )
    assert imp[0].feature_name == "informative_f"
    assert imp[0].rank == 1

    stab = InstitutionalEvaluationSuite.compute_fold_stability([0.55, 0.58, 0.52], "accuracy")
    assert stab.fold_count == 3

    # OOS trade evaluation bridging Phase 15.4.1 & 15.4.2 (missing swap rates -> net_pnl_usd=None)
    spec = get_instrument_spec("XAUUSD")
    legacy = COST_SCENARIOS["conservative_spot_gold"]
    unconf_engine = InstitutionalTransactionCostEngine(
        commission_schedule=legacy.to_institutional_engine().commission_schedule,
        slippage_spec=legacy.to_institutional_engine().slippage_spec,
        financing_schedule=FinancingSchedule(is_configured=False, calculation_mode=SwapCalculationMode.UNCONFIGURED),
    )
    t_in = [
        TradeCostInput(
            symbol="XAUUSD",
            side="LONG",
            volume_lots=0.10,
            contract_size=spec.contract_size,
            entry_bid=2650.0,
            entry_ask=2650.2,
            exit_bid=2652.0,
            exit_ask=2652.2,
            entry_time_utc=datetime(2026, 11, 2, 21, 30, tzinfo=timezone.utc),
            exit_time_utc=datetime(2026, 11, 2, 22, 30, tzinfo=timezone.utc),
            point_size=spec.tick_size,
        )
    ]
    stat_rep = InstitutionalEvaluationSuite.evaluate_cost_adjusted_oos_trades(t_in, cost_engine=unconf_engine)
    assert stat_rep.cost_decomposition.is_cost_complete is False
    assert stat_rep.core_metrics.net_pnl_usd is None


@pytest.mark.asyncio
async def test_ml_research_api_endpoints_and_rbac(
    client: AsyncClient,
    db_session: AsyncSession,
    trader_auth_headers: dict,
    synthetic_phase14_manifests_when_absent,
):
    """Verify /api/v1/ml-research feature/label/algo endpoints, synthetic causal audit, and RBAC on model specs."""
    ro_email = f"ro_ml_{uuid.uuid4().hex[:6]}@institutional-quant.com"
    ro_user = User(
        email=ro_email,
        hashed_password=hash_password("ReadOnly123!"),
        role="readonly",
        is_active=True,
    )
    db_session.add(ro_user)
    await db_session.flush()
    ro_headers = {"Authorization": f"Bearer {create_access_token(subject=ro_user.id, role='readonly')}"}

    feat_res = await client.get("/api/v1/ml-research/features")
    assert feat_res.status_code == 200
    assert feat_res.json()["feature_count"] >= 18

    lbl_res = await client.get("/api/v1/ml-research/labels")
    assert lbl_res.status_code == 200
    assert len(lbl_res.json()["supported_architectures"]) == 5

    algo_res = await client.get("/api/v1/ml-research/algorithms")
    assert algo_res.status_code == 200
    assert algo_res.json()["training_authorized"] is False

    # Synthetic causal feature audit
    audit_clean = await client.post("/api/v1/ml-research/features/audit-synthetic", json={"inject_non_causal_lookahead": False})
    assert audit_clean.status_code == 200
    assert audit_clean.json()["status"] == "CAUSAL_VERIFIED"

    audit_leaky = await client.post("/api/v1/ml-research/features/audit-synthetic", json={"inject_non_causal_lookahead": True})
    assert audit_leaky.status_code == 200
    assert audit_leaky.json()["status"] == "BLOCKED_LEAKAGE_DETECTED"

    # Register Phase 15.4.3 experiment over Phase 14 metadata manifest, then bind MLModelSpec via API
    ds_res = await client.get("/api/v1/experiments/catalog/datasets")
    target_ds = next(d for d in ds_res.json() if d["dataset_id"] == "ds_xauusd_m5_6e4730a0eb7b99a2")
    exp_resp = await client.post(
        "/api/v1/experiments",
        headers=trader_auth_headers,
        json={
            "name": "Phase 16 ML API Binding Experiment",
            "instrument": "XAUUSD",
            "strategy_id": "ml_infra_test_v1",
            "strategy_version": "1.0.0",
            "timeframe": target_ds["timeframe"],
            "dataset_id": target_ds["dataset_id"],
            "dataset_revision": target_ds["dataset_revision"],
            "dataset_sha256": target_ds["dataset_sha256"],
            "sample_start_utc": target_ds["sample_start_utc"],
            "sample_end_utc": target_ds["sample_end_utc"],
            "entry_config": {"type": "ml_spec_only"},
            "exit_config": {"tp_atr": 2.2},
            "risk_config": {"risk": 0.01},
            "cost_model_id": "conservative_spot_gold",
            "random_seed": 42,
        },
    )
    assert exp_resp.status_code == 201
    exp_id = exp_resp.json()["id"]

    model_payload = {
        "experiment_id": exp_id,
        "model_id": "xauusd_lgbm_v1",
        "algorithm": "lightgbm_multiclass",
        "model_version": "1.0.0",
        "feature_columns": ["log_ret_1", "atr_14", "rsi_14", "spread_to_atr"],
    }
    assert (await client.post("/api/v1/ml-research/models", json=model_payload)).status_code == 401
    assert (await client.post("/api/v1/ml-research/models", headers=ro_headers, json=model_payload)).status_code == 403

    created_spec = await client.post("/api/v1/ml-research/models", headers=trader_auth_headers, json=model_payload)
    assert created_spec.status_code == 201
    data = created_spec.json()
    assert data["artifact_status"] == "CONFIG_ONLY_UNTRAINED"
    assert data["is_trained"] is False
    assert data["artifact_checksum_sha256"] is None
    assert len(data["spec_fingerprint"]) == 64
