"""usage_events.kind may be image_retry (S8.11: a picture redone because the first had a second copy of her)

A retry costs as much as a picture, so it is metered and priced like one, but under its own kind: it is our failure, so
it must not use up the user's daily picture allowance (fair use counts kind 'image' only), and the count of these rows
is how often pictures fail the check.

Revision ID: f1c8d2a7b904
Revises: e9a4c7b13f52
Create Date: 2026-12-16 22:00:00
"""

from alembic import op

revision = "f1c8d2a7b904"
down_revision = "e9a4c7b13f52"
branch_labels = None
depends_on = None

_OLD = "kind IN ('chat','image','video','memory_extraction','session_summary','media_intent')"
_NEW = "kind IN ('chat','image','video','memory_extraction','session_summary','media_intent','image_retry')"


def upgrade() -> None:
    op.drop_constraint("kind_valid", "usage_events", type_="check")
    op.create_check_constraint("kind_valid", "usage_events", _NEW)


def downgrade() -> None:
    op.execute("DELETE FROM usage_events WHERE kind = 'image_retry'")
    op.drop_constraint("kind_valid", "usage_events", type_="check")
    op.create_check_constraint("kind_valid", "usage_events", _OLD)
