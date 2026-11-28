"""Where to stand and look so the camera has seen the room's floor: the sweep of a search.

The camera looks forward with a limited field of view, about 25 to 45 cm above the floor, and walls
and furniture hide what is behind them. So the sweep is a set of VIEWPOINTS: the robot walks to each and
turns once on the spot, and from each it sees the floor around it as far as `see_m`, up to the first
thing in the way along each ray (line of sight on the map's grid; nothing is seen through a wall).

Why viewpoints and not a lawn-mower: a lawn-mower's strips assume the camera sees sideways as far as the
strip's width, through whatever stands in the room. It does not, here: a person lying behind a table or in
an alcove is missed by straight strips, and the strips spend most of their time in open floor that one look
around would cover. Viewpoints are chosen where they see the most floor not seen yet (greedy cover: each
next one adds the most), until `cover` of the floor is seen or a viewpoint adds less than `least`.
They are visited nearest first from the start: short legs, no plan through the whole room at once.

The grid's frame is the map's (docs: nav/floor.py, twin/grid.py): row 0 is the picture's top row,
x = origin_x + (col + 0.5) * res, y = origin_y + (rows - 1 - row + 0.5) * res. Plain numpy: the twin
(twin/grid.py) and the real walk (nav/floor.py) both call it with their own arrays.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

SEE_M = 4.0  # ASSUMED: how far the detector finds a person lying on the floor in the robot's picture
STEP_M = 0.75  # the candidates' spacing
COVER = 0.95
LEAST = 0.02  # a viewpoint that adds less than this share of the floor is not worth the walk
MAX_POINTS = 40
RAYS = 360


@dataclass
class Sweep:
    points: list[tuple[float, float]]  # the viewpoints, in the order to visit them
    covered: float  # the share of the floor seen from all of them
    seen: np.ndarray  # bool, the floor cells seen
    floor_cells: int


def _xy(rows: np.ndarray, cols: np.ndarray, shape, res: float, origin) -> tuple[np.ndarray, np.ndarray]:
    return origin[0] + (cols + 0.5) * res, origin[1] + (shape[0] - 1 - rows + 0.5) * res


def visible(opaque: np.ndarray, res: float, origin, at: tuple[float, float], see_m: float = SEE_M, rays: int = RAYS) -> np.ndarray:
    """The cells seen from `at`: along each of `rays` rays, every cell up to the first opaque one (that one too: its face is seen)."""
    h, w = opaque.shape
    c0 = (at[0] - origin[0]) / res
    r0 = h - (at[1] - origin[1]) / res  # in cells, row 0 at the top
    steps = int(see_m / (res / 2))
    t = (np.arange(1, steps + 1) * 0.5)[None, :]  # in cells
    a = np.linspace(0, 2 * math.pi, rays, endpoint=False)[:, None]
    cols = np.floor(c0 + np.cos(a) * t).astype(np.int64)
    rows = np.floor(r0 - np.sin(a) * t).astype(np.int64)
    inside = (cols >= 0) & (cols < w) & (rows >= 0) & (rows < h)
    hit = np.zeros_like(inside)
    hit[inside] = opaque[rows[inside], cols[inside]]
    hit |= ~inside  # off the map: nothing more along this ray
    # Each ray sees up to and with its first hit.
    first = np.where(hit.any(axis=1), hit.argmax(axis=1), steps)
    keep = (np.arange(steps)[None, :] <= first[:, None]) & inside
    seen = np.zeros((h, w), dtype=bool)
    seen[rows[keep], cols[keep]] = True
    return seen


def plan(stand: np.ndarray, floor: np.ndarray, opaque: np.ndarray, res: float, origin, start: tuple[float, float],
         see_m: float = SEE_M, step_m: float = STEP_M, cover: float = COVER, least: float = LEAST, max_points: int = MAX_POINTS) -> Sweep:  # fmt: skip
    """Viewpoints from which the camera sees `cover` of the floor.

    stand: where the robot's centre may be (its own area only); floor: the cells to look at; opaque: what
    hides what is behind it. All three are bool arrays of the map's shape.
    """
    h, w = stand.shape
    k = max(1, round(step_m / res))
    rows, cols = np.nonzero(stand)
    pick = (rows % k == k // 2) & (cols % k == k // 2)
    rows, cols = rows[pick], cols[pick]
    xs, ys = _xy(rows, cols, stand.shape, res, origin)
    candidates = list(zip(xs.tolist(), ys.tolist()))
    total = int(floor.sum())
    if not candidates or total == 0:
        return Sweep([], 0.0, np.zeros_like(floor), total)
    views = [visible(opaque, res, origin, p, see_m) & floor for p in candidates]
    seen = np.zeros_like(floor)
    chosen: list[tuple[float, float]] = []
    while len(chosen) < max_points and seen.sum() < cover * total:
        gains = [int((v & ~seen).sum()) for v in views]
        best = int(np.argmax(gains))
        if gains[best] < least * total:
            break
        chosen.append(candidates[best])
        seen |= views[best]
    # Nearest first, from the start.
    order, here, left = [], start, list(chosen)
    while left:
        nxt = min(left, key=lambda p: math.dist(p, here))
        left.remove(nxt)
        order.append(nxt)
        here = nxt
    return Sweep(order, float(seen.sum()) / total, seen, total)
