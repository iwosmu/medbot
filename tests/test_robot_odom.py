"""The robot's own odometry (nav/odom.py, --robot-odom): the reader's lines, fresh or stale, standing or
lying, its place on the map, the /api/pose block, and the three stream sources.

The fixture is a cut of the real recording of 2026-11-28 (/leg_odom2 read on the Jetson, 10 lines a
second): 300 lines around the stand-up at raw row 4010, then the first walk of about 1.5 m with a
turn. Its "wall" is the laptop's arrival time; the tests use it as the clock.
"""

import asyncio
import json
import math
import os
import re
import shlex
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot import phonepose as pp
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav import odom as od
from medbot.nav.phone import PhoneMount, encode
from medbot.nav.pose import Pose2D

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "legodom-2026-11-28-cut.jsonl"
RAW = FIXTURE.read_text().splitlines()
ROWS = [json.loads(line) for line in RAW if line.startswith("{")]
W0 = ROWS[0]["wall"]
STAND = next(i for i, r in enumerate(ROWS) if r["z"] > 0.15)  # the first line standing
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
BASE = "http://127.0.0.1:8000"


def t(row) -> float:
    return row["wall"] - W0


def line(**kw) -> str:
    return json.dumps(kw)


def fed(rows=ROWS, **options) -> od.RobotOdom:
    o = od.RobotOdom(**options)
    for r in rows:
        o.feed(json.dumps(r), t(r))
    return o


# --- the line ------------------------------------------------------------------------


def test_a_real_line_is_read_and_its_extra_keys_are_ignored():
    m = od.parse(RAW[1])
    assert isinstance(m, od.OdomLine) and m.has_pose and m.n == ROWS[0]["n"] and m.z == 0.0 and m.us == ROWS[0]["us"]
    assert od.parse(line(n=0)) == od.OdomLine(0)  # before the first odometry message: valid, no pose
    assert not od.parse(line(n=3, us=0.5)).has_pose  # only the ultrasound so far
    assert od.parse(line(n=1, x=1, y=2, z=0.3, yaw=0.1, wall=5, extra={"a": 1})).x == 1.0


@pytest.mark.parametrize("text", ["1033.996131 [42]    python3: selected interface \"lo\" is not multicast-capable", "Timeout, server <motion computer> not responding.", "", "[1, 2]"])
def test_noise_is_not_ours(text):
    with pytest.raises(od.Noise):
        od.parse(text)


@pytest.mark.parametrize(
    "text, says",
    [
        ('{"n": 1, "x": 1', "not JSON"),
        ('{"x": 1}', "count"),
        ('{"n": true}', "count"),
        ('{"n": -1}', "count"),
        ('{"n": 1, "x": NaN, "y": 0, "z": 0, "yaw": 0}', "not JSON"),
        ('{"n": 1, "us": Infinity}', "not JSON"),
        ('{"n": ' + "9" * 400 + "}", "not JSON"),  # OverflowError if it were taken as a number
        ('{"n": 1, "x": 1e400, "y": 0, "z": 0, "yaw": 0}', "not a reading"),
        ('{"n": 1, "x": "1", "y": 0, "z": 0, "yaw": 0}', "not a reading"),
        ('{"n": 1, "x": 1, "y": 0}', "together"),
        ('{"n": 1, "pad": "' + "x" * 5000 + '"}', "too long"),
    ],
)
def test_a_broken_line_is_refused_with_a_reason(text, says):
    with pytest.raises(od.BadLine, match=says):
        od.parse(text)


def test_the_fixture_is_the_real_recording_cut_and_holds_no_address():
    assert len(ROWS) == 300 and sum(1 for line in RAW if not line.startswith("{")) == 1
    assert ROWS[STAND - 1]["z"] == 0.0 and ROWS[STAND]["z"] > 0.3
    import re

    for noise in (line_ for line_ in RAW if not line_.startswith("{")):
        assert not re.search(r"\d+\.\d+\.\d+\.\d+", noise)  # the raw recording names a robot address in one


