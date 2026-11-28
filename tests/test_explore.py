"""Explore and find a human (issue #30): a map that grows, frontiers, the mission, the report.

Everything runs against a simulated world: a hidden true map, a simulated
range sensor and people placed in it (medbot.nav.explore_sim). The robot
moves along the planner's paths with no physics. Nothing here is a robot.
"""

import json
import math

import numpy as np
import pytest

from medbot.nav.explore import FLOOR, UNKNOWN, WALL, GrowingMap, Mission, Phase
from medbot.nav.explore_sim import World, run
from medbot.nav.floor import FloorMap
from medbot.nav.pose import Pose2D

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
