"""Phone pose v1: the decoder, the mount (6-DoF pose -> x, y, yaw on the floor), the listener."""

import asyncio
import json
import math

import pytest

from medbot.nav import phone
from medbot.nav.phone import PhoneMount
from medbot.nav.pose import MapAnchor, Pose2D
from nav_rig import fake

IDENTITY = (0.0, 0.0, 0.0, 1.0)


def about_y(angle):  # a turn to the left about ARKit's up axis
    return (0.0, math.sin(angle / 2), 0.0, math.cos(angle / 2))


def about_x(angle):
    return (math.sin(angle / 2), 0.0, 0.0, math.cos(angle / 2))


def about_z(angle):
    return (0.0, 0.0, math.sin(angle / 2), math.cos(angle / 2))


def mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def msg(**changes) -> bytes:
    m = {"v": 1, "t": "pose", "seq": 3, "session": "s1", "ts": 1.5, "wall": 1.7e9, "p": [1, 2, 3], "q": [0, 0, 0, 1], "track": "normal", "map": "none"}
    m.update(changes)
    return json.dumps({k: v for k, v in m.items() if v is not ...}).encode()


def test_decode_v1_and_ignore_unknown_keys():
    m = phone.decode(msg(extra={"a": 1}, front=0.8), at=5.0)
    assert (m.seq, m.session, m.ts, m.p, m.q, m.track, m.map, m.at, m.front) == (3, "s1", 1.5, (1.0, 2.0, 3.0), IDENTITY, "normal", "none", 5.0, 0.8)
    assert phone.decode(msg()).front is None and phone.decode(msg(front=None)).front is None
    assert phone.decode(msg(front=-1)).front is None and phone.decode(msg(front="near")).front is None
    assert phone.decode(phone.encode(7, "abc", 2.0, (1, 2, 3), IDENTITY, front=None)).seq == 7


def test_decode_drops_what_is_not_a_v1_pose():
    for bad in (msg(v=2), msg(v="1"), msg(v=True), msg(t="other"), msg(p=[1, 2]), msg(p=[1, 2, "3"]), msg(q=[0, 0, 0]), msg(q=[0, 0, 0, 2]),
                msg(q=[0, 0, 0, float("nan")]), msg(seq="3"), msg(seq=1.5), msg(session=""), msg(session=...), msg(track=...), msg(ts=None),
                b"", b"[1,2]", b"\xff\xfe", b"/uuid/arkitposition"):  # fmt: skip
        assert phone.decode(bad) is None
    hello = phone.decode(json.dumps({"v": 1, "t": "hello", "session": "s", "device": "iPhone17,2", "app": "0.1", "rate": 30, "mount": "landscape_left"}).encode())
    assert isinstance(hello, dict) and hello["mount"] == "landscape_left"


def test_mount_turns_a_camera_pose_into_the_robots_floor_pose():
    mount = PhoneMount()
    # A new session: the camera looks along ARKit's -z, which is +Y on the session's floor.
    pose, ok = mount.floor_pose((0.0, 1.2, 0.0), IDENTITY)
    assert ok and pose.x == pytest.approx(0) and pose.y == pytest.approx(0) and pose.yaw == pytest.approx(math.pi / 2)
    # One metre along -z is one metre forward for that camera; ARKit's height is not on the floor.
    pose, _ = mount.floor_pose((0.0, 1.2, -1.0), IDENTITY)
    assert (pose.x, pose.y) == pytest.approx((0.0, 1.0))
    # A turn to the left about the up axis is a turn to the left on the floor.
    pose, _ = mount.floor_pose((0.0, 0.0, 0.0), about_y(math.radians(30)))
    assert pose.yaw == pytest.approx(math.pi / 2 + math.radians(30))


