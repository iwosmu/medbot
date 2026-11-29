"""Run an exploration mission against the stand-in robot, walking with nav.follower.

    uv run python -m medbot.nav.explore_bench
    uv run python -m medbot.nav.explore_bench --person 6.5,3.8

The planner runs on the laptop. The robot is scripts/fake-robot.py on loopback
UDP, driven through Lite3Link, Driver and Follower (the team's walk). The range
sensor and person detector are simulated from the hidden World, not Cerber's
sensors. Any teleop command or STOP cancels the walk and ends the mission.

Nothing here can reach the real robot: every address is 127.0.0.1.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from ..drive import Driver
from ..lite3 import Lite3Link
from . import draw
from .bench import FAKE, ROOT, free_port
from .explore import GrowingMap, Mission, Phase, draw_mission
from .explore_sim import World
from .floor import FloorMap
from .follower import Follower, Limits, Outcome
from .planner import Point
from .pose import MapAnchor, Pose2D, PoseSource
from .reports import ReportListener


@dataclass
class BenchRun:
    end: Pose2D
    time_s: float
    legs: int
    stopped_by: str | None  # None when the mission finished by itself; else the follower's outcome + reason


def _truncate_path(path: list[Point], max_m: float) -> list[Point]:
    """Prefix of `path` up to `max_m` metres, so the mission can replan as the map grows."""
    if max_m <= 0 or len(path) < 2:
        return list(path)
    out = [path[0]]
    walked = 0.0
    for a, b in zip(path, path[1:]):
        seg = math.dist(a, b)
        if walked + seg >= max_m:
            frac = (max_m - walked) / seg if seg > 0 else 1.0
            out.append((a[0] + frac * (b[0] - a[0]), a[1] + frac * (b[1] - a[1])))
            return out
        out.append(b)
        walked += seg
    return out


async def run_with_follower(
    world: World,
    mission: Mission,
    driver: Driver,
    source: PoseSource,
    anchor: MapAnchor,
    *,
    detect_range: float | None = None,
    replan_m: float = 1.5,
    scan_every_m: float = 0.3,
    limits: Limits = Limits(),
    max_age_s: float = 0.5,
    limit_s: float = 600.0,
    clock: Callable[[], float] = time.monotonic,
    on_look: Callable[[Pose2D, float], None] | None = None,
) -> BenchRun:
    """Walk `mission` using nav.Follower through `driver`, sensing the simulated `world`."""
    cam_range = detect_range if detect_range is not None else (mission.detect_range if mission.detect_range is not None else 3.0)
    t0 = clock()
    last_look_pose: Pose2D | None = None

    def current_pose() -> Pose2D | None:
        sample = source.latest()
        if sample is None or not sample.ok or sample.frame != anchor.frame:
            return None
        return anchor.to_map(sample.pose)

    def look(pose: Pose2D) -> None:
        nonlocal last_look_pose
        t = clock() - t0
        mission.sense(pose, world.scan(pose, max_range=mission.sensor_range), t)
        for x, y in world.people:
            if world.sees(pose, x, y, cam_range):
                mission.person_seen(x, y, 1.0, t)
        last_look_pose = pose
        if on_look:
            on_look(pose, t)

    pose = current_pose()
    if pose is None:
        return BenchRun(Pose2D(mission.home[0], mission.home[1], 0.0), 0.0, 0, "lost pose: no initial pose")
    look(pose)
    legs = 0
    while clock() - t0 < limit_s:
        t = clock() - t0
        goal = mission.step(pose, t)
        if goal is None:
            return BenchRun(pose, t, legs, None)
        plan = mission.planner.plan(mission.grid.floor_map(), (pose.x, pose.y), goal)
        if not plan.ok:
            mission.cannot_reach(goal)
            continue
        leg_path = plan.path if mission.phase == Phase.RETURN else _truncate_path(plan.path, replan_m)
        follower = Follower(driver, source, anchor, leg_path, limits=limits, max_age_s=max_age_s, clock=clock)
        legs += 1
        result = follower.start()
        found_early = False
        try:
            while result is None:
                result = follower.step()
                if result is None and follower.pose is not None:
                    pose = follower.pose
                    if last_look_pose is None or pose.distance(last_look_pose) >= scan_every_m:
                        look(pose)
                        if mission.found and mission.return_when_found and mission.phase == Phase.EXPLORE:
                            found_early = True
                            follower.halt("a person was found", Outcome.ARRIVED)
                            result = follower.result
                if result is None:
                    await asyncio.sleep(follower.tick_s)
        finally:
            if follower.result is None:
                follower._end(Outcome.CANCELLED, "the mission task was cancelled", stop=True)
        if result.pose is not None:
            pose = result.pose
        look(pose)
        if result.outcome is Outcome.CANCELLED and not found_early:
            return BenchRun(pose, clock() - t0, legs, f"cancelled: {result.reason}")
        if result.outcome is Outcome.LOST_POSE:
            return BenchRun(pose, clock() - t0, legs, f"lost pose: {result.reason}")
        if result.outcome is Outcome.BLOCKED:
            mission.cannot_reach(goal)
    return BenchRun(pose, clock() - t0, legs, "limit_s reached")


def _two_rooms(resolution: float = 0.1, door_m: float = 1.4) -> np.ndarray:
    """6 m x 4 m, a wall down the middle at x = 3 m with a door in it."""
    rows, cols = round(4.0 / resolution), round(6.0 / resolution)
    walls = np.zeros((rows, cols), dtype=bool)
    walls[0, :] = walls[-1, :] = walls[:, 0] = walls[:, -1] = True
    mid = cols // 2
    walls[:, mid] = True
    half = int(round(door_m / resolution / 2))
    walls[rows // 2 - half : rows // 2 + half, mid] = False
    return walls


async def run_bench(
    *,
    map_file: Path | None = None,
    start: Pose2D = Pose2D(1.5, 2.0, 0.0),
    person: Point | None = (4.8, 2.5),
    budget_s: float = 180.0,
    sensor_range: float = 4.0,
    detect_range: float = 3.0,
    out: Path = ROOT / "nav-local" / "explore-bench",
) -> dict:
    """Start scripts/fake-robot.py on loopback and run one exploration mission with Follower."""
    people = [] if person is None else [person]
    if map_file is not None:
        floor = FloorMap.load(map_file)
        world = World.from_floor_map(floor, people=people)
        grid = world.empty_grid(resolution=max(floor.resolution, 0.1))
    else:
        world = World(_two_rooms(), 0.1, people=people)
        grid = world.empty_grid()
    mission = Mission(grid, (start.x, start.y), budget_s=budget_s, sensor_range=sensor_range, detect_range=detect_range)

    cmd_port = free_port()
    reports = ReportListener(only_from="127.0.0.1")
    report_port = await reports.start("127.0.0.1", 0)
    robot = subprocess.Popen(
        [
            sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet",
            "--start", f"{start.x},{start.y},{math.degrees(start.yaw)}",
            "--odom-start", "0.0,0.0,0.0",
            "--reports-to", f"127.0.0.1:{report_port}",
        ],
        stdout=subprocess.DEVNULL,
    )
    link = Lite3Link("127.0.0.1", cmd_port, auto_mode=True, insecure=True)
    driver = Driver(link)
    driver.start()
    tab = object()
    driver.take(tab)
    try:
        for _ in range(100):
            if reports.latest() is not None:
                break
            await asyncio.sleep(0.05)
        else:
            raise RuntimeError("the stand-in robot sent no pose report")
        anchor = MapAnchor.at(start, reports.latest())
        bench = await run_with_follower(world, mission, driver, reports, anchor, detect_range=detect_range)
    finally:
        await driver.close()
        robot.terminate()
        robot.wait(5)
        reports.close()

    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n", encoding="utf-8")
    report = mission.report() | {
        "legs": bench.legs,
        "stopped_by": bench.stopped_by,
        "wall_time_s": round(bench.time_s, 1),
        "runner": "planner on laptop; simulated range sensor and stand-in robot over loopback UDP, not Cerber",
    }
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    mission.grid.save(out, "explored")
    pic = draw_mission(mission, note="planner on laptop; simulated sensor + stand-in robot (not Cerber)")
    report["picture"] = str(draw.save(pic, out / "explore-bench.png"))
    return report


def main() -> None:
    p = argparse.ArgumentParser(description="Walk an exploration mission against the stand-in robot over loopback UDP.")
    p.add_argument("--map", type=Path, default=None, help="a map_server YAML file as the hidden world (default: 6 m x 4 m two-room world)")
    p.add_argument("--start", default="1.5,2.0", metavar="X,Y", help="start position in metres")
    p.add_argument("--person", default="4.8,2.5", help="x,y of the person in metres, or 'none'")
    p.add_argument("--budget", type=float, default=180.0, help="mission time limit, seconds")
    p.add_argument("--range", type=float, default=4.0, help="simulated range sensor reach, m")
    p.add_argument("--detect-range", type=float, default=3.0, help="simulated camera person-detection reach, m")
    p.add_argument("--out", type=Path, default=ROOT / "nav-local" / "explore-bench")
    a = p.parse_args()
    sx, sy = (float(v) for v in a.start.split(","))
    person = None if a.person == "none" else tuple(float(v) for v in a.person.split(","))
    report = asyncio.run(run_bench(map_file=a.map, start=Pose2D(sx, sy, 0.0), person=person, budget_s=a.budget, sensor_range=a.range, detect_range=a.detect_range, out=a.out))
    print(f"{report['phase']}: {report['reason']} ({report['wall_time_s']} s, {report['walked_m']} m, {report['legs']} legs, found={report['found']})")
    print(f"picture: {report['picture']}")
    print(f"report:  {a.out / 'report.json'}")


if __name__ == "__main__":
    main()
