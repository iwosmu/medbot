"""The follower against the stand-in robot: real UDP on loopback, the real Driver, the real report format."""

import asyncio
import math
import time
from contextlib import asynccontextmanager

import pytest

from medbot.drive import Driver, Moving
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.deadreckon import DeadReckoning
from medbot.nav.guard import GuardRules
from medbot.nav.follower import Follower, Limits, Outcome, Turner
from medbot import phonepose
from medbot.nav.phone import PlacedPhone
from medbot.nav.pose import MapAnchor, Pose2D
from medbot.nav.reports import ReportListener
from nav_rig import STAND_SIT, VX, VY, YAW, fake, simple_codes, velocities

START = Pose2D(2.0, 1.0, math.radians(90))  # on the map; the odometry starts somewhere else
ODOM = (-4.0, 7.0, math.radians(-30))


class Rig:
    pass


@asynccontextmanager
async def rig(full_stick=FullStick(), source="reports", **robot_options):
    r = Rig()
    r.reports, r.listener = ReportListener(), phonepose.PhonePose(phonepose.listen("127.0.0.1:0"))  # medbot's one phone listener
    report_port = await r.reports.start("127.0.0.1", 0)
    await r.listener.start()
    phone_port = r.listener.sock.getsockname()[1]
    r.phone = PlacedPhone(r.listener)
    r.robot = fake.StandIn(start=(START.x, START.y, START.yaw), odom_start=ODOM, response_s=0.05, **robot_options)
    r.runner = fake.Runner(r.robot, reports_to=("127.0.0.1", report_port), phone_to=("127.0.0.1", phone_port), phone_hz=60.0)
    r.runner.start()
    r.link = Lite3Link("127.0.0.1", r.runner.port, full_stick, auto_mode=True, insecure=True)
    r.driver = Driver(r.link)
    r.driver.start()
    r.tab = object()  # the browser tab that drives
    assert r.driver.take(r.tab)
    r.source = {"reports": r.reports, "phone": r.phone, "guess": DeadReckoning(r.driver)}[source]
    for _ in range(100):
        if r.reports.latest() is not None and r.listener.tracker.pose is not None:
            break
        await asyncio.sleep(0.01)
    if source == "phone":
        r.listener.tracker.set_alignment(START.x, START.y, START.yaw, None, r.listener.clock())  # "The phone is here" at the start
        r.anchor = r.phone.anchor()
    else:
        r.anchor = MapAnchor.at(START, r.source.latest())

    def follower(path, **options):
        if source == "phone":
            options.setdefault("max_age_s", r.phone.max_age_s)
        return Follower(r.driver, r.source, r.anchor, path, **options)

    r.follower = follower
    try:
        yield r
    finally:
        await asyncio.sleep(0.05)
        assert STAND_SIT not in simple_codes(r.runner.received)  # in every test: the follower never sends stand/sit
        await r.driver.close()
        r.runner.stop()
        r.reports.close()
        r.listener.close()


def ahead(metres: float) -> list[tuple[float, float]]:
    """A straight path from START along its heading (+y on the map)."""
    n = max(1, round(metres / 0.1))
    return [(START.x, START.y + metres * k / n) for k in range(n + 1)]


async def settle(r, seconds=0.4) -> list[bytes]:
    """Let the wire go quiet, then hand back what came in that time."""
    await asyncio.sleep(0.1)
    before = len(r.runner.received)
    await asyncio.sleep(seconds)
    return r.runner.received[before:]


async def test_it_walks_to_the_goal_stops_and_reports_arrived():
    async with rig() as r:
        result = await asyncio.wait_for(r.follower(ahead(1.0)).run(), 15)
        assert result.outcome is Outcome.ARRIVED
        await asyncio.sleep(0.3)
        true = r.robot.true
        assert math.hypot(true.x - START.x, true.y - (START.y + 1.0)) < 0.20  # the tolerance is 0.15 m
        assert result.pose.distance(true) < 0.05  # belief and truth agree: no drift here
        assert r.robot.vel == pytest.approx([0.0, 0.0, 0.0], abs=1e-3) and not r.driver.moving and not r.driver.auto
        got = r.runner.received
        assert velocities(got)[-9:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)] * 3  # the normal stop: three zeros ...
        assert simple_codes(got)[-1] == 0x21010C02  # ... and manual mode, the robot handed back
        assert STAND_SIT not in simple_codes(got)
        assert velocities(await settle(r)) == []  # and then silence
        assert 0.8 < result.believed_m < 1.2 and len(result.track) > 10


