"""`ComfyUIImageProvider`: pictures that keep her face (S8.7). ComfyUI is mocked at the transport layer."""

import base64
import json
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from src.services.comfyui_client import ComfyUIClient
from src.services.image_providers.base import ALWAYS_AVOID, CLOTHED_AVOID, NUDE_AVOID, ImageGenerationConfig
from src.services.image_providers.comfyui_image_provider import ALONE_AVOID, ComfyUIImageProvider
from src.services.providers.exceptions import ProviderConfigError

BASE = "http://127.0.0.1:8188"
PNG = b"\x89PNG fake"
BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent


def _workflow(text: str) -> str:
    return json.dumps({"5": {"inputs": {"text": "{prompt}"}}, "6": {"inputs": {"text": "{negative_prompt}"}},
                       "8": {"inputs": {"seed": 0}}, "11": {"inputs": {"image": text}}})


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    workflows, faces = tmp_path / "workflows", tmp_path / "faces"
    workflows.mkdir(), faces.mkdir()
    (workflows / "sdxl.json").write_text(_workflow("none"))
    (workflows / "sdxl-face.json").write_text(_workflow("{face}"))
    (faces / "birch.jpg").write_bytes(b"birch-face")
    return workflows, faces


def _comfy(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Patch httpx so every client talks to a fake ComfyUI; return what it received."""
    seen: dict[str, Any] = {"uploads": []}

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/upload/image":
            seen["uploads"].append(request.content)
            return httpx.Response(200, json={"name": "x"})
        if path == "/prompt":
            seen["graph"] = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={"prompt_id": "p1"})
        if path == "/history/p1":
            return httpx.Response(200, json={"p1": {"status": {"status_str": "success"},
                                                    "outputs": {"10": {"images": [{"filename": "c_0001.png"}]}}}})
        if path == "/view":
            return httpx.Response(200, content=PNG)
        return httpx.Response(404)

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handle)))
    return seen


def _provider(dirs: tuple[Path, Path]) -> ComfyUIImageProvider:
    return ComfyUIImageProvider(ComfyUIClient(BASE, 30), dirs[0], dirs[1], "watermark")


async def test_a_picture_of_her_sends_her_face_and_reads_it_in_the_face_workflow(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _comfy(monkeypatch)

    url = await _provider(dirs).generate_image("her at the beach", ImageGenerationConfig(model="sdxl", face_key="birch"))

    assert url == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert len(seen["uploads"]) == 1 and b"birch-face" in seen["uploads"][0]
    assert seen["graph"]["11"]["inputs"]["image"] == "companion_face_birch.jpg"
    assert seen["graph"]["5"]["inputs"]["text"] == "her at the beach"
    negative = seen["graph"]["6"]["inputs"]["text"]
    assert ALWAYS_AVOID in negative and CLOTHED_AVOID in negative and ALONE_AVOID in negative and "watermark" in negative


async def test_the_youth_safeguard_is_always_sent_and_only_the_clothing_part_drops_when_explicit(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _comfy(monkeypatch)

    await _provider(dirs).generate_image("p", ImageGenerationConfig(model="sdxl", face_key="birch", explicit_allowed=True))

    negative = seen["graph"]["6"]["inputs"]["text"]
    assert ALWAYS_AVOID in negative and CLOTHED_AVOID not in negative


async def test_naked_steers_away_from_clothes_and_a_partner_is_not_avoided(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """S8.12: "naked, legs spread" came back in lingerie; "multiple people" fought every act with a partner."""
    seen = _comfy(monkeypatch)
    config = ImageGenerationConfig(model="sdxl", face_key="birch", explicit_allowed=True, nude=True, with_partner=True)

    await _provider(dirs).generate_image("p", config)

    negative = seen["graph"]["6"]["inputs"]["text"]
    assert NUDE_AVOID in negative and ALONE_AVOID not in negative and ALWAYS_AVOID in negative


async def test_lingerie_asked_for_is_not_steered_away_from(dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _comfy(monkeypatch)

    await _provider(dirs).generate_image("p", ImageGenerationConfig(model="sdxl", face_key="birch", explicit_allowed=True))

    negative = seen["graph"]["6"]["inputs"]["text"]
    assert NUDE_AVOID not in negative and ALONE_AVOID in negative


@pytest.mark.parametrize("face_key", [None, "nobody"])
async def test_without_her_face_the_plain_workflow_runs_and_nothing_is_uploaded(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, face_key: str | None
) -> None:
    """No key (not a picture of her) or a key with no crop (a character without a portrait): still a picture."""
    seen = _comfy(monkeypatch)

    await _provider(dirs).generate_image("a sunset", ImageGenerationConfig(model="sdxl", face_key=face_key))

    assert seen["uploads"] == [] and seen["graph"]["11"]["inputs"]["image"] == "none"
    assert ALONE_AVOID not in seen["graph"]["6"]["inputs"]["text"]


async def test_a_workflow_that_could_drop_the_youth_safeguard_is_refused(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _comfy(monkeypatch)
    (dirs[0] / "sdxl.json").write_text(json.dumps({"5": {"inputs": {"text": "{prompt}"}}}))

    with pytest.raises(ProviderConfigError, match="negative_prompt"):
        await _provider(dirs).generate_image("p", ImageGenerationConfig(model="sdxl"))


@pytest.mark.parametrize("key", ["../../etc/passwd", "birch.jpg", "http://x", "Birch", ""])
def test_a_face_key_is_a_plain_name_never_a_path_or_address(key: str) -> None:
    with pytest.raises(ValidationError):
        ImageGenerationConfig(model="sdxl", face_key=key)


def test_every_shipped_portrait_has_a_face_crop() -> None:
    portraits = {p.stem for p in (REPO / "frontend/public/portraits").glob("*.jpg")}
    crops = {p.stem for p in (BACKEND / "assets/faces").glob("*.jpg")}

    assert portraits and portraits == crops


def test_the_shipped_picture_workflows_carry_every_placeholder() -> None:
    plain = (BACKEND / "workflows/sdxl-lustify.json").read_text()
    face = (BACKEND / "workflows/sdxl-lustify-face.json").read_text()

    assert "{prompt}" in plain and "{negative_prompt}" in plain and "{face}" not in plain
    assert "{prompt}" in face and "{negative_prompt}" in face and "{face}" in face


def test_the_provider_itself_never_reads_outside_the_faces_folder(dirs: tuple[Path, Path]) -> None:
    """Second line of defence: a config built without validation (`model_construct`) still cannot point at a file."""
    (dirs[1].parent / "secret.jpg").write_bytes(b"secret")

    assert _provider(dirs)._face("../secret") is None and _provider(dirs)._face("birch") == b"birch-face"


@pytest.mark.parametrize("name", ["sdxl-lustify.json", "sdxl-lustify-face.json"])
def test_the_shipped_picture_workflows_do_not_ignore_the_avoid_list(name: str) -> None:
    """Found 2026-12-16: at cfg 1 (the DMD2 default) a sampler skips the negative prompt, youth terms included."""
    graph = json.loads((BACKEND / "workflows" / name).read_text())
    samplers = [node["inputs"] for node in graph.values() if "cfg" in node.get("inputs", {})]

    assert samplers and all(inputs["cfg"] > 1 for inputs in samplers)
