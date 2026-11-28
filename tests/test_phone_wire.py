"""The "medbot phone pose v1" parser in phone/receiver.py."""

import importlib.util
import json
import shutil
import socket
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("phone_receiver", ROOT / "phone" / "receiver.py")
rx = importlib.util.module_from_spec(spec)
sys.modules["phone_receiver"] = rx  # dataclasses looks the module up by name
spec.loader.exec_module(rx)

SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"


def pose(**changes) -> dict:
    message = {
        "v": 1,
        "t": "pose",
        "seq": 0,
        "session": SESSION,
        "ts": 1234.5,
        "wall": 1795875000.25,
        "p": [0.1, -0.2, 0.3],
        "q": [0.0, 0.0, 0.0, 1.0],
        "track": "normal",
        "map": "none",
    }
    message.update(changes)
    return {k: v for k, v in message.items() if v is not ...}


def hello(**changes) -> dict:
    message = {
        "v": 1,
        "t": "hello",
        "session": SESSION,
        "device": "iPhone17,2",
        "app": "0.1.0",
        "rate": 30,
        "mount": "landscape_right",
    }
    message.update(changes)
    return message


def raw(message) -> bytes:
    return json.dumps(message).encode()


def test_pose_is_parsed():
    got = rx.parse(raw(pose(seq=7)))
    assert got == rx.Pose(
        seq=7,
        session=SESSION.lower(),
        ts=1234.5,
        wall=1795875000.25,
        p=(0.1, -0.2, 0.3),
        q=(0.0, 0.0, 0.0, 1.0),
        track="normal",
        map="none",
    )


def test_hello_is_parsed():
    assert rx.parse(raw(hello())) == rx.Hello(SESSION.lower(), "iPhone17,2", "0.1.0", 30.0, "landscape_right")


def test_unknown_keys_are_ignored():
    assert rx.parse(raw(pose(depth=[1, 2], note="later"))).seq == 0
    assert rx.parse(raw(hello(battery=0.8))).mount == "landscape_right"


def test_a_trailing_newline_is_fine():
    assert rx.parse(raw(pose()) + b"\n").seq == 0


@pytest.mark.parametrize("track", sorted(rx.TRACK_STATES))
def test_every_tracking_state_is_accepted(track):
    assert rx.parse(raw(pose(track=track))).track == track


def test_relocalized_map_is_accepted():
    assert rx.parse(raw(pose(map="relocalized"))).map == "relocalized"


@pytest.mark.parametrize(
    "message",
    [pose(v=2), pose(v="1"), pose(v=True), pose(v=...), pose(t="depth"), pose(t=...), hello(v=0)],
)
def test_another_version_or_type_is_dropped_as_foreign(message):
    with pytest.raises(rx.Foreign):
        rx.parse(raw(message))


@pytest.mark.parametrize(
    "message",
    [
        pose(seq=...),
        pose(seq=-1),
        pose(seq=1.5),
        pose(seq=True),
        pose(seq="3"),
        pose(session=...),
        pose(session="not-a-uuid"),
        pose(session=""),
        pose(ts="now"),
        pose(ts=None),
        pose(wall=...),
        pose(wall=False),
        pose(p=[1, 2]),
        pose(p=[1, 2, 3, 4]),
        pose(p=[1, "2", 3]),
        pose(p=[1, True, 3]),
        pose(p="1,2,3"),
        pose(q=[0, 0, 1]),
        pose(q=[0, 0, 0, 0]),
        pose(q=[0.5, 0.5, 0.5, 0.6]),
        pose(q=...),
        pose(track="limited"),
        pose(track="Normal"),
        pose(track=...),
        pose(map="yes"),
        pose(map=...),
        pose(front="1.0"),
        pose(front=-0.5),
        pose(front=True),
        pose(front=[1.0]),
        hello(mount="upside_down"),
        hello(rate=0),
        hello(rate="30"),
        hello(device=""),
        hello(app=...),
    ],
)
def test_a_broken_v1_message_is_refused(message):
    if isinstance(message, dict):
        message = {k: v for k, v in message.items() if v is not ...}
    with pytest.raises(rx.WireError) as caught:
        rx.parse(raw(message))
    assert not isinstance(caught.value, rx.Foreign)


@pytest.mark.parametrize(
    "datagram",
    [
        b"",
        b"hello",
        b"\xff\xfe",
        b"[1, 2]",
        b'"pose"',
        b'{"v":1,"t":"pose"',
        raw(pose()).replace(b"1234.5", b"NaN"),
        raw(pose()).replace(b"0.1", b"Infinity"),
        raw(pose()).replace(b"1234.5", b"1e999"),
    ],
)
def test_bytes_that_are_not_a_message_are_refused(datagram):
    with pytest.raises(rx.WireError):
        rx.parse(datagram)


