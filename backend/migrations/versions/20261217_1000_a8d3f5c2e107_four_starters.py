"""four starters (S8.15): keep Mara, Zara, Iris and Nora; delete the other starters and the preset faces

Owner, 2026-12-17: a few characters done well (each gets a trained face, S8.16) instead of fifteen. Deleted: the starters
Jun, Lena, Sol, Thea, Storyteller and Romantic Partner, and the companions playing them (their chats and memory go by
cascade: there is no production yet). The hidden `companion` starter stays: it is the default when no companion is named.
The five preset faces for written characters (amber, birch, coral, dusk, dune) are gone too: a written character that
used one keeps everything but its face.

Not reversible: the deleted characters, chats and memory cannot be brought back by a downgrade.

Revision ID: a8d3f5c2e107
Revises: f1c8d2a7b904
Create Date: 2026-12-17 10:00:00
"""

from alembic import op

revision = "a8d3f5c2e107"
down_revision = "f1c8d2a7b904"
branch_labels = None
depends_on = None

_GONE = "('jun', 'lena', 'sol', 'thea', 'storyteller', 'romantic-partner')"
_PRESETS = "('amber', 'birch', 'coral', 'dusk', 'dune')"


def upgrade() -> None:
    op.execute(
        f"DELETE FROM companions WHERE persona_id IN (SELECT id FROM personas WHERE user_id IS NULL AND slug IN {_GONE})"
    )
    op.execute(f"DELETE FROM personas WHERE user_id IS NULL AND slug IN {_GONE}")
    op.execute(f"UPDATE personas SET avatar_key = '', appearance = '' WHERE user_id IS NOT NULL AND avatar_key IN {_PRESETS}")


def downgrade() -> None:
    """Nothing to undo in the schema; the deleted rows are not restored (see the module docstring)."""
