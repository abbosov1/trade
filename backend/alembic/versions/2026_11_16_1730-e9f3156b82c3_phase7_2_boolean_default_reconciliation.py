"""
Phase 7.2: Reconcile WebSocket Ticket Boolean Default Across SQLite and PostgreSQL.
Explicitly alters ws_tickets.is_consumed column default to boolean false for PostgreSQL,
ensuring existing databases at revision d8e3124f5a61 receive the authoritative boolean default.

Revision ID: e9f3156b82c3
Revises: d8e3124f5a61
Create Date: 2026-11-16 17:30:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e9f3156b82c3'
down_revision: Union[str, None] = 'd8e3124f5a61'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column(
            'ws_tickets',
            'is_consumed',
            server_default=sa.false(),
            existing_type=sa.Boolean(),
            existing_nullable=False,
        )
    elif bind.dialect.name == "sqlite":
        # In SQLite, boolean columns store integers (0/1); default '0' is standard and immutable in place without table rebuild.
        pass


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column(
            'ws_tickets',
            'is_consumed',
            server_default=sa.text('0'),
            existing_type=sa.Boolean(),
            existing_nullable=False,
        )
    elif bind.dialect.name == "sqlite":
        pass