async def test_a_goal_behind_the_robot_it_turns_first_and_that_is_not_a_stall():
    async with rig() as r:
        behind = [(START.x, START.y - 0.1 * k) for k in range(9)]  # straight behind: a half turn at 0.5 rad/s takes over 6 s
        result = await asyncio.wait_for(r.follower(behind).run(), 30)
        assert result.outcome is Outcome.ARRIVED and result.seconds > 6.0
        await asyncio.sleep(0.2)
        assert math.hypot(r.robot.true.x - START.x, r.robot.true.y - (START.y - 0.8)) < 0.2


async def test_a_robot_that_does_not_turn_when_told_to_is_blocked():
    async with rig() as r:
        r.robot.cmd_timeout_s = -1.0  # it obeys nothing
        behind = [(START.x, START.y - 0.1 * k) for k in range(9)]
        result = await asyncio.wait_for(r.follower(behind, stall_s=1.0).run(), 5)
        assert result.outcome is Outcome.BLOCKED and "no progress" in result.reason


@pytest.mark.parametrize("full", [FullStick(0.6, 0.3, 1.0), FullStick(1.5, 1.0, 2.0), FullStick(0.3, 0.15, 0.5)])
async def test_its_own_speed_cap_holds_whatever_full_stick_is(full):
    async with rig(full_stick=full) as r:
        # A path with a corner and a sideways end, so all three axes are used.
        path = [*ahead(0.8), *[(START.x - 0.1 * k, START.y + 0.8) for k in range(1, 7)]]
        result = await asyncio.wait_for(r.follower(path).run(), 30)
        assert result.outcome is Outcome.ARRIVED
        sent = velocities(r.runner.received)
        top = {code: max(abs(v) for c, v in sent if c == code) for code in (VX, VY, YAW)}
        assert top[VX] <= 0.3 + 1e-9 and top[VY] <= 0.15 + 1e-9 and top[YAW] <= 0.5 + 1e-9
        assert top[VX] > 0.25 and top[YAW] > 0.4  # and it does use its cap: not slower by accident


async def test_a_lower_full_stick_makes_it_slower_never_faster():
    async with rig(full_stick=FullStick(0.1, 0.05, 0.2)) as r:
        walk = asyncio.create_task(r.follower(ahead(1.0)).run())
        await asyncio.sleep(1.5)
        r.driver.stop()
        await walk
        assert max(abs(v) for c, v in velocities(r.runner.received) if c == VX) == pytest.approx(0.1)


async def test_a_custom_cap_is_obeyed():
    async with rig() as r:
        result = await asyncio.wait_for(r.follower(ahead(0.5), limits=Limits(vx=0.12, vy=0.05, yaw=0.2)).run(), 20)
        assert result.outcome is Outcome.ARRIVED
        assert max(abs(v) for c, v in velocities(r.runner.received) if c == VX) <= 0.12 + 1e-9


async def test_stale_reports_stop_the_robot_and_give_up_the_goal():
    async with rig() as r:
        walk = asyncio.create_task(r.follower(ahead(3.0), max_age_s=0.3).run())
        await asyncio.sleep(1.0)
        assert r.robot.vel[0] > 0.2
        r.runner.reports_on = False  # the reports stop coming
        cut = time.monotonic()
        result = await asyncio.wait_for(walk, 3)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.LOST_POSE and "old" in result.reason
        assert 0.25 < time.monotonic() - cut < 0.6
        assert velocities(r.runner.received)[-3:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)]
        r.runner.reports_on = True  # the reports come back: the goal does NOT resume
        assert velocities(await settle(r, 0.6)) == [] and not r.driver.moving
        assert r.robot.vel == pytest.approx([0.0, 0.0, 0.0], abs=1e-3)


# --- 2026-11-29: a short gap holds the goal (a real walk: --walk-hold-s), a long one ends it ---------------


