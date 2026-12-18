"""S8.11: counting faces in a finished picture, and which requests are for her alone."""

import base64
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.config import Settings
from src.services.picture_check import FaceReport, PictureCheck, YuNetFaceCounter, image_bytes, is_solo

MODEL = Path(Settings.model_fields["face_detector_model"].default)
RECOGNIZER = Path(Settings.model_fields["face_recognizer_model"].default)
FACES = Path("assets/faces")


def _data_uri(image: np.ndarray) -> str:
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return "data:image/png;base64," + base64.b64encode(encoded.tobytes()).decode()


def _face(key: str = "mara") -> np.ndarray:
    image = cv2.imread(str(FACES / f"{key}.jpg"))
    assert image is not None
    return cv2.resize(image, (384, 384))


@pytest.fixture(scope="module")
def counter() -> YuNetFaceCounter:
    return YuNetFaceCounter(MODEL, recognizer_path=RECOGNIZER)


async def test_one_portrait_is_one_face(counter: YuNetFaceCounter) -> None:
    assert await counter.count_faces(_data_uri(_face())) == 1


async def test_her_twice_side_by_side_is_two_faces(counter: YuNetFaceCounter) -> None:
    """What the duplicate pictures looked like: the same woman twice in one frame."""
    assert await counter.count_faces(_data_uri(np.hstack([_face(), _face()]))) == 2


async def test_her_twice_a_little_smaller_is_still_two(counter: YuNetFaceCounter) -> None:
    """Live duplicates were 0.88 to 1.0 of her width: one a step behind the other still counts."""
    canvas = np.full((384, 704, 3), 200, dtype=np.uint8)
    canvas[:, :384] = _face()
    canvas[64:384, 384:704] = cv2.resize(_face(), (320, 320))
    assert await counter.count_faces(_data_uri(canvas)) == 2


async def test_a_small_face_in_the_background_is_not_her_twice(counter: YuNetFaceCounter) -> None:
    """Found live: a framed picture on a cafe wall (0.21 of her width) was counted, and a good picture redone."""
    canvas = np.full((384, 768, 3), 200, dtype=np.uint8)
    canvas[:, :384] = _face()
    canvas[40:136, 500:596] = cv2.resize(_face("nora"), (96, 96))
    assert await counter.count_faces(_data_uri(canvas)) == 1


async def test_no_face_is_zero(counter: YuNetFaceCounter) -> None:
    assert await counter.count_faces(_data_uri(np.full((512, 512, 3), 127, dtype=np.uint8))) == 0


@pytest.mark.parametrize("url", ["https://example.com/a.png", "data:image/png;base64,!!!", "data:image/png;base64,QUJD",
                                 "data:text/plain;base64,QUJD", "data:image/png,raw"])
async def test_what_it_cannot_read_is_cannot_tell(counter: YuNetFaceCounter, url: str) -> None:
    assert await counter.count_faces(url) is None


def test_a_missing_model_fails_at_startup(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="PICTURE_CHECK_ENABLED"):
        YuNetFaceCounter(tmp_path / "nope.onnx")


def test_the_shipped_model_is_the_one_checked_at_download() -> None:
    import hashlib

    digest = hashlib.sha256(MODEL.read_bytes()).hexdigest()
    assert digest == "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"


def test_image_bytes_only_reads_base64_images() -> None:
    assert image_bytes("data:image/png;base64,QUJD") == b"ABC"
    assert image_bytes("https://x/y.png") is None
    assert image_bytes("data:image/png;base64,") is None


@pytest.mark.parametrize("text", ["her at the beach", "you in the shower, naked", "a selfie in your car",
                                  "her naked on the bed, legs apart", "show me your ass",
                                  # found live: "with" before a thing switched the check off
                                  "her sitting in a cafe with a cup of coffee", "her with her hair down",
                                  "you with a glass of wine", "her at the desk with my laptop"])
def test_pictures_of_her_alone(text: str) -> None:
    assert is_solo(text)


@pytest.mark.parametrize("text", ["you and me at the beach", "us together", "you with your friend",
                                  "a mirror selfie", "her giving a blowjob", "you riding him", "two women kissing",
                                  "her with a man", "a group photo", "you and your sister",
                                  "you with someone", "a selfie with me"])
def test_pictures_that_may_rightly_have_more_faces(text: str) -> None:
    assert not is_solo(text)


class _Count:
    def __init__(self, report: FaceReport | None) -> None:
        self.report = report

    async def look(self, image_url: str) -> FaceReport | None:
        return self.report


@pytest.mark.parametrize(("n", "ok"), [(0, True), (1, True), (2, False), (5, False), (None, True)])
async def test_alone_passes_at_most_one_face(n: int | None, ok: bool) -> None:
    report = None if n is None else FaceReport(faces=n)
    assert await PictureCheck(_Count(report)).passes("data:image/png;base64,QUJD") is ok


@pytest.mark.parametrize(("report", "ok"), [
    (FaceReport(faces=3), True), (FaceReport(faces=2, same_person_twice=True), False), (None, True),
])
async def test_with_others_only_her_twice_fails(report: FaceReport | None, ok: bool) -> None:
    """S8.20: other people are fine in a bar or with a partner; she is never there twice."""
    assert await PictureCheck(_Count(report)).passes("data:image/png;base64,QUJD", alone=False) is ok


def _another_take(face: np.ndarray) -> np.ndarray:
    """Her again, not a pixel copy: mirrored, re-lit and softened, as a second copy in a generated picture is."""
    take = cv2.convertScaleAbs(cv2.flip(face, 1), alpha=0.8, beta=25)
    return cv2.resize(cv2.GaussianBlur(cv2.resize(take, (300, 300)), (5, 5), 0), face.shape[1::-1])


@pytest.mark.parametrize("key", ["mara", "nora", "iris", "zara"])
async def test_her_twice_is_the_same_person(counter: YuNetFaceCounter, key: str) -> None:
    report = await counter.look(_data_uri(np.hstack([_face(key), _another_take(_face(key))])))
    assert report == FaceReport(faces=2, same_person_twice=True)


@pytest.mark.parametrize("other", ["nora", "iris", "zara"])
async def test_her_with_someone_else_is_two_people(counter: YuNetFaceCounter, other: str) -> None:
    report = await counter.look(_data_uri(np.hstack([_face(), _face(other)])))
    assert report == FaceReport(faces=2, same_person_twice=False)


async def test_without_a_recognizer_nobody_is_twice() -> None:
    report = await YuNetFaceCounter(MODEL).look(_data_uri(np.hstack([_face(), _face()])))
    assert report == FaceReport(faces=2, same_person_twice=False)


def test_the_shipped_recognizer_is_the_one_checked_at_download() -> None:
    import hashlib

    digest = hashlib.sha256(RECOGNIZER.read_bytes()).hexdigest()
    assert digest == "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
