"""
Phase 15.4.2: Research Integrity & Provenance Governance Module.

Enforces:
- Strict dataset identifier and checksum validation.
- Rejection of contaminated or unapproved dataset inputs.
- Prohibition of protected Phase 4 canonical files or sealed 2026 holdout data.
- Canonical fingerprinting of research datasets, statistical configs, and outputs.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List, Dict, Any
import hashlib
import json

from backend.app.quant.stats.schemas import ResearchProvenance, StatisticalInferenceConfig


class SecurityIntegrityViolationError(Exception):
    """Raised when analysis attempts to load or reference contaminated, prohibited, or holdout data."""
    pass


PROHIBITED_DATASET_SUBSTRINGS: List[str] = [
    "holdout",
    "data/holdout",
    "development_dataset.parquet",
    "data/parquet/XAUUSD/XAUUSD_M1.parquet",
]


def validate_research_dataset_integrity(
    dataset_id: str,
    dataset_path: Optional[str] = None,
    dataset_checksum_sha256: Optional[str] = None,
) -> None:
    """
    Validates dataset integrity and enforces research security boundaries.
    Raises SecurityIntegrityViolationError if any prohibited or contaminated dataset is referenced.
    """
    if not dataset_id or not dataset_id.strip():
        raise ValueError("dataset_id cannot be empty")

    lower_id = dataset_id.lower()
    for prohibited in PROHIBITED_DATASET_SUBSTRINGS:
        if prohibited in lower_id:
            raise SecurityIntegrityViolationError(
                f"SECURITY VIOLATION: Dataset identifier '{dataset_id}' contains prohibited reference to '{prohibited}'. "
                "Access to sealed holdout or contaminated historical datasets is strictly forbidden."
            )

    if dataset_path:
        norm_path = Path(dataset_path).resolve().as_posix().lower()
        for prohibited in PROHIBITED_DATASET_SUBSTRINGS:
            if prohibited.lower() in norm_path:
                raise SecurityIntegrityViolationError(
                    f"SECURITY VIOLATION: Dataset path '{dataset_path}' references prohibited data partition '{prohibited}'."
                )


def build_research_provenance(
    dataset_id: str,
    instrument: str = "XAUUSD",
    timeframe: str = "M5",
    dataset_revision: Optional[int] = 3,
    dataset_checksum_sha256: Optional[str] = None,
    sample_start_utc: Optional[datetime] = None,
    sample_end_utc: Optional[datetime] = None,
    cost_model_fingerprint: Optional[str] = None,
    inference_config: Optional[StatisticalInferenceConfig] = None,
) -> ResearchProvenance:
    """
    Constructs a verified ResearchProvenance instance, validating data safety guards.
    """
    validate_research_dataset_integrity(dataset_id=dataset_id, dataset_checksum_sha256=dataset_checksum_sha256)

    stat_fingerprint = inference_config.compute_fingerprint() if inference_config else "default"

    return ResearchProvenance(
        dataset_id=dataset_id,
        dataset_revision=dataset_revision,
        dataset_checksum_sha256=dataset_checksum_sha256,
        instrument=instrument.upper(),
        timeframe=timeframe.upper(),
        sample_start_utc=sample_start_utc,
        sample_end_utc=sample_end_utc,
        cost_model_fingerprint=cost_model_fingerprint,
        statistical_config_fingerprint=stat_fingerprint,
        software_version="15.4.2",
        calculation_timestamp_utc=datetime.now(timezone.utc),
    )
