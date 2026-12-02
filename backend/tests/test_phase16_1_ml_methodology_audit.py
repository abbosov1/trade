"""
Phase 16.1: Independent ML Pipeline Methodology Audit Test Suite.

Independently verifies mathematical correctness, causal validity, multi-timeframe
completion boundaries, label methodology, preprocessing fold isolation,
model registry governance, evaluation methodology, and dataset security
across the Phase 16.0 ML research infrastructure using pure-Python reference
implementations and adversarial synthetic mathematical fixtures.

Strict Boundaries:
- ZERO ML model training, ZERO strategy backtesting, ZERO parameter optimization.
- ZERO access to protected Phase 4, holdout, contaminated canonical Parquet, or 2026 data.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import math
import uuid
import numpy as np
import pandas as pd
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.instruments import get_instrument_spec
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
from backend.app.quant.features.alignment import MultiTimeframeAligner
from backend.app.quant.ml import (
    CausalFeatureComputer,
    CausalityViolationError,
    EvaluationConfiguration,
    FeatureCategory,
    FeatureDefinition,
    FeatureRegistry,
    FeatureSelectionStrategy,
    FoldAwarePreprocessorPipeline,
    ImputerStrategy,
    InstitutionalEvaluationSuite,
    InstitutionalLabelEngine,
    LabelConfiguration,
    LabelGenerationError,
    LabelType,
    MLModelSpecError,
    MLResearchRegistryService,
    MissingDataPolicy,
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


SYNTHETIC_DS_ID = "SYNTHETIC_AUDIT_XAUUSD_M5"
SYNTHETIC_SHA = hashlib.sha256(b"SYNTHETIC_PHASE16_1_AUDIT_ONLY").hexdigest()


def _synthetic_catalog() -> ResearchDatasetCatalog:
    cat = ResearchDatasetCatalog(load_phase14_manifests=False)
    cat.register_entry(
        DatasetCatalogEntry(
            dataset_id=SYNTHETIC_DS_ID,
            dataset_revision=1,
            dataset_version="1.0.0-synthetic",
            dataset_sha256=SYNTHETIC_SHA,
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc),
            data_quality_status="SYNTHETIC_AUDIT_FIXTURE",
            eligibility_status="SYNTHETIC_AUDIT_FIXTURE",
            confirmatory_evaluation_eligible=False,
            eligible_bars_retained=260,
            manifest_source_path="synthetic://phase16_1/manifest.json",
            is_synthetic=True,
        )
    )
    return cat


def _make_synthetic_ohlc_with_quotes(n: int = 260, seed: int = 77) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc)
    ts = [start + timedelta(minutes=5 * i) for i in range(n)]

    rets = rng.normal(0.00015, 0.0012, size=n)
    close = np.empty(n, dtype=np.float64)
    open_px = np.empty(n, dtype=np.float64)
    high = np.empty(n, dtype=np.float64)
    low = np.empty(n, dtype=np.float64)

    px = 2650.0
    for i in range(n):
        open_px[i] = px
        close[i] = max(100.0, px * math.exp(rets[i]))
        wick_up = abs(float(rng.normal(0.8, 0.35))) + 0.15
        wick_dn = abs(float(rng.normal(0.8, 0.35))) + 0.15
        high[i] = max(open_px[i], close[i]) + wick_up
        low[i] = min(open_px[i], close[i]) - wick_dn
        px = close[i]

    half_spread = 0.11 + np.abs(rng.normal(0.02, 0.01, size=n))
    bid = close - half_spread
    ask = close + half_spread
    return pd.DataFrame(
        {
            "timestamp": ts,
            "open": open_px,
            "high": high,
            "low": low,
            "close": close,
            "bid": bid,
            "ask": ask,
        }
    )


def _ref_ema(values: list[float], alpha: float, min_periods: int) -> list[float]:
    """Pure-Python scalar implementation matching pandas ewm(alpha=alpha, adjust=False, min_periods=min_periods)."""
    out: list[float] = []
    state = None
    valid_count = 0
    for v in values:
        if v is None or math.isnan(v):
            out.append(float("nan"))
            continue
        valid_count += 1
        if state is None:
            state = v
        else:
            state = alpha * v + (1.0 - alpha) * state
        out.append(state if valid_count >= min_periods else float("nan"))
    return out


# =========================================================================
# 1. FEATURE REGISTRY & INDEPENDENT 22-FEATURE FORMULA AUDIT
# =========================================================================


def test_audit_all_22_registered_features_independent_reference_math():
    """
    Independently verifies mathematical definitions, numerical precision, warmup bounds,
    missing-data policies, and fingerprint sensitivity across all 22 registered features.
    """
    reg = FeatureRegistry()
    all_defs = reg.list_features()
    assert len(all_defs) == 22

    expected_ids = {
        "close", "log_ret_1", "log_ret_12", "candle_body",
        "atr_14", "realized_vol_12", "parkinson_vol_14", "bb_bandwidth_20",
        "rsi_14", "macd_hist", "roc_6",
        "ema_9", "ema_50", "ema_200", "adx_14",
        "volume", "spread", "spread_to_atr",
        "m15_atr_14", "h1_ema_50", "h4_market_regime", "session_name",
    }
    assert {fd.feature_id for fd in all_defs} == expected_ids

    # Fingerprint sensitivity to mathematical definition or version changes
    fd_orig = reg.get("atr_14")
    fd_mut = FeatureDefinition(
        **{**fd_orig.__dict__, "version": "1.0.1"}
    )
    reg_mut = FeatureRegistry(load_defaults=True)
    reg_mut.register_feature(fd_mut)
    assert reg_mut.compute_feature_set_fingerprint(["atr_14"]) != reg.compute_feature_set_fingerprint(["atr_14"])

    df = _make_synthetic_ohlc_with_quotes(n=260, seed=101)
    # Completed-bar M15 / H1 / H4 fixtures aligned to clean closing timestamps
    htf_m15 = pd.DataFrame({
        "timestamp": df["timestamp"].iloc[2::3].tolist(),
        "atr_14": np.linspace(1.25, 3.10, len(df.iloc[2::3])),
    })
    htf_h1 = pd.DataFrame({
        "timestamp": df["timestamp"].iloc[11::12].tolist(),
        "ema_50": np.linspace(2645.0, 2665.0, len(df.iloc[11::12])),
    })
    htf_h4 = pd.DataFrame({
        "timestamp": df["timestamp"].iloc[47::48].tolist(),
        "market_regime": ["TRENDING_BULL" if idx % 2 == 0 else "RANGING_CALM" for idx in range(len(df.iloc[47::48]))],
    })

    computer = CausalFeatureComputer(reg)
    # Apply unmasked first to test individual feature warmup & exact values, then verify warmup mask
    computed = computer.compute_causal_features(
        df,
        feature_ids=sorted(expected_ids),
        htf_data={"M15": htf_m15, "H1": htf_h1, "H4": htf_h4},
        apply_warmup_mask=False,
    )

    opens = df["open"].tolist()
    highs = df["high"].tolist()
    lows = df["low"].tolist()
    closes = df["close"].tolist()
    bids = df["bid"].tolist()
    asks = df["ask"].tolist()

    # Pure-Python reference computations
    r1_ref = [float("nan")] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    r12_ref = [float("nan")] * 12 + [math.log(closes[i] / closes[i - 12]) for i in range(12, len(closes))]
    body_ref = [abs(closes[i] - opens[i]) for i in range(len(closes))]
    roc6_ref = [float("nan")] * 6 + [(closes[i] - closes[i - 6]) / closes[i - 6] for i in range(6, len(closes))]

    tr_ref = [highs[0] - lows[0]] + [
        max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        for i in range(1, len(closes))
    ]
    atr_ref = [float("nan")] * 13 + [sum(tr_ref[i - 13: i + 1]) / 14.0 for i in range(13, len(closes))]

    rvol_ref = [float("nan")] * 12
    for i in range(12, len(closes)):
        win = r1_ref[i - 11: i + 1]
        mu = sum(win) / 12.0
        var = sum((x - mu) ** 2 for x in win) / 11.0
        rvol_ref.append(math.sqrt(var))

    park_ref = [float("nan")] * 13
    park_const = 1.0 / (4.0 * 14.0 * math.log(2.0))
    for i in range(13, len(closes)):
        s_sq = sum((math.log(highs[j] / lows[j])) ** 2 for j in range(i - 13, i + 1))
        park_ref.append(math.sqrt(park_const * s_sq))

    bbw_ref = [float("nan")] * 19
    for i in range(19, len(closes)):
        win = closes[i - 19: i + 1]
        mu = sum(win) / 20.0
        pop_std = math.sqrt(sum((x - mu) ** 2 for x in win) / 20.0)
        bbw_ref.append((4.0 * pop_std) / mu)

    gains_raw = [float("nan")] + [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    losses_raw = [float("nan")] + [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    avg_g = _ref_ema(gains_raw, 1.0 / 14.0, min_periods=14)
    avg_l = _ref_ema(losses_raw, 1.0 / 14.0, min_periods=14)
    rsi_ref = []
    for g, l in zip(avg_g, avg_l):
        if math.isnan(g) or math.isnan(l):
            rsi_ref.append(float("nan"))
        elif g == 0.0 and l == 0.0:
            rsi_ref.append(50.0)
        elif l == 0.0:
            rsi_ref.append(100.0)
        else:
            rs = g / l
            rsi_ref.append(100.0 - 100.0 / (1.0 + rs))

    ema9_ref = _ref_ema(closes, 2.0 / 10.0, min_periods=9)
    ema12_ref = _ref_ema(closes, 2.0 / 13.0, min_periods=12)
    ema26_ref = _ref_ema(closes, 2.0 / 27.0, min_periods=26)
    ema50_ref = _ref_ema(closes, 2.0 / 51.0, min_periods=50)
    ema200_ref = _ref_ema(closes, 2.0 / 201.0, min_periods=200)
    macd_line_ref = [e12 - e26 if not (math.isnan(e12) or math.isnan(e26)) else float("nan") for e12, e26 in zip(ema12_ref, ema26_ref)]
    macd_sig_ref = _ref_ema(macd_line_ref, 2.0 / 10.0, min_periods=9)
    macd_hist_ref = [ml - ms if not (math.isnan(ml) or math.isnan(ms)) else float("nan") for ml, ms in zip(macd_line_ref, macd_sig_ref)]

    # Reference Wilder ADX-14
    pdm_raw = [float("nan")]
    mdm_raw = [float("nan")]
    for i in range(1, len(closes)):
        up_m = highs[i] - highs[i - 1]
        dn_m = lows[i - 1] - lows[i]
        pdm_raw.append(up_m if (up_m > dn_m and up_m > 0.0) else 0.0)
        mdm_raw.append(dn_m if (dn_m > up_m and dn_m > 0.0) else 0.0)
    tr_sm = _ref_ema(tr_ref, 1.0 / 14.0, min_periods=14)
    pdm_sm = _ref_ema(pdm_raw, 1.0 / 14.0, min_periods=14)
    mdm_sm = _ref_ema(mdm_raw, 1.0 / 14.0, min_periods=14)
    dx_raw = []
    for t_s, p_s, m_s in zip(tr_sm, pdm_sm, mdm_sm):
        if math.isnan(t_s) or math.isnan(p_s) or math.isnan(m_s):
            dx_raw.append(float("nan"))
        else:
            pdi = 100.0 * (p_s / max(t_s, 1e-8))
            mdi = 100.0 * (m_s / max(t_s, 1e-8))
            dx_raw.append(100.0 * abs(pdi - mdi) / max(pdi + mdi, 1e-8))
    adx_ref = _ref_ema(dx_raw, 1.0 / 14.0, min_periods=14)

    spread_ref = [asks[i] - bids[i] for i in range(len(closes))]
    spread_atr_ref = [float("nan") if math.isnan(a) else s / max(a, 1e-8) for s, a in zip(spread_ref, atr_ref)]

    # Verify exact numerical agreement on active bars (and no infinities)
    for col, ref_list in [
        ("close", closes),
        ("log_ret_1", r1_ref),
        ("log_ret_12", r12_ref),
        ("candle_body", body_ref),
        ("atr_14", atr_ref),
        ("realized_vol_12", rvol_ref),
        ("parkinson_vol_14", park_ref),
        ("bb_bandwidth_20", bbw_ref),
        ("rsi_14", rsi_ref),
        ("macd_hist", macd_hist_ref),
        ("roc_6", roc6_ref),
        ("ema_9", ema9_ref),
        ("ema_50", ema50_ref),
        ("ema_200", ema200_ref),
        ("adx_14", adx_ref),
        ("spread", spread_ref),
        ("spread_to_atr", spread_atr_ref),
    ]:
        vals = computed[col].to_numpy(dtype=np.float64)
        assert not np.isinf(vals).any(), f"Infinite value produced in {col}"
        for idx in range(len(df)):
            if math.isnan(ref_list[idx]):
                assert math.isnan(vals[idx]), f"{col}[{idx}] expected NaN, got {vals[idx]}"
            else:
                assert vals[idx] == pytest.approx(ref_list[idx], rel=1e-9, abs=1e-9), f"Mismatch in {col}[{idx}]"

    # Genuine volume remains NaN if absent; HTF + session_name present cleanly
    assert computed["volume"].isna().all()
    assert computed["session_name"].notna().all()
    assert set(computed["session_name"].unique()).issubset(
        {"ASIAN_CORE", "LONDON_CORE", "NEW_YORK_CORE", "LONDON_NY_OVERLAP", "MAINTENANCE_ROLLOVER_BREAK", "OFF_PEAK_CONSOLIDATION", "WEEKEND_CLOSED"}
    )
    assert pd.isna(computed.loc[0, "m15_atr_14"])
    assert pd.isna(computed.loc[1, "m15_atr_14"])
    assert computed.loc[2, "m15_atr_14"] == pytest.approx(htf_m15.iloc[0]["atr_14"])
    assert pd.isna(computed.loc[10, "h1_ema_50"])
    assert computed.loc[11, "h1_ema_50"] == pytest.approx(htf_h1.iloc[0]["ema_50"])
    assert pd.isna(computed.loc[46, "h4_market_regime"])
    assert computed.loc[47, "h4_market_regime"] == "TRENDING_BULL"

    # Verify strict warmup exclusion on max_warmup=200 (ema_200) -> 0..198 masked
    masked = computer.compute_causal_features(df, feature_ids=["ema_200", "adx_14", "rsi_14", "session_name"], apply_warmup_mask=True)
    assert masked.loc[:198, "is_warmup_excluded"].all()
    assert not masked.loc[199:, "is_warmup_excluded"].any()
    assert masked.loc[:198, "ema_200"].isna().all()
    assert pd.notna(masked.loc[199, "ema_200"])


def test_audit_ohlc_boundary_and_rsi_monotonic_edge_cases():
    """Verify OHLC positivity/geometry rejection, inf rejection, and RSI monotonic/flat limits."""
    computer = CausalFeatureComputer()
    df_up = _make_synthetic_ohlc_with_quotes(n=30, seed=5)
    # Force monotonic strictly increasing close & high > low
    df_up["close"] = [2600.0 + i for i in range(30)]
    df_up["open"] = [2599.5 + i for i in range(30)]
    df_up["high"] = [2601.0 + i for i in range(30)]
    df_up["low"] = [2599.0 + i for i in range(30)]
    df_up["bid"] = df_up["close"] - 0.1
    df_up["ask"] = df_up["close"] + 0.1
    out_up = computer.compute_causal_features(df_up, feature_ids=["rsi_14"], apply_warmup_mask=True)
    assert out_up.loc[28:, "rsi_14"].eq(100.0).all()

    df_flat = df_up.copy()
    df_flat["close"] = 2650.0
    df_flat["open"] = 2650.0
    df_flat["high"] = 2650.5
    df_flat["low"] = 2649.5
    out_flat = computer.compute_causal_features(df_flat, feature_ids=["rsi_14", "spread_to_atr"], apply_warmup_mask=True)
    assert out_flat.loc[28:, "rsi_14"].eq(50.0).all()

    df_bad_px = df_up.copy()
    df_bad_px.loc[5, "close"] = -1.0
    with pytest.raises(CausalityViolationError, match="Non-positive price"):
        computer.compute_causal_features(df_bad_px)

    df_bad_inf = df_up.copy()
    df_bad_inf.loc[5, "high"] = np.inf
    with pytest.raises(CausalityViolationError, match="Non-finite"):
        computer.compute_causal_features(df_bad_inf)

    df_bad_hl = df_up.copy()
    df_bad_hl.loc[4, "high"] = 2590.0
    df_bad_hl.loc[4, "low"] = 2600.0
    with pytest.raises(CausalityViolationError, match="high < low"):
        computer.compute_causal_features(df_bad_hl)

    df_crossed = df_up.copy()
    df_crossed.loc[3, "bid"] = 2700.0
    df_crossed.loc[3, "ask"] = 2699.5
    with pytest.raises(CausalityViolationError, match="Crossed bid/ask"):
        computer.compute_causal_features(df_crossed)


# =========================================================================
# 2. ADVERSARIAL CAUSALITY, MTF COMPLETION & DST SESSION AUDIT
# =========================================================================


def test_audit_adversarial_future_perturbation_and_mtf_completion_boundaries():
    """
    Tests prefix invariance across all causal features under extreme future shock/NaN tails,
    and proves interval_start MTF shift + partial-candle rejection prevent intra-bar lookahead.
    """
    df_orig = _make_synthetic_ohlc_with_quotes(n=240, seed=19)
    computer = CausalFeatureComputer()
    base_feats = computer.compute_causal_features(df_orig, apply_warmup_mask=False)

    cutoff = 160
    df_shocked = df_orig.copy()
    df_shocked.loc[cutoff + 1:, "close"] = df_orig.loc[cutoff + 1:, "close"] + 750.0
    df_shocked.loc[cutoff + 1:, "high"] = df_orig.loc[cutoff + 1:, "high"] + 755.0
    df_shocked.loc[cutoff + 1:, "low"] = df_orig.loc[cutoff + 1:, "low"] + 745.0
    df_shocked.loc[cutoff + 1:, "open"] = df_orig.loc[cutoff + 1:, "open"] + 748.0
    shocked_feats = computer.compute_causal_features(df_shocked, apply_warmup_mask=False)

    numeric_check_cols = [
        "log_ret_1", "log_ret_12", "candle_body", "atr_14", "realized_vol_12",
        "parkinson_vol_14", "bb_bandwidth_20", "rsi_14", "macd_hist", "roc_6",
        "ema_9", "ema_50", "ema_200", "adx_14", "spread", "spread_to_atr",
    ]
    for col in numeric_check_cols:
        pd.testing.assert_series_equal(
            base_feats.loc[:cutoff, col],
            shocked_feats.loc[:cutoff, col],
            check_names=False,
        )

    # Multi-timeframe interval_start (left-labeled bar open) MUST shift to bar completion time
    start_ts = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
    m5_bars = pd.DataFrame({
        "timestamp": [start_ts + timedelta(minutes=5 * i) for i in range(18)],  # 10:00 .. 11:25
        "open": [2650.0] * 18,
        "high": [2652.0] * 18,
        "low": [2648.0] * 18,
        "close": [2651.0 + 0.1 * i for i in range(18)],
    })
    h1_left_labeled = pd.DataFrame({
        "timestamp": [
            datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc),   # closes 10:00
            datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc),  # closes 11:00
        ],
        "ema_50": [2640.0, 2699.0],
    })
    aligned = computer.compute_causal_features(
        m5_bars,
        feature_ids=["log_ret_1", "h1_ema_50"],
        htf_data={"H1": h1_left_labeled},
        htf_timestamp_convention="interval_start",
        apply_warmup_mask=False,
    )
    # At 10:05 .. 10:55 (indices 1..11), the 10:00-11:00 H1 bar is NOT finished -> must still use 09:00-10:00 bar (2640.0)!
    assert aligned.loc[0:11, "h1_ema_50"].eq(2640.0).all()
    # Exactly at 11:00 (index 12), completed 10:00-11:00 H1 bar becomes available -> 2699.0
    assert aligned.loc[12:, "h1_ema_50"].eq(2699.0).all()

    # Partial HTF candle must fail closed unless explicitly allowed
    h1_partial = h1_left_labeled.copy()
    h1_partial["is_partial"] = [False, True]
    with pytest.raises(CausalityViolationError, match="Partial/incomplete"):
        computer.compute_causal_features(
            m5_bars,
            htf_data={"H1": h1_partial},
            htf_timestamp_convention="interval_start",
        )

    # Audit integration with Phase 15.4.4 leakage detector catches lookahead shift(-1)
    def leaky_fn(arr: np.ndarray) -> np.ndarray:
        return pd.Series(arr).shift(-1).to_numpy()[:, None]

    findings = computer.audit_feature_causality(m5_bars, leaky_fn, feature_columns=["future_close"])
    assert any(f.severity == "CRITICAL" for f in findings)


def test_audit_dst_session_boundaries():
    """Verify DST transition timestamps map causally and accurately between winter GMT/EST and summer BST/EDT."""
    # Summer (July 2026: London BST=UTC+1, NY EDT=UTC-4): 12:30 UTC = 13:30 London & 08:30 NY -> LONDON_NY_OVERLAP
    # Winter (Dec 2026: London GMT=UTC, NY EST=UTC-5): 12:30 UTC = 12:30 London & 07:30 NY -> LONDON_CORE only
    df = pd.DataFrame({
        "timestamp": [
            datetime(2026, 7, 15, 12, 30, tzinfo=timezone.utc),
            datetime(2026, 12, 15, 12, 30, tzinfo=timezone.utc),
        ],
        "open": [2650.0, 2650.0],
        "high": [2652.0, 2652.0],
        "low": [2648.0, 2648.0],
        "close": [2651.0, 2651.0],
    })
    out = CausalFeatureComputer().compute_causal_features(df, feature_ids=["session_name"], apply_warmup_mask=False)
    assert out.loc[0, "session_name"] == "LONDON_NY_OVERLAP"
    assert out.loc[1, "session_name"] == "LONDON_CORE"


# =========================================================================
# 3. LABEL METHODOLOGY, MISSING OUTCOMES & LATENCY GUARD AUDIT
# =========================================================================


def test_audit_all_5_label_families_and_missing_latency_guards():
    """
    Independently verifies formulas across all 5 label families, guarantees NaN/missing
    outcomes never coerce silently to 0.0, and proves latency-window skip prevents leakage.
    """
    t0 = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
    # Deterministic close path at entry=2500.0
    closes = [2500.0, 2505.0, 2502.5, 2500.0, 2497.5, 2510.0, 2500.0]
    highs =  [2501.0, 2506.0, 2504.0, 2502.0, 2499.0, 2512.0, 2501.0]
    lows =   [2499.0, 2504.0, 2501.0, 2498.0, 2496.0, 2508.0, 2499.0]
    df = pd.DataFrame({
        "timestamp": [t0 + timedelta(minutes=5 * i) for i in range(len(closes))],
        "open": closes,
        "high": highs,
        "low": lows,
        "close": closes,
    })

    # 1. BINARY_CLASSIFICATION at i=0, h=1 (ret = 5/2500*10000 = 20 bps)
    bin_cfg = LabelConfiguration(label_id="b", label_type=LabelType.BINARY_CLASSIFICATION, horizon_bars=1, positive_threshold_bps=15.0)
    b_res = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df, bin_cfg)
    assert b_res[0].target_value == 1.0
    assert b_res[1].target_value == 0.0  # -9.98 bps < 15 bps
    assert b_res[-1].is_censored and b_res[-1].target_value is None

    # 2. MULTICLASS_CLASSIFICATION symmetric deadband
    mc_cfg = LabelConfiguration(label_id="m", label_type=LabelType.MULTICLASS_CLASSIFICATION, horizon_bars=1, neutral_band_bps=15.0)
    m_res = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df, mc_cfg)
    assert m_res[0].target_value == 1.0
    assert m_res[1].target_value == 0.0
    assert m_res[4].target_value == 1.0

    # 3. REGRESSION exact return bps
    reg_cfg = LabelConfiguration(label_id="r", label_type=LabelType.REGRESSION, horizon_bars=2)
    r_res = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df, reg_cfg)
    assert r_res[0].target_value == pytest.approx(10.0, abs=1e-6)  # (2502.5 - 2500)/2500 * 10000

    # 4. Missing future close (NaN) MUST NEVER silently turn into 0.0
    df_nan = df.copy()
    df_nan.loc[2, "close"] = np.nan
    b_nan = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df_nan, LabelConfiguration(label_id="bn", label_type=LabelType.BINARY_CLASSIFICATION, horizon_bars=2))
    assert b_nan[0].target_value is None and b_nan[0].is_censored and not b_nan[0].event_occurred

    # 5. Latency guard: entry_latency_ms = 600_000ms (10 min = 2 bars)
    # Bar 1 (+20 bps) occurs at +5m < t_start (+10m), so TIME_TO_EVENT must skip bar 1 and hit bar 5 (+40 bps) at +25m - 10m = 900s!
    tte_cfg = LabelConfiguration(
        label_id="tte",
        label_type=LabelType.TIME_TO_EVENT,
        horizon_bars=5,
        positive_threshold_bps=15.0,
        entry_latency_ms=600_000,
    )
    tte_res = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df, tte_cfg)
    assert tte_res[0].event_occurred is True
    assert tte_res[0].label_end_timestamp_utc == t0 + timedelta(minutes=25)
    assert tte_res[0].target_value == pytest.approx(900.0)

    # 6. TRIPLE_BARRIER conservative SL-first simultaneous breach check & latency skip
    df_tie = pd.DataFrame({
        "timestamp": [t0 + timedelta(minutes=5 * i) for i in range(4)],
        "open": [2500.0, 2500.0, 2500.0, 2500.0],
        "high": [2501.0, 2550.0, 2550.0, 2550.0],  # huge TP spike at bar 1 & bar 2
        "low":  [2499.0, 2499.0, 2450.0, 2450.0],  # bar 2 hits BOTH SL (2450) and TP (2550)
        "close": [2500.0, 2500.0, 2500.0, 2500.0],
        "atr_14": [2.0, 2.0, 2.0, 2.0],
    })
    # Latency 10m skips bar 1 (TP only at +5m); bar 2 has simultaneous SL+TP -> resolves to -1.0 (SL first)
    tb_cfg = LabelConfiguration(
        label_id="tb",
        label_type=LabelType.TRIPLE_BARRIER,
        horizon_bars=3,
        tp_atr_multiplier=2.0,
        sl_atr_multiplier=1.0,
        entry_latency_ms=600_000,
    )
    tb_res = InstitutionalLabelEngine.generate_synthetic_or_research_labels(df_tie, tb_cfg)
    assert tb_res[0].target_value == -1.0
    assert tb_res[0].label_end_timestamp_utc == t0 + timedelta(minutes=10)

    # Purging compatibility with Phase 15.4.4 InstitutionalValidationEngine
    df_long = _make_synthetic_ohlc_with_quotes(n=40, seed=9)
    long_tb = InstitutionalLabelEngine.generate_synthetic_or_research_labels(
        df_long,
        LabelConfiguration(label_id="tb_p", label_type=LabelType.TRIPLE_BARRIER, horizon_bars=6, bar_duration_seconds=300.0),
    )
    obs_records = [x.to_observation_timestamp_record() for x in long_tb]
    val_plan = InstitutionalValidationEngine.build_validation_plan(
        records=obs_records,
        split_config=SplitConfiguration(
            split_method=SplitMethod.EXPANDING_WINDOW,
            train_window_seconds=3600.0,
            validation_window_seconds=1800.0,
            purge_config=PurgeConfig(enabled=True, purge_on_label_overlap=True, purge_on_info_availability=True),
            embargo_config=EmbargoConfig(mode=EmbargoMode.TIME_BASED, embargo_duration_seconds=300.0),
        ),
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
    )
    assert val_plan.is_leak_free is True
    assert val_plan.folds[0].purged_count > 0


# =========================================================================
# 4. PREPROCESSING FOLD ISOLATION AUDIT
# =========================================================================


def test_audit_preprocessing_fold_isolation_and_hardened_guards():
    """Verifies exact training-fold scaling math and rejection of fold/schema/inf/degenerate contamination."""
    rng = np.random.default_rng(12)
    t0 = datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc)
    X_train = pd.DataFrame({
        "f1": [10.0, 12.0, 14.0, np.nan, 16.0],  # median = 13.0 -> imputed [10,12,14,13,16]
        "f2": [1.0, 2.0, 3.0, 4.0, 5.0],
        "session_name": ["LONDON_CORE", "LONDON_CORE", "NEW_YORK_CORE", "LONDON_CORE", "NEW_YORK_CORE"],
    })
    X_val = pd.DataFrame({
        "f1": [5000.0, 9000.0],
        "f2": [900.0, -900.0],
        "session_name": ["ASIAN_CORE", "LONDON_CORE"],
    })

    pipe = FoldAwarePreprocessorPipeline(
        PreprocessingConfig(numeric_imputer=ImputerStrategy.MEDIAN, scaler=ScalerStrategy.STANDARD),
        numeric_columns=["f1", "f2"],
        categorical_columns=["session_name"],
    )
    with pytest.raises(PreprocessingLeakageError, match="UNFITTED_PIPELINE"):
        pipe.transform(X_val, indices=[5, 6], partition_name="VALIDATION")

    pipe.fit(
        X_train,
        fold_id="fold_1",
        train_indices=[0, 1, 2, 3, 4],
        fit_start_utc=t0,
        fit_end_utc=t0 + timedelta(minutes=20),
    )
    fp_before = pipe.fitted_params_fingerprint
    arr_val = pipe.transform(X_val, indices=[5, 6], partition_name="VALIDATION", fold_id="fold_1")
    assert pipe.fitted_params_fingerprint == fp_before

    # Independent StandardScaler calculation on imputed training vector [10, 12, 14, 13, 16]
    imp_f1 = [10.0, 12.0, 14.0, 13.0, 16.0]
    mu_1 = sum(imp_f1) / 5.0
    sd_1 = math.sqrt(sum((x - mu_1) ** 2 for x in imp_f1) / 5.0)
    assert arr_val[0, 0] == pytest.approx((5000.0 - mu_1) / sd_1, rel=1e-9)

    # Hardened Phase 16.1 rejections
    with pytest.raises(PreprocessingLeakageError, match="FOLD_MISMATCH"):
        pipe.transform(X_val, indices=[5, 6], partition_name="VALIDATION", fold_id="fold_2")

    with pytest.raises(PreprocessingLeakageError, match="INDEX_CONTAMINATION"):
        pipe.transform(X_val, indices=[4, 5], partition_name="VALIDATION")

    with pytest.raises(PreprocessingLeakageError, match="SCHEMA_MISMATCH"):
        pipe.transform(X_val.drop(columns=["f2"]), indices=[5, 6], partition_name="VALIDATION")

    X_inf = X_val.copy()
    X_inf.loc[0, "f1"] = np.inf
    with pytest.raises(PreprocessingLeakageError, match="NON_FINITE_FEATURE"):
        pipe.transform(X_inf, indices=[5, 6], partition_name="VALIDATION")

    # Degenerate zero-variance elimination check
    pipe_const = FoldAwarePreprocessorPipeline(
        PreprocessingConfig(feature_selection=FeatureSelectionStrategy.VARIANCE_THRESHOLD, variance_threshold=0.0),
        numeric_columns=["f_const"],
    )
    with pytest.raises(PreprocessingLeakageError, match="DEGENERATE_FEATURES"):
        pipe_const.fit(
            pd.DataFrame({"f_const": [1.0, 1.0, 1.0]}),
            fold_id="f_const",
            train_indices=[0, 1, 2],
            fit_start_utc=t0,
            fit_end_utc=t0 + timedelta(minutes=10),
        )


# =========================================================================
# 5. MODEL REGISTRY GOVERNANCE, EVALUATION & SECURITY BOUNDARY AUDIT
# =========================================================================


@pytest.mark.asyncio
async def test_audit_model_registry_governance_and_security_boundaries(db_session: AsyncSession):
    """
    Verifies algorithm-task compatibility, cost-model binding, untrained artifact isolation,
    and fail-closed blocking of protected Phase 4 / holdout / contaminated Parquet / 2026 paths.
    """
    syn_cat = _synthetic_catalog()
    exp = await ExperimentManagementService.create_experiment(
        db_session,
        name="Phase 16.1 Audit Registry Exp",
        strategy_id="syn_audit_ml",
        strategy_version="1.0.0",
        timeframe="M5",
        dataset_id=SYNTHETIC_DS_ID,
        dataset_revision=1,
        dataset_sha256=SYNTHETIC_SHA,
        sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        sample_end_utc=datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc),
        entry_config={"features": ["log_ret_1", "atr_14"]},
        exit_config={"tp": 2.0},
        risk_config={"risk": 0.01},
        cost_model_id="conservative_spot_gold",
        actor="audit@synthetic",
        catalog=syn_cat,
    )

    cls_lbl = LabelConfiguration(label_id="cls", label_type=LabelType.BINARY_CLASSIFICATION, horizon_bars=12)
    reg_lbl = LabelConfiguration(label_id="reg", label_type=LabelType.REGRESSION, horizon_bars=12)
    prep = PreprocessingConfig()

    # Algorithm / Task mismatch blocked
    with pytest.raises(MLModelSpecError, match="ALGORITHM_TASK_MISMATCH"):
        await MLResearchRegistryService.register_model_specification(
            db_session,
            experiment_id=exp.id,
            model_id="bad_combo_1",
            algorithm="ridge_regression",
            model_version="1.0.0",
            feature_columns=["log_ret_1", "atr_14"],
            label_config=cls_lbl,
            preprocessing_config=prep,
            actor="audit@synthetic",
            catalog=syn_cat,
        )

    with pytest.raises(MLModelSpecError, match="ALGORITHM_TASK_MISMATCH"):
        await MLResearchRegistryService.register_model_specification(
            db_session,
            experiment_id=exp.id,
            model_id="bad_combo_2",
            algorithm="prior_dummy",
            model_version="1.0.0",
            feature_columns=["log_ret_1", "atr_14"],
            label_config=reg_lbl,
            preprocessing_config=prep,
            actor="audit@synthetic",
            catalog=syn_cat,
        )

    # Cost model mismatch blocked
    with pytest.raises(MLModelSpecError, match="COST_MODEL_MISMATCH"):
        await MLResearchRegistryService.register_model_specification(
            db_session,
            experiment_id=exp.id,
            model_id="bad_cost",
            algorithm="multinomial_logistic_regression",
            model_version="1.0.0",
            feature_columns=["log_ret_1", "atr_14"],
            label_config=cls_lbl,
            preprocessing_config=prep,
            evaluation_config=EvaluationConfiguration(cost_model_id="optimistic_spot_gold"),
            actor="audit@synthetic",
            catalog=syn_cat,
        )

    # Protected dataset path / unknown / tampered SHA security boundary enforcement (zero file access)
    for bad_path in ("data/parquet/XAUUSD/XAUUSD_M1.parquet", "data/holdout/sealed_holdout.parquet", "development_dataset.parquet", "raw_2026/xauusd.csv"):
        with pytest.raises(DatasetSecurityError, match="SECURITY VIOLATION"):
            InstitutionalLabelEngine.verify_dataset_authorization(
                dataset_id=SYNTHETIC_DS_ID,
                dataset_revision=1,
                dataset_sha256=SYNTHETIC_SHA,
                instrument="XAUUSD",
                timeframe="M5",
                sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
                sample_end_utc=datetime(2026, 11, 3, 0, 0, tzinfo=timezone.utc),
                dataset_path_hint=bad_path,
                catalog=syn_cat,
            )

    with pytest.raises(LabelGenerationError, match="DATASET_PROVENANCE_BLOCKED"):
        InstitutionalLabelEngine.verify_dataset_authorization(
            dataset_id=SYNTHETIC_DS_ID,
            dataset_revision=1,
            dataset_sha256="0" * 64,  # tampered checksum
            instrument="XAUUSD",
            timeframe="M5",
            sample_start_utc=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
            sample_end_utc=datetime(2026, 11, 3, 0, 0, tzinfo=timezone.utc),
            catalog=syn_cat,
        )


def test_audit_evaluation_methodology_math_disclosures_and_cost_completeness():
    """
    Independently verifies classification/regression/calibration formulas, non-finite guards,
    economic-significance disclaimers, and cost-completeness fail-closed enforcement.
    """
    y_bin = np.array([0, 1, 1, 0])
    probs_bin = np.array([[0.9, 0.1], [0.2, 0.8], [0.4, 0.6], [0.7, 0.3]])
    cls_rep = InstitutionalEvaluationSuite.evaluate_classification(y_bin, probs_bin)

    # Independent Brier = mean((p1 - y)^2) = (0.1^2 + (-0.2)^2 + (-0.4)^2 + 0.3^2) / 4 = 0.075
    assert cls_rep.accuracy == pytest.approx(1.0)
    assert cls_rep.brier_score == pytest.approx(0.075, abs=1e-6)
    assert len(cls_rep.methodology_disclosures) >= 2
    assert any("transaction costs" in d.lower() for d in cls_rep.methodology_disclosures)

    # Reject non-finite / negative probabilities
    with pytest.raises(ValueError, match="Non-finite"):
        InstitutionalEvaluationSuite.evaluate_classification(y_bin, np.array([[np.nan, 0.5], [0.2, 0.8], [0.4, 0.6], [0.7, 0.3]]))
    with pytest.raises(ValueError, match="non-negative"):
        InstitutionalEvaluationSuite.evaluate_classification(y_bin, np.array([[-0.1, 1.1], [0.2, 0.8], [0.4, 0.6], [0.7, 0.3]]))

    y_reg = np.array([10.0, -5.0, 2.0, -8.0])
    y_hat = np.array([8.0, -4.0, 3.0, -6.0])
    reg_rep = InstitutionalEvaluationSuite.evaluate_regression(y_reg, y_hat)
    assert reg_rep.mae == pytest.approx(1.5, abs=1e-6)
    assert reg_rep.rmse == pytest.approx(math.sqrt(2.5), abs=1e-6)
    assert reg_rep.directional_accuracy == pytest.approx(1.0, abs=1e-6)
    assert len(reg_rep.methodology_disclosures) >= 2

    with pytest.raises(ValueError, match="Non-finite"):
        InstitutionalEvaluationSuite.evaluate_regression(y_reg, np.array([1.0, np.inf, 2.0, 3.0]))

    # Incomplete overnight financing schedule withholds net_pnl_usd cleanly
    spec = get_instrument_spec("XAUUSD")
    legacy = COST_SCENARIOS["conservative_spot_gold"]
    cost_engine = InstitutionalTransactionCostEngine(
        commission_schedule=legacy.to_institutional_engine().commission_schedule,
        slippage_spec=legacy.to_institutional_engine().slippage_spec,
        financing_schedule=FinancingSchedule(is_configured=False, calculation_mode=SwapCalculationMode.UNCONFIGURED),
    )
    t_in = TradeCostInput(
        symbol="XAUUSD",
        side="LONG",
        volume_lots=0.10,
        contract_size=spec.contract_size,
        entry_bid=2650.0,
        entry_ask=2650.25,
        exit_bid=2660.0,
        exit_ask=2660.25,
        entry_time_utc=datetime(2026, 11, 2, 21, 30, tzinfo=timezone.utc),
        exit_time_utc=datetime(2026, 11, 3, 21, 30, tzinfo=timezone.utc),
        point_size=spec.tick_size,
    )
    report = InstitutionalEvaluationSuite.evaluate_cost_adjusted_oos_trades([t_in], cost_engine=cost_engine)
    assert report.cost_decomposition.is_cost_complete is False
    assert report.cost_decomposition.cost_completeness_status == "INCOMPLETE_MISSING_FINANCING_RATES"
    assert report.cost_decomposition.final_net_realized_pnl_usd is None
    assert report.core_metrics.net_pnl_usd is None