async def test_a_short_gap_in_the_pose_holds_the_robot_and_it_goes_on_by_itself():
    async with rig() as r:
        f = r.follower(ahead(2.0), max_age_s=0.3, hold_s=2.5)
        walk = asyncio.create_task(f.run())
        await asyncio.sleep(1.0)
        r.runner.reports_on = False  # a gap of 1 s, as through the relay
        await asyncio.sleep(0.7)
        assert f.holding == "no fresh position" and not walk.done()
        assert r.robot.vel == pytest.approx([0.0, 0.0, 0.0], abs=1e-3)  # it stands
        assert r.driver.moving or r.driver.auto  # the goal keeps its token: the dead-man is fed with zeros
        r.runner.reports_on = True
        result = await asyncio.wait_for(walk, 15)
        assert result.outcome is Outcome.ARRIVED and f.holding is None
        assert f.holds and f.holds[0]["why"] == "no fresh position" and f.holds[0]["resumed"] and 0.4 < f.holds[0]["seconds"] < 1.5


async def test_a_gap_longer_than_hold_s_ends_the_goal_as_before():
    async with rig() as r:
        f = r.follower(ahead(3.0), max_age_s=0.3, hold_s=0.8)
        walk = asyncio.create_task(f.run())
        await asyncio.sleep(1.0)
        r.runner.reports_on = False
        cut = time.monotonic()
        result = await asyncio.wait_for(walk, 3)
        assert result.outcome is Outcome.LOST_POSE and "held for 0.8 s (--walk-hold-s) and the pose did not come back" in result.reason
        assert 0.6 < time.monotonic() - cut < 1.3
        r.runner.reports_on = True  # the reports come back: the goal does NOT resume
        assert velocities(await settle(r, 0.6)) == [] and not r.driver.moving


async def test_a_pose_that_moved_during_the_gap_ends_the_goal():
    async with rig() as r:
        f = r.follower(ahead(3.0), max_age_s=0.3, hold_s=2.5, hold_move_m=0.02)  # the robot coasts more than 2 cm to a stand
        walk = asyncio.create_task(f.run())
        await asyncio.sleep(1.0)
        r.runner.reports_on = False
        await asyncio.sleep(0.8)
        assert f.holding == "no fresh position"
        r.runner.reports_on = True
        result = await asyncio.wait_for(walk, 3)
        assert result.outcome is Outcome.LOST_POSE and "the pose moved" in result.reason and "(limit 0.02 m)" in result.reason


async def test_a_stop_during_a_hold_ends_the_goal():
    async with rig() as r:
        f = r.follower(ahead(3.0), max_age_s=0.3, hold_s=2.5)
        walk = asyncio.create_task(f.run())
        await asyncio.sleep(1.0)
        r.runner.reports_on = False
        await asyncio.sleep(0.6)
        assert f.holding == "no fresh position"
        assert r.driver.stop()
        result = await asyncio.wait_for(walk, 2)
        assert result.outcome is Outcome.CANCELLED
        r.runner.reports_on = True
        assert velocities(await settle(r, 0.6)) == [] and not r.driver.moving


async def test_no_view_ahead_holds_the_robot_then_ends_blocked():
    from medbot.nav.guard import Guard
    from medbot.nav.phone import PhoneMount

    async with rig(source="phone") as r:
        assert r.phone.latest().front_m is None  # the stand-in's phone sends no report ahead
        f = r.follower(ahead(1.0), guard=Guard(GuardRules(), PhoneMount(), require=True), hold_s=0.8)
        result = await asyncio.wait_for(f.run(), 5)
        assert result.outcome is Outcome.BLOCKED and "for 0.8 s: nothing ahead of the robot is seen" in result.reason
        assert all(v == 0.0 for _, v in velocities(r.runner.received))  # it never moved
        assert f.holds == [] or f.holds[-1]["why"] == "no fresh view ahead"


async def test_no_pose_at_all_means_it_never_moves():
    async with rig() as r:
        class Nothing:
            name = "nothing"

            def latest(self):
                return None

        r.source = Nothing()
        r.anchor = MapAnchor(START, Pose2D(0, 0, 0))
        result = await asyncio.wait_for(r.follower(ahead(1.0)).run(), 2)
        assert result.outcome is Outcome.LOST_POSE and velocities(r.runner.received)[:1] in ([], [(VX, 0.0)])
        assert all(v == 0.0 for _, v in velocities(r.runner.received))


