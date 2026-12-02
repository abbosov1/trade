"""
Phase 16.0: Configurable ML Target & Label Architecture with Interval Governance.

Supports:
- BINARY_CLASSIFICATION (directional upside vs non-upside over horizon)
- MULTICLASS_CLASSIFICATION (-1 SELL, 0 WAIT, +1 BUY)
- REGRESSION (continuous log-return / ATR-normalized outcome)
- TIME_TO_EVENT (bars / seconds until barrier threshold breach or censoring at horizon)
- TRIPLE_BARRIER (reusing TripleBarrierConfig contract from Phase 3)

Every generated label records explicit UTC observation, label-start, label-end, and
information-availability timestamps so Phase 15.4.4 purging & embargo isolate all
overlapping horizons without lookahead leakage.
"""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd

from backend.app.quant.experiments.dataset_catalog import ResearchDatasetCatalog, get_default_dataset_catalog
from backend.app.quant.experiments.provenance import (
    DatasetSecurityError,
    compute_canonical_config_hash,
    is_prohibited_dataset_path,
    sanitize_json_payload,
)
from backend.app.quant.labeling.triple_barrier import TripleBarrierConfig
from backend.app.quant.timing import validate_decision_timestamp
from backend.app.quant.validation.schemas import ObservationTimestampRecord


class LabelType(str, Enum):
    """Supported institutional ML prediction target types."""
    BINARY_CLASSIFICATION = "BINARY_CLASSIFICATION"
    MULTICLASS_CLASSIFICATION = "MULTICLASS_CLASSIFICATION"
    REGRESSION = "REGRESSION"
    TIME_TO_EVENT = "TIME_TO_EVENT"
    TRIPLE_BARRIER = "TRIPLE_BARRIER"


class LabelGenerationError(ValueError):
    """Raised when label specification or causal interval invariants fail."""
    pass


@dataclass(frozen=True)
class LabelConfiguration:
    """Canonical versioned configuration for ML target generation and horizon intervals."""
    label_id: str
    label_type: LabelType
    version: str = "1.0.0"
    horizon_bars: int = 16
    bar_duration_seconds: float = 300.0
    entry_latency_ms: int = 100
    positive_threshold_bps: float = 10.0
    neutral_band_bps: float = 5.0
    tp_atr_multiplier: float = 2.2
    sl_atr_multiplier: float = 1.2
    cost_scenario_id: str = "conservative_spot_gold"
    triple_barrier_contract: Optional[Dict[str, Any]] = None
    description: str = ""

    def __post_init__(self) -> None:
        if self.horizon_bars < 1:
            raise LabelGenerationError(f"horizon_bars must be >= 1, got {self.horizon_bars}")
        if self.bar_duration_seconds <= 0:
            raise LabelGenerationError(f"bar_duration_seconds must be > 0, got {self.bar_duration_seconds}")
        if self.entry_latency_ms < 0:
            raise LabelGenerationError(f"entry_latency_ms cannot be negative, got {self.entry_latency_ms}")
        if self.label_type == LabelType.TRIPLE_BARRIER and (self.tp_atr_multiplier <= 0 or self.sl_atr_multiplier <= 0):
            raise LabelGenerationError("TRIPLE_BARRIER requires strictly positive TP and SL ATR multipliers.")

    @property
    def max_horizon_seconds(self) -> float:
        return float(self.horizon_bars) * float(self.bar_duration_seconds)

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["label_type"] = self.label_type.value
        payload["max_horizon_seconds"] = self.max_horizon_seconds
        if self.label_type == LabelType.TRIPLE_BARRIER and not payload.get("triple_barrier_contract"):
            tb = TripleBarrierConfig(
                tp_multiplier=self.tp_atr_multiplier,
                sl_multiplier=self.sl_atr_multiplier,
                vertical_horizon_bars=self.horizon_bars,
                vertical_horizon_minutes=max(1, int(round(self.max_horizon_seconds / 60.0))),
                latency_ms=self.entry_latency_ms,
                cost_scenario=self.cost_scenario_id,
                label_version=self.version,
            )
            payload["triple_barrier_contract"] = asdict(tb)
        return sanitize_json_payload(payload)

    def compute_fingerprint(self) -> str:
        return compute_canonical_config_hash(self.to_dict())


