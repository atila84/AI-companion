"""Public safety information (S3.2.1): the crisis protocol SB 243 requires us to publish."""

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field

from src.services.safety.disclosures import AI_NOTICE, SUITABILITY_NOTICE

router = APIRouter(prefix="/api/safety", tags=["safety"])

_SAFETY_DIR = Path(__file__).resolve().parent.parent.parent / "services" / "safety"
_PROTOCOL_FILE = _SAFETY_DIR / "CRISIS_PROTOCOL.md"
_DISCLOSURES_FILE = _SAFETY_DIR / "DISCLOSURES.md"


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


class Disclosures(BaseModel):
    """What users are told about the AI, who it is for, and taking breaks (SB 243)."""

    ai_notice: str = Field(description="One line: this is an AI, not a person. Shown on every screen.")
    suitability_notice: str = Field(description="One line: may not suit some minors. Shown at sign-up and in each new chat.")
    markdown: str = Field(description="The full 'About this app' text, in Markdown.")


@lru_cache
def _read_disclosures() -> Disclosures:
    return Disclosures(
        ai_notice=AI_NOTICE,
        suitability_notice=SUITABILITY_NOTICE,
        markdown=_DISCLOSURES_FILE.read_text(encoding="utf-8"),
    )


@router.get("/disclosures")
async def disclosures() -> Disclosures:
    """Return the AI and suitability disclosures. Public: they are shown before anyone has an account."""
    return _read_disclosures()
