"""The phone's pose: the decoder for "medbot phone pose v1", the floor projection, the alignment, the counts."""

import importlib.util
import json
import math
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from medbot import phonepose as pp

ROOT = Path(__file__).resolve().parents[1]
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
OTHER = "9B2C4F1A-0000-4000-8000-000000000001"
S = math.sqrt(0.5)
LEFT_90 = [0.0, S, 0.0, S]  # +90 degrees about ARKit's +y (up): by the right-hand rule, a turn to the left


def pose(**changes) -> dict:
    message = {
        "v": 1, "t": "pose", "seq": 0, "session": SESSION, "ts": 1234.5, "wall": 1795875000.25,
        "p": [0.1, -0.2, 0.3], "q": [0.0, 0.0, 0.0, 1.0], "track": "normal", "map": "none",
    }  # fmt: skip
    message.update(changes)
    return {k: v for k, v in message.items() if v is not ...}


def hello(**changes) -> dict:
    message = {"v": 1, "t": "hello", "session": SESSION, "device": "iPhone17,2", "app": "0.1.0", "rate": 30, "mount": "landscape_right"}
    message.update(changes)
    return {k: v for k, v in message.items() if v is not ...}


def raw(message) -> bytes:
    return json.dumps(message).encode()


# The same lists as the app's own parser test (phone/, tests/test_phone_wire.py): medbot must
# accept and refuse what phone/receiver.py accepts and refuses.
GOOD = [
    pose(seq=7), pose(depth=[1, 2], note="later"), hello(), hello(battery=0.8), pose(map="relocalized"),
    pose(front=None), pose(front=1.23), pose(front=0), pose(q=[0.0, 0.7071068, 0.0, 0.7071068]),
    *[pose(track=t) for t in sorted(pp.TRACK_STATES)],
]  # fmt: skip
FOREIGN = [pose(v=2), pose(v="1"), pose(v=True), pose(v=...), pose(t="depth"), pose(t=...), hello(v=0)]
BROKEN = [
    pose(seq=...), pose(seq=-1), pose(seq=1.5), pose(seq=True), pose(seq="3"),
    pose(session=...), pose(session="not-a-uuid"), pose(session=""),
    pose(ts="now"), pose(ts=None), pose(wall=...), pose(wall=False),
    pose(p=[1, 2]), pose(p=[1, 2, 3, 4]), pose(p=[1, "2", 3]), pose(p=[1, True, 3]), pose(p="1,2,3"),
    pose(q=[0, 0, 1]), pose(q=[0, 0, 0, 0]), pose(q=[0.5, 0.5, 0.5, 0.6]), pose(q=...),
    pose(track="limited"), pose(track="Normal"), pose(track=...), pose(map="yes"), pose(map=...),
    pose(front="1.0"), pose(front=-0.5), pose(front=True), pose(front=[1.0]),
    hello(mount="upside_down"), hello(rate=0), hello(rate="30"), hello(device=""), hello(app=...),
]  # fmt: skip
NOT_MESSAGES = [
    b"", b"hello", b"\xff\xfe", b"[1, 2]", b'"pose"', b'{"v":1,"t":"pose"',
    raw(pose()).replace(b"1234.5", b"NaN"), raw(pose()).replace(b"0.1", b"Infinity"), raw(pose()).replace(b"1234.5", b"1e999"),
]  # fmt: skip


def test_pose_and_hello_are_parsed():
    assert pp.parse(raw(pose(seq=7, front=1.5))) == pp.Pose(7, SESSION.lower(), 1234.5, 1795875000.25, (0.1, -0.2, 0.3), (0.0, 0.0, 0.0, 1.0), "normal", "none", 1.5)
    assert pp.parse(raw(hello())) == pp.Hello(SESSION.lower(), "iPhone17,2", "0.1.0", 30.0, "landscape_right")
    assert pp.parse(raw(pose()) + b"\n").seq == 0  # a trailing newline is fine
    assert pp.parse(raw(pose())).front is None and pp.parse(raw(pose(front=None))).front is None


@pytest.mark.parametrize("message", GOOD)
def test_good_messages_are_accepted(message):
    pp.parse(raw(message))


@pytest.mark.parametrize("message", FOREIGN)
def test_another_version_or_type_is_dropped_as_foreign(message):
    with pytest.raises(pp.Foreign):
        pp.parse(raw(message))


@pytest.mark.parametrize("message", BROKEN)
def test_a_broken_v1_message_is_refused(message):
    with pytest.raises(pp.WireError) as caught:
        pp.parse(raw(message))
    assert not isinstance(caught.value, pp.Foreign)


@pytest.mark.parametrize("datagram", NOT_MESSAGES)
def test_bytes_that_are_not_a_message_are_refused(datagram):
    with pytest.raises(pp.WireError):
        pp.parse(datagram)


