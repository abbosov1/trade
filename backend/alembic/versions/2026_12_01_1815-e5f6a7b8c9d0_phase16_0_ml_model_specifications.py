"""
Phase 16.0: ML Model Specifications Table.
Creates ml_model_specifications table distinguishing versioned model configurations
(CONFIG_ONLY_UNTRAINED) from verified trained model artifacts.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-01 18:15:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bool_false = sa.false() if bind.dialect.name == "postgresql" else sa.text('0')
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if 'ml_model_specifications' not in existing_tables:
        op.create_table(
            'ml_model_specifications',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('model_id', sa.String(length=80), nullable=False),
            sa.Column('algorithm', sa.String(length=80), nullable=False),
            sa.Column('model_version', sa.String(length=40), nullable=False),
            sa.Column('experiment_id', sa.String(length=36), nullable=False),
            sa.Column('validation_plan_id', sa.String(length=36), nullable=True),
            sa.Column('dataset_id', sa.String(length=100), nullable=False),
            sa.Column('dataset_revision', sa.Integer(), nullable=False),
            sa.Column('dataset_sha256', sa.String(length=64), nullable=False),
            sa.Column('feature_columns_json', sa.JSON(), nullable=False),
            sa.Column('feature_set_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('label_config_json', sa.JSON(), nullable=False),
            sa.Column('label_config_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('preprocessing_config_json', sa.JSON(), nullable=False),
            sa.Column('preprocessing_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('training_config_json', sa.JSON(), nullable=False),
            sa.Column('evaluation_config_json', sa.JSON(), nullable=False),
            sa.Column('cost_model_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('stat_config_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('validation_config_fingerprint', sa.String(length=64), nullable=True),
            sa.Column('software_version', sa.String(length=40), nullable=False, server_default='16.0.0'),
            sa.Column('software_git_commit', sa.String(length=64), nullable=True),
            sa.Column('random_seed', sa.Integer(), nullable=False, server_default=sa.text('42')),
            sa.Column('spec_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('artifact_status', sa.String(length=32), nullable=False, server_default='CONFIG_ONLY_UNTRAINED'),
            sa.Column('is_trained', sa.Boolean(), nullable=False, server_default=bool_false),
            sa.Column('artifact_checksum_sha256', sa.String(length=64), nullable=True),
            sa.Column('artifact_uri', sa.String(length=500), nullable=True),
            sa.Column('created_by', sa.String(length=100), nullable=False),
            sa.Column('created_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ['experiment_id'],
                ['research_experiments.id'],
                name='fk_ml_spec_experiment',
                ondelete='RESTRICT',
            ),
            sa.ForeignKeyConstraint(
                ['validation_plan_id'],
                ['experiment_validation_plans.id'],
                name='fk_ml_spec_validation_plan',
                ondelete='RESTRICT',
            ),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_ml_model_specifications_id', 'ml_model_specifications', ['id'])
        op.create_index('ix_ml_model_specifications_model_id', 'ml_model_specifications', ['model_id'])
        op.create_index('ix_ml_model_specifications_experiment_id', 'ml_model_specifications', ['experiment_id'])
        op.create_index('ix_ml_model_specifications_validation_plan_id', 'ml_model_specifications', ['validation_plan_id'])
        op.create_index('ix_ml_model_specifications_feature_set_fp', 'ml_model_specifications', ['feature_set_fingerprint'])
        op.create_index('ix_ml_model_specifications_spec_fp', 'ml_model_specifications', ['spec_fingerprint'])
        op.create_index('ix_ml_model_specifications_artifact_status', 'ml_model_specifications', ['artifact_status'])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'ml_model_specifications' in set(inspector.get_table_names()):
        op.drop_table('ml_model_specifications')
