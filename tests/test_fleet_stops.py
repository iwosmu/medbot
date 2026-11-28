"""The medic fleet (--fleet, PR #38) never holds back a stop, and without --fleet there is no sign-in.

With --fleet every route needs a signed-in medic, and what moves the robot needs its verification.
A stop needs neither: /api/stop, /api/walk/stop, /api/search/stop and /api/lead/stop send the stop with no session
and after the verification expired; the drive socket stops the robot when the verification ends
(also on a stop message that comes after it), when it closes, and on the dead-man. The robot here is
a UDP socket on this laptop (test_drive.FakeCerber), so each test counts the datagrams that arrive.
"""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from medbot.app import create_app
from medbot.fleet_auth import GRANT_SECONDS, FleetAuth
from medbot.fleet_events import FleetRecorder
from medic_gateway import MedicAccount, credentials
from test_drive import HOST, FakeCerber, link_to

BASE = "http://127.0.0.1:8000"
SOCKET = "ws://127.0.0.1:8000"
STOP = [(320, 0.0), (325, 0.0), (321, -0.0)]  # vx, vy, yaw all zero: test_drive.py's reading of a stop
STOP_ROUTES = ["/api/stop", "/api/walk/stop", "/api/search/stop", "/api/lead/stop"]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def fleet(cerber, tmp_path, *, deadman_s=30.0):
    """medbot with --fleet: an enrolled medic whose SMS codes land in this test, and a clock the test moves."""
    clock = Clock()
    account = MedicAccount(*credentials())
    account.auth = FleetAuth("medic", credentials()[1], "12025550145", account, clock=clock)
    app = create_app(link_to(cerber), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False, deadman_s=deadman_s,
                     auth=account.auth, recorder=FleetRecorder(tmp_path / "events.sqlite"))  # fmt: skip
    return app, account, clock


def a_stop_arrived(cerber) -> bool:
    got = cerber.drain()
    return any(got[i:i + 3] == STOP for i in range(len(got)))


@pytest.mark.parametrize("route", STOP_ROUTES)
def test_a_stop_route_sends_the_stop_with_no_session(cerber, tmp_path, route):
    app, _, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        assert client.get("/api/status").status_code == 401  # the rest of the fleet needs the sign-in
        cerber.drain()
        r = client.post(route)
        assert r.status_code == 200, r.text
        assert a_stop_arrived(cerber)


@pytest.mark.parametrize("route", STOP_ROUTES)
def test_a_stop_route_sends_the_stop_after_the_verification_expired(cerber, tmp_path, route):
    app, medic, clock = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        assert client.get("/api/status").status_code == 200
        clock.now += GRANT_SECONDS + 1  # the robot's verification is over; the session is not
        assert client.get("/api/status").status_code == 403
        cerber.drain()
        assert client.post(route).status_code == 200
        assert a_stop_arrived(cerber)


@pytest.mark.parametrize("route", STOP_ROUTES)
def test_a_stop_from_another_page_is_still_refused_as_without_fleet(cerber, tmp_path, route):
    app, _, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        cerber.drain()
        assert client.post(route, headers={"Origin": "https://evil.example"}).status_code == 403
        assert cerber.drain() == []


def test_the_lead_moves_the_robot_so_its_plan_and_buttons_need_the_robots_verification(cerber, tmp_path):
    app, medic, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        assert client.post("/api/lead/plan").status_code == 403  # signed in, but the robot is not verified
        assert client.post("/api/lead/do", json={"do": "on"}).status_code == 403
        medic.connect(client, "cerber")
        r = client.post("/api/lead/plan")
        assert r.status_code == 409 and "--allow-lead" in r.json()["detail"]  # verified: now the lead's own answer


@contextmanager
def drive_moving(client, cerber):
    """The drive page's socket, with the robot walking on its command."""
    with client.websocket_connect(SOCKET + "/ws/drive", headers=HOST) as ws:
        assert ws.receive_json()["t"] == "hello"
        ws.send_text(json.dumps({"t": "cmd", "vx": 1, "vy": 0, "yaw": 0}))
        deadline = time.monotonic() + 2
        while (320, 0.3) not in cerber.drain():  # it walks: full stick vx is 0.3 here
            assert time.monotonic() < deadline, "the command did not arrive"
        yield ws


@pytest.mark.parametrize("then", ["nothing", "a stop message", "a command"])
def test_the_drive_socket_stops_the_robot_when_the_verification_ends(cerber, tmp_path, then):
    app, medic, clock = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        with drive_moving(client, cerber) as ws:
            assert app.state.driver.moving
            clock.now += GRANT_SECONDS + 1
            if then == "a stop message":
                ws.send_text(json.dumps({"t": "stop"}))
            elif then == "a command":
                ws.send_text(json.dumps({"t": "cmd", "vx": 1, "vy": 0, "yaw": 0}))  # must not walk on
            with pytest.raises(WebSocketDisconnect) as closed:
                for _ in range(20):
                    ws.receive_json()
            assert closed.value.code == 4403
        assert not app.state.driver.moving
        got = cerber.drain()
        assert got[-3:] == STOP and (320, 0.3) not in got  # it ends standing, with no step after the expiry


def test_closing_the_drive_socket_stops_the_robot(cerber, tmp_path):
    app, medic, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        with drive_moving(client, cerber) as ws:
            ws.close()
        deadline = time.monotonic() + 2
        while app.state.driver.moving:
            assert time.monotonic() < deadline, "no stop after the socket closed"
            time.sleep(0.02)
        assert a_stop_arrived(cerber)


def test_the_dead_man_stops_the_robot_with_fleet_on(cerber, tmp_path):
    app, medic, _ = fleet(cerber, tmp_path, deadman_s=0.2)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        with drive_moving(client, cerber):
            time.sleep(0.6)  # no command: the dead-man fires
            assert not app.state.driver.moving
            assert a_stop_arrived(cerber)


# --- without --fleet: as before ------------------------------------------------------------


def test_without_fleet_there_is_no_sign_in(cerber):
    app = create_app(link_to(cerber), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    assert app.state.fleet is None
    with TestClient(app, base_url=BASE) as client:
        page = client.get("/")
        assert page.status_code == 200 and "/static/app.js" in page.text  # the drive page, at /
        for fleet_only in ("/api/auth/status", "/api/fleet", "/console", "/login"):
            assert client.get(fleet_only).status_code == 404, fleet_only
        assert client.get("/api/status").status_code == 200
        with client.websocket_connect(SOCKET + "/ws/drive", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "hello"  # no cookie, no code


def test_the_cli_refuses_fleet_without_the_enrolled_medic(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MEDBOT_MEDIC_", "VONAGE_"))}
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    r = subprocess.run([sys.executable, "-m", "medbot", "--fleet", "--host", "127.0.0.1", "--no-video", "--port", str(port),
                        "--data-dir", str(tmp_path)], env=env, capture_output=True, text=True, timeout=30)  # fmt: skip
    assert r.returncode == 2 and "--fleet needs the enrolled medic" in r.stderr
