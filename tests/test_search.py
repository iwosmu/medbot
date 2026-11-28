"""The search's pieces with no twin: where a seen person is (locate), the viewpoints (sweep), where to report from (ret)."""

import math

import numpy as np
import pytest

from medbot.search import locate, ret, sweep


class Box:
    def __init__(self, x0, y0, x1, y1, score=0.8):
        self.x0, self.y0, self.x1, self.y1, self.score = x0, y0, x1, y1, score


CAM = locate.Camera()
W, H = 900, 506


def foot_row(r: float) -> float:
    """The picture row where the floor is r metres ahead of a level camera."""
    return H / 2 + CAM.focal(W) * CAM.height_m / r


# --- locate -------------------------------------------------------------------------


def test_the_bearing_is_to_the_left_of_the_middle_and_the_foot_row_gives_the_range():
    assert locate.bearing(CAM, W / 2, W) == 0.0
    assert locate.bearing(CAM, 0, W) == pytest.approx(math.radians(45))  # the picture's left edge: half the 90 degrees
    assert locate.bearing(CAM, W, W) == pytest.approx(-math.radians(45))
    assert locate.foot_range(CAM, foot_row(2.0), W, H) == pytest.approx(2.0)
    assert locate.foot_range(CAM, H / 2, W, H) is None  # the horizon: no range


def test_a_person_straight_ahead_is_placed_ahead_of_the_camera_with_the_depth_reading_when_there_is_one():
    box = Box(W / 2 - 60, 200, W / 2 + 60, foot_row(2.0))
    s = locate.place((1.0, 1.0, math.pi / 2), box, (W, H), CAM)  # facing up the map
    assert s.how == "foot" and s.range_m == pytest.approx(2.0)
    assert (s.x, s.y) == pytest.approx((1.0, 1.0 + CAM.forward_m + 2.0))
    d = locate.place((1.0, 1.0, math.pi / 2), box, (W, H), CAM, front_m=2.1)
    assert d.how == "depth" and d.range_m == 2.1 and d.radius < s.radius
    # The depth reading is the middle of the picture's: a box far to the side does not take it.
    side = locate.place((1.0, 1.0, math.pi / 2), Box(20, 200, 140, foot_row(2.0)), (W, H), CAM, front_m=2.1)
    assert side.how == "foot"


def test_the_radius_grows_with_the_range_and_is_never_under_half_a_body():
    near = locate.place((0, 0, 0), Box(400, 200, 500, foot_row(1.5)), (W, H), CAM)
    far = locate.place((0, 0, 0), Box(430, 200, 470, foot_row(4.0)), (W, H), CAM)
    assert locate.BODY_M <= near.radius < far.radius
    assert locate.place((0, 0, 0), Box(430, 100, 470, H / 2 - 5), (W, H), CAM) is None  # above the horizon, no depth: no place
    cut = locate.place((0, 0, 0), Box(300, 300, 600, H - 1), (W, H), CAM)  # the feet below the picture: nearer than the bottom row
    assert cut.how == "cut" and cut.range_m < locate.foot_range(CAM, H - 1, W, H)


def test_one_person_seen_in_many_pictures_is_one_find_confirmed_once():
    finds = locate.Finds()
    s = lambda x, y, r, how="foot": locate.Sighting(x, y, r, 2.0, 0.0, how)  # noqa: E731
    f1, c1 = finds.add(s(2.0, 1.0, 1.0))
    f2, c2 = finds.add(s(2.3, 1.1, 0.8))
    f3, c3 = finds.add(s(2.1, 0.9, 0.6, "depth"))
    other, _ = finds.add(s(6.0, 1.0, 0.7))  # far from the first: another person
    assert f1 is f2 is f3 and other is not f1 and len(finds.items) == 2
    assert (c1, c2, c3) == (False, False, True)  # confirmed by the third, and only then
    assert f3.seen == 3 and f3.radius == 0.6 and f3.how == "depth"  # the radius is the best single one's, not less
    assert 2.0 < f3.x < 2.3 and finds.confirmed() == [f1]
    assert f3.as_dict()["how"] == "depth"


# --- sweep --------------------------------------------------------------------------


