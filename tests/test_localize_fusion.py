"""The pose filter. numpy only: no camera, no pictures."""

import math

import numpy as np
import pytest

from medbot.localize.fusion import (
    NOISE, OdomIncrement, OdomNoise, PoseFilter, Stepper, TagFix, increment_between, increment_from_velocity,
)
from medbot.localize.localizer import SourcePicker


def fix_for(true_pose, tag, stamp, *, turn=True, sigma=0.03, offset=(0.0, 0.0)):
    """What a perfect camera on a robot at true_pose measures of a tag (x, y, facing)."""
    x, y, yaw = true_pose
    c, s = math.cos(yaw), math.sin(yaw)
    dx, dy = tag[0] - x, tag[1] - y
    cov = np.diag([sigma ** 2, sigma ** 2, math.radians(2) ** 2])
    return TagFix(stamp=stamp, tag_id=1, tag_x=tag[0], tag_y=tag[1], tag_facing=tag[2],
                  ahead=c * dx + s * dy + offset[0], left=-s * dx + c * dy + offset[1],
                  turn=math.atan2(math.sin(tag[2] - yaw), math.cos(tag[2] - yaw)) if turn else None,
                  cov=tuple(map(tuple, cov)), pose_on_map=true_pose)


def walk(f, n, step=0.05, t0=0.0, dt=0.05, dyaw=0.0, source="legs"):
    for k in range(n):
        f.predict(OdomIncrement(t0 + (k + 1) * dt, step, 0.0, dyaw, source))
    return t0 + n * dt


def test_odometry_only_moves_the_pose_and_says_how_unsure_it_is():
    f = PoseFilter(OdomNoise())
    f.reset(1.0, 2.0, math.pi / 2, sigma_xy=0.1, sigma_yaw=math.radians(5), stamp=0.0)
    s0 = f.estimate().sigma_xy
    walk(f, 100)  # 5 m, facing +y
    e = f.estimate()
    assert e.ok and (e.x, e.y) == pytest.approx((1.0, 7.0), abs=1e-9)
    assert e.yaw == pytest.approx(math.pi / 2)
    assert e.sigma_xy > s0 + 0.2          # the uncertainty has grown ...
    walk(f, 100, t0=5.0)
    assert f.estimate().sigma_xy > e.sigma_xy  # ... and keeps growing
    assert e.sources == ("legs",) and e.last_fix_stamp is None
    assert f.estimate().distance_since_fix == pytest.approx(10.0)
    assert e.stamp == pytest.approx(5.0)


def test_increments_compose_through_a_turn():
    f = PoseFilter()
    f.reset(0, 0, 0, stamp=0.0)
    f.predict(OdomIncrement(1.0, 1.0, 0.0, math.pi / 2))   # 1 m ahead, then turn left
    f.predict(OdomIncrement(2.0, 1.0, 0.5, 0.0))           # 1 m ahead and 0.5 m to the left, facing +y
    e = f.estimate()
    assert (e.x, e.y, e.yaw) == pytest.approx((0.5, 1.0, math.pi / 2))


def test_a_fix_pulls_the_pose_back_and_shrinks_the_uncertainty():
    f = PoseFilter()
    f.reset(0, 0, 0, stamp=0.0)
    # The robot really walks 5 m; its odometry reads 6 % long and turns a little.
    t = walk(f, 100, step=0.053, dyaw=0.001)
    before = f.estimate()
    res = f.update_tag(fix_for((5.0, 0.0, 0.0), (7.0, 0.3, math.pi), t))
    after = f.estimate()
    assert res.accepted and res.reason == ""
    assert math.hypot(before.x - 5.0, before.y) > 0.25
    assert math.hypot(after.x - 5.0, after.y) < 0.1   # the fix itself is good to 3 cm and 2 degrees at 2 m
    assert abs(after.yaw) < math.radians(2)
    assert after.sigma_xy < 0.3 * before.sigma_xy and after.sigma_yaw < before.sigma_yaw
    assert after.sources == ("legs", "tags") and after.last_fix_tag == 1 and after.distance_since_fix == 0.0