# --- fresh, stale, standing --------------------------------------------------------------


def test_the_recording_lies_then_stands_up():
    o = od.RobotOdom()
    assert o.state(0.0) == "none" and o.snapshot(0.0)["state"] == "none" and o.why_not(0.0) == "no odometry from the robot yet"
    for r in ROWS[:STAND]:
        o.feed(json.dumps(r), t(r))
    now = t(ROWS[STAND - 1])
    assert o.state(now) == "fresh" and o.standing is False and o.stand_ups == 0
    assert "lying" in o.why_not(now)
    o.feed(json.dumps(ROWS[STAND]), t(ROWS[STAND]))
    assert o.standing is True and o.stand_ups == 1
    assert "not placed" in o.why_not(t(ROWS[STAND]))


def test_a_line_whose_n_did_not_grow_is_not_fresh_odometry():
    o = fed()
    assert o.repeats == 1  # raw row 3951: the reader printed, no odometry had come
    o = od.RobotOdom()
    o.feed(line(n=10, x=0, y=0, z=0.3, yaw=0), 0.0)
    for k in range(1, 20):  # the reader keeps printing the same message: the odometry has stopped
        o.feed(line(n=10, x=0, y=0, z=0.3, yaw=0), 0.1 * k)
    assert o.at == 0.0 and o.state(1.5) == "stale" and o.repeats == 19


def test_the_rate_is_the_robots_odometry_messages_not_the_lines():
    o = fed(ROWS[:100])
    now = t(ROWS[99])
    want = (ROWS[99]["n"] - ROWS[89]["n"]) / (t(ROWS[99]) - t(ROWS[89]))  # what the recording says, about 100 a second
    assert o.rate(now) == pytest.approx(want, rel=0.15) and o.rate(now) > 50
    assert o.rate(now + 5) == 0.0


def test_stale_after_a_second_without_odometry():
    o = fed()
    end = t(ROWS[-1])
    assert o.state(end + od.STALE_S - 0.01) == "fresh" and o.state(end + od.STALE_S + 0.01) == "stale"
    s = o.snapshot(end + 3)
    assert s["state"] == "stale" and s["age"] == pytest.approx(3) and s["stale_after"] == od.STALE_S and "no odometry for 3.0 s" in s["not_placed_why"]


def test_the_reader_starting_again_is_not_a_new_frame():
    o = fed()
    o.alignment = pp.Alignment(0, 0, 0)
    o.placed_by = "operator"
    last = ROWS[-1]
    o.feed(json.dumps(last | {"n": 3}), t(last) + 0.1)  # a new reader process: its count starts at 0
    assert o.restarts == 1 and o.at == pytest.approx(t(last) + 0.1) and o.alignment is not None


# --- on the map ----------------------------------------------------------------------


def test_the_operator_places_it_and_the_walk_follows_on_the_map():
    o = od.RobotOdom()
    for r in ROWS[:STAND]:
        o.feed(json.dumps(r), t(r))
    with pytest.raises(pp.NotNow, match="lying"):
        o.set_alignment(2.0, 3.0, 0.5, t(ROWS[STAND - 1]))
    for r in ROWS[STAND : STAND + 3]:
        o.feed(json.dumps(r), t(r))
    first = ROWS[STAND + 2]
    o.set_alignment(2.0, 3.0, 0.5, t(first))
    assert o.map_pose() == pytest.approx((2.0, 3.0, 0.5))
    for r in ROWS[STAND + 3 :]:
        o.feed(json.dumps(r), t(r))
    last = ROWS[-1]
    x, y, heading = o.map_pose()
    walked = math.hypot(last["x"] - first["x"], last["y"] - first["y"])
    assert walked > 1.0  # the recording's first walk
    assert math.hypot(x - 2.0, y - 3.0) == pytest.approx(walked, abs=1e-6)  # a turn and a shift: lengths stay
    assert pp.wrap(heading - 0.5) == pytest.approx(pp.wrap(last["yaw"] - first["yaw"]), abs=1e-6)
    s = o.snapshot(t(last))
    assert s["placed_by"] == "operator" and s["pose"]["x"] == pytest.approx(x) and s["not_placed_why"] is None and s["alignment"]["source"] == "operator"
    with pytest.raises(pp.NotNow, match="old"):
        o.set_alignment(0, 0, 0, t(last) + 2)


