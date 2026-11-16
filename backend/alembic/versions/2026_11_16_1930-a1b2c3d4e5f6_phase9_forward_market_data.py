"""
Phase 9: Forward Market Data Ingestion, Streaming Causal Bars & Feed Health Persistence.
Creates forward_market_quotes, forward_market_bars, and feed_health_logs tables.

Revision ID: a1b2c3d4e5f6
Revises: f0a1b2c3d4e5
Create Date: 2026-11-16 19:30:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = 'f0a1b2c3d4e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bool_true = sa.true() if bind.dialect.name == "postgresql" else sa.text('1')
    bool_false = sa.false() if bind.dialect.name == "postgresql" else sa.text('0')

    # 1. Create forward_market_quotes table
    op.create_table(
        'forward_market_quotes',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('symbol', sa.String(length=20), nullable=False),
        sa.Column('bid', sa.Float(), nullable=False),
        sa.Column('ask', sa.Float(), nullable=False),
        sa.Column('spread', sa.Float(), nullable=False),
        sa.Column('provider_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('receipt_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('provider_sequence', sa.BigInteger(), nullable=True),
        sa.Column('source_id', sa.String(length=64), nullable=False),
        sa.Column('source_type', sa.String(length=64), nullable=False),
        sa.Column('feed_session_id', sa.String(length=64), nullable=False),
        sa.Column('provenance', sa.String(length=30), nullable=False, server_default='LOCAL_SIMULATION'),
        sa.Column('execution_eligible', sa.Boolean(), nullable=False, server_default=bool_true),
        sa.Column('quality_status', sa.String(length=30), nullable=False, server_default='VALID'),
        sa.Column('fingerprint', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_fwd_quotes_symbol', 'forward_market_quotes', ['symbol'])
    op.create_index('idx_fwd_quotes_provider_ts', 'forward_market_quotes', ['provider_timestamp'])
    op.create_index('idx_fwd_quotes_session', 'forward_market_quotes', ['feed_session_id'])
    op.create_index('idx_fwd_quotes_fingerprint', 'forward_market_quotes', ['fingerprint'])
    op.create_index('idx_fwd_quotes_sym_prov_ts', 'forward_market_quotes', ['symbol', 'provider_timestamp'])
    op.create_index('idx_fwd_quotes_session_seq', 'forward_market_quotes', ['feed_session_id', 'provider_sequence'])

    # 2. Create forward_market_bars table
    op.create_table(
        'forward_market_bars',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('symbol', sa.String(length=20), nullable=False),
        sa.Column('timeframe', sa.String(length=10), nullable=False),
        sa.Column('interval_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('interval_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('first_observation_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_observation_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('bid_open', sa.Float(), nullable=False),
        sa.Column('bid_high', sa.Float(), nullable=False),
        sa.Column('bid_low', sa.Float(), nullable=False),
        sa.Column('bid_close', sa.Float(), nullable=False),
        sa.Column('ask_open', sa.Float(), nullable=False),
        sa.Column('ask_high', sa.Float(), nullable=False),
        sa.Column('ask_low', sa.Float(), nullable=False),
        sa.Column('ask_close', sa.Float(), nullable=False),
        sa.Column('open', sa.Float(), nullable=False),
        sa.Column('high', sa.Float(), nullable=False),
        sa.Column('low', sa.Float(), nullable=False),
        sa.Column('close', sa.Float(), nullable=False),
        sa.Column('tick_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tick_volume', sa.Float(), nullable=False, server_default='0'),
        sa.Column('provenance', sa.String(length=30), nullable=False, server_default='LOCAL_SIMULATION'),
        sa.Column('feed_session_id', sa.String(length=64), nullable=False),
        sa.Column('is_finalized', sa.Boolean(), nullable=False, server_default=bool_false),
        sa.Column('finalized_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_fwd_bars_symbol', 'forward_market_bars', ['symbol'])
    op.create_index('idx_fwd_bars_timeframe', 'forward_market_bars', ['timeframe'])
    op.create_index('idx_fwd_bars_interval_start', 'forward_market_bars', ['interval_start'])
    op.create_index('idx_fwd_bars_sym_tf_start', 'forward_market_bars', ['symbol', 'timeframe', 'interval_start'])

    # 3. Create feed_health_logs table
    op.create_table(
        'feed_health_logs',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('source_id', sa.String(length=64), nullable=False),
        sa.Column('feed_session_id', sa.String(length=64), nullable=False),
        sa.Column('previous_state', sa.String(length=30), nullable=True),
        sa.Column('current_state', sa.String(length=30), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=True),
        sa.Column('latency_ms', sa.Float(), nullable=False, server_default='0'),
        sa.Column('clock_skew_ms', sa.Float(), nullable=False, server_default='0'),
        sa.Column('sequence_gaps', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('invalid_quotes', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('dropped_duplicates', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('details', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_feed_health_session', 'feed_health_logs', ['feed_session_id'])
    op.create_index('idx_feed_health_current_state', 'feed_health_logs', ['current_state'])
    op.create_index('idx_feed_health_created_at', 'feed_health_logs', ['created_at'])


def downgrade() -> None:
    op.drop_table('feed_health_logs')
    op.drop_table('forward_market_bars')
    op.drop_table('forward_market_quotes')
