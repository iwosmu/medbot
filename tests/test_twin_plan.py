"""The twin's grid and planner: allowed cells, areas, lines, A*, shortcuts, and where a click may send the robot."""

import heapq
import math

import numpy as np
import pytest

from medbot.twin import params, planner
from medbot.twin.grid import Grid, Mask
from medbot.twin.sim import Twin

from test_twin_proof import HOUSE_ORIGIN, Log, a_map, assert_clear, assert_path_clear, house, nearest_not_floor, random_map, run

RADIUS, COMFORT = params.ROBOT_RADIUS_M, params.COMFORT_CLEARANCE_M


def cells_of(m: dict) -> np.ndarray:
    return np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"])


# --- the grid ---------------------------------------------------------------------


def test_the_numbers_are_the_contracts():
    assert (RADIUS, COMFORT, params.V_MAX_MPS, params.W_MAX_RADPS, params.SNAP_DISTANCE_M) == (0.40, 0.55, 0.3, 0.5, 0.75)
    assert (params.ROBOT_LENGTH_M, params.ROBOT_WIDTH_M) == (0.61, 0.37)
    assert math.hypot(params.ROBOT_LENGTH_M, params.ROBOT_WIDTH_M) / 2 < RADIUS < COMFORT  # the body turns inside its circle
    assert params.BATTERY_CAPACITY_WH == pytest.approx(126.72) and params.TICK_HZ == 20 and params.SCALES == (1, 2, 4, 8)


def test_a_cell_is_allowed_from_the_radius_on():
    """A wall along the left: the ninth cell from it is the first whose square is 0.40 m from the wall's."""
    cells = np.ones((60, 60), dtype=np.uint8)
    cells[:, 0] = 2
    grid = Grid.from_map(a_map(cells))
    gap = grid.gap(COMFORT)
    assert gap[30, 0] == 0 and gap[30, 1] == 0  # the wall, and the cell that touches it
    assert gap[30, 8] == pytest.approx(0.35) and gap[30, 9] == pytest.approx(0.40) and gap[30, 12] == pytest.approx(0.55)
    assert not grid.mask(RADIUS).at(8, 30) and grid.mask(RADIUS).at(9, 30)
    assert not grid.mask(COMFORT).at(11, 30) and grid.mask(COMFORT).at(12, 30)
    # The edge of the map blocks as a wall does: nobody saw what is past it.
    assert not grid.mask(RADIUS).at(30, 7) and grid.mask(RADIUS).at(30, 8) and not grid.mask(RADIUS).at(30, 52) and grid.mask(RADIUS).at(30, 51)
    assert not grid.mask(RADIUS).at(30, -1) and not grid.mask(RADIUS).at(60, 30)  # and outside nothing is allowed
    # Off a corner the gap is measured across: one cell in the way, 6 cells right and 6 cells down of it.
    cells = np.ones((60, 60), dtype=np.uint8)
    cells[20, 20] = 2
    assert Grid.from_map(a_map(cells)).gap(COMFORT)[26, 26] == pytest.approx(0.05 * math.hypot(5, 5))


def test_allowed_is_exactly_what_the_ruler_says():
    """Against the proof's checker, on random maps: an allowed cell is safe up to its corners, and no other cell is."""
    rng = np.random.default_rng(5)
    for _ in range(6):
        m = random_map(rng)
        grid = Grid.from_map(m)
        res, (ox, oy) = m["resolution"], m["origin"][:2]
        for radius in (RADIUS, COMFORT):
            mask = grid.mask(radius)
            for _ in range(150):
                c, r = int(rng.integers(0, m["width"])), int(rng.integers(0, m["height"]))
                left, bottom = ox + c * res, oy + (m["height"] - r - 1) * res
                nearest = min(nearest_not_floor(m, x, y, radius + 1) for x in (left, left + res) for y in (bottom, bottom + res))
                assert mask.at(c, r) == (nearest >= radius - 1e-9), (c, r, nearest)