def test_heading_does_not_depend_on_tilt_or_on_which_landscape():
    mount = PhoneMount()
    heading = about_y(math.radians(-40))
    want = math.pi / 2 - math.radians(40)
    for tilt in (-30, 0, 20, 45):
        for roll in (0, 90, -90, 180):  # portrait, the two landscapes, upside down: a roll about the camera's own axis
            q = mul(mul(heading, about_x(math.radians(tilt))), about_z(math.radians(roll)))
            pose, ok = mount.floor_pose((0.0, 0.0, 0.0), q)
            assert ok and pose.yaw == pytest.approx(want)
    _, ok = mount.floor_pose((0.0, 0.0, 0.0), mul(heading, about_x(math.radians(-80))))  # looking at the floor
    assert not ok


def test_mount_offset_gives_the_robots_centre_not_the_cameras():
    mount = PhoneMount(forward_m=0.2, left_m=0.05, look_yaw=math.radians(10))
    robot = Pose2D(3.0, -1.0, math.radians(120))
    camera = robot.then(Pose2D(0.2, 0.05, math.radians(10)))
    q = about_y(camera.yaw - math.pi / 2)
    pose, ok = mount.floor_pose((camera.x, 0.4, -camera.y), q)
    assert ok and (pose.x, pose.y, pose.yaw) == pytest.approx((robot.x, robot.y, robot.yaw))


async def test_listener_orders_by_seq_and_a_new_session_is_a_new_frame():
    listener = phone.PhoneListener()
    port = await listener.start("127.0.0.1", 0)
    loop = asyncio.get_running_loop()
    tx, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, remote_addr=("127.0.0.1", port))

    async def send(**kw):
        tx.sendto(msg(**kw))
        await asyncio.sleep(0.02)

    assert listener.latest() is None
    await send(seq=5, p=[0, 0, -1])
    await send(seq=4, p=[0, 0, -9])  # late: dropped
    await send(seq=5, p=[0, 0, -9])  # repeated: dropped
    s = listener.latest()
    assert s.ok and s.frame == "phone:s1" and (s.pose.x, s.pose.y) == pytest.approx((0, 1)) and listener.dropped == 2
    await send(seq=6, track="limited:excessive_motion", front=0.7)
    s = listener.latest()
    assert not s.ok and s.quality == "limited:excessive_motion" and s.front_m == 0.7
    await send(seq=0, session="s2")  # the session restarted: seq starts again, and it is another frame
    s = listener.latest()
    assert s.ok and s.frame == "phone:s2" and listener.sessions == 2
    assert MapAnchor.at(Pose2D(0, 0, 0), s).frame != "phone:s1"
    tx.sendto(b"not json")
    await asyncio.sleep(0.02)
    assert listener.dropped == 3 and listener.latest().frame == "phone:s2"
    tx.close()
    listener.close()


async def test_stand_in_phone_frames_give_back_the_robots_true_movement():
    """The stand-in builds p and q its own way; the mount must undo it. With no drift, anchored poses equal the truth."""
    mount = PhoneMount(forward_m=0.15, left_m=-0.03)
    listener = phone.PhoneListener(mount, only_from="127.0.0.1")
    port = await listener.start("127.0.0.1", 0)
    start = Pose2D(2.0, 3.0, math.radians(200))
    robot = fake.StandIn(start=(start.x, start.y, start.yaw), phone_mount=(0.15, -0.03, 0.0), phone_tilt=math.radians(15), require_auto=False, response_s=0.0)
    runner = fake.Runner(robot, phone_to=("127.0.0.1", port), phone_hz=60.0)
    runner.start()
    await asyncio.sleep(0.15)
    anchor = MapAnchor.at(start, listener.latest())
    for code, value in ((320, 0.3), (325, 0.1), (321, -0.4)):  # forward, left, and turning left (the wire flips yaw)
        robot.command(fake.struct.pack("<iiid", code, 8, 1, value), fake.time.monotonic())
    await asyncio.sleep(0.45)
    truth = robot.true
    believed = anchor.to_map(listener.latest().pose)
    runner.stop()
    assert truth.distance(start) > 0.08
    assert believed.distance(truth) < 0.03 and abs(believed.yaw - truth.yaw) < 0.05
    listener.close()
