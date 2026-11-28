"""The map as the twin walks it: where the robot may stand, and which of those places hang together.

A cell is a square of `res` metres. The robot is a circle. A cell is
allowed for a radius when the gap between that square and the nearest
square that is not floor is at least the radius, with everything outside
the map counted as not floor. So wherever the robot's centre is inside an
allowed cell, corners and edges too, its circle touches floor only. The
planner and the follower work on these cells and need no more than that.

The operator can close places on top of that (`Grid.close`: the Blocked
path tags). `mask` gives the allowed cells with those taken out,
`open_mask` the ones the map alone allows. Closing only ever takes cells
away, so what holds for an open cell holds for every cell of `mask`.

No clock, no sockets: plain numbers and numpy.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

FLOOR = 1  # medbot.app's value for "floor seen"; 0 (not seen) and 2 (in the way) both block
SLACK_M = 1e-9  # 8 cells of 0.05 m must count as 0.40 m whatever the last bit of the sum says


def _gaps(floor: np.ndarray, reach: int) -> np.ndarray:
    """For each cell, the gap in cells between its square and the nearest square that is not floor.

    0 for a cell that is not floor and for its eight neighbours: their
    squares touch. Exact up to `reach` cells; farther cells say `reach`.
    """
    h, w = floor.shape
    # A ring outside the map is not floor. Farther rings never are the nearest one.
    bad = np.ones((h + 2, w + 2), dtype=bool)
    bad[1:-1, 1:-1] = ~floor
    # The gap between two squares is the distance between their centres with one cell taken off along
    # each axis. So: grow what is not floor by one cell all round, then measure from centre to centre.
    near = bad.copy()
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            near[max(dr, 0) : h + 2 + min(dr, 0), max(dc, 0) : w + 2 + min(dc, 0)] |= bad[max(-dr, 0) : h + 2 + min(-dr, 0), max(-dc, 0) : w + 2 + min(-dc, 0)]
    # Along each column: how many rows to the nearest grown cell, looking up and looking down.
    rows = np.arange(h + 2)[:, None]
    far = 4 * (h + w + reach + 8)
    above = np.maximum.accumulate(np.where(near, rows, -far), axis=0)
    below = np.minimum.accumulate(np.where(near, rows, far)[::-1], axis=0)[::-1]
    along = np.minimum(np.minimum(rows - above, below - rows), reach).astype(np.int64)
    # Then across: the nearest one is `dc` columns to the side and `along` rows off in that column.
    best = along * along
    for dc in range(1, reach + 1):
        side = along[:, dc:] ** 2 + dc * dc
        np.minimum(best[:, :-dc], side, out=best[:, :-dc])
        side = along[:, :-dc] ** 2 + dc * dc
        np.minimum(best[:, dc:], side, out=best[:, dc:])
    return np.minimum(np.sqrt(best[1:-1, 1:-1]), reach)


@dataclass
class Mask:
    """The allowed cells for one radius, and the areas they form.

    Every array has a ring of forbidden cells around the map, so a
    neighbour of a cell is always there to look at: cell (c, r) is at
    [r + 1, c + 1], and at r1 * pitch + c1 in the flat ones.
    """

    radius: float
    ok: np.ndarray  # (height + 2, width + 2) bool
    area: np.ndarray  # the same shape, int32: 0 not allowed, else the number of the area the cell is in
    sizes: list[int]  # cells in each area; sizes[0] is 0
    pitch: int  # width + 2
    flat: bytes = field(repr=False, default=b"")  # ok, one byte for each cell, for the planner's loop

    def at(self, c: int, r: int) -> bool:
        """Is cell (c, r) allowed? False outside the map."""
        return 0 <= r + 1 < self.ok.shape[0] and 0 <= c + 1 < self.pitch and bool(self.ok[r + 1, c + 1])

    def area_at(self, c: int, r: int) -> int:
        return int(self.area[r + 1, c + 1]) if 0 <= r + 1 < self.ok.shape[0] and 0 <= c + 1 < self.pitch else 0

    def largest(self) -> int:
        """The number of the area with the most cells; 0 when no cell is allowed."""
        return max(range(len(self.sizes)), key=self.sizes.__getitem__) if len(self.sizes) > 1 else 0


def _areas(ok: np.ndarray) -> tuple[np.ndarray, list[int]]:
    """Number the areas: cells that reach each other by steps up, down, left and right.

    The planner also steps diagonally, but only when both cells beside the
    step are allowed, so it reaches nothing more than these four steps do.
    """
    h, w = ok.shape
    flat = ok.ravel().tolist()
    area = [0] * (h * w)
    sizes = [0]
    for start in np.flatnonzero(ok).tolist():
        if area[start]:
            continue
        n = len(sizes)
        area[start] = n
        todo = deque([start])
        count = 0
        while todo:
            i = todo.popleft()
            count += 1
            for j in (i - 1, i + 1, i - w, i + w):  # the ring is never allowed, so j stays inside
                if flat[j] and not area[j]:
                    area[j] = n
                    todo.append(j)
        sizes.append(count)
    return np.array(area, dtype=np.int32).reshape(h, w), sizes


class Grid:
    """A floor map's cells with their place in the map's frame (docs/panel/CONTRACTS.md §2)."""

    def __init__(self, cells: bytes | np.ndarray, width: int, height: int, res: float, origin_x: float, origin_y: float):
        self.width, self.height, self.res = int(width), int(height), float(res)
        self.origin_x, self.origin_y = float(origin_x), float(origin_y)
        self.cells = np.frombuffer(bytes(cells), dtype=np.uint8).reshape(self.height, self.width) if not isinstance(cells, np.ndarray) else cells
        self._gap: np.ndarray | None = None
        self._gap_reach = 0
        self._open: dict[float, Mask] = {}  # for each radius, what the map alone allows
        self._closed: np.ndarray | None = None  # (height, width) bool: cells the operator closed; None when there are none
        self._masks: dict[float, Mask] = {}  # for each radius, the open mask with the closed cells taken out

    @classmethod
    def from_map(cls, floor_map: dict) -> Grid:
        """From what medbot.app.load_map returns."""
        return cls(floor_map["cells"], floor_map["width"], floor_map["height"], floor_map["resolution"], floor_map["origin"][0], floor_map["origin"][1])

    # --- places ---

    def to_cells(self, x: float, y: float) -> tuple[float, float]:
        """A map point in cell units: columns from the left edge, rows from the top edge."""
        return (x - self.origin_x) / self.res, self.height - (y - self.origin_y) / self.res

    def cell(self, x: float, y: float) -> tuple[int, int]:
        """The column and row of the cell a map point is in. It may be outside the map."""
        u, v = self.to_cells(x, y)
        return int(np.floor(u)), int(np.floor(v))

    def inside(self, c: int, r: int) -> bool:
        return 0 <= c < self.width and 0 <= r < self.height

    def centre(self, c: int, r: int) -> tuple[float, float]:
        return self.origin_x + (c + 0.5) * self.res, self.origin_y + (self.height - r - 0.5) * self.res

    # --- where the robot may stand ---

    def gap(self, at_least: float) -> np.ndarray:
        """Metres from each cell's square to the nearest square that is not floor, exact up to `at_least`."""
        reach = int(np.ceil(at_least / self.res)) + 2
        if self._gap is None or reach > self._gap_reach:
            self._gap, self._gap_reach = _gaps(self.cells == FLOOR, reach) * self.res, reach
        return self._gap

    def open_mask(self, radius: float) -> Mask:
        """The cells the map allows for a robot of this radius, whatever the operator closed. Made once for each radius."""
        if radius not in self._open:
            ok = np.zeros((self.height + 2, self.width + 2), dtype=bool)
            ok[1:-1, 1:-1] = self.gap(radius) >= radius - SLACK_M
            self._open[radius] = self._made(radius, ok)
        return self._open[radius]

    def mask(self, radius: float) -> Mask:
        """The cells allowed for a robot of this radius: the map's, without the closed ones. Made once for each radius and each `close`."""
        if self._closed is None:
            return self.open_mask(radius)
        if radius not in self._masks:
            ok = self.open_mask(radius).ok.copy()
            ok[1:-1, 1:-1] &= ~self._closed
            self._masks[radius] = self._made(radius, ok)
        return self._masks[radius]

    def _made(self, radius: float, ok: np.ndarray) -> Mask:
        area, sizes = _areas(ok)
        return Mask(radius, ok, area, sizes, self.width + 2, ok.tobytes())

    # --- what the operator closed ---

    def close(self, places: list[tuple[float, float]], keep: float) -> None:
        """Close every cell that has a point nearer than `keep` metres to one of the places; no places opens all again.

        So anywhere inside a cell of `mask`, corners and edges too, the
        robot's centre is at least `keep` from each place: the same promise
        the radius gives for things in the way.
        """
        self._masks = {}
        self._closed = None
        if not places:
            return
        closed = np.zeros((self.height, self.width), dtype=bool)
        for x, y in places:
            u, v = self.to_cells(x, y)
            reach = keep / self.res + 1
            c0, c1 = max(0, int(np.floor(u - reach))), min(self.width, int(np.floor(u + reach)) + 1)
            r0, r1 = max(0, int(np.floor(v - reach))), min(self.height, int(np.floor(v + reach)) + 1)
            if c0 >= c1 or r0 >= r1:
                continue  # a place far off the map closes nothing
            # From the place to the nearest point of each cell's square, in cells.
            du = np.maximum(np.maximum(np.arange(c0, c1) - u, u - np.arange(c0 + 1, c1 + 1)), 0.0)
            dv = np.maximum(np.maximum(np.arange(r0, r1) - v, v - np.arange(r0 + 1, r1 + 1)), 0.0)
            closed[r0:r1, c0:c1] |= np.hypot(du[None, :], dv[:, None]) * self.res < keep - SLACK_M
        self._closed = closed
