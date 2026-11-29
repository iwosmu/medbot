"""Real walks from the panel (nav/walk.py): the rules, the check against the odometry, the routes.

The end-to-end runs (medbot itself, the stand-in robot, the routes and the socket) are at the end:
nav.bench_walk's cases arrive, diverge, short, jump and off.
"""

import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from medbot.app import create_app
from medbot.lite3 import Lite3Link
from medbot.nav import walk as wk
from medbot.nav.floor import FloorMap
from medbot.nav.follower import Outcome
from medbot.nav.pose import MapAnchor, Pose2D, PoseSample
from test_drive import FakeCerber

ROOT = Path(__file__).resolve().parents[1]
RECORDING = ROOT / "tests" / "fixtures" / "walk-2026-11-28-pose-cut.jsonl"
BASE = "http://127.0.0.1:8000"


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Phone:
    """Stands in for nav.phone.PlacedPhone."""

    name, max_age_s = "test phone", 0.5

    def __init__(self, clock, pose=Pose2D(1.0, 1.0, 0.0), ok=True, front=5.0, quality="normal"):
        self.clock, self.pose, self.ok, self.front, self.quality = clock, pose, ok, front, quality
        self.why_not, self.at, self.placed = None, None, True

    def latest(self):
        if not self.placed:
            self.why_not = 'the phone is not placed on the map: press "The phone is here"'
            return None
        at = self.clock() if self.at is None else self.at
        return PoseSample(self.pose, at, ok=self.ok, quality=self.quality, frame="map", front_m=self.front)

    def anchor(self):
        return MapAnchor(Pose2D(0, 0, 0), Pose2D(0, 0, 0), "map")


class Odom:
    """Stands in for nav.odom.RobotOdom: placed and fresh at a map position."""

    def __init__(self, clock, xy=(1.0, 1.0)):
        self.clock, self.xy, self.fresh = clock, xy, True

    def state(self, now):
        return "fresh" if self.fresh else "stale"

    def map_pose(self):
        return None if self.xy is None else (*self.xy, 0.0)

    def why_not(self, now):
        return None if self.fresh else "no odometry for 2.0 s"


class Driver:
    moving = auto = False

    def stop(self):
        return True


def room(w=6.0, h=4.0, res=0.05) -> FloorMap:
    """Open floor, w x h metres, its edge a wall."""
    floor = np.ones((round(h / res), round(w / res)), dtype=bool)
    return FloorMap(floor, np.zeros_like(floor), res, (0.0, 0.0), "test room")


def a_walk(rules=wk.WalkRules(allowed=True), **kw):
    clock = Clock()
    log = []
    w = wk.RealWalk(Driver(), room(), None, None, rules, emit=lambda k, d: log.append((k, d)), clock=clock)
    w.source = kw.get("phone") or Phone(clock)
    w.odom = kw.get("odom")
    return w, clock, log


def plan(w, x, y):
    return asyncio.run(w.make_plan(x, y))


# --- the check against the odometry -----------------------------------------------


def test_the_check_counts_from_the_walks_start_not_from_the_placement():
    """Changed 2026-11-29. The gap used to be absolute, since the placement: on Cerber the drift of earlier walks,
    turns and teleop had used the whole 0.5 m, and a walk ended after 0.22 m ("disagree by 0.50 m"). Now how far
    apart the two are at the first check is the zero."""
    c = wk.CrossCheck(wk.WalkRules())
    for i in range(10):  # 0.45 m apart from the start (drift since the placement), walking together
        assert c.add((i * 0.1, 0.0), (i * 0.1, 0.45), i * 0.33) is None
    r = c.report()
    assert r["start_gap_m"] == 0.45 and r["gap_m"] == 0.0 and r["phone_m"] == pytest.approx(0.9) and r["odom_m"] == pytest.approx(0.9)


def test_the_allowed_gap_grows_with_the_walk_and_a_drift_beyond_it_stops():
    """A heading that drifts apart: the gap grows faster than 0.5 m + 35 % of the distance walked, and stops the walk."""
    c = wk.CrossCheck(wk.WalkRules())
    why, t = None, 0.0
    for i in range(1, 200):  # 2 cm steps; the odometry walks 40 deg off the phone's line
        s = i * 0.02
        t += 0.067  # 0.3 m/s
        why = c.add((s, 0.0), (s * math.cos(math.radians(40)), s * math.sin(math.radians(40))), t)
        if why:
            break
    # gap = 2 sin(20 deg) s = 0.684 s, limit = 0.5 + 0.35 s: they meet at s = 1.50 m
    assert why.startswith("since the walk's start the phone and the odometry drifted ") and "0.50 m and 35% of the 1.5" in why
    assert 1.48 <= c.phone_m <= 1.52 and c.gap_m > c.limit_m


def test_a_scale_of_30_percent_short_is_no_drift():
    """On Cerber (2026-11-29) the odometry read about 30 % short of the phone. The same walk, read at two scales:
    over 5 m the gap reaches 1.5 m, under its limit (0.5 m + 35 % of 5 m = 2.25 m); the ratio rule (half) stays quiet too."""
    c = wk.CrossCheck(wk.WalkRules())
    for i in range(1, 251):
        assert c.add((i * 0.02, 0.0), (i * 0.014, 0.0), i * 0.067) is None
    r = c.report()
    assert r["gap_m"] == pytest.approx(1.5, abs=0.02) and r["limit_m"] == pytest.approx(2.25, abs=0.01) and r["odom_of_phone"] == pytest.approx(0.7, abs=0.01)
    assert r["straight"] == {"phone_m": pytest.approx(4.98), "odom_m": pytest.approx(3.49)}  # from the first check, 2 cm in


