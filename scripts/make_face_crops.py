"""Cut a close face crop out of each shipped portrait, for pictures that keep her face (S8.7).

The face-reference model (IP-Adapter Plus Face) wants the face alone: given a whole portrait it also copied the clothes and
the background into every picture (measured 2026-12-16). Boxes are centred on the face OpenCV YuNet finds (about twice its width) and checked on a contact sheet; the portraits
are fixed files, so this runs once per new portrait, not per request.

Needs Pillow (not a backend dependency). Run from the repo root with any Python that has it, e.g.
    ~/ComfyUI/.venv/bin/python -I scripts/make_face_crops.py frontend/public/portraits backend/assets/faces
"""

import sys
from pathlib import Path
from typing import Final, NamedTuple

from PIL import Image


class FaceBox(NamedTuple):
    """Where the face is, as fractions of the portrait: centre x and y (of width/height) and side (of width)."""

    cx: float
    cy: float
    side: float


#: Every portrait in `frontend/public/portraits/`; `test_every_portrait_has_a_face_crop` keeps this in step.
BOXES: Final[dict[str, FaceBox]] = {
    "iris": FaceBox(0.66, 0.28, 0.48),
    "mara": FaceBox(0.60, 0.33, 0.48),
    "nora": FaceBox(0.53, 0.24, 0.46),
    "zara": FaceBox(0.55, 0.23, 0.42),
}
SIZE: Final[int] = 512


def crop(portrait: Path, box: FaceBox) -> Image.Image:
    """Return the square face crop of one portrait, resized to `SIZE`, clamped to the picture's edges."""
    image = Image.open(portrait).convert("RGB")
    width, height = image.size
    side = box.side * width
    left = min(max(box.cx * width - side / 2, 0), width - side)
    top = min(max(box.cy * height - side / 2, 0), height - side)
    return image.crop((round(left), round(top), round(left + side), round(top + side))).resize((SIZE, SIZE))


def main(source: Path, target: Path) -> None:
    """Write `<key>.jpg` into `target` for every box."""
    target.mkdir(parents=True, exist_ok=True)
    for key, box in BOXES.items():
        crop(source / f"{key}.jpg", box).save(target / f"{key}.jpg", quality=92)
        print(f"{key}.jpg")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
