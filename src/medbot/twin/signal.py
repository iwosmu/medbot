"""The signal model: how strong the access point's wifi is where the robot stands.

docs/panel/CONTRACTS.md §4: rssi = -38 - 20 log10(max(d, 1)) - 5 walls, where
walls is how many runs of cells that are in the way the straight line from
the access point to the robot crosses. A model, not a measurement.
"""

from __future__ import annotations

import math

import numpy as np

from . import params
from .grid import Grid

IN_THE_WAY = 2  # medbot.app's value for a cell with something in it


def walls_between(grid: Grid, a: tuple[float, float], b: tuple[float, float]) -> int:
    """Runs of in-the-way cells on the straight line from a to b, looked at every quarter cell.

    Two walls with floor or unseen cells between them are two; a thick wall is one. Outside the map there is none.
    """
    (u0, v0), (u1, v1) = grid.to_cells(*a), grid.to_cells(*b)
    n = max(1, math.ceil(math.hypot(u1 - u0, v1 - v0) * 4))
    t = np.arange(n + 1) / n
    cols = np.floor(u0 + (u1 - u0) * t).astype(np.int64)
    rows = np.floor(v0 + (v1 - v0) * t).astype(np.int64)
    inside = (cols >= 0) & (cols < grid.width) & (rows >= 0) & (rows < grid.height)
    wall = np.zeros(n + 1, dtype=bool)
    wall[inside] = grid.cells[rows[inside], cols[inside]] == IN_THE_WAY
    return int(wall[0]) + int(np.count_nonzero(wall[1:] & ~wall[:-1]))


def strength(distance: float, walls: int) -> float:
    """dBm, not rounded."""
    return params.SIGNAL_AT_1M_DBM - 20.0 * math.log10(max(distance, 1.0)) - params.SIGNAL_PER_WALL_DB * walls


def bars(rssi: float) -> int:
    """0 to 4: one more above each of -85, -75, -65 and -55."""
    return sum(rssi > edge for edge in params.SIGNAL_BARS_ABOVE_DBM)


def measure(grid: Grid | None, access_point: tuple[float, float], robot: tuple[float, float]) -> tuple[float, int]:
    """(dBm not rounded, walls) from the access point to the robot. With no map there are no walls."""
    walls = walls_between(grid, access_point, robot) if grid is not None else 0
    return strength(math.hypot(robot[0] - access_point[0], robot[1] - access_point[1]), walls), walls


def report(dbm: float, walls: int) -> dict:
    """What the page shows. The bars are of the rounded number, the one the operator reads."""
    rssi = round(dbm)
    return {"rssi": rssi, "bars": bars(rssi), "walls": walls, "source": "sim"}
