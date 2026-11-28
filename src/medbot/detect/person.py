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
"""

from __future__ import annotations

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


def model_path(name: str = DEFAULT_MODEL) -> Path:
    return MODEL_DIR / f"{name}.onnx"


def iou(a: Box, b: Box) -> float:
    ix = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))
    iy = max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
    inter = ix * iy
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union > 0 else 0.0


class PersonDetector:
    def __init__(self, name: str = DEFAULT_MODEL, path: Path | None = None, score_min: float = 0.35, nms: float = 0.45, turn: bool = True):
        import cv2  # here: medbot's page runs without OpenCV

        if name not in MODELS:
            raise ValueError(f"unknown model {name!r}: one of {', '.join(MODELS)}")
        self.name, self.size = name, MODELS[name][0]
        self.path = path or model_path(name)
        if not self.path.is_file():
            raise FileNotFoundError(f"{self.path} is not there: run scripts/get-person-model.sh {name}")
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(self.path))
        self.score_min, self.nms, self.turn = score_min, nms, turn
        self.grid, self.stride = self._grids(self.size)
        self.last_ms = 0.0

    @staticmethod
    def _grids(size: int) -> tuple[np.ndarray, np.ndarray]:
        grids, strides = [], []
        for s in (8, 16, 32):
            n = size // s
            yv, xv = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
            grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
            strides.append(np.full((n * n, 1), s))
        return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)

    def _run(self, bgr: np.ndarray) -> list[Box]:
        """People in one picture, before the boxes of several looks are merged."""
        h, w = bgr.shape[:2]
        r = min(self.size / h, self.size / w)
        pad = np.full((self.size, self.size, 3), 114, np.uint8)
        nh, nw = max(1, int(h * r)), max(1, int(w * r))
        pad[:nh, :nw] = self.cv2.resize(bgr, (nw, nh), interpolation=self.cv2.INTER_LINEAR)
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
