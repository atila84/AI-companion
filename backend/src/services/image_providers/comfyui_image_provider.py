"""`ImageGenerationProvider` backed by a local ComfyUI server, keeping the companion's face (S8.7).

Draw Things' API cannot take a face reference, so pictures that should show *her* run on ComfyUI with IP-Adapter Plus
Face (Apache-2.0; deliberately not FaceID/InstantID/PuLID, whose InsightFace models are non-commercial). The reference is
a close crop of her portrait (`assets/faces/<key>.jpg`, `scripts/make_face_crops.py`): measured 2026-12-16, a whole
portrait made every picture copy its clothes and background.

Exported workflows per catalog entry (`services/comfyui_client.py` runs them), the first that applies:
- `<model>-lora.json` (S8.16): her own trained face, when `<key>.lora.json` in the faces folder names one
  (`TrainedFace`); placeholders `{prompt}`, `{negative_prompt}`, `{lora}`. The trigger word goes into the prompt right
  after `ADULT_LEAD`. A face learnt from pictures of her, not a photo copied onto every face in the picture.
- `<model>-face.json`: with the face reference; placeholders `{prompt}`, `{negative_prompt}`, `{face}`.
- `<model>.json`: without; `{prompt}`, `{negative_prompt}`. Used when the picture is not of her or she has no crop.

The negative prompt always carries `ALWAYS_AVOID`, and a workflow without the `{negative_prompt}` placeholder is refused,
so the youth safeguard cannot be lost by editing a graph. Every sampler must run at guidance (cfg) above 1: at exactly 1 the
negative prompt is skipped altogether (`test_the_shipped_picture_workflows_do_not_ignore_the_avoid_list`).
"""

import base64
import logging
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.services.comfyui_client import PROMPT_PLACEHOLDER, ComfyUIClient, load_workflow
from src.services.image_providers.base import (
    ALWAYS_AVOID,
    CLOTHED_AVOID,
    NUDE_AVOID,
    FACE_KEY,
    ImageGenerationConfig,
    ImageGenerationProvider,
)
from src.services.providers.exceptions import ProviderAPIError
from src.services.safety.media_policy import ADULT_LEAD

logger = logging.getLogger(__name__)

NEGATIVE_PLACEHOLDER: Final[str] = "{negative_prompt}"
FACE_PLACEHOLDER: Final[str] = "{face}"
LORA_PLACEHOLDER: Final[str] = "{lora}"
#: For a picture of her alone: the face reference sometimes drew a second copy of her (2 of 6 in the first test).
ALONE_AVOID: Final[str] = "two women, multiple people, twins, duplicate person"
_IMAGE_SUFFIXES: Final[frozenset[str]] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_MIME: Final[dict[str, str]] = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class TrainedFace(BaseModel):
    """S8.16: a face add-on (LoRA) trained on pictures of one character, as named by `<key>.lora.json`.

    The file is ours (made after training), but it is read at request time, so it is validated: names only, never paths.
    """

    model_config = ConfigDict(extra="forbid")

    lora: str = Field(pattern=r"^[a-z0-9_-]{1,60}\.safetensors$", description="File in ComfyUI's models/loras folder")
    trigger: str = Field(pattern=r"^[a-z0-9 ]{1,40}$", description="Words the LoRA was trained to answer to")
    weight: float = Field(default=0.9, gt=0, le=1.5, description="How strongly the LoRA is applied")


