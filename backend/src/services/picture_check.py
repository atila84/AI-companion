"""Catch a picture of her that came out with a second copy of her, and make it again (S8.11).

Measured 2026-12-16 with the face reference: about 1 picture in 4 showed her twice, square or tall, and putting
"two women, duplicate person" in the avoid list did not prevent it. So a finished picture of her alone is looked at:
more than one face means it is made once more, and if that fails too, nothing is shown.

This is a **quality** check, not a safety one. When it cannot tell (an outside URL instead of image bytes, an image
it cannot decode, a detector error) the picture is shown: the safety rules (`media_policy`, the output checker) have
already decided whether it may be. Zero faces passes as well: from behind, or a body shot, is a fine picture.
Pictures that may rightly hold more than one face ("you and me", a mirror, an act with a partner) are not checked.
"""

import asyncio
import base64
import binascii
import logging
import re
from pathlib import Path
from typing import Final, Protocol

logger = logging.getLogger(__name__)

#: What the user is told when both attempts showed her twice. Nothing was shown, so asking again is the next step.
PICTURE_FAILED: Final[str] = "That picture didn't come out right, so I didn't send it. Ask me again?"

#: A face narrower than this share of the largest is not counted: measured live (S8.11), a second copy of her was 0.88 to
#: 1.0 of her width, while a face in a framed picture on a cafe wall, a false alarm, was 0.21.
MIN_RELATIVE_FACE_WIDTH: Final[float] = 0.5

#: Words that mean the picture may rightly show more than one face, so it is not checked.
_OTHERS_RE: Final[re.Pattern[str]] = re.compile(
    r"\b("
    r"we|us|our|together|with (me|someone|somebody)"  # "with a cup of coffee" is still her alone: people are named below
    r"|you and (me|i)|me and you|friends?|family|couple|group|crowd|people|person|others?|strangers?"
    r"|man|men|guy|guys|boys?|boy ?friend|girl ?friend|husband|wife|partner|lover|him|them"
    r"|women|girls|ladies|twins?|sisters?|brothers?|two|three|four|several|both|threesome|orgy"
    r"|mirror|reflection|poster|painting|photo of (a|an|the)"
    r"|blow ?job|bj|sex|fuck\w*|riding|ride|doggy|missionary|cowgirl|hand ?job|tit ?job|cock|dick|penis|kiss\w*"
    r")\b",
    re.IGNORECASE,
)


class FaceCounter(Protocol):
    """Counts the faces in a finished picture."""

    async def count_faces(self, image_url: str) -> int | None:
        """How many faces the picture shows, or `None` when it cannot tell."""
        ...


def is_solo(text: str) -> bool:
    """Whether a request is for a picture of her alone: no other person, mirror or partner act is mentioned.

    Args:
        text: The request and the scene written for it.

    Returns:
        `True` only when nothing in `text` suggests a second face belongs in the picture.
    """
    return _OTHERS_RE.search(text) is None


class PictureCheck:
    """Decides whether a finished picture of her alone may be shown, by counting faces."""

    def __init__(self, counter: FaceCounter) -> None:
        """Initialize with the face counter to use."""
        self._counter = counter

    async def passes(self, image_url: str) -> bool:
        """Whether the picture shows at most one face. `True` when the counter cannot tell (quality, not safety)."""
        faces = await self._counter.count_faces(image_url)
        return faces is None or faces <= 1


def image_bytes(image_url: str) -> bytes | None:
    """The bytes of a base64 `data:image/...` URI, or `None` for anything else (an outside URL, bad base64)."""
    if not image_url.startswith("data:image/"):
        return None
    header, _, payload = image_url.partition(",")
    if not header.endswith(";base64") or not payload:
        return None
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None


class YuNetFaceCounter:
    """Counts faces with OpenCV's YuNet detector (MIT licence, `assets/models/`), on a worker thread.

    OpenCV is imported on first use, so importing this module costs nothing.
    """

    def __init__(self, model_path: Path, min_score: float = 0.8) -> None:
        """Initialize.

        Args:
            model_path: The YuNet ONNX file.
            min_score: Detections below this confidence are not counted.

        Raises:
            FileNotFoundError: If the model file does not exist (fail at startup, not on the first picture).
        """
        if not model_path.is_file():
            raise FileNotFoundError(f"face detector model not found: {model_path} (PICTURE_CHECK_ENABLED=false skips it)")
        self._model_path = model_path
        self._min_score = min_score

    async def count_faces(self, image_url: str) -> int | None:
        """How many faces the picture shows; `None` when it is not image bytes or cannot be read."""
        data = image_bytes(image_url)
        if data is None:
            return None
        try:
            return await asyncio.to_thread(self._count, data)
        except Exception as exc:  # noqa: BLE001 - a broken detector must not cost the user their picture
            logger.warning("face count failed: %s", type(exc).__name__)
            return None

    def _count(self, data: bytes) -> int | None:
        import cv2  # noqa: PLC0415 - heavy, and only needed once a picture is checked
        import numpy as np  # noqa: PLC0415

        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return None
        height, width = image.shape[:2]
        # A new detector per picture (a 230 KB model, milliseconds): one shared across worker threads would need a lock
        # around setInputSize + detect.
        detector = cv2.FaceDetectorYN.create(str(self._model_path), "", (width, height), self._min_score)
        _, faces = detector.detect(image)
        if faces is None:
            return 0
        widths = [float(face[2]) for face in faces]
        return sum(1 for width in widths if width >= MIN_RELATIVE_FACE_WIDTH * max(widths))
