"""The camera's intrinsics: a pinhole with OpenCV's 5 distortion numbers."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class Camera:
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    dist: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.0)  # k1 k2 p1 p2 k3
    # How wrong the focal length may be, as a share of itself (1 sigma). A distance
    # read from a tag is wrong by the same share, and the filter is told so.
    focal_sigma: float = 0.10
    calibrated: bool = False
    note: str = ""
    extra: dict = field(default_factory=dict, compare=False)

    @property
    def K(self) -> np.ndarray:
        return np.array([[self.fx, 0, self.cx], [0, self.fy, self.cy], [0, 0, 1.0]])

    @property
    def D(self) -> np.ndarray:
        return np.array(self.dist, dtype=float)

    @classmethod
    def guess(cls, width: int = 1280, height: int = 720, hfov_deg: float = 70.0) -> "Camera":
        """No calibration: a lens with no distortion and a guessed field of view."""
        f = width / 2 / math.tan(math.radians(hfov_deg) / 2)
        return cls(width, height, f, f, width / 2, height / 2, note=f"guess: {hfov_deg:g} deg wide, no distortion")

    def scaled(self, width: int, height: int) -> "Camera":
        """The same lens read at another picture size (same aspect)."""
        sx, sy = width / self.width, height / self.height
        return Camera(width, height, self.fx * sx, self.fy * sy, self.cx * sx, self.cy * sy, self.dist, self.focal_sigma, self.calibrated, self.note)

    def save(self, path: str | Path) -> None:
        import yaml

        d = {
            "width": self.width, "height": self.height,
            "fx": round(self.fx, 3), "fy": round(self.fy, 3), "cx": round(self.cx, 3), "cy": round(self.cy, 3),
            "dist": [round(float(v), 6) for v in self.dist],
            "focal_sigma": self.focal_sigma, "calibrated": self.calibrated, "note": self.note, **self.extra,
        }
        from ..files import out_path

        out_path(path, (".yaml", ".yml")).write_text("# Camera intrinsics for medbot.localize (OpenCV model: k1 k2 p1 p2 k3).\n" + yaml.safe_dump(d, sort_keys=False))

    @classmethod
    def load(cls, path: str | Path) -> "Camera":
        import yaml

        from ..files import MB, read_text

        d = yaml.safe_load(read_text(path, (".yaml", ".yml"), MB))
        known = {k: d[k] for k in ("width", "height", "fx", "fy", "cx", "cy", "focal_sigma", "calibrated", "note") if k in d}
        return cls(**known, dist=tuple(float(v) for v in d.get("dist", [0] * 5)))
