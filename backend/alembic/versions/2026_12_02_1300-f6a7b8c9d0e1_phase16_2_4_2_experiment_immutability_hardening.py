"""
Phase 16.2.4.2: Experiment Immutability Trigger Hardening (SQLite + PostgreSQL).

Resolves cross-database parity gap left in c3d4e5f6a7b8 (where triggers on
research_experiment_revisions were SQLite-only) and enforces database-level
immutability for COMPLETED / ARCHIVED / locked records on research_experiments
and append-only guarantees across SQLite and PostgreSQL. Unsupported dialects fail loudly.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-02 13:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SUPPORTED_DIALECTS = ("sqlite", "postgresql")


def _assert_supported_dialect(dialect_name: str) -> None:
    if dialect_name not in SUPPORTED_DIALECTS:
        raise NotImplementedError(
            f"UNSUPPORTED_DATABASE_DIALECT: Dialect '{dialect_name}' is not supported by "
            f"Phase 16.2.4.2 immutability triggers. Supported dialects: {SUPPORTED_DIALECTS}."
        )


def install_immutability_triggers(conn, dialect_name: str) -> None:
    """Install research_experiment_revisions and research_experiments immutability triggers."""
    _assert_supported_dialect(dialect_name)

    if dialect_name == "sqlite":
        conn.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_exp_revisions_no_update
            BEFORE UPDATE ON research_experiment_revisions
            BEGIN
                SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only.');
            END;
        """))
        conn.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_exp_revisions_no_delete
            BEFORE DELETE ON research_experiment_revisions
            BEGIN
                SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only.');
            END;
        """))
        conn.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_research_experiments_locked_no_update
            BEFORE UPDATE ON research_experiments
            WHEN OLD.status IN ('COMPLETED', 'ARCHIVED') OR OLD.is_locked = 1
            BEGIN
                SELECT RAISE(ABORT, 'IMMUTABILITY_VIOLATION: COMPLETED, ARCHIVED, or locked research_experiments records are immutable.');
            END;
        """))
        conn.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_research_experiments_no_delete
            BEFORE DELETE ON research_experiments
            BEGIN
                SELECT RAISE(ABORT, 'IMMUTABILITY_VIOLATION: DELETE on research_experiments is prohibited.');
            END;
        """))
        return

    # PostgreSQL strict enforcement (UPDATE, DELETE, TRUNCATE)
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION prevent_research_experiment_revisions_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only (% prohibited).', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """))
    conn.execute(sa.text("""
        DROP TRIGGER IF EXISTS trg_exp_revisions_no_update_or_delete ON research_experiment_revisions;
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_exp_revisions_no_update_or_delete
        BEFORE UPDATE OR DELETE ON research_experiment_revisions
        FOR EACH ROW EXECUTE FUNCTION prevent_research_experiment_revisions_mutation();
    """))
    conn.execute(sa.text("""
        DROP TRIGGER IF EXISTS trg_exp_revisions_no_truncate ON research_experiment_revisions;
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_exp_revisions_no_truncate
        BEFORE TRUNCATE ON research_experiment_revisions
        FOR EACH STATEMENT EXECUTE FUNCTION prevent_research_experiment_revisions_mutation();
    """))

    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION prevent_research_experiments_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            IF TG_OP = 'DELETE' OR TG_OP = 'TRUNCATE' THEN
                RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: % on research_experiments is prohibited.', TG_OP;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF OLD.status IN ('COMPLETED', 'ARCHIVED') OR OLD.is_locked IS TRUE THEN
                    RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: COMPLETED, ARCHIVED, or locked research_experiments records are immutable.';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """))
    conn.execute(sa.text("""
        DROP TRIGGER IF EXISTS trg_research_experiments_locked_row_immutable ON research_experiments;
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_research_experiments_locked_row_immutable
        BEFORE UPDATE OR DELETE ON research_experiments
        FOR EACH ROW EXECUTE FUNCTION prevent_research_experiments_mutation();
    """))
    conn.execute(sa.text("""
        DROP TRIGGER IF EXISTS trg_research_experiments_no_truncate ON research_experiments;
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_research_experiments_no_truncate
        BEFORE TRUNCATE ON research_experiments
        FOR EACH STATEMENT EXECUTE FUNCTION prevent_research_experiments_mutation();
    """))


def remove_immutability_triggers(conn, dialect_name: str) -> None:
    """Remove Phase 16.2.4.2 immutability triggers during downgrade."""
    _assert_supported_dialect(dialect_name)

    if dialect_name == "sqlite":
        conn.execute(sa.text("DROP TRIGGER IF EXISTS trg_research_experiments_locked_no_update;"))
        conn.execute(sa.text("DROP TRIGGER IF EXISTS trg_research_experiments_no_delete;"))
        return

    conn.execute(sa.text("DROP TRIGGER IF EXISTS trg_research_experiments_no_truncate ON research_experiments;"))
    conn.execute(sa.text("DROP TRIGGER IF EXISTS trg_research_experiments_locked_row_immutable ON research_experiments;"))
    conn.execute(sa.text("DROP FUNCTION IF EXISTS prevent_research_experiments_mutation();"))
    conn.execute(sa.text("DROP TRIGGER IF EXISTS trg_exp_revisions_no_truncate ON research_experiment_revisions;"))
    conn.execute(sa.text("DROP TRIGGER IF EXISTS trg_exp_revisions_no_update_or_delete ON research_experiment_revisions;"))
    conn.execute(sa.text("DROP FUNCTION IF EXISTS prevent_research_experiment_revisions_mutation();"))


def upgrade() -> None:
    bind = op.get_bind()
    install_immutability_triggers(op, bind.dialect.name)


def downgrade() -> None:
    bind = op.get_bind()
    remove_immutability_triggers(op, bind.dialect.name)