def test_the_scale_stretches_the_walk():
    o = fed(ROWS[: STAND + 3], scale=1.15)
    first = ROWS[STAND + 2]
    o.set_alignment(0.0, 0.0, 0.0, t(first))
    for r in ROWS[STAND + 3 :]:
        o.feed(json.dumps(r), t(r))
    x, y, _ = o.map_pose()
    last = ROWS[-1]
    assert math.hypot(x, y) == pytest.approx(1.15 * math.hypot(last["x"] - first["x"], last["y"] - first["y"]), abs=1e-6)
    with pytest.raises(ValueError):
        od.RobotOdom(scale=0.0)


def test_the_walked_distance_counts_the_walk_and_not_the_sway():
    o = fed(ROWS[: STAND + 1])
    assert o.walked == 0.0  # lying, then the first line standing: nothing walked yet
    o = fed()
    standing = [r for r in ROWS if r["z"] > 0.15 and r.get("n")]
    path = sum(math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(standing, standing[1:]))
    assert 1.2 < o.walked <= path + 1e-9  # the first walk of the fixture, about 1.5 m with a turn
    assert o.snapshot(t(ROWS[-1]))["walked_m"] == round(o.walked, 2)
    twice = fed(scale=2.0)
    assert twice.walked == pytest.approx(2 * o.walked, rel=0.05)


def test_the_walked_distance_skips_the_sway_a_jump_and_lying():
    o = od.RobotOdom()
    for k in range(50):  # standing, swaying by 5 mm
        o.feed(line(n=k + 1, x=0.005 * (k % 2), y=0, z=0.32, yaw=0), k * 0.1)
    assert o.walked == 0.0
    o.feed(line(n=60, x=1.0, y=0, z=0.32, yaw=0), 6.0)  # 1 m in one line: walked
    o.feed(line(n=61, x=3.0, y=0, z=0.32, yaw=0), 6.1)  # 2 m in 0.1 s: a jump, not a walk
    assert o.walked == pytest.approx(1.0)
    o.feed(line(n=62, x=0, y=0, z=0.0, yaw=0), 6.2)  # lies down: x and y go to 0, not a walk
    o.feed(line(n=63, x=0.5, y=0, z=0.32, yaw=0), 6.3)  # stands up again somewhere else in its frame
    o.feed(line(n=64, x=0.6, y=0, z=0.32, yaw=0), 6.4)
    assert o.walked == pytest.approx(1.1)


def test_lying_down_or_standing_up_again_drops_the_place():
    o = fed()
    end = t(ROWS[-1])
    o.set_alignment(1, 1, 0, end)
    n = ROWS[-1]["n"]
    o.feed(line(n=n + 8, st=2000.0, x=0, y=0, z=0, yaw=1.0), end + 0.1)  # it lies down: x = y = z = 0
    assert o.standing is False and o.map_pose() is None and o.alignment is None and "lay down" in o.dropped_why
    o.feed(line(n=n + 16, st=2001.0, x=0.01, y=0, z=0.32, yaw=1.0), end + 0.2)  # and stands up: a new odom frame
    assert o.stand_ups == 2 and o.alignment is None and "not placed" in o.why_not(end + 0.2)
    o.set_alignment(1, 1, 0, end + 0.2)
    o.feed(line(n=n + 24, st=5.0, x=0.01, y=0, z=0.32, yaw=1.0), end + 0.3)  # the stamp went back: the robot restarted
    assert o.alignment is None and "restarted" in o.dropped_why


