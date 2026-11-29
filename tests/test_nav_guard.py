"""The corridor check (nav/guard.py): the stop distance, the body's sweep forward, sideways and turning,
a person in the way, the ultrasound, and a report that is stale, missing or not to be trusted.

Synthetic reports: no phone, no robot. The phone sits at the robot's centre and looks forward unless a
test says otherwise.
"""

import math

import numpy as np
import pytest

from medbot.nav.guard import Guard, GuardRules
from medbot.nav.phone import PhoneMount
from medbot.nav.pose import Pose2D, PoseSample
from medbot.nav.watch import AheadWatch, PeopleWatch
from medbot.phonepose import Ahead

R = GuardRules()
HX, HY = R.length_m / 2 + R.margin_m, R.width_m / 2 + R.margin_m  # the grown body: 0.405 x 0.285 half
NOW = 100.0
SPAN = 35.0  # each side of the camera's view, degrees (the phone reports its own)


def report(d=None, *, seen=5.0, c=1.0, age=0.05, ok=True, why=None, n=9):
    """An ahead report: d is {sector index: metres}; sector 0 is the left edge, 4 straight ahead."""
    d = d or {}
    return Ahead(age, SPAN, -SPAN, tuple(d.get(i) for i in range(n)), (seen,) * n, (c,) * n, ok, why)


def sample(ahead=None, *, at=NOW, ok=True, front=None, pose=Pose2D(0.0, 0.0, 0.0)):
    return PoseSample(pose, at, ok=ok, front_m=front, ahead=ahead)


