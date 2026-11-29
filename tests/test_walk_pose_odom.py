"""--walk-pose odom (nav/walk.py, nav/odom.py OdomWithView): the walk's position from the odometry, the phone's view ahead.

Measured on Cerber (2026-11-29), four 360 deg turns on the spot: the odometry closed within 1 deg and 5-13 cm; the
phone's ARKit position ended 1.1 to 10.9 m from its start. By hand the robot slid 17 cm in one turn, the odometry
said 5 cm: its position grows less certain with the angle turned (ASSUMED 0.05 m per 90 deg).
"""

import json
import math
import sys

import pytest
from test_nav_walk import Clock, Driver, Phone, plan, room, walking

from medbot.nav import odom as od
from medbot.nav import walk as wk
from medbot.nav.guard import Guard, GuardRules
from medbot.nav.phone import PhoneMount
from medbot.nav.pose import Pose2D, PoseSample


class Robot:
    """Feeds the real RobotOdom lines, as onboard/jetson_odom_reader.py sends them."""

    def __init__(self, clock):
        self.clock, self.n = clock, 0
        self.odom = od.RobotOdom(clock=clock)

    def at(self, x, y, yaw, z=0.32):
        self.n += 1
        self.odom.feed(json.dumps({"n": self.n, "x": x, "y": y, "z": z, "yaw": yaw}), self.clock())


HOME = Pose2D(1.0, 1.0, 0.0)


def an_odom_walk(rules=None, phone_at=HOME):
    clock = Clock()
    robot = Robot(clock)
    robot.at(0.0, 0.0, 0.0)
    robot.odom.set_alignment(1.0, 1.0, 0.0, clock())  # odometry (0, 0) is map (1, 1)
    log = []
    w = wk.RealWalk(Driver(), room(), None, robot.odom, rules or wk.WalkRules(allowed=True, pose="odom"), emit=lambda k, d: log.append((k, d)), clock=clock)
    w.source = Phone(clock, pose=phone_at)
    w.watch.source = w.source
    return w, clock, robot, log


def test_the_plan_starts_where_the_odometry_is_and_the_phone_only_warns():
    w, _clock, _robot, _log = an_odom_walk(phone_at=Pose2D(2.0, 1.0, 0.0))  # the phone 1.0 m off, as after a turn
    p = plan(w, 3.0, 2.0)
    assert p["path"][0] == [1.0, 1.0]
    assert w.warning.startswith("the phone and the odometry disagree by 1.00 m") and "the walk uses the odometry" in w.warning
    s = w.snapshot()
    assert s["pose_source"] == "odom" and s["warning"] == w.warning and s["odom_uncertainty_m"] == 0.0


def test_no_view_ahead_still_means_no_walk():
    w, _clock, _robot, _log = an_odom_walk()
    w.source.front = None
    with pytest.raises(wk.Refused, match="no reading ahead from the phone"):
        plan(w, 3.0, 2.0)


def test_an_unplaced_odometry_or_a_new_stand_up_refuses():
    w, _clock, robot, _log = an_odom_walk()
    robot.at(0.0, 0.0, 0.0, z=0.0)  # it lies down ...
    robot.at(0.0, 0.0, 0.0)  # ... and stands up: the odometry starts again, not placed
    with pytest.raises(wk.Refused, match=r"the odometry: .*not placed.*\(--walk-pose odom walks on it\)"):
        plan(w, 3.0, 2.0)


def test_a_stale_odometry_refuses():
    w, clock, _robot, _log = an_odom_walk()
    clock.now += 1.5
    w.source.at = None
    with pytest.raises(wk.Refused, match="the odometry"):
        plan(w, 3.0, 2.0)


def test_the_check_against_the_phone_is_a_warning_not_a_stop():
    w, clock, robot, log = an_odom_walk()
    walking(w, clock, None)
    w.owner_heard = 1e9
    w.cross = wk.CrossCheck(w.rules)
    assert w.check() is None
    clock.now += 0.1
    robot.at(0.0, 0.0, 0.0)
    w.source.pose = Pose2D(3.0, 1.0, 0.0)  # the phone's position runs off in a turn (seen: 10.9 m)
    assert w.check() is None and w.state == "walking"
    assert "the phone's position jumped" in w.warning and log[-1][0] == "walk.warning"


def test_the_position_grows_less_certain_with_the_angle_turned():
    w, clock, robot, _log = an_odom_walk()
    for deg in range(10, 370, 10):  # one turn on the spot
        clock.now += 0.05
        robot.at(0.0, 0.0, math.radians(deg))
    assert math.degrees(w.walker.turned_rad) == pytest.approx(360)  # every line counts, also with no walk reading them
    assert w.walker.uncertainty_m() == pytest.approx(0.2)  # 4 x 0.05 m
    assert w.walker.latest().sigma_m == pytest.approx(0.2)
    s = w.snapshot()
    assert s["odom_turned_deg"] == 360 and s["odom_uncertainty_m"] == 0.2


