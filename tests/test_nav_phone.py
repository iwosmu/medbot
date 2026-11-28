"""The phone in nav: the mount (6-DoF pose -> the robot's x, y, yaw on the floor), and the stand-in's writer.

The parser and the listener are medbot's one pair, src/medbot/phonepose.py; tests/test_nav_placed.py
walks on what it places.
"""

import asyncio
import math
from pathlib import Path

import pytest

from medbot import phonepose
from medbot.nav import phone
from medbot.nav.phone import PhoneMount
from medbot.nav.pose import MapAnchor, Pose2D
from nav_rig import fake

IDENTITY = (0.0, 0.0, 0.0, 1.0)
ROOT = Path(__file__).resolve().parents[1]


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


def test_the_stand_ins_writer_speaks_what_medbots_one_parser_reads():
    m = phonepose.parse(phone.encode(7, "3F2504E0-4F89-41D3-9A0C-0305E82C3301", 2.0, (1, 2, 3), IDENTITY, "normal", "relocalized", front=0.8, place="9B2C4F1A-0000-4000-8000-000000000001"))
    assert (m.seq, m.p, m.q, m.track, m.map, m.front, m.place) == (7, (1.0, 2.0, 3.0), IDENTITY, "normal", "relocalized", 0.8, "9b2c4f1a-0000-4000-8000-000000000001")
    assert phonepose.parse(phone.encode(0, "3F2504E0-4F89-41D3-9A0C-0305E82C3301", 0.0, (0, 0, 0), IDENTITY)).front is None


def test_nav_has_no_phone_parser_and_no_phone_socket_of_its_own():
    """One parser and one listener for the phone: phonepose. nav must not grow a second one back."""
    assert not hasattr(phone, "decode") and not hasattr(phone, "PhoneListener")
    nav = ROOT / "src" / "medbot" / "nav"
    for source in nav.glob("*.py"):
        text = source.read_text()
        if source.name != "reports.py":  # the robot's own reports have their listener there
            assert "create_datagram_endpoint" not in text and "socket.socket(" not in text.replace("socket.socket(socket.AF_INET, kind) as s", ""), source.name  # bench.free_port: bind, read, close
        assert "json.loads(data" not in text, source.name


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


async def test_stand_in_phone_frames_give_back_the_robots_true_movement():
    """The stand-in builds p and q its own way; the mount must undo it. With no drift, anchored poses equal the truth."""
    mount = PhoneMount(forward_m=0.15, left_m=-0.03)
    listener = phonepose.PhonePose(phonepose.listen("127.0.0.1:0"))
    await listener.start()
    source = phone.PlacedPhone(listener, mount)
    start = Pose2D(2.0, 3.0, math.radians(200))
    robot = fake.StandIn(start=(start.x, start.y, start.yaw), phone_mount=(0.15, -0.03, 0.0), phone_tilt=math.radians(15), require_auto=False, response_s=0.0)
    runner = fake.Runner(robot, phone_to=("127.0.0.1", listener.sock.getsockname()[1]), phone_hz=60.0)
    runner.start()
    await asyncio.sleep(0.15)
    camera = start.then(Pose2D(0.15, -0.03, 0.0))  # "The phone is here", at the camera's place
    listener.tracker.set_alignment(camera.x, camera.y, camera.yaw, None, listener.clock())
    assert source.latest().pose.distance(start) < 0.01
    anchor = source.anchor()
    for code, value in ((320, 0.3), (325, 0.1), (321, -0.4)):  # forward, left, and turning left (the wire flips yaw)
        robot.command(fake.struct.pack("<iiid", code, 8, 1, value), fake.time.monotonic())
    await asyncio.sleep(0.45)
    truth = robot.true
    believed = anchor.to_map(source.latest().pose)
    runner.stop()
    assert truth.distance(start) > 0.08
    assert believed.distance(truth) < 0.03 and abs(believed.yaw - truth.yaw) < 0.05
    listener.close()
