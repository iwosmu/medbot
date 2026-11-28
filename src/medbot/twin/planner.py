"""From where the robot is to a goal: A* over the allowed cells, then straight shortcuts.

The path is a list of points joined by straight lines. Every line is
checked cell by cell on the same mask the search used: each cell the line
touches, corners too, must be allowed (`sight`). A point inside an allowed
cell is a safe place for the robot's centre (see grid.py), so a robot that
stays on the lines never touches anything.

No clock, no sockets.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from heapq import heappop, heappush

import numpy as np

from .grid import Grid, Mask

Point = tuple[float, float]
Cell = tuple[int, int]

# A line is checked a little wider than it is, in cells: a line through the
# corner of four cells touches all four, whatever the last bit of the sum says.
WIDER = 1e-6
SQRT2 = math.sqrt(2.0)
# The search likes, of two ways equally long, the one nearer the goal: without
# this an open room has thousands of them. A path is at most this much longer.
NUDGE = 1.001


@dataclass
class Route:
    points: list[Point]  # from the robot's place to the goal, at least two
    clearance: float  # the radius of the mask it was planned and checked on
    length: float  # metres


def cells_on(u0: float, v0: float, u1: float, v1: float) -> tuple[np.ndarray, np.ndarray]:
    """The columns and rows of every cell a line touches, the line taken WIDER wider. In cell units."""
    if abs(v1 - v0) > abs(u1 - u0):  # steep: walk along the rows instead
        rows, cols = cells_on(v0, u0, v1, u1)
        return cols, rows
    if u1 < u0:
        u0, v0, u1, v1 = u1, v1, u0, v0
    cols = np.arange(math.floor(u0 - WIDER), math.floor(u1 + WIDER) + 1)
    # The piece of the line inside each column, and the rows from its one end to the other.
    a = np.clip(cols - WIDER, u0, u1)
    b = np.clip(cols + 1 + WIDER, u0, u1)
    slope = (v1 - v0) / (u1 - u0) if u1 > u0 else 0.0  # not steep, so from -1 to 1; a point has none
    va, vb = v0 + (a - u0) * slope, v0 + (b - u0) * slope
    low = np.floor(np.minimum(va, vb) - WIDER).astype(np.int64)
    high = np.floor(np.maximum(va, vb) + WIDER).astype(np.int64)
    # One column holds one to three of the line's rows.
    more = np.arange(int((high - low).max()) + 1)
    rows = low[:, None] + more[None, :]
    keep = rows <= high[:, None]
    return np.broadcast_to(cols[:, None], rows.shape)[keep], rows[keep]


def sight(grid: Grid, mask: Mask, a: Point, b: Point) -> bool:
    """May the robot walk the straight line from a to b? Every cell the line touches must be allowed."""
    cols, rows = cells_on(*grid.to_cells(*a), *grid.to_cells(*b))
    if cols.min() < -1 or rows.min() < -1 or cols.max() > grid.width or rows.max() > grid.height:
        return False  # past the ring around the map
    return bool(mask.ok[rows + 1, cols + 1].all())


def search(mask: Mask, start: Cell, goal: Cell) -> list[Cell] | None:
    """A* over the allowed cells, eight neighbours. The cells from start to goal, or None.

    A diagonal step needs both cells beside it allowed too: the line between
    two diagonal cells runs through the corner all four share. That also
    rules out a diagonal step between two blocked cells.
    """
    ok, pitch = mask.flat, mask.pitch
    first = (start[1] + 1) * pitch + start[0] + 1
    last = (goal[1] + 1) * pitch + goal[0] + 1
    if not (mask.at(*start) and mask.at(*goal)):
        return None
    goal_r, goal_c = divmod(last, pitch)
    slant = SQRT2 - 2.0

    def ahead(i: int) -> float:
        """Not more than the way left from cell i: straight and diagonal steps with nothing in the way."""
        r, c = divmod(i, pitch)
        dc, dr = abs(c - goal_c), abs(r - goal_r)
        return (dc + dr + slant * (dc if dc < dr else dr)) * NUDGE

    cost = {first: 0.0}
    came = {first: first}
    todo = [(ahead(first), 0.0, first)]
    while todo:
        _, so_far, i = heappop(todo)
        if i == last:
            break
        if so_far > cost[i]:
            continue  # a better way to i was found after this one was queued
        left, right, up, down = ok[i - 1], ok[i + 1], ok[i - pitch], ok[i + pitch]
        steps = []
        if left:
            steps.append((i - 1, 1.0))
            if up and ok[i - pitch - 1]:
                steps.append((i - pitch - 1, SQRT2))
            if down and ok[i + pitch - 1]:
                steps.append((i + pitch - 1, SQRT2))
        if right:
            steps.append((i + 1, 1.0))
            if up and ok[i - pitch + 1]:
                steps.append((i - pitch + 1, SQRT2))
            if down and ok[i + pitch + 1]:
                steps.append((i + pitch + 1, SQRT2))
        if up:
            steps.append((i - pitch, 1.0))
        if down:
            steps.append((i + pitch, 1.0))
        for j, step in steps:
            new = so_far + step
            if new < cost.get(j, math.inf):
                cost[j] = new
                came[j] = i
                heappush(todo, (new + ahead(j), new, j))
    else:
        return None
    cells = [last]
    while cells[-1] != first:
        cells.append(came[cells[-1]])
    return [(i % pitch - 1, i // pitch - 1) for i in reversed(cells)]


def shorten(grid: Grid, mask: Mask, points: list[Point]) -> list[Point]:
    """Replace runs of points by one straight line wherever `sight` allows it.

    From each point kept, the next one is the farthest point found that is
    in sight: the end if it is, else by halving. The points given must
    already be joined by lines the robot may walk.
    """
    for _ in range(4):  # a second look often finds more; it settles fast
        out = [points[0]]
        i = 0
        while i < len(points) - 1:
            seen, hidden = i + 1, len(points)  # the next point is always in reach
            if sight(grid, mask, points[i], points[-1]):
                seen = len(points) - 1
            else:
                hidden = len(points) - 1
            while hidden - seen > 1:
                middle = (seen + hidden) // 2
                if sight(grid, mask, points[i], points[middle]):
                    seen = middle
                else:
                    hidden = middle
            out.append(points[seen])
            i = seen
        if len(out) == len(points):
            break
        points = out
    return out


def length_of(points: list[Point]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def plan(grid: Grid, start: Point, start_cell: Cell, goal: Point, radii: tuple[float, ...]) -> Route | None:
    """A path from start to goal, on the first of the radii that has one. None when no radius has.

    `start` is in `start_cell` and `goal` in the cell grid.cell gives it. The
    radii go from the widest, the comfort clearance, down to the robot's own.
    """
    goal_cell = grid.cell(*goal)
    for radius in radii:
        mask = grid.mask(radius)
        area = mask.area_at(*start_cell)
        if not area or area != mask.area_at(*goal_cell):
            continue
        cells = search(mask, start_cell, goal_cell)
        if cells is None:  # not reached: the areas say it cannot happen
            continue
        # From the start to the next cell's centre, and from the last centre but one to the goal, the
        # line stays in two neighbours, or in the four cells of a diagonal step, all of them allowed.
        points = [start] + [grid.centre(c, r) for c, r in cells[1:-1]] + [goal]
        points = shorten(grid, mask, points)
        return Route(points, radius, length_of(points))
    return None
