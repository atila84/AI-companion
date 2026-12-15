"""Talking to a local ComfyUI server: shared by the video provider and the picture provider (S8.7).

ComfyUI has no single "generate" endpoint. Its API is a three-step dance:

1. `POST /prompt` with a complete workflow graph; returns a `prompt_id`.
2. Poll `GET /history/{prompt_id}` until the execution appears.
3. `GET /view?filename=…` to fetch the rendered file's bytes.

**Workflow graphs are files, not code.** Graphs differ per model and per ComfyUI version, so a provider runs a graph
exported from the ComfyUI GUI (Workflow -> Export (API)) that carries text placeholders such as `{prompt}`, which are
substituted per request (`load_workflow`).

Seeds are *not* a placeholder: ComfyUI's seed widgets are numeric, so there is no way to type one into the GUI before
exporting. Every `seed`/`noise_seed` input is randomised instead. This is not cosmetic: ComfyUI caches by graph hash, so a
fixed seed makes a repeated prompt return the *same* cached result instead of generating a new one.

This module knows ComfyUI's API and nothing about which backend a request is for; it lives beside the providers that use it.
"""

import asyncio
import json
import random
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from src.services.providers.exceptions import ProviderAPIError, ProviderConfigError

PROMPT_PLACEHOLDER = "{prompt}"

# Input names ComfyUI's samplers use for their seed.
_SEED_INPUT_NAMES = ("seed", "noise_seed")

POLL_INTERVAL_SECONDS = 2.0


class RenderedFile(BaseModel):
    """One file ComfyUI produced."""

    filename: str = Field(description="The name ComfyUI saved it under; its suffix tells the type.")
    content: bytes = Field(description="The file's bytes.")


def load_workflow(path: Path, values: Mapping[str, str], required: tuple[str, ...]) -> dict[str, Any]:
    """Read an exported workflow, substitute its placeholders, and freshen its seeds.

    Args:
        path: The workflow JSON file.
        values: Placeholder -> text, e.g. `{"{prompt}": "a cat"}`. Each is JSON-escaped, so quotes and newlines in a
            prompt cannot break the graph.
        required: Placeholders the file must contain; one missing would mean that input is silently ignored.

    Returns:
        The workflow graph, ready to submit.

    Raises:
        ProviderConfigError: The file is missing, lacks a required placeholder, or is not valid JSON after substitution.
    """
    try:
        raw = path.read_text()
    except OSError as exc:
        raise ProviderConfigError(
            f"ComfyUI workflow not found at {path}. Export one from ComfyUI (Workflow -> Export (API)) with "
            f"{', '.join(required)} where the inputs go."
        ) from exc

    missing = [placeholder for placeholder in required if placeholder not in raw]
    if missing:
        raise ProviderConfigError(
            f"Workflow {path} has no {', '.join(missing)} placeholder, so that input would be ignored. Set the node's "
            "text to exactly that placeholder and re-export."
        )

    for placeholder, text in values.items():
        # json.dumps escapes; the outer quotes are stripped because the placeholder already sits inside a JSON string.
        raw = raw.replace(placeholder, json.dumps(text)[1:-1])

    try:
        graph: dict[str, Any] = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProviderConfigError(f"Workflow {path} is not valid JSON after substitution: {exc}") from exc

    randomize_seeds(graph)
    return graph