def test_a_jump_of_the_phones_position_stops_the_walk():
    """What the absolute gap was really for: a relocalisation moves the phone's position at once, the odometry does not."""
    c = wk.CrossCheck(wk.WalkRules())
    for i in range(10):
        assert c.add((i * 0.03, 0.0), (i * 0.03, 0.0), i * 0.1) is None
    why = c.add((0.30, 0.25), (0.30, 0.0), 1.0)  # 0.25 m sideways in 0.1 s: 0.15 + 0.6 x 0.1 = 0.21 m is all a walk explains
    assert why.startswith("the phone's position jumped: the phone and the odometry moved 0.25 m apart in 0.1 s") and "(0.21 m)" in why


def test_the_same_change_slowly_or_from_a_late_phone_is_no_jump():
    """The phone's poses come 0.2-0.3 s late through a relay, sometimes in bursts: the odometry walks on, then the phone
    catches up at once. That changes the gap by at most what the robot walked meanwhile: no jump."""
    c = wk.CrossCheck(wk.WalkRules())
    t, phone, odom = 0.0, 0.0, 0.0
    for i in range(30):
        t += 0.1
        odom += 0.03  # 0.3 m/s
        if i % 4 == 3:
            phone = odom  # a burst: 0.4 s of poses at once
        assert c.add((phone, 0.0), (odom, 0.0), t) is None
    c = wk.CrossCheck(wk.WalkRules())
    for i in range(30):  # the same 0.25 m sideways, over 3 s: a drift, not a jump (and under the drift limit)
        assert c.add((i * 0.02, i * 0.25 / 29), (i * 0.02, 0.0), i * 0.1) is None


def test_the_check_stops_when_one_walks_less_than_half_of_the_other_over_a_metre():
    """The odometry walks on the spot (back and forth by 10 cm) while the phone walks a metre: close together, but not the same walk."""
    c = wk.CrossCheck(wk.WalkRules(gap_m=5.0))
    why = None
    for i in range(1, 60):
        why = c.add((i * 0.03, 0.0), (0.1 * (i % 2), 0.0))
        if why:
            break
    assert why is not None and why.startswith("over the last 1.") and "the phone says the robot walked" in why
    assert c.gap_m < 5.0


def replay(path, rules):
    """CrossCheck over a recording of a real walk: (when it stopped, why) or (None, None), and the largest gap."""
    c, worst = wk.CrossCheck(rules), 0.0
    for r in (json.loads(line) for line in path.read_text().splitlines()):
        p, o = r["phone"]["pose"], r["robot"]["pose"]
        if p and o and r["phone"]["state"] == "ok" and r["robot"]["state"] == "fresh":
            why = c.add((p["x"], p["y"]), (o["x"], o["y"]), r["t"])
            worst = max(worst, c.gap_m)
            if why:
                return r["t"], why, worst, c
    return None, None, worst, c


def test_on_the_real_walk_of_2026_11_28_the_scale_gap_no_longer_stops_it():
    """Changed 2026-11-29. The walk out and back with the phone on the robot, both placed: the gap reached 0.55 m on the
    way out and the fixed 0.5 m stopped it at about 23 s. That gap was the two scales (the phone 16 % short of the
    odometry there), not a fault: with the limit that grows with the walk (0.5 m + 35 % of the distance walked) it passes.
    With no growing part it still stops where it did."""
    assert "192.168" not in RECORDING.read_text()  # no address in the fixture
    t, why, worst, c = replay(RECORDING, wk.WalkRules())
    assert why is None and 0.55 < worst < 0.6 and c.report()["odom_of_phone"] == pytest.approx(1.24, abs=0.01)
    t, why, worst, _ = replay(RECORDING, wk.WalkRules(gap_per_m=0.0))
    assert 20 < t < 26 and why.startswith("since the walk's start the phone and the odometry drifted 0.5")


def test_on_the_real_walk_of_2026_11_29_the_check_from_the_start_stays_quiet():
    """Cerber, 2026-11-29, a walk of about 0.9 m, 4 lines a second from the panel's state (numbers only, from the session
    log). The gap from the start reached 0.29 m with 0.96 m walked by the phone and 0.56 m by the odometry; no jump."""
    fixture = ROOT / "tests" / "fixtures" / "walk-2026-11-29-cerber.jsonl"
    text = fixture.read_text()
    assert "100." not in text and "192.168" not in text and "session" not in text  # numbers only, no address
    t, why, worst, c = replay(fixture, wk.WalkRules())
    assert why is None and 0.25 < worst < 0.32 and c.report()["limit_m"] > 0.8


# --- the margin that grows with the walk -----------------------------------------------


def test_the_margin_grows_with_the_distance_walked():
    floor = room()
    near = [(0.5 + 0.1 * i, 2.0) for i in range(11)]  # 1 m along the middle of the room
    assert wk.tight_spot(floor, near, 0.46, 0.25) is None
    far = [(0.6 + 0.1 * i, 2.0) for i in range(48)] + [(5.3, 2.0 + 0.1 * i) for i in range(1, 12)]  # 4.7 m, then 1.1 m toward the north wall
    at, room_m, need = wk.tight_spot(floor, far, 0.46, 0.25)
    assert 3.5 < at < 6.0 and room_m < need  # the east wall comes first: 1.4 m of room 4 m into the walk, 1.46 m needed and need == pytest.approx(0.46 + 0.25 * at)


# --- plan and start: what is refused --------------------------------------------------


