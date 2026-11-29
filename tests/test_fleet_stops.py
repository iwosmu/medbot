"""The medic fleet (--fleet, PR #38) never holds back a stop, and without --fleet there is no sign-in.

The stop routes include the fleet's own stop of the real robot and a path with a trailing slash. A
"stop" on the walk socket needs no verification. A real search checks it before each leg, and a real lead before
each leg and each turn.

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
STOP_ROUTES = ["/api/stop", "/api/walk/stop", "/api/search/stop", "/api/lead/stop", "/api/fleet/cerber/stop"]  # the last: the fleet's own, of the real robot
DRIVE_SOCKETS = ["/ws/drive", "/ws/fleet/cerber/drive"]  # the console's, and the fleet's name for the same drive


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


def test_verified_station_planner_keeps_the_patient_interview(cerber, tmp_path):
    app, medic, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        page = client.get("/panel")
        assert page.is_success and "/static/panel/main.js" in page.text
        assert "staged-checkin-panel.js" not in page.text
        transcript = client.get("/voice/operator/transcript")
        assert transcript.is_success and transcript.json()["turns"] == []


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


@pytest.mark.parametrize("route", STOP_ROUTES)
def test_a_stop_route_with_a_trailing_slash_still_stops(cerber, tmp_path, route):
    app, _, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        cerber.drain()
        r = client.post(route + "/", follow_redirects=True)  # the router sends it on to the route
        assert r.status_code == 200, r.text
        assert a_stop_arrived(cerber)


def test_a_trailing_slash_stops_without_fleet_too(cerber):
    app = create_app(link_to(cerber), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url=BASE) as client:
        cerber.drain()
        assert client.post("/api/stop/", follow_redirects=True).status_code == 200
        assert a_stop_arrived(cerber)


def test_the_fleet_stop_of_a_simulated_robot_still_needs_its_verification(cerber, tmp_path):
    app, medic, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        assert client.post("/api/fleet/cerber-02/stop").status_code == 401
        medic.login(client)
        assert client.post("/api/fleet/cerber-02/stop").status_code == 403
        assert cerber.drain() == []  # and the real robot hears nothing of it


def test_the_walk_state_needs_the_sign_in_only(cerber, tmp_path):
    """The panel reads /api/walk once when it opens: before the verification it must still learn of real walks."""
    app, medic, _ = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        assert client.get("/api/walk").status_code == 401
        medic.login(client)  # signed in, Cerber 01 not verified
        r = client.get("/api/walk")
        assert r.status_code == 200 and "walk" in r.json()
        assert client.delete("/api/walk/plan").status_code == 403  # what changes the walk still needs it


def test_a_stop_on_the_walk_socket_needs_no_verification(cerber, tmp_path):
    app, medic, clock = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        with client.websocket_connect(SOCKET + "/ws/walk", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "walk"  # the teller has just looked: the next look is 0.2 s away
            cerber.drain()
            clock.now += GRANT_SECONDS + 1  # the verification ended: this page may not walk, but it may stop
            ws.send_text(json.dumps({"t": "stop"}))
            with pytest.raises(WebSocketDisconnect) as closed:
                for _ in range(20):
                    ws.receive_json()
            assert closed.value.code == 4403
        assert a_stop_arrived(cerber)


@contextmanager
def drive_moving(client, cerber, path="/ws/drive"):
    """The drive page's socket, with the robot walking on its command."""
    with client.websocket_connect(SOCKET + path, headers=HOST) as ws:
        assert ws.receive_json()["t"] == "hello"
        ws.send_text(json.dumps({"t": "cmd", "vx": 1, "vy": 0, "yaw": 0}))
        deadline = time.monotonic() + 2
        while (320, 0.3) not in cerber.drain():  # it walks: full stick vx is 0.3 here
            assert time.monotonic() < deadline, "the command did not arrive"
        yield ws


@pytest.mark.parametrize("path", DRIVE_SOCKETS)
@pytest.mark.parametrize("then", ["nothing", "a stop message", "a command"])
def test_the_drive_socket_stops_the_robot_when_the_verification_ends(cerber, tmp_path, then, path):
    app, medic, clock = fleet(cerber, tmp_path)
    with TestClient(app, base_url=BASE) as client:
        medic.login(client)
        medic.connect(client, "cerber")
        with drive_moving(client, cerber, path) as ws:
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
            assert not app.state.driver.moving  # the stop went out before the close, not after it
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


