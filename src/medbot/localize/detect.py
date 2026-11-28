"""Find tags in a picture and measure each one's pose relative to the camera.

The detector is OpenCV's ArUco module (cv2.aruco), which also reads the
AprilTag families. OpenCV is under the Apache 2.0 licence.

A square seen from far away fits two poses almost equally well: the true one,
and one with the tag turned the other way about the line of sight. Both come
back, with how well each fits. The tag's centre is nearly the same in both, so
the position is safe to use; the tag's turn is used only when one pose fits
clearly better (see pose.py).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from .camera import Camera
from .frames import make_T

_DICTS = {
    "tag36h11": cv2.aruco.DICT_APRILTAG_36h11,
    "tag25h9": cv2.aruco.DICT_APRILTAG_25h9,
    "tag16h5": cv2.aruco.DICT_APRILTAG_16h5,
    "aruco4x4": cv2.aruco.DICT_4X4_250,
    "aruco5x5": cv2.aruco.DICT_5X5_250,
}


def dictionary(family: str):
    return cv2.aruco.getPredefinedDictionary(_DICTS[family])


def cells(family: str) -> int:
    """Cells along one side of the black square, its border included."""
    return dictionary(family).markerSize + 2


def square_points(size: float) -> np.ndarray:
    """The black square's corners in the tag's frame, in the order the detector gives them."""
    h = size / 2
    return np.array([[-h, h, 0], [h, h, 0], [h, -h, 0], [-h, -h, 0]], dtype=np.float64)


@dataclass(frozen=True)
class DetectorOptions:
    family: str = "tag36h11"
    min_side_px: float = 28.0       # smaller than this: too small to measure
    max_range_m: float = 6.0        # farther than this: not used
    max_oblique_deg: float = 65.0   # angle between the tag's facing and the line to the camera
    max_blur_cells: float = 0.8     # width of the tag's edges, in tag cells; more is blurred
    max_reproj_px: float = 2.0      # the square does not fit a flat tag of this size
    corner_sigma_px: float = 0.5    # how well a corner is found, for the uncertainty
    border_px: int = 4              # a tag that touches the picture's edge is cut: not used


@dataclass
class Detection:
    tag_id: int
    corners: np.ndarray                 # 4x2 pixels: top-left, top-right, bottom-right, bottom-left
    side_px: float                      # shortest side
    size: float | None = None           # metres, from the tag map; None: tag not in the map
    T_cam_tag: np.ndarray | None = None
    T_cam_tag_alt: np.ndarray | None = None  # the second pose that fits
    reproj_px: float = float("nan")
    ambiguity: float = float("nan")     # second pose's error / first pose's error; near 1 is ambiguous
    range_m: float = float("nan")
    oblique_deg: float = float("nan")
    blur_cells: float = float("nan")
    pose_cov: np.ndarray | None = None  # 6x6 for (rvec, tvec), from the corner noise
    rvec: np.ndarray | None = None
    tvec: np.ndarray | None = None
    rejected: str | None = None         # why this detection is not used; None: it is used
    quality: float = 0.0                # 0 to 1: 1 is near, large, sharp and seen from the front

    def as_dict(self) -> dict:
        r = lambda v: None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 3)
        return {
            "id": self.tag_id, "corners": np.round(self.corners, 1).tolist(), "side_px": r(self.side_px),
            "range_m": r(self.range_m), "oblique_deg": r(self.oblique_deg), "reproj_px": r(self.reproj_px),
            "ambiguity": r(self.ambiguity), "blur_cells": r(self.blur_cells), "quality": r(self.quality),
            "rejected": self.rejected,
            "tag_in_camera": None if self.T_cam_tag is None else np.round(self.T_cam_tag[:3, 3], 3).tolist(),
        }


def edge_width_px(gray: np.ndarray, corners: np.ndarray) -> float:
    """How wide the tag's black-to-white edges are, in pixels. About 2 for a sharp picture."""
    x0, y0 = np.floor(corners.min(axis=0)).astype(int) - 3
    x1, y1 = np.ceil(corners.max(axis=0)).astype(int) + 4
    h, w = gray.shape
    roi = gray[max(y0, 0):min(y1, h), max(x0, 0):min(x1, w)].astype(np.float32)
    if roi.shape[0] < 6 or roi.shape[1] < 6:
        return float("inf")
    gx = cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3) / 8
    gy = cv2.Sobel(roi, cv2.CV_32F, 0, 1, ksize=3) / 8
    lo, hi = np.percentile(roi, [5, 95])
    peak = float(np.percentile(np.hypot(gx, gy), 97))
    return float((hi - lo) / max(peak, 1e-3))