def test_a_fix_without_the_tag_turn_still_fixes_the_position():
    f = PoseFilter()
    f.reset(0.3, -0.2, 0.0, sigma_xy=0.3, sigma_yaw=math.radians(3), stamp=0.0)
    before = f.estimate()
    res = f.update_tag(fix_for((0.0, 0.0, 0.0), (2.0, 0.0, math.pi), 0.0, turn=False))
    after = f.estimate()
    assert res.accepted and len(res.innovation) == 2
    assert math.hypot(after.x, after.y) < 0.1 < math.hypot(before.x, before.y)
    assert after.sigma_xy < before.sigma_xy


def test_a_wild_fix_is_rejected_reported_and_changes_nothing():
    f = PoseFilter()
    f.reset(0, 0, 0, sigma_xy=0.1, sigma_yaw=math.radians(3), stamp=0.0)
    walk(f, 20)
    before = f.estimate()
    # The tag map says this tag is 3 m away from where the camera sees it.
    res = f.update_tag(fix_for((1.0, 0.0, 0.0), (3.0, 0.0, math.pi), 1.0, offset=(0.0, 3.0)))
    after = f.estimate()
    assert not res.accepted and "disagrees" in res.reason and res.distance > res.limit
    assert (after.x, after.y, after.yaw, after.cov) == (before.x, before.y, before.yaw, before.cov)
    assert after.fixes_rejected == 1 and after.rejected_in_a_row == 1 and not after.lost
    assert f.rejections[-1] is res
    # A good fix clears the count.
    assert f.update_tag(fix_for((1.0, 0.0, 0.0), (3.0, 0.0, math.pi), 1.0)).accepted
    assert f.estimate().rejected_in_a_row == 0


def test_many_rejected_fixes_in_a_row_mean_lost_and_the_pose_is_not_reset_silently():
    f = PoseFilter(lost_after=4, lost_span_s=1.5)
    f.reset(0, 0, 0, sigma_xy=0.05, sigma_yaw=math.radians(2), stamp=0.0)
    wrong = lambda t: f.update_tag(fix_for((4.0, 2.0, 1.0), (5.0, 2.0, math.pi), t))  # the robot is somewhere else entirely
    for k in range(10):
        wrong(k / 30)                       # a burst at 30 pictures a second: a third of a second
    assert f.estimate().rejected_in_a_row == 10 and not f.estimate().lost
    f.reset(0, 0, 0, sigma_xy=0.05, sigma_yaw=math.radians(2), stamp=0.0)
    for k in range(4):
        assert not f.estimate().lost
        wrong(k * 0.5)                      # 4 rejected fixes over 1.5 s
    e = f.estimate()
    assert e.lost and e.rejected_in_a_row == 4
    assert (e.x, e.y) == (0.0, 0.0)  # still the old pose: a person decides
    f.reset(4.0, 2.0, 1.0, stamp=0.0)
    assert not f.estimate().lost


def test_no_start_pose_a_tag_alone_does_not_give_one():
    """Aikido 1241658547: anyone can print a tag of the map; by default the operator gives the start pose."""
    f = PoseFilter()
    res = f.update_tag(fix_for((2.0, 1.0, 0.5), (4.0, 1.5, math.pi), 1.0))
    assert not res.accepted and "operator" in res.reason
    assert not f.estimate().ok and not f.estimate().lost and f.rejected == 0
    f.reset(2.0, 1.0, 0.5, stamp=1.0)  # the operator's start pose
    assert f.update_tag(fix_for((2.0, 1.0, 0.5), (4.0, 1.5, math.pi), 1.1)).accepted