def test_a_turn_on_the_spot_has_the_refusals_of_a_start():
    w, _, log = a_walk(wk.WalkRules())
    with pytest.raises(wk.Refused, match="--allow-walk"):
        w.turn(0.0, "page")
    assert log[-1] == ("walk.refused", {"turn": True, "reason": log[-1][1]["reason"], "source": "real"})
    w, _, log = a_walk()
    with pytest.raises(wk.Refused, match="must be a number"):
        w.turn(math.nan, "page")
    w.source.front = None
    with pytest.raises(wk.Refused, match="without a depth reading"):
        w.turn(0.0, "page")
    blind, _, _ = a_walk(wk.WalkRules(allowed=True, need_front=False))  # --walk-no-front: the operator's choice
    blind.source.front = None
    blind._depth()  # not refused
    free, _, _ = a_walk(wk.WalkRules(allowed=True, need_front=False, free=True, margin_per_m=0.0))  # --walk-free
    free._stop_distance(5.0)  # a slow link is not a refusal
    free._turned_too_much()
    assert free.snapshot()["rules"]["free"] is True and blind.snapshot()["rules"]["free"] is False
    assert blind.snapshot()["rules"]["need_front"] is False and blind.watch.guard(require=False).require is False
    w.source.front = 5.0
    w.driver.moving = True
    with pytest.raises(wk.Refused, match="Drive page"):
        w.turn(0.0, "page")
    assert w.state == "idle" and w.follower is None  # nothing moved


def test_off_by_default_and_says_how_to_switch_it_on():
    w, _, log = a_walk(wk.WalkRules())
    with pytest.raises(wk.Refused, match="--allow-walk"):
        plan(w, 3.0, 2.0)
    assert log[-1][0] == "walk.refused" and log[-1][1]["source"] == "real"
    assert w.snapshot()["allowed"] is False and "--allow-walk" in w.snapshot()["why_off"]


@pytest.mark.parametrize(
    "spoil, says",
    [
        (lambda w, c: setattr(w.source, "placed", False), "not placed"),
        (lambda w, c: setattr(w.source, "at", c.now - 0.8), "0.8 s old"),
        (lambda w, c: (setattr(w.source, "ok", False), setattr(w.source, "quality", "limited:insufficient_features")), "tracking is limited"),
        (lambda w, c: setattr(w.source, "front", None), "no reading ahead from the phone"),
        (lambda w, c: setattr(w, "odom", Odom(c, (1.0, 1.7))), "disagree by 0.70 m"),
    ],
)
def test_a_plan_is_refused_with_the_reason(spoil, says):
    w, clock, log = a_walk()
    spoil(w, clock)
    with pytest.raises(wk.Refused, match=says):
        plan(w, 3.0, 2.0)
    assert w.state == "idle" and w.plan is None and log[-1][0] == "walk.refused"


@pytest.mark.parametrize(
    "goal, says",
    [
        ((5.8, 2.0), "goal blocked"),  # 0.2 m from the wall: no room for the robot
        ((3.0, 9.0), "goal off the map"),
        ((5.2, 3.0), "the path passes"),  # 4.4 m away, 1 m from the walls: the growing margin
    ],
)
def test_a_goal_without_room_is_refused(goal, says):
    w, _, _ = a_walk()
    with pytest.raises(wk.Refused, match=says):
        plan(w, *goal)


@pytest.mark.parametrize("goal", [(5.8, 2.0), (3.0, 9.0), (5.2, 3.0)])
def test_with_walk_free_a_goal_the_map_refuses_gets_a_straight_line(goal):
    # --walk-free: the operator sees the floor, the map may not. No plan on the map is no refusal.
    w, _, _ = a_walk(wk.WalkRules(allowed=True, need_front=False, free=True, margin_per_m=0.0, max_plan_m=50.0))
    made = plan(w, *goal)
    start = (made["start"]["x"], made["start"]["y"])
    assert made["path"][0] == pytest.approx(start, abs=0.01) and made["path"][-1] == pytest.approx(goal, abs=0.01)
    if goal != (5.2, 3.0):  # that one the planner makes itself: only the room along it is not checked
        assert made["direct"]
        assert made["length_m"] == pytest.approx(math.dist(start, goal), abs=0.02)
    assert w.state == "planned"


def test_with_walk_free_a_start_the_map_calls_blocked_is_no_refusal():
    clock = Clock()
    phone = Phone(clock)
    w, _, _ = a_walk(wk.WalkRules(allowed=True, need_front=False, free=True, margin_per_m=0.0, max_plan_m=50.0), phone=phone)
    w.floor.floor[:, :] = False  # a map that calls every cell a wall
    w.floor.occupied[:, :] = True
    made = plan(w, 3.0, 2.0)
    assert made["direct"].startswith(("start blocked", "goal blocked")) and len(made["path"]) > 2


def test_a_refused_click_drops_the_plan_before_it():
    # "Walk here" must never walk to a goal the operator clicked before.
    w, _, _ = a_walk()
    plan(w, 3.0, 2.0)
    with pytest.raises(wk.Refused, match="goal blocked"):
        plan(w, 5.8, 2.0)
    assert w.plan is None and w.state == "idle"


def test_a_path_longer_than_the_cap_is_refused():
    w, _, _ = a_walk(wk.WalkRules(allowed=True, max_plan_m=1.5, margin_per_m=0.0))
    with pytest.raises(wk.Refused, match="longer than the 1.5 m"):
        plan(w, 3.0, 2.0)


def test_a_plan_says_where_and_how_far_and_is_logged_as_real():
    w, _, log = a_walk()
    p = plan(w, 3.0, 2.0)
    assert p["id"] == 1 and p["length_m"] == pytest.approx(math.dist((1.0, 1.0), (3.0, 2.0)), abs=0.05)
    assert p["path"][0] == [1.0, 1.0] and p["path"][-1] == [3.0, 2.0]
    assert log[-1] == ("walk.planned", {"id": 1, "x": 3.0, "y": 2.0, "length_m": p["length_m"], "source": "real"})
    assert w.snapshot()["state"] == "planned" and w.snapshot()["plan"]["goal"] == {"x": 3.0, "y": 2.0}