@dataclass(frozen=True)
class LabeledObservationInterval:
    """Explicit observation + outcome span for one labeled sample (Phase 15.4.4 compatible)."""
    index: int
    observation_timestamp_utc: datetime
    label_start_timestamp_utc: datetime
    label_end_timestamp_utc: datetime
    information_available_utc: datetime
    target_value: Optional[float]
    event_occurred: bool
    is_censored: bool

    def to_observation_timestamp_record(self) -> ObservationTimestampRecord:
        return ObservationTimestampRecord(
            index=self.index,
            observation_timestamp_utc=self.observation_timestamp_utc,
            label_start_timestamp_utc=self.label_start_timestamp_utc,
            label_end_timestamp_utc=self.label_end_timestamp_utc,
            information_available_utc=self.information_available_utc,
        )


def list_supported_label_architectures() -> List[Dict[str, Any]]:
    """Catalog metadata describing all 5 architectural label interfaces."""
    return [
        {
            "label_type": LabelType.BINARY_CLASSIFICATION.value,
            "target_domain": "{0, 1}",
            "interval_contract": "[t_obs + latency, t_{obs + horizon_bars}]",
            "purging_rule": "Purge any training sample whose label_end >= validation start.",
            "description": "Binary directional return target exceeding positive_threshold_bps after latency.",
        },
        {
            "label_type": LabelType.MULTICLASS_CLASSIFICATION.value,
            "target_domain": "{-1 (SELL), 0 (WAIT), +1 (BUY)}",
            "interval_contract": "[t_obs + latency, t_{obs + horizon_bars}]",
            "purging_rule": "Purge any training sample whose label_end >= validation start.",
            "description": "Three-class directional classification separating SELL, WAIT, and BUY regimes.",
        },
        {
            "label_type": LabelType.REGRESSION.value,
            "target_domain": "R (continuous forward log return in bps)",
            "interval_contract": "[t_obs + latency, t_{obs + horizon_bars}]",
            "purging_rule": "Purge any training sample whose label_end >= validation start.",
            "description": "Continuous forward horizon return target for magnitude and edge regression.",
        },
        {
            "label_type": LabelType.TIME_TO_EVENT.value,
            "target_domain": "(duration_seconds > 0, event_observed in {0, 1})",
            "interval_contract": "[t_obs + latency, min(t_event, t_{obs + horizon_bars})]",
            "purging_rule": "Interval spans realized event resolution or censoring time so overlap purging holds strictly.",
            "description": "Survival / time-to-barrier-breach target tracking exact barrier-hit or horizon censoring time.",
        },
        {
            "label_type": LabelType.TRIPLE_BARRIER.value,
            "target_domain": "{-1 (STOP_OR_SHORT), 0 (TIME_TIMEOUT), +1 (TP_LONG)}",
            "interval_contract": "[t_entry >= t_obs + latency, t_exit <= t_vertical]",
            "purging_rule": "Reuses TripleBarrierConfig bounds; purges whenever t_exit overlaps validation partition.",
            "description": "Synchronized Bid/Ask triple-barrier path-dependent target using ATR-scaled barriers.",
        },
    ]


