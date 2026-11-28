"""Unit tests for filtering the model catalog to what Ollama has installed."""

import httpx
import pytest

from src.config import ModelCatalogEntry
from src.services.ollama_inventory import fetch_installed_models, filter_to_installed, is_installed
from src.services.providers.registry import ProviderId

BASE = "http://ollama.local:11434/v1"


def _entry(provider: ProviderId, model: str) -> ModelCatalogEntry:
    return ModelCatalogEntry(
        id=f"{provider.value}/{model}", provider_id=provider, model=model, display_name=model, cost_tier="free"
    )


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


def _models_response(*names: str) -> httpx.Response:
    return httpx.Response(200, json={"object": "list", "data": [{"id": n} for n in names]})


@pytest.mark.parametrize(
    "model,installed,expected",
    [
        ("dolphin-llama3", {"dolphin-llama3:latest"}, True),
        ("dolphin-mixtral", {"dolphin-llama3:latest"}, False),
        ("dolphin-llama3:8b", {"dolphin-llama3:latest"}, False),
        ("dolphin-llama3:8b", {"dolphin-llama3:8b"}, True),
        ("dolphin", {"dolphin-llama3:latest"}, False),  # a prefix of another model's name is not a match
        ("dolphin-llama3", set(), False),
    ],
)
def test_is_installed(model: str, installed: set[str], expected: bool) -> None:
    assert is_installed(model, installed) is expected


async def test_fetch_installed_models_reads_the_openai_compatible_listing() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return _models_response("dolphin-llama3:latest", "llama3:8b")

    result = await fetch_installed_models(BASE + "/", _client(httpx.MockTransport(handler)))

    assert result == {"dolphin-llama3:latest", "llama3:8b"}
    assert seen == [f"{BASE}/models"]


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500), httpx.Response(200, text="not json"), httpx.Response(200, json={"unexpected": 1})],
)
async def test_fetch_returns_none_when_ollama_misbehaves(response: httpx.Response) -> None:
    assert await fetch_installed_models(BASE, _client(httpx.MockTransport(lambda r: response))) is None


async def test_fetch_returns_none_when_ollama_is_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert await fetch_installed_models(BASE, _client(httpx.MockTransport(handler))) is None


async def test_uninstalled_ollama_models_are_dropped_and_others_untouched() -> None:
    entries = [
        _entry(ProviderId.CLAUDE, "claude-opus-5"),
        _entry(ProviderId.OLLAMA, "dolphin-mixtral"),
        _entry(ProviderId.OLLAMA, "dolphin-llama3"),
    ]
    client = _client(httpx.MockTransport(lambda r: _models_response("dolphin-llama3:latest")))

    result = await filter_to_installed(entries, BASE, client)

    assert [e.model for e in result] == ["claude-opus-5", "dolphin-llama3"]


async def test_nothing_is_hidden_when_ollama_cannot_be_reached() -> None:
    """A stopped server must not look like a missing feature."""
    entries = [_entry(ProviderId.OLLAMA, "dolphin-mixtral")]

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert await filter_to_installed(entries, BASE, _client(httpx.MockTransport(handler))) == entries


async def test_ollama_is_not_contacted_when_there_are_no_ollama_entries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call Ollama")

    entries = [_entry(ProviderId.CLAUDE, "claude-opus-5")]

    assert await filter_to_installed(entries, BASE, _client(httpx.MockTransport(handler))) == entries


async def test_no_base_url_means_no_filtering() -> None:
    entries = [_entry(ProviderId.OLLAMA, "dolphin-mixtral")]

    assert await filter_to_installed(entries, None) == entries
