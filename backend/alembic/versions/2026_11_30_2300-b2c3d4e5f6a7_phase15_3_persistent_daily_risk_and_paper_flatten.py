"""
Phase 15.3: Persistent Daily Risk Monitor & Paper Flatten Audit Trail.
Creates daily_risk_sessions and paper_flatten_audits tables with constraints, indexes, and foreign keys.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-30 23:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bool_false = sa.false() if bind.dialect.name == "postgresql" else sa.text('0')
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Create daily_risk_sessions table if not already present
    if 'daily_risk_sessions' not in existing_tables:
        op.create_table(
            'daily_risk_sessions',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('account_id', sa.String(length=36), nullable=False),
            sa.Column('portfolio_id', sa.String(length=36), nullable=False),
            sa.Column('trading_day_key', sa.String(length=20), nullable=False),
            sa.Column('day_boundary_hour_utc', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('day_boundary_minute_utc', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('day_start_utc', sa.DateTime(timezone=True), nullable=False),
            sa.Column('starting_equity', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False),
            sa.Column('peak_equity', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False),
            sa.Column('current_equity', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False),
            sa.Column('realized_pnl', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('unrealized_pnl', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('max_daily_realized_loss_fraction', sa.Numeric(precision=8, scale=6, asdecimal=False), nullable=False, server_default=sa.text('0.020000')),
            sa.Column('max_daily_drawdown_fraction', sa.Numeric(precision=8, scale=6, asdecimal=False), nullable=False, server_default=sa.text('0.030000')),
            sa.Column('circuit_breaker_tripped', sa.Boolean(), nullable=False, server_default=bool_false),
            sa.Column('breached_limit_type', sa.String(length=60), nullable=True),
            sa.Column('breach_reason', sa.Text(), nullable=True),
            sa.Column('tripped_at_utc', sa.DateTime(timezone=True), nullable=True),
            sa.Column('last_updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ['account_id', 'portfolio_id'],
                ['portfolios.account_id', 'portfolios.id'],
                name='fk_daily_risk_sessions_portfolio',
                ondelete='RESTRICT',
            ),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint(
                'account_id', 'portfolio_id', 'trading_day_key',
                name='uq_daily_risk_session_day',
            ),
        )
        op.create_index('ix_daily_risk_sessions_id', 'daily_risk_sessions', ['id'], unique=False)
        op.create_index('ix_daily_risk_sessions_account_id', 'daily_risk_sessions', ['account_id'], unique=False)
        op.create_index('ix_daily_risk_sessions_portfolio_id', 'daily_risk_sessions', ['portfolio_id'], unique=False)
        op.create_index('ix_daily_risk_sessions_trading_day_key', 'daily_risk_sessions', ['trading_day_key'], unique=False)

    # 2. Create paper_flatten_audits table if not already present
    if 'paper_flatten_audits' not in existing_tables:
        op.create_table(
            'paper_flatten_audits',
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('idempotency_key', sa.String(length=100), nullable=False),
            sa.Column('account_id', sa.String(length=36), nullable=False),
            sa.Column('portfolio_id', sa.String(length=36), nullable=False),
            sa.Column('requested_by_user_id', sa.String(length=36), nullable=False),
            sa.Column('reason', sa.Text(), nullable=False),
            sa.Column('execution_mode', sa.String(length=30), nullable=False, server_default='LOCAL_SIMULATION_ONLY'),
            sa.Column('positions_closed_count', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('orders_cancelled_count', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('total_closed_volume_lots', sa.Numeric(precision=14, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('total_gross_pnl_usd', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('total_commission_usd', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('total_slippage_usd', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('total_net_pnl_usd', sa.Numeric(precision=18, scale=4, asdecimal=False), nullable=False, server_default=sa.text('0.0')),
            sa.Column('bid_quote', sa.Numeric(precision=18, scale=5, asdecimal=False), nullable=False),
            sa.Column('ask_quote', sa.Numeric(precision=18, scale=5, asdecimal=False), nullable=False),
            sa.Column('quote_source', sa.String(length=60), nullable=False),
            sa.Column('closed_positions_detail', sa.JSON(), nullable=True),
            sa.Column('executed_at_utc', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ['account_id', 'portfolio_id'],
                ['portfolios.account_id', 'portfolios.id'],
                name='fk_paper_flatten_audit_portfolio',
                ondelete='RESTRICT',
            ),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_paper_flatten_audits_id', 'paper_flatten_audits', ['id'], unique=False)
        op.create_index('ix_paper_flatten_audits_idempotency_key', 'paper_flatten_audits', ['idempotency_key'], unique=True)
        op.create_index('ix_paper_flatten_audits_account_id', 'paper_flatten_audits', ['account_id'], unique=False)
        op.create_index('ix_paper_flatten_audits_portfolio_id', 'paper_flatten_audits', ['portfolio_id'], unique=False)


def downgrade() -> None:
    # 1. Drop paper_flatten_audits
    op.drop_index('ix_paper_flatten_audits_portfolio_id', table_name='paper_flatten_audits')
    op.drop_index('ix_paper_flatten_audits_account_id', table_name='paper_flatten_audits')
    op.drop_index('ix_paper_flatten_audits_idempotency_key', table_name='paper_flatten_audits')
    op.drop_index('ix_paper_flatten_audits_id', table_name='paper_flatten_audits')
    op.drop_table('paper_flatten_audits')

    # 2. Drop daily_risk_sessions
    op.drop_index('ix_daily_risk_sessions_trading_day_key', table_name='daily_risk_sessions')
    op.drop_index('ix_daily_risk_sessions_portfolio_id', table_name='daily_risk_sessions')
    op.drop_index('ix_daily_risk_sessions_account_id', table_name='daily_risk_sessions')
    op.drop_index('ix_daily_risk_sessions_id', table_name='daily_risk_sessions')
    op.drop_table('daily_risk_sessions')
