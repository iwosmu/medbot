"""Where "Explore the building" walks next: frontier exploration (issue #30) for the twin's search.

The simulated search (search.py) has two starts, and this is the second one. "Search this room" walks
the viewpoints of a sweep of the map it knows (search/sweep.py). "Explore the building" tracks what its
camera has checked on the robot's connected planning floor. Its default searches to coverage; a time-limited
mission starts with LiDAR frontiers and fills remaining gaps if it exhausts them before its deadline.

Seeing people is not done here. The search looks with its camera model for both starts (search.py:
field of view, line of sight, sightings with noise, locate.py), and a find goes the same way from
either. This file only says where to look from, and marks on its growing map the floor the simulated
camera has looked over: the rays inside the camera's field of view, as far as the search counts on
seeing a person (sweep.SEE_M). The LiDAR maps all round, so the robot knows where it can walk; only the
camera's look makes floor "searched", so a frontier is also floor mapped but not looked at yet. At each
frontier the search turns once on the spot (as at a viewpoint), which is what Mission's gain counts on.

Cell values of GET /api/twin/search/grid (one byte for each cell of the growing map, top row first):
  0  not seen yet          1  seen by the LiDAR, not looked at by the camera yet
  2  looked at by the camera    3  a wall it found    4  a frontier

Pure and clockless, as the twin: the search passes the twin's time in. A simulation; nothing here
knows where the real robot is.
"""

from __future__ import annotations

import math

import numpy as np

from ..nav.explore import FLOOR as SEEN_FLOOR
from ..nav.explore import WALL, GrowingMap, Mission, Phase, Scan
from ..nav.explore_sim import World
from ..nav.planner import GridPlanner
from ..nav.pose import Pose2D
from . import params
from .grid import FLOOR

LIDAR_M = 4.0  # the simulated LiDAR's reach, as the exploration had it
LIDAR_EVERY_M = 0.30  # a LiDAR scan each time the robot moved this far
LOOK_MOVED_M, LOOK_TURNED_RAD = 0.15, math.radians(5)  # the camera's look is marked again after this much
REPLAN_EVERY_M = 1.50  # while walking, the next frontier is chosen again after this far: the map grew
STRATEGIES = ("gain", "nearest")
BUDGET_S = (10.0, 3600.0)

CELL_UNKNOWN, CELL_SEEN, CELL_SEARCHED, CELL_WALL, CELL_FRONTIER = 0, 1, 2, 3, 4


def check(strategy, budget_s) -> tuple[str, float | None]:
    """The start's choices. Raises ValueError: the caller answers 422, or "invalid" on the socket."""
    if strategy not in STRATEGIES:
        raise ValueError("'strategy' must be 'gain' or 'nearest'")
    if budget_s == "coverage":
        return strategy, None
    if isinstance(budget_s, bool) or not isinstance(budget_s, (int, float)) or not BUDGET_S[0] <= budget_s <= BUDGET_S[1]:
        raise ValueError(f"'budget_s' must be 'coverage' or a number of seconds from {BUDGET_S[0]:.0f} to {BUDGET_S[1]:.0f}")
    return strategy, float(budget_s)


