"""
Phase 10.4: Verified Research Dataset Adapter.

Provides the secure, fail-closed integration layer between Phase 10.3 research
datasets and the institutional backtesting pipeline (M1QuoteCache).

Key Capabilities:
1. Path Isolation: Strict root path enforcement preventing path traversal and symlink escapes.
2. Cryptographic Integrity: Validates datasets using DatasetVerifier and in-memory buffer hashing.
3. Invariant Enforcement: Validates research eligibility, completeness, and genuine provenance.
4. M1QuoteCache Adaptation: Converts verified M1 datasets into contiguous, microsecond-precision
   NumPy arrays required by InstitutionalBacktester.
5. Fail-Closed Gap Handling: Enforces strict M1 continuity (60s), allows proven long session gaps (>900s),
   and fails closed on unhandled gaps in (60s, 900s].

Architectural Boundary Note:
Runtime ForwardBar conversion (to_forward_bars) is intentionally excluded from Phase 10.4.
RESEARCH_DATASET_ARROW_SCHEMA does not persist runtime microstructure fields (e.g., bid_count,
ask_count, spread_stdev, source_id, feed_session_id per-bar). Fabricating those fields would
violate data integrity invariants and confuse offline research with runtime stream processing.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.market_data.forward.models import DataProvenance
from backend.app.market_data.research.builder import DatasetVerifier
from backend.app.market_data.research.schemas import (
    BuildSourceMode,
    DatasetVerificationToken,
    IntegrityVerificationError,
    RESEARCH_DATASET_ARROW_SCHEMA,
    ResearchDatasetError,
    SecurityBoundaryError,
    VerificationResult,
)

if TYPE_CHECKING:
    from backend.app.quant.backtesting.engine import M1QuoteCache

logger = logging.getLogger(__name__)

DEFAULT_DATASET_ROOT = Path("data/research_datasets")


class DatasetAdapterError(ResearchDatasetError):
    """Base exception for research dataset adaptation errors."""
    pass


class DatasetPathSecurityError(SecurityBoundaryError):
    """Raised when a dataset path escapes the allowed root directory."""
    pass


class SchemaAdaptationError(DatasetAdapterError):
    """Raised when dataset schema or row values fail adaptation invariants."""
    pass


class UnexpectedIntervalGapError(DatasetAdapterError):
    """Raised when an unhandled interval gap (60s < diff <= 900s) is detected in M1 data."""
    pass


class ResearchDatasetAdapter:
    """
    Secure adapter connecting verified Phase 10.3 research datasets to backtesting consumers.
    """

    def __init__(self, dataset_root: Optional[Path] = None):
        """
        Initialize the adapter with an allowed root directory.
        
        Args:
            dataset_root: Allowed dataset directory root. Defaults to data/research_datasets.
        """
        self.dataset_root = Path(dataset_root or DEFAULT_DATASET_ROOT)
        self._last_verification_token: Optional[DatasetVerificationToken] = None

    def _validate_and_resolve_path(self, dataset_dir: Union[str, Path]) -> Path:
        """
        Validates path traversal safety and resolves directory under the allowed root.
        
        Fails closed on:
        - Non-existent directories.
        - Path traversal escapes (..).
        - Symlink escapes pointing outside the root.
        """
        raw_path = Path(dataset_dir)
        try:
            resolved_target = raw_path.resolve(strict=True)
        except (FileNotFoundError, RuntimeError) as e:
            raise FileNotFoundError(f"Dataset directory does not exist or is inaccessible: {raw_path} ({e})")

        if not resolved_target.is_dir():
            raise NotADirectoryError(f"Dataset path is not a directory: {resolved_target}")

        # Resolve configured root
        # If root does not exist yet (e.g. production root before first build), resolve its intended absolute path
        try:
            resolved_root = self.dataset_root.resolve(strict=True)
        except (FileNotFoundError, RuntimeError):
            resolved_root = self.dataset_root.resolve()

        # Enforce boundary: resolved_target must be strictly inside resolved_root
        try:
            resolved_target.relative_to(resolved_root)
        except ValueError:
            raise DatasetPathSecurityError(
                f"SECURITY VIOLATION: Dataset path '{resolved_target}' escapes allowed dataset root '{resolved_root}'."
            )

        if resolved_target == resolved_root:
            raise DatasetPathSecurityError(
                f"SECURITY VIOLATION: Dataset path cannot be the root directory itself: '{resolved_target}'."
            )

        return resolved_target

    def load_verified_dataset(
        self,
        dataset_dir: Union[str, Path],
        expected_symbol: Optional[str] = "XAUUSD",
        expected_timeframe: Optional[str] = None,
    ) -> pa.Table:
        """
        Verifies cryptographic integrity and loads the research dataset as a PyArrow Table.
        
        Mitigates Time-of-Check / Time-of-Use (TOCTOU) risks by hashing in-memory bytes
        before parsing the Parquet table.
        
        Args:
            dataset_dir: Path to published dataset artifact directory.
            expected_symbol: Optional expected symbol (e.g. 'XAUUSD').
            expected_timeframe: Optional expected timeframe ('M1' or 'M5').
            
        Returns:
            pa.Table containing verified research records.
        """
        target_dir = self._validate_and_resolve_path(dataset_dir)

        # 1. Cryptographic and structural verification via DatasetVerifier
        verifier_result: VerificationResult = DatasetVerifier.verify(target_dir, strict=True)
        if not verifier_result.is_valid:
            raise IntegrityVerificationError(
                f"Dataset integrity verification failed for '{target_dir}': {verifier_result.errors}"
            )

        manifest_file = target_dir / "manifest.json"
        parquet_file = target_dir / "dataset.parquet"

        manifest_bytes = manifest_file.read_bytes()
        actual_manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()

        # 2. TOCTOU Mitigation: Read bytes and assert checksum in memory
        parquet_bytes = parquet_file.read_bytes()
        actual_bytes_hash = hashlib.sha256(parquet_bytes).hexdigest()

        with open(manifest_file, "r", encoding="utf-8") as f:
            manifest_data = json.load(f)

        expected_hash = manifest_data.get("dataset_sha256")
        if actual_bytes_hash != expected_hash:
            raise IntegrityVerificationError(
                f"TOCTOU CHECKSUM MISMATCH: in-memory bytes hash {actual_bytes_hash} != manifest {expected_hash}"
            )

        # 3. Parse Parquet table directly from verified in-memory buffer
        table = pq.read_table(pa.BufferReader(parquet_bytes))

        # Issue cryptographically signed DatasetVerificationToken for trusted cache authorization
        token = DatasetVerificationToken.issue(
            dataset_id=str(manifest_data.get("dataset_id", target_dir.name)),
            dataset_dir=str(target_dir),
            manifest_sha256=actual_manifest_hash,
            dataset_sha256=expected_hash or actual_bytes_hash,
            provenance=DataProvenance.LIVE_SOURCE.value,
        )
        self._last_verification_token = token

        # Attach cryptographic and provenance lineage to Arrow table metadata
        meta = {
            b"dataset_id": token.dataset_id.encode("utf-8"),
            b"source_path": token.dataset_dir.encode("utf-8"),
            b"manifest_sha256": token.manifest_sha256.encode("utf-8"),
            b"dataset_sha256": token.dataset_sha256.encode("utf-8"),
            b"provenance": token.provenance.encode("utf-8"),
            b"token_signature": token.signature.encode("utf-8"),
        }
        existing_meta = table.schema.metadata or {}
        table = table.replace_schema_metadata({**existing_meta, **meta})

        # 4. Manifest Metadata Validation
        if expected_symbol is not None:
            manifest_symbol = manifest_data.get("symbol")
            if manifest_symbol != expected_symbol:
                raise SchemaAdaptationError(
                    f"Symbol mismatch: expected '{expected_symbol}', manifest declares '{manifest_symbol}'"
                )

        if expected_timeframe is not None:
            manifest_timeframe = manifest_data.get("timeframe")
            if manifest_timeframe != expected_timeframe:
                raise SchemaAdaptationError(
                    f"Timeframe mismatch: expected '{expected_timeframe}', manifest declares '{manifest_timeframe}'"
                )

        build_source = manifest_data.get("build_source")
        if build_source != BuildSourceMode.RECONSTRUCTED_FROM_QUOTES.value:
            raise SchemaAdaptationError(
                f"Unsupported build source '{build_source}': must be '{BuildSourceMode.RECONSTRUCTED_FROM_QUOTES.value}'"
            )

        # 5. Row-Level Content and Quality Invariants
        if table.num_rows > 0:
            pydict = table.to_pydict()
            qcs = pydict["quality_classification"]
            eligibles = pydict["is_research_eligible"]
            partials = pydict["is_partial"]
            provenances = pydict["provenance"]
            gaps = pydict["gap_count"]
            gap_seconds = pydict["uncovered_gap_seconds"]
            starts = pydict["interval_start"]

            # Fail closed on any non-genuine, ineligible, or partial bar
            for idx in range(table.num_rows):
                if provenances[idx] != "LIVE_SOURCE":
                    raise SchemaAdaptationError(
                        f"Non-genuine provenance '{provenances[idx]}' at row {idx}. Must be 'LIVE_SOURCE'."
                    )
                if not eligibles[idx]:
                    raise SchemaAdaptationError(
                        f"Ineligible bar detected at row {idx} (is_research_eligible=False)."
                    )
                if qcs[idx] != "COMPLETE":
                    raise SchemaAdaptationError(
                        f"Incomplete bar quality '{qcs[idx]}' at row {idx}. Must be 'COMPLETE'."
                    )
                if partials[idx]:
                    raise SchemaAdaptationError(
                        f"Partial bar detected at row {idx} (is_partial=True)."
                    )
                if gaps[idx] != 0 or gap_seconds[idx] != 0.0:
                    raise SchemaAdaptationError(
                        f"Bar at row {idx} contains internal gaps (gap_count={gaps[idx]}, gap_seconds={gap_seconds[idx]})."
                    )

            # Strict Monotonicity: reject duplicates or non-monotonic rows without silent re-ordering
            for idx in range(1, table.num_rows):
                if starts[idx] <= starts[idx - 1]:
                    raise SchemaAdaptationError(
                        f"Non-monotonic timestamp order at row {idx}: {starts[idx]} <= {starts[idx - 1]}."
                    )

        return table

    def to_m1_quote_cache(
        self,
        dataset: Union[str, Path, pa.Table],
        expected_symbol: str = "XAUUSD",
    ) -> M1QuoteCache:
        """
        Adapts a verified Phase 10.3 M1 research dataset into an M1QuoteCache for counterfactual backtesting.
        
        Enforces:
        - Strict M1 timeframe verification (rejects M5 or other timeframes).
        - Contiguous memory layout and float64 dtypes.
        - Positive, non-zero prices and valid positive spread values.
        - OHLC geometric consistency: low <= open, close <= high.
        - Dual Bid/Ask consistency: bid <= ask across all OHLC components.
        - Gap validation:
          * Normal consecutive M1 steps (60s).
          * Proven session gaps (>900s) preserved for InstitutionalBacktester SESSION_GAP_EXPIRY.
          * Unexpected gaps in (60s, 900s] fail closed to prevent silent counterfactual stepping.
        
        Args:
            dataset: Directory path (verified and loaded) or pre-loaded verified pa.Table.
            expected_symbol: Expected trading symbol ('XAUUSD').
            
        Returns:
            M1QuoteCache instance populated with verified genuine market quotes.
        """
        from backend.app.quant.backtesting.engine import (
            M1QuoteCache,
            _authorize_and_seal_quote_cache,
        )

        if isinstance(dataset, (str, Path)):
            table = self.load_verified_dataset(
                dataset_dir=dataset,
                expected_symbol=expected_symbol,
                expected_timeframe="M1",
            )
        elif isinstance(dataset, pa.Table):
            table = dataset
            # Validate schema column names
            if table.column_names != RESEARCH_DATASET_ARROW_SCHEMA.names:
                raise SchemaAdaptationError(
                    f"Table schema column mismatch: {table.column_names} != {RESEARCH_DATASET_ARROW_SCHEMA.names}"
                )
        else:
            raise TypeError(f"Unsupported dataset type '{type(dataset)}'. Expected Path, str, or pa.Table.")

        N = table.num_rows
        if N == 0:
            raise ValueError("Cannot adapt empty dataset into M1QuoteCache (0 rows).")

        # Verify timeframe column is exclusively M1
        tf_list = table["timeframe"].to_pylist()
        if any(tf != "M1" for tf in tf_list):
            sample_tfs = set(tf_list)
            raise ValueError(f"Cannot adapt non-M1 dataset into M1QuoteCache (found timeframes: {sample_tfs}).")

        # Verify symbol
        sym_list = table["symbol"].to_pylist()
        if any(s != expected_symbol for s in sym_list):
            raise SchemaAdaptationError(f"Dataset contains symbol other than expected '{expected_symbol}'.")

        # 1. Timestamps & Gap Handling
        # PyArrow timestamp[us, tz=UTC] -> pandas Series -> tz_convert(None) -> numpy datetime64[us]
        ts_series = table["interval_start"].to_pandas()
        m1_ts_us = ts_series.dt.tz_convert(None).to_numpy(dtype="datetime64[us]")

        # Validate step intervals and handle gaps
        for i in range(1, N):
            diff_sec = (m1_ts_us[i] - m1_ts_us[i - 1]).astype("timedelta64[s]").astype(int)
            if diff_sec < 60:
                raise SchemaAdaptationError(
                    f"Timestamp non-monotonic or interval too short at index {i}: diff={diff_sec}s < 60s."
                )
            elif diff_sec == 60:
                # Normal consecutive M1 interval
                continue
            elif diff_sec > 900:
                # Valid long session gap: InstitutionalBacktester demonstrably handles this via SESSION_GAP_EXPIRY
                logger.info(
                    f"Preserving valid session gap of {diff_sec}s (>900s) between {ts_series.iloc[i-1]} and {ts_series.iloc[i]}."
                )
                continue
            else:
                # diff_sec in (60s, 900s]: Unexpected interval gap
                # InstitutionalBacktester does NOT handle gaps <= 900s and would step through them causally as consecutive minutes.
                raise UnexpectedIntervalGapError(
                    f"UNEXPECTED INTERVAL GAP: Gap of {diff_sec}s detected between {ts_series.iloc[i-1]} and {ts_series.iloc[i]}. "
                    f"Backtesting engine only safely supports consecutive M1 intervals (60s) or long session gaps (>900s). "
                    f"Internal gaps in (60s, 900s] fail closed to prevent silent counterfactual stepping."
                )

        # 2. Extract and Map Price Arrays
        required_execution_columns = (
            "interval_start", "symbol", "timeframe",
            "open", "high", "low", "close",
            "bid_open", "bid_high", "bid_low", "bid_close",
            "ask_open", "ask_high", "ask_low", "ask_close",
        )
        for col in required_execution_columns:
            if col not in table.column_names:
                raise SchemaAdaptationError(
                    f"CRITICAL: Missing required execution column '{col}' from dataset table. "
                    "Genuine directional Bid/Ask and Mid quote series are required."
                )

        m1_open = np.ascontiguousarray(table["open"].to_numpy(), dtype=np.float64)
        m1_high = np.ascontiguousarray(table["high"].to_numpy(), dtype=np.float64)
        m1_low = np.ascontiguousarray(table["low"].to_numpy(), dtype=np.float64)
        m1_close = np.ascontiguousarray(table["close"].to_numpy(), dtype=np.float64)

        m1_open_bid = np.ascontiguousarray(table["bid_open"].to_numpy(), dtype=np.float64)
        m1_high_bid = np.ascontiguousarray(table["bid_high"].to_numpy(), dtype=np.float64)
        m1_low_bid = np.ascontiguousarray(table["bid_low"].to_numpy(), dtype=np.float64)
        m1_close_bid = np.ascontiguousarray(table["bid_close"].to_numpy(), dtype=np.float64)

        m1_open_ask = np.ascontiguousarray(table["ask_open"].to_numpy(), dtype=np.float64)
        m1_high_ask = np.ascontiguousarray(table["ask_high"].to_numpy(), dtype=np.float64)
        m1_low_ask = np.ascontiguousarray(table["ask_low"].to_numpy(), dtype=np.float64)
        m1_close_ask = np.ascontiguousarray(table["ask_close"].to_numpy(), dtype=np.float64)

        m1_bid = m1_close_bid
        m1_ask = m1_close_ask
        m1_spread = np.ascontiguousarray(m1_ask - m1_bid, dtype=np.float64)

        # 3. Numeric and Geometric Invariants Validation
        all_price_arrays = [
            ("open", m1_open), ("high", m1_high), ("low", m1_low), ("close", m1_close),
            ("bid_open", m1_open_bid), ("bid_high", m1_high_bid), ("bid_low", m1_low_bid), ("bid_close", m1_close_bid),
            ("ask_open", m1_open_ask), ("ask_high", m1_high_ask), ("ask_low", m1_low_ask), ("ask_close", m1_close_ask),
        ]
        for name, arr in all_price_arrays:
            if np.isnan(arr).any():
                raise SchemaAdaptationError(f"NaN values detected in '{name}' array.")
            if np.isinf(arr).any():
                raise SchemaAdaptationError(f"Infinite values detected in '{name}' array.")
            if (arr <= 0.0).any():
                raise SchemaAdaptationError(f"Non-positive prices detected in '{name}' array.")

        # Spread positive check
        if (m1_spread < 0.0).any():
            min_spr = float(np.min(m1_spread))
            raise SchemaAdaptationError(f"Crossed quotes detected: closing spread is negative ({min_spr}).")

        # Bid <= Ask consistency across all OHLC components
        if (m1_open_bid > m1_open_ask).any():
            raise SchemaAdaptationError("Crossed quote detected: bid_open > ask_open.")
        if (m1_high_bid > m1_high_ask).any():
            raise SchemaAdaptationError("Crossed quote detected: bid_high > ask_high.")
        if (m1_low_bid > m1_low_ask).any():
            raise SchemaAdaptationError("Crossed quote detected: bid_low > ask_low.")
        if (m1_close_bid > m1_close_ask).any():
            raise SchemaAdaptationError("Crossed quote detected: bid_close > ask_close.")

        # OHLC geometry: low <= open, close <= high
        if (m1_low > m1_open).any() or (m1_low > m1_close).any() or (m1_high < m1_open).any() or (m1_high < m1_close).any():
            raise SchemaAdaptationError("OHLC mid price geometry violated (low <= open/close <= high).")
        if (m1_low_bid > m1_open_bid).any() or (m1_low_bid > m1_close_bid).any() or (m1_high_bid < m1_open_bid).any() or (m1_high_bid < m1_close_bid).any():
            raise SchemaAdaptationError("Bid OHLC price geometry violated.")
        if (m1_low_ask > m1_open_ask).any() or (m1_low_ask > m1_close_ask).any() or (m1_high_ask < m1_open_ask).any() or (m1_high_ask < m1_close_ask).any():
            raise SchemaAdaptationError("Ask OHLC price geometry violated.")

        # 4. Construct and Seal M1QuoteCache with verified provenance
        cache = M1QuoteCache(
            m1_ts_us=m1_ts_us,
            m1_open=m1_open,
            m1_high=m1_high,
            m1_low=m1_low,
            m1_close=m1_close,
            m1_spread=m1_spread,
            m1_bid=m1_bid,
            m1_ask=m1_ask,
            total_bars=N,
            min_timestamp=str(ts_series.iloc[0]),
            max_timestamp=str(ts_series.iloc[-1]),
            _m1_open_bid=m1_open_bid,
            _m1_high_bid=m1_high_bid,
            _m1_low_bid=m1_low_bid,
            _m1_close_bid=m1_close_bid,
            _m1_open_ask=m1_open_ask,
            _m1_high_ask=m1_high_ask,
            _m1_low_ask=m1_low_ask,
            _m1_close_ask=m1_close_ask,
        )

        meta = table.schema.metadata or {}
        raw_sig = meta.get(b"token_signature", b"")
        sig = raw_sig.decode("utf-8") if isinstance(raw_sig, bytes) else str(raw_sig)

        token = getattr(self, "_last_verification_token", None)
        if token is None or token.signature != sig:
            raw_ds_id = meta.get(b"dataset_id", b"")
            ds_id = raw_ds_id.decode("utf-8") if isinstance(raw_ds_id, bytes) else str(raw_ds_id)
            raw_src = meta.get(b"source_path", b"")
            src = raw_src.decode("utf-8") if isinstance(raw_src, bytes) else str(raw_src)
            raw_man = meta.get(b"manifest_sha256", b"")
            man = raw_man.decode("utf-8") if isinstance(raw_man, bytes) else str(raw_man)
            raw_ds = meta.get(b"dataset_sha256", b"")
            ds = raw_ds.decode("utf-8") if isinstance(raw_ds, bytes) else str(raw_ds)
            raw_prov = meta.get(b"provenance", b"")
            prov = raw_prov.decode("utf-8") if isinstance(raw_prov, bytes) else str(raw_prov)
            token = DatasetVerificationToken(
                dataset_id=ds_id,
                dataset_dir=src,
                manifest_sha256=man,
                dataset_sha256=ds,
                provenance=prov,
                signature=sig,
            )

        return _authorize_and_seal_quote_cache(
            cache=cache,
            token=token,
            source_table=table,
            permitted_roots=(self.dataset_root.resolve(),),
            schema_version="1.0",
            expected_symbol=expected_symbol,
            expected_timeframe="M1",
        )
