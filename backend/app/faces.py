"""Face detection and face matching for the driver photo checks (app/identity.py).

Free and open models from the OpenCV model zoo, run with OpenCV's own DNN module:

* **YuNet** (MIT licence, 0.2 MB) finds faces and five landmarks (eyes, nose tip, mouth corners).
* **SFace** (Apache 2.0, 10 MB as int8, 39 MB as float) turns an aligned face into 128 numbers.
  Two photos of the same person give a cosine similarity well above 0.363 (OpenCV's published
  threshold, tuned on the LFW benchmark, where SFace scores 99.3 to 99.4%).

Nothing here talks to a cloud service: photos never leave the server.

Memory. The free host has 512 MB and the road graph already uses most of it, so by default the
models run in a short-lived helper process (``python -m app.faces``) that exits after a minute
without work and gives its memory back (``FACE_ENGINE=process``). ``FACE_ENGINE=inline`` loads
them into the server itself (tests, laptops), ``FACE_ENGINE=off`` turns matching off: photos are
still taken and kept for the owner to look at, they are just not compared automatically.

The models are downloaded once (``python tools/get_face_models.py``, run by the build), checked
against pinned SHA-256 sums, into ``backend/data/models``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from loguru import logger

MODEL_DIR = Path(os.environ.get("FACE_MODEL_DIR") or Path(__file__).resolve().parents[1] / "data" / "models")
ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"
# name: (path in the OpenCV model zoo, sha256)
MODELS = {
    "yunet": ("face_detection_yunet/face_detection_yunet_2023mar.onnx", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "sface-int8": ("face_recognition_sface/face_recognition_sface_2021dec_int8.onnx", "2b0e941e6f16cc048c20aee0c8e31f569118f65d702914540f7bfdc14048d78a"),
    "sface": ("face_recognition_sface/face_recognition_sface_2021dec.onnx", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}

# Photos are scaled so the longer side is at most this many pixels before detection.
MAX_SIDE = 640
# Quality gates. A face narrower than this (pixels, after scaling) is too far from the camera.
MIN_FACE_PX = 56
# Mean brightness of the face (0-255) below which the cab is too dark to judge.
MIN_BRIGHTNESS = 45.0
# Variance of the Laplacian of the 112x112 aligned face below which it is too blurred.
MIN_SHARPNESS = 25.0


def recognizer_name() -> str:
    """Which SFace file to use: the int8 one (default, a quarter of the memory) or the float one."""
    return "sface" if os.environ.get("FACE_MODEL", "int8").lower() in ("fp32", "float", "sface") else "sface-int8"


def model_path(name: str) -> Path:
    return MODEL_DIR / Path(MODELS[name][0]).name


def models_present() -> bool:
    return all(model_path(n).exists() for n in ("yunet", recognizer_name()))


def download_models(names: list[str] | None = None, timeout: float = 120.0) -> list[str]:
    """Fetch the models that are missing, checking each file's SHA-256. Returns what was fetched."""
    names = names or ["yunet", recognizer_name()]
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    got = []
    for n in names:
        rel, sha = MODELS[n]
        dest = model_path(n)
        if dest.exists() and _sha256(dest) == sha:
            continue
        logger.info("faces: downloading {}", rel)
        req = urllib.request.Request(f"{ZOO}/{rel}", headers={"User-Agent": "highway-saathi/face-models"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise RuntimeError(f"{rel}: checksum does not match, not saved")
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(dest)
        got.append(n)
    return got


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two embeddings (what SFace's own match() computes)."""
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def yaw_ratio(landmarks: list[list[float]]) -> float:
    """How far the nose sits from the middle of the eyes, along the eye line, in eye distances.

    About 0 for a face looking at the camera; it moves to about +-0.2 or more when the head turns
    to one side. A flat photo held up to the camera keeps the same value however it is tilted,
    because tilting a flat picture moves the nose and the eyes together. That is the whole of the
    "is this a real head" check, and it is a weak one: see docs/driver-identity.md.
    """
    (rx, ry), (lx, ly), (nx, ny) = landmarks[0], landmarks[1], landmarks[2]
    ex, ey = lx - rx, ly - ry
    d2 = ex * ex + ey * ey
    if d2 <= 1e-6:
        return 0.0
    mx, my = (rx + lx) / 2, (ry + ly) / 2
    return ((nx - mx) * ex + (ny - my) * ey) / d2


# ─── the engine itself (needs OpenCV) ────────────────────────────────────────


MAX_PIXELS = 16_000_000


class FaceEngine:
    """Loads the two models and analyses JPEG photos. Not thread-safe: callers hold a lock."""

    def __init__(self) -> None:
        # A tiny JPEG can claim 65,000 x 65,000 pixels and fill the server's memory when decoded.
        # OpenCV reads this limit when it is first loaded. The app sends 640 px photos.
        os.environ["OPENCV_IO_MAX_IMAGE_PIXELS"] = str(MAX_PIXELS)
        import cv2  # imported here so the server starts without OpenCV when matching is off
        import numpy as np

        self.cv2, self.np = cv2, np
        self.model = recognizer_name()
        self.detector = cv2.FaceDetectorYN.create(str(model_path("yunet")), "", (320, 320), 0.7, 0.3, 50)
        self.recognizer = cv2.FaceRecognizerSF.create(str(model_path(self.model)), "")

    def analyze(self, jpeg: bytes) -> dict:
        """One photo: how many faces, the biggest one's box, landmarks, quality and embedding."""
        cv2, np = self.cv2, self.np
        try:
            img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        except cv2.error:  # more than MAX_PIXELS
            img = None
        if img is None:
            return {"ok": False, "reason": "bad_image", "faces": 0}
        h, w = img.shape[:2]
        s = MAX_SIDE / max(h, w)
        if s < 1:
            img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
            h, w = img.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(img)
        if faces is None or len(faces) == 0:
            return {"ok": False, "reason": "no_face", "faces": 0, "size": [w, h]}
        f = max(faces, key=lambda r: r[2] * r[3])  # the biggest face is the one nearest the camera
        x, y, fw, fh = (float(v) for v in f[:4])
        lm = [[float(f[4 + 2 * i]), float(f[5 + 2 * i])] for i in range(5)]
        x0, y0 = max(0, int(x)), max(0, int(y))
        crop = img[y0 : max(y0 + 1, int(y + fh)), x0 : max(x0 + 1, int(x + fw))]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.size else None
        brightness = float(gray.mean()) if gray is not None else 0.0
        aligned = self.recognizer.alignCrop(img, f)
        sharp = float(cv2.Laplacian(cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
        emb = self.recognizer.feature(aligned).flatten().astype(float).tolist()
        out = {
            "ok": True,
            "reason": None,
            "faces": int(len(faces)),
            "size": [w, h],
            "box": [round(x), round(y), round(fw), round(fh)],
            "det_score": round(float(f[14]), 3),
            "landmarks": [[round(a, 1), round(b, 1)] for a, b in lm],
            "yaw": round(yaw_ratio(lm), 3),
            "brightness": round(brightness, 1),
            "sharpness": round(sharp, 1),
            "embedding": [round(v, 5) for v in emb],
            "model": self.model,
        }
        if fw < MIN_FACE_PX:
            out.update(ok=False, reason="too_small")
        elif brightness < MIN_BRIGHTNESS:
            out.update(ok=False, reason="too_dark")
        elif sharp < MIN_SHARPNESS:
            out.update(ok=False, reason="blurry")
        return out


class FaceService:
    """What the rest of the app calls. Runs the engine in-process or in a helper process."""

    def __init__(self, mode: str | None = None, idle_s: float = 60.0) -> None:
        self.mode = (mode or os.environ.get("FACE_ENGINE") or "process").lower()
        self.idle_s = idle_s
        self._lock = threading.Lock()
        self._engine: FaceEngine | None = None
        self._proc: subprocess.Popen | None = None
        self._last_used = 0.0
        self._reaper: threading.Thread | None = None
        self.last_error: str | None = None
        self._download_tried = 0.0

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    def status(self) -> dict:
        return {"engine": self.mode, "model": recognizer_name(), "models_present": models_present(), "error": self.last_error,
                "running": bool(self._engine) or bool(self._proc and self._proc.poll() is None)}

    def analyze(self, photos: list[bytes]) -> list[dict] | None:
        """Analyse photos. None when matching is off or the engine cannot run (the caller then keeps
        the photos for a person to look at)."""
        if not self.enabled or not photos:
            return None
        if not models_present() and not self._fetch_models():
            return None
        with self._lock:
            try:
                out = self._inline(photos) if self.mode == "inline" else self._remote(photos)
                self.last_error = None
                return out
            except Exception as exc:  # a broken engine must never break a check: a person decides
                self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                logger.warning("faces: engine failed: {}", self.last_error)
                self._kill()
                return None
            finally:
                self._last_used = time.monotonic()

    def close(self) -> None:
        with self._lock:
            self._kill()

    # ── internals ──

    def _fetch_models(self) -> bool:
        if time.monotonic() - self._download_tried < 600 and self._download_tried:
            return False
        self._download_tried = time.monotonic()
        try:
            download_models()
            return True
        except Exception as exc:
            self.last_error = f"models not downloaded: {exc}"[:200]
            logger.warning("faces: {}", self.last_error)
            return False

    def _inline(self, photos: list[bytes]) -> list[dict]:
        if self._engine is None:
            self._engine = FaceEngine()
        return [self._engine.analyze(p) for p in photos]

    def _remote(self, photos: list[bytes]) -> list[dict]:
        if self._proc is None or self._proc.poll() is not None:
            env = {**os.environ, "FACE_MODEL_DIR": str(MODEL_DIR)}
            self._proc = subprocess.Popen(
                [sys.executable, "-m", "app.faces"],
                cwd=str(Path(__file__).resolve().parents[1]),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
            )
            self._start_reaper()
        req = json.dumps({"photos": [base64.b64encode(p).decode() for p in photos]}) + "\n"
        self._proc.stdin.write(req.encode())
        self._proc.stdin.flush()
        line = _readline(self._proc.stdout, timeout=90.0)
        if not line:
            raise RuntimeError("helper process gave no answer")
        msg = json.loads(line)
        if "error" in msg:
            raise RuntimeError(msg["error"])
        return msg["results"]

    def _start_reaper(self) -> None:
        if self._reaper and self._reaper.is_alive():
            return

        def reap() -> None:
            while True:
                time.sleep(min(10.0, self.idle_s / 2))
                with self._lock:
                    if self._proc is None or self._proc.poll() is not None:
                        self._proc = None
                        return
                    if time.monotonic() - self._last_used > self.idle_s:
                        self._kill()
                        return

        self._reaper = threading.Thread(target=reap, name="faces-reaper", daemon=True)
        self._reaper.start()

    def _kill(self) -> None:
        p, self._proc = self._proc, None
        if p is not None and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=3)
            except Exception:
                p.kill()


def _readline(stream: Any, timeout: float) -> bytes:
    box: list[bytes] = []
    t = threading.Thread(target=lambda: box.append(stream.readline()), daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else b""


def _serve() -> None:
    """The helper process: one JSON request per line on stdin, one JSON answer per line on stdout."""
    engine = None
    for line in sys.stdin:
        try:
            engine = engine or FaceEngine()
            photos = [base64.b64decode(p) for p in json.loads(line)["photos"]]
            out = {"results": [engine.analyze(p) for p in photos]}
        except Exception as exc:
            out = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    _serve()
