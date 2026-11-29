"""Explore and find a human (issue #30): a map that grows, frontiers, the mission, the report.

Unit tests run against a simulated world (medbot.nav.explore_sim): a hidden
true map, a simulated range sensor and people placed in it. The bench tests
at the bottom drive the stand-in robot (scripts/fake-robot.py) over loopback
UDP through Lite3Link, Driver and Follower. Nothing here is Cerber.
"""

import ast
import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from medbot.drive import Driver
from medbot.lite3 import Lite3Link
from medbot.nav import draw
from medbot.nav.explore import FLOOR, UNKNOWN, WALL, GrowingMap, Mission, Phase, draw_mission
from medbot.nav.explore_bench import run_with_follower
from medbot.nav.explore_sim import World, run
from medbot.nav.floor import FloorMap
from medbot.nav.pose import MapAnchor, Pose2D
from medbot.nav.reports import ReportListener
from nav_rig import STAND_SIT, fake, simple_codes, write_map

RES = 0.1
START = Pose2D(2.0, 2.5, 0.0)
HOME = (2.0, 2.5)


def two_rooms(door_m: float = 1.4) -> np.ndarray:
    """8 m x 5 m, a wall down the middle at x = 4 m with a door in it. True where a wall is. Row 0 is the top."""
    walls = np.zeros((50, 80), dtype=bool)
    walls[0, :] = walls[-1, :] = walls[:, 0] = walls[:, -1] = True
    walls[:, 40] = True
    half = int(round(door_m / RES / 2))
    if half:
        walls[25 - half : 25 + half, 40] = False
    return walls


def mission(**options) -> Mission:
    return Mission(GrowingMap(8.0, 5.0, RES), home=HOME, **{"budget_s": 900.0, **options})


def seen_part(world: World, grid: GrowingMap) -> float:
    """The part of the true floor the robot could reach that is floor on its map."""
    true_floor = world.reachable_floor(START.x, START.y)
    return float((grid.cells == FLOOR)[true_floor].mean())


# --- the map -----------------------------------------------------------------------------


def test_a_scan_marks_floor_and_walls_and_leaves_the_rest_not_seen():
    world = World(two_rooms(door_m=0.0), RES)
    grid = GrowingMap(8.0, 5.0, RES)
    grid.integrate(START, world.scan(START))
    assert grid.at(2.0, 2.5) == FLOOR and grid.at(3.5, 4.2) == FLOOR
    assert grid.at(4.05, 2.5) == WALL  # the wall down the middle
    assert grid.at(6.0, 2.5) == UNKNOWN  # behind it


def test_a_door_leaves_a_frontier_and_a_closed_room_leaves_none():
    closed = GrowingMap(8.0, 5.0, RES)
    closed.integrate(START, World(two_rooms(door_m=0.0), RES).scan(START))
    assert closed.frontiers() == []
    open_ = GrowingMap(8.0, 5.0, RES)
    open_.integrate(START, World(two_rooms(), RES).scan(START))
    groups = open_.frontiers()
    assert groups and any(x > 4.1 for group in groups for x, _ in group)  # floor seen through the door, with more behind it


def test_the_map_is_saved_as_a_floor_map_medbot_reads(tmp_path):
    grid = GrowingMap(8.0, 5.0, RES)
    grid.integrate(START, World(two_rooms(), RES).scan(START))
    yaml_file = grid.save(tmp_path, "explored")
    back = FloorMap.load(yaml_file)
    assert back.resolution == RES and back.shape == grid.cells.shape
    assert (back.floor == (grid.cells == FLOOR)).all() and (back.occupied == (grid.cells == WALL)).all()


# --- the mission -------------------------------------------------------------------------


def test_it_explores_both_rooms_and_comes_back():
    world, m = World(two_rooms(), RES), mission()
    result = run(world, m, START)
    assert m.phase == Phase.DONE and "nothing left" in m.reason
    assert result.end.distance(START) < 0.4
    assert m.grid.at(6.0, 1.0) == FLOOR and m.grid.at(7.5, 4.5) == FLOOR
    assert seen_part(world, m.grid) > 0.97


def test_a_person_in_the_far_room_is_found_placed_and_reported():
    world, m = World(two_rooms(), RES, people=[(7.0, 4.0)]), mission()
    result = run(world, m, START)
    assert m.phase == Phase.DONE and "person" in m.reason
    assert len(m.found) == 1 and math.dist((m.found[0].x, m.found[0].y), (7.0, 4.0)) < 0.3
    assert 3.0 < m.found[0].t_s < result.time_s  # when it was found, counted from the start of the mission
    assert result.end.distance(START) < 0.4  # it came back to say so
    report = m.report()
    assert report["found"] is True and report["people"][0]["x"] == pytest.approx(7.0, abs=0.3)


