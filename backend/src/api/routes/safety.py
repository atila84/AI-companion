"""Public safety information (S3.2.1): the crisis protocol SB 243 requires us to publish."""

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/safety", tags=["safety"])

_PROTOCOL_FILE = Path(__file__).resolve().parent.parent.parent / "services" / "safety" / "CRISIS_PROTOCOL.md"


class CrisisProtocol(BaseModel):
    """The published crisis protocol."""

    title: str = Field(description="Document title.")
    markdown: str = Field(description="The full protocol, in Markdown. Public; no authentication.")


@lru_cache
def _read_protocol() -> CrisisProtocol:
    text = _PROTOCOL_FILE.read_text(encoding="utf-8")
    title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("# ")), "Crisis protocol")
    return CrisisProtocol(title=title, markdown=text)


@router.get("/crisis-protocol")
async def crisis_protocol() -> CrisisProtocol:
    """Return the crisis protocol. Public on purpose: SB 243 requires it to be published, and it is the
    first thing a person in distress, or a regulator, should be able to read without signing in."""
    return _read_protocol()
