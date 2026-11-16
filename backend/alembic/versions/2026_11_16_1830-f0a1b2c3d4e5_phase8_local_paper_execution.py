"""
Phase 8: Realistic Local Paper Execution, Order Dispatch, Discrepancy Reporting & Policy Store.
Adds execution metadata and correlation tracking to orders table,
creates execution_discrepancy_reports table for reconciliation discrepancy tracking,
and creates paper_execution_policies table for versioned simulation assumptions.

Revision ID: f0a1b2c3d4e5
Revises: e9f3156b82c3
Create Date: 2026-11-16 18:30:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f0a1b2c3d4e5'
down_revision: Union[str, None] = 'e9f3156b82c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bool_false = sa.false() if bind.dialect.name == "postgresql" else sa.text('0')

    # 1. Extend orders table with local paper execution metadata
    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(
            sa.Column('correlation_id', sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column('execution_mode', sa.String(length=30), nullable=False, server_default='LOCAL_SIMULATION')
        )
        batch_op.add_column(
            sa.Column('lifecycle_id', sa.String(length=36), nullable=True)
        )
        batch_op.add_column(
            sa.Column('eligible_execution_at', sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column('execution_policy_version', sa.String(length=30), nullable=True)
        )
        batch_op.add_column(
            sa.Column('execution_policy_fingerprint', sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column('simulated_latency_ms', sa.Numeric(precision=10, scale=2), nullable=True)
        )
        batch_op.add_column(
            sa.Column('order_metadata', sa.JSON(), nullable=True)
        )
        batch_op.create_index('idx_orders_correlation', ['correlation_id'])
        batch_op.create_index('idx_orders_lifecycle', ['lifecycle_id'])

    # 2. Create execution_discrepancy_reports table
    op.create_table(
        'execution_discrepancy_reports',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('discrepancy_type', sa.String(length=50), nullable=False),
        sa.Column('severity', sa.String(length=20), nullable=False, server_default='CRITICAL'),
        sa.Column('affected_order_ids', sa.JSON(), nullable=False),
        sa.Column('affected_fill_ids', sa.JSON(), nullable=False),
        sa.Column('affected_position_ids', sa.JSON(), nullable=False),
        sa.Column('affected_ledger_event_ids', sa.JSON(), nullable=False),
        sa.Column('details', sa.JSON(), nullable=False),
        sa.Column('is_resolved', sa.Boolean(), nullable=False, server_default=bool_false),
        sa.Column('resolution_notes', sa.String(length=500), nullable=True),
        sa.Column('reported_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['account_id', 'portfolio_id'],
            ['portfolios.account_id', 'portfolios.id'],
            name='fk_discrepancy_portfolio',
            ondelete='RESTRICT'
        ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_discrepancy_account', 'execution_discrepancy_reports', ['account_id'])
    op.create_index('idx_discrepancy_portfolio', 'execution_discrepancy_reports', ['portfolio_id'])
    op.create_index('idx_discrepancy_type', 'execution_discrepancy_reports', ['discrepancy_type'])

    # 3. Create paper_execution_policies table
    op.create_table(
        'paper_execution_policies',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('version', sa.String(length=30), nullable=False),
        sa.Column('fingerprint', sa.String(length=64), nullable=False),
        sa.Column('policy_json', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False, server_default='UNVALIDATED_RESEARCH_ASSUMPTION'),
        sa.Column('is_production_approved', sa.Boolean(), nullable=False, server_default=bool_false),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('version', name='uq_exec_policy_version'),
        sa.UniqueConstraint('fingerprint', name='uq_exec_policy_fingerprint')
    )
    op.create_index('idx_exec_policy_version', 'paper_execution_policies', ['version'])


def downgrade() -> None:
    op.drop_table('paper_execution_policies')
    op.drop_table('execution_discrepancy_reports')
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_index('idx_orders_lifecycle')
        batch_op.drop_index('idx_orders_correlation')
        batch_op.drop_column('order_metadata')
        batch_op.drop_column('simulated_latency_ms')
        batch_op.drop_column('execution_policy_fingerprint')
        batch_op.drop_column('execution_policy_version')
        batch_op.drop_column('eligible_execution_at')
        batch_op.drop_column('lifecycle_id')
        batch_op.drop_column('execution_mode')
        batch_op.drop_column('correlation_id')
