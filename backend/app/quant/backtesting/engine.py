"""
Institutional Backtesting Engine for XAU/USD Spot Gold (Remediated Step 5.2).

Implements deterministic counterfactual quote replay across chronological walk-forward folds:
1. Dynamic bid/ask spread deduction embedded directly in executable prices:
   - Long entries execute at Ask; Long exits execute at Bid.
   - Short entries execute at Bid; Short exits execute at Ask.
   - No double-counting of spreads.
2. Independent round-turn commission and slippage friction models.
3. Genuine counterfactual quote-bar replay using historical M1 bid/ask quotes:
   - No label-derived target outcomes or target prices determine trade execution.
   - Intrabar Stop-Loss first collision resolution (conservative principle).
   - Session gap detection (>15 min) and development period boundary exits.
4. Strict calibrated probability ingestion:
   - Joins raw fold predictions with `oof_predictions_calibrated_pooled.parquet`.
   - Rejects duplicate keys, missing rows, and unnormalized probabilities.
   - Strict no-silent-fallback policy (raises hard exception if calibrated data is missing).
   - Preserves Fold 1 intentionally uncalibrated invariant.
5. Continuous chronological position locking across fold boundaries (no artificial boundary resets).
6. Timezone-aware America/New_York session rollover filter (17:00-18:00 NY local time), respecting US DST.
7. Disjoint fixed-trade-set sensitivity and scenario-aware gating sensitivity.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dt_time, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from backend.app.market_data.forward.models import DataProvenance
from backend.app.market_data.research.schemas import DatasetVerificationToken
from backend.app.quant.backtesting.metrics import (
    PerformanceMetrics,
    calculate_performance_metrics,
)
from backend.app.quant.models.cost_model import (
    COST_SCENARIOS,
    ExecutionCostModel,
)
from backend.app.quant.timing import (
    TimingContractError,
    TimezoneValidationError,
    UnalignedQuoteError,
    is_friday_ny_pre_close,
    resolve_first_eligible_m1_entry,
)
from backend.app.quant.ml.schemas import (
    CALIBRATED_PROBABILITY_COLUMNS,
    FEATURE_ALLOWLIST,
    PROBABILITY_COLUMNS,
    compute_schema_hash,
)
from backend.app.quant.ml.model_trainer import APPROVED_MODEL_CONFIGS
from backend.app.quant.experiments.registry import ExperimentRegistryError
from backend.app.quant.experiments.provenance import (
    build_experiment_data_provenance,
    load_verified_dataset_bytes,
)

logger = logging.getLogger(__name__)

HOLDOUT_CUTOFF_UTC = "2026-01-01 00:00:00+00:00"

# Strict forbidden substrings for data security boundaries
FORBIDDEN_PATH_SUBSTRINGS: Tuple[str, ...] = (
    "holdout",
    "parquet/XAUUSD",
    "development_dataset.parquet",
)

# Fixed immutable production allowlist of permitted source roots established by Phase 10 conventions
DEFAULT_PERMITTED_SOURCE_ROOTS: Tuple[Path, ...] = (
    Path("data/research_datasets").resolve(),
)

# Authoritative accepted source provenance values for institutional quote replay
APPROVED_PROVENANCE_VALUES: Tuple[str, ...] = (
    DataProvenance.LIVE_SOURCE.value,
)

# Secret HMAC key generated per process to seal verified quote caches against tampering or caller forgery
_SEAL_SECRET: bytes = secrets.token_bytes(32)


class CalibratedPredictionsError(RuntimeError):
    """Raised when calibrated predictions are missing, mismatched, or corrupt."""
    pass


class HoldoutAccessViolationError(RuntimeError):
    """Raised when any code attempts to access sealed holdout data."""
    pass


class QuoteCacheSecurityError(RuntimeError):
    """Raised when quote cache path security or boundary invariant is violated."""
    pass


class QuoteCacheProvenanceError(RuntimeError):
    """Raised when quote cache provenance, source identity, manifest checksum, or integrity validation fails."""
    pass


@dataclass
class M1QuoteCache:
    """Pre-loaded in-memory historical M1 bid/ask quotes strictly < 2026-01-01 UTC."""
    m1_ts_us: np.ndarray            # datetime64[us] UTC
    m1_open: np.ndarray             # float64 mid open
    m1_high: np.ndarray             # float64 mid high
    m1_low: np.ndarray              # float64 mid low
    m1_close: np.ndarray            # float64 mid close
    m1_spread: np.ndarray           # float64 floating spread
    m1_bid: np.ndarray              # float64 bar close bid
    m1_ask: np.ndarray              # float64 bar close ask
    total_bars: int
    min_timestamp: str
    max_timestamp: str
    _m1_open_bid: Optional[np.ndarray] = None
    _m1_high_bid: Optional[np.ndarray] = None
    _m1_low_bid: Optional[np.ndarray] = None
    _m1_close_bid: Optional[np.ndarray] = None
    _m1_open_ask: Optional[np.ndarray] = None
    _m1_high_ask: Optional[np.ndarray] = None
    _m1_low_ask: Optional[np.ndarray] = None
    _m1_close_ask: Optional[np.ndarray] = None
    provenance: str = "UNVERIFIED"
    source_dataset_id: str = ""
    source_path: str = ""
    manifest_sha256: Optional[str] = None
    dataset_sha256: Optional[str] = None
    content_sha256: Optional[str] = None
    schema_version: str = "1.0"
    is_verified: bool = False
    _integrity_seal: Optional[str] = None

    @property
    def m1_open_bid(self) -> np.ndarray:
        if self._m1_open_bid is not None:
            return self._m1_open_bid
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine bid_open array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_open - (self.m1_spread / 2.0)

    @property
    def m1_high_bid(self) -> np.ndarray:
        if self._m1_high_bid is not None:
            return self._m1_high_bid
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine bid_high array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_high - (self.m1_spread / 2.0)

    @property
    def m1_low_bid(self) -> np.ndarray:
        if self._m1_low_bid is not None:
            return self._m1_low_bid
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine bid_low array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_low - (self.m1_spread / 2.0)

    @property
    def m1_close_bid(self) -> np.ndarray:
        if self._m1_close_bid is not None:
            return self._m1_close_bid
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine bid_close array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_bid

    @property
    def m1_open_ask(self) -> np.ndarray:
        if self._m1_open_ask is not None:
            return self._m1_open_ask
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine ask_open array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_open + (self.m1_spread / 2.0)

    @property
    def m1_high_ask(self) -> np.ndarray:
        if self._m1_high_ask is not None:
            return self._m1_high_ask
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine ask_high array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_high + (self.m1_spread / 2.0)

    @property
    def m1_low_ask(self) -> np.ndarray:
        if self._m1_low_ask is not None:
            return self._m1_low_ask
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine ask_low array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_low + (self.m1_spread / 2.0)

    @property
    def m1_close_ask(self) -> np.ndarray:
        if self._m1_close_ask is not None:
            return self._m1_close_ask
        if self.is_verified:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine ask_close array. "
                "Silent fallback to spread-derived or mid-price proxies is strictly prohibited."
            )
        return self.m1_ask

    @property
    def has_independent_bid_ask(self) -> bool:
        return (
            self._m1_open_bid is not None
            and self._m1_high_bid is not None
            and self._m1_low_bid is not None
            and self._m1_close_bid is not None
            and self._m1_open_ask is not None
            and self._m1_high_ask is not None
            and self._m1_low_ask is not None
            and self._m1_close_ask is not None
        )


def compute_cache_content_hash(cache: M1QuoteCache) -> str:
    """Computes a deterministic SHA-256 hash over contiguous array byte buffers of M1QuoteCache."""
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(cache.m1_ts_us).tobytes())
    h.update(np.ascontiguousarray(cache.m1_open).tobytes())
    h.update(np.ascontiguousarray(cache.m1_high).tobytes())
    h.update(np.ascontiguousarray(cache.m1_low).tobytes())
    h.update(np.ascontiguousarray(cache.m1_close).tobytes())
    h.update(np.ascontiguousarray(cache.m1_spread).tobytes())
    h.update(np.ascontiguousarray(cache.m1_bid).tobytes())
    h.update(np.ascontiguousarray(cache.m1_ask).tobytes())
    if cache._m1_open_bid is not None:
        h.update(np.ascontiguousarray(cache._m1_open_bid).tobytes())
        h.update(np.ascontiguousarray(cache._m1_high_bid).tobytes())
        h.update(np.ascontiguousarray(cache._m1_low_bid).tobytes())
        h.update(np.ascontiguousarray(cache._m1_close_bid).tobytes())
        h.update(np.ascontiguousarray(cache._m1_open_ask).tobytes())
        h.update(np.ascontiguousarray(cache._m1_high_ask).tobytes())
        h.update(np.ascontiguousarray(cache._m1_low_ask).tobytes())
        h.update(np.ascontiguousarray(cache._m1_close_ask).tobytes())
    return h.hexdigest()


def compute_integrity_seal(
    provenance: str,
    source_dataset_id: str,
    source_path: str,
    manifest_sha256: Optional[str],
    dataset_sha256: Optional[str],
    content_sha256: str,
) -> str:
    """Computes an HMAC-SHA256 signature binding quote provenance metadata to content bytes."""
    payload = f"{provenance}:{source_dataset_id}:{source_path}:{manifest_sha256 or ''}:{dataset_sha256 or ''}:{content_sha256}"
    return hmac.new(_SEAL_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _authorize_and_seal_quote_cache(
    cache: M1QuoteCache,
    token: DatasetVerificationToken,
    source_table: Optional[pa.Table] = None,
    permitted_roots: Optional[Tuple[Path, ...]] = None,
    schema_version: str = "1.0",
    expected_symbol: Optional[str] = "XAUUSD",
    expected_timeframe: Optional[str] = "M1",
) -> M1QuoteCache:
    """
    Internal trusted authorization and sealing operation.
    Requires unforgeable evidence of successful source validation (DatasetVerificationToken)
    from ResearchDatasetAdapter, verifies the source dataset on disk, parses the verified
    Parquet table directly from verified bytes, and strictly validates all cache arrays
    against the verified source dataset table. Caller-supplied tables are strictly asserted
    to match the disk-verified table and cannot override trusted source data.
    """
    if not isinstance(token, DatasetVerificationToken):
        raise QuoteCacheProvenanceError(
            f"Invalid verification token type '{type(token)}'. Expected DatasetVerificationToken."
        )

    if not token.is_valid():
        raise QuoteCacheProvenanceError(
            "CRITICAL: Dataset verification token signature is invalid or forged. "
            "Caller-supplied verification metadata cannot bypass trusted verification."
        )

    if token.provenance not in APPROVED_PROVENANCE_VALUES:
        raise QuoteCacheProvenanceError(
            f"Cannot seal quote cache with unapproved provenance '{token.provenance}'. "
            f"Must be one of {APPROVED_PROVENANCE_VALUES}."
        )

    if source_table is not None and not isinstance(source_table, pa.Table):
        raise QuoteCacheProvenanceError(
            f"Invalid source_table type '{type(source_table)}'. Expected pyarrow.Table or None."
        )

    # 1. Resolve source path and verify boundaries
    try:
        resolved_source = Path(token.dataset_dir).resolve(strict=True)
    except Exception as e:
        raise QuoteCacheSecurityError(f"Failed to resolve dataset directory '{token.dataset_dir}': {e}")

    for sub in FORBIDDEN_PATH_SUBSTRINGS:
        if sub in str(resolved_source):
            raise QuoteCacheSecurityError(
                f"SECURITY VIOLATION: Dataset directory '{resolved_source}' references forbidden path '{sub}'."
            )

    effective_permitted_roots = permitted_roots or DEFAULT_PERMITTED_SOURCE_ROOTS
    is_permitted = any(
        (root == resolved_source or root in resolved_source.parents)
        for root in effective_permitted_roots
    )
    if not is_permitted:
        raise QuoteCacheSecurityError(
            f"SECURITY VIOLATION: Dataset directory '{resolved_source}' is not within any approved source root: "
            f"{[str(r) for r in effective_permitted_roots]}."
        )

    # 2. Verify dataset files on disk match token hashes & TOCTOU mitigation
    manifest_file = resolved_source / "manifest.json"
    manifest_sidecar = resolved_source / "manifest.sha256"
    parquet_file = resolved_source / "dataset.parquet"

    if not manifest_file.exists() or not manifest_sidecar.exists() or not parquet_file.exists():
        raise QuoteCacheProvenanceError(
            f"Missing required dataset artifact files in '{resolved_source}'."
        )

    manifest_bytes = manifest_file.read_bytes()
    actual_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    if actual_manifest_sha != token.manifest_sha256:
        raise QuoteCacheProvenanceError(
            f"Manifest hash mismatch on disk: {actual_manifest_sha} != {token.manifest_sha256}"
        )

    sidecar_content = manifest_sidecar.read_text(encoding="utf-8").strip().split()[0]
    if actual_manifest_sha != sidecar_content:
        raise QuoteCacheProvenanceError(
            f"Manifest sidecar mismatch: {actual_manifest_sha} != {sidecar_content}"
        )

    parquet_bytes = parquet_file.read_bytes()
    actual_dataset_sha = hashlib.sha256(parquet_bytes).hexdigest()
    if actual_dataset_sha != token.dataset_sha256:
        raise QuoteCacheProvenanceError(
            f"Dataset parquet hash mismatch on disk: {actual_dataset_sha} != {token.dataset_sha256}"
        )

    try:
        manifest_data = json.loads(manifest_bytes.decode("utf-8"))
    except Exception as e:
        raise QuoteCacheProvenanceError(f"Failed to parse dataset manifest.json: {e}")

    manifest_ds_id = str(manifest_data.get("dataset_id", resolved_source.name))
    if manifest_ds_id != token.dataset_id:
        raise QuoteCacheProvenanceError(
            f"Manifest dataset_id '{manifest_ds_id}' does not match token dataset_id '{token.dataset_id}'."
        )

    if expected_symbol is not None:
        manifest_symbol = manifest_data.get("symbol")
        if manifest_symbol != expected_symbol:
            raise QuoteCacheProvenanceError(
                f"Manifest symbol '{manifest_symbol}' does not match expected '{expected_symbol}'."
            )

    if expected_timeframe is not None:
        manifest_timeframe = manifest_data.get("timeframe")
        if manifest_timeframe != expected_timeframe:
            raise QuoteCacheProvenanceError(
                f"Manifest timeframe '{manifest_timeframe}' does not match expected '{expected_timeframe}'."
            )

    # In-memory Parquet table reconstruction from verified bytes
    try:
        verified_table = pq.read_table(pa.BufferReader(parquet_bytes))
    except Exception as e:
        raise QuoteCacheProvenanceError(f"Failed to parse parquet table from verified bytes: {e}")

    # Required columns in verified source Arrow table
    required_source_cols = (
        "interval_start",
        "open", "high", "low", "close",
        "bid_open", "bid_high", "bid_low", "bid_close",
        "ask_open", "ask_high", "ask_low", "ask_close",
    )

    # If caller supplied a source_table, verify it against required cols and assert strict equality
    if source_table is not None:
        for col in required_source_cols:
            if col not in source_table.column_names:
                raise QuoteCacheProvenanceError(
                    f"CRITICAL: Missing required execution column '{col}' from verified source dataset table. "
                    "Quote caches require genuine directional Bid/Ask and Mid quote series."
                )
        if not source_table.equals(verified_table, check_metadata=False):
            raise QuoteCacheProvenanceError(
                "SECURITY VIOLATION: Caller-supplied source_table does not match the cryptographically "
                "verified dataset table. Fabricated in-memory tables cannot be authorized with a valid token."
            )

    for col in required_source_cols:
        if col not in verified_table.column_names:
            raise QuoteCacheProvenanceError(
                f"CRITICAL: Missing required execution column '{col}' from verified source dataset table. "
                "Quote caches require genuine directional Bid/Ask and Mid quote series."
            )

    # 3. Comprehensive Verification of All Execution-Relevant Source and Cache Arrays
    if cache.total_bars == 0 or len(verified_table) == 0:
        raise QuoteCacheProvenanceError(
            "CRITICAL: Cannot authorize empty quote cache or source dataset table (0 bars)."
        )

    if cache.total_bars != len(verified_table):
        raise QuoteCacheProvenanceError(
            f"Cache total_bars ({cache.total_bars}) does not match verified dataset row count ({len(verified_table)})."
        )

    # Verify provenance in table columns if present
    if "provenance" in verified_table.column_names:
        table_provs = verified_table["provenance"].to_pylist()
        if any(p != token.provenance for p in table_provs):
            raise QuoteCacheProvenanceError(
                f"Verified table provenance values do not match token provenance '{token.provenance}'."
            )

    if expected_symbol is not None and "symbol" in verified_table.column_names:
        table_syms = verified_table["symbol"].to_pylist()
        if any(s != expected_symbol for s in table_syms):
            raise QuoteCacheProvenanceError(
                f"Verified table symbol does not match expected '{expected_symbol}'."
            )

    if expected_timeframe is not None and "timeframe" in verified_table.column_names:
        table_tfs = verified_table["timeframe"].to_pylist()
        if any(tf != expected_timeframe for tf in table_tfs):
            raise QuoteCacheProvenanceError(
                f"Verified table timeframe does not match expected '{expected_timeframe}'."
            )

    # Required non-None arrays in cache
    required_cache_arrays = [
        ("m1_ts_us", cache.m1_ts_us, np.dtype("datetime64[us]")),
        ("m1_open", cache.m1_open, np.dtype("float64")),
        ("m1_high", cache.m1_high, np.dtype("float64")),
        ("m1_low", cache.m1_low, np.dtype("float64")),
        ("m1_close", cache.m1_close, np.dtype("float64")),
        ("m1_spread", cache.m1_spread, np.dtype("float64")),
        ("m1_bid", cache.m1_bid, np.dtype("float64")),
        ("m1_ask", cache.m1_ask, np.dtype("float64")),
        ("_m1_open_bid", cache._m1_open_bid, np.dtype("float64")),
        ("_m1_high_bid", cache._m1_high_bid, np.dtype("float64")),
        ("_m1_low_bid", cache._m1_low_bid, np.dtype("float64")),
        ("_m1_close_bid", cache._m1_close_bid, np.dtype("float64")),
        ("_m1_open_ask", cache._m1_open_ask, np.dtype("float64")),
        ("_m1_high_ask", cache._m1_high_ask, np.dtype("float64")),
        ("_m1_low_ask", cache._m1_low_ask, np.dtype("float64")),
        ("_m1_close_ask", cache._m1_close_ask, np.dtype("float64")),
    ]
    for arr_name, arr_val, expected_dtype in required_cache_arrays:
        if arr_val is None or not isinstance(arr_val, np.ndarray):
            raise QuoteCacheProvenanceError(
                f"CRITICAL: Quote cache is missing required array '{arr_name}'. "
                "All directional Bid/Ask, Mid, and auxiliary quote arrays must be populated."
            )
        if len(arr_val) != cache.total_bars:
            raise QuoteCacheProvenanceError(
                f"CRITICAL: Array '{arr_name}' length ({len(arr_val)}) does not match total_bars ({cache.total_bars})."
            )
        if arr_val.dtype != expected_dtype:
            raise QuoteCacheProvenanceError(
                f"CRITICAL: Array '{arr_name}' dtype '{arr_val.dtype}' does not match expected '{expected_dtype}'."
            )
        if not np.all(np.isfinite(arr_val)):
            raise QuoteCacheProvenanceError(
                f"CRITICAL: Array '{arr_name}' contains non-finite values (NaN or Inf)."
            )

    # 3.1 Verify Timestamps
    table_ts = verified_table["interval_start"].to_pandas().dt.tz_convert(None).to_numpy(dtype="datetime64[us]")
    if not np.array_equal(cache.m1_ts_us, table_ts):
        raise QuoteCacheProvenanceError("Cache timestamps do not match verified dataset interval_start.")
    if len(cache.m1_ts_us) > 1 and not np.all(cache.m1_ts_us[1:] > cache.m1_ts_us[:-1]):
        raise QuoteCacheProvenanceError("Cache timestamps are not strictly monotonically increasing.")

    # 3.2 Verify Direct and Derived Price Arrays Against Verified Source (tight tolerance atol=1e-8)
    TOLERANCE_ATOL = 1e-8

    def _verify_match(cache_arr: np.ndarray, source_col: str, expected_arr: np.ndarray, desc: str) -> None:
        if not np.allclose(cache_arr, expected_arr, rtol=0, atol=TOLERANCE_ATOL):
            diff_mask = ~np.isclose(cache_arr, expected_arr, rtol=0, atol=TOLERANCE_ATOL)
            idx = int(np.where(diff_mask)[0][0])
            raise QuoteCacheProvenanceError(
                f"CRITICAL: Cache {desc} does not match verified source column '{source_col}' at index {idx}: "
                f"cache={cache_arr[idx]} != source={expected_arr[idx]}."
            )

    # Mid OHLC
    table_open = verified_table["open"].to_numpy(zero_copy_only=False)
    table_high = verified_table["high"].to_numpy(zero_copy_only=False)
    table_low = verified_table["low"].to_numpy(zero_copy_only=False)
    table_close = verified_table["close"].to_numpy(zero_copy_only=False)
    _verify_match(cache.m1_open, "open", table_open, "open prices")
    _verify_match(cache.m1_high, "high", table_high, "high prices")
    _verify_match(cache.m1_low, "low", table_low, "low prices")
    _verify_match(cache.m1_close, "close", table_close, "close prices")

    # Bid OHLC
    table_bid_open = verified_table["bid_open"].to_numpy(zero_copy_only=False)
    table_bid_high = verified_table["bid_high"].to_numpy(zero_copy_only=False)
    table_bid_low = verified_table["bid_low"].to_numpy(zero_copy_only=False)
    table_bid_close = verified_table["bid_close"].to_numpy(zero_copy_only=False)
    _verify_match(cache._m1_open_bid, "bid_open", table_bid_open, "bid_open prices")
    _verify_match(cache._m1_high_bid, "bid_high", table_bid_high, "bid_high prices")
    _verify_match(cache._m1_low_bid, "bid_low", table_bid_low, "bid_low prices")
    _verify_match(cache._m1_close_bid, "bid_close", table_bid_close, "bid_close prices")

    # Ask OHLC
    table_ask_open = verified_table["ask_open"].to_numpy(zero_copy_only=False)
    table_ask_high = verified_table["ask_high"].to_numpy(zero_copy_only=False)
    table_ask_low = verified_table["ask_low"].to_numpy(zero_copy_only=False)
    table_ask_close = verified_table["ask_close"].to_numpy(zero_copy_only=False)
    _verify_match(cache._m1_open_ask, "ask_open", table_ask_open, "ask_open prices")
    _verify_match(cache._m1_high_ask, "ask_high", table_ask_high, "ask_high prices")
    _verify_match(cache._m1_low_ask, "ask_low", table_ask_low, "ask_low prices")
    _verify_match(cache._m1_close_ask, "ask_close", table_ask_close, "ask_close prices")
    # Auxiliary & Derived Arrays
    _verify_match(cache.m1_bid, "bid_close", table_bid_close, "m1_bid (bar close bid)")
    _verify_match(cache.m1_ask, "ask_close", table_ask_close, "m1_ask (bar close ask)")

    expected_spread = np.ascontiguousarray(table_ask_close - table_bid_close, dtype=np.float64)
    _verify_match(cache.m1_spread, "ask_close - bid_close", expected_spread, "m1_spread")

    # 3.3 Numeric Validity & Geometric Invariants
    for name, arr in [
        ("open", cache.m1_open), ("high", cache.m1_high), ("low", cache.m1_low), ("close", cache.m1_close),
        ("bid_open", cache._m1_open_bid), ("bid_high", cache._m1_high_bid), ("bid_low", cache._m1_low_bid), ("bid_close", cache._m1_close_bid),
        ("ask_open", cache._m1_open_ask), ("ask_high", cache._m1_high_ask), ("ask_low", cache._m1_low_ask), ("ask_close", cache._m1_close_ask),
    ]:
        if np.any(arr <= 0.0):
            raise QuoteCacheProvenanceError(f"CRITICAL: Non-positive prices detected in '{name}' array.")

    if np.any(cache.m1_spread < 0.0):
        raise QuoteCacheProvenanceError("CRITICAL: Negative spread detected in cache.")

    if np.any(cache._m1_open_bid > cache._m1_open_ask):
        raise QuoteCacheProvenanceError("CRITICAL: Crossed quote detected: bid_open > ask_open.")
    if np.any(cache._m1_high_bid > cache._m1_high_ask):
        raise QuoteCacheProvenanceError("CRITICAL: Crossed quote detected: bid_high > ask_high.")
    if np.any(cache._m1_low_bid > cache._m1_low_ask):
        raise QuoteCacheProvenanceError("CRITICAL: Crossed quote detected: bid_low > ask_low.")
    if np.any(cache._m1_close_bid > cache._m1_close_ask):
        raise QuoteCacheProvenanceError("CRITICAL: Crossed quote detected: bid_close > ask_close.")

    if np.any(cache.m1_low > cache.m1_open) or np.any(cache.m1_low > cache.m1_close) or np.any(cache.m1_high < cache.m1_open) or np.any(cache.m1_high < cache.m1_close):
        raise QuoteCacheProvenanceError("CRITICAL: Mid OHLC price geometry violated (low <= open/close <= high).")
    if np.any(cache._m1_low_bid > cache._m1_open_bid) or np.any(cache._m1_low_bid > cache._m1_close_bid) or np.any(cache._m1_high_bid < cache._m1_open_bid) or np.any(cache._m1_high_bid < cache._m1_close_bid):
        raise QuoteCacheProvenanceError("CRITICAL: Bid OHLC price geometry violated.")
    if np.any(cache._m1_low_ask > cache._m1_open_ask) or np.any(cache._m1_low_ask > cache._m1_close_ask) or np.any(cache._m1_high_ask < cache._m1_open_ask) or np.any(cache._m1_high_ask < cache._m1_close_ask):
        raise QuoteCacheProvenanceError("CRITICAL: Ask OHLC price geometry violated.")

    # 4. Freeze numpy arrays into read-only mode to prevent accidental in-place mutation
    for arr in [
        cache.m1_ts_us, cache.m1_open, cache.m1_high, cache.m1_low,
        cache.m1_close, cache.m1_spread, cache.m1_bid, cache.m1_ask,
        cache._m1_open_bid, cache._m1_high_bid, cache._m1_low_bid, cache._m1_close_bid,
        cache._m1_open_ask, cache._m1_high_ask, cache._m1_low_ask, cache._m1_close_ask,
    ]:
        if isinstance(arr, np.ndarray):
            arr.flags.writeable = False

    # 5. Compute content digest and HMAC integrity seal
    content_hash = compute_cache_content_hash(cache)
    seal = compute_integrity_seal(
        provenance=token.provenance,
        source_dataset_id=token.dataset_id,
        source_path=str(resolved_source),
        manifest_sha256=token.manifest_sha256,
        dataset_sha256=token.dataset_sha256,
        content_sha256=content_hash,
    )

    cache.provenance = token.provenance
    cache.source_dataset_id = token.dataset_id
    cache.source_path = str(resolved_source)
    cache.manifest_sha256 = token.manifest_sha256
    cache.dataset_sha256 = token.dataset_sha256
    cache.content_sha256 = content_hash
    cache.schema_version = schema_version
    cache.is_verified = True
    cache._integrity_seal = seal

    return cache


def validate_quote_cache_integrity(cache: M1QuoteCache) -> None:
    """
    Validates the provenance, source integrity, and immutability of an M1QuoteCache.
    Fails closed on:
    - Missing or None cache.
    - Unverified caches.
    - Missing or unapproved provenance.
    - Synthetic, mock, or DISPLAY_ONLY provenance.
    - Missing or invalid source path / dataset ID.
    - Source path outside permitted allowlist.
    - Missing verified independent Bid/Ask quote series.
    - Tampered or altered array contents (content hash mismatch).
    - Forged verification metadata or invalid integrity seal.
    """
    if cache is None:
        raise ValueError("CRITICAL: Quote cache cannot be None.")

    if not isinstance(cache, M1QuoteCache):
        raise TypeError(f"Expected M1QuoteCache, got {type(cache)}")

    if cache.total_bars == 0 or len(cache.m1_ts_us) == 0:
        raise ValueError("CRITICAL: Quote cache cannot be empty (0 quote bars).")

    if not cache.is_verified:
        raise QuoteCacheProvenanceError(
            "CRITICAL: M1QuoteCache is unverified. Direct construction or unverified quote caches "
            "are strictly rejected by InstitutionalBacktester. Use verified research datasets."
        )

    if not cache.has_independent_bid_ask:
        raise QuoteCacheProvenanceError(
            "CRITICAL: Quote cache is missing verified independent Bid/Ask OHLC arrays. "
            "Production quote replay strictly requires genuine directional Bid/Ask quote data. "
            "Fallback to synthetic mid-price or spread-derived approximations is strictly prohibited."
        )

    if not cache.provenance or cache.provenance not in APPROVED_PROVENANCE_VALUES:
        raise QuoteCacheProvenanceError(
            f"CRITICAL: Quote cache has unapproved provenance '{cache.provenance}'. "
            f"Production execution strictly requires approved provenance in {APPROVED_PROVENANCE_VALUES}."
        )

    if not cache.source_dataset_id:
        raise QuoteCacheProvenanceError("CRITICAL: Quote cache lacks required source_dataset_id.")

    if not cache.source_path:
        raise QuoteCacheProvenanceError("CRITICAL: Quote cache lacks required source_path.")

    try:
        resolved_source = Path(cache.source_path).resolve(strict=False)
    except Exception as e:
        raise QuoteCacheSecurityError(f"Failed to resolve quote cache source_path '{cache.source_path}': {e}")

    # Check forbidden paths
    for sub in FORBIDDEN_PATH_SUBSTRINGS:
        if sub in str(resolved_source):
            raise QuoteCacheSecurityError(
                f"SECURITY VIOLATION: Quote cache source_path '{resolved_source}' references forbidden path '{sub}'."
            )

    is_permitted = any(
        (root == resolved_source or root in resolved_source.parents)
        for root in DEFAULT_PERMITTED_SOURCE_ROOTS
    )
    if not is_permitted:
        raise QuoteCacheSecurityError(
            f"SECURITY VIOLATION: Quote cache source_path '{resolved_source}' is not within any approved source root: "
            f"{[str(r) for r in DEFAULT_PERMITTED_SOURCE_ROOTS]}."
        )

    # Validate that integrity seal and content hash are present
    if not cache.content_sha256 or not cache._integrity_seal:
        raise QuoteCacheProvenanceError(
            "CRITICAL: Quote cache integrity seal is invalid or missing. "
            "Caller-supplied verification metadata cannot bypass trusted verification."
        )

    # Validate array content integrity (detect in-place array mutation)
    current_content_hash = compute_cache_content_hash(cache)
    if cache.content_sha256 != current_content_hash:
        raise QuoteCacheProvenanceError(
            f"CRITICAL: Quote cache array contents were altered after verification. "
            f"Expected content SHA-256 '{cache.content_sha256}', but computed '{current_content_hash}'."
        )

    # Validate cryptographic integrity seal (detect forged is_verified / provenance)
    expected_seal = compute_integrity_seal(
        provenance=cache.provenance,
        source_dataset_id=cache.source_dataset_id,
        source_path=cache.source_path,
        manifest_sha256=cache.manifest_sha256,
        dataset_sha256=cache.dataset_sha256,
        content_sha256=cache.content_sha256,
    )
    if not cache._integrity_seal or not hmac.compare_digest(cache._integrity_seal, expected_seal):
        raise QuoteCacheProvenanceError(
            "CRITICAL: Quote cache integrity seal is invalid or missing. "
            "Caller-supplied verification metadata cannot bypass trusted verification."
        )


@dataclass
class BacktestConfig:
    """Configuration parameters for institutional backtest simulation."""
    model_id: str = "lightgbm_multiclass"
    probability_source: str = "calibrated"          # "raw" or "calibrated"
    cost_scenario: str = "conservative_spot_gold"  # "zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"
    confidence_threshold: float = 0.45              # Minimum probability to trigger a trade
    ev_threshold_usd: float = 0.50                  # Minimum Net Expected Value in USD/oz
    max_spread_to_atr: float = 0.15                 # Maximum allowed spread/ATR ratio (filter abnormal spreads)
    exclude_session_breaks: bool = True             # Invalidate entries during daily maintenance break (17:00-18:00 NY local)
    quantity_ounces: float = 1.0                    # Simulated trade size in troy ounces
    initial_capital_usd: float = 100_000.0          # Starting portfolio notional value
    execution_mode: str = "sequential"              # "sequential" (locks position until exit) or "all_signals"
    simulation_mode: str = "counterfactual_m1_quote_replay"  # Strictly "counterfactual_m1_quote_replay"
    m1_parquet_path: Optional[str] = None           # Explicit source path required; legacy defaults prohibited
    tp_multiplier: float = 2.2                      # 2.2 * ATR_14
    sl_multiplier: float = 1.2                      # 1.2 * ATR_14
    vertical_horizon_minutes: int = 80              # 80 M1 bars = 16 M5 bars
    latency_ms: int = 100                           # Causal decision processing latency in ms (t_avail = t_decision + latency_ms; fills at first eligible M1 bar at or after t_avail)
    low_sample_threshold: int = 30                  # Warning threshold for small sample statistical diagnostics (Phase 12.7 F-03)

    def __post_init__(self):
        if self.simulation_mode == "synthetic_fallback":
            raise ValueError(
                "CRITICAL: simulation_mode='synthetic_fallback' has been permanently deprecated and rejected. "
                "InstitutionalBacktester strictly requires genuine quote replay via M1QuoteCache."
            )
        if self.simulation_mode != "counterfactual_m1_quote_replay":
            raise ValueError(
                f"CRITICAL: Unsupported simulation_mode '{self.simulation_mode}'. "
                "Only 'counterfactual_m1_quote_replay' is supported."
            )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TradeRecord:
    """Detailed record of an executed trade in the backtest."""
    trade_id: int
    fold_id: str
    row_id: int
    decision_timestamp: str
    entry_timestamp: str
    exit_timestamp: str
    side: str                                      # "BUY" or "SELL"
    entry_price: float                             # Executable Ask for BUY, Bid for SELL
    exit_price: float                              # Executable Bid for BUY, Ask for SELL
    exit_reason: str                               # "TAKE_PROFIT", "STOP_LOSS", "VERTICAL_EXPIRY", "SESSION_GAP_EXPIRY", "END_OF_DEVELOPMENT_PERIOD"
    is_collision: bool                             # True if both TP and SL touched on the same M1 bar (conservative SL)
    holding_duration_minutes: int
    holding_duration_bars: int                     # Holding duration in M5 bars
    gross_pnl_usd: float
    commission_usd: float
    slippage_usd: float
    total_friction_usd: float
    net_pnl_usd: float
    predicted_prob: float
    expected_value_usd: float
    atr_usd: float
    spread_usd: float
    is_win: bool
    probability_source: str = "calibrated"
    simulation_mode: str = "counterfactual_m1_quote_replay"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestResult:
    """Consolidated backtest outcome for a validation fold or multi-fold run."""
    run_id: str
    model_id: str
    fold_id: str
    config: Dict[str, Any]
    total_observations: int
    total_trades: int
    metrics: Dict[str, Any]
    trades: List[Dict[str, Any]]
    equity_curve: List[float]
    skipped_signals_by_reason: Dict[str, int] = field(default_factory=dict)
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def load_development_m1_quotes(m1_parquet_path: Path) -> M1QuoteCache:
    """
    Loads historical M1 bid/ask quote data strictly from verified research datasets.

    Guarantees:
    1. Rejects any path pointing to the sealed holdout directory or development dataset.
    2. Rejects unpartitioned legacy canonical directory (data/parquet/XAUUSD).
    3. Rejects paths outside the approved DEFAULT_PERMITTED_SOURCE_ROOTS.
    4. Validates cryptographic manifest.json and manifest.sha256 sidecar.
    5. Enforces positive provenance (LIVE_SOURCE) and quality classification (COMPLETE).
    6. Returns a sealed, verified M1QuoteCache.
    """
    if m1_parquet_path is None:
        raise ValueError("m1_parquet_path cannot be None. Explicit source configuration is required.")

    path_raw = Path(m1_parquet_path)
    path_resolved = path_raw.resolve()

    # 1. Prohibit contaminated combined canonical dataset
    prohibited_canonical = Path("data/parquet/XAUUSD/XAUUSD_M1.parquet").resolve()
    if path_resolved == prohibited_canonical:
        raise HoldoutAccessViolationError(
            f"SECURITY VIOLATION: Refusing to load contaminated combined canonical dataset: {path_resolved}. "
            "Development simulation must strictly load verified research datasets."
        )

    # 2. Prohibit sealed holdout directory
    holdout_root = Path("data/holdout").resolve()
    if holdout_root in path_resolved.parents or path_resolved == holdout_root or "holdout" in path_resolved.parts:
        raise HoldoutAccessViolationError(
            f"SECURITY VIOLATION: Cannot load M1 quotes from sealed holdout directory: {path_resolved}"
        )

    # 3. Prohibit protected development dataset artifact
    if "development_dataset.parquet" in path_resolved.parts or path_resolved.name == "development_dataset.parquet":
        raise QuoteCacheSecurityError(
            f"SECURITY VIOLATION: Path '{path_resolved}' references protected development dataset artifact. "
            "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
        )

    # 4. Prohibit unpartitioned legacy canonical directory
    prohibited_legacy = Path("data/parquet/XAUUSD").resolve()
    if path_resolved == prohibited_legacy or prohibited_legacy in path_resolved.parents:
        raise QuoteCacheSecurityError(
            f"SECURITY VIOLATION: Access to unpartitioned legacy canonical directory '{path_resolved}' is strictly prohibited. "
            "Legacy unpartitioned parquet files lack manifest.json cryptographic checksums and verified positive provenance (LIVE_SOURCE). "
            "Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
        )

    # 5. Check permitted source roots allowlist
    matched_root = None
    for root in DEFAULT_PERMITTED_SOURCE_ROOTS:
        if root == path_resolved or root in path_resolved.parents:
            matched_root = root
            break

    if matched_root is None:
        raise QuoteCacheSecurityError(
            f"SECURITY VIOLATION: Source path '{path_resolved}' is not within any approved source root: "
            f"{[str(r) for r in DEFAULT_PERMITTED_SOURCE_ROOTS]}."
        )

    if not path_resolved.exists():
        raise FileNotFoundError(f"M1 market quote dataset not found at {path_resolved}")

    # 6. Delegate to ResearchDatasetAdapter for verified loading and cache sealing
    from backend.app.market_data.research.adapter import ResearchDatasetAdapter
    adapter = ResearchDatasetAdapter(dataset_root=matched_root)

    dataset_dir = path_resolved if path_resolved.is_dir() else path_resolved.parent
    cache = adapter.to_m1_quote_cache(dataset_dir)
    logger.info(f"Loaded verified development M1 quotes: {cache.total_bars:,} bars ({cache.min_timestamp} to {cache.max_timestamp}).")
    return cache


def load_walk_forward_predictions(
    predictions_dir: Path,
    model_id: str,
    fold_id: str,
    probability_source: str = "calibrated",
) -> pd.DataFrame:
    """
    Deterministically loads walk-forward predictions for a single validation fold.

    Enforces:
    1. Separate raw and calibrated loading paths.
    2. In calibrated mode, strictly loads from `calibrated/{model_id}/oof_predictions_calibrated_pooled.parquet`.
    3. Joins on `row_id`, `fold_id`, `decision_timestamp` exactly once.
    4. Rejects duplicate keys, missing rows, and unmatched records.
    5. Validates finite probabilities in [0, 1] summing approximately to 1.0.
    6. Verifies Fold 1 is properly flagged as uncalibrated (`is_calibrated == False`).
    7. Hard failure (no silent copy fallback) when calibrated files or columns are missing.
    """
    raw_path = predictions_dir / model_id / f"{fold_id}_predictions.parquet"
    if not raw_path.exists():
        raise FileNotFoundError(f"Raw predictions file for {fold_id} not found at {raw_path}")

    raw_df = pd.read_parquet(raw_path)
    N_raw = len(raw_df)
    if N_raw == 0:
        raise ValueError(f"Empty raw predictions for fold {fold_id}")

    # Validate raw prediction schema
    required_raw_cols = ["row_id", "decision_timestamp", "fold_id", "prob_sell", "prob_wait", "prob_buy"]
    for col in required_raw_cols:
        if col not in raw_df.columns:
            raise KeyError(f"Required column '{col}' missing from raw predictions in {raw_path}")

    if raw_df["row_id"].duplicated().any():
        raise ValueError(f"Duplicate row_id detected in raw predictions for {fold_id}")

    if probability_source == "raw":
        res_df = raw_df.copy()
        res_df["active_prob_sell"] = res_df["prob_sell"].astype(np.float64)
        res_df["active_prob_wait"] = res_df["prob_wait"].astype(np.float64)
        res_df["active_prob_buy"] = res_df["prob_buy"].astype(np.float64)
        res_df["is_calibrated_active"] = False
        res_df["probability_source"] = "raw"
        return res_df

    elif probability_source == "calibrated":
        cal_pooled_path = predictions_dir / "calibrated" / model_id / "oof_predictions_calibrated_pooled.parquet"
        if not cal_pooled_path.exists():
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Calibrated pooled artifact not found at {cal_pooled_path}. "
                "Silent fallback to raw probabilities is strictly prohibited."
            )

        cal_pooled_df = pd.read_parquet(cal_pooled_path)
        required_cal_cols = ["row_id", "fold_id", "decision_timestamp", "cal_prob_sell", "cal_prob_wait", "cal_prob_buy", "is_calibrated"]
        for col in required_cal_cols:
            if col not in cal_pooled_df.columns:
                raise CalibratedPredictionsError(
                    f"HARD FAILURE: Required calibrated column '{col}' missing from {cal_pooled_path}."
                )

        cal_fold_df = cal_pooled_df[cal_pooled_df["fold_id"] == fold_id].copy()
        N_cal = len(cal_fold_df)
        if N_cal == 0:
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Zero calibrated prediction rows found for fold '{fold_id}' in {cal_pooled_path}."
            )

        if cal_fold_df["row_id"].duplicated().any():
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Duplicate row_id detected in calibrated predictions for {fold_id}."
            )

        if N_raw != N_cal:
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Row count mismatch for {fold_id}: raw={N_raw:,} vs calibrated={N_cal:,}."
            )

        # Merge raw with calibrated columns
        merged_df = pd.merge(
            raw_df,
            cal_fold_df[["row_id", "cal_prob_sell", "cal_prob_wait", "cal_prob_buy", "is_calibrated"]],
            on="row_id",
            how="inner",
        )

        if len(merged_df) != N_raw:
            raise CalibratedPredictionsError(
                f"HARD FAILURE: Join failed for {fold_id}: expected {N_raw} rows, got {len(merged_df)}."
            )

        # Validate finite probabilities and approximate unit sum
        for col in ("cal_prob_sell", "cal_prob_wait", "cal_prob_buy"):
            vals = merged_df[col].to_numpy(dtype=np.float64)
            if np.isnan(vals).any() or np.isinf(vals).any():
                raise CalibratedPredictionsError(f"HARD FAILURE: NaN or Inf found in {col} for {fold_id}.")
            if (vals < -1e-6).any() or (vals > 1.0 + 1e-6).any():
                raise CalibratedPredictionsError(f"HARD FAILURE: Probability out of bounds [0, 1] in {col} for {fold_id}.")

        prob_sums = (
            merged_df["cal_prob_sell"].to_numpy()
            + merged_df["cal_prob_wait"].to_numpy()
            + merged_df["cal_prob_buy"].to_numpy()
        )
        if not np.allclose(prob_sums, 1.0, atol=1e-3):
            raise CalibratedPredictionsError(f"HARD FAILURE: Calibrated probabilities do not sum to 1.0 in {fold_id}.")

        # Verify Fold 1 uncalibrated invariant
        if fold_id == "fold_1_2024_Q1":
            if (merged_df["is_calibrated"] != False).any():
                raise CalibratedPredictionsError("Fold 1 must be flagged as uncalibrated (is_calibrated == False).")

        merged_df["active_prob_sell"] = merged_df["cal_prob_sell"].astype(np.float64)
        merged_df["active_prob_wait"] = merged_df["cal_prob_wait"].astype(np.float64)
        merged_df["active_prob_buy"] = merged_df["cal_prob_buy"].astype(np.float64)
        merged_df["is_calibrated_active"] = merged_df["is_calibrated"]
        merged_df["probability_source"] = "calibrated"
        return merged_df

    else:
        raise ValueError(f"Unsupported probability_source: {probability_source}. Must be 'raw' or 'calibrated'.")


def is_new_york_session_break(dt: pd.Timestamp) -> bool:
    """
    Checks if timestamp falls within CME / Interbank rollover maintenance break:
    17:00 to 18:00 America/New_York local time on weekdays (Monday-Thursday),
    and weekend market closure starting Friday 17:00 NY local time.

    Properly adjusts for US Daylight Saving Time (EDT = UTC-4 in summer, EST = UTC-5 in winter).
    """
    ts_ny = dt.tz_convert("America/New_York")
    t_ny = ts_ny.time()
    weekday = ts_ny.weekday()  # 0=Monday, 4=Friday, 5=Saturday, 6=Sunday

    # Mon-Thu 17:00-18:00 NY rollover
    if (dt_time(17, 0) <= t_ny < dt_time(18, 0)) and (weekday < 4):
        return True
    # Thursday rollover
    if (dt_time(17, 0) <= t_ny < dt_time(18, 0)) and (weekday == 3):
        return True
    # Friday 17:00+ NY weekend closure begins
    if (weekday == 4 and t_ny >= dt_time(17, 0)) or (weekday == 5) or (weekday == 6 and t_ny < dt_time(18, 0)):
        return True
    return False


class InstitutionalBacktester:
    """
    Institutional Walk-Forward Strategy Evaluator with Counterfactual Quote Replay.
    """

    def __init__(
        self,
        cost_model: Optional[ExecutionCostModel] = None,
        m1_cache: Optional[M1QuoteCache] = None,
        allow_unregistered_test_execution: bool = False,
    ):
        self.default_cost_model = cost_model or COST_SCENARIOS["conservative_spot_gold"]
        self.m1_cache = m1_cache
        self.allow_unregistered_test_execution = allow_unregistered_test_execution
        self.last_trade_exit_ts: Optional[pd.Timestamp] = None
        self.trade_counter: int = 0

    def resolve_cost_model(self, scenario_name: str) -> ExecutionCostModel:
        """Resolve cost scenario from predefined registry with alias support."""
        aliases = {
            "conservative_spot_gold_v1": "conservative_spot_gold",
            "stress_high_slippage": "stress_test_extreme",
            "stress_test": "stress_test_extreme",
        }
        canonical_name = aliases.get(scenario_name, scenario_name)
        if canonical_name in COST_SCENARIOS:
            return COST_SCENARIOS[canonical_name]
        logger.warning(f"Unknown cost scenario '{scenario_name}', defaulting to conservative_spot_gold")
        return self.default_cost_model

    def calculate_net_ev(
        self,
        p_directional: float,
        atr: float,
        friction_per_ounce: float,
        k_tp: float = 2.2,
        k_sl: float = 1.2,
    ) -> float:
        """
        Calculate Net Expected Value (EV_net) in USD/oz for a trade candidate.

        EV_net = P(win) * (TP_dist - friction) - P(loss) * (SL_dist + friction)
        Where P(loss) = 1.0 - P(win).
        """
        tp_dist = k_tp * atr
        sl_dist = k_sl * atr
        p_loss = max(0.0, 1.0 - p_directional)

        ev = (p_directional * (tp_dist - friction_per_ounce)) - (p_loss * (sl_dist + friction_per_ounce))
        return round(float(ev), 4)

    def simulate_counterfactual_trade(
        self,
        decision_ts: pd.Timestamp,
        side: str,
        atr: float,
        config: BacktestConfig,
        m1_cache: M1QuoteCache,
    ) -> Optional[Dict[str, Any]]:
        """
        Executes genuine direction-specific counterfactual trade replay against M1 bid/ask quotes.

        Causal Sequence:
        1. Entry at first eligible M1 bar after signal availability: t_entry = decision_ts + 1 minute.
        2. Entry price:
           - BUY:  Ask at M1 open proxy = open + (spread / 2.0)
           - SELL: Bid at M1 open proxy = open - (spread / 2.0)
        3. Barriers:
           - BUY:  TP = entry_price + (k_tp * atr), SL = entry_price - (k_sl * atr)
           - SELL: TP = entry_price - (k_tp * atr), SL = entry_price + (k_sl * atr)
        4. Step forward through up to `vertical_horizon_minutes` M1 bars:
           - Check session gap (> 15 min): exit at prior bar close quote.
           - Check development boundary: exit before holdout cutoff.
           - Check intrabar extremes:
             - BUY:  Bid_high = high - spread/2, Bid_low = low - spread/2
             - SELL: Ask_high = high + spread/2, Ask_low = low + spread/2
           - Collision resolution: Conservative Stop-Loss first!
        5. Vertical expiry at bar 80 close quote if no barrier touched.
        """
        if m1_cache.is_verified and not m1_cache.has_independent_bid_ask:
            raise QuoteCacheProvenanceError(
                "CRITICAL: Verified quote cache is missing genuine independent Bid/Ask quote series. "
                "Fallback to unverified execution proxies is strictly prohibited."
            )
        idx, t_avail, t_entry = resolve_first_eligible_m1_entry(
            decision_ts=decision_ts,
            m1_timestamps=m1_cache.m1_ts_us,
            latency_ms=config.latency_ms,
        )
        if idx is None:
            # Entry quote not available at first eligible boundary after signal availability (e.g. weekend/holiday gap)
            return None

        # Executable entry quote using independent Bid/Ask series
        if side == "BUY":
            entry_p = float(m1_cache.m1_open_ask[idx])
            tp_p = entry_p + (config.tp_multiplier * atr)
            sl_p = entry_p - (config.sl_multiplier * atr)
        else:
            entry_p = float(m1_cache.m1_open_bid[idx])
            tp_p = entry_p - (config.tp_multiplier * atr)
            sl_p = entry_p + (config.sl_multiplier * atr)

        max_steps = min(config.vertical_horizon_minutes, m1_cache.total_bars - idx)
        exit_p: Optional[float] = None
        exit_reason: str = "VERTICAL_EXPIRY"
        exit_ts_us: np.datetime64 = m1_cache.m1_ts_us[idx + max_steps - 1]
        holding_steps: int = max_steps
        is_collision: bool = False

        for step in range(max_steps):
            c_idx = idx + step

            # Intraday / weekend session gap check (> 15 mins gap)
            if step > 0:
                gap_sec = (m1_cache.m1_ts_us[c_idx] - m1_cache.m1_ts_us[c_idx - 1]).astype("timedelta64[s]").astype(int)
                if gap_sec > 900:
                    # Next-available-quote liquidation after market gap at c_idx open
                    exit_p = float(m1_cache.m1_open_bid[c_idx]) if side == "BUY" else float(m1_cache.m1_open_ask[c_idx])
                    exit_reason = "SESSION_GAP_EXPIRY"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

            # Friday pre-close liquidation (16:55 NY time before 17:00 NY maintenance/weekend closure)
            if is_friday_ny_pre_close(m1_cache.m1_ts_us[c_idx]):
                # Pre-defined session-close exit triggered at bar close before known weekend closure
                exit_p = float(m1_cache.m1_close_bid[c_idx]) if side == "BUY" else float(m1_cache.m1_close_ask[c_idx])
                exit_reason = "SESSION_GAP_EXPIRY"
                exit_ts_us = m1_cache.m1_ts_us[c_idx]
                holding_steps = step + 1
                break

            # Barrier monitoring on bar c_idx
            if side == "BUY":
                # Check adverse gap-through-stop on open
                if m1_cache.m1_open_bid[c_idx] <= sl_p:
                    exit_p = float(m1_cache.m1_open_bid[c_idx])
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

                h_bid = float(m1_cache.m1_high_bid[c_idx])
                l_bid = float(m1_cache.m1_low_bid[c_idx])
                hit_tp = (h_bid >= tp_p)
                hit_sl = (l_bid <= sl_p)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    is_collision = True
                    break
                elif hit_sl:
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break
                elif hit_tp:
                    exit_p = tp_p
                    exit_reason = "TAKE_PROFIT"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

            else:  # SELL
                # Check adverse gap-through-stop on open
                if m1_cache.m1_open_ask[c_idx] >= sl_p:
                    exit_p = float(m1_cache.m1_open_ask[c_idx])
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

                h_ask = float(m1_cache.m1_high_ask[c_idx])
                l_ask = float(m1_cache.m1_low_ask[c_idx])
                hit_tp = (l_ask <= tp_p)
                hit_sl = (h_ask >= sl_p)

                if hit_tp and hit_sl:
                    # Intrabar collision: Conservative Stop-Loss First
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    is_collision = True
                    break
                elif hit_sl:
                    exit_p = sl_p
                    exit_reason = "STOP_LOSS"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break
                elif hit_tp:
                    exit_p = tp_p
                    exit_reason = "TAKE_PROFIT"
                    exit_ts_us = m1_cache.m1_ts_us[c_idx]
                    holding_steps = step + 1
                    break

        # If loop completed without barrier touch, exit at vertical expiration close quote
        if exit_p is None:
            last_idx = idx + max_steps - 1
            exit_p = float(m1_cache.m1_close_bid[last_idx]) if side == "BUY" else float(m1_cache.m1_close_ask[last_idx])
            exit_reason = "VERTICAL_EXPIRY"
            exit_ts_us = m1_cache.m1_ts_us[last_idx]
            holding_steps = max_steps

        exit_dt = pd.to_datetime(exit_ts_us, utc=True)
        dur_mins = int((exit_dt - t_entry).total_seconds() // 60)
        dur_bars = max(1, dur_mins // 5)

        return {
            "entry_timestamp": str(t_entry),
            "exit_timestamp": str(exit_dt),
            "entry_price": round(entry_p, 3),
            "exit_price": round(exit_p, 3),
            "exit_reason": exit_reason,
            "is_collision": is_collision,
            "duration_minutes": dur_mins,
            "duration_bars": dur_bars,
        }

    def run_backtest_fold(
        self,
        predictions_df: pd.DataFrame,
        market_df: pd.DataFrame,
        config: BacktestConfig,
        fold_id: str = "unknown_fold",
        initial_position_exit_ts: Optional[pd.Timestamp] = None,
        trade_counter_start: int = 0,
        return_state: bool = False,
        registry: Optional[Any] = None,
        allow_unregistered_test_execution: bool = False,
        _parent_walk_forward: bool = False,
    ) -> Any:
        """
        Execute backtest simulation on a single validation fold.
        Internal execution helper when called as part of a parent walk-forward backtest.
        Direct standalone execution requires either an active ExperimentRegistry or explicit allow_unregistered_test_execution=True.

        Preserves active position lock state across fold boundaries via `initial_position_exit_ts` or `self.last_trade_exit_ts`.
        """
        effective_allow_test = allow_unregistered_test_execution or getattr(self, "allow_unregistered_test_execution", False)

        if not _parent_walk_forward:
            if registry is None and not effective_allow_test:
                raise ExperimentRegistryError(
                    f"CRITICAL: Direct standalone fold execution for '{fold_id}' must be registered with an "
                    "active ExperimentRegistry, or explicitly flagged with allow_unregistered_test_execution=True "
                    "for isolated unit testing. Unregistered standalone production fold execution is prohibited."
                )

        exp_id: Optional[str] = None
        if not _parent_walk_forward and registry is not None:
            reg_config_payload = {
                "fold_id": fold_id,
                "model_id": config.model_id,
                "backtest_config": config.to_dict(),
                "standalone_fold": True,
            }
            exp_id, _, _, _ = registry.record_start(
                trial_family_id=f"standalone_fold_{fold_id}",
                model_id=config.model_id,
                config_payload=reg_config_payload,
            )

        try:
            res = self._run_backtest_fold_core(
                predictions_df=predictions_df,
                market_df=market_df,
                config=config,
                fold_id=fold_id,
                initial_position_exit_ts=initial_position_exit_ts,
                trade_counter_start=trade_counter_start,
                return_state=return_state,
            )
            if exp_id is not None and registry is not None:
                metrics_dict = res[0].metrics if return_state else res.metrics
                trades_list = res[0].trades if return_state else res.trades
                registry.record_completion(
                    experiment_id=exp_id,
                    results_payload={
                        "fold_id": fold_id,
                        "metrics": metrics_dict,
                        "total_trades": len(trades_list),
                    },
                )
            return res
        except (KeyboardInterrupt, SystemExit) as e:
            if exp_id is not None and registry is not None:
                try:
                    registry.record_interrupted(experiment_id=exp_id, reason=f"{type(e).__name__}: {e}")
                except Exception as reg_err:
                    logger.error(f"Failed to record interruption for {exp_id}: {reg_err}")
            raise
        except Exception as e:
            if exp_id is not None and registry is not None:
                try:
                    registry.record_failure(
                        experiment_id=exp_id,
                        error_message=str(e),
                        traceback_str=traceback.format_exc(),
                    )
                except Exception as reg_err:
                    logger.error(f"Failed to record failure for {exp_id}: {reg_err}")
            raise

    def _run_backtest_fold_core(
        self,
        predictions_df: pd.DataFrame,
        market_df: pd.DataFrame,
        config: BacktestConfig,
        fold_id: str = "unknown_fold",
        initial_position_exit_ts: Optional[pd.Timestamp] = None,
        trade_counter_start: int = 0,
        return_state: bool = False,
    ) -> Any:
        cost_model = self.resolve_cost_model(config.cost_scenario)
        N_obs = len(predictions_df)
        if N_obs == 0:
            raise ValueError(f"Cannot run backtest on empty predictions for {fold_id}.")

        if config.simulation_mode == "synthetic_fallback":
            raise ValueError(
                "CRITICAL: simulation_mode='synthetic_fallback' has been permanently deprecated and rejected. "
                "InstitutionalBacktester strictly requires genuine quote replay via M1QuoteCache."
            )
        if config.simulation_mode != "counterfactual_m1_quote_replay":
            raise ValueError(
                f"CRITICAL: Unsupported simulation_mode '{config.simulation_mode}'. "
                "Only 'counterfactual_m1_quote_replay' is supported."
            )

        if self.m1_cache is None or not isinstance(self.m1_cache, M1QuoteCache):
            raise ValueError(
                "CRITICAL: InstitutionalBacktester cannot execute backtest fold without a valid M1QuoteCache. "
                "Synthetic fallback execution using unverified prices has been eliminated. "
                "Provide an active M1QuoteCache to InstitutionalBacktester."
            )
        if self.m1_cache.total_bars == 0 or len(self.m1_cache.m1_ts_us) == 0:
            raise ValueError(
                "CRITICAL: InstitutionalBacktester received an empty M1QuoteCache with zero quote bars."
            )

        # Enforce positive provenance and cryptographic integrity validation (F-05)
        validate_quote_cache_integrity(self.m1_cache)

        # Identify probability columns
        if "active_prob_sell" in predictions_df.columns:
            p_sell_col, p_buy_col = "active_prob_sell", "active_prob_buy"
        elif config.probability_source == "calibrated" and "cal_prob_sell" in predictions_df.columns:
            p_sell_col, p_buy_col = "cal_prob_sell", "cal_prob_buy"
        else:
            p_sell_col, p_buy_col = "prob_sell", "prob_buy"

        # Align market data by row_id
        if "row_id" in predictions_df.columns and "row_id" in market_df.columns:
            market_aligned = market_df.set_index("row_id").reindex(predictions_df["row_id"].to_numpy())
        else:
            market_aligned = market_df.iloc[:N_obs].copy()

        p_sell_vec = predictions_df[p_sell_col].to_numpy(dtype=np.float64)
        p_buy_vec = predictions_df[p_buy_col].to_numpy(dtype=np.float64)
        decision_ts_vec = predictions_df["decision_timestamp"].to_numpy()

        atr_vec = market_aligned["atr_14"].to_numpy(dtype=np.float64)
        spread_vec = market_aligned["spread"].to_numpy(dtype=np.float64)

        friction_round_turn = cost_model.total_friction_per_ounce_usd
        comm_per_ounce = cost_model.commission_per_ounce_usd
        slip_per_ounce = cost_model.slippage_per_ounce_usd
        qty = config.quantity_ounces

        trades: List[TradeRecord] = []
        net_pnls: List[float] = []
        durations_bars: List[int] = []
        commissions: List[float] = []
        slippages: List[float] = []
        exit_reasons_list: List[str] = []

        skipped_signals: Dict[str, int] = {
            "POSITION_LOCKED": 0,
            "SPREAD_TO_ATR_HIGH": 0,
            "SESSION_BREAK": 0,
            "WEEKEND_CLOSED": 0,
            "CONFLICTING_DIRECTION": 0,
            "THRESHOLD_NOT_MET": 0,
            "MISSING_M1_QUOTE": 0,
        }

        last_trade_exit_ts = initial_position_exit_ts
        trade_counter = trade_counter_start

        for i in range(N_obs):
            curr_ts = pd.to_datetime(decision_ts_vec[i], utc=True)

            # In sequential mode, skip if active position is open (preserved across folds)
            if config.execution_mode == "sequential" and last_trade_exit_ts is not None:
                if curr_ts < last_trade_exit_ts:
                    skipped_signals["POSITION_LOCKED"] += 1
                    continue

            # Microstructure Gating Filters
            atr_i = max(0.50, float(atr_vec[i]))
            spread_i = float(spread_vec[i])

            if (spread_i / atr_i) > config.max_spread_to_atr:
                skipped_signals["SPREAD_TO_ATR_HIGH"] += 1
                continue

            is_break_flag = bool(market_aligned["is_session_break"].iloc[i]) if "is_session_break" in market_aligned.columns else False
            is_weekend_flag = bool(market_aligned["is_weekend_closed"].iloc[i]) if "is_weekend_closed" in market_aligned.columns else False

            if config.exclude_session_breaks and (is_break_flag or is_new_york_session_break(curr_ts)):
                skipped_signals["SESSION_BREAK"] += 1
                continue

            if is_weekend_flag:
                skipped_signals["WEEKEND_CLOSED"] += 1
                continue

            p_buy_i = float(p_buy_vec[i])
            p_sell_i = float(p_sell_vec[i])

            # Net EV Calculation
            ev_buy_i = self.calculate_net_ev(p_buy_i, atr_i, friction_round_turn, config.tp_multiplier, config.sl_multiplier)
            ev_sell_i = self.calculate_net_ev(p_sell_i, atr_i, friction_round_turn, config.tp_multiplier, config.sl_multiplier)

            buy_signal = (p_buy_i >= config.confidence_threshold) and (ev_buy_i >= config.ev_threshold_usd)
            sell_signal = (p_sell_i >= config.confidence_threshold) and (ev_sell_i >= config.ev_threshold_usd)

            if buy_signal and sell_signal:
                if ev_buy_i > ev_sell_i:
                    sell_signal = False
                elif ev_sell_i > ev_buy_i:
                    buy_signal = False
                else:
                    skipped_signals["CONFLICTING_DIRECTION"] += 1
                    continue

            if not (buy_signal or sell_signal):
                skipped_signals["THRESHOLD_NOT_MET"] += 1
                continue

            side = "BUY" if buy_signal else "SELL"
            pred_prob = p_buy_i if buy_signal else p_sell_i
            ev_usd = ev_buy_i if buy_signal else ev_sell_i

            # Execute strictly via M1 Quote Replay (fail closed)
            sim_res = self.simulate_counterfactual_trade(
                decision_ts=curr_ts,
                side=side,
                atr=atr_i,
                config=config,
                m1_cache=self.m1_cache,
            )
            if sim_res is None:
                skipped_signals["MISSING_M1_QUOTE"] += 1
                continue

            entry_ts_str = sim_res["entry_timestamp"]
            exit_ts_str = sim_res["exit_timestamp"]
            entry_p = sim_res["entry_price"]
            exit_p = sim_res["exit_price"]
            exit_reason = sim_res["exit_reason"]
            is_collision = sim_res["is_collision"]
            dur_min = sim_res["duration_minutes"]
            dur_bars = sim_res["duration_bars"]
            last_trade_exit_ts = pd.to_datetime(exit_ts_str, utc=True)

            # SPREAD ACCOUNTING INVARIANT:
            # Entry and exit prices are executable quotes. Spread is natively embedded in (exit - entry).
            if side == "BUY":
                gross_pnl = (exit_p - entry_p) * qty
            else:
                gross_pnl = (entry_p - exit_p) * qty

            tot_comm = round(comm_per_ounce * qty, 4)
            tot_slip = round(slip_per_ounce * qty, 4)
            tot_fric = round(friction_round_turn * qty, 4)
            net_pnl = round(gross_pnl - tot_fric, 2)
            gross_pnl = round(gross_pnl, 2)

            trade_counter += 1
            t_record = TradeRecord(
                trade_id=trade_counter,
                fold_id=fold_id,
                row_id=int(predictions_df["row_id"].iloc[i]) if "row_id" in predictions_df.columns else i,
                decision_timestamp=str(curr_ts),
                entry_timestamp=entry_ts_str,
                exit_timestamp=exit_ts_str,
                side=side,
                entry_price=round(entry_p, 3),
                exit_price=round(exit_p, 3),
                exit_reason=exit_reason,
                is_collision=is_collision,
                holding_duration_minutes=dur_min,
                holding_duration_bars=dur_bars,
                gross_pnl_usd=gross_pnl,
                commission_usd=tot_comm,
                slippage_usd=tot_slip,
                total_friction_usd=tot_fric,
                net_pnl_usd=net_pnl,
                predicted_prob=round(pred_prob, 4),
                expected_value_usd=round(ev_usd, 2),
                atr_usd=round(atr_i, 3),
                spread_usd=round(spread_i, 3),
                is_win=(net_pnl > 0),
                probability_source=config.probability_source,
                simulation_mode=config.simulation_mode,
            )

            trades.append(t_record)
            net_pnls.append(net_pnl)
            durations_bars.append(dur_bars)
            commissions.append(tot_comm)
            slippages.append(tot_slip)
            exit_reasons_list.append(exit_reason)

        metrics = calculate_performance_metrics(
            net_pnls=net_pnls,
            durations_bars=durations_bars,
            total_bars=N_obs,
            commissions=commissions,
            slippages=slippages,
            initial_capital=config.initial_capital_usd,
            exit_reasons=exit_reasons_list,
            low_sample_threshold=config.low_sample_threshold,
        )

        equity_curve = (
            (config.initial_capital_usd + np.cumsum(net_pnls)).tolist()
            if len(net_pnls) > 0
            else [config.initial_capital_usd]
        )

        res = BacktestResult(
            run_id=f"backtest_v2_{config.model_id}_{fold_id}_{config.probability_source}_{config.cost_scenario}",
            model_id=config.model_id,
            fold_id=fold_id,
            config=config.to_dict(),
            total_observations=N_obs,
            total_trades=len(trades),
            metrics=metrics.to_dict(),
            trades=[t.to_dict() for t in trades],
            equity_curve=equity_curve,
            skipped_signals_by_reason=skipped_signals,
        )
        self.last_trade_exit_ts = last_trade_exit_ts
        self.trade_counter = trade_counter
        if return_state:
            return res, last_trade_exit_ts, trade_counter
        return res

    def run_walk_forward_backtest(
        self,
        predictions_dir: Path,
        dataset_path: Path,
        config: BacktestConfig,
        m1_cache: Optional[M1QuoteCache] = None,
        registry: Optional[Any] = None,
        trial_family_id: Optional[str] = None,
        allow_unregistered_test_execution: bool = False,
        m5_token: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Execute chronological walk-forward backtest across all 8 folds with continuous position locking.
        Requires an active append-only ExperimentRegistry for production execution.
        """
        effective_allow_test = allow_unregistered_test_execution or getattr(self, "allow_unregistered_test_execution", False)
        if registry is None and not effective_allow_test:
            raise ExperimentRegistryError(
                "CRITICAL: Production walk-forward backtest execution requires an active ExperimentRegistry. "
                "Unregistered execution is prohibited unless running in isolated test mode with "
                "allow_unregistered_test_execution=True."
            )

        logger.info(
            f"Starting walk-forward backtest v2 for {config.model_id} "
            f"(source={config.probability_source}, cost={config.cost_scenario}, sim={config.simulation_mode})..."
        )

        # Ensure M1 cache is available for counterfactual replay
        if m1_cache is not None:
            self.m1_cache = m1_cache
        elif self.m1_cache is None and config.simulation_mode == "counterfactual_m1_quote_replay":
            if config.m1_parquet_path:
                self.m1_cache = load_development_m1_quotes(Path(config.m1_parquet_path))

        if self.m1_cache is None or not isinstance(self.m1_cache, M1QuoteCache):
            raise ValueError(
                "CRITICAL: Cannot execute walk-forward backtest without a valid M1QuoteCache. "
                "InstitutionalBacktester requires an active M1QuoteCache for counterfactual quote replay."
            )
        if self.m1_cache.total_bars == 0 or len(self.m1_cache.m1_ts_us) == 0:
            raise ValueError(
                "CRITICAL: InstitutionalBacktester received an empty M1QuoteCache with zero quote bars."
            )

        # Enforce positive provenance and cryptographic integrity validation (F-05)
        validate_quote_cache_integrity(self.m1_cache)

        # Experiment Registry Start Registration (Fail-Closed)
        exp_id: Optional[str] = None
        trial_idx: Optional[int] = None
        cfg_hash: Optional[str] = None
        exec_status: Optional[str] = None

        if registry is not None:
            model_cfg_obj = APPROVED_MODEL_CONFIGS.get(config.model_id)
            model_hyperparams = model_cfg_obj.hyperparameters if model_cfg_obj else {}
            model_family = model_cfg_obj.model_family if model_cfg_obj else "unknown"
            model_random_state = model_cfg_obj.random_state if model_cfg_obj else 42

            try:
                schema_hash = compute_schema_hash()
            except Exception:
                schema_hash = "unknown"

            reg_config_payload = {
                "model_id": config.model_id,
                "model_family": model_family,
                "hyperparameters": model_hyperparams,
                "random_state": model_random_state,
                "probability_source": config.probability_source,
                "feature_schema_hash": schema_hash,
                "feature_allowlist_count": len(FEATURE_ALLOWLIST),
                "backtest_config": config.to_dict(),
                "timing_contract": {
                    "decision_timeframe": "M5",
                    "decision_rule": "candle_close",
                    "execution_timeframe": "M1",
                    "execution_rule": "candle_open",
                    "decision_latency_seconds": 60,
                },
                "barrier_config": {
                    "horizontal_bars": 72,
                    "take_profit_atr": 2.0,
                    "stop_loss_atr": 1.5,
                },
                "intended_dataset_path": str(dataset_path) if dataset_path else None,
            }
            # Requirement A: Register EXPERIMENT_STARTED before opening or reading any dataset
            initial_provenance = {
                "intended_dataset_path": str(dataset_path) if dataset_path else None,
                "status": "PENDING_SNAPSHOT_BINDING",
            }
            exp_id, trial_idx, cfg_hash, exec_status = registry.record_start(
                trial_family_id=trial_family_id or "walk_forward_backtest",
                model_id=config.model_id,
                config_payload=reg_config_payload,
                data_provenance=initial_provenance,
            )

        try:
            # Single-source immutable input workflow: Load Parquet bytes once into snapshot
            if dataset_path is not None:
                snapshot = load_verified_dataset_bytes(dataset_path, m5_token=m5_token)
                market_df = snapshot.df
                reg_data_provenance = build_experiment_data_provenance(
                    m5_snapshot=snapshot,
                    m1_cache=self.m1_cache,
                    backtest_config=config,
                    m5_token=m5_token,
                )
            else:
                # In-memory DataFrame without file path
                reg_data_provenance = build_experiment_data_provenance(
                    m5_dataset_path=None,
                    m1_cache=self.m1_cache,
                    backtest_config=config,
                    m5_token=m5_token,
                )

            # Requirement A: Append separate immutable INPUTS_BOUND event before backtest execution
            if registry is not None and exp_id is not None:
                registry.record_inputs_bound(
                    experiment_id=exp_id,
                    data_provenance=reg_data_provenance,
                )

            fold_results: List[BacktestResult] = []
            all_trades: List[Dict[str, Any]] = []
            all_pnls: List[float] = []
            all_durations: List[int] = []
            all_commissions: List[float] = []
            all_slippages: List[float] = []
            all_exit_reasons: List[str] = []
            total_val_obs = 0
            pooled_skipped: Dict[str, int] = {}

            continuous_position_exit_ts: Optional[pd.Timestamp] = None
            global_trade_counter = 0

            for i in range(1, 9):
                yr = "2024" if i <= 4 else "2025"
                q = f"Q{((i - 1) % 4) + 1}"
                fold_id = f"fold_{i}_{yr}_{q}"

                preds_df = load_walk_forward_predictions(
                    predictions_dir=predictions_dir,
                    model_id=config.model_id,
                    fold_id=fold_id,
                    probability_source=config.probability_source,
                )

                res, continuous_position_exit_ts, global_trade_counter = self.run_backtest_fold(
                    predictions_df=preds_df,
                    market_df=market_df,
                    config=config,
                    fold_id=fold_id,
                    initial_position_exit_ts=continuous_position_exit_ts,
                    trade_counter_start=global_trade_counter,
                    return_state=True,
                    _parent_walk_forward=True,
                )

                fold_results.append(res)
                all_trades.extend(res.trades)
                total_val_obs += res.total_observations

                for t in res.trades:
                    all_pnls.append(t["net_pnl_usd"])
                    all_durations.append(t["holding_duration_bars"])
                    all_commissions.append(t["commission_usd"])
                    all_slippages.append(t["slippage_usd"])
                    all_exit_reasons.append(t["exit_reason"])

                for reason, cnt in res.skipped_signals_by_reason.items():
                    pooled_skipped[reason] = pooled_skipped.get(reason, 0) + cnt

            # Aggregate pooled walk-forward metrics
            pooled_metrics = calculate_performance_metrics(
                net_pnls=all_pnls,
                durations_bars=all_durations,
                total_bars=total_val_obs,
                commissions=all_commissions,
                slippages=all_slippages,
                initial_capital=config.initial_capital_usd,
                exit_reasons=all_exit_reasons,
                low_sample_threshold=config.low_sample_threshold,
            )

            pooled_equity = (
                (config.initial_capital_usd + np.cumsum(all_pnls)).tolist()
                if len(all_pnls) > 0
                else [config.initial_capital_usd]
            )

            result_dict: Dict[str, Any] = {
                "version": "2.0.0",
                "model_id": config.model_id,
                "probability_source": config.probability_source,
                "cost_scenario": config.cost_scenario,
                "simulation_mode": config.simulation_mode,
                "config": config.to_dict(),
                "total_observations": total_val_obs,
                "total_trades": len(all_trades),
                "pooled_metrics": pooled_metrics.to_dict(),
                "pooled_skipped_signals": pooled_skipped,
                "fold_results": [f.to_dict() for f in fold_results],
                "pooled_equity_curve": pooled_equity,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
            }

            if registry is not None and exp_id is not None:
                completion_payload = {
                    "pooled_metrics": pooled_metrics.to_dict(),
                    "total_trades": len(all_trades),
                    "total_observations": total_val_obs,
                    "pooled_skipped_signals": pooled_skipped,
                    "fold_metric_summaries": [
                        {
                            "fold_id": f.fold_id,
                            "total_trades": f.metrics.total_trades,
                            "win_rate": f.metrics.win_rate,
                            "net_profit_usd": f.metrics.net_profit_usd,
                            "profit_factor": f.metrics.profit_factor,
                            "profit_factor_status": f.metrics.profit_factor_status,
                            "max_drawdown_pct": f.metrics.max_drawdown_pct,
                            "annualized_sharpe_ratio": f.metrics.annualized_sharpe_ratio,
                            "sharpe_status": f.metrics.sharpe_status,
                        }
                        for f in fold_results
                    ],
                }
                registry.record_completion(
                    experiment_id=exp_id,
                    results_payload=completion_payload,
                )
                result_dict["experiment_id"] = exp_id
                result_dict["trial_index"] = trial_idx
                result_dict["config_hash"] = cfg_hash
                result_dict["execution_status"] = exec_status

            return result_dict

        except (KeyboardInterrupt, SystemExit) as e:
            if registry is not None and exp_id is not None:
                try:
                    registry.record_interrupted(
                        experiment_id=exp_id,
                        reason=f"{type(e).__name__}: {e}",
                    )
                except Exception as reg_err:
                    logger.error(f"Failed to record interruption for {exp_id}: {reg_err}")
            raise
        except Exception as e:
            if registry is not None and exp_id is not None:
                try:
                    registry.record_failure(
                        experiment_id=exp_id,
                        error_message=str(e),
                        traceback_str=traceback.format_exc(),
                    )
                except Exception as reg_err:
                    logger.error(f"Failed to record failure for {exp_id}: {reg_err}")
            raise


    def evaluate_fixed_trade_set_sensitivity(
        self,
        trades: List[Dict[str, Any]],
        initial_capital: float = 100_000.0,
        total_bars: int = 141551,
    ) -> Dict[str, Any]:
        """
        Fixed-Trade-Set Cost Sensitivity (Analysis 1):
        Evaluates the EXACT same set of executed trades across all friction scenarios.
        Trade count is completely invariant, isolating pure transaction drag.
        """
        results: Dict[str, Any] = {}
        scenarios = ["zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"]

        for sc_name in scenarios:
            cost_model = self.resolve_cost_model(sc_name)
            comm_per_oz = cost_model.commission_per_ounce_usd
            slip_per_oz = cost_model.slippage_per_ounce_usd
            fric_per_oz = cost_model.total_friction_per_ounce_usd

            pnls = []
            commissions = []
            slippages = []
            durations = []
            exit_reasons = []

            for t in trades:
                gross = t["gross_pnl_usd"]
                tot_comm = comm_per_oz * 1.0
                tot_slip = slip_per_oz * 1.0
                tot_fric = fric_per_oz * 1.0
                net = round(gross - tot_fric, 2)

                pnls.append(net)
                commissions.append(tot_comm)
                slippages.append(tot_slip)
                durations.append(t.get("holding_duration_bars", 1))
                exit_reasons.append(t.get("exit_reason", "UNKNOWN"))

            m = calculate_performance_metrics(
                net_pnls=pnls,
                durations_bars=durations,
                total_bars=total_bars,
                commissions=commissions,
                slippages=slippages,
                initial_capital=initial_capital,
                exit_reasons=exit_reasons,
            )
            results[sc_name] = {
                "friction_per_ounce_usd": fric_per_oz,
                "total_trades": len(trades),
                "metrics": m.to_dict(),
            }
        return results