def test_the_same_verdicts_as_the_apps_reference_parser():
    """phone/receiver.py is the reference. It is on main once the app is merged; until then MEDBOT_PHONE_RECEIVER names a copy."""
    reference = Path(os.environ.get("MEDBOT_PHONE_RECEIVER", ROOT / "phone" / "receiver.py"))
    if not reference.exists():
        pytest.skip("phone/receiver.py is not in this checkout yet")
    spec = importlib.util.spec_from_file_location("phone_receiver_reference", reference)
    rx = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rx
    spec.loader.exec_module(rx)

    def verdict(module, datagram):
        try:
            got = module.parse(datagram)
        except module.Foreign:
            return "foreign"
        except module.WireError:
            return "refused"
        return type(got).__name__, tuple(sorted(vars(got).items()))

    corpus = [raw(m) for m in GOOD + FOREIGN + BROKEN] + NOT_MESSAGES
    for datagram in corpus:
        assert verdict(pp, datagram) == verdict(rx, datagram), datagram
    assert pp.TRACK_STATES == rx.TRACK_STATES and pp.DEFAULT_PORT == rx.DEFAULT_PORT


# --- the floor projection: written from what ARKit says about its frame, not from fake-phone.py ---


def test_at_the_origin_the_phone_looks_along_minus_z_and_that_is_up_the_floor_frame():
    x, y, heading = pp.floor_pose((0, 1.4, 0), (0, 0, 0, 1))
    assert (x, y) == (0, 0) and heading == pytest.approx(math.pi / 2)
    # Walking forward 1 m is p.z going to -1 (the camera looks along -z): the dot moves 1 m the way it faces.
    x, y, _ = pp.floor_pose((0, 1.4, -1), (0, 0, 0, 1))
    assert (x, y) == pytest.approx((math.cos(heading), math.sin(heading)))


def test_a_left_turn_makes_the_heading_larger():
    _, _, before = pp.floor_pose((0, 0, 0), (0, 0, 0, 1))
    _, _, after = pp.floor_pose((0, 0, 0), LEFT_90)
    assert pp.wrap(after - before) == pytest.approx(math.pi / 2)
    # After that turn the camera looks along ARKit's -x. Forward 1 m is p.x going to -1.
    x, y, _ = pp.floor_pose((-1, 0, 0), LEFT_90)
    assert (x, y) == pytest.approx((math.cos(after), math.sin(after)))
    # The floor frame is right-handed with up out of the floor: ARKit's +x (the phone's right at the start) is 90 degrees to the right of forward.
    x, y, _ = pp.floor_pose((1, 0, 0), (0, 0, 0, 1))
    assert math.atan2(y, x) == pytest.approx(before - math.pi / 2)


def quat(axis, angle):
    q = [0.0, 0.0, 0.0, math.cos(angle / 2)]
    q[axis] = math.sin(angle / 2)
    return q


def times(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz]


@pytest.mark.parametrize("pitch", [-85, -60, -30, 0, 30, 60, 85])
@pytest.mark.parametrize("roll", [0, 20, -90])
def test_pitch_and_roll_do_not_change_the_heading(pitch, roll):
    """A phone tilted down at the floor, up at the ceiling, or held in portrait still faces the same way."""
    yaw = math.radians(40)
    q = times(times(quat(1, yaw), quat(0, math.radians(pitch))), quat(2, math.radians(roll)))
    if abs(pitch) > 70 and roll:
        return  # straight down or up, a roll and a turn are one and the same: the picture's top edge is taken as forward
    assert pp.floor_pose((0, 0, 0), q)[2] == pytest.approx(math.pi / 2 + yaw)


# --- the alignment ----------------------------------------------------------------


def test_the_alignment_puts_the_phone_where_the_operator_said():
    floor = pp.floor_pose((2.0, 1.4, -3.0), LEFT_90)
    a = pp.Alignment.from_here(floor, (5.0, -4.0, math.radians(30)))
    assert a.apply(floor) == pytest.approx((5.0, -4.0, math.radians(30)))


@pytest.mark.parametrize("map_heading", [0, 30, 90, 135, 180, -90])
def test_walking_forward_moves_the_dot_the_way_it_looks_on_the_map(map_heading):
    """The map's frame: x right, y up the picture, a heading from +x toward +y (docs/mapping.md)."""
    h = math.radians(map_heading)
    a = pp.Alignment.from_here(pp.floor_pose((0, 1.4, 0), (0, 0, 0, 1)), (3.0, 2.0, h))
    x, y, heading = a.apply(pp.floor_pose((0, 1.4, -2.0), (0, 0, 0, 1)))  # 2 m forward
    assert (x, y) == pytest.approx((3.0 + 2 * math.cos(h), 2.0 + 2 * math.sin(h))) and heading == pytest.approx(pp.wrap(h))
    # A step to the phone's right lands on the right of the way it looks: no mirror.
    x, y, _ = a.apply(pp.floor_pose((1.0, 1.4, 0), (0, 0, 0, 1)))
    assert (x, y) == pytest.approx((3.0 + math.cos(h - math.pi / 2), 2.0 + math.sin(h - math.pi / 2)))


