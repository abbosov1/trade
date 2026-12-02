"""
Phase 15.4.4: Experiment Validation Plans Table.
Creates experiment_validation_plans table linked to research_experiments.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-01 15:30:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bool_false = sa.false() if bind.dialect.name == "postgresql" else sa.text('0')
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if 'experiment_validation_plans' not in existing_tables:
        op.create_table(
            'experiment_validation_plans',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('experiment_id', sa.String(length=36), nullable=False),
            sa.Column('dataset_id', sa.String(length=100), nullable=False),
            sa.Column('dataset_revision', sa.Integer(), nullable=False),
            sa.Column('dataset_sha256', sa.String(length=64), nullable=False),
            sa.Column('split_method', sa.String(length=32), nullable=False),
            sa.Column('train_window_seconds', sa.Float(), nullable=False),
            sa.Column('validation_window_seconds', sa.Float(), nullable=False),
            sa.Column('test_window_seconds', sa.Float(), nullable=False, server_default=sa.text('0.0')),
            sa.Column('step_seconds', sa.Float(), nullable=True),
            sa.Column('train_val_gap_seconds', sa.Float(), nullable=False, server_default=sa.text('0.0')),
            sa.Column('val_test_gap_seconds', sa.Float(), nullable=False, server_default=sa.text('0.0')),
            sa.Column('purge_config_json', sa.JSON(), nullable=False),
            sa.Column('embargo_config_json', sa.JSON(), nullable=False),
            sa.Column('embargo_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('random_seed', sa.Integer(), nullable=True),
            sa.Column('software_version', sa.String(length=40), nullable=False, server_default='15.4.4'),
            sa.Column('software_git_commit', sa.String(length=64), nullable=True),
            sa.Column('config_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('status', sa.String(length=24), nullable=False, server_default='READY'),
            sa.Column('is_leak_free', sa.Boolean(), nullable=False, server_default=bool_false),
            sa.Column('total_folds', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('folds_summary_json', sa.JSON(), nullable=False),
            sa.Column('leakage_findings_json', sa.JSON(), nullable=False),
            sa.Column('methodology_disclosures_json', sa.JSON(), nullable=False),
            sa.Column('execution_evidence_json', sa.JSON(), nullable=True),
            sa.Column('created_by', sa.String(length=100), nullable=False),
            sa.Column('created_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ['experiment_id'],
                ['research_experiments.id'],
                name='fk_validation_plan_experiment',
                ondelete='RESTRICT',
            ),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_experiment_validation_plans_id', 'experiment_validation_plans', ['id'], unique=False)
        op.create_index('ix_experiment_validation_plans_experiment_id', 'experiment_validation_plans', ['experiment_id'], unique=False)
        op.create_index('ix_experiment_validation_plans_config_fingerprint', 'experiment_validation_plans', ['config_fingerprint'], unique=False)
        op.create_index('ix_experiment_validation_plans_status', 'experiment_validation_plans', ['status'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_experiment_validation_plans_status', table_name='experiment_validation_plans')
    op.drop_index('ix_experiment_validation_plans_config_fingerprint', table_name='experiment_validation_plans')
    op.drop_index('ix_experiment_validation_plans_experiment_id', table_name='experiment_validation_plans')
    op.drop_index('ix_experiment_validation_plans_id', table_name='experiment_validation_plans')
    op.drop_table('experiment_validation_plans')
