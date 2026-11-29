"""order companions by when they were really created (S7.2)

`now()` is frozen for a whole transaction, so two companions created together would tie.

Revision ID: a1c7e2f40b36
Revises: f75f55a7d31c
Create Date: 2026-11-30 01:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1c7e2f40b36'
down_revision: Union[str, Sequence[str], None] = 'f75f55a7d31c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column('companions', 'created_at', server_default=sa.text('clock_timestamp()'))


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column('companions', 'created_at', server_default=sa.text('now()'))
