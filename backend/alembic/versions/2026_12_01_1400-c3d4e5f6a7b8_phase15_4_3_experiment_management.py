"""
Phase 15.4.3: Institutional Quantitative Experiment Management Tables.
Creates research_experiments, research_experiment_revisions (append-only),
and research_experiment_results tables with constraints, indexes, and immutability triggers.

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-01 14:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bool_false = sa.false() if bind.dialect.name == "postgresql" else sa.text('0')
    bool_true = sa.true() if bind.dialect.name == "postgresql" else sa.text('1')
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Create research_experiments
    if 'research_experiments' not in existing_tables:
        op.create_table(
            'research_experiments',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('experiment_code', sa.String(length=64), nullable=False),
            sa.Column('name', sa.String(length=200), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('status', sa.String(length=24), nullable=False, server_default='DRAFT'),
            sa.Column('instrument', sa.String(length=20), nullable=False, server_default='XAUUSD'),
            sa.Column('strategy_id', sa.String(length=100), nullable=False),
            sa.Column('strategy_version', sa.String(length=40), nullable=False),
            sa.Column('timeframe', sa.String(length=10), nullable=False, server_default='M5'),
            sa.Column('dataset_id', sa.String(length=100), nullable=False),
            sa.Column('dataset_revision', sa.Integer(), nullable=False),
            sa.Column('dataset_sha256', sa.String(length=64), nullable=False),
            sa.Column('sample_start_utc', sa.DateTime(timezone=True), nullable=False),
            sa.Column('sample_end_utc', sa.DateTime(timezone=True), nullable=False),
            sa.Column('data_quality_status', sa.String(length=64), nullable=False),
            sa.Column('eligibility_status', sa.String(length=64), nullable=False),
            sa.Column('provenance_validation_status', sa.String(length=32), nullable=False),
            sa.Column('provenance_checks_json', sa.JSON(), nullable=False),
            sa.Column('entry_config', sa.JSON(), nullable=False),
            sa.Column('exit_config', sa.JSON(), nullable=False),
            sa.Column('risk_config', sa.JSON(), nullable=False),
            sa.Column('cost_model_id', sa.String(length=64), nullable=False),
            sa.Column('cost_model_version', sa.String(length=40), nullable=False, server_default='15.4.1'),
            sa.Column('cost_model_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('stat_config', sa.JSON(), nullable=False),
            sa.Column('stat_config_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('annualization_config', sa.JSON(), nullable=False),
            sa.Column('random_seed', sa.Integer(), nullable=True),
            sa.Column('software_git_commit', sa.String(length=64), nullable=True),
            sa.Column('software_git_branch', sa.String(length=100), nullable=True),
            sa.Column('software_git_dirty', sa.Boolean(), nullable=False, server_default=bool_true),
            sa.Column('config_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('current_revision', sa.Integer(), nullable=False, server_default=sa.text('1')),
            sa.Column('parent_experiment_id', sa.String(length=36), nullable=True),
            sa.Column('execution_evidence_json', sa.JSON(), nullable=True),
            sa.Column('is_locked', sa.Boolean(), nullable=False, server_default=bool_false),
            sa.Column('created_by', sa.String(length=100), nullable=False),
            sa.Column('updated_by', sa.String(length=100), nullable=False),
            sa.Column('created_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_research_experiments_id', 'research_experiments', ['id'], unique=False)
        op.create_index('ix_research_experiments_experiment_code', 'research_experiments', ['experiment_code'], unique=True)
        op.create_index('ix_research_experiments_status', 'research_experiments', ['status'], unique=False)
        op.create_index('ix_research_experiments_instrument', 'research_experiments', ['instrument'], unique=False)
        op.create_index('ix_research_experiments_strategy_id', 'research_experiments', ['strategy_id'], unique=False)
        op.create_index('ix_research_experiments_dataset_id', 'research_experiments', ['dataset_id'], unique=False)
        op.create_index('ix_research_experiments_config_fingerprint', 'research_experiments', ['config_fingerprint'], unique=False)
        op.create_index('ix_research_experiments_parent_experiment_id', 'research_experiments', ['parent_experiment_id'], unique=False)

    # 2. Create research_experiment_revisions
    if 'research_experiment_revisions' not in existing_tables:
        op.create_table(
            'research_experiment_revisions',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('experiment_id', sa.String(length=36), nullable=False),
            sa.Column('revision_number', sa.Integer(), nullable=False),
            sa.Column('action', sa.String(length=40), nullable=False),
            sa.Column('previous_status', sa.String(length=24), nullable=True),
            sa.Column('new_status', sa.String(length=24), nullable=False),
            sa.Column('config_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('configuration_snapshot', sa.JSON(), nullable=False),
            sa.Column('diff_summary', sa.JSON(), nullable=True),
            sa.Column('change_reason', sa.Text(), nullable=True),
            sa.Column('actor', sa.String(length=100), nullable=False),
            sa.Column('created_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ['experiment_id'],
                ['research_experiments.id'],
                name='fk_exp_revision_experiment',
                ondelete='RESTRICT',
            ),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('experiment_id', 'revision_number', name='uq_exp_revision_number'),
        )
        op.create_index('ix_research_experiment_revisions_experiment_id', 'research_experiment_revisions', ['experiment_id'], unique=False)

        # Append-only immutability triggers for revision history
        if bind.dialect.name == "sqlite":
            op.execute(sa.text("""
                CREATE TRIGGER IF NOT EXISTS trg_exp_revisions_no_update
                BEFORE UPDATE ON research_experiment_revisions
                BEGIN
                    SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only.');
                END;
            """))
            op.execute(sa.text("""
                CREATE TRIGGER IF NOT EXISTS trg_exp_revisions_no_delete
                BEFORE DELETE ON research_experiment_revisions
                BEGIN
                    SELECT RAISE(ABORT, 'IMMUTABILITY VIOLATION: research_experiment_revisions is strictly append-only.');
                END;
            """))

    # 3. Create research_experiment_results
    if 'research_experiment_results' not in existing_tables:
        op.create_table(
            'research_experiment_results',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('experiment_id', sa.String(length=36), nullable=False),
            sa.Column('gross_pnl_usd', sa.Float(), nullable=True),
            sa.Column('net_pnl_usd', sa.Float(), nullable=True),
            sa.Column('expectancy_usd', sa.Float(), nullable=True),
            sa.Column('profit_factor', sa.Float(), nullable=True),
            sa.Column('profit_factor_status', sa.String(length=40), nullable=True),
            sa.Column('win_rate', sa.Float(), nullable=True),
            sa.Column('max_drawdown_usd', sa.Float(), nullable=True),
            sa.Column('max_drawdown_pct', sa.Float(), nullable=True),
            sa.Column('sharpe_ratio', sa.Float(), nullable=True),
            sa.Column('sortino_ratio', sa.Float(), nullable=True),
            sa.Column('calmar_ratio', sa.Float(), nullable=True),
            sa.Column('confidence_intervals_json', sa.JSON(), nullable=True),
            sa.Column('effective_sample_size', sa.Float(), nullable=True),
            sa.Column('trade_count', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('total_transaction_costs_usd', sa.Float(), nullable=True),
            sa.Column('financing_cost_completeness', sa.String(length=40), nullable=False),
            sa.Column('validation_status', sa.String(length=40), nullable=False),
            sa.Column('cost_model_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('statistical_model_fingerprint', sa.String(length=64), nullable=False),
            sa.Column('execution_evidence_hash', sa.String(length=64), nullable=False),
            sa.Column('recorded_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ['experiment_id'],
                ['research_experiments.id'],
                name='fk_exp_result_experiment',
                ondelete='RESTRICT',
            ),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_research_experiment_results_experiment_id', 'research_experiment_results', ['experiment_id'], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_exp_revisions_no_delete;"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_exp_revisions_no_update;"))

    op.drop_index('ix_research_experiment_results_experiment_id', table_name='research_experiment_results')
    op.drop_table('research_experiment_results')

    op.drop_index('ix_research_experiment_revisions_experiment_id', table_name='research_experiment_revisions')
    op.drop_table('research_experiment_revisions')

    op.drop_index('ix_research_experiments_parent_experiment_id', table_name='research_experiments')
    op.drop_index('ix_research_experiments_config_fingerprint', table_name='research_experiments')
    op.drop_index('ix_research_experiments_dataset_id', table_name='research_experiments')
    op.drop_index('ix_research_experiments_strategy_id', table_name='research_experiments')
    op.drop_index('ix_research_experiments_instrument', table_name='research_experiments')
    op.drop_index('ix_research_experiments_status', table_name='research_experiments')
    op.drop_index('ix_research_experiments_experiment_code', table_name='research_experiments')
    op.drop_index('ix_research_experiments_id', table_name='research_experiments')
    op.drop_table('research_experiments')