def phone_tracker(camera: Pose2D, now: float, track="normal") -> pp.Tracker:
    """A phone whose camera is at 'camera' on the map: the operator placed it there."""
    tracker = pp.Tracker()
    q = (0.0, math.sin((camera.yaw - math.pi / 2) / 2), 0.0, math.cos((camera.yaw - math.pi / 2) / 2))  # ARKit: -z ahead
    tracker.feed(encode(1, SESSION, 1.0, (0.4, 1.2, -0.7), q, "normal"), now, "10.0.0.2")
    fx, fy, fh = pp.floor_pose(tracker.pose.p, tracker.pose.q)
    tracker.alignment = pp.Alignment.from_here((fx, fy, fh), (camera.x, camera.y, camera.yaw))
    if track != "normal":
        tracker.feed(encode(2, SESSION, 1.1, (0.4, 1.2, -0.7), q, track), now, "10.0.0.2")
    return tracker


def test_from_the_phone_fixed_on_the_robot():
    robot = Pose2D(4.0, -2.0, math.radians(30))
    mount = PhoneMount(forward_m=0.25, left_m=0.05, look_yaw=math.radians(5))
    camera = robot.then(Pose2D(0.25, 0.05, math.radians(5)))
    o = fed(ROWS[: STAND + 3], mount=mount)
    now = t(ROWS[STAND + 2])
    o.place_from_phone(phone_tracker(camera, now), now)
    x, y, heading = o.map_pose()
    assert (x, y) == pytest.approx((robot.x, robot.y), abs=1e-6) and heading == pytest.approx(robot.yaw, abs=1e-6)  # the centre, not the camera
    assert o.placed_by == "phone"


@pytest.mark.parametrize(
    "spoil, says",
    [
        (lambda tr, now: setattr(tr, "at", now - 1.0), "old"),
        (lambda tr, now: setattr(tr, "alignment", None), "not placed"),
        (lambda tr, now: setattr(tr, "pose", None), "no pose"),
    ],
    ids=["phone-stale", "phone-not-placed", "no-phone-pose"],
)
def test_from_the_phone_is_refused_with_a_reason(spoil, says):
    o = fed(ROWS[: STAND + 3])
    now = t(ROWS[STAND + 2])
    tracker = phone_tracker(Pose2D(0, 0, 0), now)
    spoil(tracker, now)
    with pytest.raises(pp.NotNow, match=says):
        o.place_from_phone(tracker, now)
    with pytest.raises(pp.NotNow, match="limited"):
        o.place_from_phone(phone_tracker(Pose2D(0, 0, 0), now, track="limited:excessive_motion"), now)
    assert o.alignment is None


def test_the_walker_can_read_it_as_a_pose_source():
    o = fed(ROWS[: STAND + 3], clock=lambda: t(ROWS[STAND + 2]))
    source = od.PlacedOdom(o)
    assert source.latest() is None and "not placed" in source.why_not
    o.set_alignment(1.0, 2.0, 0.0, t(ROWS[STAND + 2]))
    s = source.latest()
    assert (s.pose.x, s.pose.y) == pytest.approx((1.0, 2.0)) and s.ok and s.frame.startswith("map, odometry placed by operator")
    assert source.anchor().frame == s.frame and source.max_age_s == od.STALE_S


# --- /api/pose and the routes --------------------------------------------------------


class Clock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


def app(robot=None, phone=None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=phone, robot=robot)