def test_tight_spot_checks_the_first_point_too():
    """Aikido 1241658537: the robot stands at the path's first point when the follower starts."""
    floor = room()
    path = [(0.1, 2.0)] + [(0.6 + 0.1 * i, 2.0) for i in range(10)]  # starts 0.1 m from the west wall
    at, room_m, need = wk.tight_spot(floor, path, 0.46, 0.0)
    assert at == 0.0 and room_m < need
    assert wk.tight_spot(floor, path[1:], 0.46, 0.0) is None


def test_a_start_checks_the_whole_stored_path_before_the_follower():
    """The follower sends commands only along a path checked at the start, from its first point on."""
    w, clock, log = a_walk()
    plan(w, 3.0, 2.0)
    w.driver = Driver()
    w.source.at = None
    w.plan["path"][0] = [0.1, 2.0]  # its first point now 0.1 m from the wall
    with pytest.raises(wk.Refused, match="the plan's path passes"):
        w.start(1, object())
    assert w.state == "planned" and w.follower is None and log[-1][0] == "walk.refused"


@pytest.mark.parametrize(
    "spoil, says",
    [
        (lambda w, c: w.plan.update(id=99), "that plan is gone"),
        (lambda w, c: setattr(c, "now", c.now + 61), "s old: click the goal again"),
        (lambda w, c: setattr(w.source, "pose", Pose2D(1.4, 1.0, 0.0)), "0.40 m from where the plan starts"),
        (lambda w, c: setattr(w.driver, "moving", True), "Drive page"),
        (lambda w, c: setattr(w.source, "front", None), "no reading ahead from the phone"),
    ],
)
def test_a_start_is_refused_with_the_reason(spoil, says):
    w, clock, log = a_walk()
    plan(w, 3.0, 2.0)
    w.driver = Driver()
    spoil(w, clock)
    w.source.at = None
    with pytest.raises(wk.Refused, match=says):
        w.start(1, object())
    assert w.state == "planned" and log[-1][0] == "walk.refused"


# --- while it walks: the checks the follower cannot make ----------------------------------


def walking(w, clock, owner):
    w.owner, w.owner_heard, w._front_at, w.state = owner, clock.now, clock.now, "walking"


def test_a_page_that_says_nothing_for_3_s_ends_the_walk():
    w, clock, _ = a_walk()
    me = object()
    walking(w, clock, me)
    clock.now += 2.0
    w.heard(me)
    w.heard(object())  # another page's ping does not count
    clock.now += 2.9
    assert w.check() is None
    clock.now += 0.2
    assert w.check() == ("the page that started the walk said nothing for 3 s", Outcome.CANCELLED)


def test_a_missing_depth_reading_holds_the_walk_then_stops_it_after_hold_s():
    """Changed 2026-11-29: a gap of up to --walk-hold-s (2.5 s) holds the walk (the follower stands); a longer one ends it."""
    w, clock, _ = a_walk()
    walking(w, clock, None)
    w.owner_heard = 1e9
    w.source.front = None
    clock.now += 2.4
    assert w.check() is None
    clock.now += 0.2
    why, outcome = w.check()
    assert "no reading ahead from the phone, for 2.5 s" in why and outcome == Outcome.BLOCKED


def test_with_no_hold_a_missing_depth_reading_for_a_second_stops_the_walk():
    w, clock, _ = a_walk(wk.WalkRules(allowed=True, hold_s=0.0))
    walking(w, clock, None)
    w.owner_heard = 1e9
    w.source.front = None
    clock.now += 0.9
    assert w.check() is None
    clock.now += 0.2
    why, outcome = w.check()
    assert "no reading ahead from the phone, for 1.0 s" in why and outcome == Outcome.BLOCKED


def test_the_odometry_stopping_mid_walk_stops_the_walk():
    w, clock, _ = a_walk(odom=None)
    w.odom = Odom(clock)
    walking(w, clock, None)
    w.owner_heard = 1e9
    w.cross = wk.CrossCheck(w.rules)
    assert w.check() is None
    w.odom.fresh = False
    why, outcome = w.check()
    assert why.startswith("the odometry stopped (no odometry for 2.0 s)") and outcome == Outcome.LOST_POSE


class PlacedOdom(Odom):
    """Stands in for nav.odom.RobotOdom with a placement: place_from_phone() puts it where the phone is."""

    def __init__(self, clock, xy=(1.0, 1.0), scale=1.0):
        super().__init__(clock, xy)
        self.alignment, self.scale, self.placed, self.standing = "placed", scale, [], True

    def place_from_phone(self, tracker, now):
        if not self.standing:
            raise RuntimeError("the robot is lying: its odometry starts again when it stands up, so place it after that")
        self.xy = (tracker.pose.x, tracker.pose.y)
        self.placed.append(now)


class Done:
    """Stands in for the follower: the walk has already ended."""

    def __init__(self, pose, outcome="arrived", reason="arrived"):
        self.pose, self.outcome, self.reason = pose, outcome, reason

    async def run(self):
        from types import SimpleNamespace

        return SimpleNamespace(outcome=Outcome(self.outcome), reason=self.reason, seconds=7.0, believed_m=2.0)

    def halt(self, why, outcome):
        pass