def test_turning_left_turns_the_dot_left_on_the_map():
    a = pp.Alignment.from_here(pp.floor_pose((0, 0, 0), (0, 0, 0, 1)), (0.0, 0.0, 0.0))  # looks along the map's +x: to the right of the picture
    x, y, heading = a.apply(pp.floor_pose((0, 0, 0), LEFT_90))
    assert heading == pytest.approx(math.pi / 2)  # now along +y: up the picture, which is to the left of "right"
    # Set while the phone is somewhere else and turned: the walk before and after still fits.
    a = pp.Alignment.from_here(pp.floor_pose((-1, 0, 0), LEFT_90), (10.0, 10.0, math.pi))
    assert a.apply(pp.floor_pose((-2, 0, 0), LEFT_90))[:2] == pytest.approx((9.0, 10.0))  # 1 m more along the way it looks
    assert a.apply(pp.floor_pose((0, 0, 0), (0, 0, 0, 1)))[2] == pytest.approx(math.pi / 2)  # before the left turn it looked to the right of that


# --- the tracker --------------------------------------------------------------------


def fed(seqs, **changes):
    t = pp.Tracker()
    for i, seq in enumerate(seqs):
        t.feed(raw(pose(seq=seq, p=[seq, 0, 0], **changes)), now=100 + i / 30)
    return t


def test_losses_and_late_datagrams_come_from_seq():
    t = fed((0, 1, 2, 5, 6, 9))
    assert (t.poses, t.lost, t.late) == (6, 4, 0) and t.pose.seq == 9
    t = fed((0, 1, 3, 2, 3, 4))
    assert (t.poses, t.lost, t.late) == (4, 1, 2) and t.pose.seq == 4
    assert fed((900, 901)).lost == 0  # a stream joined in the middle has lost nothing


def test_the_newest_pose_its_age_rate_tracking_state_and_front():
    t = pp.Tracker()
    assert t.snapshot(5.0)["state"] == "waiting" and t.snapshot(5.0)["pose"] is None and t.snapshot(5.0)["age"] is None
    for i in range(45):
        t.feed(raw(pose(seq=i, p=[0, 1.4, -0.1 * i], front=1.25)), now=10 + i / 30, sender="192.168.2.50")
    now = 10 + 44 / 30
    assert t.snapshot(now)["rate"] == 30
    s = t.snapshot(now + 0.1)  # 0.1 s with nothing new: 27 in the last second
    assert s["state"] == "ok" and s["age"] == pytest.approx(0.1) and s["rate"] == 27 and s["front"] == 1.25 and s["seq"] == 44
    assert s["floor"] == pytest.approx({"x": 0, "y": 4.4, "heading": math.pi / 2}) and s["height"] == 1.4 and s["sender"] == "192.168.2.50"
    assert s["pose"] is None and s["aligned"] is False  # nothing on the map before "The phone is here"
    s = t.snapshot(now + 3)
    assert s["state"] == "stale" and s["age"] == pytest.approx(3) and s["rate"] == 0
    t.feed(raw(pose(seq=45, track="limited:excessive_motion", front=None)), now=now + 3)
    s = t.snapshot(now + 3)
    assert s["state"] == "limited" and s["track"] == "limited:excessive_motion" and s["front"] is None


def test_junk_and_other_messages_change_nothing():
    t = fed((0, 1))
    for datagram in (b"junk", raw(pose(v=2)), raw(pose(track="lost")), raw(pose(seq=2, q=[0, 0, 0, 0]))):
        t.feed(datagram, now=200)
    assert (t.invalid, t.foreign, t.pose.seq) == (3, 1, 1) and '"q"' in t.last_error
    t.feed(raw(hello(device="iPhone17,2")), now=200)
    assert t.snapshot(200)["device"] == "iPhone17,2"