def test_not_seen_and_in_the_way_both_block():
    for value in (0, 2):
        cells = np.ones((40, 40), dtype=np.uint8)
        cells[20, 20] = value
        mask = Grid.from_map(a_map(cells)).mask(RADIUS)
        assert not mask.at(20, 20) and not mask.at(28, 20) and mask.at(29, 20)


def test_the_areas_of_the_house():
    m = house()
    mask = Grid.from_map(m).mask(RADIUS)
    grid = Grid.from_map(m)
    left, right, closet = mask.area_at(*grid.cell(0, 0)), mask.area_at(*grid.cell(4.0, 3.0)), mask.area_at(*grid.cell(4.95, -0.45))
    assert left == right == mask.largest() and closet not in (0, left)  # the door joins the rooms; the closet has no way in
    assert len(mask.sizes) == 3 and sum(mask.sizes) == int(mask.ok.sum())
    comfort = grid.mask(COMFORT)
    assert comfort.area_at(*grid.cell(0, 0)) != comfort.area_at(*grid.cell(4.0, 3.0))  # the door is too narrow for comfort
    assert mask.area_at(*grid.cell(2.05, 0.0)) == 0 and mask.area_at(-5, 3) == 0  # in the wall, and off the map


def test_a_map_point_and_its_cell():
    grid = Grid.from_map(house())
    assert grid.cell(-2.0, 4.5 - 1e-9) == (0, 0) and grid.cell(5.999, -1.499) == (159, 119)  # the top row is first
    assert grid.centre(0, 0) == pytest.approx((-1.975, 4.475)) and grid.cell(*grid.centre(37, 81)) == (37, 81)
    assert grid.inside(159, 119) and not grid.inside(160, 0) and not grid.inside(0, -1)
    assert grid.to_cells(*HOUSE_ORIGIN) == pytest.approx((0, 120))


# --- lines ------------------------------------------------------------------------


def touches(c: int, r: int, u0: float, v0: float, u1: float, v1: float, grow: float) -> bool:
    """Does the line touch the square of cell (c, r), the square taken `grow` larger? By clipping the line to it."""
    t0, t1 = 0.0, 1.0
    for start, delta, low, high in ((u0, u1 - u0, c - grow, c + 1 + grow), (v0, v1 - v0, r - grow, r + 1 + grow)):
        if delta == 0:
            if not low <= start <= high:
                return False
        else:
            a, b = sorted(((low - start) / delta, (high - start) / delta))
            t0, t1 = max(t0, a), min(t1, b)
    return t0 <= t1


def test_the_cells_on_a_line_against_clipping():
    """Every cell the line touches is there, and no cell it does not come near."""
    rng = np.random.default_rng(11)
    lines = [tuple(rng.uniform(0, 12, 4)) for _ in range(300)]
    lines += [(0.5, 0.5, 6.5, 6.5), (0.5, 6.5, 6.5, 0.5), (0.5, 0.5, 9.5, 3.5), (3.5, 0.5, 3.5, 8.5), (0.5, 2.5, 8.5, 2.5)]  # through corners, along rows
    lines += [(2.0, 2.0, 5.0, 2.0), (2.0, 2.0, 2.0, 7.0), (1.0, 1.0, 4.0, 4.0), (2.25, 3.75, 2.25, 3.75)]  # on the lines between cells, and a point
    for u0, v0, u1, v1 in lines:
        cols, rows = planner.cells_on(u0, v0, u1, v1)
        got = set(zip(cols.tolist(), rows.tolist()))
        assert len(got) == len(cols)  # no cell twice
        box = [(c, r) for c in range(-2, 15) for r in range(-2, 15)]
        assert {cell for cell in box if touches(*cell, u0, v0, u1, v1, 0.0)} <= got, (u0, v0, u1, v1)
        assert got <= {cell for cell in box if touches(*cell, u0, v0, u1, v1, 1e-5)}, (u0, v0, u1, v1)
        again = planner.cells_on(u1, v1, u0, v0)
        assert got == set(zip(again[0].tolist(), again[1].tolist()))  # the same from the other end
    # A line through the corner four cells share touches all four: none of them may be in the way.
    cols, rows = planner.cells_on(0.5, 0.5, 1.5, 1.5)
    assert set(zip(cols.tolist(), rows.tolist())) == {(0, 0), (1, 0), (0, 1), (1, 1)}


