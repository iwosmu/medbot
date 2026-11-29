"""The phone-robot link end to end (docs/phone-robot-link.md), and medbot's side of the "hold".

The end-to-end tests run the real watchdog (--walk-back --phone-link), the real bridge
(onboard/phone_bridge.py), the stand-in phone (scripts/fake-phone-link.py) and medbot, each a process
of its own, on 127.0.0.1. A UDP socket here is the motion controller. The link is cut by killing
medbot (the watchdog cannot tell that from a dead spot) or by freezing it (SIGSTOP), which lets it
come back (SIGCONT).
"""

import asyncio
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import websockets.sync.client as ws_client
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.drive import STATES, Busy, Driver, NotWaiting
from medbot.events import Events
from medbot.lite3 import ACK, ACK_MAGIC, BACK, DRIVE, HOLD, LISTEN, MANUAL_MODE, PROBE, WAIT, FullStick, Lite3Link, command, simple

ROOT = Path(__file__).resolve().parents[1]
VELOCITY = struct.Struct("<iiid")
STOP = command(0.0, 0.0, 0.0) * 3 + [simple(MANUAL_MODE)]


# --- medbot's side: the "hold" state ---------------------------------------------------------


class FakeRelay:
    """A watchdog that only acks, with the state the test sets."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.link = Lite3Link("127.0.0.1", self.sock.getsockname()[1], FullStick(0.3, 0.15, 0.5), auto_mode=True, relay=True, insecure=True)
        self.count = 0

    def answer(self, state):
        got = []
        while True:
            try:
                data, sender = self.sock.recvfrom(64)
            except TimeoutError:
                return got
            got.append(data)
            self.count += 1
            self.sock.sendto(ACK.pack(ACK_MAGIC, 1, 0, state, self.count), sender)


@pytest.fixture
def relay():
    r = FakeRelay()
    yield r
    r.sock.close()
    r.link.close()


def driver(relay, state):
    d = Driver(relay.link)
    me = object()
    d.take(me)
    relay.link.ping()
    relay.answer(state)
    return d, me


def test_old_states_keep_their_numbers_and_names():
    assert (DRIVE, BACK, WAIT, PROBE, LISTEN, HOLD) == (0, 1, 2, 3, 4, 5)
    assert STATES[:5] == ("drive", "back", "wait", "probe", "listen") and STATES[HOLD] == "hold"


def test_a_hold_refuses_driving_and_stand_sit(relay):
    d, me = driver(relay, HOLD | 2 << 8)
    assert d.command(me, 1, 0, 0) is False
    assert "stays with the person" in relay.link.last_error
    assert (relay.link.robot_state, relay.link.robot_leg) == (HOLD, 2)
    with pytest.raises(Busy):
        d.stand_sit()
    token = d.engage(lambda why: None)
    assert d.auto_command(token, 0.5, 0, 0) is False


def test_in_a_hold_the_person_can_drive_again_but_not_look(relay):
    d, me = driver(relay, HOLD)
    assert d.resume()
    assert relay.answer(HOLD) == [b"MBWDresu"]
    with pytest.raises(NotWaiting):
        d.probe(1, 0, 5)


def test_closing_the_tab_in_a_hold_stops_the_robot(relay):
    d, me = driver(relay, HOLD)
    d.leave(me)  # a watchdog from before 2026-11-29 ends a hold in a walk back: the stop goes out
    assert relay.answer(DRIVE) == STOP


def test_the_status_says_hold_and_the_page_can_answer(relay):
    app = create_app(relay.link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        relay.link.ping()
        relay.answer(HOLD | 1 << 8)
        assert client.get("/api/status").json()["recovery"] | {"quality": None} == {"state": "hold", "leg": 1, "quality": None}
        relay.link.ping()
        relay.answer(HOLD | 1 << 8)
        assert client.post("/api/recovery/resume").json()["sent"] is True
        assert client.post("/api/recovery/probe", json={"vx": 1, "vy": 0, "seconds": 5}).status_code == 409


def test_the_events_say_hold(relay, tmp_path):
    async def run():
        d = Driver(relay.link, tick_s=0.02, events=Events(tmp_path / "e.jsonl"))
        d.start()
        for state in (DRIVE, BACK, HOLD, BACK | 1 << 8, WAIT):
            await asyncio.sleep(0.1)
            relay.answer(state)
        await asyncio.sleep(0.1)
        await d.close()

    asyncio.run(run())
    lines = [json.loads(line) for line in (tmp_path / "e.jsonl").read_text().splitlines()]
    states = [(e.get("state"), e.get("leg")) for e in lines if e["event"] == "robot-state"]
    assert states == [("back", 0), ("hold", 0), ("back", 1), ("wait", None)]


def test_the_page_names_the_hold():
    js = (ROOT / "src" / "medbot" / "static" / "app.js").read_text()
    html = (ROOT / "src" / "medbot" / "static" / "index.html").read_text()
    assert 'recovery === "hold"' in js and "stays with the person: interview" in js
    assert 'id="held"' in html and 'id="held-drive"' in html


# --- end to end ----------------------------------------------------------------------------------


def free_port(kind=socket.SOCK_DGRAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bench:
    """fake controller + watchdog + bridge + stand-in phone + medbot, each its own process."""

    def __init__(self, tmp_path, watchdog_args=(), phone_args=()):
        self.controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.controller.bind(("127.0.0.1", 0))
        self.controller.settimeout(0.05)
        self.frames = []  # (when, frame)
        self.phone_lines = []
        self.running = True
        threading.Thread(target=self._record, daemon=True).start()
        relay, phone_link, app_port, self.page = free_port(), free_port(), free_port(socket.SOCK_STREAM), free_port(socket.SOCK_STREAM)
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        self.procs = []
        self.dog = self._start([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"), "--insecure-no-key", "--listen", f"127.0.0.1:{relay}",
                                "--controller", f"127.0.0.1:{self.controller.getsockname()[1]}", "--walk-back", "--pause-ms", "1000",
                                "--phone-link", f"127.0.0.1:{phone_link}", *watchdog_args], env, stderr=subprocess.PIPE)  # fmt: skip
        self.dog_lines = []
        threading.Thread(target=self._read_dog, daemon=True).start()
        self.phone = self._start([sys.executable, str(ROOT / "scripts" / "fake-phone-link.py"), "--listen", f"127.0.0.1:{app_port}", *phone_args],
                                 env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)  # fmt: skip
        threading.Thread(target=self._read_phone, daemon=True).start()
        self.bridge = self._start([sys.executable, str(ROOT / "onboard" / "phone_bridge.py"), "--phone", f"tcp:127.0.0.1:{app_port}",
                                   "--watchdog", f"127.0.0.1:{phone_link}", "--retry-s", "0.2"], env)  # fmt: skip
        self.bot = self._start([sys.executable, "-m", "medbot", "--relay-insecure", "--host", "127.0.0.1", "--relay", f"127.0.0.1:{relay}",
                                "--port", str(self.page), "--no-video", "--data-dir", str(tmp_path)], env)  # fmt: skip
        self.ws = None

    def _start(self, args, env, **kw):
        p = subprocess.Popen(args, env=env, **kw)
        self.procs.append(p)
        return p

    def _record(self):
        while self.running:
            try:
                self.frames.append((time.monotonic(), self.controller.recv(64)))
            except (TimeoutError, OSError):
                continue

    def _read_dog(self):
        for line in self.dog.stderr:
            self.dog_lines.append((time.monotonic(), line.decode(errors="replace").strip()))
            sys.stderr.write(line.decode(errors="replace"))

    def dog_said(self, text, since=0.0):
        """When the watchdog's log first said this, since then; None: not yet."""
        return next((t for t, line in list(self.dog_lines) if t >= since and text in line), None)

    def _read_phone(self):
        for line in self.phone.stdout:
            self.phone_lines.append((time.monotonic(), line.decode(errors="replace").strip()))

    def say(self, command):
        """A command to the stand-in phone."""
        self.phone.stdin.write((command + "\n").encode())
        self.phone.stdin.flush()

    def status(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.page}/api/status")
        with urllib.request.urlopen(req, timeout=2) as r:
            return json.loads(r.read())

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.page}{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})  # fmt: skip
        with urllib.request.urlopen(req, timeout=2) as r:
            return json.loads(r.read())

    def until(self, cond, seconds, step=0.05):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if cond():
                    return True
            except OSError:
                pass
            time.sleep(step)
        return False

    def ready(self):
        """medbot hears the watchdog, the phone hears the robot through the bridge."""
        assert self.until(lambda: self.status()["link"]["heard"], 15), "medbot never heard the watchdog"
        assert self.until(lambda: self.phone_saw("watchdog hears"), 10), "the phone never heard the robot"
        self.ws = ws_client.connect(f"ws://127.0.0.1:{self.page}/ws/drive", legacy=True)
        assert json.loads(self.ws.recv())["t"] == "hello"

    def drive(self, vx, seconds):
        for _ in range(int(seconds * 10)):
            self.ws.send(json.dumps({"t": "cmd", "vx": vx, "vy": 0, "yaw": 0}))
            time.sleep(0.1)

    def phone_saw(self, text, since=0.0):
        return any(text in line for t, line in self.phone_lines if t >= since)

    def vx(self, since=0.0, until=None):
        """(when, vx) of every forward/back velocity the controller got."""
        out = []
        for t, f in list(self.frames):
            if t >= since and (until is None or t < until) and len(f) == VELOCITY.size:
                code, _, _, v = VELOCITY.unpack(f)
                if code == 320:
                    out.append((t, v))
        return out

    def first(self, test, since):
        return next((t for t, v in self.vx(since) if test(v)), None)

    def close(self):
        self.running = False
        try:
            self.say("quit")
        except OSError:
            pass
        for p in self.procs:
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.terminate()
        for p in self.procs:
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
        self.controller.close()