class ComfyUIClient:
    """Runs one graph on a ComfyUI server and returns what it rendered."""

    def __init__(self, base_url: str, timeout_seconds: int, slow_hint: str = "") -> None:
        """Initialize the client.

        Args:
            base_url: Base URL of the ComfyUI server, e.g. `"http://127.0.0.1:8188"`.
            timeout_seconds: Overall budget for one generation, covering uploads, submission, polling and download.
            slow_hint: Added to the timeout error, saying what to change (each caller knows its own knobs).
        """
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._slow_hint = slow_hint

    async def run(
        self,
        graph: dict[str, Any],
        prefer_suffixes: frozenset[str],
        uploads: Mapping[str, bytes] | None = None,
    ) -> RenderedFile:
        """Upload any input images, run the graph, and download its output.

        Args:
            graph: A graph from `load_workflow`.
            prefer_suffixes: File types to pick first when the graph saves several (e.g. a video and a preview still).
            uploads: Images the graph reads, by the name it reads them under (ComfyUI's `input` folder; overwritten).

        Returns:
            The rendered file.

        Raises:
            ProviderAPIError: ComfyUI refused an upload or the graph, produced no file, or did not finish in time.
        """
        deadline = time.monotonic() + self._timeout_seconds
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
                for name, content in (uploads or {}).items():
                    await self._upload(client, name, content)
                prompt_id = await self._submit(client, graph)
                outputs = await self._await_outputs(client, prompt_id, deadline)
                file_ref = find_output_file(outputs, prefer_suffixes)
                if file_ref is None:
                    raise ProviderAPIError("ComfyUI finished but produced no output file: does the workflow end in a save node?")
                return RenderedFile(filename=file_ref["filename"], content=await self._download(client, file_ref))
        except httpx.HTTPError as exc:
            raise ProviderAPIError(f"ComfyUI request failed: {exc}") from exc

    async def _upload(self, client: httpx.AsyncClient, name: str, content: bytes) -> None:
        """Put one image into ComfyUI's `input` folder under `name`, replacing any earlier one."""
        response = await client.post(
            f"{self._base_url}/upload/image",
            files={"image": (name, content, "image/jpeg")},
            data={"overwrite": "true", "type": "input"},
        )
        if response.status_code >= 400:
            raise ProviderAPIError(f"ComfyUI refused the image upload: {response.status_code}")

    async def _submit(self, client: httpx.AsyncClient, graph: dict[str, Any]) -> str:
        """Queue the workflow and return its `prompt_id`."""
        response = await client.post(f"{self._base_url}/prompt", json={"prompt": graph, "client_id": uuid.uuid4().hex})
        if response.status_code >= 400:
            # ComfyUI returns a structured validation error for a bad graph; its body is far more useful than the status.
            raise ProviderAPIError(f"ComfyUI rejected the workflow: {response.text}")
        prompt_id = response.json().get("prompt_id")
        if not prompt_id:
            raise ProviderAPIError("ComfyUI did not return a prompt_id.")
        return str(prompt_id)

    async def _await_outputs(self, client: httpx.AsyncClient, prompt_id: str, deadline: float) -> dict[str, Any]:
        """Poll `/history` until the execution reports outputs, or time out."""
        while True:
            response = await client.get(f"{self._base_url}/history/{prompt_id}")
            response.raise_for_status()
            entry = response.json().get(prompt_id)
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    raise ProviderAPIError(f"ComfyUI failed to execute the workflow: {status}")
                outputs = entry.get("outputs")
                if outputs:
                    return outputs
            if time.monotonic() >= deadline:
                raise ProviderAPIError(f"ComfyUI did not finish within {self._timeout_seconds}s. {self._slow_hint}".strip())
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    async def _download(self, client: httpx.AsyncClient, file_ref: dict[str, Any]) -> bytes:
        """Fetch one rendered file's bytes from `/view`."""
        response = await client.get(
            f"{self._base_url}/view",
            params={
                "filename": file_ref["filename"],
                "subfolder": file_ref.get("subfolder", ""),
                "type": file_ref.get("type", "output"),
            },
        )
        response.raise_for_status()
        return response.content


def randomize_seeds(graph: dict[str, Any]) -> None:
    """Give every sampler in the graph a fresh seed, in place.

    ComfyUI returns a cached result for a graph it has already executed, so an unchanged seed would replay the previous
    result. A seed input wired to another node holds a `[node_id, slot]` list rather than a number; those are left alone.

    Args:
        graph: A parsed API-format workflow, keyed by node id.
    """
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for name in _SEED_INPUT_NAMES:
            if isinstance(inputs.get(name), (int, float)):
                inputs[name] = random.randint(0, 2**32 - 1)


def find_output_file(outputs: dict[str, Any], prefer_suffixes: frozenset[str]) -> dict[str, Any] | None:
    """Locate the rendered file in a `/history` outputs blob.

    Searches by shape rather than by key: different save nodes report under `images`, `gifs`, `videos` or others, and
    which one a workflow uses is exactly what varies between ComfyUI/model versions.

    Args:
        outputs: The `outputs` mapping from a `/history/{id}` entry, keyed by node id.
        prefer_suffixes: File types to return first (a workflow can emit a video and a preview still).

    Returns:
        The first entry carrying a `filename`, preferring `prefer_suffixes`, or `None` if there is none.
    """
    candidates: list[dict[str, Any]] = [
        item
        for node_output in outputs.values()
        if isinstance(node_output, dict)
        for value in node_output.values()
        if isinstance(value, list)
        for item in value
        if isinstance(item, dict) and item.get("filename")
    ]
    if not candidates:
        return None
    for item in candidates:
        if Path(item["filename"]).suffix.lower() in prefer_suffixes:
            return item
    return candidates[0]
