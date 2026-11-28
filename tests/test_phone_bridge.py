"""The phone bridge (onboard/phone_bridge.py): the wire, the usbmuxd client, the bridge itself.

The usbmuxd here is a stand-in, written from usbmuxd's source (src/client.c, src/usbmuxd-proto.h):
the real one was not available. docs/phone-robot-link.md has the contract.
"""

import importlib.util
import math
import os
import plistlib
import shutil
import socket
import struct
import tempfile
import threading
import time
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pb = load("phone_bridge", ROOT / "onboard" / "phone_bridge.py")
wd = load("medbot_watchdog", ROOT / "onboard" / "medbot_watchdog.py")


def state(**kw):
    body = {"seq": 1, "interview": "running", "ahead": 1.5, "ahead_age": 0.05}
    body.update(kw)
    return pb.frame(pb.KIND_STATE, body)


# --- the wire ------------------------------------------------------------------------------


def test_a_frame_is_header_body_crc():
    f = pb.frame(1, {"seq": 42})
    assert f[:8] == b"MBPL\x01\x01" + struct.pack("<H", len(b'{"seq":42}'))
    assert f[8:-4] == b'{"seq":42}'
    assert struct.unpack("<I", f[-4:])[0] == zlib.crc32(f[:-4])


def test_the_documented_example_bytes():
    f = pb.frame(1, {"seq": 42, "clock": 812.25, "interview": "running", "since": 31.5, "ahead": 1.27, "person": True, "ahead_age": 0.08})
    assert len(f) == 116 and f[:8].hex() == "4d42504c01016800" and f[-4:].hex() == "60431a1c"
    doc = (ROOT / "docs" / "phone-robot-link.md").read_text()
    assert "60431a1c" in doc and "de4d46b5" in doc
    g = pb.frame(2, {"seq": 42, "heard": 10, "bad": 0, "watchdog": "hears", "state": "hold", "leg": 0})
    assert g[-4:].hex() == "de4d46b5"


def test_frames_in_pieces_and_together():
    r = pb.Reader()
    data = state(seq=1) + state(seq=2) + state(seq=3)
    got = []
    for i in range(len(data)):
        got += r.feed(data[i:i + 1])
    assert [obj["seq"] for _, obj in got] == [1, 2, 3]
    assert (r.good, r.bad) == (3, 0)


def test_bad_frames_are_dropped_and_counted_and_the_next_one_is_found():
    good = state(seq=7)
    bad_crc = bytearray(state(seq=8))
    bad_crc[-1] ^= 0xFF
    v2 = bytearray(state(seq=9))
    v2[4] = 2
    not_object = pb.HEADER.pack(b"MBPL", 1, 1, 3) + b"[1]"
    not_object += struct.pack("<I", zlib.crc32(not_object))
    not_json = pb.HEADER.pack(b"MBPL", 1, 1, 3) + b"{x}"
    not_json += struct.pack("<I", zlib.crc32(not_json))
    too_long = pb.HEADER.pack(b"MBPL", 1, 1, 2000)
    r = pb.Reader()
    got = r.feed(b"junk" + bytes(bad_crc) + bytes(v2) + not_object + not_json + too_long + good)
    assert [obj["seq"] for _, obj in got] == [7]
    assert r.bad == 6  # the junk, then each of the five bad frames
    assert r.good == 1


def test_junk_alone_is_one_bad_and_keeps_little():
    r = pb.Reader()
    for _ in range(100):
        r.feed(b"x" * 100)
    assert r.bad == 1 and len(r.buf) <= 3


def test_every_field_has_a_not_known():
    s = pb.read_state({"seq": 3})
    assert s == {"seq": 3, "clock": None, "interview": "unknown", "reason": None, "since": None, "ahead": None, "person": None, "ahead_age": None}
    s = pb.read_state({"seq": 3, "interview": "Running", "ahead": "far", "person": "yes", "ahead_age": -1, "since": float("nan"), "clock": True})
    assert (s["interview"], s["ahead"], s["person"], s["ahead_age"], s["since"], s["clock"]) == ("unknown", None, None, None, None, None)
    assert pb.read_state({"seq": 3, "ahead": "clear"})["ahead"] == math.inf
    assert pb.read_state({"seq": 3, "ahead": -0.5})["ahead"] is None
    assert pb.read_state({"seq": 3, "interview": "ended", "reason": "bored"})["reason"] == "unknown"
    assert pb.read_state({"seq": 3, "interview": "ended", "reason": "done"})["reason"] == "done"
    assert pb.read_state({"seq": 3, "interview": "running", "reason": "done"})["reason"] is None