async def test_a_pose_jump_stops_the_robot():
    async with rig() as r:
        walk = asyncio.create_task(r.follower(ahead(3.0)).run())
        await asyncio.sleep(1.0)
        r.robot.odom = r.robot.odom.then(Pose2D(0.0, 0.8, 0.0))  # the odometry leaps 0.8 m (a reset, a slip)
        result = await asyncio.wait_for(walk, 2)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.LOST_POSE and "jumped" in result.reason
        assert all(v == 0.0 for _, v in velocities(await settle(r)))
        assert not r.driver.moving


async def test_a_heading_jump_stops_the_robot():
    async with rig() as r:
        walk = asyncio.create_task(r.follower(ahead(3.0)).run())
        await asyncio.sleep(1.0)
        r.robot.odom = r.robot.odom.then(Pose2D(0.0, 0.0, 1.0))
        result = await asyncio.wait_for(walk, 2)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.LOST_POSE and "jumped" in result.reason


async def cancelled_by(r, act, reason_has: str):
    f = r.follower(ahead(3.0))
    walk = asyncio.create_task(f.run())
    await asyncio.sleep(1.0)
    assert r.driver.auto and r.robot.vel[0] > 0.2
    mark = len(r.runner.received)
    await act()
    result = await asyncio.wait_for(walk, 1)
    assert result.outcome is Outcome.CANCELLED and reason_has in result.reason
    await asyncio.sleep(0.15)
    assert not r.driver.auto
    return f, mark


async def test_a_teleop_command_cancels_the_goal_and_teleop_drives_on():
    async with rig() as r:
        async def act():
            assert r.driver.command(r.tab, 0.0, 0.0, 1.0)  # the operator turns left

        f, mark = await cancelled_by(r, act, "driving tab")
        after = velocities(r.runner.received[mark:])
        assert after[:3] == [(VX, 0.0), (VY, 0.0), (YAW, 1.0)]  # teleop's own command at ITS full stick, at once
        for _ in range(5):  # the operator keeps turning: nothing of the goal comes back
            await asyncio.sleep(0.1)
            r.driver.command(r.tab, 0.0, 0.0, 1.0)
        after = velocities(r.runner.received[mark:])
        assert all(v == 0.0 for c, v in after if c in (VX, VY)) and all(v == 1.0 for c, v in after if c == YAW)
        assert r.driver.moving and r.robot.vel[2] > 0.9  # the follower sent no stop over teleop's turn
        r.driver.command(r.tab, 0, 0, 0)
        assert velocities(await settle(r)) == []  # the goal does not resume by itself
        assert f.step().outcome is Outcome.CANCELLED  # even when asked to go on, the dead goal sends nothing
        assert velocities(await settle(r, 0.2)) == []


async def test_a_zero_command_from_the_tab_cancels_and_stops():
    async with rig() as r:
        async def act():
            r.driver.command(r.tab, 0, 0, 0)

        _, mark = await cancelled_by(r, act, "driving tab")
        assert velocities(r.runner.received[mark:]) == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)] * 3
        assert velocities(await settle(r)) == [] and r.robot.vel[0] < 0.01


async def test_the_stop_route_cancels_the_goal():
    async with rig() as r:
        async def act():
            assert r.driver.stop()  # what POST /api/stop and the tab's "stop" message call

        _, mark = await cancelled_by(r, act, "stop")
        assert velocities(r.runner.received[mark:]) == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)] * 3
        assert velocities(await settle(r)) == [] and r.robot.vel[0] < 0.01


async def test_a_closed_socket_cancels_the_goal():
    async with rig() as r:
        async def act():
            r.driver.leave(r.tab)  # what the server does when the tab's socket closes

        _, mark = await cancelled_by(r, act, "tab closed")
        assert velocities(r.runner.received[mark:]) == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)] * 3
        assert velocities(await settle(r)) == [] and r.driver.owner is None


async def test_server_shutdown_cancels_the_goal():
    async with rig() as r:
        async def act():
            await r.driver.close()  # the server's shutdown

        _, mark = await cancelled_by(r, act, "shuts down")
        await asyncio.sleep(0.2)
        assert velocities(r.runner.received[mark:])[-3:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)]
        assert r.robot.vel[0] < 0.05
        r.link._sock = None  # closed by the driver; the fixture's own close must not fail


