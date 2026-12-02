"""
Phase 15.4.3: Explicit Dataset Allowlist & Provenance Validation Catalog.

Enforces:
1. Positive explicit allowlist of approved research datasets rather than path-name heuristics alone.
2. Zero access to protected Phase 4 datasets, sealed 2026 holdout data, or contaminated canonical Parquet files.
3. Read-only inspection of Phase 14 JSON manifest metadata (never copies, modifies, or loads source Parquet bytes).
4. Strict provenance validation: dataset_id, revision, SHA-256, instrument, timeframe, date-range bounds,
   data-quality status, eligibility status, and protected-data exclusions.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.app.quant.experiments.provenance import (
    DatasetSecurityError,
    find_repo_root,
    is_prohibited_dataset_path,
)

logger = logging.getLogger(__name__)


# Explicit static allowlist of approved Phase 14 manifest JSON files (metadata only, no Parquet access)
APPROVED_PHASE14_MANIFEST_PATHS: Tuple[str, ...] = (
    "data/research_datasets/XAUUSD/M5/manifest.json",
    "data/research_datasets/XAUUSD/M5/revision_2/manifest.json",
    "data/research_datasets/XAUUSD/M5/revision_3/manifest.json",
    "data/research_datasets/XAUUSD/M1/manifest.json",
    "data/research_datasets/XAUUSD/M1/revision_2/manifest.json",
    "data/research_datasets/XAUUSD/M1/revision_3/manifest.json",
)

PROHIBITED_DATASET_IDENTIFIERS: Tuple[str, ...] = (
    "holdout",
    "raw_2026",
    "development_dataset",
    "xauusd_m1.parquet",
    "canonical_contaminated",
    "unpartitioned",
)


@dataclass(frozen=True)
class DatasetCatalogEntry:
    """Authoritative metadata entry for an allowlisted research dataset."""
    dataset_id: str
    dataset_revision: int
    dataset_version: str
    dataset_sha256: str
    instrument: str
    timeframe: str
    sample_start_utc: datetime
    sample_end_utc: datetime
    data_quality_status: str
    eligibility_status: str
    confirmatory_evaluation_eligible: bool
    eligible_bars_retained: int
    manifest_source_path: str
    is_synthetic: bool = False
    provenance_notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "dataset_revision": self.dataset_revision,
            "dataset_version": self.dataset_version,
            "dataset_sha256": self.dataset_sha256,
            "instrument": self.instrument,
            "timeframe": self.timeframe,
            "sample_start_utc": self.sample_start_utc.isoformat(),
            "sample_end_utc": self.sample_end_utc.isoformat(),
            "data_quality_status": self.data_quality_status,
            "eligibility_status": self.eligibility_status,
            "confirmatory_evaluation_eligible": self.confirmatory_evaluation_eligible,
            "eligible_bars_retained": self.eligible_bars_retained,
            "manifest_source_path": self.manifest_source_path,
            "is_synthetic": self.is_synthetic,
            "provenance_notes": self.provenance_notes,
        }


@dataclass(frozen=True)
class DatasetProvenanceValidationResult:
    """Structured output of dataset provenance checks."""
    is_valid: bool
    validation_status: str  # "PASSED" or "BLOCKED"
    dataset_id: str
    dataset_revision: int
    dataset_sha256: str
    data_quality_status: str
    eligibility_status: str
    confirmatory_evaluation_eligible: bool
    checks: Dict[str, bool]
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    catalog_entry: Optional[DatasetCatalogEntry] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "validation_status": self.validation_status,
            "dataset_id": self.dataset_id,
            "dataset_revision": self.dataset_revision,
            "dataset_sha256": self.dataset_sha256,
            "data_quality_status": self.data_quality_status,
            "eligibility_status": self.eligibility_status,
            "confirmatory_evaluation_eligible": self.confirmatory_evaluation_eligible,
            "checks": self.checks,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _parse_version_to_revision(version_str: str) -> int:
    try:
        return int(str(version_str).split(".")[0])
    except Exception:
        return 1


def _parse_iso_utc(dt_input: Any) -> datetime:
    if isinstance(dt_input, datetime):
        dt = dt_input
    else:
        dt = datetime.fromisoformat(str(dt_input).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class ResearchDatasetCatalog:
    """
    Explicit allowlist registry of verified Phase 14 research dataset manifests and
    explicitly registered synthetic test fixtures.
    """

    def __init__(
        self,
        load_phase14_manifests: bool = True,
        extra_entries: Optional[List[DatasetCatalogEntry]] = None,
    ) -> None:
        self._entries: Dict[Tuple[str, int], DatasetCatalogEntry] = {}
        if load_phase14_manifests:
            self._load_approved_phase14_manifests()
        if extra_entries:
            for entry in extra_entries:
                self.register_entry(entry)

    def _load_approved_phase14_manifests(self) -> None:
        """
        Loads JSON metadata manifests from the static APPROVED_PHASE14_MANIFEST_PATHS allowlist.
        Strictly reads JSON metadata only; never opens Parquet files or protected directories.
        """
        repo_root = find_repo_root().resolve()
        for rel_path in APPROVED_PHASE14_MANIFEST_PATHS:
            if is_prohibited_dataset_path(rel_path):
                continue
            full_path = (repo_root / rel_path).resolve()
            if not full_path.is_file():
                continue
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                dataset_id = str(data["dataset_id"])
                version_str = str(data.get("dataset_version", "1.0.0"))
                revision = _parse_version_to_revision(version_str)
                dataset_sha = str(data["dataset_sha256"])
                symbol = str(data.get("symbol", "XAUUSD")).upper()
                timeframe = str(data.get("timeframe", "M5")).upper()
                start_raw = data.get("start_interval_start_utc")
                end_raw = data.get("end_interval_end_utc")
                if not start_raw and data.get("source_sessions"):
                    start_raw = data["source_sessions"][0].get("collection_start")
                if not end_raw and data.get("source_sessions"):
                    end_raw = data["source_sessions"][-1].get("collection_end")
                start_dt = _parse_iso_utc(start_raw)
                end_dt = _parse_iso_utc(end_raw)

                classification = str(data.get("research_classification", "UNKNOWN"))
                conf_eligible = bool(data.get("confirmatory_evaluation_eligible", False))
                eligibility_status = (
                    "CONFIRMATORY_ELIGIBLE"
                    if conf_eligible
                    else "EXPLORATORY_ONLY_INSUFFICIENT_CONFIRMATORY"
                )

                entry = DatasetCatalogEntry(
                    dataset_id=dataset_id,
                    dataset_revision=revision,
                    dataset_version=version_str,
                    dataset_sha256=dataset_sha,
                    instrument=symbol,
                    timeframe=timeframe,
                    sample_start_utc=start_dt,
                    sample_end_utc=end_dt,
                    data_quality_status=classification,
                    eligibility_status=eligibility_status,
                    confirmatory_evaluation_eligible=conf_eligible,
                    eligible_bars_retained=int(data.get("eligible_bars_retained", 0)),
                    manifest_source_path=rel_path,
                    is_synthetic=False,
                    provenance_notes=f"Phase 14 Manifest ({data.get('build_source', 'RECONSTRUCTED_FROM_QUOTES')})",
                )
                self._entries[(entry.dataset_id, entry.dataset_revision)] = entry
            except Exception as exc:
                logger.warning("Failed to parse Phase 14 manifest %s: %s", rel_path, exc)

    def register_entry(self, entry: DatasetCatalogEntry) -> None:
        """Registers an explicit allowlisted entry (e.g. synthetic test fixture)."""
        if is_prohibited_dataset_path(entry.manifest_source_path) or is_prohibited_dataset_path(entry.dataset_id):
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Cannot allowlist prohibited dataset '{entry.dataset_id}'."
            )
        self._entries[(entry.dataset_id, entry.dataset_revision)] = entry

    def list_entries(self) -> List[DatasetCatalogEntry]:
        return sorted(
            self._entries.values(),
            key=lambda e: (e.instrument, e.timeframe, -e.dataset_revision, e.dataset_id),
        )

    def get_entry(self, dataset_id: str, dataset_revision: int) -> Optional[DatasetCatalogEntry]:
        return self._entries.get((dataset_id, dataset_revision))

    def find_by_id(self, dataset_id: str) -> List[DatasetCatalogEntry]:
        return [e for (did, _), e in self._entries.items() if did == dataset_id]

    def validate_dataset_provenance(
        self,
        dataset_id: str,
        dataset_revision: int,
        dataset_sha256: str,
        instrument: str,
        timeframe: str,
        sample_start_utc: datetime,
        sample_end_utc: datetime,
        dataset_path_hint: Optional[str] = None,
    ) -> DatasetProvenanceValidationResult:
        """
        Enforces strict allowlist & provenance validation.
        Raises DatasetSecurityError immediately for protected/contaminated inputs.
        Returns structured validation result (is_valid=False) for metadata mismatches or unknown IDs.
        """
        clean_id = (dataset_id or "").strip()
        clean_sha = (dataset_sha256 or "").strip().lower()
        clean_inst = (instrument or "").strip().upper()
        clean_tf = (timeframe or "").strip().upper()
        start_dt = _parse_iso_utc(sample_start_utc)
        end_dt = _parse_iso_utc(sample_end_utc)

        # 1. Protected-data exclusion check (fail closed immediately)
        lower_id = clean_id.lower()
        for kw in PROHIBITED_DATASET_IDENTIFIERS:
            if kw in lower_id:
                raise DatasetSecurityError(
                    f"SECURITY VIOLATION: Dataset reference '{clean_id}' matches protected/contaminated exclusion rule '{kw}'."
                )
        if dataset_path_hint and is_prohibited_dataset_path(dataset_path_hint):
            raise DatasetSecurityError(
                f"SECURITY VIOLATION: Dataset path '{dataset_path_hint}' references prohibited holdout or contaminated dataset."
            )

        checks: Dict[str, bool] = {
            "protected_exclusion": True,
            "allowlist_match": False,
            "revision_match": False,
            "sha256_match": False,
            "instrument_match": False,
            "timeframe_match": False,
            "date_range_valid": False,
            "quality_status_recorded": False,
        }
        errors: List[str] = []
        warnings: List[str] = []

        # 2. Explicit allowlist membership & revision check
        by_id = self.find_by_id(clean_id)
        if not by_id:
            errors.append(
                f"ALLOWLIST_REJECTION: Dataset '{clean_id}' is not present in the explicit approved dataset allowlist."
            )
            return DatasetProvenanceValidationResult(
                is_valid=False,
                validation_status="BLOCKED",
                dataset_id=clean_id,
                dataset_revision=dataset_revision,
                dataset_sha256=clean_sha,
                data_quality_status="UNAPPROVED_OR_UNKNOWN",
                eligibility_status="BLOCKED",
                confirmatory_evaluation_eligible=False,
                checks=checks,
                errors=errors,
                warnings=warnings,
                catalog_entry=None,
            )

        checks["allowlist_match"] = True
        entry = self.get_entry(clean_id, dataset_revision)
        if entry is None:
            available_revs = sorted(e.dataset_revision for e in by_id)
            errors.append(
                f"REVISION_MISMATCH: Dataset '{clean_id}' revision {dataset_revision} is not allowlisted (approved: {available_revs})."
            )
            ref = by_id[0]
            return DatasetProvenanceValidationResult(
                is_valid=False,
                validation_status="BLOCKED",
                dataset_id=clean_id,
                dataset_revision=dataset_revision,
                dataset_sha256=clean_sha,
                data_quality_status=ref.data_quality_status,
                eligibility_status="BLOCKED",
                confirmatory_evaluation_eligible=False,
                checks=checks,
                errors=errors,
                warnings=warnings,
                catalog_entry=None,
            )

        checks["revision_match"] = True

        # 3. SHA-256 checksum validation
        if len(clean_sha) == 64 and clean_sha == entry.dataset_sha256.lower():
            checks["sha256_match"] = True
        else:
            errors.append(
                f"SHA256_MISMATCH: Expected '{entry.dataset_sha256}', got '{clean_sha or '<empty>'}'."
            )

        # 4. Instrument consistency
        if clean_inst == entry.instrument.upper():
            checks["instrument_match"] = True
        else:
            errors.append(
                f"INSTRUMENT_MISMATCH: Dataset '{clean_id}' belongs to '{entry.instrument}', not '{clean_inst}'."
            )

        # 5. Timeframe consistency
        if clean_tf == entry.timeframe.upper():
            checks["timeframe_match"] = True
        else:
            errors.append(
                f"TIMEFRAME_MISMATCH: Dataset '{clean_id}' has timeframe '{entry.timeframe}', not '{clean_tf}'."
            )

        # 6. Date-range validation
        if start_dt >= end_dt:
            errors.append(
                f"INVALID_DATE_RANGE: sample_start_utc ({start_dt.isoformat()}) must be strictly before sample_end_utc ({end_dt.isoformat()})."
            )
        elif start_dt < entry.sample_start_utc or end_dt > entry.sample_end_utc:
            errors.append(
                f"OUT_OF_RANGE_DATES: Requested [{start_dt.isoformat()} .. {end_dt.isoformat()}] exceeds "
                f"dataset bounds [{entry.sample_start_utc.isoformat()} .. {entry.sample_end_utc.isoformat()}]."
            )
        else:
            checks["date_range_valid"] = True

        # 7. Quality & eligibility disclosures
        checks["quality_status_recorded"] = bool(entry.data_quality_status)
        if not entry.confirmatory_evaluation_eligible:
            warnings.append(
                f"EXPLORATORY_ELIGIBILITY_ONLY: Dataset '{clean_id}' rev {entry.dataset_revision} has "
                f"classification '{entry.data_quality_status}' (confirmatory_evaluation_eligible=False)."
            )

        is_valid = len(errors) == 0
        return DatasetProvenanceValidationResult(
            is_valid=is_valid,
            validation_status="PASSED" if is_valid else "BLOCKED",
            dataset_id=clean_id,
            dataset_revision=dataset_revision,
            dataset_sha256=clean_sha,
            data_quality_status=entry.data_quality_status,
            eligibility_status=entry.eligibility_status if is_valid else "BLOCKED",
            confirmatory_evaluation_eligible=entry.confirmatory_evaluation_eligible if is_valid else False,
            checks=checks,
            errors=errors,
            warnings=warnings,
            catalog_entry=entry,
        )


def get_default_dataset_catalog() -> ResearchDatasetCatalog:
    """Returns the default allowlisted Phase 14 research dataset catalog."""
    return ResearchDatasetCatalog(load_phase14_manifests=True)