def test_front_is_optional_and_may_be_null():
    assert rx.parse(raw(pose())).front is None
    assert rx.parse(raw(pose(front=None))).front is None
    assert rx.parse(raw(pose(front=1.23))).front == 1.23
    assert rx.parse(raw(pose(front=0))).front == 0.0
    stats = rx.Stats()
    stats.add(rx.parse(raw(pose(front=1.23))))
    assert "front 1.23 m" in stats.report(1.0)
    stats.add(rx.parse(raw(pose(seq=1, front=None))))
    assert "front - " in stats.report(1.0)


def test_ack_has_the_agreed_keys_and_is_not_a_pose():
    ack = rx.make_ack(SESSION.lower(), 412, 30, 1795875000.5)
    assert json.loads(ack) == {"v": 1, "t": "ack", "session": SESSION.lower(), "seq": 412, "heard": 30, "wall": 1795875000.5}
    with pytest.raises(rx.Foreign):  # a receiver that gets one drops it quietly
        rx.parse(ack)


def test_float32_quaternion_passes_the_unit_check():
    # 0.7071068 is sqrt(1/2) as a 32-bit float prints it.
    assert rx.parse(raw(pose(q=[0.0, 0.7071068, 0.0, 0.7071068]))).q[1] == 0.7071068


def test_losses_are_counted_from_seq():
    stats = rx.Stats()
    for seq in (0, 1, 2, 5, 6, 9):
        stats.add(rx.parse(raw(pose(seq=seq))))
    assert (stats.poses, stats.lost, stats.late) == (6, 4, 0)
    line = stats.report(1.0)
    assert "lost 4 (40.0%)" in line and "6.0/s" in line
    assert (stats.poses, stats.lost) == (0, 0)
    assert (stats.total_poses, stats.total_lost) == (6, 4)


def test_a_late_or_repeated_datagram_is_not_a_new_pose():
    stats = rx.Stats()
    for seq in (0, 1, 3, 2, 3, 4):
        stats.add(rx.parse(raw(pose(seq=seq, p=[seq, 0, 0]))))
    assert (stats.poses, stats.lost, stats.late) == (4, 1, 2)
    assert stats.last.seq == 4


def test_a_new_session_is_a_new_origin_and_not_a_loss():
    other = "9B2C4F1A-0000-4000-8000-000000000001"
    stats = rx.Stats()
    stats.add(rx.parse(raw(pose(seq=500, p=[3, 0, 4]))))
    stats.add(rx.parse(raw(pose(seq=501, p=[3, 0, 5]))))
    assert stats.distance_from_start() == pytest.approx(1.0)
    stats.add(rx.parse(raw(pose(seq=0, session=other, p=[0, 0, 0]))))
    stats.add(rx.parse(raw(pose(seq=1, session=other, p=[0, 0, -2]))))
    assert (stats.sessions, stats.lost, stats.late) == (2, 0, 0)
    assert stats.distance_from_start() == pytest.approx(2.0)


def test_a_stream_that_starts_mid_session_loses_nothing():
    stats = rx.Stats()
    stats.add(rx.parse(raw(pose(seq=900))))
    stats.add(rx.parse(raw(pose(seq=901))))
    assert stats.lost == 0


def test_rejects_are_counted_apart():
    stats = rx.Stats()
    for datagram in (b"junk", raw(pose(v=2)), raw(pose(track="lost"))):
        try:
            stats.add(rx.parse(datagram))
        except rx.WireError as error:
            stats.reject(error)
    assert (stats.invalid, stats.foreign) == (2, 1)
    line = stats.report(1.0)
    assert "INVALID 2" in line and "other v/t dropped 1" in line and line.startswith("no pose yet")


def test_tracking_states_and_hello_show_in_the_report():
    stats = rx.Stats()
    stats.add(rx.parse(raw(hello())))
    stats.add(rx.parse(raw(pose(seq=0, track="limited:initializing"))))
    stats.add(rx.parse(raw(pose(seq=1))))
    assert stats.hello.mount == "landscape_right"
    assert "limited:initializing=1,normal=1" in stats.report(1.0)
    assert stats.report(1.0) == "NO POSE in this interval"


def test_save_inside_the_repo_is_refused(tmp_path):
    assert rx.inside_git(ROOT / "run.jsonl")
    assert rx.inside_git(ROOT / "phone" / "run.jsonl")
    assert not rx.inside_git(ROOT / "phone" / "captures" / "run.jsonl")
    assert not rx.inside_git(tmp_path / "run.jsonl")


