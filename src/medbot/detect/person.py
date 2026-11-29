"""A person detector that runs offline: YOLOX on OpenCV's DNN module, on a laptop CPU or on the Jetson.

The model is YOLOX (Megvii, Apache-2.0, github.com/Megvii-BaseDetection/YOLOX), trained on COCO; class 0
is "person". The ONNX files are the project's own release 0.1.1rc0. scripts/get-person-model.sh fetches
one and checks its SHA-256; nothing is downloaded while medbot runs, and no picture leaves the machine.
OpenCV (Apache-2.0) runs it: medbot already depends on it, so no torch and no onnxruntime are needed.
On the Jetson the same file runs in OpenCV built with CUDA, or in onnxruntime-gpu or TensorRT.

The picture is letterboxed to the model's square input (grey 114 on the right and bottom), given to the
net as BGR 0..255 with no scaling: the release's ONNX files were exported that way. The net's raw output
is decoded on its three grids (strides 8, 16, 32) here.

Lying people (the case that matters) are rarer than standing ones in COCO. `detect` can look a second
time at the picture turned a quarter round (`turn=True`): a person lying across the picture then stands
up in it. docs/search.md has the numbers with and without it.

A second detector, trained by us for the search (issue #5): `yolo26x_spotter`, a YOLO26x trained further on
people in a coal mine, fallen people and everyday pictures (docs/search.md, section 4). It is the default
when its file is there and the machine can run it fast; without either, YOLOX-s is used as before.
- The file is an asset of this repository's release `spotter-yolo26x-2026-11-29`;
  `scripts/get-person-model.sh yolo26x_spotter` fetches it with `gh` and checks its SHA-256.
- It is 7 times the work of YOLOX-s: OpenCV's DNN on a laptop CPU needs about 1.8 s for a look. So it runs in
  onnxruntime (MIT; the dependency group `detect`) on Apple's CoreML or on CUDA: 80 ms on an M4 MacBook.
- Its weights come from Ultralytics YOLO26, which is AGPL-3.0, not Apache-2.0. Only the ONNX file is used
  here, no Ultralytics code. Whoever gives medbot to others must decide about that licence first.
- The picture is letterboxed the same way, but given as RGB 0..1. The output is one row for each of 8,400
  places: the box (centre, width, height, in the input's pixels) and 80 class scores; class 0 is "person".
- No turned look for it: it was trained on lying people, and the turned look found no one more (the numbers
  are in docs/search.md).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / ".tools" / "models"
# name: (input size, SHA-256 of the release file, its size in bytes)
MODELS = {
    "yolox_nano": (416, "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d", 3659407),
    "yolox_tiny": (416, "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7", 20219662),
    "yolox_s": (640, "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063", 35858002),
}
RELEASE = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/{name}.onnx"
DEFAULT_MODEL = "yolox_s"  # docs/search.md: it finds lying people the tiny one misses, at 13 frames a second on the laptop
PERSON = 0  # COCO class 0

# Our own (the module's words above). Its file is not Megvii's: OWN_RELEASE is (the tag, the asset) in this repository.
TRAINED = "yolo26x_spotter"
MODELS[TRAINED] = (640, "6771ec6aac66adc72a38c9ada38284add33eb1cbd20582cac9846d512d265b4f", 223275822)
OWN_RELEASE = ("spotter-yolo26x-2026-11-29", "yolo26x-spotter-2026-11-29.onnx")
FAST = ("CUDAExecutionProvider", "CoreMLExecutionProvider")  # onnxruntime's ways to run it that are fast enough for the search
# The trained model is loaded once for the whole of medbot: the search, the lead and the walk's people watch each
# make a PersonDetector, and one load is 213 MB and, the first time on a Mac, 13 s (CoreML builds its own form of
# the model; it is kept in COREML_CACHE, 430 MB, and the next start needs 0.6 s). onnxruntime's run() may be
# called from several threads.
_SESSIONS: dict[tuple[str, int], tuple] = {}
_SESSIONS_LOCK = threading.Lock()
COREML_CACHE = MODEL_DIR / "coreml-cache"


@dataclass(frozen=True)
class Box:
    """A person in the picture, in pixels of the picture given. score: 0..1."""

    x0: float
    y0: float
    x1: float
    y1: float
    score: float
    turned: bool = False  # found in the picture turned a quarter round

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    def as_dict(self) -> dict:
        return {"x0": round(self.x0, 1), "y0": round(self.y0, 1), "x1": round(self.x1, 1), "y1": round(self.y1, 1), "score": round(self.score, 3), "turned": self.turned}


def fast_ways() -> list[str]:
    """The fast ways onnxruntime has on this machine to run `yolo26x_spotter`; none without onnxruntime."""
    try:
        import onnxruntime
    except ImportError:
        return []
    have = onnxruntime.get_available_providers()
    return [w for w in FAST if w in have]


def default_model() -> str:
    """The trained detector when its file is there and this machine runs it fast; YOLOX-s otherwise.

    The search looks 4 times a second and steers a robot by what it sees: a detector that needs more than a
    second for a look (the trained one on a plain CPU) is not put in its place without being asked for by name.
    """
    if (MODEL_DIR / f"{TRAINED}.onnx").is_file() and fast_ways():
        return TRAINED
    return DEFAULT_MODEL


def model_path(name: str | None = None) -> Path:
    return MODEL_DIR / f"{name or default_model()}.onnx"


def warm_up() -> str:
    """Load the trained detector now, in a thread of its own, when it is the default; returns the default's name.

    medbot calls it at its start (with --allow-walk): the first walk's people watch must not wait for the load
    while the robot already walks. A load that fails says nothing here: whoever makes the detector next gets the error.
    """
    name = default_model()
    if name == TRAINED:

        def load() -> None:
            try:
                PersonDetector(name)
            except (OSError, ValueError):
                pass

        threading.Thread(target=load, name="person-detector-load", daemon=True).start()
    return name


def iou(a: Box, b: Box) -> float:
    ix = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))
    iy = max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
    inter = ix * iy
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union > 0 else 0.0


class PersonDetector:
    def __init__(self, name: str | None = None, path: Path | None = None, score_min: float = 0.35, nms: float = 0.45, turn: bool | None = None):
        """name: one of MODELS; None is default_model(). turn: None is the model's own (YOLOX: yes; the trained one: no)."""
        import cv2  # here: medbot's page runs without OpenCV

        name = name or default_model()
        if name not in MODELS:
            raise ValueError(f"unknown model {name!r}: one of {', '.join(MODELS)}")
        self.name, self.size = name, MODELS[name][0]
        self.path = path or model_path(name)
        if not self.path.is_file():
            raise FileNotFoundError(f"{self.path} is not there: run scripts/get-person-model.sh {name}")
        self.cv2 = cv2
        self.trained = name == TRAINED
        self.score_min, self.nms = score_min, nms
        self.turn = (not self.trained) if turn is None else turn
        self.last_ms = 0.0
        if self.trained:
            self.session, self.input, self.way = self._session(self.path)
            return
        self.net = cv2.dnn.readNet(str(self.path))
        self.grid, self.stride = self._grids(self.size)

    @staticmethod
    def _session(path: Path):
        """onnxruntime on the fastest way this machine has. The errors are the kinds the search and the watch already catch."""
        try:
            import onnxruntime
        except ImportError:
            raise ValueError(f"{TRAINED} needs onnxruntime: uv sync --group detect") from None
        key = (str(path.resolve()), path.stat().st_mtime_ns)
        with _SESSIONS_LOCK:  # a second maker waits for the first one's load and then shares it
            if key not in _SESSIONS:
                ways: list = [*fast_ways(), "CPUExecutionProvider"]
                if "CoreMLExecutionProvider" in ways:
                    COREML_CACHE.mkdir(parents=True, exist_ok=True)
                    ways[ways.index("CoreMLExecutionProvider")] = ("CoreMLExecutionProvider", {"ModelCacheDirectory": str(COREML_CACHE)})
                quiet = onnxruntime.SessionOptions()
                quiet.log_severity_level = 3  # errors only: CoreML's note on how it split the model is not for medbot's log
                try:
                    session = onnxruntime.InferenceSession(str(path), sess_options=quiet, providers=ways)
                except Exception as e:  # noqa: BLE001 (onnxruntime's own error classes: a broken file, a way that cannot start)
                    raise OSError(f"onnxruntime cannot load {path.name}: {type(e).__name__}") from None
                _SESSIONS[key] = (session, session.get_inputs()[0].name, session.get_providers()[0])
            return _SESSIONS[key]

    @staticmethod
    def _grids(size: int) -> tuple[np.ndarray, np.ndarray]:
        grids, strides = [], []
        for s in (8, 16, 32):
            n = size // s
            yv, xv = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
            grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
            strides.append(np.full((n * n, 1), s))
        return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)

    @staticmethod
    def _people(out: np.ndarray, score_min: float, r: float, w: int, h: int) -> list[Box]:
        """The trained detector's output (84 rows: centre x, centre y, width, height, 80 class scores; 8,400 columns) as boxes in the picture."""
        o = out.T
        score = o[:, 4 + PERSON]
        keep = score >= score_min
        boxes = []
        for (cx, cy, bw, bh), sc in zip((o[keep, :4] / r).tolist(), score[keep].tolist()):
            boxes.append(Box(max(0.0, cx - bw / 2), max(0.0, cy - bh / 2), min(float(w), cx + bw / 2), min(float(h), cy + bh / 2), sc))
        return boxes

    def _run(self, bgr: np.ndarray) -> list[Box]:
        """People in one picture, before the boxes of several looks are merged."""
        h, w = bgr.shape[:2]
        r = min(self.size / h, self.size / w)
        pad = np.full((self.size, self.size, 3), 114, np.uint8)
        nh, nw = max(1, int(h * r)), max(1, int(w * r))
        pad[:nh, :nw] = self.cv2.resize(bgr, (nw, nh), interpolation=self.cv2.INTER_LINEAR)
        if self.trained:  # RGB, 0..1
            blob = np.ascontiguousarray(pad[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32) / 255.0
            return self._people(self.session.run(None, {self.input: blob})[0][0], self.score_min, r, w, h)
        self.net.setInput(pad.transpose(2, 0, 1)[None].astype(np.float32))
        out = self.net.forward()[0]
        score = out[:, 4] * out[:, 5 + PERSON]
        keep = score >= self.score_min
        if not keep.any():
            return []
        o, s = out[keep], score[keep]
        xy = (o[:, :2] + self.grid[keep]) * self.stride[keep] / r
        wh = np.exp(o[:, 2:4]) * self.stride[keep] / r
        boxes = []
        for (cx, cy), (bw, bh), sc in zip(xy.tolist(), wh.tolist(), s.tolist()):
            boxes.append(Box(max(0.0, cx - bw / 2), max(0.0, cy - bh / 2), min(float(w), cx + bw / 2), min(float(h), cy + bh / 2), sc))
        return boxes

    def _merge(self, boxes: list[Box]) -> list[Box]:
        if not boxes:
            return []
        rects = [[b.x0, b.y0, b.w, b.h] for b in boxes]
        idx = self.cv2.dnn.NMSBoxes(rects, [b.score for b in boxes], self.score_min, self.nms)
        return sorted((boxes[int(i)] for i in np.array(idx).reshape(-1)), key=lambda b: -b.score)

    def detect(self, bgr: np.ndarray) -> list[Box]:
        """The people in a BGR picture (OpenCV's order), best first. Each box is in the picture's own pixels."""
        t = time.perf_counter()
        boxes = self._run(bgr)
        if self.turn:
            h = bgr.shape[0]
            # Turned clockwise: a pixel (x, y) of the turned picture is (y, h - 1 - x) of the picture.
            for b in self._run(self.cv2.rotate(bgr, self.cv2.ROTATE_90_CLOCKWISE)):
                boxes.append(Box(b.y0, h - b.x1, b.y1, h - b.x0, b.score, turned=True))
        found = self._merge(boxes)
        self.last_ms = (time.perf_counter() - t) * 1000
        return found