def a_walk_that_went(w, clock, phone_to, odom_to, steps=100):
    """The walk from (1, 1): the phone and the odometry each walk straight to their end, checked as they go."""
    me = object()
    walking(w, clock, me)
    w.cross = wk.CrossCheck(w.rules)
    (px, py), (ox, oy) = (w.source.pose.x, w.source.pose.y), w.odom.xy
    for i in range(steps + 1):
        f = i / steps
        w.source.pose = Pose2D(px + (phone_to[0] - px) * f, py + (phone_to[1] - py) * f, 0.0)
        w.odom.xy = (ox + (odom_to[0] - ox) * f, oy + (odom_to[1] - oy) * f)
        clock.now += 0.067
        w.owner_heard = w._front_at = clock.now
        why = w.check()
        if why:
            return why
    return None


def end(w, plan_id=1, outcome="arrived", reason="arrived"):
    from types import SimpleNamespace

    w.follower = Done(w.source.pose, outcome, reason)
    w.owner_heard = 1e9
    asyncio.run(w._run({"id": plan_id, "goal": {"x": w.source.pose.x, "y": w.source.pose.y}}))
    return SimpleNamespace(result=w.result)


def a_walk_with_placed_odometry():
    w, clock, log = a_walk()
    w.odom = PlacedOdom(clock)
    w.phone = type("P", (), {"tracker": w.source})()  # place_from_phone reads tracker.pose
    return w, clock, log


def test_after_a_walk_the_odometry_is_placed_from_the_phone_again_and_the_scale_is_said():
    """The odometry read 30 % short: 0.6 m apart at the end. Placed again from the phone, the next plan is not refused.
    A straight walk over 1.5 m says the odometry's scale against the phone's, and does not apply it."""
    w, clock, log = a_walk_with_placed_odometry()
    assert a_walk_that_went(w, clock, (3.0, 1.0), (2.4, 1.0)) is None
    with pytest.raises(wk.Refused, match="disagree by 0.60 m"):
        w._gap(w.source.pose)  # without the new placement the next plan would be refused
    end(w)
    kinds = [k for k, _ in log]
    assert kinds[-3:] == ["walk.ended", "walk.odom_scale", "walk.odom_placed"]
    check = dict(log)["walk.ended"]["check"]
    assert check["phone_m"] == pytest.approx(2.0, abs=0.02) and check["odom_m"] == pytest.approx(1.4, abs=0.02) and check["gap_m"] == pytest.approx(0.6, abs=0.01)
    scale = dict(log)["walk.odom_scale"]
    assert scale["percent"] == 70 and scale["suggest"] == pytest.approx(1.43, abs=0.01) and scale["scale"] == 1.0
    assert dict(log)["walk.odom_placed"]["gap_m"] == 0.6 and w.odom.xy == (3.0, 1.0)
    assert plan(w, 4.5, 2.0)["length_m"] > 0  # the next plan is not refused


def test_a_jump_while_standing_is_seen_at_the_next_plan_against_the_new_placement():
    w, clock, log = a_walk_with_placed_odometry()
    a_walk_that_went(w, clock, (3.0, 1.0), (2.4, 1.0))
    end(w)
    w.source.pose = Pose2D(3.0, 1.6, 0.0)  # the phone relocalises while the robot stands
    with pytest.raises(wk.Refused, match="disagree by 0.60 m"):
        plan(w, 4.5, 2.0)


def test_after_the_check_stopped_a_walk_the_odometry_is_kept_where_it_was():
    """A drift, a jump or the ratio: the operator decides which one to believe, so nothing is placed by itself."""
    w, clock, log = a_walk_with_placed_odometry()
    why, outcome = a_walk_that_went(w, clock, (2.0, 2.0), (1.0, 1.0), steps=10)  # the phone moves, the odometry stands
    assert outcome == Outcome.LOST_POSE
    end(w, outcome="lost pose", reason=why)
    assert [k for k, _ in log][-1] == "walk.odom_kept" and w.odom.placed == [] and w.odom.xy == (1.0, 1.0)
    assert "place the robot again" in dict(log)["walk.odom_kept"]["reason"]


def test_a_robot_lying_after_the_walk_keeps_its_odometry_and_says_why():
    w, clock, log = a_walk_with_placed_odometry()
    a_walk_that_went(w, clock, (2.0, 1.0), (1.8, 1.0))
    w.odom.standing = False
    end(w)
    assert dict(log)["walk.odom_kept"]["reason"].startswith("the robot is lying") and w.odom.placed == []


def test_the_walks_check_block_says_what_each_walked_the_gap_and_its_limit():
    w, clock, log = a_walk_with_placed_odometry()
    a_walk_that_went(w, clock, (2.0, 1.0), (1.8, 1.0))
    c = w.snapshot()["check"]
    assert c["phone_m"] == pytest.approx(1.0, abs=0.02) and c["odom_m"] == pytest.approx(0.8, abs=0.02) and c["gap_m"] == pytest.approx(0.2, abs=0.01)
    assert c["limit_m"] == pytest.approx(0.85, abs=0.01) and c["start_gap_m"] == 0.0 and c["odom_of_phone"] == pytest.approx(0.8, abs=0.02)
    assert w.snapshot()["rules"]["gap_per_m"] == 0.35


# --- the routes --------------------------------------------------------------------------


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def test_without_allow_walk_the_routes_refuse_and_say_how(cerber, tmp_path):
    app = create_app(Lite3Link("127.0.0.1", cerber.port, auto_mode=False, insecure=True), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url=BASE) as client:
        w = client.get("/api/walk").json()["walk"]
        assert w["allowed"] is False and "--allow-walk" in w["why_off"] and w["state"] == "idle"
        r = client.post("/api/walk/plan", json={"x": 1, "y": 2})
        assert r.status_code == 409 and "--allow-walk" in r.json()["detail"]
        assert client.post("/api/walk/plan", json={"x": "1", "y": 2}).status_code == 422
        cerber.drain()
        assert client.post("/api/walk/stop").json()["stopped"] is False and cerber.drain()  # a stop goes out all the same
        with client.websocket_connect("/ws/walk", headers={"Host": "127.0.0.1:8000"}) as ws:
            assert ws.receive_json()["t"] == "walk"
            ws.send_text(json.dumps({"t": "go", "id": 1}))
            m = ws.receive_json()
            while m["t"] == "walk":
                m = ws.receive_json()
            assert m == {"t": "refused", "reason": "real walks are off: start medbot with --allow-walk"}