async def test_the_deadman_covers_the_follower():
    """The follower's task hangs: no command comes, and the Driver's dead-man stops the robot within its 300 ms."""
    async with rig() as r:
        f = r.follower(ahead(3.0))
        assert f.start() is None
        for _ in range(20):
            assert f.step() is None
            await asyncio.sleep(0.05)
        assert r.robot.vel[0] > 0.2
        hung = time.monotonic()  # from here nobody calls step()
        while r.driver.moving:
            await asyncio.sleep(0.01)
        assert 0.25 < time.monotonic() - hung < 0.5
        stop = [(VX, 0.0), (VY, 0.0), (YAW, 0.0)]
        on_the_way = time.monotonic() + 0.2  # the stop's last datagrams may not have reached the stand-in yet
        while velocities(r.runner.received)[-3:] != stop and time.monotonic() < on_the_way:
            await asyncio.sleep(0.01)
        assert velocities(r.runner.received)[-3:] == stop
        result = f.step()  # the follower wakes up: its goal is gone, nothing is sent
        assert result.outcome is Outcome.CANCELLED and "dead-man" in result.reason
        assert velocities(await settle(r)) == []


async def test_a_goal_is_refused_while_teleop_moves_the_robot_and_one_goal_at_a_time():
    async with rig() as r:
        r.driver.command(r.tab, 0.5, 0, 0)
        result = await r.follower(ahead(1.0)).run()
        assert result.outcome is Outcome.CANCELLED and "refused" in result.reason
        assert r.driver.moving  # teleop was not disturbed
        r.driver.stop()
        first = r.follower(ahead(3.0))
        assert first.start() is None
        second = await r.follower(ahead(1.0)).run()
        assert second.outcome is Outcome.CANCELLED and r.driver.auto  # the first goal still holds
        with pytest.raises(Moving):
            first.step()
            r.driver.stand_sit()  # stand/sit stays refused while the follower walks
        r.driver.stop()


async def test_the_driver_ignores_a_dead_token():
    async with rig() as r:
        cancelled = []
        token = r.driver.engage(cancelled.append)
        assert r.driver.auto_command(token, 0.2, 0, 0) and r.driver.moving
        r.driver.stop()
        assert cancelled == ["stop"]
        await asyncio.sleep(0.15)  # the stop's own frames first
        mark = len(r.runner.received)
        assert not r.driver.auto_command(token, 0.2, 0, 0) and not r.driver.release(token)
        assert not r.driver.auto_command(object(), 0.2, 0, 0)
        await asyncio.sleep(0.1)
        assert r.runner.received[mark:] == [] and not r.driver.moving
        with pytest.raises(ValueError):
            r.driver.auto_command(r.driver.engage(cancelled.append), float("nan"), 0, 0)


async def test_blocked_when_the_robot_does_not_get_closer():
    async with rig() as r:
        r.robot.require_auto = True
        walk = asyncio.create_task(r.follower(ahead(3.0), stall_s=1.0).run())
        await asyncio.sleep(0.5)
        r.robot.cmd_timeout_s = -1.0  # the robot stops obeying (a wall, the vendor's pad took it back)
        result = await asyncio.wait_for(walk, 4)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.BLOCKED and "no progress" in result.reason
        assert velocities(r.runner.received)[-3:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)]


async def test_blocked_when_it_is_far_off_the_path():
    async with rig() as r:
        path = [(START.x + 1.5, START.y + k * 0.1) for k in range(20)]  # a path that starts 1.5 m to the side
        result = await asyncio.wait_for(r.follower(path).run(), 2)
        assert result.outcome is Outcome.BLOCKED and "off the path" in result.reason
        assert all(v == 0.0 for _, v in velocities(r.runner.received))


