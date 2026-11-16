"""
Phase 5 Milestone 5: Economic Calendar & News Blackout Schema.
Creates economic_calendar_events, economic_event_revisions, and calendar_provider_status tables.

Revision ID: b5e1194a28f1
Revises: a4f1082c91b3
Create Date: 2026-11-16 14:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b5e1194a28f1'
down_revision: Union[str, None] = 'a4f1082c91b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Economic Calendar Master Events Table
    op.create_table(
        'economic_calendar_events',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('canonical_event_id', sa.String(length=120), nullable=False),
        sa.Column('provider_event_id', sa.String(length=120), nullable=False),
        sa.Column('provider_name', sa.String(length=50), nullable=False),
        sa.Column('event_name', sa.String(length=255), nullable=False),
        sa.Column('canonical_event_code', sa.String(length=80), nullable=False),
        sa.Column('currency', sa.String(length=10), nullable=False),
        sa.Column('country', sa.String(length=10), nullable=False, server_default='US'),
        sa.Column('impact_severity', sa.String(length=20), nullable=False),
        sa.Column('scheduled_at_utc', sa.DateTime(timezone=True), nullable=False),
        sa.Column('event_status', sa.String(length=30), nullable=False, server_default='SCHEDULED'),
        sa.Column('actual_value', sa.String(length=50), nullable=True),
        sa.Column('forecast_value', sa.String(length=50), nullable=True),
        sa.Column('previous_value', sa.String(length=50), nullable=True),
        sa.Column('source_url', sa.String(length=500), nullable=True),
        sa.Column('source_timezone', sa.String(length=50), nullable=True),
        sa.Column('source_published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ingested_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('current_revision_id', sa.String(length=36), nullable=False),
        sa.Column('current_revision_number', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('last_verified_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('raw_payload', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('canonical_event_id', name='uq_calendar_canonical_id'),
        sa.UniqueConstraint('provider_name', 'provider_event_id', name='uq_calendar_provider_event'),
        sa.CheckConstraint("impact_severity IN ('HIGH', 'MEDIUM', 'LOW')", name='chk_calendar_impact'),
        sa.CheckConstraint("event_status IN ('SCHEDULED', 'RESCHEDULED', 'CANCELLED', 'RELEASED', 'UNKNOWN')", name='chk_calendar_status')
    )
    with op.batch_alter_table('economic_calendar_events', schema=None) as batch_op:
        batch_op.create_index('ix_cal_canonical_id', ['canonical_event_id'], unique=True)
        batch_op.create_index('ix_cal_provider_event', ['provider_name', 'provider_event_id'], unique=False)
        batch_op.create_index('ix_cal_code', ['canonical_event_code'], unique=False)
        batch_op.create_index('ix_cal_currency', ['currency'], unique=False)
        batch_op.create_index('ix_cal_scheduled', ['scheduled_at_utc'], unique=False)
        batch_op.create_index('ix_cal_ingested', ['ingested_at'], unique=False)
        batch_op.create_index('idx_cal_currency_impact_scheduled', ['currency', 'impact_severity', 'scheduled_at_utc'], unique=False)

    # 2. Immutable Economic Event Revisions Table
    op.create_table(
        'economic_event_revisions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('event_id', sa.String(length=36), nullable=False),
        sa.Column('revision_number', sa.Integer(), nullable=False),
        sa.Column('scheduled_at_utc', sa.DateTime(timezone=True), nullable=False),
        sa.Column('event_status', sa.String(length=30), nullable=False),
        sa.Column('actual_value', sa.String(length=50), nullable=True),
        sa.Column('forecast_value', sa.String(length=50), nullable=True),
        sa.Column('previous_value', sa.String(length=50), nullable=True),
        sa.Column('source_published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ingested_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('effective_from', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('superseded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('change_reason', sa.String(length=255), nullable=True),
        sa.Column('raw_payload', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['event_id'], ['economic_calendar_events.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_id', 'revision_number', name='uq_event_revision_number')
    )
    with op.batch_alter_table('economic_event_revisions', schema=None) as batch_op:
        batch_op.create_index('ix_rev_event_id', ['event_id'], unique=False)
        batch_op.create_index('ix_rev_ingested_at', ['ingested_at'], unique=False)
        batch_op.create_index('ix_rev_superseded_at', ['superseded_at'], unique=False)
        batch_op.create_index('idx_rev_event_pit', ['event_id', 'ingested_at', 'superseded_at'], unique=False)

    # 3. Calendar Provider Status Table
    op.create_table(
        'calendar_provider_status',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('provider_name', sa.String(length=50), nullable=False),
        sa.Column('last_successful_ingestion_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_attempted_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False, server_default='HEALTHY'),
        sa.Column('events_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error_message', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('provider_name', name='uq_calendar_provider_name'),
        sa.CheckConstraint("status IN ('HEALTHY', 'STALE', 'UNAVAILABLE', 'ERROR')", name='chk_provider_status')
    )
    with op.batch_alter_table('calendar_provider_status', schema=None) as batch_op:
        batch_op.create_index('ix_provider_status_name', ['provider_name'], unique=True)


def downgrade() -> None:
    op.drop_table('calendar_provider_status')
    op.drop_table('economic_event_revisions')
    op.drop_table('economic_calendar_events')
