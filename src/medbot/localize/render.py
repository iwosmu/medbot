"""Draw tags as a camera at a known place would see them.

For tests and the bench run only. These are not pictures from the robot.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .camera import Camera
from .detect import cells, dictionary
from .frames import inv_T
from .tagmap import Tag

BLACK, WHITE = 28.0, 225.0


def tag_texture(family: str, tag_id: int, px_per_cell: int = 24) -> np.ndarray:
    """The tag with a white margin one cell wide."""
    n = cells(family)
    img = cv2.aruco.generateImageMarker(dictionary(family), tag_id, n * px_per_cell)
    img = cv2.copyMakeBorder(img, px_per_cell, px_per_cell, px_per_cell, px_per_cell, cv2.BORDER_CONSTANT, value=255)
    return (BLACK + (WHITE - BLACK) * (img.astype(np.float32) / 255.0)).astype(np.float32)


def background(camera: Camera, rng: np.random.Generator | None = None) -> np.ndarray:
    """A grey wall, lighter at the top, with a little texture."""
    h, w = camera.height, camera.width
    img = np.tile(np.linspace(150, 105, h, dtype=np.float32)[:, None], (1, w))
    if rng is not None:
        coarse = rng.normal(0, 10, (h // 40 + 2, w // 40 + 2)).astype(np.float32)
        img += cv2.resize(coarse, (w, h), interpolation=cv2.INTER_CUBIC)
    return img


def _distort_maps(camera: Camera, pad: int):
    """For each pixel of the real (distorted) picture: where to read the ideal picture."""
    u, v = np.meshgrid(np.arange(camera.width, dtype=np.float32), np.arange(camera.height, dtype=np.float32))
    pts = np.stack([u.ravel(), v.ravel()], axis=1).reshape(-1, 1, 2)
    n = cv2.undistortPoints(pts, camera.K, camera.D).reshape(-1, 2)
    mx = (n[:, 0] * camera.fx + camera.cx + pad).reshape(camera.height, camera.width).astype(np.float32)
    my = (n[:, 1] * camera.fy + camera.cy + pad).reshape(camera.height, camera.width).astype(np.float32)
    return mx, my


_MAPS: dict = {}


def draw(camera: Camera, planes: list[tuple[np.ndarray, np.ndarray]], *, bg: np.ndarray | None = None,
         blur_px: float = 0.0, noise: float = 0.0, light: float = 1.0,
         rng: np.random.Generator | None = None, supersample: int = 2) -> np.ndarray:
    """A grey picture (uint8) of flat printed sheets. Each plane is (its picture as float32,
    its 4 corners in the camera's frame: top-left, top-right, bottom-right, bottom-left).
    The camera's lens distortion is drawn in."""
    w, h, ss = camera.width, camera.height, supersample
    has_dist = bool(np.any(np.abs(camera.D) > 0))
    pad = int(0.25 * w) if has_dist else 0
    W, H = (w + 2 * pad) * ss, (h + 2 * pad) * ss
    base = background(camera, rng) if bg is None else bg.astype(np.float32)
    canvas = cv2.resize(cv2.copyMakeBorder(base, pad, pad, pad, pad, cv2.BORDER_REPLICATE), (W, H), interpolation=cv2.INTER_LINEAR)
    K = camera.K.copy()
    K[0, 2] += pad
    K[1, 2] += pad
    K[:2] *= ss
    K[:2, 2] += (ss - 1) / 2  # pixel centres after the scale
    drawn = []
    for tex, pc in planes:
        pc = np.asarray(pc, dtype=float)
        normal = np.cross(pc[1] - pc[0], pc[3] - pc[0])  # points away from the printed side's viewer
        if pc[:, 2].min() < 0.05 or normal @ pc.mean(axis=0) <= 0:
            continue  # behind the camera, or seen from the back
        uv = (K @ (pc / pc[:, 2:3]).T).T[:, :2]
        if uv[:, 0].max() < 0 or uv[:, 1].max() < 0 or uv[:, 0].min() > W or uv[:, 1].min() > H:
            continue
        drawn.append((float(pc[:, 2].mean()), tex, uv))
    for _, tex, uv in sorted(drawn, key=lambda d: -d[0]):  # far ones first
        th, tw = tex.shape
        src = np.array([[-0.5, -0.5], [tw - 0.5, -0.5], [tw - 0.5, th - 0.5], [-0.5, th - 0.5]], dtype=np.float32)
        Hm = cv2.getPerspectiveTransform(src, uv.astype(np.float32))
        area = abs(float(cv2.contourArea(uv.astype(np.float32))))
        k = max(1.0, math.sqrt(th * tw / max(area, 1.0)))  # shrinking a lot: smooth first, or the cells alias
        if k > 1.5:
            tex = cv2.GaussianBlur(tex, (0, 0), 0.4 * k)
        warped = cv2.warpPerspective(tex, Hm, (W, H), flags=cv2.INTER_LINEAR)
        mask = cv2.warpPerspective(np.ones_like(tex), Hm, (W, H), flags=cv2.INTER_LINEAR)
        canvas = canvas * (1 - mask) + warped * mask
    img = cv2.resize(canvas, (w + 2 * pad, h + 2 * pad), interpolation=cv2.INTER_AREA) if ss > 1 else canvas
    if has_dist:
        key = (camera, pad)
        if key not in _MAPS:
            _MAPS.clear()
            _MAPS[key] = _distort_maps(camera, pad)
        img = cv2.remap(img, *_MAPS[key], interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if blur_px > 0:
        img = cv2.GaussianBlur(img, (0, 0), blur_px)
    img = img * light
    if noise > 0:
        img = img + (rng or np.random.default_rng(0)).normal(0, noise, img.shape).astype(np.float32)
    return np.clip(img, 0, 255).astype(np.uint8)


def render(camera: Camera, T_map_cam: np.ndarray, tags: list[Tag], family: str = "tag36h11", **kw) -> np.ndarray:
    """The given tags as the camera at T_map_cam sees them. Walls are not drawn:
    give only the tags the camera can really see. Other options: see draw()."""
    T_cam_map = inv_T(T_map_cam)
    n = cells(family)
    planes = []
    for t in tags:
        half = t.size / 2 * (n + 2) / n  # the sheet: the square and its white margin
        sheet = np.array([[-half, half, 0, 1], [half, half, 0, 1], [half, -half, 0, 1], [-half, -half, 0, 1]], dtype=float)
        planes.append((tag_texture(family, t.id), (T_cam_map @ t.T_map_tag @ sheet.T).T[:, :3]))
    return draw(camera, planes, **kw)


def render_board(camera: Camera, T_cam_board: np.ndarray, board, px_per_square: int = 80, **kw) -> np.ndarray:
    """The ChArUco board as the camera sees it. The board's frame is OpenCV's:
    origin at its top-left corner, x to the right, y down."""
    cols, rows = board.getChessboardSize()
    sq = board.getSquareLength()
    tex = board.generateImage((cols * px_per_square, rows * px_per_square), marginSize=0).astype(np.float32)
    tex = BLACK + (WHITE - BLACK) * tex / 255.0
    corners = np.array([[0, 0, 0, 1], [cols * sq, 0, 0, 1], [cols * sq, rows * sq, 0, 1], [0, rows * sq, 0, 1]], dtype=float)
    return draw(camera, [(tex, (T_cam_board @ corners.T).T[:, :3])], **kw)
