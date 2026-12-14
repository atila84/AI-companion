"""shareable personas (S5.2): an unguessable link token on a custom persona

NULL means not shared. Unsharing sets it back to NULL, so an old link stops working; sharing again makes a new one.

Revision ID: b5e2a9c41d07
Revises: c4d81f0a6b52
Create Date: 2026-12-14 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b5e2a9c41d07'
down_revision: Union[str, Sequence[str], None] = 'c4d81f0a6b52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add `personas.share_token` (unique, nullable)."""
    op.add_column('personas', sa.Column('share_token', sa.String(length=64), nullable=True))
    op.create_unique_constraint('uq_personas_share_token', 'personas', ['share_token'])


def downgrade() -> None:
    """Drop `personas.share_token`; every shared link stops working."""
    op.drop_constraint('uq_personas_share_token', 'personas', type_='unique')
    op.drop_column('personas', 'share_token')
