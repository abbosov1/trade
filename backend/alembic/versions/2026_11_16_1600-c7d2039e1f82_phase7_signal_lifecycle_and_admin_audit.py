"""
Phase 7: Signal Lifecycle Monitoring & Admin Control Plane Schema.
Creates signal_lifecycles, signal_lifecycle_events, admin_audit_logs, and risk_policy_versions tables.

Revision ID: c7d2039e1f82
Revises: b5e1194a28f1
Create Date: 2026-11-16 16:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c7d2039e1f82'
down_revision: Union[str, None] = 'b5e1194a28f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Signal Lifecycles Table
    op.create_table(
        'signal_lifecycles',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('decision_id', sa.String(length=64), nullable=False),
        sa.Column('reservation_id', sa.String(length=64), nullable=True),
        sa.Column('symbol', sa.String(length=20), nullable=False),
        sa.Column('direction', sa.String(length=10), nullable=False),
        sa.Column('state', sa.String(length=30), nullable=False, server_default='PENDING'),
        sa.Column('entry_reference_price', sa.Float(), nullable=False),
        sa.Column('activation_price', sa.Float(), nullable=True),
        sa.Column('stop_loss_price', sa.Float(), nullable=False),
        sa.Column('take_profit_price', sa.Float(), nullable=False),
        sa.Column('cost_adjusted_rr', sa.Float(), nullable=True),
        sa.Column('decision_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('exit_price', sa.Float(), nullable=True),
        sa.Column('terminal_reason', sa.String(length=200), nullable=True),
        sa.Column('resolution_method', sa.String(length=50), nullable=True),
        sa.Column('barrier_fingerprint', sa.String(length=64), nullable=False),
        sa.Column('decision_fingerprint', sa.String(length=64), nullable=False),
        sa.Column('lifecycle_version', sa.String(length=20), nullable=False, server_default='v1.0.0'),
        sa.Column('provenance', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_lifecycle_decision', 'signal_lifecycles', ['decision_id'])
    op.create_index('idx_lifecycle_symbol_state', 'signal_lifecycles', ['symbol', 'state'])
    op.create_index('idx_lifecycle_reservation', 'signal_lifecycles', ['reservation_id'])

    # 2. Signal Lifecycle Events (Append-only Ledger)
    op.create_table(
        'signal_lifecycle_events',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('lifecycle_id', sa.String(length=36), nullable=False),
        sa.Column('from_state', sa.String(length=30), nullable=True),
        sa.Column('to_state', sa.String(length=30), nullable=False),
        sa.Column('event_type', sa.String(length=50), nullable=False),
        sa.Column('event_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('observation_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('price', sa.Float(), nullable=True),
        sa.Column('reason', sa.String(length=300), nullable=False),
        sa.Column('idempotency_key', sa.String(length=100), nullable=False),
        sa.Column('actor', sa.String(length=50), nullable=False, server_default='SIMULATION_ENGINE'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['lifecycle_id'], ['signal_lifecycles.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('idempotency_key', name='uq_lifecycle_event_idempotency')
    )
    op.create_index('idx_lifecycle_events_lfid', 'signal_lifecycle_events', ['lifecycle_id', 'event_timestamp'])

    # 3. Administrative Audit Logs Table
    op.create_table(
        'admin_audit_logs',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=True),
        sa.Column('actor_email', sa.String(length=100), nullable=False),
        sa.Column('action', sa.String(length=50), nullable=False),
        sa.Column('target_resource', sa.String(length=100), nullable=False),
        sa.Column('before_state', sa.JSON(), nullable=True),
        sa.Column('after_state', sa.JSON(), nullable=True),
        sa.Column('reason', sa.String(length=500), nullable=False),
        sa.Column('ip_address', sa.String(length=50), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_admin_audit_action_created', 'admin_audit_logs', ['action', 'created_at'])

    # 4. Risk Policy Version History Table
    op.create_table(
        'risk_policy_versions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('version', sa.String(length=20), nullable=False),
        sa.Column('configuration_fingerprint', sa.String(length=64), nullable=False),
        sa.Column('parameters', sa.JSON(), nullable=False),
        sa.Column('change_reason', sa.String(length=500), nullable=False),
        sa.Column('approved_by_admin', sa.String(length=100), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_risk_policy_version', 'risk_policy_versions', ['version'])


def downgrade() -> None:
    op.drop_table('risk_policy_versions')
    op.drop_table('admin_audit_logs')
    op.drop_table('signal_lifecycle_events')
    op.drop_table('signal_lifecycles')
