"""Simulated automated exploration inside the twin (issue #30 + #32).

Pure and clockless: driven by Twin._step() on simulated time, never touches
sockets, threads, or the real robot. Uses nav.explore.GrowingMap and Mission
against the unified closed map (Space.closed() / Twin.grid) and hidden test
people (Space.people).

Cell encoding for GET /api/twin/explore/grid (one byte per GrowingMap cell,
top row first):
  0  unknown (not yet seen by Cerber)
  1  LiDAR-seen floor (mapped for walking, not yet camera-searched)
  2  camera-searched floor (checked within detect_range)
  3  discovered wall
  4  active frontier cell
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np

from ..nav.explore import FLOOR, UNKNOWN, WALL, GrowingMap, Mission, Phase
from ..nav.explore_sim import World
from ..nav.planner import GridPlanner
from ..nav.pose import Pose2D
from . import params

SCAN_EVERY_M = 0.30
REPLAN_EVERY_M = 1.50
MAX_REJECT_TRIES = 8

CELL_UNKNOWN = 0
CELL_SEEN = 1
CELL_SEARCHED = 2
CELL_WALL = 3
CELL_FRONTIER = 4


class ExploreSim:
    """Runs one nav.explore.Mission inside Twin, on the same closed map."""

    def __init__(
        self,
        walls: np.ndarray,
        resolution: float,
        origin: tuple[float, float],
        people: list[tuple[float, float, str]] | tuple = (),
        *,
        on_found: Callable[[float, float, str, float], None] | None = None,
    ):
        self._walls = np.asarray(walls, dtype=bool)
        self._resolution = float(resolution)
        self._origin = (float(origin[0]), float(origin[1]))
        self.people: list[tuple[float, float, str]] = [(float(x), float(y), str(name)) for x, y, name in people]
        self._on_found = on_found

        self.world = World(self._walls, self._resolution, self._origin, [(x, y) for x, y, _ in self.people])
        self.grid_res = max(self._resolution, 0.1)
        self.mission: Mission | None = None
        self.active = False
        self.phase = "idle"
        self.reason = ""
        self.strategy = "gain"
        self.rev = 0
        self._t0 = 0.0
        self._last_scan_pose: tuple[float, float] | None = None
        self._last_plan_pose: tuple[float, float] | None = None
        self._spotted: set[int] = set()
        self._found_records: list[dict] = []
        self._goal: tuple[float, float] | None = None
        self._grid_cache: tuple[int, bytes] | None = None
        self._frontiers_sample: list[list[float]] = []

    def start(
        self,
        twin,
        *,
        strategy: str = "gain",
        budget_s: float = 300.0,
        return_when_found: bool = True,
        sensor_range: float = 4.0,
        detect_range: float = 3.0,
    ) -> dict:
        if strategy not in ("gain", "nearest"):
            raise ValueError("strategy must be 'gain' or 'nearest'")
        if isinstance(budget_s, bool) or not isinstance(budget_s, (int, float)) or not 10.0 <= budget_s <= 3600.0:
            raise ValueError("budget_s must be between 10 and 3600")
        if isinstance(sensor_range, bool) or not isinstance(sensor_range, (int, float)) or not 1.0 <= sensor_range <= 12.0:
            raise ValueError("sensor_range must be between 1 and 12")
        if detect_range is not None and (isinstance(detect_range, bool) or not isinstance(detect_range, (int, float)) or not 0.5 <= detect_range <= 12.0):
            raise ValueError("detect_range must be between 0.5 and 12")

        grid = self.world.empty_grid(resolution=self.grid_res)
        planner = GridPlanner(radius_m=params.ROBOT_RADIUS_M, margin_m=0.05)
        self.mission = Mission(
            grid,
            (twin.pose.x, twin.pose.y),
            planner=planner,
            budget_s=float(budget_s),
            speed=params.V_MAX_MPS,
            sensor_range=float(sensor_range),
            detect_range=None if detect_range is None else float(detect_range),
            return_when_found=bool(return_when_found),
            nearest_first=(strategy == "nearest"),
        )
        self.strategy = strategy
        self.active = True
        self.phase = Phase.EXPLORE.value
        self.reason = ""
        self._t0 = twin.time
        self._last_scan_pose = None
        self._last_plan_pose = None
        self._spotted = set()
        self._found_records = []
        self._goal = None
        self._grid_cache = None

        self._look(twin)
        twin._say(
            "explore.started",
            {
                "strategy": strategy,
                "budget_s": float(budget_s),
                "return_when_found": bool(return_when_found),
                "people_total": len(self.people),
            },
        )
        self._advance_goal(twin)
        snap = self.snapshot()
        twin.outbox.append({"t": "explore"} | snap)
        return snap

    def stop(self, twin, reason: str = "operator") -> dict:
        was_active = self.active
        self.active = False
        self._goal = None
        if self.mission is not None and self.phase not in ("done", "idle"):
            self.phase = "stopped"
            self.reason = reason
        if was_active:
            twin._say("explore.stopped", {"reason": reason, "walked_m": round(self.mission.walked_m, 2) if self.mission else 0.0})
            snap = self.snapshot()
            twin.outbox.append({"t": "explore"} | snap)
            return snap
        return self.snapshot()

    def reset(self, twin) -> dict:
        self.active = False
        self.mission = None
        self.phase = "idle"
        self.reason = ""
        self._last_scan_pose = None
        self._last_plan_pose = None
        self._spotted = set()
        self._found_records = []
        self._goal = None
        self._frontiers_sample = []
        self._grid_cache = None
        self.rev += 1
        snap = self.snapshot()
        twin.outbox.append({"t": "explore"} | snap)
        return snap

    def tick(self, twin) -> None:
        if not self.active or self.mission is None:
            return
        if twin.recovery is not None and twin.recovery.holds_motion():
            return  # link-loss recovery owns motion until resolved

        here = (twin.pose.x, twin.pose.y)
        changed = False
        if self._last_scan_pose is None or math.dist(here, self._last_scan_pose) >= SCAN_EVERY_M:
            before_found = len(self._spotted)
            self._look(twin)
            changed = True
            if len(self._spotted) > before_found and self.mission.return_when_found and self.mission.phase == Phase.EXPLORE:
                self._advance_goal(twin)
                twin.outbox.append({"t": "explore"} | self.snapshot())
                return

        need_plan = twin.follower is None or (
            self.mission.phase == Phase.EXPLORE
            and self._last_plan_pose is not None
            and math.dist(here, self._last_plan_pose) >= REPLAN_EVERY_M
        )
        if need_plan:
            self._advance_goal(twin)
            changed = True

        if changed:
            twin.outbox.append({"t": "explore"} | self.snapshot())

    def _look(self, twin) -> None:
        assert self.mission is not None
        sim_t = max(0.0, twin.time - self._t0)
        pose = Pose2D(twin.pose.x, twin.pose.y, twin.pose.yaw)
        scan = self.world.scan(pose, max_range=self.mission.sensor_range)
        self.mission.sense(pose, scan, sim_t)
        self._last_scan_pose = (pose.x, pose.y)

        cam_range = self.mission.detect_range if self.mission.detect_range is not None else self.mission.sensor_range
        for idx, (px, py, name) in enumerate(self.people):
            if self.world.sees(pose, px, py, cam_range):
                self.mission.person_seen(px, py, 1.0, sim_t)
                if idx not in self._spotted:
                    self._spotted.add(idx)
                    rec = {"x": round(px, 2), "y": round(py, 2), "name": name, "t_s": round(sim_t, 1)}
                    self._found_records.append(rec)
                    twin._say("explore.found", rec)
                    if self._on_found is not None:
                        try:
                            self._on_found(px, py, name, sim_t)
                        except Exception:
                            pass

        self._frontiers_sample = [
            [round(pt[0], 2), round(pt[1], 2)]
            for group in self.mission.grid.frontiers()
            for pt in group[:: max(1, int(0.5 / self.mission.grid.resolution))]
        ][:120]
        self.rev += 1
        self._grid_cache = None

    def _advance_goal(self, twin) -> None:
        assert self.mission is not None
        sim_t = max(0.0, twin.time - self._t0)
        pose = Pose2D(twin.pose.x, twin.pose.y, twin.pose.yaw)
        for _ in range(MAX_REJECT_TRIES):
            goal = self.mission.step(pose, sim_t)
            self.phase = self.mission.phase.value
            self.reason = self.mission.reason
            if goal is None:
                self.active = False
                self._goal = None
                if twin.follower is not None:
                    twin.stop("arrived")
                twin._say(
                    "explore.done",
                    {
                        "reason": self.reason,
                        "found": len(self._found_records),
                        "walked_m": round(self.mission.walked_m, 2),
                        "seen_m2": round(self.mission.grid.seen_m2, 2),
                        "searched_m2": round(self.mission.grid.searched_m2, 2),
                        "time_s": round(self.mission.time_s, 1),
                    },
                )
                return
            answer = twin.goto(goal[0], goal[1], _internal=True)
            if answer["t"] == "path":
                self._goal = goal
                self._last_plan_pose = (pose.x, pose.y)
                return
            self.mission.cannot_reach(goal)
            if self.mission.phase == Phase.DONE:
                self.active = False
                self.phase = self.mission.phase.value
                self.reason = self.mission.reason
                return

    def grid_bytes(self) -> bytes:
        if self.mission is None:
            return b""
        if self._grid_cache is not None and self._grid_cache[0] == self.rev:
            return self._grid_cache[1]
        g: GrowingMap = self.mission.grid
        out = np.zeros(g.cells.shape, dtype=np.uint8)
        out[g.cells == FLOOR] = CELL_SEEN
        out[(g.cells == FLOOR) & g.searched] = CELL_SEARCHED
        out[g.cells == WALL] = CELL_WALL
        out[g.frontier_cells()] = CELL_FRONTIER
        raw = out.tobytes()
        self._grid_cache = (self.rev, raw)
        return raw

    def grid_meta(self) -> dict | None:
        if self.mission is None:
            return None
        g = self.mission.grid
        return {
            "width": int(g.cells.shape[1]),
            "height": int(g.cells.shape[0]),
            "resolution": g.resolution,
            "origin": [g.origin[0], g.origin[1]],
            "rev": self.rev,
        }

    def report(self) -> dict | None:
        if self.mission is None:
            return None
        return self.mission.report() | {
            "strategy": self.strategy,
            "people_named": list(self._found_records),
            "people_total": len(self.people),
            "source": "sim",
        }

    def snapshot(self) -> dict:
        m = self.mission
        return {
            "active": self.active,
            "phase": self.phase,
            "reason": self.reason,
            "strategy": self.strategy,
            "rev": self.rev,
            "time_s": round(m.time_s, 1) if m else 0.0,
            "budget_s": round(m.budget_s, 1) if m else 300.0,
            "walked_m": round(m.walked_m, 2) if m else 0.0,
            "seen_m2": round(m.grid.seen_m2, 2) if m else 0.0,
            "searched_m2": round(m.grid.searched_m2, 2) if m else 0.0,
            "seen_fraction": round(m.grid.seen_fraction, 3) if m else 0.0,
            "found": list(self._found_records),
            "people_total": len(self.people),
            "hidden_people": [{"x": round(x, 2), "y": round(y, 2), "name": name, "found": i in self._spotted} for i, (x, y, name) in enumerate(self.people)],
            "frontiers": list(self._frontiers_sample),
            "not_reached": [[round(p[0], 2), round(p[1], 2)] for p in (m.not_reached[:20] if m else [])],
            "grid": self.grid_meta(),
            "source": "sim",
        }