async def test_dead_reckoning_is_a_guess_and_only_good_for_a_short_move():
    async with rig(source="guess") as r:
        sample = r.source.latest()
        assert sample.guess_m == 0.0 and sample.quality == "guess"
        short = await asyncio.wait_for(r.follower(ahead(0.8)).run(), 15)
        assert short.outcome is Outcome.ARRIVED
        await asyncio.sleep(0.3)
        assert math.hypot(r.robot.true.x - START.x, r.robot.true.y - (START.y + 0.8)) < 0.3  # roughly there
        grown = r.source.latest()
        assert grown.guess_m > 0.5 and grown.sigma_m > sample.sigma_m  # the stated error grows with the distance
        long = await asyncio.wait_for(r.follower([(START.x, START.y + 0.8 + 0.1 * k) for k in range(40)], guess_limit_m=1.0).run(), 15)
        assert long.outcome is Outcome.LOST_POSE and "guess" in long.reason
        await asyncio.sleep(0.15)
        assert 0.9 < long.believed_m < 1.2
        assert velocities(r.runner.received)[-3:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)]


async def test_dead_reckoning_adds_up_what_the_driver_has_in_force():
    async with rig(source="guess") as r:
        r.driver.command(r.tab, 0.5, 0, 0)  # teleop: half of full stick 0.6 m/s
        for _ in range(10):
            await asyncio.sleep(0.05)
            r.driver.command(r.tab, 0.5, 0, 0)
            r.source.latest()
        r.driver.stop()
        guess = r.source.latest()
        assert guess.pose.x == pytest.approx(0.15, abs=0.03) and guess.guess_m == pytest.approx(0.15, abs=0.03)
        await asyncio.sleep(0.5)
        assert r.source.latest().pose.x == guess.pose.x  # standing still adds nothing


async def test_phone_source_short_tracking_loss_is_survived_long_loss_is_lost_pose():
    async with rig(source="phone", phone_loss=(1.2, 0.2)) as r:  # 0.2 s of "limited" every 1.2 s
        result = await asyncio.wait_for(r.follower(ahead(1.2)).run(), 15)
        assert result.outcome is Outcome.ARRIVED
        await asyncio.sleep(0.3)
        assert math.hypot(r.robot.true.x - START.x, r.robot.true.y - (START.y + 1.2)) < 0.25
    async with rig(source="phone") as r:
        walk = asyncio.create_task(r.follower(ahead(3.0)).run())
        await asyncio.sleep(1.0)
        r.robot.phone_loss = (1e9, 1e9)  # tracking is limited from now on
        result = await asyncio.wait_for(walk, 2)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.LOST_POSE and "limited:insufficient_features" in result.reason
        assert all(v == 0.0 for _, v in velocities(await settle(r)))


async def test_phone_session_restart_voids_the_start_pose():
    """The operator placed the phone; a new session drops that place (phonepose), so the walk ends with the reason."""
    async with rig(source="phone") as r:
        walk = asyncio.create_task(r.follower(ahead(3.0)).run())
        await asyncio.sleep(1.0)
        r.robot._new_session()
        result = await asyncio.wait_for(walk, 2)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.LOST_POSE and "not placed on the map" in result.reason
        assert not r.driver.moving


async def test_the_operator_placing_the_phone_again_mid_walk_ends_the_walk():
    async with rig(source="phone") as r:
        walk = asyncio.create_task(r.follower(ahead(3.0)).run())
        await asyncio.sleep(1.0)
        r.listener.tracker.set_alignment(5.0, 5.0, 0.0, None, r.listener.clock())
        result = await asyncio.wait_for(walk, 2)
        assert result.outcome is Outcome.LOST_POSE and "new frame" in result.reason


async def test_something_ahead_slows_it_then_stops_it_then_blocked():
    async with rig(source="phone", phone_obstacle=(0.5, 1.4, 0)) as r:  # 0.5 s into the walk: something 1.4 m ahead, and it stays
        result = await asyncio.wait_for(r.follower(ahead(3.0), front_wait_s=1.0).run(), 20)
        assert result.outcome is Outcome.BLOCKED and "ahead" in result.reason
        await asyncio.sleep(0.3)
        walked = r.robot.true.y - START.y
        # The stand-in's phone sits at the body's centre; the guard stops 0.5 m before the body grown by
        # 0.1 m (0.405 m from the centre): when "front" reads under 0.905 m.
        stop_front = GuardRules().stop_m + GuardRules().length_m / 2 + GuardRules().margin_m
        assert 0.15 + 1.4 - stop_front - 0.05 < walked < 0.15 + 1.4 - stop_front + 0.15  # it stopped short of the thing, not in it
        forward = [v for c, v in velocities(r.runner.received) if c == VX]
        assert max(forward) > 0.25 and any(0.05 < v < 0.2 for v in forward)  # full speed first, then slower
        assert velocities(r.runner.received)[-3:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)]