def test_no_start_pose_the_first_whole_fix_gives_one_when_tags_may_start():
    f = PoseFilter(tag_may_start=True)
    assert not f.estimate().ok
    walk(f, 5)                            # dropped: there is nothing to move yet
    assert not f.estimate().ok
    half = f.update_tag(fix_for((2.0, 1.0, 0.5), (4.0, 1.5, math.pi), 1.0, turn=False))
    assert not half.accepted and "start pose" in half.reason
    assert f.update_tag(fix_for((2.0, 1.0, 0.5), (4.0, 1.5, math.pi), 1.0)).accepted
    e = f.estimate()
    assert e.ok and (e.x, e.y, e.yaw) == pytest.approx((2.0, 1.0, 0.5))
    assert 0.03 < e.sigma_xy < 0.5


def test_a_late_fix_is_put_at_the_time_its_picture_was_taken():
    def run(late: bool):
        f = PoseFilter()
        f.reset(0, 0, 0, stamp=0.0)
        walk(f, 40, step=0.053)                       # to t = 2.0, really at x = 2.0
        fix = fix_for((2.0, 0.0, 0.0), (4.0, 0.2, math.pi), 2.0)
        if not late:
            f.update_tag(fix)
        walk(f, 10, step=0.053, t0=2.0, dyaw=0.01)    # to t = 2.5
        if late:
            f.update_tag(fix)                         # arrives 0.5 s after its picture
        return f.estimate()

    a, b = run(late=False), run(late=True)
    assert (b.x, b.y, b.yaw) == pytest.approx((a.x, a.y, a.yaw), abs=1e-9)
    assert np.array(b.cov) == pytest.approx(np.array(a.cov), abs=1e-12)
    # Had the late fix been used at arrival time, the pose would be about 0.5 m back.
    assert a.x == pytest.approx(2.0 + 10 * 0.053, abs=0.06)


def test_a_late_fix_between_two_increments_splits_the_step():
    f = PoseFilter()
    f.reset(0, 0, 0, stamp=0.0)
    f.predict(OdomIncrement(1.0, 1.0, 0.0, 0.0))
    f.predict(OdomIncrement(2.0, 1.0, 0.0, 0.0))
    res = f.update_tag(fix_for((1.5, 0.0, 0.0), (4.0, 0.0, math.pi), 1.5))   # the truth agrees with odometry
    assert res.accepted and np.abs(res.innovation).max() < 1e-9
    e = f.estimate()
    assert (e.x, e.y) == pytest.approx((2.0, 0.0), abs=1e-9) and e.stamp == 2.0


def test_yaw_wraps_at_pi():
    f = PoseFilter()
    f.reset(0, 0, math.radians(179), sigma_yaw=math.radians(5), stamp=0.0)
    res = f.update_tag(fix_for((0.0, 0.0, math.radians(-179)), (-2.0, 0.0, 0.0), 0.0))
    assert res.accepted                     # 2 degrees apart, not 358
    assert abs(abs(f.estimate().yaw) - math.pi) < math.radians(2)


def test_a_whole_pose_from_another_source_can_be_a_fix():
    f = PoseFilter()
    f.reset(0, 0, 0, sigma_xy=0.5, sigma_yaw=0.3, stamp=0.0)
    cov = np.diag([0.02 ** 2, 0.02 ** 2, 0.02 ** 2])
    assert f.update_pose(0.3, -0.2, 0.1, cov, 0.0).accepted
    e = f.estimate()
    assert (e.x, e.y, e.yaw) == pytest.approx((0.3, -0.2, 0.1), abs=0.01)
    assert not f.update_pose(5.0, 5.0, 2.0, cov, 0.0).accepted


def test_the_uncertainty_covers_the_error_for_odometry_as_noisy_as_the_model_says():
    rng = np.random.default_rng(3)
    noise, inside = NOISE["legs"], 0
    for _ in range(200):
        f = PoseFilter(noise)
        f.reset(0, 0, 0, sigma_xy=0.01, sigma_yaw=0.001, stamp=0.0)
        true = np.zeros(3)
        for k in range(100):
            ideal = OdomIncrement((k + 1) * 0.05, 0.05, 0.0, 0.01, "legs")
            Q = noise.Q(ideal, 0.05)
            e = rng.normal(0, np.sqrt(np.diag(Q)))
            f.predict(OdomIncrement(ideal.stamp, 0.05 + e[0], e[1], 0.01 + e[2], "legs"))
            c, s = math.cos(true[2]), math.sin(true[2])
            true += [c * 0.05, s * 0.05, 0.01]
        est = f.estimate()
        inside += math.hypot(est.x - true[0], est.y - true[1]) <= 3 * est.sigma_xy
    assert inside >= 190