def test_nobody_there_is_reported_as_nobody_found():
    m = mission()
    run(World(two_rooms(), RES), m, START)
    report = m.report()
    assert report["found"] is False and report["people"] == []
    assert report["seen_m2"] > 30 and report["walked_m"] > 5 and report["phase"] == "done"
    json.dumps(report)  # it can be sent as it is


def test_a_short_time_limit_brings_it_back_before_the_far_room_is_done():
    # The whole of this small world takes about 22 s at 0.3 m/s. 10 s is not enough for the far room.
    world, m = World(two_rooms(), RES), mission(budget_s=10.0)
    result = run(world, m, START)
    assert m.phase == Phase.DONE and "time" in m.reason
    assert result.end.distance(START) < 0.4
    assert result.time_s <= 10.0 * 1.2  # the way back was kept in hand
    assert seen_part(world, m.grid) < 0.97


def test_a_gap_too_narrow_for_the_robot_is_not_entered_and_is_named():
    world, m = World(two_rooms(door_m=0.4), RES), mission()
    result = run(world, m, START)
    assert m.phase == Phase.DONE and result.end.distance(START) < 0.4
    assert max(x for x, _ in result.track) < 4.0  # it never went through
    not_reached = m.report()["not_reached"]
    assert not_reached and any(x > 3.5 for x, _ in not_reached)  # the far room, seen through the gap


def test_nearest_frontier_first_also_finishes():
    world, m = World(two_rooms(), RES), mission(nearest_first=True)
    run(world, m, START)
    assert m.phase == Phase.DONE and seen_part(world, m.grid) > 0.97


def test_person_beyond_camera_range_but_inside_lidar_range_is_still_found():
    """LiDAR marks the corner as floor at 4 m; camera only reaches 2 m, so the robot must still walk closer."""
    # Single open room 5 m x 5 m; start at (1.5, 1.5), person at (3.8, 3.8) (~3.25 m away: inside 4 m LiDAR, outside 2 m camera).
    walls = np.zeros((50, 50), dtype=bool)
    walls[0, :] = walls[-1, :] = walls[:, 0] = walls[:, -1] = True
    start = Pose2D(1.5, 1.5, 0.0)
    world = World(walls, RES, people=[(3.8, 3.8)])
    m = Mission(GrowingMap(5.0, 5.0, RES), home=(1.5, 1.5), budget_s=300.0, sensor_range=4.0, detect_range=2.0)
    result = run(world, m, start, detect_range=2.0)
    assert m.phase == Phase.DONE and "person" in m.reason
    assert len(m.found) == 1 and math.dist((m.found[0].x, m.found[0].y), (3.8, 3.8)) < 0.3
    assert result.end.distance(start) < 0.4


def test_report_includes_map_route_people_and_seen_fraction():
    grid = GrowingMap(8.0, 5.0, RES)
    assert grid.seen_fraction == 0.0
    m = Mission(grid, home=HOME, budget_s=900.0)
    run(World(two_rooms(), RES), m, START)
    report = m.report()
    assert 0.85 < report["seen_fraction"] <= 1.0
    assert report["searched_m2"] > 30.0
    assert report["map"]["width"] == 80 and report["map"]["height"] == 50
    assert len(report["track"]) > 5
    json.dumps(report)


def test_draw_mission_writes_a_picture_with_nav_draw(tmp_path):
    world, m = World(two_rooms(), RES, people=[(7.0, 4.0)]), mission()
    run(world, m, START)
    img = draw_mission(m, scale=4, note="planner on laptop; simulated sensor, not Cerber")
    out = draw.save(img, tmp_path / "explore-map.png")
    assert out.exists() and (tmp_path / ".gitignore").exists()
    with Image.open(out) as saved:
        assert saved.size == (80 * 4, 50 * 4)