class ReachableFloor:
    """The connected, body-clear floor sampled at the simulated camera map's cell centres."""

    def __init__(self, twin, grid: GrowingMap):
        self.twin, self.grid = twin, grid
        height, width = grid.cells.shape
        ratio = grid.resolution / twin.grid.res
        # The two maps have the same lower-left origin. Rows run from the top in both grids.
        cols = np.floor((np.arange(width) + 0.5) * ratio).astype(int)
        rows = twin.grid.height - 1 - np.floor((height - np.arange(height) - 0.5) * ratio).astype(int)
        self.indices = np.ix_(rows.clip(0, twin.grid.height - 1) + 1, cols.clip(0, twin.grid.width - 1) + 1)
        inside = (rows[:, None] >= 0) & (rows[:, None] < twin.grid.height) & (cols >= 0) & (cols < twin.grid.width)
        component = twin.mask.area[self.indices]
        standable = inside & (component != 0)
        self.reachable = standable & (component == twin.area)
        self.total = int(self.reachable.sum())
        self.disconnected_m2 = round((int(standable.sum()) - self.total) * grid.resolution**2, 2)
        self.unavailable = np.zeros_like(self.reachable)
        self._mask = twin.mask

    def report(self) -> dict:
        searched = int(np.count_nonzero(self.reachable & self.grid.searched))
        cell_m2 = self.grid.resolution**2
        return {
            "reachable_m2": round(self.total * cell_m2, 2),
            "disconnected_m2": self.disconnected_m2,
            "searched_m2": round(searched * cell_m2, 2),
            "remaining_m2": round((self.total - searched) * cell_m2, 2),
            "fraction": searched / self.total if self.total else 0.0,
            "complete": bool(self.total and searched == self.total),
        }

    def next_viewpoint(self, pose: Pose2D, look_m: float, nearest: bool) -> tuple[float, float] | None:
        if self._mask is not self.twin.mask:
            # A temporary blocked-path tag can close a doorway. Keep the original denominator.
            self._mask = self.twin.mask
            self.unavailable = self._mask.area[self.indices] != self.twin.area
        pending = self.reachable & ~self.grid.searched & ~self.unavailable
        rows, cols = np.nonzero(pending)
        if not len(rows):
            return None
        row, col = self.grid.cell(pose.x, pose.y)
        distance = np.hypot(rows - row, cols - col)
        if nearest:
            index = int(distance.argmin())
        else:
            # Prefer a nearby patch with plenty of unseen floor. Select an actual standable cell
            # inside it: its geometric centre could be a wall, furniture or a different room.
            side = max(1, round(look_m / self.grid.resolution))
            buckets = (rows // side) * math.ceil(pending.shape[1] / side) + cols // side
            area = np.bincount(buckets)
            index = int(np.argmax(area[buckets] / (side + distance)))
        x, y = self.grid.point(int(rows[index]), int(cols[index]))
        return float(x), float(y)

    def skip(self, point: tuple[float, float]) -> None:
        row, col = self.grid.cell(*point)
        self.unavailable[row, col] = True


class BuildingMission(Mission):
    """Exploration of a planning map already available to the simulator; sensing still measures coverage."""

    def __init__(self, floor: ReachableFloor, *args, **kwargs):
        super().__init__(floor.grid, *args, **kwargs)
        self.floor = floor
        self.coverage_pass = math.isinf(self.budget_s)
        self.viewpoint: tuple[float, float] | None = None

    def _seconds_home(self, pose):
        return 0.0 if math.isinf(self.budget_s) else super()._seconds_home(pose)

    def _choose(self, pose):
        if self.viewpoint is not None and self.floor.report()["complete"]:
            return None
        if not self.coverage_pass:
            goal = super()._choose(pose)
            if goal is not None:
                return goal
            self.coverage_pass = True
        if self.viewpoint is None:
            self.viewpoint = self.floor.next_viewpoint(pose, self._look_range, self.nearest_first)
        return self.viewpoint

    def _go_home(self, why):
        if why == "nothing left to explore":
            why = "all reachable floor was checked by the camera" if self.floor.report()["complete"] else "no route to the remaining unchecked floor"
        super()._go_home(why)

    def cannot_reach(self, goal):
        if self.coverage_pass:
            self.floor.skip(goal)
            self.viewpoint = None
        super().cannot_reach(goal)


class Frontiers:
    """One exploration's growing map and its Mission, on the twin's true map (its closed space)."""

    def __init__(self, twin, *, strategy: str, budget_s: float | None, see_m: float, hfov_deg: float, look_s: float):
        g = twin.grid
        self.strategy, self.budget_s = strategy, budget_s
        self.see_m, self.half_fov = see_m, math.radians(hfov_deg) / 2
        self.world = World(g.cells != FLOOR, g.res, (g.origin_x, g.origin_y))
        self.floor = ReachableFloor(twin, self.world.empty_grid(resolution=max(g.res, 0.1)))
        self.mission = BuildingMission(
            self.floor,
            (twin.pose.x, twin.pose.y),
            planner=GridPlanner(radius_m=params.ROBOT_RADIUS_M, margin_m=0.05),
            budget_s=math.inf if budget_s is None else budget_s,
            speed=params.V_MAX_MPS,
            sensor_range=LIDAR_M,
            detect_range=see_m,
            return_when_found=True,
            nearest_first=strategy == "nearest",
            stop_s=look_s,  # each stop is a look round on the spot
        )
        self.rev = 0
        self._lidar_at: tuple[float, float] | None = None
        self._look_at: tuple[float, float, float] | None = None
        self._sample: tuple[int, list] = (-1, [])
        self._coverage: tuple[int, dict] = (-1, {})

    @property
    def reason(self) -> str:
        return self.mission.reason

    # --- what the robot senses ---

    def sense(self, x: float, y: float, yaw: float, t: float) -> None:
        """After each step of the search: a LiDAR scan when it moved far enough, the camera's look when it moved or turned."""
        pose = Pose2D(x, y, yaw)
        m = self.mission
        if self._lidar_at is None or math.dist((x, y), self._lidar_at) >= LIDAR_EVERY_M:
            self._lidar_at = (x, y)
            m.detect_range = 0.0  # the LiDAR maps the floor; only the camera's look (below) makes it searched
            try:
                m.sense(pose, self.world.scan(pose, max_range=LIDAR_M), t)
            finally:
                m.detect_range = self.see_m  # Mission's gain counts what the camera sees from a stop
            self.rev += 1
        at = self._look_at
        if at is None or math.dist((x, y), at[:2]) >= LOOK_MOVED_M or abs(math.remainder(yaw - at[2], math.tau)) >= LOOK_TURNED_RAD:  # nosemgrep: python.lang.compatibility.python37.python37-compatibility-math1 (medbot needs Python 3.12; math.remainder is there since 3.7)
            self._look_at = (x, y, yaw)
            scan = self.world.scan(pose, max_range=LIDAR_M)
            ahead = np.abs(scan.angles) <= self.half_fov
            m.grid.integrate(pose, Scan(scan.angles[ahead], scan.ranges[ahead], scan.max_range), look_range=self.see_m)
            self.rev += 1

    def found(self, x: float, y: float, t: float) -> None:
        """The search's find, for the exploration's own report (GET /api/twin/search)."""
        self.mission.person_seen(x, y, 1.0, t)

    # --- where to go ---

    def next_goal(self, x: float, y: float, yaw: float, t: float) -> tuple[float, float] | None:
        """The place to look from next, or None: nothing left worth a walk, or only the time for the way back."""
        goal = self.mission.step(Pose2D(x, y, yaw), t)
        if goal is None or self.mission.phase != Phase.EXPLORE:
            return None
        return float(goal[0]), float(goal[1])

    def try_remaining_floor(self) -> bool:
        if self.mission.coverage_pass:
            return False
        self.mission.coverage_pass = True
        return True

    def looked_round(self) -> None:
        # Hold the selected viewpoint while walking through doorways; choose another after the full turn.
        self.mission.viewpoint = None

    def cannot_reach(self, goal: tuple[float, float]) -> None:
        self.mission.cannot_reach(goal)

    def coverage(self) -> dict:
        if self._coverage[0] != self.rev:
            self._coverage = self.rev, self.floor.report()
        return self._coverage[1]

    # --- what the page gets ---

    def grid_bytes(self) -> bytes:
        g = self.mission.grid
        out = np.zeros(g.cells.shape, dtype=np.uint8)
        out[g.cells == SEEN_FLOOR] = CELL_SEEN
        out[(g.cells == SEEN_FLOOR) & g.searched] = CELL_SEARCHED
        out[g.cells == WALL] = CELL_WALL
        out[g.frontier_cells()] = CELL_FRONTIER
        return out.tobytes()

    def _frontiers(self) -> list[list[float]]:
        """Some of the frontier, one point in each half metre: the scene marks where the unknown starts."""
        if self._sample[0] != self.rev:
            g = self.mission.grid
            points = [[round(px, 2), round(py, 2)] for group in g.frontiers() for px, py in group[:: max(1, int(0.5 / g.resolution))]]
            self._sample = (self.rev, points[:120])
        return self._sample[1]

    def report(self) -> dict:
        """The exploration's part of the search's report: in each "state" message."""
        m, g = self.mission, self.mission.grid
        return {
            "strategy": self.strategy, "budget_s": self.budget_s, "time_s": round(m.time_s, 1), "walked_m": round(m.walked_m, 2),
            "seen_m2": round(g.seen_m2, 2), "searched_m2": round(g.searched_m2, 2), "seen_fraction": round(g.seen_fraction, 3),
            "coverage": self.coverage(), "frontiers": self._frontiers(), "not_reached": [[round(px, 2), round(py, 2)] for px, py in m.not_reached[:20]],
            "grid": {"width": int(g.cells.shape[1]), "height": int(g.cells.shape[0]), "resolution": g.resolution, "origin": [g.origin[0], g.origin[1]], "rev": self.rev},
        }  # fmt: skip

    def full_report(self, phase: str, reason: str | None) -> dict:
        """nav.explore.Mission's own report (the track, the map's size, the people it was told of): for the download."""
        report = self.mission.report()
        if phase in ("done", "stopped"):
            report["phase"] = Phase.DONE.value
        elif phase == "returning":
            report["phase"] = Phase.RETURN.value
        return report | {
            "search_phase": phase, "reason": reason or self.reason, "strategy": self.strategy,
            "budget_s": self.budget_s, "coverage": self.coverage(), "source": "sim",
        }
