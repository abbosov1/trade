"""
Phase 7.1: Safety Remediation, Concurrency, Event Outbox, WS Tickets & Audit Immutability.
Adds versioning to signal_lifecycles, creates event_outbox and ws_tickets tables,
and enforces database-level immutability triggers on signal_lifecycle_events and admin_audit_logs.

Revision ID: d8e3124f5a61
Revises: c7d2039e1f82
Create Date: 2026-11-16 16:30:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'd8e3124f5a61'
down_revision: Union[str, None] = 'c7d2039e1f82'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add version column to signal_lifecycles for optimistic locking
    op.add_column(
        'signal_lifecycles',
        sa.Column('version', sa.Integer(), nullable=False, server_default='1')
    )

    # 2. Create event_outbox table for durable at-least-once critical event delivery
    op.create_table(
        'event_outbox',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('event_id', sa.String(length=64), nullable=False),
        sa.Column('event_type', sa.String(length=64), nullable=False),
        sa.Column('stream_id', sa.String(length=64), nullable=False),
        sa.Column('sequence', sa.BigInteger(), nullable=False),
        sa.Column('source', sa.String(length=30), nullable=False, server_default='LOCAL_SIMULATION'),
        sa.Column('source_type', sa.String(length=30), nullable=False, server_default='SIMULATION_ENGINE'),
        sa.Column('correlation_id', sa.String(length=64), nullable=True),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='PENDING'),
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('stream_id', 'sequence', name='uq_outbox_stream_sequence')
    )
    op.create_index('idx_outbox_event_id', 'event_outbox', ['event_id'], unique=True)
    op.create_index('idx_outbox_event_type', 'event_outbox', ['event_type'])
    op.create_index('idx_outbox_stream_id', 'event_outbox', ['stream_id'])
    op.create_index('idx_outbox_status', 'event_outbox', ['status'])
    op.create_index('idx_outbox_correlation', 'event_outbox', ['correlation_id'])

    # 3. Create ws_tickets table for dedicated one-time WebSocket authentication
    op.create_table(
        'ws_tickets',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('ticket', sa.String(length=64), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('role', sa.String(length=30), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('is_consumed', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_wst_ticket', 'ws_tickets', ['ticket'], unique=True)
    op.create_index('idx_wst_user', 'ws_tickets', ['user_id'])
    op.create_index('idx_wst_expires', 'ws_tickets', ['expires_at'])
    op.create_index('idx_wst_consumed', 'ws_tickets', ['is_consumed'])

    # 4. Database-Enforced Immutability Triggers on signal_lifecycle_events and admin_audit_logs
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # PostgreSQL trigger functions and triggers
        op.execute("""
            CREATE OR REPLACE FUNCTION trg_protect_lifecycle_events_immutability()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'CRITICAL INTEGRITY VIOLATION: signal_lifecycle_events is append-only. UPDATE, DELETE, and TRUNCATE are prohibited.';
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            CREATE TRIGGER trg_signal_lifecycle_events_immutable
            BEFORE UPDATE OR DELETE OR TRUNCATE ON signal_lifecycle_events
            FOR EACH STATEMENT EXECUTE FUNCTION trg_protect_lifecycle_events_immutability();
        """)

        op.execute("""
            CREATE OR REPLACE FUNCTION trg_protect_admin_audit_immutability()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'CRITICAL INTEGRITY VIOLATION: admin_audit_logs is append-only. UPDATE, DELETE, and TRUNCATE are prohibited.';
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            CREATE TRIGGER trg_admin_audit_logs_immutable
            BEFORE UPDATE OR DELETE OR TRUNCATE ON admin_audit_logs
            FOR EACH STATEMENT EXECUTE FUNCTION trg_protect_admin_audit_immutability();
        """)
    elif bind.dialect.name == "sqlite":
        # SQLite BEFORE UPDATE and BEFORE DELETE triggers
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_lifecycle_events_no_update
            BEFORE UPDATE ON signal_lifecycle_events
            BEGIN
                SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: signal_lifecycle_events is append-only. UPDATE is prohibited.');
            END;
        """)
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_lifecycle_events_no_delete
            BEFORE DELETE ON signal_lifecycle_events
            BEGIN
                SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: signal_lifecycle_events is append-only. DELETE is prohibited.');
            END;
        """)
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_admin_audit_no_update
            BEFORE UPDATE ON admin_audit_logs
            BEGIN
                SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: admin_audit_logs is append-only. UPDATE is prohibited.');
            END;
        """)
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_admin_audit_no_delete
            BEFORE DELETE ON admin_audit_logs
            BEGIN
                SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: admin_audit_logs is append-only. DELETE is prohibited.');
            END;
        """)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_signal_lifecycle_events_immutable ON signal_lifecycle_events;")
        op.execute("DROP FUNCTION IF EXISTS trg_protect_lifecycle_events_immutability();")
        op.execute("DROP TRIGGER IF EXISTS trg_admin_audit_logs_immutable ON admin_audit_logs;")
        op.execute("DROP FUNCTION IF EXISTS trg_protect_admin_audit_immutability();")
    elif bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_lifecycle_events_no_update;")
        op.execute("DROP TRIGGER IF EXISTS trg_lifecycle_events_no_delete;")
        op.execute("DROP TRIGGER IF EXISTS trg_admin_audit_no_update;")
        op.execute("DROP TRIGGER IF EXISTS trg_admin_audit_no_delete;")

    op.drop_table('ws_tickets')
    op.drop_table('event_outbox')
    op.drop_column('signal_lifecycles', 'version')
