"""The floor grid and the planner, on small maps written as text."""

import math

import pytest

from medbot.nav.floor import ROBOT_RADIUS_M, ROBOT_WIDTH_M, FloorMap
from medbot.nav.planner import GridPlanner, Plan, Planner
from medbot.nav.pose import MapAnchor, Pose2D
from nav_rig import open_floor, write_map


def two_rooms(door_cells: int, unseen_door: bool = False) -> list[str]:
    """Two 3 x 4 m rooms, a wall between them at x = 3 m with a door in the middle. 0.1 m cells."""
    rows = []
    for r in range(40):
        if r in (0, 39):
            rows.append("#" * 61)
            continue
        in_door = 20 - door_cells // 2 <= r < 20 - door_cells // 2 + door_cells
        rows.append("#" + "." * 29 + ("?" if in_door and unseen_door else "." if in_door else "#") + "." * 29 + "#")
    return rows


def test_map_frame_y_goes_up_and_the_three_kinds_of_cell(tmp_path):
    rows = ["....", "..#.", "?..."]
    f = FloorMap.load(write_map(tmp_path, rows, resolution=0.5, origin=(-1.0, 2.0)))
    assert f.shape == (3, 4) and f.resolution == 0.5
    assert f.cell(-0.9, 2.1) == (2, 0)  # the origin is the LOWER-left corner
    assert f.unknown[2, 0] and not f.floor[2, 0]
    assert f.cell(0.2, 2.7) == (1, 2) and f.occupied[1, 2]
    assert f.point(0, 3) == pytest.approx((0.75, 3.25))
    assert f.cell(*f.point(1, 2)) == (1, 2)
    assert not f.inside(*f.cell(5.0, 2.1)) and not f.inside(*f.cell(0.0, 1.9))


def test_clearance_is_the_distance_to_anything_that_is_not_floor(tmp_path):
    f = FloorMap.load(write_map(tmp_path, open_floor(3.0, 3.0)))
    clear = f.clearance(1.0)
    assert clear[f.cell(0.05, 1.5)] == 0.0  # the wall itself
    assert clear[f.cell(0.15, 1.55)] == pytest.approx(0.1)
    assert clear[f.cell(0.55, 1.55)] == pytest.approx(0.5)
    assert clear[f.cell(1.55, 1.55)] == math.inf  # further than asked for
    unseen = FloorMap.load(write_map(tmp_path, ["?????", "?...?", "?...?", "?...?", "?????"], name="unseen"))
    assert unseen.clearance(1.0)[2, 2] == pytest.approx(0.2)  # cells not seen count like walls
    edge = FloorMap.load(write_map(tmp_path, ["...", "...", "..."], name="edge"))
    assert edge.clearance(1.0)[1, 1] == pytest.approx(0.2)  # so does the map's edge


def test_a_path_is_found_and_keeps_the_robot_clear(tmp_path):
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=14)))
    planner: Planner = GridPlanner()
    plan = planner.plan(f, (1.0, 1.0), (5.0, 3.0))
    assert isinstance(plan, Plan) and plan.ok and plan.reason == ""
    assert plan.path[0] == (1.0, 1.0) and plan.path[-1] == (5.0, 3.0)
    assert math.dist((1.0, 1.0), (5.0, 3.0)) <= plan.length_m < 7.0
    assert all(math.dist(a, b) <= 0.1 + 1e-9 for a, b in zip(plan.path, plan.path[1:]))
    clear = f.clearance(1.5)
    assert min(clear[f.cell(x, y)] for x, y in plan.path) > ROBOT_RADIUS_M + 0.10 - 0.05  # within a cell of radius + margin
    assert any(abs(x - 3.05) < 0.06 and 1.5 < y < 2.6 for x, y in plan.path)  # it goes through the door
    for (x, y), (nx, ny) in zip(plan.path, plan.path[1:]):
        assert not f.body_hits(x, y, math.atan2(ny - y, nx - x), what="blocked")  # the body, heading along the path


def test_a_door_narrower_than_the_robot_with_its_margin_is_no_path(tmp_path):
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=8)))  # 0.8 m: the robot is 0.71 m corner to corner
    plan = GridPlanner(margin_m=0.10).plan(f, (1.0, 1.0), (5.0, 3.0))
    assert not plan.ok and plan.reason == "no path" and plan.path == [] and "0.91 m" in plan.detail
    assert GridPlanner(margin_m=0.0).plan(f, (1.0, 1.0), (5.0, 3.0)).ok  # the margin is an option
    assert GridPlanner(radius_m=ROBOT_WIDTH_M / 2, margin_m=0.05).plan(f, (1.0, 1.0), (5.0, 3.0)).ok


def test_floor_not_seen_is_blocked(tmp_path):
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=14, unseen_door=True)))
    plan = GridPlanner().plan(f, (1.0, 1.0), (5.0, 3.0))
    assert not plan.ok and plan.reason == "no path"
    rows = two_rooms(14)
    rows[10] = rows[10][:40] + "?????" + rows[10][45:]
    g = FloorMap.load(write_map(tmp_path, rows, name="patch"))
    assert GridPlanner().plan(g, (1.0, 1.0), (4.25, 2.95)).reason == "goal blocked"  # the goal is on the patch


