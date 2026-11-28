"""Which Ollama models are actually installed.

The catalog lists every Ollama model we know about whenever `OLLAMA_BASE_URL`
is set, but Ollama only serves what has been pulled. Offering an uninstalled
one makes the first message fail with a 404, which breaks the catalog's own
rule of never offering a model that would fail on first use.
"""

import httpx

from src.config import ModelCatalogEntry
from src.services.providers.registry import ProviderId

#: Short: this runs on every model-list request, and a hung Ollama must not hang the UI.
REQUEST_TIMEOUT_SECONDS = 2.0


async def fetch_installed_models(
    base_url: str, client: httpx.AsyncClient | None = None
) -> set[str] | None:
    """Ask Ollama which models it has.

    Args:
        base_url: The OpenAI-compatible base URL, e.g. `http://localhost:11434/v1`.
        client: Injectable for tests.

    Returns:
        The installed model names (e.g. `"dolphin-llama3:latest"`), or `None`
        when Ollama cannot be reached or answers unexpectedly. `None` means
        "unknown", which callers must not treat as "nothing installed".
    """
    url = f"{base_url.rstrip('/')}/models"
    try:
        if client is not None:
            response = await client.get(url)
        else:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as http:
                response = await http.get(url)
        response.raise_for_status()
        return {item["id"] for item in response.json()["data"]}
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None


def is_installed(model: str, installed: set[str]) -> bool:
    """Whether a catalog model name is among the installed ones.

    Ollama names carry a tag (`dolphin-llama3:latest`); a bare catalog name
    means "any tag", while an explicit tag must match exactly.

    Args:
        model: The catalog entry's `model`.
        installed: Names from `fetch_installed_models`.
    """
    if ":" in model:
        return model in installed
    return any(name == model or name.startswith(f"{model}:") for name in installed)


async def filter_to_installed(
    entries: list[ModelCatalogEntry], ollama_base_url: str | None, client: httpx.AsyncClient | None = None
) -> list[ModelCatalogEntry]:
    """Drop Ollama entries whose model is not installed.

    Non-Ollama entries are untouched. If Ollama is unreachable, every entry is
    kept: hiding them would make a stopped server look like a missing feature,
    whereas leaving them visible lets the first message report the real cause.

    Args:
        entries: The enabled text-model catalog.
        ollama_base_url: Configured Ollama URL, if any.
        client: Injectable for tests.

    Returns:
        The entries that should be offered.
    """
    if not ollama_base_url or not any(e.provider_id == ProviderId.OLLAMA for e in entries):
        return entries
    installed = await fetch_installed_models(ollama_base_url, client)
    if installed is None:
        return entries
    return [e for e in entries if e.provider_id != ProviderId.OLLAMA or is_installed(e.model, installed)]