# --- a real search, and the order of the autopilot's events ----------------------------------


def test_a_real_search_checks_the_verification_before_each_leg():
    import asyncio

    from test_search_real import Walk, a_search, finish

    given = []

    class CheckedWalk(Walk):
        """Takes the verification as RealWalk does, which checks it on each tick of the leg."""

        def start(self, plan_id, owner, *, verified=None):
            given.append(verified)
            super().start(plan_id, owner)

    async def go(ok):
        s, walk, *_ = a_search(walk=CheckedWalk())
        plan = await s.make_plan()
        s.start(plan["id"], "page", verified=ok)
        await finish(s)
        return s, walk

    s, walk = asyncio.run(go(lambda: False))
    assert s.state == "stopped" and s.halted == "Robot verification expired" and walk.legs == []

    looks = []

    def ends_after_the_first_leg():
        looks.append(1)
        return len(looks) <= 2  # the check before the leg's plan, and the one before its start

    s, walk = asyncio.run(go(ends_after_the_first_leg))
    assert s.halted == "Robot verification expired" and len(walk.legs) == 1
    assert given == [ends_after_the_first_leg]  # the leg's walk got it too


def test_a_real_lead_checks_the_verification_before_each_leg_and_turn():
    import asyncio

    from test_lead_real import Walk, a_lead, until

    given = []

    class CheckedWalk(Walk):
        """Takes the verification as RealWalk does, which checks it on each tick of the leg or the turn."""

        def start(self, plan_id, owner, limits=None, *, verified=None):
            given.append(("leg", verified))
            super().start(plan_id, owner, limits)

        def turn(self, heading, owner, limits=None, *, verified=None):
            given.append(("turn", verified))
            super().turn(heading, owner, limits)

    async def go(ok, after=None):
        lead, walk, _ = a_lead(sees=lambda: False, walk=CheckedWalk())  # nobody seen: it stands and looks after the first leg
        plan = await lead.make_plan()
        lead.start(plan["id"], "page", verified=ok)
        if after:
            await until(lead, after)
            state["ok"] = False  # the verification ends while the robot looks back
        await asyncio.wait_for(lead.task, 10)
        return lead, walk

    state = {"ok": True}
    lead, walk = asyncio.run(go(lambda: False))
    assert lead.machine.reason == "Robot verification expired" and walk.legs == [] and walk.turns == []

    given.clear()
    check = lambda: state["ok"]  # noqa: E731
    lead, walk = asyncio.run(go(check, after="looking"))
    assert lead.machine.reason == "Robot verification expired" and len(walk.legs) == 1 and len(walk.turns) == 1  # no new leg after it
    assert given == [("leg", check), ("turn", check)]  # each leg and turn got it too


def test_with_fleet_a_lead_is_stopped_with_no_session_and_after_the_verification_expired(cerber, tmp_path):
    app, medic, clock = fleet(cerber, tmp_path)
    told = []
    app.state.lead.stop = lambda why: told.append(why) or True  # a lead that waits between two legs
    with TestClient(app, base_url=BASE) as client:
        assert client.post("/api/walk/stop").status_code == 200  # no session at all
        assert client.post("/api/lead/stop").status_code == 200
        medic.login(client)
        medic.connect(client, "cerber")
        with client.websocket_connect(SOCKET + "/ws/walk", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "walk"
            clock.now += GRANT_SECONDS + 1  # the verification ended: the stop still reaches the lead
            ws.send_text(json.dumps({"t": "stop"}))
            with pytest.raises(WebSocketDisconnect):
                for _ in range(20):
                    ws.receive_json()
    assert told[:3] == ["the stop route", "the lead's stop route", "Stop in the panel"]  # then medbot's own shutdown


def test_a_cancelled_autopilot_is_told_after_the_stop_went_out():
    from medbot.drive import Driver

    order = []

    class Link:
        relay = False
        last_error = None

        def send(self, vx, vy, yaw):
            return True

        def stop(self):
            order.append("stop sent")
            return True

        def close(self):
            pass

    driver = Driver(Link())
    driver.on_auto_event = lambda kind, **_: order.append(kind)
    token = driver.engage(lambda why: None)
    assert driver.auto_command(token, 1, 0, 0)
    driver.stop()
    assert order == ["navigation_engaged", "navigation_commanded", "stop sent", "navigation_cancelled"]
