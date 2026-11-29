"""The walk uses ONE position: the phone's pose on the map as phonepose places it.

The chain on the bench, all real formats on loopback UDP: fake-phone.py's scan in a saved place ->
scan-to-map.py -> the map; the stand-in robot sends relocalized poses in that place's frame to
medbot's one phone listener (phonepose.PhonePose); nav.phone.PlacedPhone hands the placed pose to the
follower. Nobody clicks "The phone is here". The stand-in's truth is in fake-phone.py's room; it
is turned into map coordinates only to judge the result.
"""

import asyncio
import dataclasses
import math
from contextlib import asynccontextmanager

import pytest

from medbot import phonepose
from medbot.drive import Driver
from medbot.lite3 import Lite3Link
from medbot.nav import bench
from medbot.nav.floor import FloorMap
from medbot.nav.guard import Guard, GuardRules
from medbot.nav.follower import Follower, Outcome
from medbot.nav.phone import PhoneMount, PlacedPhone
from medbot.nav.planner import GridPlanner
from medbot.nav.pose import MapAnchor, Pose2D
from nav_rig import STAND_SIT, VX, fake, simple_codes, velocities

START = (1.0, 1.0, 0.0)  # in fake-phone.py's room: 1 m from the left and front walls, looking along the room's +x
PLACE_ID = "9b2c4f1a-0000-4000-8000-000000000001"


@pytest.fixture(scope="module")
def place(tmp_path_factory):
    yaml_file, to_map = bench.place_map(tmp_path_factory.mktemp("place"))
    return yaml_file, to_map, FloorMap.load(yaml_file)


class Rig:
    pass


@asynccontextmanager
async def rig(place, **robot_options):
    yaml_file, to_map, floor = place
    r = Rig()
    r.to_map, r.floor = to_map, floor
    r.listener = phonepose.PhonePose(phonepose.listen("127.0.0.1:0"))  # medbot's one phone listener, as --phone-pose
    r.listener.tracker.place = phonepose.read_place_frame(yaml_file)  # as --map gives it
    await r.listener.start()
    r.phone = PlacedPhone(r.listener, PhoneMount(forward_m=0.15))
    options = {"phone_place": bench.PLACE_FRAME, "phone_mount": (0.15, 0.0, 0.0)} | robot_options
    r.robot = fake.StandIn(start=(START[0], START[1], math.radians(START[2])), response_s=0.05, **options)
    r.runner = fake.Runner(r.robot, phone_to=("127.0.0.1", r.listener.sock.getsockname()[1]), phone_hz=60.0)
    r.runner.start()
    r.driver = Driver(Lite3Link("127.0.0.1", r.runner.port, auto_mode=True, insecure=True))
    r.driver.start()
    r.tab = object()
    assert r.driver.take(r.tab)
    for _ in range(100):
        if r.listener.tracker.pose is not None:
            break
        await asyncio.sleep(0.01)

    def follower(goal_room, **kw):
        """A plan from where the PLACED phone says the robot is, to a point of the room, and a follower on it."""
        here = r.phone.latest()
        start = here.pose if here is not None else to_map(START[0], START[1])  # no position: the follower must refuse
        goal = to_map(*goal_room)
        plan = GridPlanner().plan(floor, (start.x, start.y), (goal.x, goal.y))
        assert plan.ok, plan.detail
        anchor = r.phone.anchor() or MapAnchor(Pose2D(0, 0, 0), Pose2D(0, 0, 0), "map, not placed")
        return Follower(r.driver, r.phone, anchor, plan.path, max_age_s=r.phone.max_age_s, **kw), goal

    r.follower = follower
    try:
        yield r
    finally:
        await asyncio.sleep(0.05)
        assert STAND_SIT not in simple_codes(r.runner.received)
        await r.driver.close()
        r.runner.stop()
        r.listener.close()


def truly_on_map(r):
    t = r.robot.true
    return r.to_map(t.x, t.y, t.yaw)


async def test_a_planned_path_is_followed_on_the_placed_phone_pose_alone(place, monkeypatch):
    parsed = []
    real_parse = phonepose.parse
    monkeypatch.setattr(phonepose, "parse", lambda data: parsed.append(1) or real_parse(data))  # the one parser
    async with rig(place) as r:
        sample = r.phone.latest()
        assert sample is not None and sample.frame.startswith("map, placed by place")  # by itself: nobody clicked
        assert r.listener.tracker.alignment is None
        true_start = truly_on_map(r)
        assert sample.pose.distance(true_start) < 0.02 and abs(sample.pose.yaw - true_start.yaw) < 0.02
        f, goal = r.follower((3.6, 2.4))  # over the room, with a turn
        result = await asyncio.wait_for(f.run(), 30)
        await asyncio.sleep(0.2)
        assert result.outcome is Outcome.ARRIVED, result.reason
        end = truly_on_map(r)
        assert math.hypot(end.x - goal.x, end.y - goal.y) < 0.25  # truly there, not only believed
        assert len(parsed) > 30


async def test_a_new_session_in_the_saved_place_does_not_end_the_walk(place):
    async with rig(place, phone_reset_at=1.5) as r:  # the app restarts and finds the place again at once
        f, goal = r.follower((3.0, 1.0))
        result = await asyncio.wait_for(f.run(), 30)
        assert result.outcome is Outcome.ARRIVED, result.reason
        assert r.listener.tracker.sessions == 2