def test_sight_in_the_house():
    grid = Grid.from_map(house())
    radius, comfort = grid.mask(RADIUS), grid.mask(COMFORT)
    assert planner.sight(grid, radius, (0.0, 0.0), (1.2, 2.5)) and planner.sight(grid, comfort, (0.0, 0.0), (1.2, 2.5))  # across the room
    assert not planner.sight(grid, radius, (0.0, 0.0), (3.0, -0.8))  # through the wall
    assert planner.sight(grid, radius, (1.0, 1.5), (3.0, 1.5)) and not planner.sight(grid, comfort, (1.0, 1.5), (3.0, 1.5))  # through the door
    assert not planner.sight(grid, radius, (1.0, 1.2), (3.0, 1.2))  # through the door, but too near its side
    assert not planner.sight(grid, radius, (0.5, 2.0), (-0.5, 4.0))  # past the pillar, too near
    assert not planner.sight(grid, radius, (0.0, 0.0), (0.0, 9.0)) and not planner.sight(grid, radius, (-50.0, 0.0), (0.0, 0.0))  # off the map


# --- the search ---------------------------------------------------------------------


def a_mask(rows: list[str]) -> Mask:
    """A mask by hand: '.' allowed, '#' not."""
    ok = np.zeros((len(rows) + 2, len(rows[0]) + 2), dtype=bool)
    ok[1:-1, 1:-1] = np.array([[ch == "." for ch in row] for row in rows])
    return Mask(RADIUS, ok, ok.astype(np.int32), [0, int(ok.sum())], ok.shape[1], ok.tobytes())


def test_no_diagonal_step_past_a_blocked_cell():
    assert planner.search(a_mask([".#", "#."]), (0, 0), (1, 1)) is None  # between two blocked cells: never
    assert planner.search(a_mask(["..", "#."]), (0, 0), (1, 1)) == [(0, 0), (1, 0), (1, 1)]  # one blocked beside it: round the other
    assert planner.search(a_mask([".#", ".."]), (0, 0), (1, 1)) == [(0, 0), (0, 1), (1, 1)]
    assert planner.search(a_mask(["..", ".."]), (0, 0), (1, 1)) == [(0, 0), (1, 1)]
    assert planner.search(a_mask(["..", ".."]), (1, 0), (0, 1)) == [(1, 0), (0, 1)]
    assert planner.search(a_mask(["...", "###", "..."]), (0, 0), (2, 2)) is None  # no way
    assert planner.search(a_mask(["..."]), (1, 0), (1, 0)) == [(1, 0)]
    assert planner.search(a_mask(["..#"]), (0, 0), (2, 0)) is None and planner.search(a_mask(["..#"]), (0, 0), (7, 3)) is None  # a goal not allowed, or outside


def shortest(mask: Mask, start, goal) -> float:
    """The length of the shortest way in cells, by Dijkstra written out plainly, with the same steps."""
    best = {start: 0.0}
    todo = [(0.0, start)]
    while todo:
        d, (c, r) = heapq.heappop(todo)
        if (c, r) == goal:
            return d
        if d > best[(c, r)]:
            continue
        for dc in (-1, 0, 1):
            for dr in (-1, 0, 1):
                if (dc or dr) and mask.at(c + dc, r + dr) and (not (dc and dr) or (mask.at(c + dc, r) and mask.at(c, r + dr))):
                    nd = d + math.hypot(dc, dr)
                    if nd < best.get((c + dc, r + dr), math.inf):
                        best[(c + dc, r + dr)] = nd
                        heapq.heappush(todo, (nd, (c + dc, r + dr)))
    return math.inf


