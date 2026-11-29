"""The disclosures shown to users (S3.2.3, California SB 243), in one place.

SB 243 asks for a clear AI disclosure and a notice that companion chatbots may not suit some minors.
The short forms here are what the UI shows at sign-up and at the start of every chat; the long form
is `DISCLOSURES.md`. A test pins that the long form contains the short ones, so the wording cannot
drift between screens. **The exact wording needs legal review before launch** (`VISION.md` §4.4 is marked
[VALIDATE]): change it here and in `DISCLOSURES.md`, and nowhere else.
"""

from typing import Final

AI_NOTICE: Final[str] = "You are chatting with an AI, not a person."

SUITABILITY_NOTICE: Final[str] = (
    "AI companions can feel very real and may not be suitable for some minors. If you are under 18, please "
    "talk to a parent or guardian before using this app."
)