@pytest.mark.parametrize("seq", [None, -1, 2**32, 1.5, True, "1"])
def test_a_frame_without_a_valid_seq_is_dropped(seq):
    assert pb.read_state({"seq": seq} if seq is not None else {}) is None


def test_the_datagram_is_the_watchdogs():
    assert (pb.PHONE.format, pb.PHONE_MAGIC, pb.PHONE_ACK.format, pb.PHONE_ACK_MAGIC, pb.WATCHDOG_PORT, pb.AGE_UNKNOWN) == \
        (wd.PHONE.format, wd.PHONE_MAGIC, wd.PHONE_ACK.format, wd.PHONE_ACK_MAGIC, wd.PHONE_PORT, wd.AGE_UNKNOWN)
    assert pb.INTERVIEWS.index("running") == wd.INTERVIEW_RUNNING and pb.INTERVIEWS.index("ended") == wd.INTERVIEW_ENDED
    assert pb.INTERVIEWS.index("none") == wd.INTERVIEW_NONE and pb.INTERVIEWS.index("unknown") == wd.INTERVIEW_UNKNOWN
    assert pb.STATES == ("drive", "back", "wait", "probe", "listen", "hold")
    assert (wd.DRIVE, wd.BACK, wd.WAIT, wd.PROBE, wd.LISTEN, wd.HOLD) == tuple(range(6))
    d = pb.to_watchdog(pb.read_state({"seq": 9, "interview": "ended", "reason": "person_left", "since": 2.5, "ahead": 0.42, "person": True, "ahead_age": 0.08}))
    magic, version, interview, reason, person, ahead, age, since, seq = wd.PHONE.unpack(d)
    assert (magic, version, interview, reason, person, age, since, seq) == (b"MBWDphon", 1, 3, 3, 2, 80, 2500, 9)
    assert ahead == pytest.approx(0.42)
    d = pb.to_watchdog(pb.read_state({"seq": 1}))
    _, _, interview, reason, person, ahead, age, since, _ = wd.PHONE.unpack(d)
    assert (interview, reason, person, age, since) == (0, 0, 0, 0xFFFF, 0xFFFFFFFF) and math.isnan(ahead)
    assert wd.PHONE.unpack(pb.to_watchdog(pb.read_state({"seq": 1, "ahead": "clear", "ahead_age": 0})))[5] == math.inf
    # ahead without its age: not known on the robot
    assert wd.PHONE.unpack(pb.to_watchdog(pb.read_state({"seq": 1, "ahead": 0.3})))[6] == 0xFFFF


# --- usbmuxd -------------------------------------------------------------------------------


class FakeUsbmuxd:
    """usbmuxd's plist protocol (version 1, message 8), as its source reads: ListDevices and Connect.
    After a Connect with result 0 the socket carries the "app's" bytes: here, what phone() does."""

    def __init__(self, devices, listening=(47810,), phone=None):
        self.dir = tempfile.mkdtemp(prefix="mux")  # a short path: unix socket paths are short on macOS
        self.path = os.path.join(self.dir, "usbmuxd")
        self.devices, self.listening, self.phone = devices, listening, phone
        self.asked = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(5)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def read(self, c):
        head = b""
        while len(head) < 16:
            got = c.recv(16 - len(head))
            if not got:
                return None, None
            head += got
        length, version, message, tag = struct.unpack("<IIII", head)
        assert (version, message) == (1, 8)
        body = b""
        while len(body) < length - 16:
            body += c.recv(length - 16 - len(body))
        return tag, plistlib.loads(body)

    def send(self, c, tag, d):
        p = plistlib.dumps(d, fmt=plistlib.FMT_XML)
        c.sendall(struct.pack("<IIII", 16 + len(p), 1, 8, tag) + p)

    def serve(self):
        while True:
            try:
                c, _ = self.server.accept()
            except OSError:
                return
            try:
                tag, msg = self.read(c)
            except OSError:
                msg = None
            if msg is None:
                c.close()
                continue
            self.asked.append(msg)
            if msg["MessageType"] == "ListDevices":
                self.send(c, tag, {"DeviceList": [{"MessageType": "Attached", "DeviceID": i, "Properties": p} for i, p in self.devices]})
                c.close()
            elif msg["MessageType"] == "Connect":
                port = socket.ntohs(msg["PortNumber"])
                ok = msg["DeviceID"] in [i for i, _ in self.devices] and port in self.listening
                self.send(c, tag, {"MessageType": "Result", "Number": 0 if ok else 3})
                if ok and self.phone:
                    threading.Thread(target=self.phone, args=(c,), daemon=True).start()
                elif not ok:
                    c.close()

    def close(self):
        self.server.close()
        shutil.rmtree(self.dir, ignore_errors=True)