@pytest.fixture
def make_bench(tmp_path):
    made = []

    def make(**kw):
        made.append(Bench(tmp_path, **kw))
        return made[-1]

    yield make
    for b in made:
        b.close()


def back(v):
    return v < 0


def forward(v):
    return v > 0


def test_link_cut_in_an_interview_the_robot_stays_until_it_ends(make_bench):
    bench = make_bench()
    bench.ready()
    bench.say("running")
    bench.drive(0.5, 1.0)
    cut = time.monotonic()
    bench.bot.send_signal(signal.SIGKILL)
    assert bench.until(lambda: bench.phone_saw("hold", cut), 4), "the phone sees the hold"
    time.sleep(3.0)
    assert bench.first(back, cut) is None, "it stays: no walk back"
    stop_at = next(t for t, v in bench.vx(cut) if v == 0.0)
    assert stop_at - cut < 0.8, "the stop came as without the phone"
    ended = time.monotonic()
    bench.say("ended done")
    assert bench.until(lambda: bench.phone_saw("wait", ended), 3), "then it waits for the person"
    time.sleep(3.0)
    assert bench.first(back, cut) is None, "never a walk back after a hold"


def test_the_phone_goes_silent_the_robot_waits_after_10_s(make_bench):
    bench = make_bench()
    bench.ready()
    bench.say("running")
    bench.drive(0.5, 1.0)
    cut = time.monotonic()
    bench.bot.send_signal(signal.SIGKILL)
    assert bench.until(lambda: bench.phone_saw("hold", cut), 4)
    silent = time.monotonic()
    bench.say("silent")
    assert bench.until(lambda: bench.dog_said("the hold ends", silent) is not None, 14)
    waited = bench.dog_said("no walk back after a hold", silent) - silent
    assert 9.5 < waited < 11.5, waited
    assert bench.first(back, cut) is None