def test_the_search_finds_a_shortest_way_by_allowed_steps():
    rng = np.random.default_rng(3)
    tried = 0
    for _ in range(8):
        m = random_map(rng)
        grid = Grid.from_map(m)
        mask = grid.mask(RADIUS)
        rows, cols = np.nonzero(mask.area[1:-1, 1:-1] == mask.largest())
        for _ in range(6):
            i, j = rng.integers(0, len(rows), 2)
            start, goal = (int(cols[i]), int(rows[i])), (int(cols[j]), int(rows[j]))
            cells = planner.search(mask, start, goal)
            assert cells[0] == start and cells[-1] == goal
            length = 0.0
            for (c0, r0), (c1, r1) in zip(cells, cells[1:]):
                assert max(abs(c1 - c0), abs(r1 - r0)) == 1 and mask.at(c1, r1)  # one of the 8 neighbours, allowed
                assert mask.at(c0, r1) and mask.at(c1, r0)  # a diagonal step has both cells beside it allowed
                assert planner.sight(grid, mask, grid.centre(c0, r0), grid.centre(c1, r1))  # and each step is a line the check passes
                length += math.hypot(c1 - c0, r1 - r0)
            best = shortest(mask, start, goal)
            assert best - 1e-6 <= length <= best * planner.NUDGE + 1e-6  # the nudge towards the goal costs at most that
            tried += 1
    assert tried == 48


# --- the path ---------------------------------------------------------------------


def test_a_free_line_is_walked_straight_and_a_corner_is_walked_round():
    m = house()
    twin = Twin(m)
    start = (twin.pose.x, twin.pose.y)
    path = twin.goto(1.2, 2.5)
    assert path["points"] == [[round(start[0], 3), round(start[1], 3)], [1.2, 2.5]] and path["length_m"] == round(math.hypot(1.2 - start[0], 2.5 - start[1]), 2)
    twin.teleport(-1.2, 3.7, 0.0)
    path = twin.goto(-0.2, -0.7)  # to beside the cabinet: its corner is in the straight line's way
    points = twin.follower.points
    assert len(points) >= 3 and points[0] == (-1.2, 3.7) and points[-1] == (-0.2, -0.7)
    assert path["snapped"] is False and path["length_m"] == round(planner.length_of(points), 2) > round(math.hypot(1.0, 4.4), 2)
    assert_path_clear(m, points)
    # Shortened: no point can be left out, and it is not longer than the cells' way was.
    grid = Grid.from_map(m)
    mask = grid.mask(COMFORT)
    for a, c in zip(points, points[2:]):
        assert not planner.sight(grid, mask, a, c)
    cells = planner.search(mask, grid.cell(-1.2, 3.7), grid.cell(-0.2, -0.7))
    assert planner.length_of(points) <= planner.length_of([grid.centre(*cell) for cell in cells]) + 0.1


def test_comfort_first_then_the_radius():
    m = house()
    log = Log()
    twin = Twin(m, emit=log)
    twin.goto(1.2, 2.5)
    assert log.events[-1][0] == "twin.goto" and log.events[-1][1]["clearance"] == COMFORT
    assert_path_clear(m, twin.follower.points, COMFORT)
    twin.goto(4.0, 3.0)  # the door is 1 m wide: comfort needs 1.15 m, the robot 0.85 m
    assert log.events[-1][1]["clearance"] == RADIUS
    assert_path_clear(m, twin.follower.points)
    # It goes through the middle of the door: there the wall's ends are 0.40 m away on both sides, 4 cells of room.
    (ax, ay), (bx, by) = next((a, b) for a, b in zip(twin.follower.points, twin.follower.points[1:]) if a[0] < 2.05 <= b[0])
    assert 1.4 <= ay + (by - ay) * (2.05 - ax) / (bx - ax) <= 1.6
    # From a place too near a wall for comfort, the radius is used as well.
    twin.teleport(1.55, 3.0, 0.0)
    twin.goto(1.2, 2.5)
    assert log.events[-1][1]["clearance"] == RADIUS