@pytest.mark.parametrize(
    "change, says",
    [
        (lambda r: setattr(r.robot, "phone_map", "none"), "has not found the saved place"),
        (lambda r: setattr(r.robot, "phone_loss", (1e9, 1e9)), "limited:insufficient_features"),
        (lambda r: setattr(r.runner, "phone_on", False), "s old"),
        (lambda r: (setattr(r.robot, "phone_place_id", PLACE_ID),
                    setattr(r.listener.tracker, "place", dataclasses.replace(r.listener.tracker.place, place="00000000-0000-4000-8000-000000000000"))),
         "another saved place"),
    ],
    ids=["not-found", "tracking-limited", "stale", "other-place"],
)
async def test_it_refuses_to_move_and_says_why(place, change, says):
    async with rig(place) as r:
        change(r)
        await asyncio.sleep(0.7)  # longer than the page's 0.5 s: what came before is old
        f, _ = r.follower((3.0, 1.0))
        result = await asyncio.wait_for(f.run(), 5)
        await asyncio.sleep(0.2)
        assert result.outcome is Outcome.LOST_POSE and says in result.reason, result.reason
        assert not any(c == VX and v != 0.0 for c, v in velocities(r.runner.received))  # it never moved
        assert truly_on_map(r).distance(r.to_map(START[0], START[1])) < 0.01


async def test_it_stops_when_the_phone_loses_the_place_mid_walk(place):
    async with rig(place) as r:
        f, _ = r.follower((4.5, 1.0))
        walk = asyncio.create_task(f.run())
        await asyncio.sleep(1.5)
        r.robot.phone_map = "none"  # after an interruption, ARKit looks for the place again
        result = await asyncio.wait_for(walk, 5)
        await asyncio.sleep(0.3)  # let the stop frames land
        assert result.outcome is Outcome.LOST_POSE and "has not found the saved place" in result.reason, result.reason
        assert r.robot.vel == pytest.approx([0.0, 0.0, 0.0], abs=1e-3) and not r.driver.moving


async def test_the_distance_ahead_comes_from_the_same_pose(place):
    async with rig(place, phone_obstacle=(0.5, 1.4, 0)) as r:  # 0.5 s into the walk, something 1.4 m ahead, and it stays
        f, _ = r.follower((4.5, 1.0), front_wait_s=1.0)
        walk = asyncio.create_task(f.run())
        for _ in range(100):
            await asyncio.sleep(0.05)
            s = r.phone.latest()
            if s.front_m is not None:
                assert s.front_m == r.listener.tracker.pose.front  # the placed pose's own "front"
                break
        result = await asyncio.wait_for(walk, 20)
        await asyncio.sleep(0.2)
        assert result.outcome is Outcome.BLOCKED and "ahead" in result.reason
        forward = [v for c, v in velocities(r.runner.received) if c == VX]
        assert max(forward) > 0.25 and any(0.05 < v < 0.2 for v in forward)  # slowed below 1 m
        walked = r.robot.true.x - START[0]
        stop_front = GuardRules().stop_m + GuardRules().length_m / 2 + GuardRules().margin_m  # the phone at the centre: 0.905 m
        assert 0.15 + 1.4 - stop_front - 0.05 < walked < 0.15 + 1.4 - stop_front + 0.15  # stood still short of it


async def test_a_person_who_steps_in_from_the_side_stops_the_robot(place):
    """The bench case of docs/autonomy.md: the phone's sectors (fake-robot.py --phone-sectors) and a person who
    steps onto the robot's line 1.5 m ahead, from 1.2 m to the left, at 1 m/s. The walk stops short of them,
    and ends "blocked" once they stay longer than wait_s."""
    rules = GuardRules()
    async with rig(place, phone_sectors=True, phone_person=(1.0, 1.5, 1.2, 1.0)) as r:
        guard = Guard(rules, r.phone.mount, require=True)
        f, _ = r.follower((4.5, 1.0), guard=guard, front_wait_s=rules.wait_s)
        walk = asyncio.create_task(f.run())
        stood = None
        while not walk.done():
            await asyncio.sleep(0.02)
            if r.robot.person is not None and stood is None and f.verdict is not None and f.verdict.stopped:
                stood = asyncio.get_running_loop().time()
        result = await walk
        await asyncio.sleep(0.3)
        assert result.outcome is Outcome.BLOCKED and "something" in result.reason and "ahead along the way" in result.reason, result.reason
        t, (px, py) = r.robot.true, r.robot.person[:2]
        gap = math.hypot(px - t.x, py - t.y) - r.robot.PERSON_R - rules.length_m / 2  # the body's front to the person
        assert abs(py - t.y) < 0.05  # they stand on the robot's line
        assert rules.margin_m < gap < rules.slow_m, gap  # it stood still short of them (0.61 m on the bench), by more than the margin
        assert r.robot.walked > 0.3  # it had walked before they came
        print(f"person bench: walked {r.robot.walked:.2f} m, stood {gap:.2f} m from the person (body front to person)")
