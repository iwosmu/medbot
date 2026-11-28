"""The watchdog together with medbot. Its own tests are in onboard/test_watchdog.py."""

import importlib.util
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx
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

    Recorder("127.0.0.1", 9, auto_mode=True).stop()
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

    Recorder("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=True).send(0.5, -0.5, 0.5)
    assert wd.drive_frames(1, 0.15, -0.075, -0.25) == sent  # yaw in its wire sign


def free_port(kind=socket.SOCK_DGRAM) -> int:
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve_test_gateway():
    """Run the normal gateway CLI with a private, local SMS inbox for this test."""
    from medic_gateway import MedicAccount

    from medbot.__main__ import main
    from medbot.fleet_auth import FleetAuth, hash_password

    class FileInbox(MedicAccount):
        async def start(self, phone):
            request_id = await super().start(phone)
            Path(os.environ["TEST_SMS_INBOX"]).write_text(self.latest)
            return request_id

    password = os.environ.pop("TEST_MEDIC_PASSWORD")
    account = FileInbox(password, hash_password(password))
    with patch.object(FleetAuth, "from_env", return_value=account.auth):
        main()


def start_gateway(tmp_path, relay_port, page_port):
    password = secrets.token_urlsafe(24)
    inbox = tmp_path / "sms"
    env = {**os.environ, "TEST_MEDIC_PASSWORD": password, "TEST_SMS_INBOX": str(inbox),
           "MEDBOT_EVENTS_DB": str(tmp_path / "events.db"), "CLICKHOUSE_URL": "", "MEDBOT_CLIPS_DIR": ""}
    bot = subprocess.Popen([sys.executable, __file__, "--host", "127.0.0.1", "--relay", f"127.0.0.1:{relay_port}",
                            "--port", str(page_port), "--no-video", "--data-dir", str(tmp_path)], env=env)  # fmt: skip
    return bot, password, inbox


def connect_verified_driver(page_port, password, inbox):
    with httpx.Client(base_url=f"http://127.0.0.1:{page_port}", trust_env=False) as client:
        for _ in range(100):
            try:
                client.get("/login").raise_for_status()
                break
            except httpx.ConnectError:
                time.sleep(0.1)
        client.post("/api/auth/login", json={"username": "medic", "password": password}).raise_for_status()
        client.post("/api/auth/login/verify", json={"code": inbox.read_text()}).raise_for_status()
        client.post("/api/auth/robots/cerber/challenge").raise_for_status()
        client.post("/api/auth/robots/cerber/verify", json={"code": inbox.read_text()}).raise_for_status()
        cookie = client.build_request("GET", "/").headers["cookie"]
    return ws_client.connect(f"ws://127.0.0.1:{page_port}/ws/drive", legacy=True,
                           additional_headers={"Cookie": cookie}, proxy=None)


def test_kill_9_medbot_while_walking_the_watchdog_stops_the_robot(tmp_path):
    """medbot dies without a word: its own dead-man cannot run. The watchdog must stop the robot."""
    controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    controller.bind(("127.0.0.1", 0))
    controller.settimeout(0.05)
    relay_port, page_port = free_port(), free_port(socket.SOCK_STREAM)
    dog = subprocess.Popen([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"),
                            "--listen", f"127.0.0.1:{relay_port}", "--controller", f"127.0.0.1:{controller.getsockname()[1]}",
                            "--timeout-ms", "500"])  # fmt: skip
    bot, password, inbox = start_gateway(tmp_path, relay_port, page_port)
    try:
        ws = connect_verified_driver(page_port, password, inbox)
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
        assert wd.VELOCITY.pack(wd.VX, 8, 1, 0.15) in got  # it walked through the watchdog first
    finally:
        bot.kill()
        bot.wait(3)
        dog.send_signal(signal.SIGTERM)
        dog.wait(3)
        controller.close()


def test_kill_9_with_walk_back_the_stop_comes_first_then_the_walk_back(tmp_path):
    """The laptop dies: the watchdog cannot tell that from a dead spot. Stop first, wait, then walk back."""
    controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    controller.bind(("127.0.0.1", 0))
    controller.settimeout(0.05)
    relay_port, page_port = free_port(), free_port(socket.SOCK_STREAM)
    dog = subprocess.Popen([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"),
                            "--listen", f"127.0.0.1:{relay_port}", "--controller", f"127.0.0.1:{controller.getsockname()[1]}",
                            "--timeout-ms", "500", "--walk-back", "--pause-ms", "300"])  # fmt: skip
    bot, password, inbox = start_gateway(tmp_path, relay_port, page_port)
    stop = wd.stop_frames()
    try:
        ws = connect_verified_driver(page_port, password, inbox)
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
        back = wd.VELOCITY.pack(wd.VX, 8, 1, -0.5 * FullStick().vx)  # half stick, as it was sent, the other way
        first_stop = next(i for i in range(len(frames)) if frames[i:i + len(stop)] == stop)
        first_back = frames.index(back)
        assert got[first_stop + len(stop) - 1][0] - killed < 0.8  # the stop first, as without --walk-back
        assert first_back > first_stop
        assert got[first_back][0] - got[first_stop + len(stop) - 1][0] >= 0.25  # nothing during the pause
        assert frames[-len(stop):] == stop  # and it ends standing
    finally:
        bot.kill()
        dog.send_signal(signal.SIGTERM)
        dog.wait(3)
        controller.close()


if __name__ == "__main__":
    _serve_test_gateway()
