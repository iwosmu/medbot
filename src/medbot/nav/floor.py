"""The floor map as a grid for planning.

It reads the map with medbot's own loader (app.load_map: a ROS map_server
YAML file and its PNG). A cell is floor only where the scan saw floor. Cells
in the way AND cells not seen are both blocked. Blocked cells are grown by a
radius, so a path for the robot's centre keeps the body clear.

Frame: metres, x right, y up, the YAML's origin is the picture's lower-left
corner. Row 0 of the grid is the picture's top row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Cerber standing: about 0.61 m long, 0.37 m wide.
ROBOT_LENGTH_M, ROBOT_WIDTH_M = 0.61, 0.37
# The circle around its corners. With this radius the robot may turn on the spot anywhere on a path.
ROBOT_RADIUS_M = math.hypot(ROBOT_LENGTH_M, ROBOT_WIDTH_M) / 2


def clearance(blocked: np.ndarray, resolution: float, up_to_m: float) -> np.ndarray:
    """Metres from each cell's centre to the nearest blocked cell's centre, exact up to `up_to_m`, then inf."""
    h, w = blocked.shape
    r = int(math.ceil(up_to_m / resolution))
    out = np.full((h, w), np.inf, dtype=np.float32)
    out[blocked] = 0.0
    padded = np.pad(blocked, r)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            d = math.hypot(dx, dy) * resolution
            if d == 0.0 or d > up_to_m:
                continue
            shifted = padded[r + dy : r + dy + h, r + dx : r + dx + w]
            np.minimum(out, np.where(shifted, np.float32(d), np.float32(np.inf)), out=out)
    return out


@dataclass
class FloorMap:
    floor: np.ndarray  # bool, True where the scan saw free floor
    occupied: np.ndarray  # bool, True where something is in the way
    resolution: float
    origin: tuple[float, float]
    name: str = ""

    @classmethod
    def load(cls, yaml_file: str | Path) -> FloorMap:
        # Imported here: app.py will import this package for the "click a point" routes.
        # The loader belongs in its own module; then this goes to the top.
        from ..app import FLOOR, IN_THE_WAY, load_map

        m = load_map(Path(yaml_file))
        if abs(m["origin"][2]) > 1e-9:
            raise ValueError(f"{yaml_file}: a turned map origin is not supported")
        cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"])
        return cls(cells == FLOOR, cells == IN_THE_WAY, m["resolution"], (m["origin"][0], m["origin"][1]), m["name"])

    @property
    def shape(self) -> tuple[int, int]:
        return self.floor.shape

    @property
    def unknown(self) -> np.ndarray:
        return ~self.floor & ~self.occupied

    def cell(self, x: float, y: float) -> tuple[int, int]:
        """(row, col) of a map point. It may lie outside the grid."""
        col = math.floor((x - self.origin[0]) / self.resolution)
        up = math.floor((y - self.origin[1]) / self.resolution)
        return self.shape[0] - 1 - up, col

    def point(self, row: int, col: int) -> tuple[float, float]:
        """The map point at a cell's centre."""
        return (self.origin[0] + (col + 0.5) * self.resolution, self.origin[1] + (self.shape[0] - 1 - row + 0.5) * self.resolution)

    def inside(self, row: int, col: int) -> bool:
        return 0 <= row < self.shape[0] and 0 <= col < self.shape[1]

    def clearance(self, up_to_m: float) -> np.ndarray:
        """Metres from each cell to the nearest cell that is not floor (in the way, not seen, or off the map)."""
        blocked = np.pad(~self.floor, 1, constant_values=True)  # the map's edge is a wall
        return clearance(blocked, self.resolution, up_to_m)[1:-1, 1:-1]

    def room(self, x: float, y: float, up_to_m: float) -> float:
        """Metres from the point (x, y) to the nearest centre of a cell that is not floor (in the way, not seen, or
        off the map), as clearance() measures from a cell's centre. up_to_m or more: up_to_m."""
        res, (h, w) = self.resolution, self.shape
        row, col = self.cell(x, y)
        reach = int(math.ceil(up_to_m / res)) + 1
        rows, cols = np.arange(row - reach, row + reach + 1), np.arange(col - reach, col + reach + 1)
        inside_r, inside_c = (rows >= 0) & (rows < h), (cols >= 0) & (cols < w)
        blocked = np.ones((rows.size, cols.size), dtype=bool)  # off the map counts as a wall
        sub = ~self.floor[np.clip(rows, 0, h - 1)][:, np.clip(cols, 0, w - 1)]
        blocked[np.ix_(inside_r, inside_c)] = sub[np.ix_(inside_r, inside_c)]
        if not blocked.any():
            return up_to_m
        cx = self.origin[0] + (cols + 0.5) * res
        cy = self.origin[1] + (h - 1 - rows + 0.5) * res
        d = np.hypot(cx[None, :] - x, cy[:, None] - y)
        return min(float(d[blocked].min()), up_to_m)

    def body_hits(self, x: float, y: float, yaw: float, *, what: str = "occupied") -> bool:
        """Does the robot's rectangle at this pose cover a cell that is in the way (or, with what="blocked", not floor)?"""
        grid = self.occupied if what == "occupied" else ~self.floor
        c, s = math.cos(yaw), math.sin(yaw)
        step = self.resolution / 2
        nx, ny = int(ROBOT_LENGTH_M / step) + 1, int(ROBOT_WIDTH_M / step) + 1
        for i in range(nx + 1):
            for j in range(ny + 1):
                bx, by = -ROBOT_LENGTH_M / 2 + ROBOT_LENGTH_M * i / nx, -ROBOT_WIDTH_M / 2 + ROBOT_WIDTH_M * j / ny
                row, col = self.cell(x + c * bx - s * by, y + s * bx + c * by)
                if not self.inside(row, col) or grid[row, col]:
                    return True
        return False