def test_the_longest_hold(make_bench):
    bench = make_bench(watchdog_args=("--interview-max-s", "4"))
    bench.ready()
    bench.say("running")
    bench.drive(0.5, 1.0)
    cut = time.monotonic()
    bench.bot.send_signal(signal.SIGKILL)
    assert bench.until(lambda: bench.phone_saw("hold", cut), 4)
    held = next(t for t, line in bench.phone_lines if t >= cut and "hold" in line)
    assert bench.until(lambda: bench.phone_saw("wait", held), 10)
    waited = next(t for t, line in bench.phone_lines if t >= held and "wait" in line) - held
    assert 3.5 < waited < 5.0, waited  # 4 s, the phone's lines about 0.1 s late
    assert bench.first(back, cut) is None


def test_a_thing_ahead_ends_a_leg_that_goes_forward(make_bench):
    bench = make_bench(watchdog_args=("--listen-s", "2"))
    bench.ready()
    bench.say("ahead 0.4")
    bench.drive(-0.5, 2.0)  # it backs out: its walk back goes forward, where the phone looks
    cut = time.monotonic()
    bench.bot.send_signal(signal.SIGKILL)
    time.sleep(4.0)
    assert bench.first(forward, cut) is None, "something 0.4 m ahead: no step forward"
    clear = time.monotonic()
    bench.say("ahead clear")
    assert bench.until(lambda: bench.first(forward, clear) is not None, 4), "clear: the next leg"
    assert bench.first(forward, clear) - clear < 2.5  # at the end of the 2 s listen


def test_a_thing_ahead_ends_a_look_forward(make_bench):
    bench = make_bench()
    bench.ready()
    bench.drive(0.5, 1.0)
    bench.bot.send_signal(signal.SIGSTOP)  # the link goes, medbot does not
    time.sleep(4.0)  # the stop, 1 s of pause, then the walk back
    bench.bot.send_signal(signal.SIGCONT)
    assert bench.until(lambda: bench.status()["recovery"]["state"] == "wait", 15), "the link is back: it asks"
    assert bench.post("/api/recovery/probe", {"vx": 1, "vy": 0, "seconds": 8})["sent"] is True
    looked = time.monotonic()
    assert bench.until(lambda: bench.first(forward, looked) is not None, 2), "it looks forward"
    time.sleep(1.0)
    seen = time.monotonic()
    bench.say("ahead 0.4")
    assert bench.until(lambda: any(v == 0.0 for _, v in bench.vx(seen)), 1.0), "the look ends at once"
    stop_at = next(t for t, v in bench.vx(seen) if v == 0.0)
    assert stop_at - seen < 0.5
    time.sleep(1.0)
    assert bench.first(forward, stop_at + 0.05) is None, "no step forward after it"
    assert bench.until(lambda: bench.status()["recovery"]["state"] == "drive", 2), "the link held: medbot drives"
