"""The faces a user can give a character they write (S7.7).

A preset rather than an upload or free text: every face is a fictional, clearly adult, AI-generated woman we have looked at,
and what pictures of the character look like is our text, not the user's. The key names a file in `frontend/public/portraits/`.
"""

from typing import Final, Literal

Look = Literal["", "amber", "birch", "coral", "dusk", "dune"]

#: What pictures of a character with this face should show.
APPEARANCE: Final[dict[str, str]] = {
    "amber": "woman, 32 years old, long wavy chestnut hair, brown eyes, dark green sweater",
    "birch": "woman, 36 years old, dark wavy hair, elegant black blouse, long earrings",
    "coral": "woman, 30 years old, dark curly hair, warm brown skin, white sleeveless blouse",
    "dusk": "East Asian woman, 30 years old, short black hair, red lipstick, burgundy velvet coat",
    "dune": "Black woman, 33 years old, big natural curly hair, embroidered linen top",
}
