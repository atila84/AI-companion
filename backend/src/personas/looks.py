"""The faces a user can give a character they write (S7.7).

A preset rather than an upload or free text: every face is a fictional, clearly adult, AI-generated woman we have looked at,
and what pictures of the character look like is our text, not the user's. The key names a file in `frontend/public/portraits/`.

**None for now (S8.15, owner 2026-12-17):** the five presets were removed with the starters they resembled, so a few
characters can be done well, each with a trained face (S8.16). A written character is drawn without a fixed face until
presets come back, made the same way. Adding one is a key here, its `APPEARANCE`, a portrait and `CreatePage.LOOKS`.
"""

from typing import Final, Literal

Look = Literal[""]

#: What pictures of a character with this face should show.
APPEARANCE: Final[dict[str, str]] = {}