def test_the_walk_routes_are_behind_the_host_and_origin_guard(cerber):
    app = create_app(Lite3Link("127.0.0.1", cerber.port, auto_mode=False, insecure=True), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url=BASE) as client:
        for method, path in [("GET", "/api/walk"), ("POST", "/api/walk/plan"), ("DELETE", "/api/walk/plan"), ("POST", "/api/walk/stop")]:
            assert client.request(method, path, headers={"Origin": "https://evil.example"}).status_code == 403, path
            assert client.request(method, path, headers={"Host": "evil.example"}).status_code == 403, path
        with client.websocket_connect("/ws/walk", headers={"Host": "127.0.0.1:8000", "Origin": "https://evil.example"}) as ws:
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 4403


# --- end to end: medbot, the stand-in robot, the routes ------------------------------------


def test_the_bench_walks_the_stand_in_through_the_routes(tmp_path):
    """python -m medbot.nav.bench_walk: the robot arrives; the odometry reading long stops it; off by default."""
    from medbot.nav import bench_walk

    results = {r["case"]: r for r in asyncio.run(bench_walk.run(["arrive", "diverge", "odom", "short", "jump", "gap", "off"], tmp_path))}
    a = results["arrive"]
    assert a["outcome"] == "arrived" and a["true_to_goal_m"] < 0.2 and a["moved_after_the_end_m"] < 0.02
    assert a["true_top_speed"][0] <= 0.31 and a["true_top_speed"][1] == 0.0 and a["stand_sit_frames"] == 0
    assert [k for k, _ in a["mission_log"]] == ["walk.planned", "walk.started", "walk.ended", "walk.odom_scale", "walk.odom_placed"]
    assert all(d["source"] == "real" for _, d in a["mission_log"])
    d = results["diverge"]  # the phone's heading drifts: the two drift apart from the walk's start
    assert d["outcome"] == "lost pose" and d["reason"].startswith("since the walk's start the phone and the odometry drifted") and d["moved_after_the_end_m"] < 0.02
    assert [k for k, _ in d["mission_log"]][-1] == "walk.odom_kept"  # the check stopped it: the odometry is not placed again
    s = results["short"]  # the odometry 30 % short, as on Cerber: no longer a reason to stop; the scale is said
    assert s["outcome"] == "arrived" and dict(s["mission_log"])["walk.odom_scale"]["percent"] in range(67, 72)  # the stand-in's lines come in real time: 68 seen once
    o = results["odom"]  # the same phone as diverge with --walk-pose odom: walks on the odometry, warns once, arrives
    assert o["outcome"] == "arrived" and o["true_to_goal_m"] < 0.2 and o["moved_after_the_end_m"] < 0.02
    assert [k for k, _ in o["mission_log"]].count("walk.warning") == 1 and "walk.odom_placed" not in dict(o["mission_log"])
    g = results["gap"]  # the phone silent for 1 s (a link gap, 2026-11-29): the walk holds, then goes on
    assert g["outcome"] == "arrived" and g["moved_after_the_end_m"] < 0.02
    assert [k for k, _ in g["mission_log"]][:5] == ["walk.planned", "walk.started", "walk.holding", "walk.resumed", "walk.ended"]
    j = results["jump"]
    assert j["outcome"] == "lost pose" and j["reason"].startswith("the phone's position jumped") and j["moved_after_the_end_m"] < 0.02
    assert results["off"]["outcome"] == "refused" and "--allow-walk" in results["off"]["reason"]


def test_the_bench_says_why_it_is_not_ready_and_takes_a_tcp_port_for_the_page(tmp_path):
    """CI once had "not ready" with no reason. A medbot that exits (a taken port, say) is named at once, with its log."""
    import socket
    import subprocess
    import sys

    import httpx

    from medbot.nav import bench, bench_walk

    log_file = tmp_path / "medbot.log"
    with log_file.open("w") as log:
        gone = subprocess.Popen([sys.executable, "-c", "import sys; print('ERROR: [Errno 98] address already in use', file=sys.stderr); sys.exit(1)"], stderr=log)
        gone.wait(10)

    async def go():
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{bench.free_port(socket.SOCK_STREAM)}", timeout=0.5) as http:
            return await bench_walk.ready(http, gone, log_file, seconds=5)

    assert asyncio.run(go()) == "medbot exited with code 1: ERROR: [Errno 98] address already in use"
    port = bench.free_port(socket.SOCK_STREAM)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", port))  # free for a TCP listener, which is what the page needs


# --- a new map from the phone, another saved place ----------------------------------------