def test_world_from_floor_map_with_nonzero_origin(tmp_path):
    rows = ["#" * 50] + ["#" + "." * 48 + "#" for _ in range(38)] + ["#" * 50]
    yaml_file = write_map(tmp_path, rows, resolution=0.1, origin=(-3.0, -2.0), name="shifted")
    fmap = FloorMap.load(yaml_file)
    world = World.from_floor_map(fmap, people=[(1.0, 1.0)])
    start = Pose2D(-1.5, 0.0, 0.0)
    m = Mission(world.empty_grid(), home=(start.x, start.y), budget_s=300.0, sensor_range=3.5, detect_range=2.5)
    result = run(world, m, start, detect_range=2.5)
    assert m.phase == Phase.DONE and "person" in m.reason
    assert len(m.found) == 1 and math.dist((m.found[0].x, m.found[0].y), (1.0, 1.0)) < 0.3
    assert result.end.distance(start) < 0.4


def test_explore_module_has_no_network_imports():
    src = Path(__file__).resolve().parents[1] / "src" / "medbot" / "nav" / "explore.py"
    tree = ast.parse(src.read_text(encoding="utf-8"))
    forbidden = {"socket", "asyncio", "fastapi", "httpx", "websockets", "urllib", "http", "requests"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden)


# --- against the stand-in robot (nav.follower over loopback UDP) -------------------------


def _bench_world(people: list[tuple[float, float]]) -> World:
    walls = np.zeros((40, 60), dtype=bool)
    walls[0, :] = walls[-1, :] = walls[:, 0] = walls[:, -1] = True
    walls[:, 30] = True
    walls[13:27, 30] = False  # 1.4 m door
    return World(walls, 0.1, people=people)


async def test_mission_walks_against_the_standin_robot_with_follower():
    start = Pose2D(1.5, 2.0, 0.0)
    world = _bench_world(people=[(4.8, 2.5)])
    m = Mission(world.empty_grid(), home=(start.x, start.y), budget_s=180.0, sensor_range=4.0, detect_range=3.0)

    reports = ReportListener(only_from="127.0.0.1")
    report_port = await reports.start("127.0.0.1", 0)
    robot = fake.StandIn(start=(start.x, start.y, start.yaw), odom_start=(0.0, 0.0, 0.0), response_s=0.05)
    runner = fake.Runner(robot, reports_to=("127.0.0.1", report_port))
    runner.start()
    link = Lite3Link("127.0.0.1", runner.port, auto_mode=True, insecure=True)
    driver = Driver(link)
    driver.start()
    driver.take(object())
    try:
        for _ in range(100):
            if reports.latest() is not None:
                break
            await asyncio.sleep(0.01)
        anchor = MapAnchor.at(start, reports.latest())
        bench = await asyncio.wait_for(run_with_follower(world, m, driver, reports, anchor, detect_range=3.0), 40.0)
        assert bench.stopped_by is None
        assert m.phase == Phase.DONE and "person" in m.reason
        assert len(m.found) == 1 and math.dist((m.found[0].x, m.found[0].y), (4.8, 2.5)) < 0.3
        assert bench.end.distance(start) < 0.4
        assert STAND_SIT not in simple_codes(runner.received)
    finally:
        await driver.close()
        runner.stop()
        reports.close()


async def test_teleop_cancels_the_exploration_mission_against_the_standin_robot():
    start = Pose2D(1.5, 2.0, 0.0)
    world = _bench_world(people=[])
    m = Mission(world.empty_grid(), home=(start.x, start.y), budget_s=180.0, sensor_range=4.0, detect_range=3.0)

    reports = ReportListener(only_from="127.0.0.1")
    report_port = await reports.start("127.0.0.1", 0)
    robot = fake.StandIn(start=(start.x, start.y, start.yaw), odom_start=(0.0, 0.0, 0.0), response_s=0.05)
    runner = fake.Runner(robot, reports_to=("127.0.0.1", report_port))
    runner.start()
    link = Lite3Link("127.0.0.1", runner.port, auto_mode=True, insecure=True)
    driver = Driver(link)
    driver.start()
    tab = object()
    driver.take(tab)
    try:
        for _ in range(100):
            if reports.latest() is not None:
                break
            await asyncio.sleep(0.01)
        anchor = MapAnchor.at(start, reports.latest())
        task = asyncio.create_task(run_with_follower(world, m, driver, reports, anchor, detect_range=3.0))
        await asyncio.sleep(1.0)
        driver.command(tab, 0.0, 0.0, 0.5)
        await asyncio.sleep(0.1)
        driver.command(tab, 0.0, 0.0, 0.0)
        bench = await asyncio.wait_for(task, 10.0)
        assert bench.stopped_by is not None and "cancelled" in bench.stopped_by
        assert bench.legs == 1
        assert STAND_SIT not in simple_codes(runner.received)
    finally:
        await driver.close()
        runner.stop()
        reports.close()
