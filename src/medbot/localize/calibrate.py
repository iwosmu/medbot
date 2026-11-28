"""Camera calibration from a video of the printed ChArUco board, and the camera's place on the robot."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .camera import Camera
from .frames import Mount, inv_T, make_T, T_map_tag
from .sheet import charuco_board

MIN_CORNERS = 10
GRID = (4, 3)  # the picture cut into this many parts, to see which parts the board visited


@dataclass
class View:
    index: int
    corners: np.ndarray  # Nx2
    ids: np.ndarray      # N


def find_board(gray: np.ndarray, detector) -> tuple[np.ndarray, np.ndarray] | None:
    corners, ids, _, _ = detector.detectBoard(gray)
    if ids is None or len(ids) < MIN_CORNERS:
        return None
    return np.asarray(corners, dtype=np.float32).reshape(-1, 2), np.asarray(ids).ravel()


def pick_views(images, square_m: float | None = None, max_views: int = 60, min_move_px: float = 40.0) -> tuple[list[View], tuple[int, int], int]:
    """Go through the pictures; keep those where the board is seen and has moved since the last kept one."""
    det = cv2.aruco.CharucoDetector(charuco_board(square_m))
    kept: list[View] = []
    size, seen, last = None, 0, None
    for i, img in enumerate(images):
        gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        size = (gray.shape[1], gray.shape[0])
        found = find_board(gray, det)
        if found is None:
            continue
        seen += 1
        c, ids = found
        mark = np.r_[c.mean(axis=0), c.std(axis=0) * 3]
        if last is not None and np.abs(mark - last).max() < min_move_px:
            continue
        last = mark
        kept.append(View(i, c, ids))
    if len(kept) > max_views:
        kept = [kept[int(round(k))] for k in np.linspace(0, len(kept) - 1, max_views)]
    return kept, size, seen


def coverage(views: list[View], size: tuple[int, int]) -> float:
    """The share of the picture's parts in which board corners were seen."""
    hit = np.zeros(GRID[::-1], bool)
    for v in views:
        gx = np.clip((v.corners[:, 0] / size[0] * GRID[0]).astype(int), 0, GRID[0] - 1)
        gy = np.clip((v.corners[:, 1] / size[1] * GRID[1]).astype(int), 0, GRID[1] - 1)
        hit[gy, gx] = True
    return float(hit.mean())


def calibrate(views: list[View], size: tuple[int, int], square_m: float | None = None) -> Camera:
    """Intrinsics from the kept views. Raises ValueError when there is too little to work with."""
    if len(views) < 8:
        raise ValueError(f"the board was found in {len(views)} different views; 8 is the least, 25 or more is good")
    board = charuco_board(square_m)
    all_obj = board.getChessboardCorners()
    obj = [all_obj[v.ids].astype(np.float32) for v in views]
    img = [v.corners.astype(np.float32) for v in views]
    flags = cv2.CALIB_FIX_K3  # k3 only fits noise on a lens like this one
    rms, K, D, _, _, sd, _, per_view = cv2.calibrateCameraExtended(obj, img, size, None, None, flags=flags)
    cov = coverage(views, size)
    sd_f = float(np.ravel(sd)[0]) / K[0, 0]
    # What to tell the filter: three times the solver's own figure, never under 0.5 %,
    # and 3 % when the board did not visit the whole picture or the fit is poor.
    focal_sigma = max(0.005, 3 * sd_f)
    if cov < 0.75 or rms > 1.0:
        focal_sigma = max(focal_sigma, 0.03)
    return Camera(size[0], size[1], float(K[0, 0]), float(K[1, 1]), float(K[0, 2]), float(K[1, 2]),
                  tuple(float(v) for v in np.ravel(D)[:5]), focal_sigma=round(float(focal_sigma), 4), calibrated=True,
                  note=f"ChArUco, {len(views)} views, rms {rms:.2f} px, coverage {cov:.0%}",
                  extra={"rms_px": round(float(rms), 3), "views": len(views), "coverage": round(cov, 2),
                         "worst_view_px": round(float(np.max(per_view)), 3)})


def verdict(cam: Camera) -> list[str]:
    """What a person should know about this calibration."""
    e, out = cam.extra, []
    if e.get("rms_px", 0) > 1.0:
        out.append(f"The fit is poor (rms {e['rms_px']} px; under 0.5 is good). Is the board flat? Was it moved slowly?")
    if e.get("coverage", 1) < 0.75:
        out.append(f"The board visited only {e['coverage']:.0%} of the picture. Show it in the corners and at the edges too.")
    if e.get("views", 99) < 25:
        out.append(f"Only {e['views']} different views. 25 or more gives a steadier result.")
    return out or ["Good: low error, the whole picture covered."]


def mount_from_board(gray: np.ndarray, camera: Camera, *, distance: float, height: float, left: float = 0.0, square_m: float | None = None) -> Mount | None:
    """The camera's place on the robot from one picture of the calibration board on a wall.

    The robot stands square to the wall. distance: from the mark under the middle of
    the robot's body to the wall, along the floor. height: the board's centre above
    the floor. left: the board's centre to the left of the robot's centre line.
    """
    board = charuco_board(square_m)
    found = find_board(gray, cv2.aruco.CharucoDetector(board))
    if found is None:
        return None
    c, ids = found
    obj = board.getChessboardCorners()[ids].astype(np.float64)
    ok, rvec, tvec = cv2.solvePnP(obj, c.astype(np.float64), camera.K, camera.D, flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok:
        return None
    R = cv2.Rodrigues(rvec)[0]
    cols, rows = board.getChessboardSize()
    sq = board.getSquareLength()
    centre = R @ np.array([cols * sq / 2, rows * sq / 2, 0.0]) + tvec.ravel()
    # The board hangs upright: of its two in-plane axes, "right" is the one that
    # points right in the picture and "up" the one that points up.
    right = R[:, 0] if R[0, 0] > 0 else -R[:, 0]
    up = R[:, 1] if R[1, 1] < 0 else -R[:, 1]
    T_cam_wall = make_T(np.column_stack([right, up, np.cross(right, up)]), centre)
    T_robot_wall = T_map_tag(distance, left, height, math.pi)
    return Mount.from_T(T_robot_wall @ inv_T(T_cam_wall))


def mount_median(mounts: list[Mount]) -> Mount:
    med = lambda k: float(np.median([getattr(m, k) for m in mounts]))
    return Mount(med("forward"), med("left"), med("height"), med("tilt"), med("roll"), med("pan"), True)
