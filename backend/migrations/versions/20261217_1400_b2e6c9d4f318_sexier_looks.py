"""sexier looks (S8.17): each starter's appearance text dresses her like a companion, not a profile photo

Owner, 2026-12-17: "this is an AI companion, not LinkedIn or Tinder". Only the clothing part changes (plus a body line);
every clothing word is one `media_policy._OUTFIT` knows, so an explicit picture still drops the outfit.

Revision ID: b2e6c9d4f318
Revises: a8d3f5c2e107
Create Date: 2026-12-17 14:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2e6c9d4f318"
down_revision: str | None = "a8d3f5c2e107"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW: dict[str, str] = {
    "mara": "woman, 31 years old, long curly dark auburn hair, brown eyes, curvy figure, low-cut emerald silk dress",
    "nora": "woman, 34 years old, shoulder length wavy blonde hair, blue eyes, slim athletic figure, "
            "white shirt unbuttoned low, tight jeans",
    "iris": "East Asian woman, 29 years old, sleek black bob haircut with bangs, red lipstick, slim figure, "
            "short black satin slip dress",
    "zara": "Black woman, 27 years old, big natural curly hair, toned figure, gold hoop earrings, "
            "cropped black top and tight leather skirt",
}
_OLD: dict[str, str] = {
    "mara": "woman, 31 years old, long curly dark auburn hair, brown eyes, green knit sweater",
    "nora": "woman, 34 years old, shoulder length wavy blonde hair, blue eyes, navy sweater",
    "iris": "East Asian woman, 29 years old, sleek black bob haircut with bangs, burgundy velvet jacket",
    "zara": "Black woman, 27 years old, big natural curly hair, dark sleeveless top",
}


def _set(texts: dict[str, str]) -> None:
    for slug, appearance in texts.items():
        op.execute(sa.text("UPDATE personas SET appearance = :a WHERE user_id IS NULL AND slug = :s")
                   .bindparams(a=appearance, s=slug))


def upgrade() -> None:
    """Dress the four starters for a companion app."""
    _set(_NEW)


def downgrade() -> None:
    """Put the S7.3 texts back."""
    _set(_OLD)
