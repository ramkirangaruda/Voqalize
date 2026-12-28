"""The real face models (OpenCV YuNet + SFace) on public-domain test photos (tests/data/README.md).

Skipped when the models are not downloaded (``python tools/get_face_models.py``), unless
FACE_MODELS_REQUIRED=1 (CI sets it, so a broken download fails the build instead of hiding)."""

import os
from pathlib import Path

import pytest

from app import faces
from app.identity import Config, decide

DATA = Path(__file__).parent / "data"

if not faces.models_present():
    if os.environ.get("FACE_MODELS_REQUIRED") == "1":
        raise RuntimeError("face models missing: run python tools/get_face_models.py")
    pytest.skip("face models not downloaded", allow_module_level=True)

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


@pytest.fixture(scope="module")
def engine():
    return faces.FaceEngine()


def img(name):
    return cv2.imread(str(DATA / name))


def jpg(a, q=85):
    return cv2.imencode(".jpg", a, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


def tilt(a, k):
    """The photo as a flat print held at an angle to the camera (one edge further away)."""
    h, w = a.shape[:2]
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[0, h * k], [w, 0], [w, h], [0, h * (1 - k)]])
    return cv2.warpPerspective(a, cv2.getPerspectiveTransform(src, dst), (w, h))


def test_finds_one_face_with_landmarks_and_an_embedding(engine):
    r = engine.analyze(jpg(img("astronaut.jpg")))
    assert r["ok"] and r["faces"] == 1 and len(r["embedding"]) == 128 and len(r["landmarks"]) == 5
    assert abs(r["yaw"]) < 0.15  # looking roughly at the camera


def test_same_person_in_other_conditions_matches(engine):
    a = img("astronaut.jpg")
    base = engine.analyze(jpg(a))["embedding"]
    variants = {
        "smaller": cv2.resize(a, None, fx=0.75, fy=0.75),
        "dimmer": (a * 0.6).astype(np.uint8),
        "mirrored": cv2.flip(a, 1),
        "low quality jpeg": cv2.imdecode(np.frombuffer(jpg(a, 35), np.uint8), cv2.IMREAD_COLOR),
    }
    for name, v in variants.items():
        r = engine.analyze(jpg(v))
        assert r["ok"], name
        assert faces.cosine(base, r["embedding"]) >= Config().match, name


def test_no_face_in_a_cat_photo(engine):
    r = engine.analyze(jpg(img("cat.jpg")))
    assert not r["ok"] and r["reason"] == "no_face"


def test_dark_and_blurred_photos_are_refused(engine):
    a = img("astronaut.jpg")
    assert engine.analyze(jpg((a * 0.12).astype(np.uint8)))["reason"] == "too_dark"
    assert engine.analyze(jpg(cv2.GaussianBlur(a, (0, 0), 6)))["reason"] == "blurry"
    assert engine.analyze(jpg(cv2.resize(a, None, fx=0.4, fy=0.4)))["reason"] == "too_small"


def test_a_tilted_print_does_not_look_like_a_head_turn(engine):
    a = img("astronaut.jpg")
    y0 = engine.analyze(jpg(a))["yaw"]
    for k in (0.1, 0.2, 0.3):
        r = engine.analyze(jpg(tilt(a, k)))
        assert r["ok"]
        assert abs(r["yaw"] - y0) < Config().turn, k


def test_flat_photo_check_is_not_a_match(engine):
    a = img("astronaut.jpg")
    enrolled = [engine.analyze(jpg(a))["embedding"]]
    frames = [engine.analyze(jpg(a)), engine.analyze(jpg(tilt(a, 0.25)))]
    cfg = Config()
    assert decide(frames, enrolled, cfg, attempts=cfg.max_attempts)["reason"] == "no_head_turn"


def test_helper_process_gives_the_same_answer(engine):
    photo = jpg(img("astronaut.jpg"))
    svc = faces.FaceService(mode="process", idle_s=5)
    try:
        (r,) = svc.analyze([photo])
        assert r["ok"], svc.last_error
        assert faces.cosine(r["embedding"], engine.analyze(photo)["embedding"]) > 0.999
        (cat,) = svc.analyze([jpg(img("cat.jpg"))])  # the same process answers again
        assert cat["reason"] == "no_face"
    finally:
        svc.close()


def test_yaw_ratio_math():
    # Eyes level, nose centred: 0. Nose a quarter of the eye distance toward one eye: 0.25.
    assert faces.yaw_ratio([[0, 0], [40, 0], [20, 20], [5, 40], [35, 40]]) == 0
    assert faces.yaw_ratio([[0, 0], [40, 0], [30, 20], [5, 40], [35, 40]]) == 0.25
