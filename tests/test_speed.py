"""The Speed slider: sticks scaled by its part arrive at the robot as m/s and rad/s."""

import importlib.util
import inspect
import json
import re
import socket
import struct
import sys
from pathlib import Path

import pytest
from medic_gateway import create_enrolled_app, medic_client

from medbot import __main__ as cli
from medbot.lite3 import FullStick, Lite3Link

ROOT = Path(__file__).resolve().parents[1]
# The WebSocket test client does not take the host from base_url.
HOST = {"host": "127.0.0.1:8000"}
VX, VY, YAW = 320, 325, 321


@pytest.fixture
def robot():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(1.0)
    yield sock
    sock.close()


def next_velocity(sock: socket.socket) -> dict[int, float]:
    """The next three datagrams: one velocity, as code -> value."""
    out = {}
    for _ in range(3):
        code, size, kind, value = struct.unpack("<iiid", sock.recv(64))
        assert (size, kind) == (8, 1)
        out[code] = value
    return out


def slider(page: str) -> dict[str, int]:
    tag = re.search(r'<input id="speed"[^>]*>', page).group(0)
    return {k: int(v) for k, v in re.findall(r'(min|max|step|value)="(\d+)"', tag)}


def test_slider_part_arrives_as_speed_on_all_axes(robot):
    link = Lite3Link("127.0.0.1", robot.getsockname()[1], auto_mode=False)  # the default full stick
    app = create_enrolled_app(link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with medic_client(app, base_url="http://127.0.0.1:8000", control=True) as client:
        s = slider(client.get("/console").text)
        assert s == {"min": 10, "max": 100, "step": 10, "value": 30}
        with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as ws:
            assert ws.receive_json()["full_stick"] == {"vx": 0.6, "vy": 0.3, "yaw": 1.0}
            for percent in range(s["min"], s["max"] + 1, s["step"]):
                part = percent / 100
                # As app.js sends them: direction x part. Here forward, right and turn left at once.
                ws.send_text(json.dumps({"t": "cmd", "vx": part, "vy": -part, "yaw": part}))
                # Yaw goes out with its sign flipped.
                assert next_velocity(robot) == pytest.approx({VX: 0.6 * part, VY: -0.3 * part, YAW: -1.0 * part})


@pytest.mark.parametrize(
    ("sticks", "arrives"),
    [
        ((0.3, 0, 0), {VX: 0.18, VY: 0.0, YAW: 0.0}),  # where the slider starts
        ((0.5, 0, 0), {VX: 0.3, VY: 0.0, YAW: 0.0}),  # the top speed before the range was widened
        ((-1, 0, 0), {VX: -0.6, VY: 0.0, YAW: 0.0}),
        ((0, 0.5, 0), {VX: 0.0, VY: 0.15, YAW: 0.0}),
        ((0, 0, -0.5), {VX: 0.0, VY: 0.0, YAW: 0.5}),
    ],
)
def test_one_axis_at_a_slider_position(robot, sticks, arrives):
    link = Lite3Link("127.0.0.1", robot.getsockname()[1], auto_mode=False)
    app = create_enrolled_app(link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with medic_client(app, base_url="http://127.0.0.1:8000", control=True) as client:
        with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as ws:
            ws.receive_json()
            ws.send_text(json.dumps(dict(zip(("vx", "vy", "yaw"), sticks), t="cmd")))
            assert next_velocity(robot) == pytest.approx(arrives)


def test_full_stick_is_the_watchdogs_clamp():
    spec = importlib.util.spec_from_file_location("medbot_watchdog", ROOT / "onboard" / "medbot_watchdog.py")
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)
    limits = inspect.signature(wd.Watchdog.__init__).parameters["limits"].default
    s = FullStick()
    assert (s.vx, s.vy, s.yaw) == limits == (0.6, 0.3, 1.0)


def test_command_line_defaults_are_full_stick(monkeypatch, tmp_path):
    served = []
    # Its own data folder: with none, medbot opens the operator's real mission log.
    monkeypatch.setattr(sys, "argv", ["medbot", "--host", "127.0.0.1", "--no-video", "--data-dir", str(tmp_path)])
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.append(app))
    cli.main()
    assert served[0].state.driver.link.full_stick == FullStick()
