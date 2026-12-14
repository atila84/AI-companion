"""Where the published texts live, defined once for the API and the prerendered site (S5.1), so they cannot differ."""

from pathlib import Path
from typing import Final

_SRC: Final[Path] = Path(__file__).resolve().parent.parent.parent
CRISIS_PROTOCOL_FILE: Final[Path] = _SRC / "services" / "safety" / "CRISIS_PROTOCOL.md"
DISCLOSURES_FILE: Final[Path] = _SRC / "services" / "safety" / "DISCLOSURES.md"
TERMS_FILE: Final[Path] = _SRC / "legal" / "TERMS.md"
PRIVACY_FILE: Final[Path] = _SRC / "legal" / "PRIVACY.md"