def test_the_alignment_is_kept_until_a_new_session():
    t = pp.Tracker()
    t.feed(raw(pose(seq=0, p=[0, 1.4, 0])), now=1.0)
    t.set_alignment(2.0, 3.0, 0.0, SESSION.lower(), now=1.01)
    t.feed(raw(pose(seq=1, p=[0, 1.4, -1.0])), now=1.03)
    assert t.snapshot(1.03)["pose"] == pytest.approx({"x": 3.0, "y": 3.0, "heading": 0.0})
    # The phone starts again: a new origin. The old alignment would put it in the wrong place.
    t.feed(raw(pose(seq=0, session=OTHER, p=[0, 1.4, 0])), now=2.0)
    s = t.snapshot(2.0)
    assert s["session"] == OTHER.lower() and s["aligned"] is False and s["pose"] is None and s["state"] == "ok" and s["lost"] == 0
    t.set_alignment(0.0, 0.0, 0.0, OTHER.lower(), now=2.0)
    # A late datagram of the old session, and a hello of another, are not a new session.
    t.feed(raw(pose(seq=2, p=[9, 9, 9])), now=2.1)
    t.feed(raw(hello(session="11111111-2222-4333-8444-555555555555")), now=2.1)
    s = t.snapshot(2.1)
    assert s["session"] == OTHER.lower() and s["aligned"] is True and s["late"] == 1 and s["floor"]["x"] == 0


def test_the_alignment_is_refused_when_it_would_be_a_guess():
    t = pp.Tracker()
    with pytest.raises(pp.NotNow, match="No position from the phone yet"):
        t.set_alignment(0, 0, 0, None, now=1.0)
    t.feed(raw(pose(seq=0)), now=1.0)
    with pytest.raises(pp.NotNow, match="new session"):
        t.set_alignment(0, 0, 0, OTHER.lower(), now=1.0)  # the page saw another session than the one that sends now
    with pytest.raises(pp.NotNow, match="No position from the phone for 4 s"):
        t.set_alignment(0, 0, 0, SESSION.lower(), now=5.0)
    t.feed(raw(pose(seq=1, track="limited:initializing")), now=5.0)
    with pytest.raises(pp.NotNow, match="tracking is limited"):
        t.set_alignment(0, 0, 0, SESSION.lower(), now=5.0)
    assert t.alignment is None


# --- the listener's socket --------------------------------------------------------------


def test_listen_binds_and_a_taken_port_is_an_error():
    first = pp.listen("127.0.0.1:0")
    port = first.getsockname()[1]
    try:
        with pytest.raises(ValueError, match=f"cannot listen on UDP 127.0.0.1:{port}"):
            pp.listen(f"127.0.0.1:{port}")  # no address reuse: two listeners must not share the phone's datagrams
    finally:
        first.close()
    for bad in ("phone", "127.0.0.1:", "70000", ""):
        with pytest.raises(ValueError, match="give \\[HOST:\\]PORT"):
            pp.listen(bad)
    everywhere = pp.listen("0")
    assert everywhere.getsockname()[0] == "0.0.0.0"  # no host: every interface, the phone is another machine
    everywhere.close()


# --- scripts/fake-phone.py: the bench sender speaks the real format ---------------------


def test_fake_phone_sends_what_the_decoder_takes(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(5)
        port = sock.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "fake-phone.py"), "--to", f"127.0.0.1:{port}", "--path", "1,1 4,1 4,3", "--speed", "1",
             "--seconds", "2.5", "--new-session", "1.5", "--limited", "0.5:0.3", "--front", "1.5"],
            stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        got = []
        try:
            while len(got) < 60:
                got.append(sock.recvfrom(65535)[0])
        finally:
            process.kill()
            out = process.communicate()[0]
    messages = [pp.parse(d) for d in got]  # every datagram is a valid v1 message
    poses = [m for m in messages if isinstance(m, pp.Pose)]
    assert any(isinstance(m, pp.Hello) for m in messages)
    first = poses[0]
    assert first.seq == 0 and json.loads(got[[isinstance(m, pp.Pose) for m in messages].index(True)])["session"].isupper()  # as the app sends it
    # A session starts at its own origin, looking along its own -z, wherever it is on the map.
    x, y, heading = pp.floor_pose(first.p, first.q)
    assert (x, y) == pytest.approx((0, 0), abs=0.05) and heading == pytest.approx(math.pi / 2, abs=0.05)
    assert "the phone is at map x +1.00 m, y +1.00 m, looking 0 deg" in out
    # The walk goes along the map's +x: in the phone's frame that is straight ahead.
    later = [p for p in poses if p.session == first.session][-1]
    x, y, _ = pp.floor_pose(later.p, later.q)
    assert y > 0.8 and abs(x) < 0.05
    assert [p.seq for p in poses if p.session == first.session] == list(range(len([p for p in poses if p.session == first.session])))
    assert {p.track for p in poses} == {"normal", "limited:insufficient_features"} and {p.front for p in poses} == {1.5}
    # The new session: seq from 0 again, a new origin where the phone is then.
    second = [p for p in poses if p.session != first.session]
    assert second and second[0].seq == 0 and pp.floor_pose(second[0].p, second[0].q)[:2] == pytest.approx((0, 0), abs=0.05)