def room(walls=True):
    """A 6 x 4 m room in 10 cm cells, origin (0, 0), with a wall across most of it at x = 3 when asked."""
    res = 0.1
    opaque = np.zeros((40, 60), dtype=bool)
    opaque[0, :] = opaque[-1, :] = opaque[:, 0] = opaque[:, -1] = True
    if walls:
        opaque[0:32, 30] = True  # a wall from the top down to y = 0.8: the way round is at the bottom
    floor = ~opaque
    stand = floor.copy()
    for _ in range(3):  # 30 cm from what is in the way
        s = stand.copy()
        s[1:, :] &= stand[:-1, :]
        s[:-1, :] &= stand[1:, :]
        s[:, 1:] &= stand[:, :-1]
        s[:, :-1] &= stand[:, 1:]
        stand = s
    return stand, floor, opaque, res, (0.0, 0.0)


def test_nothing_is_seen_through_a_wall():
    stand, floor, opaque, res, origin = room()
    seen = sweep.visible(opaque, res, origin, (1.5, 2.0), see_m=6.0)
    assert seen[20, 20]  # the near side, y = 1.95, x = 2.05
    assert not seen[10, 45]  # behind the wall, at the top: x = 4.55, y = 2.95
    far = sweep.visible(opaque, res, origin, (1.5, 2.0), see_m=1.0)
    assert not far[20, 28]  # beyond reach: 1.35 m


def test_the_viewpoints_see_the_floor_on_both_sides_of_the_wall():
    stand, floor, opaque, res, origin = room()
    plan = sweep.plan(stand, floor, opaque, res, origin, start=(1.0, 2.0))
    assert plan.covered >= sweep.COVER and 2 <= len(plan.points) <= 6
    xs = [x for x, _ in plan.points]
    assert min(xs) < 3.0 < max(xs)  # it must go round the wall
    assert all(stand[int(round((4.0 - y) / res - 0.5)), int(round(x / res - 0.5))] for x, y in plan.points)  # each on a place it may stand
    # Nearest first: the first viewpoint is the nearest one to the start.
    assert plan.points[0] == min(plan.points, key=lambda p: math.dist(p, (1.0, 2.0)))


def test_an_open_room_needs_fewer_viewpoints_than_one_cut_by_a_wall():
    open_plan = sweep.plan(*room(walls=False), start=(1.0, 2.0))
    cut_plan = sweep.plan(*room(walls=True), start=(1.0, 2.0))
    assert len(open_plan.points) < len(cut_plan.points)


# --- ret: where to report from ------------------------------------------------------


def corridor():
    """A strip 10 m long, 1 m wide, in 10 cm cells: x from 0 to 10, the start at its left end."""
    res = 0.1
    stand = np.ones((10, 100), dtype=bool)
    xy_of = lambda r, c: ((c + 0.5) * res, (9 - r + 0.5) * res)  # noqa: E731
    return stand, res, xy_of


def test_the_walk_distance_goes_round_what_is_in_the_way():
    stand = np.ones((5, 5), dtype=bool)
    stand[0:4, 2] = False  # a wall with a gap at the bottom row
    d = ret.walk_distances(stand, (0, 0), 1.0)
    assert d[0, 4] > 4.0  # not straight across: down, through the gap, and up
    assert np.isinf(ret.walk_distances(stand, (0, 2), 1.0)).all()  # from a cell it may not stand on: nowhere


def test_it_reports_from_the_nearest_place_with_signal_or_from_the_start():
    stand, res, xy_of = corridor()
    # The access point is at the left end: the signal falls along the corridor.
    dbm = lambda x, y: -40 - 6 * x  # noqa: E731  -70 at x = 5
    to = ret.report_point(stand, (5, 89), (0.5, 0.5), res, xy_of, dbm)  # found at x = 8.95
    assert to["why"] == "signal" and to["x"] == pytest.approx(4.95, abs=0.26) and to["dbm"] >= ret.REPORT_DBM
    assert to["metres"] == pytest.approx(4.0, abs=0.3)
    here = ret.report_point(stand, (5, 20), (0.5, 0.5), res, xy_of, dbm)  # found where the signal is good: it reports there
    assert here["why"] == "signal" and here["metres"] == 0.0
    good = ret.report_point(stand, (5, 89), (0.5, 0.5), res, xy_of, lambda x, y: -50)
    assert good["why"] == "start" and good["because"] == "good everywhere" and (good["x"], good["y"]) == (0.5, 0.5)
    none = ret.report_point(stand, (5, 89), (0.5, 0.5), res, xy_of, lambda x, y: -90)
    assert none["why"] == "start" and none["because"] == "good nowhere"
