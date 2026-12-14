"""The `CompanionModelProvider` interface.

This is the single most important architectural seam in the project (SPEC.md
§2): no code outside this module and its concrete implementations may know
which LLM backend is in use. `ChatService` depends only on
`CompanionModelProvider`; adding a second backend (e.g. a hosted open-model
API for the romantic/sexual/intimate mode) means writing a new class here,
not a new code path elsewhere.
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from pydantic import BaseModel, Field

from src.models.chat import ChatMessage
from src.personas.base import PersonaConfig


class TokenReport(BaseModel):
    """What the vendor says a call used. Filled in by a provider **when the vendor reports it**, so usage can be
    metered from real counts and fall back to an estimate only when it did not (`None`)."""

    input_tokens: int | None = None
    output_tokens: int | None = None


class ProviderConfig(BaseModel):
    """Provider-agnostic generation settings for a single request.

    Fields are deliberately limited to the lowest common denominator across
    backends. A setting only one backend understands does not belong here.

    Attributes:
        model: Backend-specific model identifier.
        max_tokens: Maximum tokens to generate for the reply.
        temperature: Sampling randomness; `None` leaves the backend's default (chat does). A decision task sets 0, so
            the same question gets the same answer (S8.4).
    """

    model: str
    max_tokens: int = Field(default=1024, gt=0)
    temperature: float | None = Field(default=None, ge=0, le=1)
    #: The catalog entry this resolved from, so usage can be priced (S4.2.1). `None` when unknown.
    catalog_id: str | None = None
    extraction_examples: bool = False
    """Whether fact extraction should show this model worked examples (a measured property of the model)."""
    #: Out-parameter: the provider writes the vendor's token counts here once the stream ends. A caller that wants
    #: them gives each request its own (`model_copy(update={"report": TokenReport()})`); never share one.
    report: TokenReport = Field(default_factory=TokenReport, exclude=True)


class CompanionModelProvider(ABC):
    """Abstraction every LLM backend implements."""

    @abstractmethod
    def stream_reply(
        self,
        messages: list[ChatMessage],
        persona: PersonaConfig,
        config: ProviderConfig,
    ) -> AsyncIterator[str]:
        """Stream a companion reply for the given conversation.

        Args:
            messages: Full conversation history, oldest first, ending with
                the latest user turn.
            persona: The persona whose system prompt should wrap the request.
            config: Model and generation parameters for this request.

        Yields:
            Successive text fragments (not full messages) as they arrive
            from the backend.

        Raises:
            ProviderConfigError: The backend is misconfigured.
            ProviderAPIError: The backend call failed.
        """
        raise NotImplementedError
        yield  # pragma: no cover - makes this an async generator for type checkers
