"""usage_events.kind may be media_intent (S8.4: the model reads picture requests, and each call is metered)

Revision ID: e9a4c7b13f52
Revises: d7f3b8e26a19
Create Date: 2026-12-14 23:00:00
"""

from alembic import op

revision = "e9a4c7b13f52"
down_revision = "d7f3b8e26a19"
branch_labels = None
depends_on = None

_OLD = "kind IN ('chat','image','video','memory_extraction','session_summary')"
_NEW = "kind IN ('chat','image','video','memory_extraction','session_summary','media_intent')"


def upgrade() -> None:
    op.drop_constraint("kind_valid", "usage_events", type_="check")
    op.create_check_constraint("kind_valid", "usage_events", _NEW)


def downgrade() -> None:
    op.execute("DELETE FROM usage_events WHERE kind = 'media_intent'")
    op.drop_constraint("kind_valid", "usage_events", type_="check")
    op.create_check_constraint("kind_valid", "usage_events", _OLD)