USB = {"ConnectionType": "USB", "SerialNumber": "phone-a", "ProductID": 4776}
WIFI = {"ConnectionType": "Network", "SerialNumber": "phone-b"}


def test_usbmux_connects_to_the_apps_port_on_the_phone_on_the_cable():
    def phone(c):
        try:
            c.sendall(state(seq=5))
            c.recv(1)
        except OSError:
            pass

    mux = FakeUsbmuxd([(3, WIFI), (7, USB)], phone=phone)
    try:
        s = pb.usbmux_connect(47810, path=mux.path)
        r = pb.Reader()
        got = []
        while not got:
            got = r.feed(s.recv(4096))
        assert got[0][1]["seq"] == 5
        s.close()
        connect = [m for m in mux.asked if m["MessageType"] == "Connect"][0]
        assert connect["DeviceID"] == 7  # the USB one, not the one over wifi
        assert connect["PortNumber"] == socket.htons(47810) == struct.unpack("<H", struct.pack(">H", 47810))[0]
    finally:
        mux.close()


def test_usbmux_says_why_it_cannot():
    mux = FakeUsbmuxd([(3, WIFI)])
    try:
        with pytest.raises(ConnectionError, match="no phone on the cable"):
            pb.usbmux_connect(47810, path=mux.path)
    finally:
        mux.close()
    mux = FakeUsbmuxd([(7, USB)], listening=())
    try:
        with pytest.raises(ConnectionError, match="refused port 47810"):
            pb.usbmux_connect(47810, path=mux.path)
        with pytest.raises(ConnectionError, match="no phone on the cable"):
            pb.usbmux_connect(47810, udid="another-phone", path=mux.path)
    finally:
        mux.close()
    with pytest.raises(OSError):
        pb.usbmux_connect(47810, path="/nonexistent/usbmuxd")


def test_open_stream_specs():
    with pytest.raises(ValueError):
        pb.open_stream("serial:/dev/x")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        s = pb.open_stream("tcp:127.0.0.1:%d" % srv.getsockname()[1])
        s.close()
    finally:
        srv.close()
    with pytest.raises(SystemExit):
        pb.options(["--phone", "usb:1", "--watchdog", "127.0.0.1:43991"])
    a = pb.options(["--watchdog", "192.0.2.3"])
    assert a.phone == "usbmux:47810" and pb.host_port(a.watchdog, pb.WATCHDOG_PORT) == ("192.0.2.3", 43991)


# --- the bridge ------------------------------------------------------------------------------


class Phone:
    """A phone app in the test: a TCP server that sends state frames while self.talking."""

    def __init__(self):
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(2)
        self.port = self.server.getsockname()[1]
        self.talking, self.interview, self.seq = True, "running", 0
        self.answers, self.connections, self.conn = [], 0, None
        self.running = True
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        self.server.settimeout(0.05)
        while self.running:
            try:
                c, _ = self.server.accept()
            except OSError:
                continue
            self.connections += 1
            self.conn = c
            c.settimeout(0.05)
            r = pb.Reader()
            while self.running and self.conn is c:
                if self.talking:
                    self.seq += 1
                    try:
                        c.sendall(state(seq=self.seq, interview=self.interview))
                    except OSError:
                        break
                try:
                    data = c.recv(4096)
                    if not data:
                        break
                    self.answers += [obj for kind, obj in r.feed(data) if kind == pb.KIND_ANSWER]
                except socket.timeout:
                    pass
                except OSError:
                    break
                time.sleep(0.05)
            c.close()

    def drop(self):
        c, self.conn = self.conn, None
        if c:
            c.close()

    def close(self):
        self.running = False
        self.drop()
        self.server.close()


