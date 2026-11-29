"""The app's end of the cable link to the robot (docs/phone-robot-link.md), compiled and run on the laptop.

phone/MedbotPhone/Wire/PhoneLinkWire.swift makes and reads "medbot phone link v1"; Net/PhoneLinkServer.swift is
the TCP server on the app's port. Here they meet the robot side as it is on main: the bridge's own decoder and
encoder (onboard/phone_bridge.py), and the bridge itself as a process, connected to the Swift server over TCP on
127.0.0.1, with this test as the watchdog. No phone, no cable, no Jetson.
"""

from __future__ import annotations

import importlib.util
import math
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
SOURCES = [APP / "Wire" / "PhoneLinkWire.swift", APP / "Wire" / "AheadSectors.swift", APP / "Wire" / "FloorLevel.swift", APP / "Wire" / "FrontCorridor.swift",
           APP / "Net" / "PhoneLinkServer.swift", ROOT / "phone" / "Tests" / "LinkSample" / "main.swift"]  # fmt: skip

spec = importlib.util.spec_from_file_location("phone_bridge", ROOT / "onboard" / "phone_bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS: the app's code uses Apple's Foundation and Network",
)


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    binary = tmp_path_factory.mktemp("link-sample") / "link-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-O", "-o", str(binary), *map(str, SOURCES)], check=True)
    return binary


def frames_out(sample, stdin: bytes = b"") -> dict[str, str]:
    out = subprocess.run([str(sample), "frames"], input=stdin.hex() + "\n", check=True, capture_output=True, text=True).stdout
    return dict(line.split(" ", 1) if " " in line else (line, "") for line in out.splitlines())


def test_the_apps_frame_is_the_contracts_example_byte_for_byte(sample):
    out = frames_out(sample)
    doc = (ROOT / "docs" / "phone-robot-link.md").read_text()
    assert "60431a1c" in doc
    blob = bytes.fromhex(out["example"])
    assert blob.hex().endswith("60431a1c") and len(blob) == 116
    reader = bridge.Reader()
    ((kind, body),) = reader.feed(blob)
    assert kind == bridge.KIND_STATE and reader.bad == 0
    assert bridge.read_state(body) == {"seq": 42, "clock": 812.25, "interview": "running", "reason": None, "since": 31.5,
                                       "ahead": 1.27, "person": True, "ahead_age": 0.08}  # fmt: skip
    assert out["crc"] == "cbf43926"  # CRC-32's check value: the same as zlib's


def test_every_field_has_its_not_known(sample):
    out = frames_out(sample)
    ended = bridge.read_state(__import__("json").loads(out["ended"]))
    assert ended["interview"] == "ended" and ended["reason"] == "no_answer" and ended["ahead"] is None and ended["ahead_age"] is None
    assert ended["clock"] is None and ended["person"] is None
    clear = bridge.read_state(__import__("json").loads(out["clear"]))
    assert clear["seq"] == 2**32 - 1 and clear["ahead"] == math.inf and "reason" not in out["clear"]  # "reason" only with "ended"
    assert '"reason":"unknown"' in out["odd-reason"]  # a reason the contract does not have is sent as unknown


def test_ahead_is_the_nearest_thing_in_the_corridor_and_not_seen_is_not_clear(sample):
    out = frames_out(sample)
    assert out["ahead-clear"] == "clear 0.05"
    assert out["ahead-box"] == "1.40 0.05"
    assert out["ahead-side"] == "0.50 0.05"  # 0.24 m to the side at 0.5 m: in the 0.6 m corridor
    assert out["ahead-far"] == "clear 0.05"  # 0.97 m to the side: not
    assert out["ahead-dark"] == "0.12 0.05"  # one sector with too few trusted pixels: a thing at the near limit
    assert out["ahead-zero"] == "0.01 0.05"  # 0 m is never "clear"
    for case in ("old", "tracking", "covered", "none"):  # older than 0.5 s, tracking lost, the report untrusted, no report
        assert out[f"ahead-{case}"] == "unknown null", case


