"""
Append-Only SQLite Experiment Registry for XAU/USD Quantitative Research.

Enforces:
1. Atomic, crash-resilient event writes with Write-Ahead Logging (WAL).
2. Monotonic trial sequence numbers with concurrent lock protection.
3. Database engine-level immutability (triggers rejecting UPDATE and DELETE).
4. Full software provenance, configuration hashing, and data provenance capture.
5. Strict RFC 8259 JSON serialization (no NaN / Infinity).
6. Fail-closed behavior on registry write failures.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sqlite3
import threading
import traceback
from typing import Any, Dict, Generator, List, Optional, Tuple, Union
import uuid

from backend.app.quant.experiments.provenance import (
    compute_canonical_config_hash,
    get_software_provenance,
    sanitize_json_payload,
)
from backend.app.quant.experiments.schemas import (
    ExecutionStatus,
    ExperimentEventType,
    ExperimentRecord,
    SoftwareProvenance,
)

logger = logging.getLogger(__name__)

BASELINE_DECLARATION = "HISTORICAL_TRIAL_HISTORY_INCOMPLETE"
DEFAULT_EXPERIMENT_DIR = Path("data/experiments/XAUUSD")
DEFAULT_EXPERIMENT_DB_PATH = DEFAULT_EXPERIMENT_DIR / "experiments.db"


class ExperimentRegistryError(RuntimeError):
    """Base exception for experiment registry failures."""
    pass


class ExperimentImmutabilityViolationError(ExperimentRegistryError):
    """Raised when an illegal modification or deletion of historical events is attempted."""
    pass


class ExperimentRegistry:
    """
    Local, transactional, append-only SQLite experiment registry for XAU/USD.
    """

    def __init__(self, db_path: Optional[Union[str, Path]] = None):
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_EXPERIMENT_DB_PATH
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            raise ExperimentRegistryError(
                f"Cannot create experiment registry directory at {self.db_path.parent}: {e}"
            ) from e
        self._lock = threading.Lock()
        self._init_database()

    def _get_connection(self) -> sqlite3.Connection:
        """Creates a connection with busy timeout, WAL mode, foreign keys, recursive triggers, and FULL synchronous durability."""
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,  # Autocommit mode; transactions managed explicitly
        )
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA recursive_triggers = ON;")
        return conn

    def _init_database(self) -> None:
        """Initializes tables, indices, triggers, baseline metadata, and schema migration history."""
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE;")
                try:
                    # 1. Registry metadata table (singleton configuration and baseline declarations)
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS experiment_registry_metadata (
                            key TEXT PRIMARY KEY,
                            value TEXT NOT NULL,
                            updated_at_utc TEXT NOT NULL
                        );
                        """
                    )

                    # 2. Schema migration history table (append-only schema evolution)
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS experiment_registry_schema_history (
                            migration_id INTEGER PRIMARY KEY AUTOINCREMENT,
                            schema_version TEXT NOT NULL UNIQUE,
                            applied_at_utc TEXT NOT NULL,
                            description TEXT NOT NULL,
                            parent_version TEXT,
                            migration_digest TEXT NOT NULL
                        );
                        """
                    )

                    # 3. Immutable append-only events table
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS experiment_events (
                            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                            experiment_id TEXT NOT NULL,
                            trial_index INTEGER NOT NULL,
                            trial_family_id TEXT NOT NULL,
                            instrument TEXT NOT NULL DEFAULT 'XAUUSD',
                            event_type TEXT NOT NULL,
                            event_timestamp_utc TEXT NOT NULL,
                            execution_status TEXT NOT NULL,
                            git_commit TEXT,
                            git_branch TEXT,
                            git_is_dirty INTEGER NOT NULL,
                            git_diff_hash TEXT,
                            config_hash TEXT NOT NULL,
                            model_id TEXT NOT NULL,
                            payload_json TEXT NOT NULL,
                            created_at_utc TEXT NOT NULL
                        );
                        """
                    )

                    # 4. Indices for efficient querying
                    cursor.execute(
                        "CREATE INDEX IF NOT EXISTS idx_exp_events_exp_id ON experiment_events(experiment_id);"
                    )
                    cursor.execute(
                        "CREATE INDEX IF NOT EXISTS idx_exp_events_trial_index ON experiment_events(trial_index);"
                    )
                    cursor.execute(
                        "CREATE INDEX IF NOT EXISTS idx_exp_events_family ON experiment_events(trial_family_id);"
                    )
                    cursor.execute(
                        "CREATE INDEX IF NOT EXISTS idx_exp_events_type ON experiment_events(event_type);"
                    )

                    # 5. Engine-level immutability triggers on experiment_events (UPDATE, DELETE, and REPLACE)
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_experiment_event_update
                        BEFORE UPDATE ON experiment_events
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: Historical experiment events are strictly append-only and cannot be updated.');
                        END;
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_experiment_event_delete
                        BEFORE DELETE ON experiment_events
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: Historical experiment events are strictly append-only and cannot be deleted.');
                        END;
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_experiment_event_insert_replace
                        BEFORE INSERT ON experiment_events
                        FOR EACH ROW
                        WHEN NEW.event_id IS NOT NULL AND EXISTS (SELECT 1 FROM experiment_events WHERE event_id = NEW.event_id)
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: experiment_events event_id already exists and cannot be replaced or overwritten.');
                        END;
                        """
                    )

                    # 6. Schema history immutability triggers (UPDATE, DELETE, and REPLACE on migration_id or schema_version)
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_schema_history_update
                        BEFORE UPDATE ON experiment_registry_schema_history
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: Schema migration history is strictly append-only and cannot be updated.');
                        END;
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_schema_history_delete
                        BEFORE DELETE ON experiment_registry_schema_history
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: Schema migration history cannot be deleted.');
                        END;
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_schema_history_insert_replace
                        BEFORE INSERT ON experiment_registry_schema_history
                        FOR EACH ROW
                        WHEN (NEW.migration_id IS NOT NULL AND EXISTS (SELECT 1 FROM experiment_registry_schema_history WHERE migration_id = NEW.migration_id))
                          OR EXISTS (SELECT 1 FROM experiment_registry_schema_history WHERE schema_version = NEW.schema_version)
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: migration_id or schema_version already exists in schema history and cannot be replaced.');
                        END;
                        """
                    )

                    # 7. Baseline metadata immutability triggers (UPDATE, DELETE, and REPLACE on key)
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_metadata_update
                        BEFORE UPDATE ON experiment_registry_metadata
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: Baseline experiment registry metadata is immutable and cannot be updated.');
                        END;
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_metadata_delete
                        BEFORE DELETE ON experiment_registry_metadata
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: Baseline experiment registry metadata cannot be deleted.');
                        END;
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_prevent_metadata_insert_replace
                        BEFORE INSERT ON experiment_registry_metadata
                        FOR EACH ROW
                        WHEN EXISTS (SELECT 1 FROM experiment_registry_metadata WHERE key = NEW.key)
                        BEGIN
                            SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: experiment_registry_metadata key already exists and cannot be replaced or overwritten.');
                        END;
                        """
                    )

                    # 8. Populate initial baseline declarations if not present (explicit existence checks, no INSERT OR IGNORE)
                    now_utc = datetime.now(timezone.utc).isoformat()
                    cursor.execute("SELECT key FROM experiment_registry_metadata;")
                    existing_keys = {row[0] for row in cursor.fetchall()}

                    initial_metadata = {
                        "baseline_declaration": BASELINE_DECLARATION,
                        "instrument": "XAUUSD",
                        "registry_activated_at_utc": now_utc,
                        "historical_trial_count_status": "UNKNOWN_UNTRACKED_PRE_REGISTRY_EXPLORATIONS",
                        "legacy_candidates": "prior_dummy, multinomial_logistic_regression, lightgbm_multiclass (Phase 4 exploratory)",
                        "prospective_trial_start_boundary": "1",
                        "schema_version": "1.1.0",
                        "baseline_commit": "1422349af331b68e5d24717e5d8656899693a01f",
                        "incident_classification": "ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED",
                    }
                    for k, v in initial_metadata.items():
                        if k not in existing_keys:
                            cursor.execute(
                                """
                                INSERT INTO experiment_registry_metadata (key, value, updated_at_utc)
                                VALUES (?, ?, ?);
                                """,
                                (k, v, now_utc),
                            )

                    # 9. Populate append-only schema migration history idempotently
                    cursor.execute("SELECT schema_version FROM experiment_registry_schema_history;")
                    existing_versions = {row[0] for row in cursor.fetchall()}

                    migrations = [
                        {
                            "schema_version": "1.1.0",
                            "description": "Initial experiment registry schema with immutable events and baseline metadata",
                            "parent_version": None,
                            "migration_digest": "3c023d8c1c4f52622e11894d07ef786968db7502bf5805ec6fe29b7dca6079c0",
                        },
                        {
                            "schema_version": "1.2.0",
                            "description": "Phase 13.1.4: Add schema history, BEFORE INSERT replacement guards, INPUTS_BOUND lifecycle, and prospective baseline fields",
                            "parent_version": "1.1.0",
                            "migration_digest": "7a3598d1b28537bb26437cb337dbeaf5f74fafe31dcfdc60d70f90e9dcf5c490",
                        },
                    ]
                    for mig in migrations:
                        if mig["schema_version"] not in existing_versions:
                            cursor.execute(
                                """
                                INSERT INTO experiment_registry_schema_history (
                                    schema_version, applied_at_utc, description, parent_version, migration_digest
                                ) VALUES (?, ?, ?, ?, ?);
                                """,
                                (
                                    mig["schema_version"],
                                    now_utc,
                                    mig["description"],
                                    mig["parent_version"],
                                    mig["migration_digest"],
                                ),
                            )

                    cursor.execute("COMMIT;")
                except Exception as e:
                    cursor.execute("ROLLBACK;")
                    raise ExperimentRegistryError(f"Failed to initialize experiment registry at {self.db_path}: {e}") from e

    def record_start(
        self,
        experiment_id: Optional[str] = None,
        trial_family_id: str = "default_family",
        model_id: str = "unknown_model",
        config_payload: Optional[Dict[str, Any]] = None,
        data_provenance: Optional[Dict[str, Any]] = None,
        software_provenance: Optional[SoftwareProvenance] = None,
        event_timestamp_utc: Optional[str] = None,
    ) -> Tuple[str, int, str, str]:
        """
        Atomically records an EXPERIMENT_STARTED event and allocates a strictly monotonic trial_index.
        
        Returns:
            Tuple[str, int, str, str]: (experiment_id, trial_index, config_hash, execution_status)
        """
        exp_id = experiment_id or str(uuid.uuid4())
        sp = software_provenance or get_software_provenance()

        execution_status = (
            ExecutionStatus.UNOFFICIAL_EXPLORATORY.value
            if sp.git_is_dirty
            else ExecutionStatus.OFFICIAL_EXPERIMENT.value
        )

        cfg = config_payload or {}
        config_hash = compute_canonical_config_hash(cfg)
        now_utc = event_timestamp_utc or datetime.now(timezone.utc).isoformat()

        start_payload = {
            "model_id": model_id,
            "trial_family_id": trial_family_id,
            "software_provenance": sp.to_dict(),
            "configuration": sanitize_json_payload(cfg),
            "data_provenance": sanitize_json_payload(data_provenance or {}),
            "config_hash": config_hash,
            "status": "STARTED",
        }
        payload_json = json.dumps(start_payload, allow_nan=False)

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE;")
                try:
                    # Allocate strictly monotonic trial index
                    cursor.execute("SELECT COALESCE(MAX(trial_index), 0) + 1 FROM experiment_events;")
                    trial_index = int(cursor.fetchone()[0])

                    cursor.execute(
                        """
                        INSERT INTO experiment_events (
                            experiment_id, trial_index, trial_family_id, instrument,
                            event_type, event_timestamp_utc, execution_status,
                            git_commit, git_branch, git_is_dirty, git_diff_hash,
                            config_hash, model_id, payload_json, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            exp_id,
                            trial_index,
                            trial_family_id,
                            "XAUUSD",
                            ExperimentEventType.EXPERIMENT_STARTED.value,
                            now_utc,
                            execution_status,
                            sp.git_commit,
                            sp.git_branch,
                            1 if sp.git_is_dirty else 0,
                            sp.git_diff_hash,
                            config_hash,
                            model_id,
                            payload_json,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    cursor.execute("COMMIT;")
                    logger.info(f"Registered EXPERIMENT_STARTED: id={exp_id}, trial_index={trial_index}, status={execution_status}")
                    return exp_id, trial_index, config_hash, execution_status
                except Exception as e:
                    cursor.execute("ROLLBACK;")
                    raise ExperimentRegistryError(f"Failed to record EXPERIMENT_STARTED for {exp_id}: {e}") from e

    def record_inputs_bound(
        self,
        experiment_id: str,
        data_provenance: Dict[str, Any],
        event_timestamp_utc: Optional[str] = None,
    ) -> int:
        """
        Appends an immutable INPUTS_BOUND event after dataset snapshot is loaded and verified.
        Binds exact byte digests, row count, timestamp boundaries, and trust claims.
        """
        now_utc = event_timestamp_utc or datetime.now(timezone.utc).isoformat()

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE;")
                try:
                    cursor.execute(
                        """
                        SELECT trial_index, trial_family_id, execution_status,
                               git_commit, git_branch, git_is_dirty, git_diff_hash,
                               config_hash, model_id
                        FROM experiment_events
                        WHERE experiment_id = ? AND event_type = ?
                        ORDER BY event_id ASC LIMIT 1;
                        """,
                        (experiment_id, ExperimentEventType.EXPERIMENT_STARTED.value),
                    )
                    row = cursor.fetchone()
                    if not row:
                        raise ExperimentRegistryError(
                            f"Cannot bind inputs for experiment {experiment_id}: no EXPERIMENT_STARTED event found."
                        )

                    (
                        trial_index,
                        trial_family_id,
                        execution_status,
                        git_commit,
                        git_branch,
                        git_is_dirty,
                        git_diff_hash,
                        config_hash,
                        model_id,
                    ) = row

                    payload = {
                        "data_provenance": sanitize_json_payload(data_provenance),
                        "status": "INPUTS_BOUND",
                    }
                    payload_json = json.dumps(payload, allow_nan=False)

                    cursor.execute(
                        """
                        INSERT INTO experiment_events (
                            experiment_id, trial_index, trial_family_id, instrument,
                            event_type, event_timestamp_utc, execution_status,
                            git_commit, git_branch, git_is_dirty, git_diff_hash,
                            config_hash, model_id, payload_json, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            experiment_id,
                            trial_index,
                            trial_family_id,
                            "XAUUSD",
                            ExperimentEventType.INPUTS_BOUND.value,
                            now_utc,
                            execution_status,
                            git_commit,
                            git_branch,
                            git_is_dirty,
                            git_diff_hash,
                            config_hash,
                            model_id,
                            payload_json,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    event_id = cursor.lastrowid
                    cursor.execute("COMMIT;")
                    logger.info(f"Registered INPUTS_BOUND: id={experiment_id}, trial_index={trial_index}")
                    return event_id
                except Exception as e:
                    cursor.execute("ROLLBACK;")
                    raise ExperimentRegistryError(f"Failed to record INPUTS_BOUND for {experiment_id}: {e}") from e

    def record_completion(
        self,
        experiment_id: str,
        results_payload: Dict[str, Any],
        artifact_metadata: Optional[Dict[str, Any]] = None,
        event_timestamp_utc: Optional[str] = None,
    ) -> int:
        """
        Records an EXPERIMENT_COMPLETED event correlated with the start event.
        """
        now_utc = event_timestamp_utc or datetime.now(timezone.utc).isoformat()

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE;")
                try:
                    # Retrieve the correlated start event
                    cursor.execute(
                        """
                        SELECT trial_index, trial_family_id, execution_status,
                               git_commit, git_branch, git_is_dirty, git_diff_hash,
                               config_hash, model_id
                        FROM experiment_events
                        WHERE experiment_id = ? AND event_type = ?
                        ORDER BY event_id ASC LIMIT 1;
                        """,
                        (experiment_id, ExperimentEventType.EXPERIMENT_STARTED.value),
                    )
                    row = cursor.fetchone()
                    if not row:
                        raise ExperimentRegistryError(
                            f"Cannot complete experiment {experiment_id}: no EXPERIMENT_STARTED event found."
                        )

                    (
                        trial_index,
                        trial_family_id,
                        execution_status,
                        git_commit,
                        git_branch,
                        git_is_dirty,
                        git_diff_hash,
                        config_hash,
                        model_id,
                    ) = row

                    completion_payload = {
                        "results": sanitize_json_payload(results_payload),
                        "artifacts": sanitize_json_payload(artifact_metadata or {}),
                        "status": "COMPLETED",
                    }
                    payload_json = json.dumps(completion_payload, allow_nan=False)

                    cursor.execute(
                        """
                        INSERT INTO experiment_events (
                            experiment_id, trial_index, trial_family_id, instrument,
                            event_type, event_timestamp_utc, execution_status,
                            git_commit, git_branch, git_is_dirty, git_diff_hash,
                            config_hash, model_id, payload_json, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            experiment_id,
                            trial_index,
                            trial_family_id,
                            "XAUUSD",
                            ExperimentEventType.EXPERIMENT_COMPLETED.value,
                            now_utc,
                            execution_status,
                            git_commit,
                            git_branch,
                            git_is_dirty,
                            git_diff_hash,
                            config_hash,
                            model_id,
                            payload_json,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    event_id = cursor.lastrowid
                    cursor.execute("COMMIT;")
                    logger.info(f"Registered EXPERIMENT_COMPLETED: id={experiment_id}, trial_index={trial_index}")
                    return event_id
                except Exception as e:
                    cursor.execute("ROLLBACK;")
                    raise ExperimentRegistryError(f"Failed to record EXPERIMENT_COMPLETED for {experiment_id}: {e}") from e

    def record_failure(
        self,
        experiment_id: str,
        error_message: str,
        traceback_str: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        event_timestamp_utc: Optional[str] = None,
    ) -> int:
        """
        Records an EXPERIMENT_FAILED event preserving failure diagnostic details.
        """
        now_utc = event_timestamp_utc or datetime.now(timezone.utc).isoformat()

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE;")
                try:
                    cursor.execute(
                        """
                        SELECT trial_index, trial_family_id, execution_status,
                               git_commit, git_branch, git_is_dirty, git_diff_hash,
                               config_hash, model_id
                        FROM experiment_events
                        WHERE experiment_id = ? AND event_type = ?
                        ORDER BY event_id ASC LIMIT 1;
                        """,
                        (experiment_id, ExperimentEventType.EXPERIMENT_STARTED.value),
                    )
                    row = cursor.fetchone()
                    if not row:
                        trial_index = 0
                        trial_family_id = "unknown_family"
                        execution_status = ExecutionStatus.UNOFFICIAL_EXPLORATORY.value
                        git_commit, git_branch, git_is_dirty, git_diff_hash = None, None, 1, None
                        config_hash = "unregistered"
                        model_id = "unknown_model"
                    else:
                        (
                            trial_index,
                            trial_family_id,
                            execution_status,
                            git_commit,
                            git_branch,
                            git_is_dirty,
                            git_diff_hash,
                            config_hash,
                            model_id,
                        ) = row

                    failure_payload = {
                        "error_message": error_message,
                        "traceback": traceback_str,
                        "extra": sanitize_json_payload(extra or {}),
                        "status": "FAILED",
                    }
                    payload_json = json.dumps(failure_payload, allow_nan=False)

                    cursor.execute(
                        """
                        INSERT INTO experiment_events (
                            experiment_id, trial_index, trial_family_id, instrument,
                            event_type, event_timestamp_utc, execution_status,
                            git_commit, git_branch, git_is_dirty, git_diff_hash,
                            config_hash, model_id, payload_json, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            experiment_id,
                            trial_index,
                            trial_family_id,
                            "XAUUSD",
                            ExperimentEventType.EXPERIMENT_FAILED.value,
                            now_utc,
                            execution_status,
                            git_commit,
                            git_branch,
                            git_is_dirty,
                            git_diff_hash,
                            config_hash,
                            model_id,
                            payload_json,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    event_id = cursor.lastrowid
                    cursor.execute("COMMIT;")
                    logger.warning(f"Registered EXPERIMENT_FAILED: id={experiment_id}, error={error_message}")
                    return event_id
                except Exception as e:
                    cursor.execute("ROLLBACK;")
                    raise ExperimentRegistryError(f"Failed to record EXPERIMENT_FAILED for {experiment_id}: {e}") from e

    def record_interrupted(
        self,
        experiment_id: str,
        reason: str = "Process interrupted",
        event_timestamp_utc: Optional[str] = None,
    ) -> int:
        """
        Records an EXPERIMENT_INTERRUPTED event.
        """
        now_utc = event_timestamp_utc or datetime.now(timezone.utc).isoformat()

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE;")
                try:
                    cursor.execute(
                        """
                        SELECT trial_index, trial_family_id, execution_status,
                               git_commit, git_branch, git_is_dirty, git_diff_hash,
                               config_hash, model_id
                        FROM experiment_events
                        WHERE experiment_id = ? AND event_type = ?
                        ORDER BY event_id ASC LIMIT 1;
                        """,
                        (experiment_id, ExperimentEventType.EXPERIMENT_STARTED.value),
                    )
                    row = cursor.fetchone()
                    if not row:
                        trial_index = 0
                        trial_family_id = "unknown_family"
                        execution_status = ExecutionStatus.UNOFFICIAL_EXPLORATORY.value
                        git_commit, git_branch, git_is_dirty, git_diff_hash = None, None, 1, None
                        config_hash = "unregistered"
                        model_id = "unknown_model"
                    else:
                        (
                            trial_index,
                            trial_family_id,
                            execution_status,
                            git_commit,
                            git_branch,
                            git_is_dirty,
                            git_diff_hash,
                            config_hash,
                            model_id,
                        ) = row

                    payload = {"reason": reason, "status": "INTERRUPTED"}
                    payload_json = json.dumps(payload, allow_nan=False)

                    cursor.execute(
                        """
                        INSERT INTO experiment_events (
                            experiment_id, trial_index, trial_family_id, instrument,
                            event_type, event_timestamp_utc, execution_status,
                            git_commit, git_branch, git_is_dirty, git_diff_hash,
                            config_hash, model_id, payload_json, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            experiment_id,
                            trial_index,
                            trial_family_id,
                            "XAUUSD",
                            ExperimentEventType.EXPERIMENT_INTERRUPTED.value,
                            now_utc,
                            execution_status,
                            git_commit,
                            git_branch,
                            git_is_dirty,
                            git_diff_hash,
                            config_hash,
                            model_id,
                            payload_json,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    event_id = cursor.lastrowid
                    cursor.execute("COMMIT;")
                    logger.warning(f"Registered EXPERIMENT_INTERRUPTED: id={experiment_id}, reason={reason}")
                    return event_id
                except Exception as e:
                    cursor.execute("ROLLBACK;")
                    raise ExperimentRegistryError(f"Failed to record EXPERIMENT_INTERRUPTED for {experiment_id}: {e}") from e

    def get_trial_count(self) -> int:
        """Returns total distinct experiments registered."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(DISTINCT experiment_id) FROM experiment_events;")
            return int(cursor.fetchone()[0])

    def get_latest_trial_index(self) -> int:
        """Returns the highest monotonic trial index allocated."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COALESCE(MAX(trial_index), 0) FROM experiment_events;")
            return int(cursor.fetchone()[0])

    def get_experiment_events(self, experiment_id: str) -> List[ExperimentRecord]:
        """Returns all chronological events for an experiment ID."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT event_id, experiment_id, trial_index, trial_family_id, instrument,
                       event_type, event_timestamp_utc, execution_status,
                       git_commit, git_branch, git_is_dirty, git_diff_hash,
                       config_hash, model_id, payload_json, created_at_utc
                FROM experiment_events
                WHERE experiment_id = ?
                ORDER BY event_id ASC;
                """,
                (experiment_id,),
            )
            rows = cursor.fetchall()
            records = []
            for r in rows:
                records.append(
                    ExperimentRecord(
                        event_id=r[0],
                        experiment_id=r[1],
                        trial_index=r[2],
                        trial_family_id=r[3],
                        instrument=r[4],
                        event_type=r[5],
                        event_timestamp_utc=r[6],
                        execution_status=r[7],
                        git_commit=r[8],
                        git_branch=r[9],
                        git_is_dirty=bool(r[10]),
                        git_diff_hash=r[11],
                        config_hash=r[12],
                        model_id=r[13],
                        payload=json.loads(r[14]),
                        created_at_utc=r[15],
                    )
                )
            return records

    def get_incomplete_experiments(self) -> List[str]:
        """
        Identifies experiments that have an EXPERIMENT_STARTED event
        without any terminal event (COMPLETED, FAILED, INTERRUPTED).
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT DISTINCT s.experiment_id
                FROM experiment_events s
                WHERE s.event_type = 'EXPERIMENT_STARTED'
                  AND s.experiment_id NOT IN (
                      SELECT t.experiment_id
                      FROM experiment_events t
                      WHERE t.event_type IN ('EXPERIMENT_COMPLETED', 'EXPERIMENT_FAILED', 'EXPERIMENT_INTERRUPTED')
                  )
                ORDER BY s.trial_index ASC;
                """
            )
            return [row[0] for row in cursor.fetchall()]

    def get_baseline_metadata(self) -> Dict[str, str]:
        """Returns all baseline registry metadata."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT key, value FROM experiment_registry_metadata;")
            return {row[0]: row[1] for row in cursor.fetchall()}

    def get_schema_version(self) -> str:
        """Returns the latest active schema version from schema history."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT schema_version FROM experiment_registry_schema_history ORDER BY migration_id DESC LIMIT 1;"
            )
            row = cursor.fetchone()
            if row:
                return str(row[0])
            # Fallback to metadata if schema history is empty
            cursor.execute("SELECT value FROM experiment_registry_metadata WHERE key = 'schema_version';")
            m_row = cursor.fetchone()
            return str(m_row[0]) if m_row else "1.1.0"

    def get_schema_history(self) -> List[Dict[str, Any]]:
        """Returns the full chronological append-only schema migration history."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT migration_id, schema_version, applied_at_utc, description, parent_version, migration_digest
                FROM experiment_registry_schema_history
                ORDER BY migration_id ASC;
                """
            )
            return [
                {
                    "migration_id": r[0],
                    "schema_version": r[1],
                    "applied_at_utc": r[2],
                    "description": r[3],
                    "parent_version": r[4],
                    "migration_digest": r[5],
                }
                for r in cursor.fetchall()
            ]

    def validate_registered_context(self, experiment_id: str) -> ExperimentRecord:
        """
        Validates that experiment_id represents an active, non-terminated research trial:
        1. Must exist and have exactly one committed EXPERIMENT_STARTED event.
        2. Instrument must be 'XAUUSD'.
        3. Trial index must be >= 1.
        4. Must NOT have any terminal event (EXPERIMENT_COMPLETED, EXPERIMENT_FAILED, EXPERIMENT_INTERRUPTED).

        Raises ExperimentRegistryError if invalid or already terminated.
        Returns the start ExperimentRecord.
        """
        events = self.get_experiment_events(experiment_id)
        if not events:
            raise ExperimentRegistryError(
                f"CRITICAL: experiment_id '{experiment_id}' does not exist in the experiment registry."
            )

        start_events = [e for e in events if e.event_type == ExperimentEventType.EXPERIMENT_STARTED.value]
        if len(start_events) != 1:
            raise ExperimentRegistryError(
                f"CRITICAL: experiment_id '{experiment_id}' must have exactly one EXPERIMENT_STARTED event, "
                f"found {len(start_events)}."
            )

        start_rec = start_events[0]
        if start_rec.instrument != "XAUUSD":
            raise ExperimentRegistryError(
                f"CRITICAL: experiment_id '{experiment_id}' has instrument '{start_rec.instrument}', expected 'XAUUSD'."
            )

        if start_rec.trial_index < 1:
            raise ExperimentRegistryError(
                f"CRITICAL: experiment_id '{experiment_id}' has invalid trial_index {start_rec.trial_index}."
            )

        terminal_events = [
            e for e in events
            if e.event_type in (
                ExperimentEventType.EXPERIMENT_COMPLETED.value,
                ExperimentEventType.EXPERIMENT_FAILED.value,
                ExperimentEventType.EXPERIMENT_INTERRUPTED.value,
            )
        ]
        if terminal_events:
            terminal_types = [t.event_type for t in terminal_events]
            raise ExperimentRegistryError(
                f"CRITICAL: experiment_id '{experiment_id}' is already terminated with event(s): {terminal_types}. "
                "Further execution under a terminated experiment context is strictly prohibited."
            )

        return start_rec

    def execute_raw_immutable_test(self, query: str, params: Tuple[Any, ...] = ()) -> None:
        """
        Test helper to verify that engine-level triggers abort update/delete attempts.
        """
        with self._lock:
            with self._get_connection() as conn:
                try:
                    conn.execute(query, params)
                except (sqlite3.OperationalError, sqlite3.IntegrityError) as e:
                    if "IMMUTABILITY VIOLATION" in str(e):
                        raise ExperimentImmutabilityViolationError(str(e)) from e
                    raise

    @contextmanager
    def track_experiment(
        self,
        trial_family_id: str,
        model_id: str,
        config_payload: Dict[str, Any],
        data_provenance: Optional[Dict[str, Any]] = None,
        software_provenance: Optional[SoftwareProvenance] = None,
    ) -> Generator[Dict[str, Any], None, None]:
        """
        Context manager wrapping a research run.
        Records EXPERIMENT_STARTED on entry.
        Records EXPERIMENT_INTERRUPTED or EXPERIMENT_FAILED if an exception occurs.
        Yields context dict with experiment_id, trial_index, config_hash.
        Caller is expected to call record_completion on success, or attach result to context['results'].
        """
        exp_id, trial_idx, cfg_hash, exec_status = self.record_start(
            trial_family_id=trial_family_id,
            model_id=model_id,
            config_payload=config_payload,
            data_provenance=data_provenance,
            software_provenance=software_provenance,
        )
        ctx: Dict[str, Any] = {
            "experiment_id": exp_id,
            "trial_index": trial_idx,
            "config_hash": cfg_hash,
            "execution_status": exec_status,
            "results": None,
            "artifacts": None,
        }
        try:
            yield ctx
            if ctx.get("results") is not None:
                self.record_completion(
                    experiment_id=exp_id,
                    results_payload=ctx["results"],
                    artifact_metadata=ctx.get("artifacts"),
                )
        except (KeyboardInterrupt, SystemExit) as e:
            try:
                self.record_interrupted(experiment_id=exp_id, reason=f"{type(e).__name__}: {e}")
            except Exception as reg_err:
                logger.error(f"Failed to persist interruption event for {exp_id}: {reg_err}")
            raise
        except Exception as e:
            tb = traceback.format_exc()
            try:
                self.record_failure(experiment_id=exp_id, error_message=str(e), traceback_str=tb)
            except Exception as reg_err:
                logger.error(f"Failed to persist failure event for {exp_id}: {reg_err}")
            raise

    def record_training_start(
        self,
        model_id: str,
        hyperparameters: Dict[str, Any],
        random_seed: int,
        feature_schema_hash: str,
        train_date_range_utc: Optional[Tuple[str, str]] = None,
        eval_date_range_utc: Optional[Tuple[str, str]] = None,
        dataset_path: Optional[str] = None,
        dataset_content_sha256: Optional[str] = None,
        dataset_manifest_hash: Optional[str] = None,
        calibration_config: Optional[Dict[str, Any]] = None,
        experiment_id: Optional[str] = None,
        trial_family_id: str = "model_training",
    ) -> Tuple[str, int, str, str]:
        """
        Specialized registration for ML model training experiments.
        Captures exact model hyperparameters, seeds, feature schema hash, and dataset provenance before fitting.
        """
        config_payload = {
            "model_id": model_id,
            "hyperparameters": sanitize_json_payload(hyperparameters),
            "random_seed": random_seed,
            "feature_schema_hash": feature_schema_hash,
            "train_date_range_utc": train_date_range_utc,
            "eval_date_range_utc": eval_date_range_utc,
            "calibration_config": sanitize_json_payload(calibration_config or {}),
        }
        data_provenance = {
            "dataset_path": str(dataset_path) if dataset_path else None,
            "dataset_content_sha256": dataset_content_sha256,
            "dataset_manifest_hash": dataset_manifest_hash,
            "provenance_status": "CRYPTOGRAPHICALLY_VERIFIED" if dataset_content_sha256 else "UNVERIFIED_DATASET",
        }
        return self.record_start(
            experiment_id=experiment_id,
            trial_family_id=trial_family_id,
            model_id=model_id,
            config_payload=config_payload,
            data_provenance=data_provenance,
        )