class ComfyUIImageProvider(ImageGenerationProvider):
    """Runs an exported ComfyUI picture workflow, with her face when the picture is of her."""

    def __init__(self, client: ComfyUIClient, workflow_dir: Path, faces_dir: Path, negative_prompt: str = "") -> None:
        """Initialize the provider.

        Args:
            client: Talks to the ComfyUI server.
            workflow_dir: Holds `<model>.json` and `<model>-face.json`.
            faces_dir: Holds the face crops, `<key>.jpg`.
            negative_prompt: Configured extras to avoid (captions, watermarks...), after `ALWAYS_AVOID`.
        """
        self._client = client
        self._workflow_dir = workflow_dir
        self._faces_dir = faces_dir
        self._negative_prompt = negative_prompt

    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        """Generate a picture, keeping her face when `config.face_key` names a stored crop.

        Args:
            prompt: The picture description.
            config: `model` names the workflow stem; `face_key` the crop; `explicit_allowed` whether nudity may be drawn.

        Returns:
            A `data:image/...;base64,...` URI.

        Raises:
            ProviderConfigError: A workflow is missing or lacks a required placeholder.
            ProviderAPIError: ComfyUI failed, produced nothing, or produced something that is not a picture.
        """
        trained = self._trained(config.face_key)
        face = None if trained else self._face(config.face_key)
        avoid_parts = ("" if config.explicit_allowed else CLOTHED_AVOID, NUDE_AVOID if config.nude else "", ALWAYS_AVOID,
                       ALONE_AVOID if (face or trained) and not config.with_partner else "", self._negative_prompt)
        values = {PROMPT_PLACEHOLDER: _with_trigger(prompt, trained.trigger) if trained else prompt,
                  NEGATIVE_PLACEHOLDER: ", ".join(part for part in avoid_parts if part)}
        required = (PROMPT_PLACEHOLDER, NEGATIVE_PLACEHOLDER)
        uploads: dict[str, bytes] = {}
        stem = config.model
        if trained is not None:
            values[LORA_PLACEHOLDER] = trained.lora
            required = (*required, LORA_PLACEHOLDER)
            stem = f"{config.model}-lora"
        elif face is not None:
            name = f"companion_face_{config.face_key}.jpg"
            uploads[name] = face
            values[FACE_PLACEHOLDER] = name
            required = (*required, FACE_PLACEHOLDER)
            stem = f"{config.model}-face"

        graph = load_workflow(self._workflow_dir / f"{stem}.json", values, required)
        if trained is not None:
            _set_lora_weight(graph, trained)
        rendered = await self._client.run(graph, _IMAGE_SUFFIXES, uploads)
        mime = _MIME.get(Path(rendered.filename).suffix.lower())
        if mime is None:
            raise ProviderAPIError(f"ComfyUI returned {rendered.filename}, which is not a picture.")
        return f"data:{mime};base64,{base64.b64encode(rendered.content).decode()}"

    def _face(self, key: str | None) -> bytes | None:
        """The stored crop for `key`, or `None` when there is no key or no crop (the picture is made without a face)."""
        if key is None or not FACE_KEY.match(key):
            return None
        try:
            return (self._faces_dir / f"{key}.jpg").read_bytes()
        except OSError:
            return None

    def _trained(self, key: str | None) -> TrainedFace | None:
        """Her trained face, or `None` when she has none (or its manifest is unreadable: then the crop is used)."""
        if key is None or not FACE_KEY.match(key):
            return None
        try:
            return TrainedFace.model_validate_json((self._faces_dir / f"{key}.lora.json").read_text())
        except OSError:
            return None
        except ValidationError:
            logger.warning("trained face manifest for %s is invalid; using the face crop", key)
            return None


def _with_trigger(prompt: str, trigger: str) -> str:
    """The prompt with the trigger word right after the adult lead, which stays first; at the start if there is none."""
    if prompt.startswith(ADULT_LEAD):
        return f"{ADULT_LEAD}{trigger}, {prompt[len(ADULT_LEAD):]}"
    return f"{trigger}, {prompt}"


def _set_lora_weight(graph: dict[str, Any], trained: TrainedFace) -> None:
    """Apply the manifest's weight to the node that loads her LoRA (a number, so not a text placeholder)."""
    for node in graph.values():
        inputs = node.get("inputs", {})
        if inputs.get("lora_name") == trained.lora:
            inputs["strength_model"] = trained.weight