def test_the_apps_reader_reads_the_bridges_answers_through_junk(sample):
    answer = bridge.frame(bridge.KIND_ANSWER, {"seq": 42, "heard": 10, "bad": 0, "watchdog": "hears", "state": "hold", "leg": 0})
    other = bridge.frame(bridge.KIND_ANSWER, {"seq": None, "heard": 0, "bad": 3, "watchdog": "silent", "state": "unknown", "leg": 2, "new": 1})
    broken = bytearray(answer)
    broken[-1] ^= 0xFF  # a bad CRC
    stream = b"junk" + answer + bytes(broken) + b"\x00MB" + other + bridge.frame(9, {"x": 1}) + answer[:5]
    py = bridge.Reader()
    py_frames = py.feed(stream)
    out = frames_out(sample, stream)
    good, bad, got = out["read"].split(" ", 2)
    assert (int(good), int(bad)) == (py.good, py.bad) == (3, 2)  # as the bridge counts: the junk and the bad CRC; the stray "\x00MB" joins the bad frame's run
    assert got.split() == ["2:42/10/0/hears/hold/0", "2:null/0/3/silent/unknown/2", "9:-"]
    assert [k for k, _ in py_frames] == [2, 2, 9]


def test_only_the_phones_own_address_is_the_robot(sample):
    assert frames_out(sample)["loopback"] == "true true true false false"  # 127.0.0.1, ::1, ::ffff:127.0.0.1, a wifi address, link-local


def free_port(kind=socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_bridge_reads_the_apps_server_and_the_app_hears_the_robot(sample):
    """The real bridge, connected over TCP to the Swift server; this test is the watchdog."""
    app_port = free_port()
    watchdog = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    watchdog.bind(("127.0.0.1", 0))
    watchdog.settimeout(0.2)
    phone = subprocess.Popen([str(sample), "serve", str(app_port), "9", "running", "0.4"], stdout=subprocess.PIPE, text=True)
    time.sleep(0.5)
    link = subprocess.Popen([sys.executable, str(ROOT / "onboard" / "phone_bridge.py"), "--phone", f"tcp:127.0.0.1:{app_port}",
                             "--watchdog", "127.0.0.1:%d" % watchdog.getsockname()[1], "--retry-s", "0.3"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    got = []
    try:
        end = time.monotonic() + 4.0
        while time.monotonic() < end:
            try:
                data, addr = watchdog.recvfrom(256)
            except TimeoutError:
                continue
            got.append((time.monotonic(), bridge.PHONE.unpack(data)))
            # The watchdog's answer: hold (5), leg 0, the datagrams it heard.
            watchdog.sendto(bridge.PHONE_ACK.pack(bridge.PHONE_ACK_MAGIC, 1, 5, len(got)), addr)
        out, _ = phone.communicate(timeout=15)
    finally:
        link.terminate()
        link.wait(5)
        phone.kill()
        watchdog.close()
    assert len(got) >= 20, len(got)  # 10 a second
    rate = (len(got) - 1) / (got[-1][0] - got[0][0])
    assert 7 <= rate <= 12, rate
    magic, version, interview, reason, person, ahead, ahead_age, since, seq = got[-1][1]
    assert (magic, version) == (b"MBWDphon", 1)
    assert bridge.INTERVIEWS[interview] == "running" and reason == 0 and person == 0
    assert ahead == pytest.approx(0.4) and ahead_age == 50
    seqs = [g[1][-1] for g in got]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    lines = out.splitlines()
    assert any("hears=true state=hold leg=0 watchdog=hears heard>0=true" in line for line in lines), out
    assert lines[-1].startswith("end sent>0=true bad=0 connections=1 refused=0"), out


def test_no_answer_for_3_s_closes_the_connection_and_a_new_one_replaces_it(sample):
    """A bridge that connects and says nothing (half dead after a pull): the app closes it; the next one is taken."""
    app_port = free_port()
    phone = subprocess.Popen([str(sample), "serve", str(app_port), "6", "none", "clear"], stdout=subprocess.PIPE, text=True)
    try:
        time.sleep(0.5)
        quiet = socket.create_connection(("127.0.0.1", app_port))
        quiet.settimeout(5)
        start, data = time.monotonic(), b""
        while True:
            chunk = quiet.recv(4096)
            if not chunk:
                break
            data += chunk
        closed_after = time.monotonic() - start
        frames = bridge.Reader().feed(data)
        assert 2.8 <= closed_after <= 4.0, closed_after
        assert 25 <= len(frames) <= 40 and all(bridge.read_state(b)["interview"] == "none" for _, b in frames)
        assert all(bridge.read_state(b)["ahead"] == math.inf for _, b in frames)
        second = socket.create_connection(("127.0.0.1", app_port))
        second.settimeout(2)
        assert bridge.Reader().feed(second.recv(4096))  # the next connection gets frames
        second.close()
        out, _ = phone.communicate(timeout=15)
        assert "connections=2" in out.splitlines()[-1], out
    finally:
        phone.kill()