async def test_something_ahead_that_goes_away_lets_it_walk_on():
    async with rig(source="phone", phone_obstacle=(0.5, 0.55, 3.0)) as r:  # someone steps in front for 3 s
        f = r.follower(ahead(1.6), front_wait_s=5.0)
        walk = asyncio.create_task(f.run())
        await asyncio.sleep(2.5)
        assert f.sent == (0.0, 0.0, 0.0) and r.driver.auto  # standing, waiting, still holding the goal
        assert r.robot.true.y - START.y < 0.8
        result = await asyncio.wait_for(walk, 15)
        await asyncio.sleep(0.15)
        assert result.outcome is Outcome.ARRIVED


async def test_no_front_reading_changes_nothing():
    async with rig(source="phone") as r:
        assert r.phone.latest().front_m is None
        result = await asyncio.wait_for(r.follower(ahead(0.6)).run(), 10)
        assert result.outcome is Outcome.ARRIVED


# --- the turn on the spot (Lead to safety looks back: nav/follower.py Turner) -----------------------------


def turner(r, heading, **options):
    return Turner(r.driver, r.source, r.anchor, heading, **options)


async def test_the_turn_on_the_spot_faces_the_heading_moves_no_metre_and_ends_with_the_normal_stop():
    async with rig() as r:
        back = START.yaw + math.pi  # look back, as a lead does after each leg
        result = await asyncio.wait_for(turner(r, back, limits=Limits(vx=0.0, vy=0.0, yaw=0.3)).run(), 30)
        assert result.outcome is Outcome.ARRIVED and "deg from the heading asked" in result.reason
        await asyncio.sleep(0.3)
        true = r.robot.true
        assert abs(math.remainder(true.yaw - back, math.tau)) < 0.2
        assert math.hypot(true.x - START.x, true.y - START.y) < 0.05  # on the spot
        got = r.runner.received
        assert all(v == 0.0 for c, v in velocities(got) if c in (VX, VY))  # nothing but a turn ...
        assert max(abs(v) for c, v in velocities(got) if c == YAW) <= 0.3 / FullStick().yaw + 1e-6  # ... at most 0.3 rad/s
        assert velocities(got)[-9:] == [(VX, 0.0), (VY, 0.0), (YAW, 0.0)] * 3 and not r.driver.auto


async def test_a_turn_that_moves_the_steered_point_asks_about_the_mount():
    async with rig() as r:
        result = await asyncio.wait_for(turner(r, START.yaw + math.pi, limits=Limits(vx=0.0, vy=0.0, yaw=0.3), drift_m=-1.0).run(), 5)
        assert result.outcome is Outcome.BLOCKED and result.reason.startswith("the steered point moved ") and result.reason.endswith("is --phone-mount right?")


async def test_a_robot_that_does_not_turn_ends_the_turn_blocked():
    async with rig() as r:
        r.robot.cmd_timeout_s = -1.0  # it obeys nothing
        result = await asyncio.wait_for(turner(r, START.yaw + math.pi, stall_s=1.0).run(), 10)
        assert result.outcome is Outcome.BLOCKED and "did not change" in result.reason


async def test_a_teleop_command_and_the_stop_route_cancel_the_turn():
    async with rig() as r:
        t = turner(r, START.yaw + math.pi, limits=Limits(vx=0.0, vy=0.0, yaw=0.3))
        turn = asyncio.create_task(t.run())
        await asyncio.sleep(1.0)
        assert r.driver.auto
        assert r.driver.command(r.tab, 0.0, 0.0, 0.0)  # the operator's zero: teleop wins
        result = await asyncio.wait_for(turn, 1)
        assert result.outcome is Outcome.CANCELLED and "driving tab" in result.reason
        t2 = turner(r, START.yaw + math.pi)
        turn = asyncio.create_task(t2.run())
        await asyncio.sleep(0.5)
        t2.halt("Stop in the panel")
        result = await asyncio.wait_for(turn, 1)
        assert result.outcome is Outcome.CANCELLED and result.reason == "Stop in the panel"