def test_after_a_scan_a_new_map_refuses_plan_and_start_and_stops_a_walk(tmp_path):
    """phonescan.py makes a new map while medbot runs and places the phone on it. The walk's floor and the
    panel are still the old map's: the walk must not plan on one frame with poses in another."""
    from medbot import phonescan
    from test_twin_proof import house, write_map

    old = write_map(tmp_path, house(), "old")
    current = phonescan.CurrentMap()  # as __main__ wires it: walk.map_now = lambda: scan.current.file
    w, clock, log = a_walk()
    w.map_file, w.map_now = old, lambda: current.file
    assert w.why_off() is None and plan(w, 3.0, 2.0)["id"] == 1  # no scan yet: the --map one is in use

    new = write_map(tmp_path, house(), "new")
    current.use(new)
    says = f"a new map came from the phone: restart medbot with --map {new}"
    assert w.why_off() == says and w.snapshot()["why_off"] == says
    with pytest.raises(wk.Refused, match="a new map came from the phone"):
        w.start(1, object())
    with pytest.raises(wk.Refused, match="a new map came from the phone"):
        plan(w, 3.0, 2.0)
    assert log[-1][0] == "walk.refused"
    walking(w, clock, None)
    w.owner_heard = 1e9
    assert w.check() == (says, Outcome.LOST_POSE)

    # Restarted with --map of the new map: the same file is not a new map.
    w.map_file = new
    assert w.why_off() is None and w.check() is None


def test_a_pose_in_another_saved_place_than_the_map_refuses_and_stops():
    from types import SimpleNamespace

    here, there = "3f2504e0-4f89-41d3-9a0c-0305e82c3301", "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"
    w, clock, _ = a_walk()
    w.map_place = here
    w.phone = SimpleNamespace(tracker=SimpleNamespace(pose=SimpleNamespace(place=here)))
    assert plan(w, 3.0, 2.0)["id"] == 1
    w.phone.tracker.pose.place = None  # a pose that names no place: the tracker decides, as before
    assert w.other_place() is None
    w.phone.tracker.pose.place = there
    with pytest.raises(wk.Refused, match=r"another saved place \(9b1deb4d\) than the map the walk plans on \(3f2504e0\)"):
        plan(w, 3.0, 2.0)
    w.phone.tracker.pose.place = here
    plan(w, 3.0, 2.0)
    w.phone.tracker.pose.place = there
    with pytest.raises(wk.Refused, match="another saved place"):
        w.start(2, object())
    walking(w, clock, None)
    w.owner_heard = 1e9
    why, outcome = w.check()
    assert "another saved place" in why and outcome == Outcome.LOST_POSE


def test_medbot_gives_the_walk_its_map_and_the_maps_saved_place(tmp_path):
    from test_twin_proof import house, write_map

    place = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
    yml = write_map(tmp_path, house())
    yml.write_text(yml.read_text() + f"medbot_place:\n  frame: arkit_world\n  saved_place: true\n  place: {place}\n")
    link = Lite3Link("127.0.0.1", 9, auto_mode=True, insecure=True)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=yml, data_dir=tmp_path / "m", walk_rules=wk.WalkRules(allowed=True))
    w = app.state.walk
    assert w.map_file == yml and w.map_place == place and w.map_now is None


# --- 2026-11-29: a short link gap, the odometry's pauses, the link's delay, glass ------------------------


def test_an_odometry_pause_that_catches_up_is_no_jump():
    """Seen on Cerber: the odometry paused 0.7 s and then caught up. Its jump against the time between checks
    (0.1 s) read as a jump of the phone; against the time since the odometry's last line it is explained."""
    def run(with_odom_at):
        c = wk.CrossCheck(wk.WalkRules())
        t, odom_x, odom_at = 0.0, 0.0, 0.0
        for i in range(1, 31):
            t = i * 0.1
            phone_x = 0.3 * t  # the phone walks on at 0.3 m/s
            if not 1.0 < t < 1.8:  # the odometry has no new line from 1.0 s to 1.8 s, then catches up
                odom_x, odom_at = 0.3 * t, t
            why = c.add((phone_x, 0.0), (odom_x, 0.0), t, odom_at if with_odom_at else None)
            if why:
                return why
        return None

    assert run(with_odom_at=True) is None
    assert "the phone's position jumped" in run(with_odom_at=False)  # as before: 0.24 m against 0.21 m


def test_a_jump_of_the_phone_is_still_seen_with_the_odometry_on_time():
    c = wk.CrossCheck(wk.WalkRules())
    for i in range(1, 6):
        assert c.add((i * 0.03, 0.0), (i * 0.03, 0.0), i * 0.1, i * 0.1) is None
    assert "the phone's position jumped" in c.add((0.18 + 0.25, 0.0), (0.18, 0.0), 0.6, 0.6)


class Link:
    def __init__(self, rtt):
        self.rtt = rtt

    def round_trip(self):
        return self.rtt


def test_the_stop_distance_with_no_measured_link_is_the_guards_own():
    w, _, _ = a_walk()
    link = w.link_now()
    assert link["measured"] is False and link["round_trip_s"] is None
    assert link["reaction_s"] == pytest.approx(w.watch.rules.reaction_s) and link["stop_needed_m"] == pytest.approx(0.43)


def test_a_slow_link_refuses_the_start_and_names_a_speed_that_fits():
    """A round trip of 0.8 s: 0.4 s each way, so 0.3 m/s needs 0.655 m to stand, more than the 0.5 m kept."""
    w, _, log = a_walk()
    plan(w, 3.0, 2.0)
    w.driver = Driver()
    w.driver.link = Link(0.8)
    w.source.at = None
    link = w.link_now()
    assert link["measured"] and link["phone_s"] == 0.4 and link["command_s"] == 0.4 and link["stop_needed_m"] == pytest.approx(0.655)
    with pytest.raises(wk.Refused, match=r"the link to the robot is slow \(round trip 0.80 s\): at 0.30 m/s the robot needs 0.66 m.*--walk-speed 0.21 or less"):
        w.start(1, object())
    assert w.state == "planned" and log[-1][0] == "walk.refused"