def test_a_source_can_give_its_own_covariance_and_low_trust_grows_the_noise():
    a, b, c = PoseFilter(), PoseFilter(), PoseFilter()
    for f in (a, b, c):
        f.reset(0, 0, 0, sigma_xy=0.01, sigma_yaw=0.01, stamp=0.0)
    a.predict(OdomIncrement(1.0, 1.0, 0, 0))
    b.predict(OdomIncrement(1.0, 1.0, 0, 0, cov=tuple(map(tuple, np.diag([1.0, 1.0, 0.1])))))
    c.predict(OdomIncrement(1.0, 1.0, 0, 0, trust=0.25))
    assert b.estimate().sigma_xy > 0.99
    assert c.estimate().sigma_xy > 3 * a.estimate().sigma_xy


def test_helpers_for_pose_sources_and_speed_sources():
    # ARKit-like: poses in the source's own frame, turned 90 degrees against the map. Only the step counts.
    inc = increment_between((5.0, 5.0, math.pi / 2), (5.0, 6.0, math.pi / 2 + 0.1), 1.0, "arkit")
    assert (inc.dx, inc.dy, inc.dyaw) == pytest.approx((1.0, 0.0, 0.1)) and inc.source == "arkit"
    v = increment_from_velocity(0.3, 0.0, 0.5, 0.1, 2.0)
    assert (v.dx, v.dy, v.dyaw) == pytest.approx((0.03, 0.0, 0.05)) and v.source == "commanded"


def test_stepper_makes_increments_from_poses_and_skips_a_new_frame():
    step = Stepper("arkit")
    assert step(1.0, 1.0, 0.0, 0.0, frame="a") is None               # the first pose: nothing to compare with
    inc = step(1.1, 1.0, 0.0, 0.033, frame="a")
    assert (inc.dx, inc.dy, inc.dyaw, inc.stamp) == pytest.approx((0.1, 0.0, 0.0, 0.033)) and (inc.source, inc.trust) == ("arkit", 1.0)
    assert step(1.2, 1.0, 0.0, 0.066, ok=False, frame="a").trust == 0.1   # tracking limited
    assert step(-7.0, 3.0, 2.0, 0.1, frame="b") is None              # a new session: a new origin, not a jump
    assert step(-7.0, 3.1, 2.0, 0.133, frame="b").dx == pytest.approx(0.1 * math.sin(2.0))


def test_source_picker_uses_the_best_live_source_and_falls_back():
    p = SourcePicker(("arkit", "legs"), timeout=0.5)
    used = lambda t, src, trust=1.0: p.accept(OdomIncrement(t, 0.01, 0, 0, src, trust=trust))
    assert used(0.00, "legs")            # ARKit not heard yet
    assert used(0.05, "arkit")
    assert not used(0.06, "legs")        # ARKit is alive: the legs wait
    assert not used(0.10, "arkit", trust=0.1)   # ARKit says its tracking is limited
    assert used(0.11, "legs")
    assert used(0.20, "arkit")           # tracking is back
    assert not used(0.21, "legs")
    assert used(1.00, "legs")            # ARKit went silent for more than the timeout
    assert not used(1.0, "wheels")       # not a source in the order


def test_estimate_as_plain_data():
    f = PoseFilter()
    f.reset(1, 2, 0.5, stamp=3.0)
    d = f.estimate().as_dict()
    assert d["x"] == 1 and d["stamp"] == 3.0 and len(d["cov"]) == 3 and d["sources"] == []
    import json
    json.dumps(d)
