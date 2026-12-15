"""`VideoGenerationProvider` implementation backed by a local ComfyUI server.

Free and fully uncensored since it's self-hosted — the same "local, no API
key, base_url-configured" shape as
`services/image_providers/automatic1111_provider.py`.

The ComfyUI API itself (submit, poll, download, workflow placeholders, seeds) is `services/comfyui_client.py`, shared
with the picture provider. **The workflow graph is supplied by the user, not hardcoded here**: LTX-Video, Wan and Hunyuan
workflows differ substantially, and even one model's graph changes between versions. The user exports a graph already
confirmed in the ComfyUI GUI with `{prompt}` as the prompt text.
"""

import base64
from pathlib import Path

from src.services.comfyui_client import PROMPT_PLACEHOLDER, ComfyUIClient, load_workflow
from src.services.providers.exceptions import ProviderAPIError
from src.services.video_providers.base import VideoGenerationConfig, VideoGenerationProvider

# Only playable/animated containers belong here. Anything else means the workflow ended in a still-image save node,
# which is worth an error rather than a mislabelled payload the <video> tag would silently fail to play.
_MIME_BY_SUFFIX = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".gif"})


class ComfyUIVideoProvider(VideoGenerationProvider):
    """Runs a user-exported ComfyUI workflow and returns the rendered video."""

    def __init__(self, base_url: str, workflow_dir: Path, timeout_seconds: int) -> None:
        """Initialize the provider.

        Args:
            base_url: Base URL of the local ComfyUI server, e.g. `"http://127.0.0.1:8188"`.
            workflow_dir: Directory holding exported workflow JSON files. The file used for a request is
                `<workflow_dir>/<config.model>.json`.
            timeout_seconds: Overall budget for one generation. Video generation takes minutes, not seconds.
        """
        self._workflow_dir = workflow_dir
        self._client = ComfyUIClient(
            base_url,
            timeout_seconds,
            slow_hint="Video generation is slow on Apple Silicon: raise COMFYUI_TIMEOUT_SECONDS or reduce the "
            "workflow's resolution/frame count.",
        )

    async def generate_video(self, prompt: str, config: VideoGenerationConfig) -> str:
        """Generate a video by running the configured ComfyUI workflow.

        Args:
            prompt: The video description to generate from.
            config: `model` names the workflow file stem, so each ComfyUI catalog entry maps to its own exported graph.

        Returns:
            A `data:video/...;base64,...` URI of the generated video.

        Raises:
            ProviderConfigError: The workflow file is missing, is not valid JSON, or lacks the `{prompt}` placeholder.
            ProviderAPIError: ComfyUI rejected the graph, produced no file or a non-video one, or did not finish in time.
        """
        graph = load_workflow(
            self._workflow_dir / f"{config.model}.json", {PROMPT_PLACEHOLDER: prompt}, required=(PROMPT_PLACEHOLDER,)
        )
        rendered = await self._client.run(graph, _VIDEO_SUFFIXES)
        mime = _MIME_BY_SUFFIX.get(Path(rendered.filename).suffix.lower())
        if mime is None:
            raise ProviderAPIError(
                f"ComfyUI returned {rendered.filename}, which is not a video. The workflow's save node produces still "
                "images: use a video save node (SaveVideo, SaveAnimatedWEBP or VHS_VideoCombine)."
            )
        return f"data:{mime};base64,{base64.b64encode(rendered.content).decode()}"
