"""A cheap, dependency-free token estimate shared by prompt budgeting and usage metering.

No tokenizer ships with every provider, so tokens are *estimated*, deliberately pessimistically:
the same number caps prompt sizes (`services/memory_assembly.py`) and prices usage
(`services/usage/`), so both err toward "more than it really is".
"""

from math import ceil
from typing import Final

#: Characters per token. English averages ~4; 3 leaves headroom for other languages and punctuation.
CHARS_PER_TOKEN: Final[int] = 3


def estimate_tokens(text: str) -> int:
    """Return a pessimistic token estimate for `text`.

    Args:
        text: Any string.

    Returns:
        At least 1 for non-empty text, 0 for empty.
    """
    return ceil(len(text) / CHARS_PER_TOKEN)


def tokens_for_chars(chars: int) -> int:
    """The estimate for a text of `chars` characters (when only a running count is kept)."""
    return ceil(chars / CHARS_PER_TOKEN) if chars > 0 else 0
