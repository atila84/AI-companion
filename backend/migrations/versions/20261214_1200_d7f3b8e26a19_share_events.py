"""share events and report suspension (S5.4)

`share_events` records that a shared character was viewed, copied or reported, never any text. Both foreign keys
are SET NULL so the counts survive deleting the person or the character.

Revision ID: d7f3b8e26a19
Revises: b5e2a9c41d07
Create Date: 2026-12-14 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'd7f3b8e26a19'
down_revision: Union[str, Sequence[str], None] = 'b5e2a9c41d07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create `share_events`; add the suspension and review stamps to `personas`."""
    op.add_column('personas', sa.Column('share_suspended_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('personas', sa.Column('share_reviewed_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        'share_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('kind', sa.String(length=8), nullable=False),
        sa.Column('persona_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('personas.id', ondelete='SET NULL'), nullable=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('new_account', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('reason', sa.String(length=16), nullable=True),
        sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('clock_timestamp()')),
        sa.CheckConstraint("kind IN ('view','copy','report')", name='kind_valid'),
        sa.CheckConstraint("(kind = 'report') = (reason IS NOT NULL)", name='reason_only_on_reports'),
    )
    op.create_index('ix_share_events_occurred_at', 'share_events', ['occurred_at'])
    op.create_index('ix_share_events_persona_kind', 'share_events', ['persona_id', 'kind'])


def downgrade() -> None:
    """Drop `share_events` and the persona stamps."""
    op.drop_index('ix_share_events_persona_kind', table_name='share_events')
    op.drop_index('ix_share_events_occurred_at', table_name='share_events')
    op.drop_table('share_events')
    op.drop_column('personas', 'share_reviewed_at')
    op.drop_column('personas', 'share_suspended_at')
