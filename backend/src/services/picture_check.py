"""Catch a picture of her that came out with a second copy of her, and make it again (S8.11).

Measured 2026-12-16 with the face reference: about 1 picture in 4 showed her twice, square or tall, and putting
"two women, duplicate person" in the avoid list did not prevent it. So a finished picture of her alone is looked at:
more than one face means it is made once more, and if that fails too, nothing is shown.

S8.20: pictures that may rightly hold more faces (a bar with people, friends, a partner) were not checked at all, and she
came out twice in them (Nora's bar selfie; S8.14, partner pictures). Those are now checked for **her twice**: two of the
large faces that a face-recognition model (OpenCV SFace, Apache-2.0) says are the same person. Other people never count.

This is a **quality** check, not a safety one. When it cannot tell (an outside URL instead of image bytes, an image
it cannot decode, a detector error) the picture is shown: the safety rules (`media_policy`, the output checker) have
already decided whether it may be. Zero faces passes as well: from behind, or a body shot, is a fine picture.
"""

import asyncio
import base64
import binascii
import logging
import re
from pathlib import Path
from typing import Any, Final, Protocol

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

#: What the user is told when both attempts showed her twice. Nothing was shown, so asking again is the next step.
PICTURE_FAILED: Final[str] = "That picture didn't come out right, so I didn't send it. Ask me again?"

#: A face narrower than this share of the largest is not counted: measured live (S8.11), a second copy of her was 0.88 to
#: 1.0 of her width, while a face in a framed picture on a cafe wall, a false alarm, was 0.21.
MIN_RELATIVE_FACE_WIDTH: Final[float] = 0.5

#: Cosine similarity at which two faces are the same person. Not OpenCV's generic 0.363: measured 2026-12-18 on our
#: pictures, two different starters reached 0.36 (Mara and Zara) and her with a partner 0.35, while one character across
#: her own pictures never went below 0.57 and Nora's twin in a bar selfie was 0.47.
SAME_PERSON_THRESHOLD: Final[float] = 0.42

#: Words that mean the picture may rightly show more than one face, so only her twice fails it (not any second face).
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


class FaceReport(BaseModel):
    """What a finished picture shows, counting only faces at least `MIN_RELATIVE_FACE_WIDTH` of the largest."""

    faces: int = Field(ge=0, description="Comparable faces in the picture")
    same_person_twice: bool = Field(default=False, description="Two of them are the same person (her twice)")


class FaceCounter(Protocol):
    """Looks at the faces in a finished picture."""

    async def look(self, image_url: str) -> FaceReport | None:
        """What the picture shows, or `None` when it cannot tell."""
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
    """Decides whether a finished picture of her may be shown: never her twice, and alone means one face."""

    def __init__(self, counter: FaceCounter) -> None:
        """Initialize with the face counter to use."""
        self._counter = counter

    async def passes(self, image_url: str, *, alone: bool = True) -> bool:
        """Whether the picture may be shown. `True` when the counter cannot tell (quality, not safety).

        Args:
            image_url: The finished picture.
            alone: Asked for her alone (`is_solo`): any second comparable face fails. Otherwise (people, a partner)
                only the same person twice does.
        """
        report = await self._counter.look(image_url)
        if report is None:
            return True
        if report.same_person_twice:
            return False
        return not alone or report.faces <= 1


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
    """Finds faces with OpenCV's YuNet detector (MIT) and compares them with SFace (Apache-2.0), on a worker thread.

    Both models are in `assets/models/`. OpenCV is imported on first use, so importing this module costs nothing.
    """

    def __init__(
        self,
        model_path: Path,
        min_score: float = 0.8,
        recognizer_path: Path | None = None,
        same_person_threshold: float = SAME_PERSON_THRESHOLD,
    ) -> None:
        """Initialize.

        Args:
            model_path: The YuNet ONNX file.
            min_score: Detections below this confidence are not counted.
            recognizer_path: The SFace ONNX file; `None` never reports the same person twice (counting only).
            same_person_threshold: Cosine similarity at or above which two faces are the same person.

        Raises:
            FileNotFoundError: If a model file does not exist (fail at startup, not on the first picture).
        """
        for path in (model_path, recognizer_path):
            if path is not None and not path.is_file():
                raise FileNotFoundError(f"face model not found: {path} (PICTURE_CHECK_ENABLED=false skips it)")
        self._model_path = model_path
        self._min_score = min_score
        self._recognizer_path = recognizer_path
        self._threshold = same_person_threshold

    async def look(self, image_url: str) -> FaceReport | None:
        """What the picture shows; `None` when it is not image bytes or cannot be read."""
        data = image_bytes(image_url)
        if data is None:
            return None
        try:
            return await asyncio.to_thread(self._look, data)
        except Exception as exc:  # noqa: BLE001 - a broken detector must not cost the user their picture
            logger.warning("face check failed: %s", type(exc).__name__)
            return None

    async def count_faces(self, image_url: str) -> int | None:
        """How many comparable faces the picture shows; `None` when it cannot tell."""
        report = await self.look(image_url)
        return None if report is None else report.faces

    def _look(self, data: bytes) -> FaceReport | None:
        import cv2  # noqa: PLC0415 - heavy, and only needed once a picture is checked
        import numpy as np  # noqa: PLC0415

        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return None
        height, width = image.shape[:2]
        # A new detector per picture (a 230 KB model, milliseconds): one shared across worker threads would need a lock
        # around setInputSize + detect.
        detector = cv2.FaceDetectorYN.create(str(self._model_path), "", (width, height), self._min_score)
        _, found = detector.detect(image)
        if found is None:
            return FaceReport(faces=0)
        largest = max(float(face[2]) for face in found)
        faces = [face for face in found if float(face[2]) >= MIN_RELATIVE_FACE_WIDTH * largest]
        return FaceReport(faces=len(faces), same_person_twice=self._same_person_twice(cv2, image, faces))

    def _same_person_twice(self, cv2: Any, image: Any, faces: list[Any]) -> bool:
        """Whether two of `faces` are the same person: each pair's SFace features, cosine similarity."""
        if self._recognizer_path is None or len(faces) < 2:
            return False
        recognizer = cv2.FaceRecognizerSF.create(str(self._recognizer_path), "")  # per call, like the detector
        features = [recognizer.feature(recognizer.alignCrop(image, face)) for face in faces]
        return any(
            recognizer.match(features[i], features[j], cv2.FaceRecognizerSF_FR_COSINE) >= self._threshold
            for i in range(len(features)) for j in range(i + 1, len(features))
        )
