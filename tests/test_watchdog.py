"""The watchdog together with medbot. Its own tests are in onboard/test_watchdog.py."""

import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import websockets.sync.client as ws_client

from medbot.lite3 import FullStick, Lite3Link, command

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("medbot_watchdog", ROOT / "onboard" / "medbot_watchdog.py")
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)


def test_watchdog_stop_is_medbots_stop():
    sent = []

    class Recorder(Lite3Link):
        def _write(self, datagrams):
            sent.extend(datagrams)
            return True

    Recorder("127.0.0.1", 9, auto_mode=True, insecure=True).stop()
    assert wd.stop_frames() == sent


def test_watchdog_velocity_bytes_are_medbots():
    dog_frames = [wd.VELOCITY.pack(wd.VX, 8, 1, 0.15), wd.VELOCITY.pack(wd.VY, 8, 1, -0.075), wd.VELOCITY.pack(wd.YAW, 8, 1, -0.25)]
    assert dog_frames == command(0.15, -0.075, 0.25)


def test_watchdog_drive_frames_are_medbots():
    sent = []

    class Recorder(Lite3Link):
        def _write(self, datagrams):
            sent.extend(datagrams)
            return True

    Recorder("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=True, insecure=True).send(0.5, -0.5, 0.5)
    assert wd.drive_frames(1, 0.15, -0.075, -0.25) == sent  # yaw in its wire sign


def free_port(kind=socket.SOCK_DGRAM) -> int:
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_kill_9_medbot_while_walking_the_watchdog_stops_the_robot(tmp_path):
    """medbot dies without a word: its own dead-man cannot run. The watchdog must stop the robot."""
    controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    controller.bind(("127.0.0.1", 0))
    controller.settimeout(0.05)
    relay_port, page_port = free_port(), free_port(socket.SOCK_STREAM)
    dog = subprocess.Popen([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"),
                            "--insecure-no-key",
                            "--listen", f"127.0.0.1:{relay_port}", "--controller", f"127.0.0.1:{controller.getsockname()[1]}",
                            "--timeout-ms", "500"])  # fmt: skip
    # Its own data folder: this medbot starts for real, and with none it wrote "mission.started" into the operator's log at every run.
    bot = subprocess.Popen([sys.executable, "-m", "medbot", "--relay-insecure", "--host", "127.0.0.1", "--relay", f"127.0.0.1:{relay_port}",
                            "--port", str(page_port), "--no-video", "--data-dir", str(tmp_path)], env={**os.environ, "PYTHONUNBUFFERED": "1"})  # fmt: skip
    try:
        for _ in range(100):
            try:
                ws = ws_client.connect(f"ws://127.0.0.1:{page_port}/ws/drive", legacy=True)
                break
            except OSError:
                time.sleep(0.1)
        assert json.loads(ws.recv())["t"] == "hello"
        for _ in range(5):
            ws.send(json.dumps({"t": "cmd", "vx": 0.5, "vy": 0, "yaw": 0}))
            time.sleep(0.1)
        bot.send_signal(signal.SIGKILL)
        killed = time.monotonic()
        got, stop_at = [], None
        while time.monotonic() - killed < 2.0:
            try:
                d = controller.recv(64)
            except TimeoutError:
                continue
            got.append(d)
            if got[-len(wd.stop_frames()):] == wd.stop_frames():
                stop_at = time.monotonic()
                break
        assert stop_at is not None, "the watchdog sent no stop"
        assert stop_at - killed < 0.8  # 500 ms timeout plus scheduling
        assert wd.VELOCITY.pack(wd.VX, 8, 1, 0.3) in got  # it walked through the watchdog first
    finally:
        bot.kill()
        dog.send_signal(signal.SIGTERM)
        dog.wait(3)
        controller.close()


def test_kill_9_with_walk_back_the_stop_comes_first_then_the_walk_back():
    """The laptop dies: the watchdog cannot tell that from a dead spot. Stop first, wait, then walk back."""
    controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    controller.bind(("127.0.0.1", 0))
    controller.settimeout(0.05)
    relay_port, page_port = free_port(), free_port(socket.SOCK_STREAM)
    dog = subprocess.Popen([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"),
                            "--insecure-no-key",
                            "--listen", f"127.0.0.1:{relay_port}", "--controller", f"127.0.0.1:{controller.getsockname()[1]}",
                            "--timeout-ms", "500", "--walk-back", "--pause-ms", "300"])  # fmt: skip
    bot = subprocess.Popen([sys.executable, "-m", "medbot", "--relay-insecure", "--host", "127.0.0.1", "--relay", f"127.0.0.1:{relay_port}",
                            "--port", str(page_port), "--no-video"], env={**os.environ, "PYTHONUNBUFFERED": "1"})  # fmt: skip
    stop = wd.stop_frames()
    try:
        for _ in range(100):
            try:
                ws = ws_client.connect(f"ws://127.0.0.1:{page_port}/ws/drive", legacy=True)
                break
            except OSError:
                time.sleep(0.1)
        assert json.loads(ws.recv())["t"] == "hello"
        for _ in range(5):
            ws.send(json.dumps({"t": "cmd", "vx": 0.5, "vy": 0, "yaw": 0}))
            time.sleep(0.1)
        bot.send_signal(signal.SIGKILL)
        killed = time.monotonic()
        got = []  # (when, frame)
        while time.monotonic() - killed < 4.0:
            try:
                got.append((time.monotonic(), controller.recv(64)))
            except TimeoutError:
                continue
        frames = [f for _, f in got]
        first_stop = next(i for i in range(len(frames)) if frames[i:i + len(stop)] == stop)
        backwards = [i for i, f in enumerate(frames) if len(f) == wd.VELOCITY.size and wd.VELOCITY.unpack(f)[0] == wd.VX and wd.VELOCITY.unpack(f)[3] < 0]
        first_back = backwards[0]  # the walk back, at its own slow pace
        assert all(wd.VELOCITY.unpack(frames[i])[3] >= -wd.BACK_MPS / wd.BACK_GAIN - 1e-9 for i in backwards)
        assert got[first_stop + len(stop) - 1][0] - killed < 0.8  # the stop first, as without --walk-back
        assert first_back > first_stop
        assert got[first_back][0] - got[first_stop + len(stop) - 1][0] >= 0.25  # nothing during the pause
        assert frames[-len(stop):] == stop  # and it ends standing
    finally:
        bot.kill()
        dog.send_signal(signal.SIGTERM)
        dog.wait(3)
        controller.close()