def test_the_start_is_the_allowed_cell_nearest_to_the_origin_in_the_largest_area():
    twin = Twin(house())
    assert (abs(twin.pose.x), abs(twin.pose.y), twin.pose.yaw) == (pytest.approx(0.025), pytest.approx(0.025), params.START_YAW_RAD)
    assert twin.home == (twin.pose.x, twin.pose.y) and twin.mode == "idle" and twin.area == twin.mask.largest()
    # The origin in a wall: the nearest allowed cell, 0.40 m and half a cell from the wall's face.
    cells = np.ones((80, 80), dtype=np.uint8)
    cells[:, 38:42] = 2
    twin = Twin(a_map(cells, 0.05, (-2.0, -2.0)))
    assert abs(twin.pose.x) == pytest.approx(0.1 + 0.4 + 0.025) and abs(twin.pose.y) == pytest.approx(0.025)
    assert_clear(a_map(cells, 0.05, (-2.0, -2.0)), twin.pose.x, twin.pose.y)
    # The origin in the closet-sized area: the start is in the large one all the same.
    m = house()
    m["origin"] = [-2.0 - 4.95, -1.5 + 0.45, 0.0]  # the closet's middle is now (0, 0)
    twin = Twin(m)
    assert twin.area == twin.mask.largest() and math.hypot(twin.pose.x, twin.pose.y) > 1.0
    assert twin.mask.area_at(*twin.grid.cell(0.0, 0.0)) not in (0, twin.area)


# --- where a click may send the robot ----------------------------------------------------


def test_a_goal_on_free_floor_is_the_click_itself():
    twin = Twin(house())
    path = twin.goto(1.2345, 2.5678, id=7)
    assert path["t"] == "path" and path["id"] == 7 and path["snapped"] is False and path["goal"] == {"x": 1.234, "y": 2.568}
    assert twin.follower.points[-1] == (1.234, 2.568) and twin.goal == (1.234, 2.568) and twin.path_id == 7
    assert set(path) == {"t", "id", "points", "length_m", "eta_s", "snapped", "goal"}
    assert twin.goto(0.5, 0.5)["id"] == 1 and twin.goto(0.6, 0.5)["id"] == 2  # with no id given the twin counts its own


def test_a_goal_in_a_blocked_or_unseen_place_snaps_to_the_nearest_allowed_cell():
    m = house()
    twin = Twin(m)
    for x, y, why in [(2.05, 3.0, "in the wall"), (1.9, 3.0, "floor, too near the wall"), (0.15, 3.15, "in the pillar"), (4.95, 3.9, "not seen"), (-2.2, 2.0, "off the map")]:
        path = twin.goto(x, y)
        assert path["t"] == "path" and path["snapped"] is True, why
        gx, gy = path["goal"]["x"], path["goal"]["y"]
        assert 0 < math.hypot(gx - x, gy - y) <= params.SNAP_DISTANCE_M, why
        assert twin.mask.area_at(*twin.grid.cell(gx, gy)) == twin.area and (gx, gy) == pytest.approx(twin.grid.centre(*twin.grid.cell(gx, gy)), abs=1e-3), why
        assert_clear(m, *twin.follower.points[-1])
    # The nearest one: in the wall between the rooms, the side of the wall the click is nearer to.
    assert twin.goto(2.04, 3.02)["goal"] == {"x": 1.575, "y": 3.025} and twin.goto(2.06, 3.02)["goal"] == {"x": 2.525, "y": 3.025}


@pytest.mark.parametrize(
    "x,y,reason",
    [
        (-1.4, -0.4, "occupied"),  # the middle of the cabinet: no allowed cell within 0.75 m
        (5.8, 4.3, "unknown"),  # deep in the part nobody saw
        (4.95, -0.45, "unreachable"),  # floor in the closet: allowed, but there is no way in
        (10.0, 10.0, "out_of_map"),
        (-3.0, 0.0, "out_of_map"),
    ],
)
def test_each_reason_to_reject_a_goal(x, y, reason):
    log = Log()
    twin = Twin(house(), emit=log)
    answer = twin.goto(x, y, id=9)
    assert answer == {"t": "rejected", "id": 9, "reason": reason, "nearest": answer["nearest"]}
    near = answer["nearest"]  # the nearest place that would do, for the page to show
    assert twin.mask.area_at(*twin.grid.cell(near["x"], near["y"])) == twin.area and math.hypot(near["x"] - x, near["y"] - y) > params.SNAP_DISTANCE_M
    assert twin.follower is None and twin.outbox == [] and twin.mode == "idle"
    assert log.events == [("twin.rejected", {"what": "goto", "x": x, "y": y, "reason": reason})]