def solve_square(corners: np.ndarray, size: float, camera: Camera):
    """Both poses of a flat square that fit these corners, best first: [(rvec, tvec, error px)]."""
    n, rvecs, tvecs, errs = cv2.solvePnPGeneric(
        square_points(size), corners.reshape(4, 1, 2).astype(np.float64), camera.K, camera.D, flags=cv2.SOLVEPNP_IPPE_SQUARE)
    out = [(rvecs[i].reshape(3), tvecs[i].reshape(3), float(np.ravel(errs)[i])) for i in range(n)]
    return sorted(out, key=lambda s: s[2])


def to_T(rvec, tvec) -> np.ndarray:
    return make_T(cv2.Rodrigues(np.asarray(rvec, dtype=float))[0], tvec)


def pose_covariance(rvec, tvec, size: float, camera: Camera, sigma_px: float) -> np.ndarray:
    """6x6 covariance of (rvec, tvec) when every corner coordinate is off by sigma_px."""
    _, jac = cv2.projectPoints(square_points(size), rvec, tvec, camera.K, camera.D)
    J = jac[:, :6]
    return sigma_px ** 2 * np.linalg.pinv(J.T @ J)


@dataclass
class Detector:
    camera: Camera
    options: DetectorOptions = field(default_factory=DetectorOptions)

    def __post_init__(self):
        p = cv2.aruco.DetectorParameters()
        p.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        p.cornerRefinementWinSize = 4
        p.adaptiveThreshWinSizeMin, p.adaptiveThreshWinSizeMax, p.adaptiveThreshWinSizeStep = 5, 45, 10
        p.minMarkerPerimeterRate = 0.02
        self._cells = cells(self.options.family)
        self._aruco = cv2.aruco.ArucoDetector(dictionary(self.options.family), p)

    def detect(self, image: np.ndarray, sizes: dict[int, float] | float | None = None) -> list[Detection]:
        """Every tag in the picture. sizes: the side of each tag's black square in metres,
        by id, or one number for all. A tag with no size gets no pose and is not used."""
        o, cam = self.options, self.camera
        gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        if (w, h) != (cam.width, cam.height):
            raise ValueError(f"the picture is {w}x{h} but the camera file is for {cam.width}x{cam.height}")
        found, ids, _ = self._aruco.detectMarkers(gray)
        out = []
        for c, tid in zip(found, [] if ids is None else ids.ravel()):
            c = c.reshape(4, 2).astype(np.float64)
            sides = np.linalg.norm(c - np.roll(c, -1, axis=0), axis=1)
            d = Detection(int(tid), c, float(sides.min()))
            d.blur_cells = edge_width_px(gray, c) / (float(sides.mean()) / self._cells)
            d.size = sizes if isinstance(sizes, (int, float)) else (sizes or {}).get(int(tid))
            out.append(d)
            if d.size is None:
                d.rejected = "not in the tag map"
                continue
            sols = solve_square(c, d.size, cam)
            (d.rvec, d.tvec, d.reproj_px) = sols[0]
            d.T_cam_tag = to_T(d.rvec, d.tvec)
            if len(sols) > 1:
                d.T_cam_tag_alt = to_T(sols[1][0], sols[1][1])
                d.ambiguity = sols[1][2] / max(sols[0][2], 1e-3)
            d.range_m = float(np.linalg.norm(d.tvec))
            # The tag's facing against the line from the tag to the camera.
            cosang = float(-(d.T_cam_tag[:3, 2] @ d.tvec) / d.range_m)
            d.oblique_deg = math.degrees(math.acos(max(-1.0, min(1.0, cosang))))
            sigma = max(o.corner_sigma_px, d.reproj_px)
            d.pose_cov = pose_covariance(d.rvec, d.tvec, d.size, cam, sigma)
            b = o.border_px
            if c[:, 0].min() < b or c[:, 1].min() < b or c[:, 0].max() > w - 1 - b or c[:, 1].max() > h - 1 - b:
                d.rejected = "cut by the picture's edge"
            elif d.side_px < o.min_side_px:
                d.rejected = f"small: {d.side_px:.0f} px"
            elif d.range_m > o.max_range_m:
                d.rejected = f"far: {d.range_m:.1f} m"
            elif d.oblique_deg > o.max_oblique_deg:
                d.rejected = f"oblique: {d.oblique_deg:.0f} deg"
            elif d.blur_cells > o.max_blur_cells:
                d.rejected = f"blurred: edges {d.blur_cells:.2f} of a cell wide"
            elif d.reproj_px > o.max_reproj_px:
                d.rejected = f"does not fit a flat square: {d.reproj_px:.1f} px"
            d.quality = float(np.clip(min(
                (d.side_px - o.min_side_px) / (3 * o.min_side_px),
                1 - d.oblique_deg / o.max_oblique_deg,
                1 - d.blur_cells / o.max_blur_cells,
                1 - d.reproj_px / o.max_reproj_px), 0, 1)) if d.rejected is None else 0.0
        return out
