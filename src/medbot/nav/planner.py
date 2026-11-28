"""Planning: floor map + start + goal -> a path in map metres, or a clear "no".

The interface is `Planner.plan`. Anything with that method can stand in for
GridPlanner later (Nav2's planner server, for one).

GridPlanner is A* over the map's cells, 8 neighbours. The robot's centre may
be only in cells at least `radius_m + margin_m` from anything that is not
free floor: cells in the way, cells the scan did not see, the map's edge.
Cells closer than `comfort_m` more cost extra, so paths keep to the middle
of corridors and doorways when there is room.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from .floor import ROBOT_RADIUS_M, FloorMap

Point = tuple[float, float]


@dataclass(frozen=True)
class Plan:
    """ok: `path` runs from start to goal. Not ok: `reason` says why, in one of the words below."""

    ok: bool
    path: list[Point] = field(default_factory=list)
    reason: str = ""  # "start blocked" | "goal blocked" | "no path" | "start off the map" | "goal off the map"
    detail: str = ""

    @property
    def length_m(self) -> float:
        return sum(math.dist(a, b) for a, b in zip(self.path, self.path[1:]))


class Planner(Protocol):
    def plan(self, floor: FloorMap, start: Point, goal: Point) -> Plan: ...


@dataclass
class GridPlanner:
    radius_m: float = ROBOT_RADIUS_M  # the robot's size
    margin_m: float = 0.10  # more room on top of it
    comfort_m: float = 0.40  # cells this much closer than needed cost extra
    comfort_cost: float = 4.0
    start_snap_m: float = 0.30  # a start this close to allowed floor is moved onto it
    spacing_m: float = 0.10  # distance between path points

    @property
    def inflate_m(self) -> float:
        return self.radius_m + self.margin_m

    def allowed(self, floor: FloorMap) -> tuple[np.ndarray, np.ndarray]:
        """(cells the robot's centre may be in, each cell's clearance in metres)."""
        clear = floor.clearance(self.inflate_m + self.comfort_m + floor.resolution)
        return clear > self.inflate_m, clear

    def plan(self, floor: FloorMap, start: Point, goal: Point, allowed: tuple[np.ndarray, np.ndarray] | None = None) -> Plan:
        """`allowed`: what self.allowed(floor) returns, when the caller keeps it for many plans on one map (medbot.places)."""
        ok, clear = allowed if allowed is not None else self.allowed(floor)
        s, g = floor.cell(*start), floor.cell(*goal)
        if not floor.inside(*s):
            return Plan(False, reason="start off the map")
        if not floor.inside(*g):
            return Plan(False, reason="goal off the map")
        if not ok[g]:
            what = "not seen by the scan" if floor.unknown[g] else "in the way" if floor.occupied[g] else f"closer than {self.inflate_m:.2f} m to something"
            return Plan(False, reason="goal blocked", detail=f"the goal is {what}")
        if not ok[s]:
            near = self._nearest(ok, s, int(self.start_snap_m / floor.resolution))
            if near is None:
                return Plan(False, reason="start blocked", detail=f"no allowed floor within {self.start_snap_m:.2f} m of the start")
            s = near
        cells = self._search(ok, clear, s, g, floor.resolution)
        if cells is None:
            return Plan(False, reason="no path", detail=f"start and goal are not joined by floor wide enough for {2 * self.inflate_m:.2f} m")
        points = [floor.point(*c) for c in self._shortcut(cells, clear)]
        points = [start, *points[1:-1], goal] if len(points) > 1 else [start, goal]
        return Plan(True, self._resample(points))

    @staticmethod
    def _nearest(ok: np.ndarray, cell: tuple[int, int], reach: int) -> tuple[int, int] | None:
        r0, c0 = cell
        best, best_d = None, None
        for r in range(max(0, r0 - reach), min(ok.shape[0], r0 + reach + 1)):
            for c in range(max(0, c0 - reach), min(ok.shape[1], c0 + reach + 1)):
                d = (r - r0) ** 2 + (c - c0) ** 2
                if ok[r, c] and d <= reach * reach and (best_d is None or d < best_d):
                    best, best_d = (r, c), d
        return best

    def _search(self, ok, clear, start, goal, resolution):
        h, w = ok.shape
        # 1 where there is room to spare, up to 1 + comfort_cost right at the limit
        tight = np.clip((self.inflate_m + self.comfort_m - clear) / self.comfort_m, 0.0, 1.0)
        weight = (1.0 + self.comfort_cost * tight * tight).tolist()
        free = ok.tolist()
        moves = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0), (-1, -1, 1.4142), (-1, 1, 1.4142), (1, -1, 1.4142), (1, 1, 1.4142)]
        gr, gc = goal
        best = {start: 0.0}
        came: dict = {}
        heap = [(0.0, 0.0, start)]
        while heap:
            _, cost, cur = heapq.heappop(heap)
            if cur == goal:
                out = [cur]
                while cur in came:
                    cur = came[cur]
                    out.append(cur)
                return out[::-1]
            if cost > best.get(cur, math.inf):
                continue
            r, c = cur
            for dr, dc, step in moves:
                nr, nc = r + dr, c + dc
                if not (0 <= nr < h and 0 <= nc < w) or not free[nr][nc]:
                    continue
                if dr and dc and not (free[r][nc] and free[nr][c]):
                    continue  # no cutting a corner
                ncost = cost + step * weight[nr][nc]
                if ncost < best.get((nr, nc), math.inf):
                    best[(nr, nc)] = ncost
                    came[(nr, nc)] = cur
                    dy, dx = abs(nr - gr), abs(nc - gc)
                    heapq.heappush(heap, (ncost + max(dy, dx) + 0.4142 * min(dy, dx), ncost, (nr, nc)))
        return None

    def _shortcut(self, cells, clear):
        """Drop the grid's stairs: join two cells by a straight line where the line has as much room as the cells between them."""
        out = [cells[0]]
        i = 0
        while i < len(cells) - 1:
            j = min(len(cells) - 1, i + 60)
            while j > i + 1:
                need = min(float(clear[c]) for c in cells[i : j + 1])
                if self._line_clear(clear, cells[i], cells[j], min(need, self.inflate_m + self.comfort_m)):
                    break
                j -= 1
            out.append(cells[j])
            i = j
        return out

    @staticmethod
    def _line_clear(clear, a, b, need: float) -> bool:
        n = int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) * 2) + 1
        for k in range(n + 1):
            r, c = round(a[0] + (b[0] - a[0]) * k / n), round(a[1] + (b[1] - a[1]) * k / n)
            if clear[r, c] < need - 1e-6:
                return False
        return True

    def _resample(self, points: list[Point]) -> list[Point]:
        out = [points[0]]
        for a, b in zip(points, points[1:]):
            n = max(1, int(math.ceil(math.dist(a, b) / self.spacing_m)))
            out.extend((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1))
        return out