def test_a_slow_link_is_fine_at_a_lower_walk_speed():
    from medbot.nav.follower import Limits

    w, _, _ = a_walk(wk.WalkRules(allowed=True, limits=Limits(vx=0.21, vy=0.0, yaw=0.3)))
    w.driver = Driver()
    w.driver.link = Link(0.8)
    w._stop_distance(w.rules.limits.vx)  # no Refused
    assert w.link_now()["stop_needed_m"] <= w.watch.rules.stop_m


def test_a_fast_link_does_not_refuse():
    w, _, _ = a_walk()
    w.driver = Driver()
    w.driver.link = Link(0.04)  # the relay's usual 40 ms
    w._stop_distance(0.3)
    assert w.link_now()["stop_needed_m"] == pytest.approx(0.3 * (0.4 + 0.1 + 0.5 + 0.05 + 0.02 + 0.05) + 0.1)


class UsOdom:
    def __init__(self, clock, us, age=0.0):
        self.newest = type("Line", (), {"us": us})()
        self.at = clock() - age


def test_with_no_ultrasound_the_snapshot_says_the_robot_does_not_see_glass():
    w, clock, _ = a_walk()
    s = w.snapshot()
    assert s["ultrasound_m"] is None and s["glass"] == "No ultrasound: the robot does not see glass."
    w.watch.odom = UsOdom(clock, 1.2)
    s = w.snapshot()
    assert s["ultrasound_m"] == 1.2 and s["glass"] is None
    w.watch.odom = UsOdom(clock, 1.2, age=0.6)  # older than us_max_age_s: no reading
    assert w.snapshot()["glass"]


def test_need_ultrasound_refuses_a_start_without_a_fresh_reading():
    w, _, _ = a_walk(wk.WalkRules(allowed=True, need_ultrasound=True))
    plan(w, 3.0, 2.0)
    w.driver = Driver()
    w.source.at = None
    with pytest.raises(wk.Refused, match=r"no fresh reading from the robot's ultrasound \(--walk-need-ultrasound\)"):
        w.start(1, object())
    assert w.state == "planned"


def test_the_ultrasound_stop_is_the_same_as_the_phones():
    """0.30 m was too short: at 0.3 m/s the robot moves about 0.39 m before it stands (nav/guard.py)."""
    from medbot.nav.guard import GuardRules

    r = GuardRules()
    assert r.us_stop_m == r.stop_m == 0.5
    assert r.top_speed * (r.robot_stop_s + r.us_max_age_s + r.tick_s + r.link_s) + r.noise_m < r.us_stop_m


def test_the_snapshot_shows_the_hold_and_the_link():
    from medbot.nav.follower import POSITION

    w, clock, _ = a_walk()
    plan(w, 3.0, 2.0)
    w.driver = Driver()
    w.source.at = None
    f = type("F", (), {})()
    f._s, f._progress, f.pose, f.verdict, f.sent, f._t0 = [0.0, 2.2], 0.5, Pose2D(1.5, 1.0, 0.0), None, (0.0, 0.0, 0.0), clock.now - 3
    f.holding, f.hold_since = POSITION, clock.now - 1.2
    w.follower, w.state = f, "walking"
    s = w.snapshot()
    assert s["progress"]["holding"] == {"why": "no fresh position", "seconds": 1.2, "limit_s": 2.5}
    assert s["rules"]["hold_s"] == 2.5 and s["link"]["stop_m"] == 0.5


def _cli(monkeypatch, tmp_path, *args):
    import sys

    from medbot import __main__ as cli

    served = []
    monkeypatch.setattr(sys, "argv", ["medbot", "--direct-insecure", "--host", "127.0.0.1", "--no-video", "--data-dir", str(tmp_path), *args])
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.append(app))
    cli.main()
    return served[0]


def test_allow_walk_with_the_mount_at_0_0_0_warns_at_start(monkeypatch, tmp_path, capsys):
    _cli(monkeypatch, tmp_path, "--allow-walk")
    err = capsys.readouterr().err
    assert "WARNING: --phone-mount is 0,0,0" in err and "no --robot-odom: no ultrasound, so the robot does not see glass" in err
    _cli(monkeypatch, tmp_path / "b", "--allow-walk", "--phone-mount", "0.3,0,0")
    assert "--phone-mount is 0,0,0" not in capsys.readouterr().err


def test_walk_speed_hold_and_ultrasound_flags(monkeypatch, tmp_path, capsys):
    app = _cli(monkeypatch, tmp_path, "--allow-walk", "--walk-speed", "0.2", "--walk-hold-s", "1.5")
    r = app.state.walk.rules
    assert (r.limits.vx, r.limits.yaw, r.hold_s, r.need_ultrasound) == (0.2, 0.3, 1.5, False)
    assert "0.2 m/s" in capsys.readouterr().out
    for bad in (["--walk-speed", "0.4"], ["--walk-hold-s", "-1"], ["--walk-need-ultrasound"]):
        with pytest.raises(SystemExit):
            _cli(monkeypatch, tmp_path / "x", "--allow-walk", *bad)


def test_a_phone_gap_that_catches_up_is_no_jump():
    """The phone's pose stops for 1 s while the odometry walks on (a link gap), then catches up. The stale samples
    are left out of the check, so the catch-up is measured over the whole gap: no "jumped"."""
    w, clock, _ = a_walk(odom=None)
    w.odom = Odom(clock)
    walking(w, clock, None)
    w.cross = wk.CrossCheck(w.rules)
    for i in range(1, 41):
        clock.now += 0.1
        w.owner_heard = clock.now
        x = 1.0 + 0.03 * i  # 0.3 m/s
        w.odom.xy = (x, 1.0)
        if not 10 <= i < 20:
            w.source.pose, w.source.at = Pose2D(x, 1.0, 0.0), None
        else:
            w.source.at = 100.0 + 0.9  # the newest pose is from i = 9
        assert w.check() is None, i
