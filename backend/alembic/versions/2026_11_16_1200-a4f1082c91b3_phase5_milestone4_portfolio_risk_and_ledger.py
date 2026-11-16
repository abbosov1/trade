"""phase5_milestone4_portfolio_risk_and_ledger

Revision ID: a4f1082c91b3
Revises: 99bd408d4bd1
Create Date: 2026-11-16 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4f1082c91b3'
down_revision: Union[str, None] = '99bd408d4bd1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Accounts
    op.create_table(
        'accounts',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('account_number', sa.String(length=50), nullable=False),
        sa.Column('currency', sa.String(length=10), nullable=False, server_default='USD'),
        sa.Column('environment', sa.String(length=20), nullable=False, server_default='paper'),
        sa.Column('status', sa.String(length=30), nullable=False, server_default='ACTIVE'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_number'),
        sa.CheckConstraint("environment IN ('paper', 'backtest', 'live')", name='chk_account_environment'),
        sa.CheckConstraint("status IN ('ACTIVE', 'SUSPENDED', 'DEACTIVATED', 'CLOSED')", name='chk_account_status')
    )
    op.create_index(op.f('ix_accounts_id'), 'accounts', ['id'], unique=False)
    op.create_index(op.f('ix_accounts_user_id'), 'accounts', ['user_id'], unique=False)
    op.create_index(op.f('ix_accounts_account_number'), 'accounts', ['account_number'], unique=True)

    # 2. Portfolios
    op.create_table(
        'portfolios',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('max_heat_fraction', sa.Numeric(precision=8, scale=6), nullable=False, server_default='0.040000'),
        sa.Column('max_gross_exposure_units', sa.Numeric(precision=18, scale=4), nullable=False, server_default='500.0000'),
        sa.Column('max_net_exposure_units', sa.Numeric(precision=18, scale=4), nullable=False, server_default='300.0000'),
        sa.Column('status', sa.String(length=30), nullable=False, server_default='ACTIVE'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'id', name='uq_portfolio_account'),
        sa.CheckConstraint("status IN ('ACTIVE', 'SUSPENDED', 'CLOSED')", name='chk_portfolio_status')
    )
    op.create_index(op.f('ix_portfolios_id'), 'portfolios', ['id'], unique=False)
    op.create_index(op.f('ix_portfolios_account_id'), 'portfolios', ['account_id'], unique=False)

    # 3. Account Ledger Heads
    op.create_table(
        'account_ledger_heads',
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('last_sequence_number', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('last_event_hash', sa.String(length=64), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_ledger_heads_portfolio', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('account_id')
    )

    # 4. Account Ledger Events
    op.create_table(
        'account_ledger_events',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('account_sequence_number', sa.BigInteger(), nullable=False),
        sa.Column('idempotency_key', sa.String(length=100), nullable=False),
        sa.Column('event_type', sa.String(length=50), nullable=False),
        sa.Column('signed_amount', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('currency', sa.String(length=10), nullable=False),
        sa.Column('original_amount', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('original_currency', sa.String(length=10), nullable=False),
        sa.Column('fx_rate', sa.Numeric(precision=18, scale=8), nullable=False, server_default='1.00000000'),
        sa.Column('fx_rate_provenance', sa.JSON(), nullable=False),
        sa.Column('posted_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('related_entity_type', sa.String(length=50), nullable=True),
        sa.Column('related_entity_id', sa.String(length=36), nullable=True),
        sa.Column('reversal_of_event_id', sa.String(length=36), nullable=True),
        sa.Column('prev_event_hash', sa.String(length=64), nullable=False),
        sa.Column('event_hash', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_ledger_events_portfolio', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['reversal_of_event_id'], ['account_ledger_events.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'account_sequence_number', name='uq_account_ledger_seq'),
        sa.UniqueConstraint('idempotency_key'),
        sa.UniqueConstraint('reversal_of_event_id', name='uq_reversal_single_target'),
        sa.CheckConstraint(
            "event_type IN ('INITIAL_CAPITAL_ALLOCATION', 'CASH_DEPOSIT', 'CASH_WITHDRAWAL', "
            "'TRADE_SETTLEMENT', 'COMMISSION_FEE', 'FINANCING_SWAP', "
            "'CORRECTION_REVERSAL', 'BALANCE_ADJUSTMENT')",
            name='chk_ledger_event_type'
        )
    )
    op.create_index(op.f('ix_account_ledger_events_id'), 'account_ledger_events', ['id'], unique=False)
    op.create_index(op.f('ix_account_ledger_events_account_id'), 'account_ledger_events', ['account_id'], unique=False)
    op.create_index(op.f('ix_account_ledger_events_portfolio_id'), 'account_ledger_events', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_account_ledger_events_idempotency_key'), 'account_ledger_events', ['idempotency_key'], unique=True)
    op.create_index(op.f('ix_account_ledger_events_posted_at'), 'account_ledger_events', ['posted_at'], unique=False)
    op.create_index('idx_ledger_events_account_posted', 'account_ledger_events', ['account_id', 'portfolio_id', 'posted_at'], unique=False)

    # 5. Account Position Heads
    op.create_table(
        'account_position_heads',
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('last_position_sequence', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_position_heads_portfolio', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('account_id')
    )

    # 6. Account Snapshots
    op.create_table(
        'account_snapshots',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('snapshot_sequence', sa.BigInteger(), nullable=False),
        sa.Column('valuation_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('bundle_id', sa.String(length=64), nullable=False),
        sa.Column('settled_balance', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('unrealized_pnl', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('total_equity', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('peak_equity', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('current_drawdown_fraction', sa.Numeric(precision=8, scale=6), nullable=False),
        sa.Column('committed_portfolio_heat', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('portfolio_heat_fraction', sa.Numeric(precision=8, scale=6), nullable=False),
        sa.Column('total_margin_used', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('available_margin', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('margin_headroom', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('gross_exposure_units', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('net_exposure_units', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('open_positions_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('pending_orders_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('quote_symbol', sa.String(length=20), nullable=False),
        sa.Column('quote_bid', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('quote_ask', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('quote_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('quote_source_sequence', sa.BigInteger(), nullable=True),
        sa.Column('fx_pair', sa.String(length=20), nullable=False, server_default='USDUSD'),
        sa.Column('fx_rate', sa.Numeric(precision=18, scale=8), nullable=False, server_default='1.00000000'),
        sa.Column('fx_timestamp', sa.DateTime(timezone=True), nullable=False),
        sa.Column('fx_source_sequence', sa.BigInteger(), nullable=True),
        sa.Column('ledger_sequence_watermark', sa.BigInteger(), nullable=False),
        sa.Column('position_sequence_watermark', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_snapshots_portfolio', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'snapshot_sequence', name='uq_account_snapshot_seq'),
        sa.UniqueConstraint('bundle_id')
    )
    op.create_index(op.f('ix_account_snapshots_id'), 'account_snapshots', ['id'], unique=False)
    op.create_index(op.f('ix_account_snapshots_account_id'), 'account_snapshots', ['account_id'], unique=False)
    op.create_index(op.f('ix_account_snapshots_portfolio_id'), 'account_snapshots', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_account_snapshots_valuation_timestamp'), 'account_snapshots', ['valuation_timestamp'], unique=False)
    op.create_index(op.f('ix_account_snapshots_bundle_id'), 'account_snapshots', ['bundle_id'], unique=True)
    op.create_index('idx_snapshots_val_time', 'account_snapshots', ['account_id', 'valuation_timestamp'], unique=False)

    # 7. Account Cash Flows
    op.create_table(
        'account_cash_flows',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('ledger_event_id', sa.String(length=36), nullable=False),
        sa.Column('flow_category', sa.String(length=50), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('currency', sa.String(length=10), nullable=False),
        sa.Column('realized_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('reference_id', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_cash_flows_portfolio', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['ledger_event_id'], ['account_ledger_events.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("flow_category IN ('SETTLEMENT', 'COMMISSION', 'SWAP', 'DEPOSIT', 'WITHDRAWAL')", name='chk_cash_flow_category')
    )
    op.create_index(op.f('ix_account_cash_flows_id'), 'account_cash_flows', ['id'], unique=False)
    op.create_index(op.f('ix_account_cash_flows_account_id'), 'account_cash_flows', ['account_id'], unique=False)
    op.create_index(op.f('ix_account_cash_flows_portfolio_id'), 'account_cash_flows', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_account_cash_flows_ledger_event_id'), 'account_cash_flows', ['ledger_event_id'], unique=False)

    # 8. Platform Risk State
    op.create_table(
        'platform_risk_state',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('state_machine_enum', sa.String(length=50), nullable=False, server_default='NORMAL'),
        sa.Column('is_halted', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('consecutive_losses', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cooldown_probation_active', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('cooldown_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('probation_clean_bars_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('probation_winning_trades_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('drawdown_tier', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('volatility_regime', sa.String(length=30), nullable=False, server_default='NORMAL'),
        sa.Column('active_triggers_mask', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('state_version', sa.BigInteger(), nullable=False, server_default='1'),
        sa.Column('last_updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_risk_state_portfolio', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'portfolio_id', name='uq_platform_risk_portfolio'),
        sa.CheckConstraint(
            "state_machine_enum IN ('NORMAL', 'HEAT_WARNING', 'DRAWDOWN_THROTTLED', 'VOLATILITY_RESTRICTED', 'COOLDOWN', 'PROBATIONARY_RECOVERY', 'HALTED')",
            name='chk_risk_state_enum'
        ),
        sa.CheckConstraint("drawdown_tier BETWEEN 0 AND 3", name='chk_drawdown_tier')
    )
    op.create_index(op.f('ix_platform_risk_state_id'), 'platform_risk_state', ['id'], unique=False)

    # 9. Active Risk Triggers
    op.create_table(
        'active_risk_triggers',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('trigger_type', sa.String(length=60), nullable=False),
        sa.Column('severity', sa.String(length=20), nullable=False),
        sa.Column('fault_domain', sa.String(length=30), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='1'),
        sa.Column('is_administrative', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('triggered_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cleared_by_admin', sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_active_triggers_portfolio', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("severity IN ('WARNING', 'RESTRICTION', 'HALT')", name='chk_trigger_severity'),
        sa.CheckConstraint("fault_domain IN ('FEED_TRANSIENT', 'FEED_INTEGRITY', 'PORTFOLIO_LIMIT', 'ACCOUNTING_CORRUPTION', 'ADMIN_MANUAL')", name='chk_trigger_fault_domain')
    )
    op.create_index(op.f('ix_active_risk_triggers_id'), 'active_risk_triggers', ['id'], unique=False)
    op.create_index(op.f('ix_active_risk_triggers_account_id'), 'active_risk_triggers', ['account_id'], unique=False)
    op.create_index(op.f('ix_active_risk_triggers_portfolio_id'), 'active_risk_triggers', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_active_risk_triggers_is_active'), 'active_risk_triggers', ['is_active'], unique=False)

    # 10. Orders
    op.create_table(
        'orders',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('signal_id', sa.String(length=36), nullable=True),
        sa.Column('symbol', sa.String(length=20), nullable=False),
        sa.Column('side', sa.String(length=10), nullable=False),
        sa.Column('order_type', sa.String(length=20), nullable=False, server_default='MARKET'),
        sa.Column('status', sa.String(length=30), nullable=False, server_default='PENDING_RESERVATION'),
        sa.Column('requested_volume', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('filled_volume', sa.Numeric(precision=12, scale=4), nullable=False, server_default='0.0000'),
        sa.Column('remaining_volume', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('entry_price_target', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('stop_loss_price', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('take_profit_price', sa.Numeric(precision=18, scale=5), nullable=True),
        sa.Column('spec_fingerprint', sa.String(length=64), nullable=True),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_orders_portfolio', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['signal_id'], ['signals.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'portfolio_id', 'id', name='uq_account_order'),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name='chk_order_side'),
        sa.CheckConstraint("status IN ('PENDING_RESERVATION', 'RESERVED', 'SUBMITTED', 'PARTIALLY_FILLED', 'FILLED', 'CANCELLED', 'EXPIRED', 'REJECTED')", name='chk_order_status')
    )
    op.create_index(op.f('ix_orders_id'), 'orders', ['id'], unique=False)
    op.create_index(op.f('ix_orders_account_id'), 'orders', ['account_id'], unique=False)
    op.create_index(op.f('ix_orders_portfolio_id'), 'orders', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_orders_status'), 'orders', ['status'], unique=False)

    # 11. Risk Reservations
    op.create_table(
        'risk_reservations',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('order_id', sa.String(length=36), nullable=False),
        sa.Column('reserved_stop_risk', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('reserved_margin', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('reserved_gross_units', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('reserved_net_units', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False, server_default='ACTIVE'),
        sa.Column('reserved_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_reservations_portfolio', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('order_id'),
        sa.CheckConstraint("status IN ('ACTIVE', 'PARTIALLY_CONSUMED', 'CONSUMED', 'RELEASED', 'EXPIRED')", name='chk_reservation_status')
    )
    op.create_index(op.f('ix_risk_reservations_id'), 'risk_reservations', ['id'], unique=False)
    op.create_index(op.f('ix_risk_reservations_account_id'), 'risk_reservations', ['account_id'], unique=False)
    op.create_index(op.f('ix_risk_reservations_portfolio_id'), 'risk_reservations', ['portfolio_id'], unique=False)

    # 12. Positions
    op.create_table(
        'positions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('symbol', sa.String(length=20), nullable=False),
        sa.Column('side', sa.String(length=10), nullable=False),
        sa.Column('open_volume', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('remaining_volume', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('volume_weighted_entry_price', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('current_stop_loss', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('current_take_profit', sa.Numeric(precision=18, scale=5), nullable=True),
        sa.Column('total_committed_risk', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('spec_fingerprint', sa.String(length=64), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=False, server_default='OPEN'),
        sa.Column('opened_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_positions_portfolio', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'portfolio_id', 'id', name='uq_account_position'),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name='chk_position_side'),
        sa.CheckConstraint("status IN ('OPEN', 'PARTIALLY_CLOSED', 'CLOSED')", name='chk_position_status')
    )
    op.create_index(op.f('ix_positions_id'), 'positions', ['id'], unique=False)
    op.create_index(op.f('ix_positions_account_id'), 'positions', ['account_id'], unique=False)
    op.create_index(op.f('ix_positions_portfolio_id'), 'positions', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_positions_status'), 'positions', ['status'], unique=False)

    # 13. Fills
    op.create_table(
        'fills',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('position_id', sa.String(length=36), nullable=False),
        sa.Column('order_id', sa.String(length=36), nullable=False),
        sa.Column('tranche_index', sa.Integer(), nullable=False),
        sa.Column('fill_volume', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('fill_price', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('approved_tranche_risk', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('actual_fill_stop_risk', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('committed_tranche_risk', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('commission_paid', sa.Numeric(precision=18, scale=4), nullable=False, server_default='0.0000'),
        sa.Column('filled_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('broker_execution_id', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_fills_portfolio', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['position_id'], ['positions.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('position_id', 'tranche_index', name='uq_position_tranche')
    )
    op.create_index(op.f('ix_fills_id'), 'fills', ['id'], unique=False)
    op.create_index(op.f('ix_fills_account_id'), 'fills', ['account_id'], unique=False)
    op.create_index(op.f('ix_fills_portfolio_id'), 'fills', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_fills_position_id'), 'fills', ['position_id'], unique=False)
    op.create_index(op.f('ix_fills_order_id'), 'fills', ['order_id'], unique=False)

    # 14. Trade Settlements
    op.create_table(
        'trade_settlements',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('account_id', sa.String(length=36), nullable=False),
        sa.Column('portfolio_id', sa.String(length=36), nullable=False),
        sa.Column('position_id', sa.String(length=36), nullable=False),
        sa.Column('ledger_event_id', sa.String(length=36), nullable=False),
        sa.Column('closed_volume', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('closing_price', sa.Numeric(precision=18, scale=5), nullable=False),
        sa.Column('gross_realized_pnl', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('total_commission', sa.Numeric(precision=18, scale=4), nullable=False, server_default='0.0000'),
        sa.Column('total_financing_swap', sa.Numeric(precision=18, scale=4), nullable=False, server_default='0.0000'),
        sa.Column('net_realized_pnl', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('settled_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['account_id', 'portfolio_id'], ['portfolios.account_id', 'portfolios.id'], name='fk_settlements_portfolio', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['position_id'], ['positions.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['ledger_event_id'], ['account_ledger_events.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_trade_settlements_id'), 'trade_settlements', ['id'], unique=False)
    op.create_index(op.f('ix_trade_settlements_account_id'), 'trade_settlements', ['account_id'], unique=False)
    op.create_index(op.f('ix_trade_settlements_portfolio_id'), 'trade_settlements', ['portfolio_id'], unique=False)
    op.create_index(op.f('ix_trade_settlements_position_id'), 'trade_settlements', ['position_id'], unique=False)
    op.create_index(op.f('ix_trade_settlements_ledger_event_id'), 'trade_settlements', ['ledger_event_id'], unique=False)

    # 15. Modify existing trades and risk_events to add account_id and portfolio_id
    with op.batch_alter_table('trades', schema=None) as batch_op:
        batch_op.add_column(sa.Column('account_id', sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column('portfolio_id', sa.String(length=36), nullable=True))
        batch_op.create_foreign_key('fk_trades_account', 'accounts', ['account_id'], ['id'], ondelete='RESTRICT')
        batch_op.create_index('ix_trades_account_id', ['account_id'], unique=False)
        batch_op.create_index('ix_trades_portfolio_id', ['portfolio_id'], unique=False)

    with op.batch_alter_table('risk_events', schema=None) as batch_op:
        batch_op.add_column(sa.Column('account_id', sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column('portfolio_id', sa.String(length=36), nullable=True))
        batch_op.create_foreign_key('fk_risk_events_account', 'accounts', ['account_id'], ['id'], ondelete='RESTRICT')
        batch_op.create_index('ix_risk_events_account_id', ['account_id'], unique=False)
        batch_op.create_index('ix_risk_events_portfolio_id', ['portfolio_id'], unique=False)

    # 16. Database-Enforced Immutability Triggers on account_ledger_events
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("""
            CREATE OR REPLACE FUNCTION trg_protect_account_ledger_immutability()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'CRITICAL INTEGRITY VIOLATION: account_ledger_events is append-only. UPDATE, DELETE, and TRUNCATE are prohibited.';
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            CREATE TRIGGER trg_account_ledger_immutable
            BEFORE UPDATE OR DELETE OR TRUNCATE ON account_ledger_events
            FOR EACH STATEMENT EXECUTE FUNCTION trg_protect_account_ledger_immutability();
        """)
    elif bind.dialect.name == "sqlite":
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_account_ledger_no_update
            BEFORE UPDATE ON account_ledger_events
            BEGIN
                SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: account_ledger_events is append-only. UPDATE is prohibited.');
            END;
        """)
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_account_ledger_no_delete
            BEFORE DELETE ON account_ledger_events
            BEGIN
                SELECT RAISE(FAIL, 'CRITICAL INTEGRITY VIOLATION: account_ledger_events is append-only. DELETE is prohibited.');
            END;
        """)


def downgrade() -> None:
    # Safe downgrade: Check if financial records exist before dropping
    bind = op.get_bind()
    has_events = False
    try:
        res = bind.execute(sa.text("SELECT COUNT(*) FROM account_ledger_events")).scalar()
        if res and res > 0:
            has_events = True
    except Exception:
        pass

    if has_events:
        raise RuntimeError("Safe downgrade violation: Cannot drop populated financial ledger history.")

    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_account_ledger_immutable ON account_ledger_events;")
        op.execute("DROP FUNCTION IF EXISTS trg_protect_account_ledger_immutability();")
    elif bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_account_ledger_no_update;")
        op.execute("DROP TRIGGER IF EXISTS trg_account_ledger_no_delete;")

    with op.batch_alter_table('risk_events', schema=None) as batch_op:
        batch_op.drop_index('ix_risk_events_portfolio_id')
        batch_op.drop_index('ix_risk_events_account_id')
        batch_op.drop_constraint('fk_risk_events_account', type_='foreignkey')
        batch_op.drop_column('portfolio_id')
        batch_op.drop_column('account_id')

    with op.batch_alter_table('trades', schema=None) as batch_op:
        batch_op.drop_index('ix_trades_portfolio_id')
        batch_op.drop_index('ix_trades_account_id')
        batch_op.drop_constraint('fk_trades_account', type_='foreignkey')
        batch_op.drop_column('portfolio_id')
        batch_op.drop_column('account_id')

    op.drop_table('trade_settlements')
    op.drop_table('fills')
    op.drop_table('positions')
    op.drop_table('risk_reservations')
    op.drop_table('orders')
    op.drop_table('active_risk_triggers')
    op.drop_table('platform_risk_state')
    op.drop_table('account_cash_flows')
    op.drop_table('account_snapshots')
    op.drop_table('account_position_heads')
    op.drop_table('account_ledger_events')
    op.drop_table('account_ledger_heads')
    op.drop_table('portfolios')
    op.drop_table('accounts')