class Watchdog:
    """The watchdog's phone port in the test: acks each datagram with a state."""

    def __init__(self, state=wd.HOLD | 1 << 8):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.state, self.got, self.running = state, [], True
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while self.running:
            try:
                d, sender = self.sock.recvfrom(64)
            except OSError:
                continue
            self.got.append(wd.PHONE.unpack(d))
            try:
                self.sock.sendto(wd.PHONE_ACK.pack(wd.PHONE_ACK_MAGIC, 1, self.state, len(self.got)), sender)
            except OSError:
                pass  # closed at the end of the test

    def close(self):
        self.running = False
        self.sock.close()


@pytest.fixture
def rig():
    phone, dog = Phone(), Watchdog()
    bridge = pb.Bridge("tcp:127.0.0.1:%d" % phone.port, dog.sock.getsockname(), silent_s=0.6, retry_s=0.1, answer_s=0.2)
    running = [True]
    thread = threading.Thread(target=bridge.serve, args=(lambda: running[0],), daemon=True)
    thread.start()
    yield phone, dog, bridge
    running[0] = False
    thread.join(2)
    bridge.close()
    phone.close()
    dog.close()


def wait_for(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_the_bridge_passes_the_state_on_and_answers(rig):
    phone, dog, bridge = rig
    assert wait_for(lambda: len(dog.got) >= 5)
    assert all(g[0] == b"MBWDphon" and g[2] == wd.INTERVIEW_RUNNING for g in dog.got)
    assert [g[8] for g in dog.got[:5]] == list(range(dog.got[0][8], dog.got[0][8] + 5))
    assert wait_for(lambda: any(a["watchdog"] == "hears" and a["state"] == "hold" for a in phone.answers))
    last = phone.answers[-1]
    assert last["leg"] == 1 and last["heard"] > 0 and last["seq"] is not None and last["bad"] == 0


def test_the_bridge_connects_again_after_the_phone_closes(rig):
    phone, dog, bridge = rig
    assert wait_for(lambda: phone.connections == 1 and len(dog.got) > 2)
    phone.drop()
    assert wait_for(lambda: phone.connections == 2)
    n = len(dog.got)
    assert wait_for(lambda: len(dog.got) > n + 2)


def test_a_silent_phone_is_left_and_connected_again(rig):
    phone, dog, bridge = rig
    assert wait_for(lambda: len(dog.got) > 2)
    phone.talking = False
    n = len(dog.got)
    time.sleep(0.3)
    assert len(dog.got) <= n + 1, "nothing of its own to the watchdog"
    assert wait_for(lambda: phone.connections >= 2, 3)
    phone.talking = True
    assert wait_for(lambda: len(dog.got) > n + 2)


def test_no_phone_no_datagrams_and_it_keeps_trying():
    dog = Watchdog()
    port = socket.socket()
    port.bind(("127.0.0.1", 0))
    free = port.getsockname()[1]
    port.close()  # nothing listens there
    bridge = pb.Bridge("tcp:127.0.0.1:%d" % free, dog.sock.getsockname(), retry_s=0.05)
    try:
        for _ in range(20):
            bridge.step(0.01)
        assert dog.got == [] and bridge.stream is None and bridge.why_not
    finally:
        bridge.close()
        dog.close()


def test_the_bridge_through_usbmuxd():
    phone_frames = [state(seq=i) for i in range(5)]

    def phone(c):
        try:
            for f in phone_frames:
                c.sendall(f)
        except OSError:
            pass
        time.sleep(1)

    mux, dog = FakeUsbmuxd([(7, USB)], phone=phone), Watchdog()
    bridge = pb.Bridge("usbmux:47810", dog.sock.getsockname(), usbmuxd=mux.path)
    try:
        end = time.monotonic() + 3
        while len(dog.got) < 5 and time.monotonic() < end:
            bridge.step(0.02)
        assert [g[8] for g in dog.got] == [0, 1, 2, 3, 4]
    finally:
        bridge.close()
        dog.close()
        mux.close()
