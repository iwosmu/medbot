"""A simulated world to try nav.explore in: a hidden true map, a range sensor, people.

The robot here has no body and no physics: it moves along the planner's
path a step at a time and looks around. It shows whether the mission's
choices are right. It does not show how Cerber walks, how good its position
is, or what a real LiDAR and a real person detector see.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .explore import GrowingMap, Mission, Scan
from .floor import FloorMap
from .planner import Point
from .pose import Pose2D


class World:
    def __init__(self, walls: np.ndarray, resolution: float, origin: Point = (0.0, 0.0), people: list[Point] | tuple = ()):
        """`walls`: True where a wall is; row 0 is the top row, as in a floor map."""
        self.walls, self.resolution, self.origin = walls, resolution, origin
        self.people = list(people)

    @classmethod
    def from_floor_map(cls, floor: FloorMap, people: list[Point] | tuple = ()) -> World:
        """Use an existing floor map (e.g. from scripts/scan-to-map.py) as the hidden world."""
        return cls(~floor.floor, floor.resolution, floor.origin, people)

    @classmethod
    def from_space(cls, space, people: list[Point] | tuple | None = None) -> World:
        """Use a unified Space (medbot.space.Space) and its closed map + people as the hidden world."""
        closed = space.closed(for_motion=True)
        pts = [(p.x, p.y) for p in space.people] if people is None else list(people)
        return cls(closed.walls, closed.resolution, closed.origin, pts)

    def empty_grid(self, resolution: float | None = None) -> GrowingMap:
        """An empty GrowingMap covering this world's extent and origin."""
        res = self.resolution if resolution is None else resolution
        return GrowingMap(self.walls.shape[1] * self.resolution, self.walls.shape[0] * self.resolution, res, self.origin)

    def _wall(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        cols = np.floor((xs - self.origin[0]) / self.resolution).astype(int)
        rows = self.walls.shape[0] - 1 - np.floor((ys - self.origin[1]) / self.resolution).astype(int)
        inside = (rows >= 0) & (rows < self.walls.shape[0]) & (cols >= 0) & (cols < self.walls.shape[1])
        out = np.ones(xs.shape, dtype=bool)  # off the map is a wall
        out[inside] = self.walls[rows[inside], cols[inside]]
        return out

    def scan(self, pose: Pose2D, rays: int = 360, max_range: float = 4.0) -> Scan:
        """What a range sensor at `pose` measures, all around."""
        angles = np.linspace(-math.pi, math.pi, rays, endpoint=False)
        along = np.arange(self.resolution / 2, max_range, self.resolution / 2)
        world = pose.yaw + angles
        hit = self._wall(pose.x + along[None, :] * np.cos(world)[:, None], pose.y + along[None, :] * np.sin(world)[:, None])
        ranges = np.where(hit.any(axis=1), along[hit.argmax(axis=1)], max_range)
        return Scan(angles, ranges, max_range)

    def sees(self, pose: Pose2D, x: float, y: float, max_range: float) -> bool:
        """Is this point within range of `pose`, with no wall between?"""
        d = math.hypot(x - pose.x, y - pose.y)
        if d > max_range:
            return False
        along = np.arange(0.0, d, self.resolution / 2)
        if not len(along):
            return True
        return not self._wall(pose.x + along * (x - pose.x) / d, pose.y + along * (y - pose.y) / d).any()

    def reachable_floor(self, x: float, y: float) -> np.ndarray:
        """True for every cell without a wall that connects to this point (up, down, left, right)."""
        free = ~self.walls
        seen = np.zeros(free.shape, dtype=bool)
        col = int(math.floor((x - self.origin[0]) / self.resolution))
        row = self.walls.shape[0] - 1 - int(math.floor((y - self.origin[1]) / self.resolution))
        stack = [(row, col)]
        while stack:
            r, c = stack.pop()
            if 0 <= r < free.shape[0] and 0 <= c < free.shape[1] and free[r, c] and not seen[r, c]:
                seen[r, c] = True
                stack += [(r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)]
        return seen


@dataclass
class Run:
    end: Pose2D
    time_s: float
    track: list[Point] = field(default_factory=list)


def run(
    world: World,
    mission: Mission,
    start: Pose2D,
    *,
    detect_range: float | None = None,  # how far the camera tells a person from the room; None = mission.detect_range (or 3 m)
    replan_m: float = 1.0,  # ask the mission again after this much walking: the map has grown
    scan_every_m: float = 0.3,
    limit_s: float = 7200.0,
    on_look: Callable[[Pose2D, float], None] | None = None,  # called after every look, e.g. to draw a frame
) -> Run:
    """Walk a mission to its end in the simulated world. Time is counted, not waited for."""
    pose, t = start, 0.0
    cam_range = detect_range if detect_range is not None else (mission.detect_range if mission.detect_range is not None else 3.0)

    def look() -> None:
        mission.sense(pose, world.scan(pose, max_range=mission.sensor_range), t)
        for x, y in world.people:
            if world.sees(pose, x, y, cam_range):
                mission.person_seen(x, y, 1.0, t)
        if on_look:
            on_look(pose, t)

    look()
    while t < limit_s:
        goal = mission.step(pose, t)
        if goal is None:
            break
        plan = mission.planner.plan(mission.grid.floor_map(), (pose.x, pose.y), goal)
        if not plan.ok:
            mission.cannot_reach(goal)
            continue
        walked = since_scan = 0.0
        for a, b in zip(plan.path, plan.path[1:]):
            seg = math.dist(a, b)
            pose = Pose2D(b[0], b[1], math.atan2(b[1] - a[1], b[0] - a[0]))
            t += seg / mission.speed
            walked += seg
            since_scan += seg
            if since_scan >= scan_every_m:
                look()
                since_scan = 0.0
                if mission.found and mission.return_when_found and mission.phase.value == "explore":
                    break
            if walked >= replan_m:
                break
        t += mission.stop_s if walked < replan_m else 0.0  # it stopped at the goal to look
        look()
    return Run(pose, t, list(mission.track))