def test_start_and_goal_blocked_are_their_own_answers(tmp_path):
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=14)))
    p = GridPlanner()
    assert p.plan(f, (1.0, 1.0), (5.0, 3.85)).reason == "goal blocked"  # 0.05 m from the wall
    assert "closer than" in p.plan(f, (1.0, 1.0), (5.0, 3.85)).detail
    assert p.plan(f, (1.0, 1.0), (3.05, 0.5)).reason == "goal blocked"  # inside the wall
    assert p.plan(f, (1.0, 1.0), (9.0, 1.0)).reason == "goal off the map"
    assert p.plan(f, (-1.0, 1.0), (5.0, 3.0)).reason == "start off the map"
    near_wall = p.plan(f, (0.35, 1.0), (5.0, 3.0))  # 0.25 m from the wall: moved onto allowed floor
    assert near_wall.ok and near_wall.path[0] != (0.35, 1.0)  # never the start that failed the clearance check
    assert 0.0 < near_wall.moved_start_m <= p.start_snap_m and "starts" in near_wall.detail
    assert math.dist(near_wall.path[0], (0.35, 1.0)) == pytest.approx(near_wall.moved_start_m)
    walled = FloorMap.load(write_map(tmp_path, ["#" * 30] + ["#" + "." * 5 + "#" + "." * 22 + "#"] * 28 + ["#" * 30], name="closet"))
    assert p.plan(walled, (0.35, 1.5), (2.0, 1.5)).reason == "start blocked"  # a 0.5 m closet: no allowed floor near


def test_every_point_of_a_path_passed_the_clearance_check(tmp_path):
    """Aikido 1241658537: a start moved onto allowed floor must not come back as the path's first point."""
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=14)))
    p = GridPlanner()
    ok, _ = p.allowed(f)
    for start in ((0.35, 1.0), (1.5, 0.35), (2.68, 1.0), (1.5, 3.62)):  # each closer to a wall than the clearance allows
        assert not ok[f.cell(*start)]
        plan = p.plan(f, start, (5.0, 3.0))
        assert plan.ok and plan.moved_start_m > 0
        assert all(ok[f.cell(*q)] for q in plan.path), "a path point is closer to something than the clearance allows"
    plain = p.plan(f, (1.0, 1.0), (5.0, 3.0))  # an allowed start stays the path's first point
    assert plain.path[0] == (1.0, 1.0) and plain.moved_start_m == 0.0 and plain.detail == ""


def test_raw_ends_that_fail_the_exact_check_become_the_cells_centres(tmp_path):
    """Aikido 1241658537: the path's ends are the start and goal as given only when those exact points pass the check.
    Both cells here are allowed (their centres are 0.5 m from a wall), but the points as given are 0.455 m from it."""
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=14)))
    p = GridPlanner()
    ok, _ = p.allowed(f)
    start, goal = (0.505, 1.05), (5.05, 3.495)
    assert ok[f.cell(*start)] and ok[f.cell(*goal)]
    assert f.room(*start, 1.0) < p.inflate_m and f.room(*goal, 1.0) < p.inflate_m
    plan = p.plan(f, start, goal)
    assert plan.ok
    assert plan.path[0] == pytest.approx((0.55, 1.05)) and plan.path[-1] == pytest.approx((5.05, 3.45))
    assert plan.moved_start_m == pytest.approx(0.045) and "starts" in plan.detail
    assert p.fits(f, plan.path[0], plan.path[1]) and p.fits(f, plan.path[-2], plan.path[-1])


def test_the_ends_and_their_segments_keep_the_clearance(tmp_path):
    f = FloorMap.load(write_map(tmp_path, two_rooms(door_cells=14)))
    p = GridPlanner()
    for start in ((0.35, 1.0), (0.505, 1.05), (1.0, 1.0), (2.55, 3.4), (1.5, 0.52)):
        for goal in ((5.0, 3.0), (5.05, 3.495), (3.6, 0.6), (5.45, 1.0)):
            plan = p.plan(f, start, goal)
            if not plan.ok:
                continue
            assert f.room(*plan.path[0], 1.0) >= p.inflate_m and f.room(*plan.path[-1], 1.0) >= p.inflate_m, (start, goal)
            assert p.fits(f, plan.path[0], plan.path[1]) and p.fits(f, plan.path[-2], plan.path[-1]), (start, goal)


def test_start_equals_goal(tmp_path):
    f = FloorMap.load(write_map(tmp_path, open_floor(3.0, 3.0)))
    plan = GridPlanner().plan(f, (1.5, 1.5), (1.5, 1.5))
    assert plan.ok and plan.path[0] == plan.path[-1] == (1.5, 1.5) and plan.length_m == 0.0


def test_map_pose_is_the_operators_start_pose_and_the_odometry_since():
    """The one transform: a source pose becomes a map pose through MapAnchor and nothing else."""
    on_map = Pose2D(10.0, 5.0, math.radians(180))
    odom_then = Pose2D(3.0, -2.0, math.radians(65))
    anchor = MapAnchor(on_map, odom_then)
    assert anchor.to_map(odom_then).distance(on_map) < 1e-9 and anchor.to_map(odom_then).yaw == pytest.approx(on_map.yaw)
    # one metre forward and a quarter turn left in the odometry frame ...
    odom_now = odom_then.then(Pose2D(1.0, 0.0, math.radians(90)))
    now = anchor.to_map(odom_now)
    # ... is one metre along the robot's heading on the map (it faced -x), and the same turn
    assert (now.x, now.y) == pytest.approx((9.0, 5.0)) and now.yaw == pytest.approx(math.radians(-90))
    sideways = anchor.to_map(odom_then.then(Pose2D(0.0, 0.5, 0.0)))  # half a metre to the robot's left
    assert (sideways.x, sideways.y) == pytest.approx((10.0, 4.5))
    p = Pose2D(1.0, 2.0, 0.7)
    back = p.then(p.inverse())
    assert (back.x, back.y, back.yaw) == pytest.approx((0.0, 0.0, 0.0))
