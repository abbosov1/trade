"""
Phase 10.3: Deterministic & Auditable Research Dataset Construction Pipeline.
Builds immutable, reproducible research datasets from genuine Exness forward market quotes
using the authoritative Phase 10.2 CausalBarResampler, strict quality invariants,
deterministic ordering, atomic publication, and cryptographic integrity verification.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.market_data.forward.models import (
    BarQualityClassification,
    DataProvenance,
    ForwardBar,
    ForwardQuote,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.validator import QuoteValidator
from backend.app.market_data.research.schemas import (
    BarExclusionReason,
    BuildSourceMode,
    DatasetAlreadyExistsError,
    DatasetManifest,
    DerivedQuoteClassification,
    DuplicateIntervalError,
    ExcludedRecord,
    IntegrityVerificationError,
    MalformedSessionDataError,
    MissingSessionBoundaryError,
    OutOfOrderQuoteError,
    QuoteExclusionReason,
    QuoteSequenceDiscontinuityError,
    RESEARCH_DATASET_ARROW_SCHEMA,
    ResearchDatasetError,
    SecurityBoundaryError,
    SessionGapRecord,
    SourceChecksumMismatchError,
    SourceSessionContribution,
    VerificationResult,
)

logger = logging.getLogger(__name__)

BUILDER_VERSION: str = "14.1.0"
SCHEMA_VERSION: str = "1.0.0"
VALIDATOR_VERSION: str = "9.5.4"
DEFAULT_DATASET_VERSION: str = "2.0.0"
DEFAULT_BUILDER_COMMIT: str = "f8ad4a1921abf5778d0958b949404e0f061dbb48"

# Established QuoteValidator regime-recovery configuration
DEFAULT_VALIDATOR_CONFIG: Dict[str, Any] = {
    "min_regime_samples": 15,
    "min_regime_duration_seconds": 2.0,
    "max_candidate_cluster_stdev": 3.0,
    "max_quarantine_capacity": 50,
    "max_quarantine_age_seconds": 60.0,
    "min_stdev_floor": 0.25,
    "min_abs_price_deviation": 1.00,
}

# Output-affecting source code dependencies for deterministic bundle digest
OUTPUT_AFFECTING_SOURCE_FILES: Tuple[str, ...] = (
    "backend/app/market_data/forward/models.py",
    "backend/app/market_data/forward/validator.py",
    "backend/app/market_data/forward/resampler.py",
    "backend/app/market_data/research/schemas.py",
    "backend/app/market_data/research/builder.py",
)

# Permitted source root
DEFAULT_PERMITTED_SOURCE_ROOT = Path("data/forward_market/exness/XAUUSD/sessions").resolve()

# Strict forbidden substrings for Phase 4 protected data boundary
FORBIDDEN_PATH_SUBSTRINGS: Tuple[str, ...] = (
    "holdout",
    "parquet/XAUUSD/XAUUSD_M1.parquet",
    "development_dataset.parquet",
)


def compute_file_sha256(file_path: Path) -> str:
    """Compute deterministic SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def compute_config_sha256(config_dict: Dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hash of a dictionary in canonical JSON format."""
    raw = json.dumps(config_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_source_bundle_sha256(
    repo_root: Optional[Path] = None,
    source_files: Optional[Tuple[str, ...]] = None,
) -> str:
    """
    Compute a deterministic SHA-256 digest over sorted relative paths and file contents
    of all output-affecting code dependencies.
    """
    root = (repo_root or Path.cwd()).resolve()
    files_to_hash = sorted(source_files or OUTPUT_AFFECTING_SOURCE_FILES)
    bundle_hasher = hashlib.sha256()

    for rel_path in files_to_hash:
        full_path = root / rel_path
        if not full_path.exists():
            raise FileNotFoundError(f"Output-affecting source file not found: {full_path}")
        rel_bytes = rel_path.encode("utf-8")
        file_bytes = full_path.read_bytes()
        bundle_hasher.update(len(rel_bytes).to_bytes(4, byteorder="big"))
        bundle_hasher.update(rel_bytes)
        bundle_hasher.update(len(file_bytes).to_bytes(8, byteorder="big"))
        bundle_hasher.update(file_bytes)

    return bundle_hasher.hexdigest()


def get_git_provenance(repo_root: Optional[Path] = None) -> Tuple[str, bool]:
    """
    Detect current Git commit HEAD and dirty tree status.
    Returns: (commit_hash, is_dirty)
    """
    import subprocess
    root = (repo_root or Path.cwd()).resolve()
    try:
        commit_res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        commit_hash = commit_res.stdout.strip()

        # Check dirty tree (staged or unstaged tracked changes, ignore untracked files)
        status_res = subprocess.run(
            ["git", "status", "--porcelain", "-uno"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        is_dirty = len(status_res.stdout.strip()) > 0
        return commit_hash, is_dirty
    except Exception as e:
        logger.warning(f"Could not retrieve git provenance: {e}")
        return "UNKNOWN", False


class ResearchDatasetBuilder:
    """
    Constructs deterministic, immutable research datasets from permitted forward quote sessions.
    
    Guarantees:
    1. Offline, deterministic reconstruction using authoritative Phase 10.2 CausalBarResampler.
    2. Strict research eligibility enforcement: only COMPLETE, genuine LIVE_SOURCE bars enter Parquet.
    3. Comprehensive exclusion auditing: all rejected/quarantined quotes and partial/gap bars recorded.
    4. Cross-session overlapping interval detection: fails closed on conflicting intervals.
    5. Zero silent imputation: inter-session gaps remain naturally unfilled.
    6. Atomic publication: staging on same filesystem, fail-if-exists, and read-only POSIX protection.
    7. Cryptographic integrity: SHA-256 manifests and sidecars for complete provenance verification.
    """

    def __init__(
        self,
        symbol: str = "XAUUSD",
        timeframe: str = "M1",
        build_source: str = BuildSourceMode.RECONSTRUCTED_FROM_QUOTES.value,
        permitted_source_roots: Optional[List[Path]] = None,
        output_base_dir: Optional[Path] = None,
        quote_gap_threshold_seconds: Optional[float] = 15.0,
        min_research_coverage_ratio: float = 0.95,
        strict_sequence_checking: bool = True,
        builder_commit: Optional[str] = None,
        dirty_tree: Optional[bool] = None,
        confirmatory_evaluation_eligible: bool = False,
        research_classification: str = "INSUFFICIENT_FOR_MODEL_TRAINING",
        display_timezone: str = "Asia/Tashkent",
        replay_mode: str = "DYNAMIC_QUOTE_VALIDATOR_RECOVERY",
        validator_config: Optional[Dict[str, Any]] = None,
        dataset_version: str = DEFAULT_DATASET_VERSION,
        source_bundle_sha256: Optional[str] = None,
    ):
        self.symbol = symbol.upper()
        self.timeframe = timeframe.upper()
        if self.timeframe not in ("M1", "M5"):
            raise ValueError(f"Unsupported timeframe '{self.timeframe}'. Must be 'M1' or 'M5'.")

        self.build_source = build_source
        if self.build_source != BuildSourceMode.RECONSTRUCTED_FROM_QUOTES.value:
            raise ValueError(f"Unsupported build source '{self.build_source}'. V1 supports only 'RECONSTRUCTED_FROM_QUOTES'.")

        self.permitted_source_roots = [
            p.resolve() for p in (permitted_source_roots or [DEFAULT_PERMITTED_SOURCE_ROOT])
        ]
        self.output_base_dir = (
            Path(output_base_dir).resolve()
            if output_base_dir
            else (Path("data/research_datasets") / self.symbol / self.timeframe).resolve()
        )
        self.quote_gap_threshold_seconds = (
            float(quote_gap_threshold_seconds) if quote_gap_threshold_seconds is not None else None
        )
        self.min_research_coverage_ratio = float(min_research_coverage_ratio)
        self.strict_sequence_checking = strict_sequence_checking

        detected_commit, detected_dirty = get_git_provenance()
        self.builder_commit = (
            builder_commit
            if builder_commit is not None
            else (detected_commit if detected_commit != "UNKNOWN" else DEFAULT_BUILDER_COMMIT)
        )
        self.dirty_tree = dirty_tree if dirty_tree is not None else detected_dirty
        self.confirmatory_evaluation_eligible = confirmatory_evaluation_eligible
        self.research_classification = research_classification
        self.display_timezone = display_timezone
        self.replay_mode = replay_mode
        self.dataset_version = dataset_version
        self.validator_config = dict(validator_config or DEFAULT_VALIDATOR_CONFIG)
        self.validator_config_sha256 = compute_config_sha256(self.validator_config)
        self.source_bundle_sha256 = source_bundle_sha256 or compute_source_bundle_sha256()
        self.last_derived_classifications: List[DerivedQuoteClassification] = []

    def _validate_session_path(self, session_dir: Path) -> Path:
        """Enforce strict security boundaries on session directories."""
        resolved = Path(session_dir).resolve()
        resolved_str = str(resolved)

        # Check forbidden substrings (Phase 4 isolation)
        for forbidden in FORBIDDEN_PATH_SUBSTRINGS:
            if forbidden in resolved_str:
                raise SecurityBoundaryError(
                    f"SECURITY VIOLATION: Path '{resolved}' contains forbidden component '{forbidden}'. "
                    f"Preserving classification: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED."
                )

        # Check allowlist roots
        is_permitted = any(
            resolved == root or root in resolved.parents
            for root in self.permitted_source_roots
        )
        if not is_permitted:
            raise SecurityBoundaryError(
                f"SECURITY VIOLATION: Session path '{resolved}' is outside permitted source roots: "
                f"{[str(r) for r in self.permitted_source_roots]}"
            )

        if not resolved.is_dir():
            raise MalformedSessionDataError(f"Session path '{resolved}' is not a valid directory.")

        return resolved

    def _verify_session_checksums(self, session_dir: Path, manifest_data: Dict[str, Any]) -> Tuple[str, str]:
        """
        Verify that session data files on disk match the recorded manifest SHA-256 checksums.
        Returns: (manifest_sha256, quotes_sha256)
        """
        manifest_file = session_dir / "manifest.json"
        manifest_hash = compute_file_sha256(manifest_file)

        quotes_file = session_dir / "quotes.jsonl"
        if not quotes_file.exists():
            raise MalformedSessionDataError(f"Missing required 'quotes.jsonl' in session {session_dir.name}")

        actual_quotes_hash = compute_file_sha256(quotes_file)

        # Check recorded hash in manifest data_files
        recorded_quotes_hash: Optional[str] = None
        for df_item in manifest_data.get("data_files", []):
            if df_item.get("filename") == "quotes.jsonl":
                recorded_quotes_hash = df_item.get("sha256")
                break

        if recorded_quotes_hash and actual_quotes_hash != recorded_quotes_hash:
            raise SourceChecksumMismatchError(
                f"CHECKSUM MISMATCH for {quotes_file}: actual {actual_quotes_hash} != manifest {recorded_quotes_hash}"
            )

        # Check quarantine resolutions checksum if declared
        qres_file = session_dir / "quarantine_resolutions.jsonl"
        if qres_file.exists() and qres_file.stat().st_size > 0:
            actual_qres_hash = compute_file_sha256(qres_file)
            qres_summary = manifest_data.get("quarantine_resolution_summary", {})
            recorded_qres_hash = qres_summary.get("sha256")
            if not recorded_qres_hash:
                for df_item in manifest_data.get("data_files", []):
                    if df_item.get("filename") == "quarantine_resolutions.jsonl":
                        recorded_qres_hash = df_item.get("sha256")
                        break
            if recorded_qres_hash and actual_qres_hash != recorded_qres_hash:
                raise SourceChecksumMismatchError(
                    f"CHECKSUM MISMATCH for {qres_file}: actual {actual_qres_hash} != manifest {recorded_qres_hash}"
                )

        return manifest_hash, actual_quotes_hash

    def replay_session(
        self,
        session_dir: Path,
        return_classifications: bool = False,
    ) -> Any:
        """
        Replay an individual session independently through the authoritative Phase 10.2 resampler.
        When replay_mode is DYNAMIC_QUOTE_VALIDATOR_RECOVERY, classifies quotes using a fresh
        dynamic QuoteValidator instance with established regime-recovery parameters.
        
        Returns:
            If return_classifications is False:
                Tuple: (eligible_bars, excluded_records, session_contribution)
            If return_classifications is True:
                Tuple: (eligible_bars, excluded_records, derived_classifications, session_contribution)
        """
        valid_session_dir = self._validate_session_path(session_dir)
        manifest_file = valid_session_dir / "manifest.json"
        if not manifest_file.exists():
            raise MalformedSessionDataError(f"Session {valid_session_dir.name} lacks 'manifest.json'")

        with open(manifest_file, "r", encoding="utf-8") as f:
            manifest_data = json.load(f)

        session_id = manifest_data.get("session_id", valid_session_dir.name)
        manifest_sha256, quotes_sha256 = self._verify_session_checksums(valid_session_dir, manifest_data)

        # Validate collection boundaries
        raw_start = manifest_data.get("collection_start")
        raw_end = manifest_data.get("collection_end")
        if not raw_start or not raw_end:
            raise MissingSessionBoundaryError(
                f"Session '{session_id}' manifest missing 'collection_start' or 'collection_end'."
            )

        try:
            collection_start = datetime.fromisoformat(raw_start)
            collection_end = datetime.fromisoformat(raw_end)
        except Exception as e:
            raise MissingSessionBoundaryError(f"Invalid timestamp in session '{session_id}' manifest: {e}")

        if collection_end <= collection_start:
            raise MissingSessionBoundaryError(
                f"Session '{session_id}' collection_end ({collection_end}) must be strictly after collection_start ({collection_start})."
            )

        duration_seconds = max(0.0, (collection_end - collection_start).total_seconds())

        # Initialize isolated resampler for this session
        resampler = CausalBarResampler(
            symbol=self.symbol,
            feed_start_time=collection_start,
            quote_gap_threshold_seconds=self.quote_gap_threshold_seconds,
            min_research_coverage_ratio=self.min_research_coverage_ratio,
        )

        # Initialize isolated dynamic validator for this session
        validator: Optional[QuoteValidator] = None
        if self.replay_mode == "DYNAMIC_QUOTE_VALIDATOR_RECOVERY":
            validator = QuoteValidator(**self.validator_config)

        quotes_file = valid_session_dir / "quotes.jsonl"
        total_quotes = 0
        valid_quotes = 0
        rejected_quotes = 0
        persisted_valid = 0
        persisted_quarantined = 0
        persisted_rejected = 0
        replay_valid = 0
        replay_quarantined = 0
        replay_rejected = 0

        excluded_records: List[ExcludedRecord] = []
        derived_classifications: List[DerivedQuoteClassification] = []

        prev_sequence: Optional[int] = None
        prev_provider_ts: Optional[datetime] = None

        if quotes_file.exists() and quotes_file.stat().st_size > 0:
            with open(quotes_file, "r", encoding="utf-8") as f:
                for line_idx, line in enumerate(f, start=1):
                    line_str = line.strip()
                    if not line_str:
                        continue
                    total_quotes += 1

                    try:
                        q_data = json.loads(line_str)
                    except json.JSONDecodeError as e:
                        raise MalformedSessionDataError(
                            f"Malformed JSON in {quotes_file.name} line {line_idx}: {e}"
                        )

                    # 1. Sequence Continuity Checking
                    seq = q_data.get("sequence")
                    if self.strict_sequence_checking and seq is not None:
                        if prev_sequence is not None and seq != prev_sequence + 1:
                            raise QuoteSequenceDiscontinuityError(
                                f"Sequence discontinuity in session '{session_id}' at line {line_idx}: "
                                f"expected {prev_sequence + 1}, got {seq}."
                            )
                        prev_sequence = seq

                    # 2. Timestamp Parsing & Ordering
                    prov_ts_str = q_data.get("provider_timestamp")
                    recv_ts_str = q_data.get("receive_timestamp")
                    if not prov_ts_str or not recv_ts_str:
                        raise MalformedSessionDataError(
                            f"Quote missing timestamps in session '{session_id}' line {line_idx}."
                        )

                    try:
                        prov_dt = datetime.fromisoformat(prov_ts_str)
                        recv_dt = datetime.fromisoformat(recv_ts_str)
                        if prov_dt.tzinfo is None:
                            prov_dt = prov_dt.replace(tzinfo=timezone.utc)
                        if recv_dt.tzinfo is None:
                            recv_dt = recv_dt.replace(tzinfo=timezone.utc)
                    except Exception as e:
                        raise MalformedSessionDataError(
                            f"Invalid quote timestamp format in session '{session_id}' line {line_idx}: {e}"
                        )

                    if self.strict_sequence_checking and prev_provider_ts is not None:
                        if prov_dt < prev_provider_ts:
                            raise OutOfOrderQuoteError(
                                f"Out-of-order quote provider timestamp in session '{session_id}' at line {line_idx}: "
                                f"{prov_dt.isoformat()} < {prev_provider_ts.isoformat()}."
                            )
                    prev_provider_ts = prov_dt

                    # Track original persisted classification status
                    raw_val_status = str(q_data.get("validation_status", "VALID"))
                    raw_anomalies = q_data.get("anomalies", [])
                    if not isinstance(raw_anomalies, list):
                        raw_anomalies = [str(raw_anomalies)]

                    if raw_val_status == "VALID":
                        persisted_valid += 1
                    elif raw_val_status == "QUARANTINED":
                        persisted_quarantined += 1
                    else:
                        persisted_rejected += 1

                    # 3. Symbol Matching
                    q_sym = (q_data.get("instrument") or q_data.get("symbol") or "").upper()
                    if q_sym != self.symbol:
                        rejected_quotes += 1
                        replay_rejected += 1
                        excluded_records.append(
                            ExcludedRecord(
                                record_type="QUOTE",
                                symbol=q_sym or "UNKNOWN",
                                source_session_id=session_id,
                                exclusion_reason=QuoteExclusionReason.REJECTED_NON_MATCHING_SYMBOL.value,
                                details=f"Quote symbol '{q_sym}' does not match requested symbol '{self.symbol}'.",
                                quote_sequence=seq,
                                quote_timestamp=prov_ts_str,
                            )
                        )
                        derived_classifications.append(
                            DerivedQuoteClassification(
                                session_id=session_id,
                                quote_sequence=seq,
                                provider_timestamp=prov_ts_str,
                                persisted_validation_status=raw_val_status,
                                persisted_anomalies=raw_anomalies,
                                effective_status="REJECTED_NON_MATCHING_SYMBOL",
                                effective_reason=f"Quote symbol '{q_sym}' does not match requested symbol '{self.symbol}'.",
                                is_valid=False,
                                is_quarantined=False,
                                regime_shift_detected=False,
                                validator_version=VALIDATOR_VERSION,
                                validator_config_sha256=self.validator_config_sha256,
                                source_manifest_sha256=manifest_sha256,
                                source_quotes_sha256=quotes_sha256,
                            )
                        )
                        continue

                    # 4. Numeric Checks
                    bid = q_data.get("bid")
                    ask = q_data.get("ask")
                    if bid is None or ask is None or not (isinstance(bid, (int, float)) and isinstance(ask, (int, float))):
                        rejected_quotes += 1
                        replay_rejected += 1
                        excluded_records.append(
                            ExcludedRecord(
                                record_type="QUOTE",
                                symbol=self.symbol,
                                source_session_id=session_id,
                                exclusion_reason=QuoteExclusionReason.REJECTED_MALFORMED_QUOTE.value,
                                details=f"Non-numeric bid/ask: bid={bid}, ask={ask}",
                                quote_sequence=seq,
                                quote_timestamp=prov_ts_str,
                            )
                        )
                        derived_classifications.append(
                            DerivedQuoteClassification(
                                session_id=session_id,
                                quote_sequence=seq,
                                provider_timestamp=prov_ts_str,
                                persisted_validation_status=raw_val_status,
                                persisted_anomalies=raw_anomalies,
                                effective_status="STRUCTURALLY_INVALID",
                                effective_reason=f"Non-numeric bid/ask: bid={bid}, ask={ask}",
                                is_valid=False,
                                is_quarantined=False,
                                regime_shift_detected=False,
                                validator_version=VALIDATOR_VERSION,
                                validator_config_sha256=self.validator_config_sha256,
                                source_manifest_sha256=manifest_sha256,
                                source_quotes_sha256=quotes_sha256,
                            )
                        )
                        continue

                    # 5. Construct Normalized Quote Object
                    prov_str = q_data.get("provenance", DataProvenance.LIVE_SOURCE.value)
                    try:
                        provenance = DataProvenance(prov_str)
                    except ValueError:
                        provenance = DataProvenance.LOCAL_SIMULATION

                    quote_obj = ForwardQuote(
                        instrument=self.symbol,
                        provider_symbol=q_data.get("provider_symbol", self.symbol),
                        normalized_symbol=self.symbol,
                        bid=float(bid),
                        ask=float(ask),
                        provider_timestamp=prov_dt,
                        receipt_timestamp=recv_dt,
                        provider_sequence=seq,
                        source_id=q_data.get("source_id", "exness_primary"),
                        source_type=q_data.get("source_type", "EXNESS_WEBSOCKET"),
                        feed_session_id=session_id,
                        provenance=provenance,
                        execution_eligible=bool(q_data.get("is_execution_eligible", True)),
                        data_quality_status=raw_val_status,
                    )

                    # 6. Quote Classification (Dynamic Validator Replay vs Static Filter)
                    if self.replay_mode == "DYNAMIC_QUOTE_VALIDATOR_RECOVERY" and validator is not None:
                        v_res = validator.validate_quote(quote_obj)
                        eff_status = v_res.status.value

                        if v_res.is_valid:
                            valid_quotes += 1
                            replay_valid += 1
                            eff_reason = "ACCEPTED_REGIME_SHIFT" if v_res.regime_shift_detected else "NORMAL_BASELINE"
                            resampler.ingest_quote(quote_obj)
                        elif v_res.is_quarantined:
                            rejected_quotes += 1
                            replay_quarantined += 1
                            eff_reason = "; ".join(v_res.rejection_reasons) or "QUARANTINED_STATISTICAL_SPIKE"
                            excluded_records.append(
                                ExcludedRecord(
                                    record_type="QUOTE",
                                    symbol=self.symbol,
                                    source_session_id=session_id,
                                    exclusion_reason=QuoteExclusionReason.REJECTED_QUARANTINED_QUOTE.value,
                                    details=f"Quote held in dynamic quarantine buffer (status={eff_status}, reason={eff_reason})",
                                    quote_sequence=seq,
                                    quote_timestamp=prov_ts_str,
                                )
                            )
                        else:
                            rejected_quotes += 1
                            replay_rejected += 1
                            eff_reason = "; ".join(v_res.rejection_reasons) or "STRUCTURALLY_INVALID"
                            details_msg = (
                                f"Crossed or non-positive quote: {eff_reason}"
                                if (bid <= 0 or ask <= 0 or bid > ask)
                                else f"Quote structurally rejected: {eff_reason}"
                            )
                            excluded_records.append(
                                ExcludedRecord(
                                    record_type="QUOTE",
                                    symbol=self.symbol,
                                    source_session_id=session_id,
                                    exclusion_reason=QuoteExclusionReason.REJECTED_INVALID_QUOTE.value,
                                    details=details_msg,
                                    quote_sequence=seq,
                                    quote_timestamp=prov_ts_str,
                                )
                            )

                        derived_classifications.append(
                            DerivedQuoteClassification(
                                session_id=session_id,
                                quote_sequence=seq,
                                provider_timestamp=prov_ts_str,
                                persisted_validation_status=raw_val_status,
                                persisted_anomalies=raw_anomalies,
                                effective_status=eff_status,
                                effective_reason=eff_reason,
                                is_valid=v_res.is_valid,
                                is_quarantined=v_res.is_quarantined,
                                regime_shift_detected=v_res.regime_shift_detected,
                                validator_version=VALIDATOR_VERSION,
                                validator_config_sha256=self.validator_config_sha256,
                                source_manifest_sha256=manifest_sha256,
                                source_quotes_sha256=quotes_sha256,
                            )
                        )
                    else:
                        # Static fallback mode using persisted validation status
                        if raw_val_status != "VALID":
                            rejected_quotes += 1
                            if raw_val_status == "QUARANTINED":
                                replay_quarantined += 1
                                reason = QuoteExclusionReason.REJECTED_QUARANTINED_QUOTE.value
                            else:
                                replay_rejected += 1
                                reason = QuoteExclusionReason.REJECTED_INVALID_QUOTE.value
                            excluded_records.append(
                                ExcludedRecord(
                                    record_type="QUOTE",
                                    symbol=self.symbol,
                                    source_session_id=session_id,
                                    exclusion_reason=reason,
                                    details=f"Quote status {raw_val_status}; anomalies: {raw_anomalies}",
                                    quote_sequence=seq,
                                    quote_timestamp=prov_ts_str,
                                )
                            )
                            derived_classifications.append(
                                DerivedQuoteClassification(
                                    session_id=session_id,
                                    quote_sequence=seq,
                                    provider_timestamp=prov_ts_str,
                                    persisted_validation_status=raw_val_status,
                                    persisted_anomalies=raw_anomalies,
                                    effective_status=raw_val_status,
                                    effective_reason="STATIC_PERSISTED_STATUS",
                                    is_valid=False,
                                    is_quarantined=(raw_val_status == "QUARANTINED"),
                                    regime_shift_detected=False,
                                    validator_version="LEGACY",
                                    validator_config_sha256="STATIC",
                                    source_manifest_sha256=manifest_sha256,
                                    source_quotes_sha256=quotes_sha256,
                                )
                            )
                            continue

                        if bid <= 0 or ask <= 0 or bid > ask:
                            rejected_quotes += 1
                            replay_rejected += 1
                            excluded_records.append(
                                ExcludedRecord(
                                    record_type="QUOTE",
                                    symbol=self.symbol,
                                    source_session_id=session_id,
                                    exclusion_reason=QuoteExclusionReason.REJECTED_INVALID_QUOTE.value,
                                    details=f"Crossed or non-positive quote: bid={bid}, ask={ask}",
                                    quote_sequence=seq,
                                    quote_timestamp=prov_ts_str,
                                )
                            )
                            derived_classifications.append(
                                DerivedQuoteClassification(
                                    session_id=session_id,
                                    quote_sequence=seq,
                                    provider_timestamp=prov_ts_str,
                                    persisted_validation_status=raw_val_status,
                                    persisted_anomalies=raw_anomalies,
                                    effective_status="STRUCTURALLY_INVALID",
                                    effective_reason="Crossed or non-positive quote",
                                    is_valid=False,
                                    is_quarantined=False,
                                    regime_shift_detected=False,
                                    validator_version="LEGACY",
                                    validator_config_sha256="STATIC",
                                    source_manifest_sha256=manifest_sha256,
                                    source_quotes_sha256=quotes_sha256,
                                )
                            )
                            continue

                        valid_quotes += 1
                        replay_valid += 1
                        resampler.ingest_quote(quote_obj)
                        derived_classifications.append(
                            DerivedQuoteClassification(
                                session_id=session_id,
                                quote_sequence=seq,
                                provider_timestamp=prov_ts_str,
                                persisted_validation_status=raw_val_status,
                                persisted_anomalies=raw_anomalies,
                                effective_status="VALID",
                                effective_reason="NORMAL_BASELINE",
                                is_valid=True,
                                is_quarantined=False,
                                regime_shift_detected=False,
                                validator_version="LEGACY",
                                validator_config_sha256="STATIC",
                                source_manifest_sha256=manifest_sha256,
                                source_quotes_sha256=quotes_sha256,
                            )
                        )

        # Flush provisional bars at recorded session boundary
        resampler.flush(collection_end)

        # Retrieve finalized bars for requested timeframe
        all_bars = resampler.get_finalized_bars(self.timeframe)

        # For M5 timeframe: collect eligible complete M1 bars to enforce constituent minute completeness
        eligible_m1_map: Dict[datetime, ForwardBar] = {}
        if self.timeframe == "M5":
            all_m1_bars = resampler.get_finalized_bars("M1")
            for m1_b in all_m1_bars:
                m1_b.feed_session_id = session_id
                if (
                    m1_b.quality_classification == BarQualityClassification.COMPLETE
                    and not m1_b.is_partial
                    and m1_b.completeness_ratio >= self.min_research_coverage_ratio
                    and m1_b.gap_count == 0
                    and m1_b.uncovered_gap_seconds == 0.0
                    and m1_b.provenance == DataProvenance.LIVE_SOURCE
                ):
                    eligible_m1_map[m1_b.interval_start] = m1_b

        eligible_bars: List[ForwardBar] = []
        for bar in all_bars:
            # Overwrite bar's feed_session_id with the explicit session_id for complete provenance
            bar.feed_session_id = session_id

            # Evaluate research eligibility using authoritative Phase 10.2 model invariants
            is_eligible = (
                bar.quality_classification == BarQualityClassification.COMPLETE
                and not bar.is_partial
                and bar.completeness_ratio >= self.min_research_coverage_ratio
                and bar.gap_count == 0
                and bar.uncovered_gap_seconds == 0.0
                and bar.provenance == DataProvenance.LIVE_SOURCE
            )

            # Enforce Phase 14.0 Step 3 for M5: M5 bar must consist strictly of 5 consecutive eligible complete M1 intervals
            constituent_m1_missing = False
            constituent_starts: List[datetime] = []
            if self.timeframe == "M5":
                constituent_starts = [
                    bar.interval_start + timedelta(minutes=i) for i in range(5)
                ]
                has_all_five = all(ts in eligible_m1_map for ts in constituent_starts)
                if not has_all_five:
                    is_eligible = False
                    constituent_m1_missing = True
                elif is_eligible:
                    # Enforce that constituent M1 bars OHLC and volume match perfectly
                    constituents = [eligible_m1_map[ts] for ts in constituent_starts]
                    bar.bid_open = constituents[0].bid_open
                    bar.bid_high = max(c.bid_high for c in constituents)
                    bar.bid_low = min(c.bid_low for c in constituents)
                    bar.bid_close = constituents[4].bid_close
                    bar.ask_open = constituents[0].ask_open
                    bar.ask_high = max(c.ask_high for c in constituents)
                    bar.ask_low = min(c.ask_low for c in constituents)
                    bar.ask_close = constituents[4].ask_close
                    bar.open = (constituents[0].bid_open + constituents[0].ask_open) / 2.0
                    bar.high = max(c.high for c in constituents)
                    bar.low = min(c.low for c in constituents)
                    bar.close = (constituents[4].bid_close + constituents[4].ask_close) / 2.0
                    bar.tick_count = sum(c.tick_count for c in constituents)
                    bar.tick_volume = sum(c.tick_volume for c in constituents)
                    bar.first_observation_timestamp = constituents[0].first_observation_timestamp
                    bar.last_observation_timestamp = constituents[4].last_observation_timestamp

            if is_eligible:
                eligible_bars.append(bar)
            else:
                # Classify explicit rejection reason
                if bar.provenance != DataProvenance.LIVE_SOURCE:
                    reason_code = BarExclusionReason.REJECTED_NON_GENUINE_PROVENANCE.value
                    details = f"Non-genuine provenance: {bar.provenance.value if hasattr(bar.provenance, 'value') else bar.provenance}"
                elif bar.quality_classification == BarQualityClassification.INITIAL_PARTIAL:
                    reason_code = BarExclusionReason.REJECTED_INITIAL_PARTIAL.value
                    details = f"Bar began mid-interval at feed start (ratio={bar.completeness_ratio:.3f})"
                elif bar.quality_classification == BarQualityClassification.TRAILING_PARTIAL:
                    reason_code = BarExclusionReason.REJECTED_TRAILING_PARTIAL.value
                    details = f"Bar terminated mid-interval at session shutdown (ratio={bar.completeness_ratio:.3f})"
                elif bar.quality_classification == BarQualityClassification.INTERNAL_GAP or bar.gap_count > 0:
                    reason_code = BarExclusionReason.REJECTED_INTERNAL_GAP.value
                    details = f"Internal gap or quote silence detected (gaps={bar.gap_count}, uncovered_sec={bar.uncovered_gap_seconds})"
                elif bar.quality_classification == BarQualityClassification.DISCONNECTED:
                    reason_code = BarExclusionReason.REJECTED_DISCONNECTED.value
                    details = f"Feed disconnect overlapped bar interval (gaps={bar.gap_count})"
                elif constituent_m1_missing:
                    reason_code = BarExclusionReason.REJECTED_CONSTITUENT_MINUTE_MISSING.value
                    missing_mins = [ts.strftime('%H:%M') for ts in constituent_starts if ts not in eligible_m1_map]
                    details = f"M5 candidate bar missing complete constituent M1 interval(s): {missing_mins}"
                else:
                    reason_code = BarExclusionReason.REJECTED_INSUFFICIENT_COVERAGE.value
                    details = f"Completeness ratio {bar.completeness_ratio:.3f} < threshold {self.min_research_coverage_ratio}"

                excluded_records.append(
                    ExcludedRecord(
                        record_type="BAR",
                        symbol=bar.symbol,
                        timeframe=bar.timeframe,
                        interval_start=bar.interval_start.isoformat(),
                        interval_end=bar.interval_end.isoformat(),
                        source_session_id=session_id,
                        exclusion_reason=reason_code,
                        quality_classification=bar.quality_classification.value,
                        is_partial=bar.is_partial,
                        completeness_ratio=bar.completeness_ratio,
                        gap_count=bar.gap_count,
                        uncovered_gap_seconds=bar.uncovered_gap_seconds,
                        details=details,
                    )
                )

        # Calculate relative path to repository root
        try:
            session_rel_path = str(valid_session_dir.relative_to(Path.cwd()))
        except ValueError:
            session_rel_path = str(valid_session_dir)

        contribution = SourceSessionContribution(
            session_id=session_id,
            session_path=session_rel_path,
            manifest_sha256=manifest_sha256,
            quotes_sha256=quotes_sha256,
            collection_start=collection_start.isoformat(),
            collection_end=collection_end.isoformat(),
            duration_seconds=round(duration_seconds, 3),
            total_quotes=total_quotes,
            valid_quotes=valid_quotes,
            rejected_quotes=rejected_quotes,
            bars_evaluated=len(all_bars),
            bars_eligible=len(eligible_bars),
            bars_rejected=len(all_bars) - len(eligible_bars),
            persisted_valid_quotes=persisted_valid,
            persisted_quarantined_quotes=persisted_quarantined,
            persisted_rejected_quotes=persisted_rejected,
            replay_valid_quotes=replay_valid,
            replay_quarantined_quotes=replay_quarantined,
            replay_rejected_quotes=replay_rejected,
        )

        self.last_derived_classifications = derived_classifications
        if return_classifications:
            return eligible_bars, excluded_records, derived_classifications, contribution
        return eligible_bars, excluded_records, contribution

    def _compute_deterministic_dataset_id(
        self,
        session_contributions: List[SourceSessionContribution],
    ) -> str:
        """Derive unique, deterministic dataset identity from inputs and configuration."""
        canonical_sessions = sorted([
            {
                "session_id": s.session_id,
                "manifest_sha256": s.manifest_sha256,
                "quotes_sha256": s.quotes_sha256,
            }
            for s in session_contributions
        ], key=lambda x: x["session_id"])

        fingerprint_dict = {
            "builder_version": BUILDER_VERSION,
            "schema_version": SCHEMA_VERSION,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "build_source": self.build_source,
            "min_research_coverage_ratio": self.min_research_coverage_ratio,
            "quote_gap_threshold_seconds": self.quote_gap_threshold_seconds,
            "sessions": canonical_sessions,
        }
        raw_json = json.dumps(fingerprint_dict, sort_keys=True, separators=(",", ":"))
        fingerprint_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
        return f"ds_{self.symbol.lower()}_{self.timeframe.lower()}_{fingerprint_hash[:16]}"

    def build_dataset(
        self,
        session_dirs: List[Path],
        output_dir: Optional[Path] = None,
    ) -> Tuple[Path, DatasetManifest]:
        """
        Execute deterministic dataset construction from the specified session directories.
        
        Returns:
            Tuple[Path, DatasetManifest]: (Path to published dataset directory, Cryptographic manifest)
        """
        if not session_dirs:
            raise ValueError("session_dirs list must contain at least one valid session directory.")

        logger.info(f"Starting Phase 10.3 research dataset build for {self.symbol} {self.timeframe}...")

        # 1. Deterministic session ordering: sort by string path representation
        sorted_session_dirs = sorted([Path(p) for p in session_dirs], key=lambda p: str(p.resolve()))

        all_eligible_bars: List[ForwardBar] = []
        all_exclusions: List[ExcludedRecord] = []
        all_derived_classifications: List[DerivedQuoteClassification] = []
        session_contributions: List[SourceSessionContribution] = []

        seen_intervals: Dict[Tuple[str, str, datetime], str] = {}

        # 2. Replay each session independently
        for sdir in sorted_session_dirs:
            bars, exclusions, derived_class, contrib = self.replay_session(sdir, return_classifications=True)

            # Check cross-session interval conflicts among candidate eligible bars
            for b in bars:
                key = (b.symbol, b.timeframe, b.interval_start)
                if key in seen_intervals:
                    prior_session = seen_intervals[key]
                    raise DuplicateIntervalError(
                        f"DUPLICATE INTERVAL DETECTED: {b.symbol} {b.timeframe} at {b.interval_start.isoformat()} "
                        f"was produced by session '{prior_session}' and session '{contrib.session_id}'. "
                        f"Overlapping session intervals are strictly prohibited."
                    )
                seen_intervals[key] = contrib.session_id

            all_eligible_bars.extend(bars)
            all_exclusions.extend(exclusions)
            all_derived_classifications.extend(derived_class)
            session_contributions.append(contrib)

        # 3. Deterministic chronological sort of eligible bars
        all_eligible_bars.sort(key=lambda b: b.interval_start)

        # 4. Compute temporal gaps between consecutive sessions
        sorted_by_start = sorted(
            session_contributions,
            key=lambda c: datetime.fromisoformat(c.collection_start)
        )
        session_gaps: List[SessionGapRecord] = []
        for i in range(len(sorted_by_start) - 1):
            s_curr = sorted_by_start[i]
            s_next = sorted_by_start[i + 1]
            t_curr_end = datetime.fromisoformat(s_curr.collection_end)
            t_next_start = datetime.fromisoformat(s_next.collection_start)
            gap_sec = (t_next_start - t_curr_end).total_seconds()
            if gap_sec > 0:
                session_gaps.append(
                    SessionGapRecord(
                        prior_session_id=s_curr.session_id,
                        next_session_id=s_next.session_id,
                        prior_session_end=s_curr.collection_end,
                        next_session_start=s_next.collection_start,
                        gap_seconds=round(gap_sec, 3),
                    )
                )

        # 5. Compute Dataset Identity and Destination Paths
        dataset_id = self._compute_deterministic_dataset_id(session_contributions)
        target_dir = Path(output_dir).resolve() if output_dir else (self.output_base_dir / dataset_id).resolve()

        if target_dir.exists():
            raise DatasetAlreadyExistsError(
                f"Dataset directory '{target_dir}' already exists. Overwriting published datasets is prohibited."
            )

        # Ensure parent directory is writable to allow staging directory creation
        if target_dir.parent.exists() and not os.access(target_dir.parent, os.W_OK):
            try:
                os.chmod(target_dir.parent, 0o755)
            except Exception as e:
                logger.warning(f"Could not adjust parent directory permissions: {e}")

        # Staging directory on the same parent filesystem for atomic rename
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        staging_dir = target_dir.parent / f".tmp_{dataset_id}_{uuid.uuid4().hex[:8]}"
        staging_dir.mkdir(parents=True, exist_ok=False)

        try:
            # 6. Serialize dataset.parquet
            parquet_path = staging_dir / "dataset.parquet"
            if all_eligible_bars:
                arrays = [
                    pa.array([b.symbol for b in all_eligible_bars], type=pa.string()),
                    pa.array([b.timeframe for b in all_eligible_bars], type=pa.string()),
                    pa.array([b.interval_start for b in all_eligible_bars], type=pa.timestamp("us", tz="UTC")),
                    pa.array([b.interval_end for b in all_eligible_bars], type=pa.timestamp("us", tz="UTC")),
                    pa.array([b.first_observation_timestamp for b in all_eligible_bars], type=pa.timestamp("us", tz="UTC")),
                    pa.array([b.last_observation_timestamp for b in all_eligible_bars], type=pa.timestamp("us", tz="UTC")),
                    pa.array([b.bid_open for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.bid_high for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.bid_low for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.bid_close for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.ask_open for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.ask_high for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.ask_low for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.ask_close for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.open for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.high for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.low for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.close for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.tick_count for b in all_eligible_bars], type=pa.int32()),
                    pa.array([b.tick_volume for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.provenance.value if hasattr(b.provenance, 'value') else str(b.provenance) for b in all_eligible_bars], type=pa.string()),
                    pa.array([b.feed_session_id for b in all_eligible_bars], type=pa.string()),
                    pa.array([b.quality_classification.value if hasattr(b.quality_classification, 'value') else str(b.quality_classification) for b in all_eligible_bars], type=pa.string()),
                    pa.array([b.is_partial for b in all_eligible_bars], type=pa.bool_()),
                    pa.array([b.expected_duration_seconds for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.observed_duration_seconds for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.completeness_ratio for b in all_eligible_bars], type=pa.float64()),
                    pa.array([b.is_research_eligible for b in all_eligible_bars], type=pa.bool_()),
                    pa.array([b.gap_count for b in all_eligible_bars], type=pa.int32()),
                    pa.array([b.uncovered_gap_seconds for b in all_eligible_bars], type=pa.float64()),
                ]
                arrow_table = pa.Table.from_arrays(arrays, schema=RESEARCH_DATASET_ARROW_SCHEMA)
            else:
                empty_arrays = [pa.array([], type=f.type) for f in RESEARCH_DATASET_ARROW_SCHEMA]
                arrow_table = pa.Table.from_arrays(empty_arrays, schema=RESEARCH_DATASET_ARROW_SCHEMA)

            # Write Parquet with explicit deterministic settings
            pq.write_table(
                arrow_table,
                parquet_path,
                compression="snappy",
                use_dictionary=False,
                write_statistics=True,
                version="2.6",
            )
            dataset_sha256 = compute_file_sha256(parquet_path)
            dataset_size_bytes = parquet_path.stat().st_size

            # 7. Serialize exclusions.jsonl
            exclusions_path = staging_dir / "exclusions.jsonl"
            with open(exclusions_path, "w", encoding="utf-8") as f:
                for exc in all_exclusions:
                    f.write(json.dumps(exc.to_dict()) + "\n")
            exclusions_sha256 = compute_file_sha256(exclusions_path)
            exclusions_size_bytes = exclusions_path.stat().st_size

            # 7b. Serialize derived_classifications.jsonl
            derived_path = staging_dir / "derived_classifications.jsonl"
            with open(derived_path, "w", encoding="utf-8") as f:
                for d_rec in all_derived_classifications:
                    f.write(json.dumps(d_rec.to_dict()) + "\n")
            derived_sha256 = compute_file_sha256(derived_path)
            derived_size_bytes = derived_path.stat().st_size

            # 8. Compute quality and exclusion summaries
            quality_counts: Dict[str, int] = {k.value: 0 for k in BarQualityClassification}
            for b in all_eligible_bars:
                qc_str = b.quality_classification.value
                quality_counts[qc_str] = quality_counts.get(qc_str, 0) + 1

            exclusion_counts: Dict[str, int] = {}
            for exc in all_exclusions:
                code = exc.exclusion_reason
                exclusion_counts[code] = exclusion_counts.get(code, 0) + 1
                if exc.record_type == "BAR" and exc.quality_classification:
                    qc_str = exc.quality_classification
                    quality_counts[qc_str] = quality_counts.get(qc_str, 0) + 1

            quote_summary = {
                "total_quotes": sum(s.total_quotes for s in session_contributions),
                "valid_quotes": sum(s.valid_quotes for s in session_contributions),
                "rejected_quotes": sum(s.rejected_quotes for s in session_contributions),
            }

            effective_quote_summary = {
                "total_quotes": sum(s.total_quotes for s in session_contributions),
                "valid_quotes": sum(s.replay_valid_quotes if s.replay_valid_quotes is not None else s.valid_quotes for s in session_contributions),
                "quarantined_quotes": sum(s.replay_quarantined_quotes if s.replay_quarantined_quotes is not None else 0 for s in session_contributions),
                "rejected_quotes": sum(s.replay_rejected_quotes if s.replay_rejected_quotes is not None else 0 for s in session_contributions),
            }

            persisted_quote_summary = {
                "total_quotes": sum(s.total_quotes for s in session_contributions),
                "valid_quotes": sum(s.persisted_valid_quotes if s.persisted_valid_quotes is not None else 0 for s in session_contributions),
                "quarantined_quotes": sum(s.persisted_quarantined_quotes if s.persisted_quarantined_quotes is not None else 0 for s in session_contributions),
                "rejected_quotes": sum(s.persisted_rejected_quotes if s.persisted_rejected_quotes is not None else 0 for s in session_contributions),
            }

            # Calculate spans and active coverage
            start_iso = all_eligible_bars[0].interval_start.isoformat() if all_eligible_bars else None
            end_iso = all_eligible_bars[-1].interval_end.isoformat() if all_eligible_bars else None
            coverage_span_sec = (
                max(0.0, (all_eligible_bars[-1].interval_end - all_eligible_bars[0].interval_start).total_seconds())
                if all_eligible_bars
                else 0.0
            )
            active_market_sec = sum(b.expected_duration_seconds for b in all_eligible_bars)

            total_bars_eval = sum(s.bars_evaluated for s in session_contributions)
            eligible_count = len(all_eligible_bars)
            rejected_count = total_bars_eval - eligible_count

            # Assemble configuration dictionary and cryptographic digests
            builder_config = {
                "min_research_coverage_ratio": self.min_research_coverage_ratio,
                "quote_gap_threshold_seconds": self.quote_gap_threshold_seconds,
                "strict_sequence_checking": self.strict_sequence_checking,
                "replay_mode": self.replay_mode,
            }
            builder_config_sha256 = compute_config_sha256(builder_config)

            # 9. Assemble Manifest
            manifest = DatasetManifest(
                dataset_id=dataset_id,
                dataset_version=self.dataset_version,
                builder_version=BUILDER_VERSION,
                schema_version=SCHEMA_VERSION,
                symbol=self.symbol,
                timeframe=self.timeframe,
                timezone="UTC",
                display_timezone=self.display_timezone,
                build_source=self.build_source,
                builder_commit=self.builder_commit,
                dirty_tree=self.dirty_tree,
                source_bundle_sha256=self.source_bundle_sha256,
                validator_config_sha256=self.validator_config_sha256,
                builder_config_sha256=builder_config_sha256,
                replay_mode=self.replay_mode,
                confirmatory_evaluation_eligible=self.confirmatory_evaluation_eligible,
                research_classification=self.research_classification,
                signature=None,
                dataset_file="dataset.parquet",
                dataset_sha256=dataset_sha256,
                dataset_size_bytes=dataset_size_bytes,
                exclusions_file="exclusions.jsonl",
                exclusions_sha256=exclusions_sha256,
                exclusions_size_bytes=exclusions_size_bytes,
                derived_classifications_file="derived_classifications.jsonl",
                derived_classifications_sha256=derived_sha256,
                derived_classifications_size_bytes=derived_size_bytes,
                total_bars_evaluated=total_bars_eval,
                eligible_bars_retained=eligible_count,
                rejected_bars_count=rejected_count,
                start_interval_start_utc=start_iso,
                end_interval_end_utc=end_iso,
                coverage_span_seconds=coverage_span_sec,
                active_market_seconds=active_market_sec,
                quality_summary=quality_counts,
                exclusion_summary=exclusion_counts,
                quote_summary=quote_summary,
                effective_quote_summary=effective_quote_summary,
                persisted_quote_summary=persisted_quote_summary,
                source_sessions=session_contributions,
                gaps_between_sessions=session_gaps,
                configuration=builder_config,
                dependency_versions={
                    "pyarrow": pa.__version__,
                    "python": sys.version.split()[0],
                },
                created_at_utc=datetime.now(timezone.utc).isoformat(),
            )

            manifest_path = staging_dir / "manifest.json"
            with open(manifest_path, "w", encoding="utf-8") as f:
                f.write(manifest.to_json(indent=2))

            # 10. Write manifest.sha256 sidecar
            manifest_sha256 = compute_file_sha256(manifest_path)
            manifest.manifest_sha256 = manifest_sha256
            manifest_sidecar_path = staging_dir / "manifest.sha256"
            with open(manifest_sidecar_path, "w", encoding="utf-8") as f:
                f.write(f"{manifest_sha256}  manifest.json\n")

            # 11. Atomic directory publication via rename
            os.replace(str(staging_dir), str(target_dir))
            logger.info(f"Published dataset atomically to '{target_dir}'.")

            # 12. Enforce read-only POSIX protection against accidental modification
            for item in target_dir.iterdir():
                if item.is_file():
                    try:
                        os.chmod(item, 0o444)
                    except Exception as e:
                        logger.warning(f"Failed to set read-only on {item}: {e}")
            try:
                os.chmod(target_dir, 0o555)
            except Exception as e:
                logger.warning(f"Failed to set read-only on {target_dir}: {e}")

            return target_dir, manifest

        except Exception as e:
            # Cleanup staging directory on any failure
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            logger.error(f"Dataset build failed; cleaned up staging directory {staging_dir}: {e}")
            raise


class DatasetVerifier:
    """
    Stateless cryptographic and structural integrity validator for published research datasets.
    """

    @staticmethod
    def verify(dataset_dir: Path, strict: bool = True) -> VerificationResult:
        """
        Verify the integrity of a published dataset directory against its manifest and checksums.
        
        Args:
            dataset_dir: Path to published dataset artifact directory.
            strict: If True, raises IntegrityVerificationError on failure; else returns report.
        """
        target_dir = Path(dataset_dir).resolve()
        errors: List[str] = []

        if not target_dir.exists() or not target_dir.is_dir():
            msg = f"Dataset path '{target_dir}' does not exist or is not a directory."
            if strict:
                raise IntegrityVerificationError(msg)
            return VerificationResult(
                is_valid=False, dataset_id="", dataset_path=str(target_dir),
                manifest_verified=False, parquet_verified=False, exclusions_verified=False,
                row_count=0, schema_verified=False, monotonicity_verified=False,
                eligibility_verified=False, details=msg, errors=[msg]
            )

        manifest_file = target_dir / "manifest.json"
        manifest_sidecar = target_dir / "manifest.sha256"
        parquet_file = target_dir / "dataset.parquet"
        exclusions_file = target_dir / "exclusions.jsonl"

        # Check file existence
        for f in (manifest_file, manifest_sidecar, parquet_file, exclusions_file):
            if not f.exists():
                errors.append(f"Missing required artifact file: {f.name}")

        if errors:
            if strict:
                raise IntegrityVerificationError("; ".join(errors))
            return VerificationResult(
                is_valid=False, dataset_id="", dataset_path=str(target_dir),
                manifest_verified=False, parquet_verified=False, exclusions_verified=False,
                row_count=0, schema_verified=False, monotonicity_verified=False,
                eligibility_verified=False, details="Missing files", errors=errors
            )

        # 1. Verify manifest.sha256 sidecar
        manifest_verified = False
        try:
            actual_manifest_hash = compute_file_sha256(manifest_file)
            sidecar_content = manifest_sidecar.read_text(encoding="utf-8").strip()
            # Support both "<hash>  manifest.json" and bare "<hash>"
            expected_manifest_hash = sidecar_content.split()[0]
            if actual_manifest_hash != expected_manifest_hash:
                errors.append(
                    f"MANIFEST CHECKSUM MISMATCH: actual {actual_manifest_hash} != sidecar {expected_manifest_hash}"
                )
            else:
                manifest_verified = True
        except Exception as e:
            errors.append(f"Error verifying manifest sidecar: {e}")

        # Load manifest
        try:
            with open(manifest_file, "r", encoding="utf-8") as f:
                manifest_data = json.load(f)
            manifest = DatasetManifest.from_dict(manifest_data)
        except Exception as e:
            errors.append(f"Failed to parse manifest.json: {e}")
            if strict:
                raise IntegrityVerificationError("; ".join(errors))
            return VerificationResult(
                is_valid=False, dataset_id="", dataset_path=str(target_dir),
                manifest_verified=manifest_verified, parquet_verified=False, exclusions_verified=False,
                row_count=0, schema_verified=False, monotonicity_verified=False,
                eligibility_verified=False, details="Corrupted manifest", errors=errors
            )

        # 2. Verify dataset.parquet checksum
        parquet_verified = False
        try:
            actual_parquet_hash = compute_file_sha256(parquet_file)
            if actual_parquet_hash != manifest.dataset_sha256:
                errors.append(
                    f"DATASET PARQUET CHECKSUM MISMATCH: actual {actual_parquet_hash} != manifest {manifest.dataset_sha256}"
                )
            else:
                parquet_verified = True
        except Exception as e:
            errors.append(f"Error checking parquet checksum: {e}")

        # 3. Verify exclusions.jsonl checksum
        exclusions_verified = False
        try:
            actual_exc_hash = compute_file_sha256(exclusions_file)
            if actual_exc_hash != manifest.exclusions_sha256:
                errors.append(
                    f"EXCLUSIONS CHECKSUM MISMATCH: actual {actual_exc_hash} != manifest {manifest.exclusions_sha256}"
                )
            else:
                exclusions_verified = True
        except Exception as e:
            errors.append(f"Error checking exclusions checksum: {e}")

        # 3b. Verify derived_classifications.jsonl checksum if declared in manifest
        if manifest.derived_classifications_file and manifest.derived_classifications_sha256:
            derived_file = target_dir / manifest.derived_classifications_file
            if not derived_file.exists():
                errors.append(f"Missing declared derived classifications file: {manifest.derived_classifications_file}")
            else:
                try:
                    actual_der_hash = compute_file_sha256(derived_file)
                    if actual_der_hash != manifest.derived_classifications_sha256:
                        errors.append(
                            f"DERIVED CLASSIFICATIONS CHECKSUM MISMATCH: actual {actual_der_hash} != manifest {manifest.derived_classifications_sha256}"
                        )
                except Exception as e:
                    errors.append(f"Error checking derived classifications checksum: {e}")

        # 4. Parquet Content, Schema, and Invariant Verification
        schema_verified = False
        monotonicity_verified = False
        eligibility_verified = False
        row_count = 0

        try:
            table = pq.read_table(parquet_file)
            row_count = table.num_rows

            if row_count != manifest.eligible_bars_retained:
                errors.append(
                    f"ROW COUNT MISMATCH: parquet has {row_count} rows, manifest claims {manifest.eligible_bars_retained}"
                )

            # Check schema field names and types
            schema_names = table.column_names
            expected_names = RESEARCH_DATASET_ARROW_SCHEMA.names
            if schema_names != expected_names:
                errors.append(f"SCHEMA COLUMN MISMATCH: {schema_names} != {expected_names}")
            else:
                schema_verified = True

            # Invariant checks across rows
            if row_count > 0:
                pydict = table.to_pydict()
                starts = pydict["interval_start"]
                ends = pydict["interval_end"]
                qcs = pydict["quality_classification"]
                partials = pydict["is_partial"]
                ratios = pydict["completeness_ratio"]
                eligibles = pydict["is_research_eligible"]
                gaps = pydict["gap_count"]
                gap_secs = pydict["uncovered_gap_seconds"]
                provenances = pydict["provenance"]

                # Monotonicity
                mono_ok = True
                for i in range(1, len(starts)):
                    if starts[i] <= starts[i - 1]:
                        mono_ok = False
                        errors.append(
                            f"MONOTONICITY VIOLATION at row {i}: {starts[i]} <= {starts[i-1]}"
                        )
                        break
                monotonicity_verified = mono_ok

                # Research eligibility invariants
                elig_ok = True
                for i in range(len(starts)):
                    # Check timezone
                    if starts[i].tzinfo is None or ends[i].tzinfo is None:
                        elig_ok = False
                        errors.append(f"TIMEZONE VIOLATION at row {i}: interval timestamp missing UTC tzinfo.")
                        break

                    if (
                        qcs[i] != BarQualityClassification.COMPLETE.value
                        or partials[i] is not False
                        or ratios[i] < 0.95
                        or gaps[i] != 0
                        or gap_secs[i] != 0.0
                        or eligibles[i] is not True
                        or provenances[i] != DataProvenance.LIVE_SOURCE.value
                    ):
                        elig_ok = False
                        errors.append(
                            f"RESEARCH ELIGIBILITY INVARIANT VIOLATION at row {i}: "
                            f"qc={qcs[i]}, partial={partials[i]}, ratio={ratios[i]}, "
                            f"gaps={gaps[i]}, gap_sec={gap_secs[i]}, eligible={eligibles[i]}, "
                            f"provenance={provenances[i]}"
                        )
                        break
                eligibility_verified = elig_ok
            else:
                monotonicity_verified = True
                eligibility_verified = True

        except Exception as e:
            errors.append(f"Error reading and verifying Parquet table: {e}")

        is_valid = len(errors) == 0
        details = "Integrity verification passed." if is_valid else f"Verification failed with {len(errors)} error(s)."

        if not is_valid and strict:
            raise IntegrityVerificationError("; ".join(errors))

        return VerificationResult(
            is_valid=is_valid,
            dataset_id=manifest.dataset_id,
            dataset_path=str(target_dir),
            manifest_verified=manifest_verified,
            parquet_verified=parquet_verified,
            exclusions_verified=exclusions_verified,
            row_count=row_count,
            schema_verified=schema_verified,
            monotonicity_verified=monotonicity_verified,
            eligibility_verified=eligibility_verified,
            details=details,
            errors=errors,
        )