def test_no_map_and_no_free_cell():
    twin = Twin(None)
    assert twin.goto(1.0, 2.0, id=3) == {"t": "rejected", "id": 3, "reason": "no_map", "nearest": None}
    assert twin.teleport(1.0, 2.0, 0.0) == {"t": "rejected", "id": None, "reason": "no_map", "nearest": None}
    state = twin.state()
    assert state["mode"] == "idle" and state["pose"] == {"x": 0.0, "y": 0.0, "yaw": 0.0} and state["goal"] is None
    assert twin.walkable() == b"" and twin.stop() == {"t": "stopped", "reason": "operator"}
    run(twin, 1.0)
    assert twin.state()["pose"] == {"x": 0.0, "y": 0.0, "yaw": 0.0} and twin.state()["ts"] == 1.0
    # A map with nowhere to stand: a corridor 0.5 m wide.
    cells = np.zeros((40, 40), dtype=np.uint8)
    cells[15:25, :] = 1
    twin = Twin(a_map(cells, 0.05, (-1.0, -1.0)))
    assert twin.area == 0 and (twin.pose.x, twin.pose.y) == (0.0, 0.0)
    assert twin.goto(0.0, 0.0)["reason"] == "unreachable" and twin.goto(0.0, 0.9)["reason"] == "unreachable" and twin.goto(0.0, 0.0)["nearest"] is None
    assert twin.teleport(0.0, 0.0, 0.0)["reason"] == "unreachable" and twin.teleport(0.0, 0.9, 0.0)["reason"] == "unknown"
    run(twin, 1.0)
    assert set(twin.walkable()) == {0} and twin.mode == "idle"


def test_a_rejected_goal_leaves_the_walk_under_way_alone():
    twin = Twin(house())
    path = twin.goto(1.2, 2.5, id=1)
    now = run(twin, 2.0)
    twin.outbox.clear()
    points, pose = twin.follower.points, twin.pose
    assert twin.goto(-1.4, -0.4, id=2)["t"] == "rejected"
    assert twin.follower.points is points and twin.path is path and twin.path_id == 1 and twin.goal == (1.2, 2.5) and twin.pose == pose and twin.outbox == []
    run(twin, 30.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.2, 2.5), abs=1e-9) and twin.mode == "idle"


def test_a_new_goal_while_walking_plans_from_where_the_robot_is():
    m = house()
    log = Log()
    twin = Twin(m, emit=log)
    twin.goto(1.2, 2.5, id=1)
    now = run(twin, 6.0)
    assert twin.mode == "walking" and twin.odometer > 0.3
    here = (twin.pose.x, twin.pose.y)
    twin.outbox.clear()
    path = twin.goto(1.0, -0.9, id=2)
    assert twin.outbox == [{"t": "stopped", "reason": "replaced"}, path]  # in this order: the page keeps the new path
    assert twin.follower.points[0] == here and path["points"][0] == [round(here[0], 3), round(here[1], 3)] and path["id"] == 2
    assert twin.pose.x == here[0] and twin.path_id == 2 and twin.goal == (1.0, -0.9) and twin.mode == "turning"
    assert_path_clear(m, twin.follower.points)
    twin.outbox.clear()
    run(twin, 40.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.0, -0.9), abs=1e-9) and twin.outbox == [{"t": "stopped", "reason": "arrived"}]
    assert log.kinds() == ["twin.goto", "twin.goto", "twin.arrived"]  # the first goal was never reached, and nothing says it was


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "1", True, None, [1], 10**400, -(10**400), 1e308, -1e308, 1_000_001])
def test_a_goal_that_is_not_a_number_is_refused(bad):
    twin = Twin(house())
    for args in ((bad, 1.0), (1.0, bad)):
        with pytest.raises(ValueError, match="must be a number"):
            twin.goto(*args)
        with pytest.raises(ValueError, match="must be a number"):
            twin.teleport(*args, 0.0)
    with pytest.raises(ValueError, match="'yaw' must be a number"):
        twin.teleport(1.0, 1.0, bad)
    assert twin.follower is None and twin.outbox == []
