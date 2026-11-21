"""
Phase 10.3: Research Dataset Schemas, Taxonomies, and Manifest Definitions.
Defines explicit PyArrow schema for research datasets, exclusion codes,
cryptographic manifest models, verification results, and domain exceptions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import hmac
import json
from pathlib import Path
import secrets
from typing import Any, Dict, List, Optional

import pyarrow as pa

SCHEMA_VERSION: str = "1.0.0"


# ---------------------------------------------------------------------------
# Authoritative Exclusion Reason Taxonomy
# ---------------------------------------------------------------------------

class BarExclusionReason(str, Enum):
    """Authoritative taxonomy for excluded candidate bars."""
    REJECTED_INITIAL_PARTIAL = "REJECTED_INITIAL_PARTIAL"
    REJECTED_TRAILING_PARTIAL = "REJECTED_TRAILING_PARTIAL"
    REJECTED_INTERNAL_GAP = "REJECTED_INTERNAL_GAP"
    REJECTED_DISCONNECTED = "REJECTED_DISCONNECTED"
    REJECTED_INSUFFICIENT_COVERAGE = "REJECTED_INSUFFICIENT_COVERAGE"
    REJECTED_UNMEASURED_LEGACY_COVERAGE = "REJECTED_UNMEASURED_LEGACY_COVERAGE"
    REJECTED_NON_GENUINE_PROVENANCE = "REJECTED_NON_GENUINE_PROVENANCE"
    REJECTED_DUPLICATE_INTERVAL = "REJECTED_DUPLICATE_INTERVAL"
    REJECTED_TIMESTAMP_CONFLICT = "REJECTED_TIMESTAMP_CONFLICT"
    REJECTED_MALFORMED_RECORD = "REJECTED_MALFORMED_RECORD"
    REJECTED_CONSTITUENT_MINUTE_MISSING = "REJECTED_CONSTITUENT_MINUTE_MISSING"


class QuoteExclusionReason(str, Enum):
    """Authoritative taxonomy for excluded/quarantined quotes during session replay."""
    REJECTED_INVALID_QUOTE = "REJECTED_INVALID_QUOTE"
    REJECTED_QUARANTINED_QUOTE = "REJECTED_QUARANTINED_QUOTE"
    REJECTED_NON_MATCHING_SYMBOL = "REJECTED_NON_MATCHING_SYMBOL"
    REJECTED_MALFORMED_QUOTE = "REJECTED_MALFORMED_QUOTE"


class BuildSourceMode(str, Enum):
    """Supported dataset construction source modes."""
    RECONSTRUCTED_FROM_QUOTES = "RECONSTRUCTED_FROM_QUOTES"


# ---------------------------------------------------------------------------
# PyArrow Research Dataset Schema
# ---------------------------------------------------------------------------

RESEARCH_DATASET_ARROW_SCHEMA = pa.schema([
    pa.field("symbol", pa.string(), nullable=False),
    pa.field("timeframe", pa.string(), nullable=False),
    pa.field("interval_start", pa.timestamp("us", tz="UTC"), nullable=False),
    pa.field("interval_end", pa.timestamp("us", tz="UTC"), nullable=False),
    pa.field("first_observation_timestamp", pa.timestamp("us", tz="UTC"), nullable=False),
    pa.field("last_observation_timestamp", pa.timestamp("us", tz="UTC"), nullable=False),
    pa.field("bid_open", pa.float64(), nullable=False),
    pa.field("bid_high", pa.float64(), nullable=False),
    pa.field("bid_low", pa.float64(), nullable=False),
    pa.field("bid_close", pa.float64(), nullable=False),
    pa.field("ask_open", pa.float64(), nullable=False),
    pa.field("ask_high", pa.float64(), nullable=False),
    pa.field("ask_low", pa.float64(), nullable=False),
    pa.field("ask_close", pa.float64(), nullable=False),
    pa.field("open", pa.float64(), nullable=False),
    pa.field("high", pa.float64(), nullable=False),
    pa.field("low", pa.float64(), nullable=False),
    pa.field("close", pa.float64(), nullable=False),
    pa.field("tick_count", pa.int32(), nullable=False),
    pa.field("tick_volume", pa.float64(), nullable=False),
    pa.field("provenance", pa.string(), nullable=False),
    pa.field("source_session_id", pa.string(), nullable=False),
    pa.field("quality_classification", pa.string(), nullable=False),
    pa.field("is_partial", pa.bool_(), nullable=False),
    pa.field("expected_duration_seconds", pa.float64(), nullable=False),
    pa.field("observed_duration_seconds", pa.float64(), nullable=False),
    pa.field("completeness_ratio", pa.float64(), nullable=False),
    pa.field("is_research_eligible", pa.bool_(), nullable=False),
    pa.field("gap_count", pa.int32(), nullable=False),
    pa.field("uncovered_gap_seconds", pa.float64(), nullable=False),
])


# ---------------------------------------------------------------------------
# Audit & Exclusion Records
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ExcludedRecord:
    """Audit record capturing an excluded bar or rejected quote during dataset construction."""
    record_type: str  # "BAR" or "QUOTE"
    symbol: str
    source_session_id: str
    exclusion_reason: str
    details: str
    timeframe: Optional[str] = None
    interval_start: Optional[str] = None
    interval_end: Optional[str] = None
    quality_classification: Optional[str] = None
    is_partial: Optional[bool] = None
    completeness_ratio: Optional[float] = None
    gap_count: Optional[int] = None
    uncovered_gap_seconds: Optional[float] = None
    quote_sequence: Optional[int] = None
    quote_timestamp: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "record_type": self.record_type,
            "symbol": self.symbol,
            "source_session_id": self.source_session_id,
            "exclusion_reason": self.exclusion_reason,
            "details": self.details,
        }
        if self.timeframe is not None:
            d["timeframe"] = self.timeframe
        if self.interval_start is not None:
            d["interval_start"] = self.interval_start
        if self.interval_end is not None:
            d["interval_end"] = self.interval_end
        if self.quality_classification is not None:
            d["quality_classification"] = self.quality_classification
        if self.is_partial is not None:
            d["is_partial"] = self.is_partial
        if self.completeness_ratio is not None:
            d["completeness_ratio"] = self.completeness_ratio
        if self.gap_count is not None:
            d["gap_count"] = self.gap_count
        if self.uncovered_gap_seconds is not None:
            d["uncovered_gap_seconds"] = self.uncovered_gap_seconds
        if self.quote_sequence is not None:
            d["quote_sequence"] = self.quote_sequence
        if self.quote_timestamp is not None:
            d["quote_timestamp"] = self.quote_timestamp
        return d


@dataclass(frozen=True)
class DerivedQuoteClassification:
    """Audit record capturing the dynamic replay classification decision for an individual quote."""
    session_id: str
    quote_sequence: Optional[int]
    provider_timestamp: str
    persisted_validation_status: str
    persisted_anomalies: List[str]
    effective_status: str  # "VALID", "QUARANTINED", "STRUCTURALLY_INVALID"
    effective_reason: str
    is_valid: bool
    is_quarantined: bool
    regime_shift_detected: bool
    validator_version: str
    validator_config_sha256: str
    source_manifest_sha256: str
    source_quotes_sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SourceSessionContribution:
    """Provenance audit metadata for an individual source session."""
    session_id: str
    session_path: str
    manifest_sha256: str
    quotes_sha256: str
    collection_start: str
    collection_end: str
    duration_seconds: float
    total_quotes: int
    valid_quotes: int
    rejected_quotes: int
    bars_evaluated: int
    bars_eligible: int
    bars_rejected: int
    persisted_valid_quotes: Optional[int] = None
    persisted_quarantined_quotes: Optional[int] = None
    persisted_rejected_quotes: Optional[int] = None
    replay_valid_quotes: Optional[int] = None
    replay_quarantined_quotes: Optional[int] = None
    replay_rejected_quotes: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None}


@dataclass(frozen=True)
class SessionGapRecord:
    """Documents a temporal gap between two consecutive source collection sessions."""
    prior_session_id: str
    next_session_id: str
    prior_session_end: str
    next_session_start: str
    gap_seconds: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Cryptographic Dataset Manifest
# ---------------------------------------------------------------------------

@dataclass
class DatasetManifest:
    """Cryptographic manifest documenting research dataset provenance, checksums, and quality."""
    dataset_id: str
    dataset_version: str = "2.0.0"
    builder_version: str = "14.1.0"
    schema_version: str = "1.0.0"
    symbol: str = "XAUUSD"
    timeframe: str = "M1"
    timezone: str = "UTC"
    build_source: str = BuildSourceMode.RECONSTRUCTED_FROM_QUOTES.value
    dataset_file: str = "dataset.parquet"
    dataset_sha256: str = ""
    dataset_size_bytes: int = 0
    exclusions_file: str = "exclusions.jsonl"
    exclusions_sha256: str = ""
    exclusions_size_bytes: int = 0
    derived_classifications_file: Optional[str] = "derived_classifications.jsonl"
    derived_classifications_sha256: Optional[str] = None
    derived_classifications_size_bytes: int = 0
    manifest_sha256: Optional[str] = None
    total_bars_evaluated: int = 0
    eligible_bars_retained: int = 0
    rejected_bars_count: int = 0
    start_interval_start_utc: Optional[str] = None
    end_interval_end_utc: Optional[str] = None
    coverage_span_seconds: float = 0.0
    active_market_seconds: float = 0.0
    quality_summary: Dict[str, int] = field(default_factory=dict)
    exclusion_summary: Dict[str, int] = field(default_factory=dict)
    quote_summary: Dict[str, int] = field(default_factory=dict)
    effective_quote_summary: Dict[str, int] = field(default_factory=dict)
    persisted_quote_summary: Dict[str, int] = field(default_factory=dict)
    source_sessions: List[SourceSessionContribution] = field(default_factory=list)
    gaps_between_sessions: List[SessionGapRecord] = field(default_factory=list)
    configuration: Dict[str, Any] = field(default_factory=dict)
    dependency_versions: Dict[str, str] = field(default_factory=dict)
    created_at_utc: str = ""
    builder_commit: Optional[str] = "f8ad4a1921abf5778d0958b949404e0f061dbb48"
    dirty_tree: bool = False
    source_bundle_sha256: Optional[str] = None
    validator_config_sha256: Optional[str] = None
    builder_config_sha256: Optional[str] = None
    replay_mode: str = "DYNAMIC_QUOTE_VALIDATOR_RECOVERY"
    confirmatory_evaluation_eligible: bool = False
    research_classification: str = "INSUFFICIENT_FOR_MODEL_TRAINING"
    display_timezone: str = "Asia/Tashkent"
    signature: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "builder_version": self.builder_version,
            "schema_version": self.schema_version,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "timezone": self.timezone,
            "display_timezone": self.display_timezone,
            "build_source": self.build_source,
            "builder_commit": self.builder_commit,
            "dirty_tree": self.dirty_tree,
            "source_bundle_sha256": self.source_bundle_sha256,
            "validator_config_sha256": self.validator_config_sha256,
            "builder_config_sha256": self.builder_config_sha256,
            "replay_mode": self.replay_mode,
            "confirmatory_evaluation_eligible": self.confirmatory_evaluation_eligible,
            "research_classification": self.research_classification,
            "signature": self.signature,
            "dataset_file": self.dataset_file,
            "dataset_sha256": self.dataset_sha256,
            "dataset_size_bytes": self.dataset_size_bytes,
            "exclusions_file": self.exclusions_file,
            "exclusions_sha256": self.exclusions_sha256,
            "exclusions_size_bytes": self.exclusions_size_bytes,
            "derived_classifications_file": self.derived_classifications_file,
            "derived_classifications_sha256": self.derived_classifications_sha256,
            "derived_classifications_size_bytes": self.derived_classifications_size_bytes,
            "manifest_sha256": self.manifest_sha256,
            "total_bars_evaluated": self.total_bars_evaluated,
            "eligible_bars_retained": self.eligible_bars_retained,
            "rejected_bars_count": self.rejected_bars_count,
            "start_interval_start_utc": self.start_interval_start_utc,
            "end_interval_end_utc": self.end_interval_end_utc,
            "coverage_span_seconds": round(self.coverage_span_seconds, 3),
            "active_market_seconds": round(self.active_market_seconds, 3),
            "quality_summary": self.quality_summary,
            "exclusion_summary": self.exclusion_summary,
            "quote_summary": self.quote_summary,
            "effective_quote_summary": self.effective_quote_summary,
            "persisted_quote_summary": self.persisted_quote_summary,
            "source_sessions": [s.to_dict() for s in self.source_sessions],
            "gaps_between_sessions": [g.to_dict() for g in self.gaps_between_sessions],
            "configuration": self.configuration,
            "dependency_versions": self.dependency_versions,
            "created_at_utc": self.created_at_utc,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> DatasetManifest:
        source_sessions = [
            SourceSessionContribution(**s) for s in data.get("source_sessions", [])
        ]
        gaps = [
            SessionGapRecord(**g) for g in data.get("gaps_between_sessions", [])
        ]
        return cls(
            dataset_id=data["dataset_id"],
            dataset_version=data.get("dataset_version", "1.0.0"),
            builder_version=data.get("builder_version", "14.0.0"),
            schema_version=data.get("schema_version", "1.0.0"),
            symbol=data["symbol"],
            timeframe=data["timeframe"],
            timezone=data.get("timezone", "UTC"),
            build_source=data.get("build_source", BuildSourceMode.RECONSTRUCTED_FROM_QUOTES.value),
            dataset_file=data.get("dataset_file", "dataset.parquet"),
            dataset_sha256=data.get("dataset_sha256", ""),
            dataset_size_bytes=data.get("dataset_size_bytes", 0),
            exclusions_file=data.get("exclusions_file", "exclusions.jsonl"),
            exclusions_sha256=data.get("exclusions_sha256", ""),
            exclusions_size_bytes=data.get("exclusions_size_bytes", 0),
            derived_classifications_file=data.get("derived_classifications_file"),
            derived_classifications_sha256=data.get("derived_classifications_sha256"),
            derived_classifications_size_bytes=data.get("derived_classifications_size_bytes", 0),
            manifest_sha256=data.get("manifest_sha256"),
            total_bars_evaluated=data.get("total_bars_evaluated", 0),
            eligible_bars_retained=data.get("eligible_bars_retained", 0),
            rejected_bars_count=data.get("rejected_bars_count", 0),
            start_interval_start_utc=data.get("start_interval_start_utc"),
            end_interval_end_utc=data.get("end_interval_end_utc"),
            coverage_span_seconds=float(data.get("coverage_span_seconds", 0.0)),
            active_market_seconds=float(data.get("active_market_seconds", 0.0)),
            quality_summary=data.get("quality_summary", {}),
            exclusion_summary=data.get("exclusion_summary", {}),
            quote_summary=data.get("quote_summary", {}),
            effective_quote_summary=data.get("effective_quote_summary", {}),
            persisted_quote_summary=data.get("persisted_quote_summary", {}),
            source_sessions=source_sessions,
            gaps_between_sessions=gaps,
            configuration=data.get("configuration", {}),
            dependency_versions=data.get("dependency_versions", {}),
            created_at_utc=data.get("created_at_utc", ""),
            builder_commit=data.get("builder_commit", "f8ad4a1921abf5778d0958b949404e0f061dbb48"),
            dirty_tree=data.get("dirty_tree", False),
            source_bundle_sha256=data.get("source_bundle_sha256"),
            validator_config_sha256=data.get("validator_config_sha256"),
            builder_config_sha256=data.get("builder_config_sha256"),
            replay_mode=data.get("replay_mode", "DYNAMIC_QUOTE_VALIDATOR_RECOVERY"),
            confirmatory_evaluation_eligible=data.get("confirmatory_evaluation_eligible", False),
            research_classification=data.get("research_classification", "INSUFFICIENT_FOR_MODEL_TRAINING"),
            display_timezone=data.get("display_timezone", "Asia/Tashkent"),
            signature=data.get("signature"),
        )


@dataclass(frozen=True)
class VerificationResult:
    """Detailed audit report produced by DatasetVerifier."""
    is_valid: bool
    dataset_id: str
    dataset_path: str
    manifest_verified: bool
    parquet_verified: bool
    exclusions_verified: bool
    row_count: int
    schema_verified: bool
    monotonicity_verified: bool
    eligibility_verified: bool
    details: str
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Secret per-process handoff token for authorizing quote cache from verified research datasets
_HANDOFF_SECRET: bytes = secrets.token_bytes(32)


@dataclass(frozen=True)
class DatasetVerificationToken:
    """
    Cryptographically signed verification token issued exclusively by
    ResearchDatasetAdapter upon successful dataset verification.
    Cannot be fabricated by caller supplying arbitrary metadata or booleans.
    """
    dataset_id: str
    dataset_dir: str
    manifest_sha256: str
    dataset_sha256: str
    provenance: str
    signature: str

    @classmethod
    def issue(
        cls,
        dataset_id: str,
        dataset_dir: str,
        manifest_sha256: str,
        dataset_sha256: str,
        provenance: str,
    ) -> "DatasetVerificationToken":
        payload = f"{dataset_id}:{dataset_dir}:{manifest_sha256}:{dataset_sha256}:{provenance}"
        sig = hmac.new(_HANDOFF_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return cls(
            dataset_id=dataset_id,
            dataset_dir=dataset_dir,
            manifest_sha256=manifest_sha256,
            dataset_sha256=dataset_sha256,
            provenance=provenance,
            signature=sig,
        )

    def is_valid(self) -> bool:
        payload = f"{self.dataset_id}:{self.dataset_dir}:{self.manifest_sha256}:{self.dataset_sha256}:{self.provenance}"
        expected = hmac.new(_HANDOFF_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(self.signature, expected)


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------

class ResearchDatasetError(Exception):
    """Base exception for research dataset construction and verification."""
    pass


class SecurityBoundaryError(ResearchDatasetError):
    """Raised when attempting to access forbidden data or paths outside permitted roots."""
    pass


class SourceChecksumMismatchError(ResearchDatasetError):
    """Raised when source session files do not match recorded manifest checksums."""
    pass


class MissingSessionBoundaryError(ResearchDatasetError):
    """Raised when session manifest lacks valid collection_start or collection_end boundaries."""
    pass


class QuoteSequenceDiscontinuityError(ResearchDatasetError):
    """Raised when quote sequence numbers jump, regress, or are missing."""
    pass


class OutOfOrderQuoteError(ResearchDatasetError):
    """Raised when provider timestamps in the quote stream move backwards in time."""
    pass


class DuplicateIntervalError(ResearchDatasetError):
    """Raised when overlapping bar intervals are detected across sessions."""
    pass


class DatasetAlreadyExistsError(ResearchDatasetError):
    """Raised when attempting to overwrite an already published dataset directory."""
    pass


class IntegrityVerificationError(ResearchDatasetError):
    """Raised when a dataset artifact fails cryptographic checksum or schema verification."""
    pass


class MalformedSessionDataError(ResearchDatasetError):
    """Raised when session files or records are corrupted or violate invariants."""
    pass