def sector_of(bearing_deg):
    step = 2 * SPAN / 9
    return int((SPAN - bearing_deg) // step)


# --- the numbers ------------------------------------------------------------------


def test_the_stop_distance_holds_at_top_speed():
    assert R.reaction_s == pytest.approx(0.4 + 0.1 + 0.5 + 0.05 + 0.05)  # robot + report + the oldest report taken + link + tick
    assert R.stop_needed_m == pytest.approx(0.30 * 1.1 + 0.10)  # 0.43 m
    assert R.stop_m >= R.stop_needed_m
    # At top speed the robot covers top_speed * reaction_s before it stands: it must stand short of the thing.
    assert R.stop_m - R.top_speed * R.reaction_s >= R.noise_m
    with pytest.raises(ValueError, match="would not stand in time"):
        Guard(GuardRules(stop_m=0.25))
    with pytest.raises(ValueError, match="would not stand in time"):
        Guard(GuardRules(top_speed=0.4))  # 0.4 x 1.1 + 0.1 = 0.54 > 0.5


# --- the corridor -----------------------------------------------------------------


def test_forward_a_box_in_the_way_slows_then_stops():
    g = Guard()
    v = g.check(0.3, 0.0, 0.0, sample(report({4: 1.2})), NOW)
    assert v.clear_m == pytest.approx(1.2 * math.cos(math.radians(70 / 18)) - HX, abs=0.03)  # 0.79 m
    assert 0.25 <= v.scale < 1.0 and v.why.startswith("slow: something 0.") and "m ahead along the way" in v.why
    v = g.check(0.3, 0.0, 0.0, sample(report({4: 0.8})), NOW)
    assert v.stopped and v.clear_m == pytest.approx(0.8 - HX, abs=0.03) and v.why.startswith("stop: something 0.")


def test_forward_a_box_beside_the_corridor_does_not_count():
    # 0.5 m left of the robot's centre, 1 m ahead: outside the 0.285 m half width.
    bearing = math.degrees(math.atan2(0.5, 1.0))
    g = Guard()
    v = g.check(0.3, 0.0, 0.0, sample(report({sector_of(bearing): math.hypot(1.0, 0.5)})), NOW)
    assert v.scale == 1.0 and v.clear_m is None


def test_sideways_the_same_box_is_in_the_way():
    g = Guard()
    points = [(1.0, 0.5)]
    assert g.clear_along(0.3, 0.0, 0.0, points, 2.0) is None  # forward: it passes
    left = g.clear_along(0.0, 0.3, 0.0, points, 2.0)
    assert left is None  # straight left: the box is 1 m ahead, past the front of the body
    near = [(0.3, 0.5)]  # 0.3 m ahead and 0.5 m left: beside the body's front
    assert g.clear_along(0.0, 0.3, 0.0, near, 2.0) == pytest.approx(0.5 - HY, abs=0.025)
    assert g.clear_along(0.0, -0.3, 0.0, near, 2.0) is None  # going right: away from it
    assert g.clear_along(0.3, 0.0, 0.0, near, 2.0) is None  # forward: beside it all the way


def test_turning_in_place_sweeps_the_corners():
    g = Guard()
    corner = math.hypot(HX, HY)  # 0.495 m: the farthest a corner reaches when it turns
    beside = [(0.0, HY + 0.1)]  # 0.1 m off the body's left side, at the middle
    assert g.clear_along(0.0, 0.0, 0.5, beside, 2.0) is not None  # turning: a front or back corner comes round to it
    far = [(0.0, corner + 0.05)]
    assert g.clear_along(0.0, 0.0, 0.5, far, 2.0) is None
    # The check itself: a thing just right of the front corner stops a turn to the right, not a walk forward.
    side = [(0.2, -HY - 0.05)]  # beside the body's right side, inside the circle its corners sweep
    assert g.clear_along(0.0, 0.0, -0.6, side, 2.0) < 0.15
    assert g.clear_along(0.3, 0.0, 0.0, side, 2.0) is None


def test_moving_where_the_phone_does_not_look_is_slower():
    g = Guard()
    v = g.check(0.0, 0.3, 0.0, sample(report()), NOW)  # sideways, nothing seen in the way
    assert v.scale == R.unseen_scale and "does not see that way" in v.why
    v = g.check(-0.2, 0.0, 0.0, sample(report()), NOW)  # backwards
    assert v.scale == R.unseen_scale


def test_a_turn_remembers_what_it_saw():
    """A box seen ahead-right is beside the robot after a turn to the left, out of the phone's view: a turn
    still sweeps the body's corner into it, for memory_s."""
    g = Guard(mount=PhoneMount(forward_m=0.3))  # the phone at the front
    g.check(0.0, 0.0, 0.0, sample(report({sector_of(-30): 0.2})), NOW)  # standing: (0.47, -0.10) in the robot's frame
    turned = Pose2D(0.0, 0.0, math.radians(90))  # now it lies on the robot's right side: (-0.10, -0.47)
    v = g.check(0.0, 0.0, 0.3, sample(report(), at=NOW + 0.5, pose=turned), NOW + 0.5)
    assert v.stopped and v.clear_m < R.stop_m
    assert g.check(0.3, 0.0, 0.0, sample(report(), at=NOW + 0.5, pose=turned), NOW + 0.5).scale == 1.0  # forward passes it
    v = g.check(0.0, 0.0, 0.3, sample(report(), at=NOW + 2.5, pose=turned), NOW + 2.5)
    assert not v.stopped  # forgotten after memory_s
    # What the phone sees now wins: the box went away while the phone looks at its place.
    g2 = Guard(mount=PhoneMount(forward_m=0.3))
    g2.check(0.0, 0.0, 0.0, sample(report({4: 0.4})), NOW)
    assert g2.check(0.3, 0.0, 0.0, sample(report(), at=NOW + 0.3), NOW + 0.3).scale == 1.0


def test_the_old_front_reading_still_works():
    v = Guard().check(0.3, 0.0, 0.0, sample(front=0.7), NOW)  # an old app: one distance, no sectors
    assert v.stopped and v.seen


# --- a person ---------------------------------------------------------------------


def test_a_person_in_the_way_doubles_both_distances():
    g = Guard()
    s = sample(report({4: 1.3}))  # clear 0.89 m along the way
    alone = g.check(0.3, 0.0, 0.0, s, NOW)
    assert 0.25 < alone.scale < 1.0 and not alone.person  # slow: between 0.5 and 1 m
    v = g.check(0.3, 0.0, 0.0, s, NOW, people=[(math.radians(5), NOW - 0.2)])
    assert v.person and v.stop_m == 2 * R.stop_m and v.slow_m == 2 * R.slow_m
    assert v.stopped and v.why.startswith("stop: a person 0.") and v.clear_m < 1.0  # nearer than 1.0 m
    far = g.check(0.3, 0.0, 0.0, sample(report({4: 1.9})), NOW, people=[(0.0, NOW)])
    assert 0.25 < far.scale < 1.0 and "a person" in far.why  # 1.49 m: past 1 m alone, slow with a person
    side = g.check(0.3, 0.0, 0.0, s, NOW, people=[(math.radians(40), NOW)])  # off to the side: not in the way
    assert not side.person
    old = g.check(0.3, 0.0, 0.0, s, NOW, people=[(0.0, NOW - 2.0)])
    assert not old.person


class Box:
    def __init__(self, cx):
        self.cx = cx


class Frames:
    def __init__(self):
        self.picture = np.zeros((480, 640, 3), np.uint8)
        self.started = self.stopped = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def latest(self):
        return self.picture, NOW


def test_people_watch_with_a_stand_in_detector():
    class Detector:
        def detect(self, picture):
            return [Box(320.0)]  # one person in the middle of the picture

    frames = Frames()
    w = PeopleWatch(lambda: frames, Detector)
    w.every_s = 0.01
    w.start()
    for _ in range(200):
        if w.people:
            break
        import time

        time.sleep(0.01)
    assert w.people and abs(w.people[0][0]) < 0.01 and w.why is None
    w.stop()
    w._thread.join(1)
    assert frames.stopped == 1 and w.people == [] and w.why == "off: no walk runs"


def test_a_missing_person_model_changes_nothing_else():
    def no_model():
        raise FileNotFoundError("yolox_s.onnx is not there: run scripts/get-person-model.sh yolox_s")

    w = PeopleWatch(Frames, no_model)
    w.start()
    w._thread.join(1)
    assert w.why.startswith("no person detector: ") and w.people == []
    watch = AheadWatch(None, None, people=w)
    assert watch.people() == []
    snap = watch.snapshot()
    assert snap["people"] == {"on": False, "why": w.why, "count": 0}


# --- the ultrasound ---------------------------------------------------------------


def test_the_ultrasound_is_a_second_stop():
    g = Guard()
    s = sample(report())  # the phone sees nothing
    v = g.check(0.3, 0.0, 0.0, s, NOW, us=(0.25, NOW - 0.1))
    assert v.stopped and "ultrasound reads 0.25" in v.why
    assert g.check(0.0, 0.0, 0.4, s, NOW, us=(0.25, NOW)).stopped  # turning too: the front swings
    assert not g.check(-0.2, 0.0, 0.0, s, NOW, us=(0.25, NOW)).stopped  # straight back is let through
    assert g.check(0.3, 0.0, 0.0, s, NOW, us=(0.25, NOW - 1.0)).scale == 1.0  # old: no reading
    assert g.check(0.3, 0.0, 0.0, s, NOW, us=(0.0, NOW)).scale == 1.0  # out of range: no reading
    assert g.check(0.3, 0.0, 0.0, s, NOW, us=(0.6, NOW)).scale == 1.0


def test_us_stop_m_can_be_lowered_or_turned_off():
    s = sample(report())
    # Corner side-wall echo at 0.43 m blocks default 0.50 m, passes at 0.35 m, still stops at 0.30 m.
    assert Guard().check(0.3, 0.0, 0.0, s, NOW, us=(0.43, NOW)).stopped
    low = Guard(GuardRules(us_stop_m=0.35))
    assert low.check(0.3, 0.0, 0.0, s, NOW, us=(0.43, NOW)).scale == 1.0
    assert low.check(0.3, 0.0, 0.0, s, NOW, us=(0.30, NOW)).stopped
    off = Guard(GuardRules(us_stop_m=0.0))
    v = off.check(0.3, 0.0, 0.0, s, NOW, us=(0.20, NOW))
    assert v.scale == 1.0 and v.us_m == pytest.approx(0.20)
    with pytest.raises(ValueError, match="us_stop_m"):
        Guard(GuardRules(us_stop_m=-0.1))
    with pytest.raises(ValueError, match="us_stop_m"):
        Guard(GuardRules(us_stop_m=2.5))


# --- no report, no walk -----------------------------------------------------------


@pytest.mark.parametrize(
    "s, says",
    [
        (None, "no pose from the phone"),
        (sample(report(age=0.6)), "s old"),
        (sample(report(), at=NOW - 0.6), "s old"),
        (sample(report(ok=False, why="covered")), "covered"),
        (sample(report(ok=False, why="tilted")), "tilted"),
        (sample(report(ok=False, why="no_depth")), "no depth picture"),
        (sample(report(), ok=False), "tracking is not normal"),
        (sample(), "no reading ahead"),
        (sample(front=1.0, at=NOW - 0.6), "no reading ahead"),
    ],
    ids=["no-pose", "old-picture", "old-pose", "covered", "tilted", "no-depth", "tracking", "nothing", "old-front"],
)
def test_a_stale_or_missing_report_stops(s, says):
    v = Guard().check(0.3, 0.0, 0.0, s, NOW)
    assert v.stopped and not v.seen and says in v.why, v.why
    # The bench's odometry-only source keeps walking as before: require=False.
    assert Guard(require=False).check(0.3, 0.0, 0.0, s, NOW).scale == 1.0


def test_an_unsure_sector_is_not_seen():
    v = Guard().check(0.3, 0.0, 0.0, sample(report({4: 0.6}, c=0.1)), NOW)
    assert all(f["colour"] == "grey" for f in v.sectors)
    assert v.stopped and not v.seen and v.why == "stop: the phone does not see straight ahead"


# --- what the phone does not see is not "clear" (review of PR #52) -------------------------


def mixed(seen_at, *, c_unseen=0.0, n=9, span=SPAN, d=None):
    """Sectors in seen_at are seen clear for 5 m (or at d); the others have c_unseen of their pixels trusted."""
    d = d or {}
    c = tuple(1.0 if i in seen_at else c_unseen for i in range(n))
    return Ahead(0.05, span, -span, tuple(d.get(i) for i in range(n)), (5.0,) * n, c, True, None)


@pytest.mark.parametrize("vx, vy, w", [(0.3, 0.0, 0.0), (0.1, 0.0, 0.0), (0.0, 0.0, 0.5), (0.0, 0.1, 0.0)])
def test_nine_sectors_not_known_stop_every_motion(vx, vy, w):
    v = Guard().check(vx, vy, w, sample(mixed(set())), NOW)  # the report says ok, but no sector is seen
    assert v.stopped and not v.seen and "does not see straight ahead" in v.why


@pytest.mark.parametrize("c_unseen", [0.0, 0.19])
def test_only_the_centre_seen_stops_forward(c_unseen):
    """The sides may hold a dark or glass thing at the phone's near limit: forward, the body's corners would meet it."""
    v = Guard().check(0.3, 0.0, 0.0, sample(mixed({4}, c_unseen=c_unseen)), NOW)
    assert v.stopped and v.clear_m == 0.0, v
    assert Guard().check(-0.2, 0.0, 0.0, sample(mixed({4}, c_unseen=c_unseen)), NOW).scale == R.unseen_scale  # backing away goes, slowly
    # One side not seen: a walk forward stops as well; with all nine seen it goes at full speed.
    assert Guard().check(0.3, 0.0, 0.0, sample(mixed(set(range(8)), c_unseen=c_unseen)), NOW).stopped
    assert Guard().check(0.3, 0.0, 0.0, sample(mixed(set(range(9)))), NOW).scale == 1.0


def test_a_report_narrower_than_the_corridor_is_no_reading():
    v = Guard().check(0.3, 0.0, 0.0, sample(mixed(set(range(9)), span=1.0)), NOW)  # span [1, -1]
    assert v.stopped and not v.seen and "covers only 2°" in v.why


def test_a_turn_on_the_spot_is_slower_and_stops_for_a_side_not_seen():
    v = Guard().check(0.0, 0.0, 0.5, sample(report()), NOW)  # a new walk's guard: nothing remembered yet
    assert v.scale == R.unseen_scale and "does not see the sides in a turn" in v.why
    assert Guard().check(0.0, 0.0, 0.5, sample(mixed(set(range(8)))), NOW).stopped


@pytest.mark.parametrize("d", [0.0, 0.005])
def test_a_distance_of_zero_is_a_thing_at_the_body(d):
    v = Guard().check(0.3, 0.0, 0.0, sample(report({4: d})), NOW)
    assert v.stopped and v.clear_m == 0.0
    assert Guard().check(0.3, 0.0, 0.0, sample(None, front=0.0), NOW).stopped  # the old "front" too


def test_a_walks_guard_holds_a_near_stop_and_the_pages_guard_does_not():
    """A low thing 0.4 m ahead drops out of the phone's view while the sector behind it reads the floor as clear."""
    walk, page = Guard(latch=True), Guard()
    for g in (walk, page):
        assert g.check(0.3, 0.0, 0.0, sample(report({4: 0.3 + HX})), NOW).stopped
    gone = sample(report(), at=NOW + 3.0)  # memory_s is over too
    v = walk.check(0.3, 0.0, 0.0, gone, NOW + 3.0)
    assert v.stopped and "does not go on by itself" in v.why
    assert walk.check(0.0, 0.0, 0.0, gone, NOW + 3.0).scale == 1.0  # standing is always allowed
    assert page.check(0.3, 0.0, 0.0, gone, NOW + 3.0).scale == 1.0
    # A slow-down is not latched: it goes on at full speed when the thing has gone.
    walk2 = Guard(latch=True)
    assert 0 < walk2.check(0.3, 0.0, 0.0, sample(report({4: 0.8 + HX})), NOW).scale < 1
    assert walk2.check(0.3, 0.0, 0.0, gone, NOW + 3.0).scale == 1.0
    assert AheadWatch(None).guard().latch and not AheadWatch(None)._page.latch


def test_flickering_edge_sector_does_not_end_walk_but_unseen_ahead_still_stops():
    """Real Cerber case: phone mounted 0.3 m ahead, leftmost sector (far open hall at 5-6 m) flickers unseen
    for 0.12-0.63 s while all other sectors stay clear. Brief flickers hold; longer ones stop without latching
    and resume when clear returns. Centre sector unseen is never held."""
    mount = PhoneMount(forward_m=0.3)
    walk = Guard(mount=mount, latch=True)
    pose = Pose2D(0.0, 0.0, 0.0)
    clear_all = Ahead(0.05, 35.0, -35.0, (None,) * 9, (5.5, 4.8, 3.2, 2.7, 2.4, 2.1, 2.0, 1.9, 1.8), (1.0,) * 9, True, None)
    left_flicker = Ahead(0.05, 35.0, -35.0, (None,) * 9, (0.0, 4.8, 3.2, 2.7, 2.4, 2.1, 2.0, 1.9, 1.8), (0.0,) + (1.0,) * 8, True, None)
    # 1. All clear at t=0.
    assert walk.check(0.3, 0.0, 0.0, sample(clear_all, at=NOW, pose=pose), NOW).scale == 1.0
    # 2. Leftmost edge flickers unseen for 0.4 s (<= unseen_hold_s): held clear, walk keeps moving.
    v_hold = walk.check(0.3, 0.0, 0.0, sample(left_flicker, at=NOW + 0.4, pose=pose), NOW + 0.4)
    assert v_hold.scale == 1.0 and walk.latched is None
    # 3. Still unseen at 0.65 s (> unseen_hold_s): stops, says unseen sector (not "0.00 m ahead"), and does NOT latch.
    v_stop = walk.check(0.3, 0.0, 0.0, sample(left_flicker, at=NOW + 0.65, pose=pose), NOW + 0.65)
    assert v_stop.stopped and "not seen" in v_stop.why and walk.latched is None
    # 4. Leftmost sector reads clear again at 0.8 s: walk resumes immediately.
    v_back = walk.check(0.3, 0.0, 0.0, sample(clear_all, at=NOW + 0.8, pose=pose), NOW + 0.8)
    assert v_back.scale == 1.0
    # 5. Turning away invalidates the edge hold immediately (cannot carry clear space across a turn).
    turned = Pose2D(0.0, 0.0, math.radians(25.0))
    v_turn = walk.check(0.0, 0.0, 0.3, sample(left_flicker, at=NOW + 0.9, pose=turned), NOW + 0.9)
    assert v_turn.stopped and walk.latched is None
    # 6. Centre sector (straight ahead) is NEVER held even 0.1 s after being clear.
    walk2 = Guard(mount=mount, latch=True)
    assert walk2.check(0.3, 0.0, 0.0, sample(clear_all, at=NOW, pose=pose), NOW).scale == 1.0
    centre_unseen = mixed(set(range(9)) - {4})
    v_centre = walk2.check(0.3, 0.0, 0.0, sample(centre_unseen, at=NOW + 0.1, pose=pose), NOW + 0.1)
    assert v_centre.stopped and not v_centre.seen and "straight ahead" in v_centre.why


def test_each_report_is_remembered_once():
    g = Guard()
    s = sample(report({4: 2.0, 5: 2.0}))
    for t in (NOW, NOW + 0.05, NOW + 0.1):  # the follower's 20 Hz on one 10 Hz report
        g.check(0.3, 0.0, 0.0, s, t)
    assert len(g._memory) == 6  # 2 sectors x 3 points, once
    g.check(0.3, 0.0, 0.0, sample(report({4: 2.0, 5: 2.0}), at=NOW + 0.1), NOW + 0.1)
    assert len(g._memory) == 12


def test_the_top_speed_and_the_mount_are_held():
    from medbot.nav.follower import Follower, Limits
    from medbot.nav.pose import MapAnchor

    with pytest.raises(ValueError, match="top speed"):
        Follower(None, Source(None), MapAnchor(Pose2D(0, 0, 0), Pose2D(0, 0, 0), "test"), [(0.0, 0.0)], limits=Limits(vx=0.5))
    for bad in [(math.nan, 0, 0), (0, math.inf, 0), (0, 0, math.nan)]:
        with pytest.raises(ValueError):
            PhoneMount(*bad)
    # --teleop-guard: the forward stick is never faster than the walk's top speed.
    fast = AheadWatch(Source(sample(report())), teleop_guard=True, clock=lambda: NOW)
    vx, _, _ = fast.teleop_filter(1.0, 0.0, 0.0, Full)
    assert vx == pytest.approx(R.top_speed)


# --- the pages and teleop ---------------------------------------------------------


class Source:
    def __init__(self, s):
        self.s = s

    def latest(self):
        return self.s


class Full:
    vx = 1.0


def test_the_page_warning_and_the_fan():
    watch = AheadWatch(Source(sample(report({4: 0.4 + HX}))), clock=lambda: NOW)
    snap = watch.snapshot()
    assert snap["warning"] == "obstacle 0.4 m ahead" and snap["stop"] and snap["seen"]
    colours = [f["colour"] for f in snap["sectors"]]
    assert colours[4] == "red" and colours.count("green") == 8
    clear = AheadWatch(Source(sample(report())), clock=lambda: NOW).snapshot()
    assert clear["warning"] is None and not clear["stop"]


def test_teleop_is_left_alone_unless_the_option_is_on():
    s = Source(sample(report({4: 0.4 + HX})))
    off = AheadWatch(s, clock=lambda: NOW)
    assert off.teleop_filter(0.5, 0.0, 0.0, Full) == (0.5, 0.0, 0.0)
    on = AheadWatch(s, teleop_guard=True, clock=lambda: NOW)
    assert on.teleop_filter(0.5, 0.2, 0.1, Full) == (0.0, 0.2, 0.1)  # forward stopped; sideways and turning kept
    assert on.teleop_filter(-0.5, 0.0, 0.0, Full) == (-0.5, 0.0, 0.0)  # back is never held
    slow = AheadWatch(Source(sample(report({4: 0.75 + HX}))), teleop_guard=True, clock=lambda: NOW)
    vx, _, _ = slow.teleop_filter(0.3, 0.0, 0.0, Full)
    assert 0.0 < vx < 0.3