def test_the_script_receives_and_saves_over_udp(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    saved = tmp_path / "run.jsonl"
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "phone" / "receiver.py"), "--bind", "127.0.0.1",
         "--port", str(port), "--seconds", "1.5", "--save", str(saved)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert "listening" in process.stdout.readline()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(raw(hello()), ("127.0.0.1", port))
            for seq in (0, 1, 2, 4):
                sender.sendto(raw(pose(seq=seq, p=[0, 0, -0.5 * seq])), ("127.0.0.1", port))
            sender.sendto(b"junk", ("127.0.0.1", port))
            # The answer comes to the socket the poses left from.
            sender.settimeout(3)
            ack = json.loads(sender.recvfrom(2048)[0])
        out, _ = process.communicate(timeout=10)
    finally:
        process.kill()
    assert {k: ack[k] for k in ("v", "t", "session", "seq", "heard")} == {
        "v": 1, "t": "ack", "session": SESSION.lower(), "seq": 4, "heard": 4}
    assert abs(ack["wall"] - __import__("time").time()) < 10
    assert "hello: iPhone17,2, app 0.1.0, 30/s, mount landscape_right" in out
    assert "lost 1 (20.0%)" in out and "from start 2.000 m" in out and "INVALID 1" in out
    assert "total: 4 poses, 1 lost (20.00%), 1 session(s)" in out
    lines = saved.read_text().splitlines()
    assert len(lines) == 6
    assert json.loads(lines[1].split("\t", 1)[1])["seq"] == 0


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS: the app's code uses Apple's CoreFoundation, which swiftc on Linux does not have",
)
def test_the_apps_encoder_and_this_parser_agree(tmp_path):
    """Compile the app's own Wire.swift on the laptop and parse what it prints."""
    binary = tmp_path / "wire-sample"
    subprocess.run(
        ["swiftc", "-swift-version", "6", "-o", str(binary),
         str(ROOT / "phone" / "MedbotPhone" / "Wire" / "Wire.swift"),
         str(ROOT / "phone" / "MedbotPhone" / "Wire" / "FrontCorridor.swift"),
         str(ROOT / "phone" / "MedbotPhone" / "Scan" / "PointCloud.swift"),
         str(ROOT / "phone" / "MedbotPhone" / "Video" / "RTP.swift"),
         str(ROOT / "phone" / "Tests" / "WireSample" / "main.swift")],
        check=True,
    )
    scan = tmp_path / "scan.ply"
    acks = [
        rx.make_ack(SESSION.lower(), 412, 30, 1795875000.5).decode(),
        '{"v":1,"t":"ack","session":"%s","seq":0,"heard":0,"wall":1,"later":[1]}' % SESSION,  # unknown key
        '{"v":2,"t":"ack","session":"%s","seq":1,"heard":1,"wall":1}' % SESSION,              # another version
        '{"v":1,"t":"pose","session":"%s","seq":1,"heard":1,"wall":1}' % SESSION,             # another type
        '{"v":1,"t":"ack","session":"nope","seq":1,"heard":1,"wall":1}',
        '{"v":1,"t":"ack","session":"%s","seq":true,"heard":1,"wall":1}' % SESSION,
        '{"v":1,"t":"ack","session":"%s","seq":1.5,"heard":1,"wall":1}' % SESSION,
        '{"v":1,"t":"ack","session":"%s","seq":1,"wall":1}' % SESSION,
        "junk",
    ]
    lines = subprocess.run([str(binary), str(scan), *acks], check=True, capture_output=True, text=True).stdout.splitlines()
    assert len(lines) == 33 + len(acks)
    lines, corridor, cloud, rtp, tailnet, addresses, reopen, camera, placed, heard = (
        lines[:10], lines[10:19], lines[19:21], lines[21:27], lines[27], lines[28], lines[29], lines[30], lines[31:33], lines[33:])
    # "place" goes out only with "map":"relocalized"; the parser reads it (any spelling of the uuid).
    found, looking = (rx.parse(line.encode()) for line in placed)
    assert found.map == "relocalized" and found.place == "6ba7b810-9dad-11d1-80b4-00c04fd430c8"
    assert '"place"' not in placed[1] and looking.place is None
    # The typed list of laptop addresses: in order, each once.
    assert addresses == "addresses 100.101.2.3|192.168.1.10|laptop.local"
    # A link reopens only when acks came and stopped; a failing one waits longer each time (LinkRules in Wire.swift).
    assert reopen == "reopen 0010 retry 1,2,4,5,5"
    # The camera picture stays on a heard address, else goes to the first heard one.
    assert camera == "camera 0,1,1,0,1,nil"
    # Which targets the app sends through the Tailscale tunnel, not pinned to the wifi:
    # 7 tailnet addresses and names, then 10 that are not.
    assert tailnet == "tailnet " + "1" * 7 + "0" * 10
    # The app's reading of the laptop's ack.
    assert heard == [f"ack {SESSION} 412 30 1795875000.5", f"ack {SESSION} 0 0 1.0"] + ["ack nil"] * 7
    poses = [rx.parse(line.encode()) for line in lines[:7]]
    assert [p.seq for p in poses] == list(range(7))
    assert {p.track for p in poses[:6]} == rx.TRACK_STATES
    first = poses[0]
    assert first.session == SESSION.lower()
    assert first.ts == 81234.567891234 and first.wall == 1795875000.123456
    assert first.p == pytest.approx((1.25, -0.000012345, 12345.678), rel=1e-6)
    assert first.q == pytest.approx((0, 0.5**0.5, 0, 0.5**0.5), abs=1e-6)
    assert first.map == "none" and poses[6].map == "relocalized"
    greeting = rx.parse(lines[7].encode())
    assert greeting == rx.Hello(SESSION.lower(), "iPhone17,2", '0.1.0 "quoted" \\ \x01\n', 30.0, "landscape_right")
    # A pose with NaN or infinity is not sent at all.
    assert lines[8:] == ["nil", "nil"]
    assert poses[0].front == 1.23 and poses[1].front is None
    # FrontCorridor on ray-cast depth pictures (see Tests/WireSample/main.swift):
    # "<obstacle metres or clear> <metres the corridor is seen>", or nil for no reading.
    readings = dict(line.removeprefix("front ").split(" ", 1) for line in corridor)
    assert list(readings) == ["floor", "box", "tilted", "hand", "aside", "low", "speck", "down", "untrusted"]

    def obstacle(name):
        first, seen = readings[name].split()
        return first, float(seen)

    # A flat floor alone is no obstacle; the corridor is seen clear to near the LiDAR's reach.
    first, seen = obstacle("floor")
    assert first == "clear" and seen > 3.5
    # A box on the floor 1.5 m ahead: 1.5 m, with the phone level-ish, tilted and rolled, or held high.
    for name in ["box", "tilted", "hand"]:
        first, _ = obstacle(name)
        assert first != "clear" and abs(float(first) - 1.5) <= 0.03, (name, readings[name])
    # The same box beside the corridor, or too low to matter (5 cm), is no obstacle.
    assert obstacle("aside")[0] == "clear"
    assert obstacle("low")[0] == "clear"
    # Three noisy pixels at 0.3 m do not stop the robot.
    assert obstacle("speck")[0] == "clear"
    # Looking straight down, or only untrusted pixels: no reading.
    assert readings["down"] == "nil" and readings["untrusted"] == "nil"

    # PointCloud: one point for each 2 cm cube, and a binary PLY that scripts/scan-to-map.py can read.
    assert cloud[0] == "cloud 4"
    blob = scan.read_bytes()
    assert cloud[1] == f"ply {len(blob)}"
    header, _, body = blob.partition(b"end_header\n")
    assert header.decode("ascii").splitlines() == [
        "ply",
        "format binary_little_endian 1.0",
        "comment made by the test",
        "comment two lines",
        "element vertex 4",
        "property float x",
        "property float y",
        "property float z",
    ]
    assert len(body) == 4 * 12
    points = [struct.unpack_from("<3f", body, 12 * i) for i in range(4)]
    assert points[0] == pytest.approx((0.001, 0.001, 0.001))
    assert points[1] == pytest.approx((0.021, 0.001, 0.001))
    assert points[2] == pytest.approx((-0.001, 0.001, 0.001))
    assert points[3] == (1.5, -2.25, 3.125)

    # RTPPacketizer (RFC 6184). Header: 80, marker+type 96, sequence, timestamp, ssrc.
    assert rtp == [
        "rtp 8060fffe010203041122334467010203",        # a small NAL goes whole; not the last: no marker
        # A 10-byte NAL with room for 6: FU-A. Indicator 7c = NRI of 65 + type 28;
        # then start (85), middle (05), end (45) with the NAL's type 5. Sequence wraps.
        "rtp 8060ffff00015f90112233447c850a0b0c0d",
        "rtp 8060000000015f90112233447c050e0f1011",
        "rtp 80e0000100015f90112233447c4512",          # the picture's last packet: marker
        "framed 2400000301" "0203",
        "sdp a=fmtp:96 packetization-mode=1;profile-level-id=42c01f;sprop-parameter-sets=Z0LAH6o=,aM4=",
    ]