def test_after_too_much_turning_a_plan_is_refused_until_the_robot_is_placed_again():
    w, clock, robot, _log = an_odom_walk()
    for deg in range(10, 1010, 10):  # 1000 deg: 0.56 m, over gap_m (0.5)
        clock.now += 0.02
        robot.at(0.0, 0.0, math.radians(deg))
    with pytest.raises(wk.Refused, match=r"the odometry turned 1000 deg since it was placed: its position may be 0.56 m off.*place the robot again"):
        plan(w, 3.0, 2.0)
    robot.odom.set_alignment(1.0, 1.0, robot.odom.newest.yaw, clock())  # placed again: a new frame, from 0
    w.source.pose = Pose2D(1.0, 1.0, robot.odom.newest.yaw)
    assert plan(w, 3.0, 2.0)["length_m"] > 0 and w.walker.turned_rad == 0.0


def test_the_turns_of_a_path_widen_its_margin():
    assert wk.path_turn(0.0, [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)]) == pytest.approx(0.0)
    assert wk.path_turn(0.0, [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]) == pytest.approx(math.pi / 2)
    assert wk.path_turn(math.pi, [(0.0, 0.0), (1.0, 0.0)]) == pytest.approx(math.pi)  # it faces away: a half turn first
    stairs = [(0.05 * i, 0.05 * (i // 2)) for i in range(40)]  # a grid path's small steps are no turns
    assert wk.path_turn(math.atan2(1, 2), stairs) < 0.3
    w, _clock, _robot, _log = an_odom_walk()
    assert w._turn_margin(Pose2D(1.0, 1.0, math.pi), [(1.0, 1.0), (2.0, 1.0)]) == pytest.approx(0.1)  # 180 deg: 2 x 0.05 m
    phone_walk, _, _, _ = an_odom_walk(wk.WalkRules(allowed=True))  # --walk-pose phone
    assert phone_walk.walker is phone_walk.source
    assert phone_walk._turn_margin(Pose2D(1.0, 1.0, math.pi), [(1.0, 1.0), (2.0, 1.0)]) == 0.0


def test_the_guard_ages_the_report_from_when_the_phone_sent_it():
    g = Guard(GuardRules(), PhoneMount(), require=True)
    now = 100.0
    fresh = PoseSample(Pose2D(0, 0, 0), now, front_m=2.0, view_at=now - 0.1, view_ok=True)
    old = PoseSample(Pose2D(0, 0, 0), now, front_m=2.0, view_at=now - 0.9, view_ok=True)
    limited = PoseSample(Pose2D(0, 0, 0), now, front_m=2.0, view_at=now, view_ok=False)
    assert g._fresh(fresh, now)[0] == 2.0
    assert g._fresh(old, now)[0] is None and g._fresh(limited, now)[0] is None


def test_odom_with_view_gives_the_odometrys_pose_and_the_phones_report():
    clock = Clock()
    robot = Robot(clock)
    robot.at(0.5, 0.0, 0.0)
    robot.odom.set_alignment(1.0, 1.0, 0.0, clock())
    phone = Phone(clock, pose=Pose2D(9.0, 9.0, 1.0), front=2.5)
    phone.at = clock.now - 0.2
    s = od.OdomWithView(robot.odom, phone).latest()
    assert (s.pose.x, s.pose.y) == pytest.approx((1.0, 1.0)) and s.front_m == 2.5 and s.view_at == clock.now - 0.2 and s.view_ok
    phone.placed = False  # no phone: no report, the guard sees nothing ahead
    s = od.OdomWithView(robot.odom, phone).latest()
    assert s.front_m is None and s.ahead is None and s.view_ok is False


def _cli(monkeypatch, tmp_path, *args):
    from medbot import __main__ as cli

    served = []
    monkeypatch.setattr(sys, "argv", ["medbot", "--direct-insecure", "--host", "127.0.0.1", "--no-video", "--data-dir", str(tmp_path), *args])
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.append(app))
    cli.main()
    return served[0]


def test_walk_pose_is_phone_by_default_and_odom_needs_the_odometry(monkeypatch, tmp_path):
    assert _cli(monkeypatch, tmp_path, "--allow-walk").state.walk.rules.pose == "phone"
    with pytest.raises(SystemExit):
        _cli(monkeypatch, tmp_path / "b", "--allow-walk", "--walk-pose", "odom")