def test_the_api_block_and_the_operators_click():
    clock = Clock()
    robot = od.RobotOdom(clock=clock)
    with TestClient(app(robot), base_url=BASE) as client:
        block = client.get("/api/pose").json()["robot"]
        assert block["state"] == "none" and block["pose"] is None and block["source"] is None
        for r in ROWS[:STAND]:
            robot.feed(json.dumps(r), t(r))
        clock.now = t(ROWS[STAND - 1])
        block = client.get("/api/pose").json()["robot"]
        assert block["state"] == "fresh" and block["standing"] is False and block["z"] == 0.0 and block["us"] == ROWS[STAND - 1]["us"]
        refused = client.post("/api/pose/robot/alignment", json={"x": 1, "y": 2, "heading": 0})
        assert refused.status_code == 409 and "lying" in refused.json()["detail"]
        for r in ROWS[STAND:]:
            robot.feed(json.dumps(r), t(r))
        clock.now = t(ROWS[-1])
        for bad in ({"x": 1}, {"x": "a", "y": 0, "heading": 0}, {"x": True, "y": 0, "heading": 0}, [1, 2]):
            assert client.post("/api/pose/robot/alignment", json=bad).status_code == 422
        placed = client.post("/api/pose/robot/alignment", json={"x": 1, "y": 2, "heading": 0.3}).json()["robot"]
        assert placed["placed_by"] == "operator" and placed["pose"] == pytest.approx({"x": 1, "y": 2, "heading": 0.3})
        block = client.get("/api/pose").json()["robot"]
        assert set(block) >= {"state", "age", "rate", "standing", "x", "y", "yaw", "us", "pose", "placed_by", "not_placed_why", "scale", "ended"}
        assert block["rate"] > 50 and block["standing"] is True and block["x"] == ROWS[-1]["x"]
        assert client.post("/api/pose/robot/alignment/phone").status_code == 404  # no --phone-pose
        assert client.delete("/api/pose/robot/alignment").json()["robot"]["placed_by"] is None
        # The guard: another origin may not place the robot.
        assert client.post("/api/pose/robot/alignment", json={"x": 1, "y": 2, "heading": 0}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_from_the_phone_over_the_route():
    clock = Clock(1000.0)
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"), clock=clock)
    robot = od.RobotOdom(clock=clock)
    with TestClient(app(robot, phone), base_url=BASE) as client:
        for r in ROWS:
            robot.feed(json.dumps(r), 1000.0 + t(r) - t(ROWS[-1]))
        phone.tracker = phone_tracker(Pose2D(3.0, 1.0, 1.0), 1000.0)
        placed = client.post("/api/pose/robot/alignment/phone").json()["robot"]
        assert placed["placed_by"] == "phone" and placed["pose"] == pytest.approx({"x": 3.0, "y": 1.0, "heading": 1.0})
    phone.close()


def test_without_the_option_there_is_no_robot():
    with TestClient(app(), base_url=BASE) as client:
        assert client.get("/api/pose").json()["robot"] is None
        assert client.post("/api/pose/robot/alignment", json={"x": 0, "y": 0, "heading": 0}).status_code == 404


# --- the stream sources ------------------------------------------------------------------


async def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        await asyncio.sleep(0.02)
    return False


async def test_a_file_is_followed_from_its_end(tmp_path):
    path = tmp_path / "odom.jsonl"
    path.write_text("\n".join(RAW[:100]) + "\n")  # old: written before medbot started
    o = od.RobotOdom(str(path))
    await o.start()
    await asyncio.sleep(0.3)
    assert o.lines == 0
    with path.open("a") as f:
        f.write("\n".join(RAW[100:150]) + "\n")
        f.write(RAW[150][:40])  # half a line: kept until its end comes
    assert await wait_for(lambda: o.lines == 50)
    with path.open("a") as f:
        f.write(RAW[150][40:] + "\n")
    assert await wait_for(lambda: o.lines == 51) and o.newest.n == json.loads(RAW[150])["n"]
    path.write_text(RAW[200] + "\n")  # cut short and written again
    assert await wait_for(lambda: o.lines == 52)
    o.close()


async def test_a_command_is_read_and_its_end_is_said():
    o = od.RobotOdom(f"cmd:cat {shlex.quote(str(FIXTURE))}")
    await o.start()
    assert await wait_for(lambda: o.ended is not None)
    assert o.ended == "the source ended (exit 0)" and o.lines == 300 and o.noise == 1 and o.stand_ups == 1
    o.close()
    o = od.RobotOdom("cmd:sh -c 'exit 3'")
    await o.start()
    assert await wait_for(lambda: o.ended is not None) and o.ended == "the source ended (exit 3)"


async def test_the_live_form_runs_a_script_with_no_shell_between(tmp_path):
    """--robot-odom "cmd:sh /path/odom-ts-loop.sh": the form the robot runs with. The words are split, quotes kept."""
    script = tmp_path / "odom loop.sh"  # a space in the path: one word when quoted
    script.write_text(f'cat {shlex.quote(str(FIXTURE))}\necho "$1" >&2\n')
    o = od.RobotOdom(f"cmd:sh {shlex.quote(str(script))} 'two words'")
    assert o.argv == ["sh", str(script), "two words"]
    await o.start()
    assert await wait_for(lambda: o.ended is not None)
    assert o.ended == "the source ended (exit 0)" and o.lines == 300
    o.close()


async def test_a_command_is_not_given_to_a_shell(tmp_path):
    marker = tmp_path / "ran"
    o = od.RobotOdom(f"cmd:echo $(touch {marker}) `touch {marker}`")  # words, not shell syntax
    await o.start()
    assert await wait_for(lambda: o.ended is not None) and o.ended == "the source ended (exit 0)"
    assert not marker.exists()


@pytest.mark.parametrize(
    ("source", "says"),
    [
        ("cmd:", "the command is empty"),
        ("cmd:sh 'odom.sh", "cannot split the command"),
        ("cmd:sh odom.sh | tee odom.jsonl", "'|' needs a shell"),
        ("cmd:sh odom.sh ; echo done", "';' needs a shell"),
    ],
)
def test_a_command_that_needs_a_shell_is_refused_at_the_start(source, says):
    with pytest.raises(ValueError, match=re.escape(says)):
        od.RobotOdom(source)


async def test_closing_stops_the_command_and_what_it_started(tmp_path):
    pidfile = tmp_path / "pid"
    o = od.RobotOdom("cmd:sh -c " + shlex.quote(f"sleep 30 & echo $! > {shlex.quote(str(pidfile))}; wait"))
    await o.start()
    assert await wait_for(lambda: pidfile.exists() and pidfile.read_text().strip())
    child = int(pidfile.read_text())
    o.close()
    assert await wait_for(lambda: not alive(child))


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_stdin_is_read_by_medbots_own_reader(tmp_path):
    """--robot-odom -: the lines piped into medbot. Run in a child Python, as stdin is the process's."""
    import subprocess

    code = (
        "import asyncio, json\n"
        "from medbot.nav.odom import RobotOdom\n"
        "async def main():\n"
        "    o = RobotOdom('-')\n"
        "    await o.start()\n"
        "    while o.ended is None: await asyncio.sleep(0.02)\n"
        "    print(json.dumps([o.lines, o.noise, o.stand_ups, o.ended]))\n"
        "asyncio.run(main())\n"
    )
    out = subprocess.run([sys.executable, "-c", code], stdin=FIXTURE.open("rb"), capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(out.stdout) == [300, 1, 1, "stdin ended"]


def test_a_stamp_since_1970_is_a_reading():
    """The Jetson's clock got set on 2026-11-28: "st" jumped from seconds since boot to seconds since 1970, and every line was refused."""
    from medbot.nav.odom import BadLine, parse

    m = parse('{"n": 570, "st": 1791791105.936, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0035, "us": 0.28}')
    assert m.n == 570 and m.st == 1791791105.936 and m.yaw == 0.0035
    with pytest.raises(BadLine):
        parse('{"n": 1, "st": 1e12}')
    with pytest.raises(BadLine):
        parse('{"n": 1, "x": 1791791105.9, "y": 0, "z": 0, "yaw": 0}')  # the wider limit is for the stamp only