class InstitutionalLabelEngine:
    """
    Constructs labeled target series and explicit outcome intervals strictly on
    allowlisted research datasets or labeled synthetic fixtures.
    """

    @staticmethod
    def verify_dataset_authorization(
        *,
        dataset_id: str,
        dataset_revision: int,
        dataset_sha256: str,
        instrument: str,
        timeframe: str,
        sample_start_utc: datetime,
        sample_end_utc: datetime,
        dataset_path_hint: Optional[str] = None,
        catalog: Optional[ResearchDatasetCatalog] = None,
    ) -> None:
        if dataset_path_hint and is_prohibited_dataset_path(dataset_path_hint):
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Label generation prohibited on protected dataset path '{dataset_path_hint}'."
            )
        cat = catalog or get_default_dataset_catalog()
        prov = cat.validate_dataset_provenance(
            dataset_id=dataset_id,
            dataset_revision=dataset_revision,
            dataset_sha256=dataset_sha256,
            instrument=instrument,
            timeframe=timeframe,
            sample_start_utc=sample_start_utc,
            sample_end_utc=sample_end_utc,
            dataset_path_hint=dataset_path_hint,
        )
        if not prov.is_valid:
            raise LabelGenerationError("DATASET_PROVENANCE_BLOCKED: " + "; ".join(prov.errors))

    @classmethod
    def generate_synthetic_or_research_labels(
        cls,
        df: pd.DataFrame,
        config: LabelConfiguration,
    ) -> List[LabeledObservationInterval]:
        """
        Computes target outcomes and explicit UTC observation/label/availability intervals.
        Strictly enforces horizon boundaries: observations lacking complete future horizon bars
        at the tail are marked censored/None rather than fabricating outcomes.
        """
        if "timestamp" not in df.columns or "close" not in df.columns:
            raise LabelGenerationError("Input DataFrame must contain 'timestamp' and 'close'.")
        if df.empty:
            raise LabelGenerationError("Cannot compute labels on empty DataFrame.")

        ts_list = [validate_decision_timestamp(v).to_pydatetime() for v in df["timestamp"].tolist()]
        closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=np.float64)
        highs = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=np.float64) if "high" in df.columns else closes
        lows = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=np.float64) if "low" in df.columns else closes

        n = len(df)
        h = config.horizon_bars
        latency_td = timedelta(milliseconds=config.entry_latency_ms)
        intervals: List[LabeledObservationInterval] = []

        # Simple causal rolling ATR proxy for barrier scaling if atr_14 missing
        if "atr_14" in df.columns:
            atrs = pd.to_numeric(df["atr_14"], errors="coerce").to_numpy(dtype=np.float64)
        else:
            tr = np.maximum(highs - lows, np.abs(highs - np.roll(closes, 1)))
            tr[0] = highs[0] - lows[0]
            atrs = pd.Series(tr).rolling(14, min_periods=1).mean().to_numpy(dtype=np.float64)

        for i in range(n):
            t_obs = ts_list[i]
            t_start = t_obs + latency_td
            end_idx = min(n - 1, i + h)
            tail_incomplete = (i + h) >= n

            if tail_incomplete:
                # Never fabricate future bars past the sample boundary
                t_end = ts_list[end_idx] + timedelta(seconds=config.bar_duration_seconds)
                if t_end <= t_start:
                    t_end = t_start + timedelta(seconds=config.bar_duration_seconds)
                intervals.append(
                    LabeledObservationInterval(
                        index=i,
                        observation_timestamp_utc=t_obs,
                        label_start_timestamp_utc=t_start,
                        label_end_timestamp_utc=t_end,
                        information_available_utc=t_end,
                        target_value=None,
                        event_occurred=False,
                        is_censored=True,
                    )
                )
                continue

            entry_px = closes[i]
            horizon_px = closes[end_idx]
            t_end = ts_list[end_idx]
            event_occurred = True
            censored = False
            target_val: Optional[float]

            if not (np.isfinite(entry_px) and entry_px > 0.0):
                # Invalid or missing entry observation: cannot construct causal label
                if t_end <= t_start:
                    t_end = t_start + timedelta(seconds=config.bar_duration_seconds)
                intervals.append(
                    LabeledObservationInterval(
                        index=i,
                        observation_timestamp_utc=t_obs,
                        label_start_timestamp_utc=t_start,
                        label_end_timestamp_utc=t_end,
                        information_available_utc=t_end,
                        target_value=None,
                        event_occurred=False,
                        is_censored=True,
                    )
                )
                continue

            if config.label_type in (
                LabelType.BINARY_CLASSIFICATION,
                LabelType.MULTICLASS_CLASSIFICATION,
                LabelType.REGRESSION,
            ):
                if not (np.isfinite(horizon_px) and horizon_px > 0.0):
                    # Missing/corrupted future horizon price must stay uncensored-None, never coerce NaN->0.0
                    target_val = None
                    event_occurred = False
                    censored = True
                else:
                    ret_bps = ((horizon_px - entry_px) / entry_px) * 10_000.0
                    if config.label_type == LabelType.BINARY_CLASSIFICATION:
                        target_val = 1.0 if ret_bps >= config.positive_threshold_bps else 0.0
                    elif config.label_type == LabelType.MULTICLASS_CLASSIFICATION:
                        if ret_bps >= config.neutral_band_bps:
                            target_val = 1.0
                        elif ret_bps <= -config.neutral_band_bps:
                            target_val = -1.0
                        else:
                            target_val = 0.0
                    else:
                        target_val = round(float(ret_bps), 6)
            elif config.label_type == LabelType.TIME_TO_EVENT:
                # Evaluate only bars reachable at or after entry availability t_start = t_obs + entry_latency_ms
                if ts_list[end_idx] < t_start:
                    target_val = None
                    event_occurred = False
                    censored = True
                    t_end = t_start + timedelta(seconds=config.bar_duration_seconds)
                else:
                    hit_idx: Optional[int] = None
                    missing_path_bar = False
                    for j in range(i + 1, end_idx + 1):
                        if ts_list[j] < t_start:
                            continue
                        if not np.isfinite(closes[j]):
                            missing_path_bar = True
                            break
                        move_bps = abs((closes[j] - entry_px) / entry_px) * 10_000.0
                        if move_bps >= config.positive_threshold_bps:
                            hit_idx = j
                            break
                    if hit_idx is not None:
                        t_end = ts_list[hit_idx]
                        target_val = float((t_end - t_start).total_seconds())
                        event_occurred = True
                        censored = False
                    elif missing_path_bar:
                        target_val = None
                        event_occurred = False
                        censored = True
                    else:
                        target_val = float((t_end - t_start).total_seconds())
                        event_occurred = False
                        censored = True
            else:
                # TRIPLE_BARRIER conservative path check (SL evaluated before TP on simultaneous breach; respects t_start)
                if ts_list[end_idx] < t_start:
                    target_val = None
                    event_occurred = False
                    censored = True
                    t_end = t_start + timedelta(seconds=config.bar_duration_seconds)
                else:
                    atr_val = max(0.5, float(atrs[i]) if np.isfinite(atrs[i]) else 1.0)
                    tp_px = entry_px + (config.tp_atr_multiplier * atr_val)
                    sl_px = entry_px - (config.sl_atr_multiplier * atr_val)
                    outcome: Optional[float] = 0.0
                    hit_idx = end_idx
                    for j in range(i + 1, end_idx + 1):
                        if ts_list[j] < t_start:
                            continue
                        if not (np.isfinite(lows[j]) and np.isfinite(highs[j]) and lows[j] <= highs[j]):
                            outcome = None
                            hit_idx = j
                            break
                        hit_sl = lows[j] <= sl_px
                        hit_tp = highs[j] >= tp_px
                        if hit_sl:
                            outcome = -1.0
                            hit_idx = j
                            break
                        if hit_tp:
                            outcome = 1.0
                            hit_idx = j
                            break
                    t_end = ts_list[hit_idx]
                    target_val = outcome
                    if outcome is None:
                        event_occurred = False
                        censored = True
                    else:
                        event_occurred = (outcome != 0.0)
                        censored = (outcome == 0.0)

            intervals.append(
                LabeledObservationInterval(
                    index=i,
                    observation_timestamp_utc=t_obs,
                    label_start_timestamp_utc=t_start,
                    label_end_timestamp_utc=t_end,
                    information_available_utc=t_end,
                    target_value=target_val,
                    event_occurred=event_occurred,
                    is_censored=censored,
                )
            )

        return intervals
