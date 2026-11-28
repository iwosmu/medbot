"""Explore and find a human (issue #30): where to walk in a space nobody has mapped.

Three parts, none of them touches a network or a robot:

  * GrowingMap: a grid where each cell is not seen, floor, or wall. A scan
    of a range sensor from a known pose marks floor along each ray and a
    wall where a ray ends. It is saved as a floor map medbot reads.
  * Frontiers: floor cells next to cells not seen. The next place to go is
    the one that shows the most not-seen cells for each second of walking
    (Mission.nearest_first picks the nearest instead, as a baseline).
  * Mission: explore, come back, done. It comes back when a person was
    found, when nothing is left to explore, or when the time left is only
    what the way back needs. The way back is planned on the robot's own map.

What walks the robot is not here: the caller asks `Mission.step` for a point
and walks there (nav.explore_sim in tests; the team's walk on the robot).

Not verified on a robot. The position must be good, or the map bends.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import numpy as np
from PIL import Image

from . import draw
from .floor import FloorMap
from .planner import GridPlanner, Planner, Point
from .pose import Pose2D

UNKNOWN, FLOOR, WALL = 0, 1, 2
# map_server's greys: p = (255 - v) / 255 is "how occupied".
_GREY = {UNKNOWN: 205, FLOOR: 254, WALL: 0}


@dataclass(frozen=True)
class Scan:
    """One sweep of a range sensor. A ray that hit nothing has `max_range`."""

    angles: np.ndarray  # radians, in the robot's frame, turning left
    ranges: np.ndarray  # metres
    max_range: float


class GrowingMap:
    def __init__(self, width_m: float, height_m: float, resolution: float = 0.1, origin: Point = (0.0, 0.0)):
        self.resolution = resolution
        self.origin = origin
        self.cells = np.zeros((round(height_m / resolution), round(width_m / resolution)), dtype=np.uint8)
        self.searched = np.zeros(self.cells.shape, dtype=bool)  # True where the person sensor looked with line of sight

    # --- the frame: metres, x right, y up; row 0 is the top, as in FloorMap ----------------

    def _rows_cols(self, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        cols = np.floor((xs - self.origin[0]) / self.resolution).astype(int)
        rows = self.cells.shape[0] - 1 - np.floor((ys - self.origin[1]) / self.resolution).astype(int)
        return rows, cols

    def cell(self, x: float, y: float) -> tuple[int, int]:
        rows, cols = self._rows_cols(np.array([x]), np.array([y]))
        return int(rows[0]), int(cols[0])

    def point(self, row: int, col: int) -> Point:
        return (self.origin[0] + (col + 0.5) * self.resolution, self.origin[1] + (self.cells.shape[0] - 1 - row + 0.5) * self.resolution)

    def _inside(self, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
        return (rows >= 0) & (rows < self.cells.shape[0]) & (cols >= 0) & (cols < self.cells.shape[1])

    def at(self, x: float, y: float) -> int:
        row, col = self.cell(x, y)
        inside = 0 <= row < self.cells.shape[0] and 0 <= col < self.cells.shape[1]
        return int(self.cells[row, col]) if inside else UNKNOWN

    def floor_map(self) -> FloorMap:
        return FloorMap(self.cells == FLOOR, self.cells == WALL, self.resolution, self.origin, "explored")

    @property
    def seen_m2(self) -> float:
        return float((self.cells == FLOOR).sum()) * self.resolution**2

    @property
    def searched_m2(self) -> float:
        """Floor area looked over within the person sensor's reach, in square metres."""
        return float(((self.cells == FLOOR) & self.searched).sum()) * self.resolution**2

    @property
    def seen_fraction(self) -> float:
        """Part of the map grid seen so far (floor or wall): 0 at the start, up to 1."""
        return float((self.cells != UNKNOWN).mean()) if self.cells.size else 0.0

    # --- sensing ---------------------------------------------------------------------------

    def integrate(self, pose: Pose2D, scan: Scan, *, look_range: float | None = None) -> None:
        """Mark what one scan from `pose` saw. A wall, once seen, stays a wall.

        `look_range`: how far the camera tells a person from the room. Floor past that
        distance is still mapped for walking, but stays unsearched so the robot keeps going
        until the camera has looked at it too. None means the whole scan counts as searched.
        """
        angles = pose.yaw + scan.angles
        reach = np.minimum(scan.ranges, scan.max_range)
        along = np.arange(0.0, scan.max_range, self.resolution / 2)
        free = along[None, :] < reach[:, None] - 1e-9
        xs = pose.x + along[None, :] * np.cos(angles)[:, None]
        ys = pose.y + along[None, :] * np.sin(angles)[:, None]
        rows, cols = self._rows_cols(xs[free], ys[free])
        ok = self._inside(rows, cols)
        rows, cols = rows[ok], cols[ok]
        not_seen = self.cells[rows, cols] == UNKNOWN
        self.cells[rows[not_seen], cols[not_seen]] = FLOOR
        look = reach if look_range is None else np.minimum(reach, look_range)
        checked = along[None, :] < look[:, None] - 1e-9
        c_rows, c_cols = self._rows_cols(xs[checked], ys[checked])
        c_ok = self._inside(c_rows, c_cols)
        self.searched[c_rows[c_ok], c_cols[c_ok]] = True
        hit = scan.ranges < scan.max_range - 1e-9
        rows, cols = self._rows_cols(pose.x + scan.ranges[hit] * np.cos(angles[hit]), pose.y + scan.ranges[hit] * np.sin(angles[hit]))
        ok = self._inside(rows, cols)
        self.cells[rows[ok], cols[ok]] = WALL

    # --- frontiers -------------------------------------------------------------------------

    def _to_see(self) -> np.ndarray:
        """Cells not mapped yet, or mapped as floor but not looked over for a person yet."""
        return (self.cells == UNKNOWN) | ((self.cells == FLOOR) & ~self.searched)

    def frontier_cells(self) -> np.ndarray:
        """True for searched floor cells next to not-seen or not-yet-searched cells."""
        to_see = np.pad(self._to_see(), 1)  # beyond the grid's edge there is nothing to see
        beside = to_see[:-2, 1:-1] | to_see[2:, 1:-1] | to_see[1:-1, :-2] | to_see[1:-1, 2:]
        return (self.cells == FLOOR) & self.searched & beside

    def frontiers(self, min_cells: int = 3) -> list[list[Point]]:
        """Frontier cells in connected groups, as map points. Groups of fewer than `min_cells` are specks, left out."""
        todo = {(int(r), int(c)) for r, c in zip(*np.nonzero(self.frontier_cells()))}
        groups = []
        while todo:
            stack, group = [todo.pop()], []
            while stack:
                r, c = stack.pop()
                group.append((r, c))
                for dr in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        n = (r + dr, c + dc)
                        if n in todo:
                            todo.remove(n)
                            stack.append(n)
            if len(group) >= min_cells:
                groups.append([self.point(r, c) for r, c in sorted(group)])
        return groups

    def visible_unknown_m2(self, x: float, y: float, max_range: float, rays: int = 120) -> float:
        """Not-seen (or not yet searched) area a sensor at this point would look into: rays stop at walls."""
        angles = np.linspace(-math.pi, math.pi, rays, endpoint=False)
        along = np.arange(0.0, max_range, self.resolution / 2)
        xs, ys = x + along[None, :] * np.cos(angles)[:, None], y + along[None, :] * np.sin(angles)[:, None]
        rows, cols = self._rows_cols(xs, ys)
        inside = self._inside(rows, cols)
        state = np.full(rows.shape, WALL, dtype=np.uint8)  # off the grid ends a ray like a wall
        state[inside] = self.cells[rows[inside], cols[inside]]
        to_see_grid = self._to_see()
        to_see = np.zeros(rows.shape, dtype=bool)
        to_see[inside] = to_see_grid[rows[inside], cols[inside]]
        open_ = np.cumsum(state == WALL, axis=1) == 0
        seen = open_ & to_see
        if not seen.any():
            return 0.0
        return float(np.unique(rows[seen] * self.cells.shape[1] + cols[seen]).size) * self.resolution**2

    # --- saving ----------------------------------------------------------------------------

    def save(self, folder: Path, name: str = "explored") -> Path:
        """Write `name`.png and `name`.yaml in map_server's format. Returns the YAML file."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        grey = np.vectorize(_GREY.get, otypes=[np.uint8])(self.cells)
        Image.fromarray(grey, mode="L").save(folder / f"{name}.png")
        yaml_file = folder / f"{name}.yaml"
        yaml_file.write_text(
            f"image: {name}.png\nresolution: {self.resolution}\norigin: [{self.origin[0]}, {self.origin[1]}, 0.0]\n"
            "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n",
            encoding="utf-8",
        )
        return yaml_file


def distances(allowed: np.ndarray, start: tuple[int, int], resolution: float) -> np.ndarray:
    """Walking distance in metres from `start` to every allowed cell, 8 neighbours. inf where there is no way."""
    out = np.full(allowed.shape, np.inf)
    if not (0 <= start[0] < allowed.shape[0] and 0 <= start[1] < allowed.shape[1]) or not allowed[start]:
        return out
    out[start] = 0.0
    heap = [(0.0, start)]
    steps = [(dr, dc, math.hypot(dr, dc) * resolution) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if dr or dc]
    while heap:
        d, (r, c) = heapq.heappop(heap)
        if d > out[r, c]:
            continue
        for dr, dc, cost in steps:
            nr, nc = r + dr, c + dc
            if not (0 <= nr < allowed.shape[0] and 0 <= nc < allowed.shape[1]) or not allowed[nr, nc]:
                continue
            if dr and dc and not (allowed[r, nc] and allowed[nr, c]):
                continue  # match GridPlanner._search: no cutting a corner
            if d + cost < out[nr, nc]:
                out[nr, nc] = d + cost
                heapq.heappush(heap, (d + cost, (nr, nc)))
    return out


class Phase(str, Enum):
    EXPLORE = "explore"
    RETURN = "return"
    DONE = "done"


@dataclass
class Person:
    x: float
    y: float
    confidence: float
    t_s: float


class Mission:
    """One "explore and find a human". Ask `step` where to walk; it answers None when the mission is over."""

    def __init__(
        self,
        grid: GrowingMap,
        home: Point,
        *,
        planner: Planner | None = None,
        budget_s: float = 300.0,
        speed: float = 0.3,  # m/s, to turn metres into seconds
        sensor_range: float = 4.0,
        detect_range: float | None = 3.0,  # how far the camera tells a person from the room; None = same as sensor_range
        return_when_found: bool = True,
        nearest_first: bool = False,  # the baseline: always the nearest frontier
        reach_m: float = 1.0,  # how far from a frontier cell the robot may stand to look at it
        min_gain_m2: float = 0.2,  # less new area than this is not worth a walk
        stop_s: float = 3.0,  # time each stop costs, on top of the walking
        home_margin: float = 1.3,  # the way back is taken as this much longer than planned
        home_spare_s: float = 5.0,
    ):
        self.grid, self.home = grid, home
        self.planner: Planner = planner or GridPlanner()
        self.budget_s, self.speed, self.sensor_range = budget_s, speed, sensor_range
        self.detect_range = detect_range
        self.return_when_found, self.nearest_first = return_when_found, nearest_first
        self.reach_m, self.min_gain_m2, self.stop_s = reach_m, min_gain_m2, stop_s
        self.home_margin, self.home_spare_s = home_margin, home_spare_s
        self.phase, self.reason = Phase.EXPLORE, ""
        self.found: list[Person] = []
        self.track: list[Point] = []
        self.walked_m = 0.0
        self.not_reached: list[Point] = []  # frontiers the robot could not get to, as of the last choice
        self._given_up: list[Point] = []  # frontiers it stood next to and could not see past
        self._t0: float | None = None
        self._now = 0.0

    @property
    def _look_range(self) -> float:
        return self.sensor_range if self.detect_range is None else min(self.sensor_range, self.detect_range)

    # --- what the robot tells the mission --------------------------------------------------

    def sense(self, pose: Pose2D, scan: Scan, t: float) -> None:
        if self._t0 is None:
            self._t0 = t
        self._now = t
        self.grid.integrate(pose, scan, look_range=self.detect_range)
        if self.track:
            self.walked_m += math.dist(self.track[-1], (pose.x, pose.y))
        self.track.append((pose.x, pose.y))

    def person_seen(self, x: float, y: float, confidence: float, t: float) -> None:
        """A person at this map point. The same person seen again is not counted twice."""
        for p in self.found:
            if math.dist((p.x, p.y), (x, y)) < 0.5:
                if confidence > p.confidence:
                    p.x, p.y, p.confidence = x, y, confidence
                return
        self.found.append(Person(x, y, confidence, t - (self._t0 if self._t0 is not None else t)))

    def cannot_reach(self, goal: Point) -> None:
        """The walker found no way to a point `step` gave it."""
        if self.phase == Phase.RETURN:
            self._finish("no way back to the start on the map so far")
        else:
            self._given_up.append(goal)

    # --- where to go -----------------------------------------------------------------------

    @property
    def time_s(self) -> float:
        return self._now - (self._t0 if self._t0 is not None else self._now)

    def step(self, pose: Pose2D, t: float) -> Point | None:
        self._now = t
        if self._t0 is None:
            self._t0 = t
        if self.phase == Phase.EXPLORE:
            if self.found and self.return_when_found:
                self._go_home("a person was found")
            elif self.budget_s - self.time_s <= self._seconds_home(pose) * self.home_margin + self.home_spare_s:
                self._go_home("the time limit: only the way back is left")
            else:
                goal = self._choose(pose)
                if goal is not None:
                    return goal
                self._go_home("nothing left to explore")
        if self.phase == Phase.RETURN:
            target = self._home_target()
            if math.dist((pose.x, pose.y), self.home) < 0.3 or math.dist((pose.x, pose.y), target) < 0.25:
                self._finish(self.reason)
                return None
            return target
        return None

    def _home_target(self) -> Point:
        """`self.home` when the planner allows it, else the nearest allowed cell within 0.5 m."""
        allowed, _ = self.planner.allowed(self.grid.floor_map())
        cell = self.grid.cell(*self.home)
        if 0 <= cell[0] < allowed.shape[0] and 0 <= cell[1] < allowed.shape[1] and allowed[cell]:
            return self.home
        reach = max(3, int(math.ceil(0.5 / self.grid.resolution)))
        near = self._onto_allowed(allowed, cell, reach=reach)
        return self.grid.point(*near) if near is not None else self.home

    def _go_home(self, why: str) -> None:
        self.phase, self.reason = Phase.RETURN, why

    def _finish(self, why: str) -> None:
        self.phase, self.reason = Phase.DONE, why

    def _seconds_home(self, pose: Pose2D) -> float:
        plan = self.planner.plan(self.grid.floor_map(), (pose.x, pose.y), self._home_target())
        metres = plan.length_m if plan.ok else math.dist((pose.x, pose.y), self.home) * 1.5
        return metres / self.speed

    def _choose(self, pose: Pose2D) -> Point | None:
        """The frontier to look at next, as the point to stand on. None when none is worth a walk."""
        grid = self.grid
        allowed, _ = self.planner.allowed(grid.floor_map())
        snap_m = self.planner.start_snap_m if isinstance(self.planner, GridPlanner) else 0.5
        snap = max(1, int(snap_m / grid.resolution))
        start = self._onto_allowed(allowed, grid.cell(pose.x, pose.y), reach=snap)
        dist = distances(allowed, start, grid.resolution) if start else np.full(allowed.shape, np.inf)
        reach = int(math.ceil(self.reach_m / grid.resolution))
        look_range = self._look_range
        best, best_score, not_reached = None, -math.inf, []
        for group in grid.frontiers():
            for fx, fy in group[:: max(1, int(0.5 / grid.resolution))]:  # one in every half metre of frontier
                if any(math.dist((fx, fy), g) < 0.5 for g in self._given_up):
                    continue
                stand = self._stand_near(dist, grid.cell(fx, fy), reach)
                if stand is None:
                    not_reached.append((fx, fy))
                    continue
                x, y = grid.point(*stand)
                if any(math.dist((x, y), g) < 0.5 for g in self._given_up):
                    continue  # cannot_reach records the stand point; skip frontiers that map back to it
                if math.dist((x, y), (pose.x, pose.y)) < 0.25:
                    self._given_up.append((fx, fy))  # it stands there and still cannot see past this edge
                    continue
                gain = grid.visible_unknown_m2(x, y, look_range)
                if gain < self.min_gain_m2:
                    continue
                metres = float(dist[stand])
                score = -metres if self.nearest_first else gain / (metres / self.speed + self.stop_s)
                if score > best_score:
                    best, best_score = (x, y), score
        self.not_reached = not_reached
        return best

    @staticmethod
    def _onto_allowed(allowed: np.ndarray, cell: tuple[int, int], reach: int = 5) -> tuple[int, int] | None:
        """The cell itself, or the nearest allowed one a few cells away: the robot may stand a little too near a wall."""
        best, best_d = None, math.inf
        for r in range(cell[0] - reach, cell[0] + reach + 1):
            for c in range(cell[1] - reach, cell[1] + reach + 1):
                if 0 <= r < allowed.shape[0] and 0 <= c < allowed.shape[1] and allowed[r, c]:
                    d = math.hypot(r - cell[0], c - cell[1])
                    if d < best_d:
                        best, best_d = (r, c), d
        return best

    @staticmethod
    def _stand_near(dist: np.ndarray, cell: tuple[int, int], reach: int) -> tuple[int, int] | None:
        """The cell the robot can walk to that is nearest to a frontier cell, within `reach` cells of it."""
        r0, r1 = max(0, cell[0] - reach), min(dist.shape[0], cell[0] + reach + 1)
        c0, c1 = max(0, cell[1] - reach), min(dist.shape[1], cell[1] + reach + 1)
        window = dist[r0:r1, c0:c1]
        rows, cols = np.nonzero(np.isfinite(window))
        if not len(rows):
            return None
        away = np.hypot(rows + r0 - cell[0], cols + c0 - cell[1])
        if away.min() > reach:
            return None
        i = int(np.argmin(away))
        return int(rows[i] + r0), int(cols[i] + c0)

    # --- what it hands over ----------------------------------------------------------------

    def report(self) -> dict:
        """Everything the operator gets when the link is back. Plain values: it can be sent as JSON."""
        thin, last = [], None
        for p in self.not_reached + self._given_up:
            if last is None or all(math.dist(p, q) >= 1.0 for q in thin):
                thin.append(p)
                last = p
        return {
            "phase": self.phase.value,
            "reason": self.reason,
            "found": bool(self.found),
            "people": [{"x": round(p.x, 2), "y": round(p.y, 2), "confidence": round(p.confidence, 2), "t_s": round(p.t_s, 1)} for p in self.found],
            "time_s": round(self.time_s, 1),
            "walked_m": round(self.walked_m, 2),
            "seen_m2": round(self.grid.seen_m2, 2),
            "searched_m2": round(self.grid.searched_m2, 2),
            "seen_fraction": round(self.grid.seen_fraction, 3),
            "home": [self.home[0], self.home[1]],
            "not_reached": [[round(x, 2), round(y, 2)] for x, y in thin],
            "track": [[round(x, 2), round(y, 2)] for x, y in self.track],
            "map": {
                "resolution": self.grid.resolution,
                "origin": [self.grid.origin[0], self.grid.origin[1]],
                "width": int(self.grid.cells.shape[1]),
                "height": int(self.grid.cells.shape[0]),
            },
        }


def draw_mission(
    mission: Mission,
    *,
    planner: GridPlanner | None = None,
    scale: int = 4,
    note: str = "",
) -> Image.Image:
    """A picture of the grown map, the route and any person found, drawn with nav.draw."""
    floor = mission.grid.floor_map()
    use_planner = planner if planner is not None else (mission.planner if isinstance(mission.planner, GridPlanner) else None)
    allowed = use_planner.allowed(floor)[0] if use_planner is not None else None
    report = mission.report()
    marks: list[tuple[str, tuple[int, int, int], tuple[float, float]]] = [("start", draw.BELIEVED, mission.home)]
    for p in mission.found:
        marks.append((f"person ({p.t_s:.0f} s)", draw.TRUE, (p.x, p.y)))
    for pt in report["not_reached"]:
        marks.append(("not reached", (200, 120, 0), (pt[0], pt[1])))
    found_text = f"{len(mission.found)} person found" if mission.found else "nobody found"
    title = [
        f"explore: {mission.phase.value} ({mission.reason})" if mission.reason else f"explore: {mission.phase.value}",
        f"walked {mission.walked_m:.1f} m in {mission.time_s:.0f} s, seen {mission.grid.seen_m2:.1f} m2 ({mission.grid.seen_fraction:.0%} of grid), {found_text}",
    ]
    if note:
        title.append(note)
    return draw.render(
        floor,
        allowed=allowed,
        lines=[("route", draw.PLAN, list(mission.track))],
        marks=marks,
        title=title,
        scale=scale,
    )
