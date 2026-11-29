"""The panel beside the robot's side of medbot: it sends the robot nothing, and it leaves the drive page alone.

The panel is a simulation and a viewer (docs/panel/CONTRACTS.md). Four
things must hold whatever is built on it later:

  1. the page never opens /ws/drive, but for one file: everything the page loads is read here.
     Its way to move the real robot is /ws/walk, a walk to a clicked point,
     and medbot takes it only when started with --allow-walk (docs/autonomy.md;
     tests/test_nav_walk.py holds that walk's rules).
     The one file is panel/record-drive.js: the drive bar of the Focus view
     (/panel?view=interview), and the same keys on the plain panel (W A S D, Q E), with nothing
     shown: the operator asked to drive from the page that shows the map, the camera and the
     interview. It takes the drive socket while the Focus view is up, or at a drive key or the
     bar's button, never by loading the page: a panel nobody drives from still leaves the
     drive page alone (3.). The server's rules for the socket are the drive page's: one owner,
     the dead-man, the watchdog;
  2. a whole session of twin commands sends the robot no datagram;
  3. the drive page (/) still drives with the panel open in another tab;
  4. every route that changes anything refuses a wrong Origin, and a wrong Host;
  5. Stop and Space send the real robot a stop each time (POST /api/walk/stop), whatever the page
     knows of a real walk: with --fleet that can be nothing while another tab walks the robot.

The robot here is a UDP socket on this laptop, as scripts/fake-robot.py is.
"""

import importlib.util
import json
import posixpath
import re
import socket
import time
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

from test_twin_proof import house, write_map

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}  # the test client's sockets do not take it from BASE
EVIL = ({"Origin": "https://evil.example"}, {"Host": "evil.example"})  # another page in this browser; DNS rebinding
CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
# What the panel's page may ask the server for. Nothing of the drive page's is here.
# /api/pose: the real robot's odometry and its place on the map (--robot-odom). It tells medbot where the robot stands, nothing goes to the robot.
# /api/walk, /ws/walk: a real walk to a clicked point; medbot refuses it without --allow-walk (tests/test_nav_walk.py).
# /api/links: what is connected now, read only (src/medbot/links.py, tests/test_links.py).
# /api/places: the map's exits, ways in and AEDs (medbot/places.py), information only: it imports no drive code (tests/test_places.py).
# /api/lead: a real lead, as /api/walk, behind --allow-lead.
PANEL_ADDRESSES = ("/api/map", "/api/twin/", "/api/incident-types", "/api/incidents", "/api/events", "/api/wifi", "/ws/twin", "/api/pose", "/api/walk", "/ws/walk", "/api/lead", "/api/links", "/api/places", "/api/areas", "/api/ahead", "/api/floors")
DRIVE_ADDRESSES = ("/ws/drive", "/api/stop", "/api/stand-sit", "/api/status", "/whep")
# The call card (issue #6, static/panel/voice/) is the one part of the page that opens WebRTC connections: the
# voice link's sound to and from the phone on the robot, and the robot's camera picture. That is a change to
# what the panel was: it showed no camera and carried no sound. What holds for the card's files:
#   - they may open RTCPeerConnections, and no other file of the page may;
#   - they name the voice routes only (/voice/...). /voice/operator/watch gives the same picture as the drive
#     page's /whep (the same MediaMTX path), as a viewer; the drive page's own addresses stay banned here too;
#   - the routes behind them reach MediaMTX only: src/medbot/voice/ imports no drive code (tests/test_voice.py).
# The drive bar of the Focus view (see 1. above): the one file of the page that names the drive page's addresses,
# and these only. /api/record is its own: the camera recorder (src/medbot/recorder.py), which sends the robot nothing.
DRIVE_BAR = "/static/panel/record-drive.js"
DRIVE_BAR_ADDRESSES = ("/api/stop", "/api/stand-sit", "/api/record")
VOICE_FILES = "/static/panel/voice/"
VOICE_ADDRESSES = ("/voice/",)


def fake_robot_decode():
    """scripts/fake-robot.py's own reading of a datagram, to say in words what arrived."""
    spec = importlib.util.spec_from_file_location("fake_robot", ROOT / "scripts" / "fake-robot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.decode


class FakeRobot:
    """Listens as scripts/fake-robot.py does, on a port of its own, and keeps what comes."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.decode = fake_robot_decode()

    def heard(self) -> list[str]:
        """Every datagram that came since the last look, decoded. It waits 0.1 s for the last one."""
        out = []
        while True:
            try:
                out.append(self.decode(self.sock.recv(64)))
            except TimeoutError:
                return out


@pytest.fixture
def robot():
    r = FakeRobot()
    yield r
    r.sock.close()


@pytest.fixture
def made(robot, tmp_path):
    """medbot with the house map, its robot the fake one, in auto mode as on Cerber: every command would be heard."""
    link = Lite3Link("127.0.0.1", robot.port, FullStick(0.6, 0.3, 1.0), auto_mode=True, insecure=True)
    # A long dead-man: these tests count datagrams, and a stop by itself would be one more.
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, deadman_s=60, spawn_video=False, map_file=write_map(tmp_path, house()), data_dir=tmp_path / "missions")


def until(ws, kind: str, limit: int = 400) -> dict:
    for _ in range(limit):
        message = ws.receive_json()
        if message["t"] == kind:
            return message
    raise AssertionError(f"no '{kind}' in {limit} messages")


# --- 1. the page ------------------------------------------------------------------------


def code_of(text: str) -> str:
    """JavaScript without its comments, well enough for the files of the panel: the vendor's are left whole."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))


def everything_the_page_loads(client: TestClient) -> dict[str, str]:
    """/panel and every script it reaches through its imports: address -> text. Each must be on this server."""
    page = client.get("/panel").text
    imports = json.loads(re.search(r'<script type="importmap">(.*?)</script>', page, re.S).group(1))["imports"]
    seen: dict[str, str] = {"/panel": page}
    todo = re.findall(r'<script[^>]*\bsrc="([^"]+)"', page)
    assert todo == ["/static/panel/main.js"]
    while todo:
        address = todo.pop()
        if address in seen:
            continue
        r = client.get(address)
        assert r.status_code == 200, f"{address} is not on this server"
        seen[address] = r.text
        code = re.sub(r"/\*.*?\*/", "", r.text, flags=re.S)  # the examples in the vendor's comments import too
        names = re.findall(r"""^\s*(?:import|export)\b[^;'"]*?\bfrom\s*['"]([^'"]+)['"]""", code, re.M)
        names += re.findall(r"""^\s*import\s*['"]([^'"]+)['"]""", code, re.M) + re.findall(r"""\bimport\(\s*['"]([^'"]+)['"]""", code)
        for name in names:
            if name in imports:
                todo.append(imports[name])
            elif any(name.startswith(prefix) for prefix in imports if prefix.endswith("/")):
                prefix = next(p for p in imports if p.endswith("/") and name.startswith(p))
                todo.append(imports[prefix] + name[len(prefix) :])
            else:
                assert name.startswith("."), f"{address} imports {name}: not a file of this server"
                todo.append(posixpath.normpath(posixpath.join(posixpath.dirname(address), name)))
    return seen


def test_the_page_never_opens_the_drive_socket(made):
    with TestClient(made, base_url=BASE) as client:
        loaded = everything_the_page_loads(client)
    # The whole page was read: the menu, the scene, the robot and three.js are all reached from main.js.
    for part in ("main.js", "api.js", "state.js", "menu/index.js", "scene/index.js", "robot/index.js", "voice/index.js", "voice/link.js", "voice/camera.js", "vendor/three/three.module.js"):
        assert any(address.endswith(part) for address in loaded), part
    sockets = []
    for address, text in loaded.items():
        code = code_of(text) if "/vendor/" not in address else text
        bar = address == DRIVE_BAR
        for never in DRIVE_ADDRESSES:
            assert bar or never not in code, f"{address} names {never}"
        assert "/vendor/" in address or not re.search(r"https?://", code), f"{address} names the network"
        # Every address of this server the page names is one of the panel's own (the drive bar: its own few).
        for named in re.findall(r"""["'`](/(?:api|ws|whep)\b[^"'`?]*)""", code):
            assert named.startswith(DRIVE_BAR_ADDRESSES if bar else PANEL_ADDRESSES), f"{address} asks for {named}"
        if bar:  # it names no other socket and no walk, and takes the drive socket in three places only
            assert code.count("new WebSocket") == 1 and "/ws/drive" in code and "/ws/walk" not in code and "/whep" not in code
            # 1, 2: while the Focus view is up. 3: in pressMove, at a drive key or the bar's button. Not at load.
            assert re.search(r"if \(inFocus\(\)[^\n]*\) ensureWs\(\)", code) and len(re.findall(r"(?<!function )ensureWs\(\);", code)) == 3
            assert re.search(r"function pressMove\(move\) \{\s+ensureWs\(\);", code)
            # On the plain panel only the letters drive: the arrows are the page's own there. Space lets the keys go.
            assert "if (!inFocus() && !PLAIN_KEYS.has(e.code)) return;" in code and "if (inFocus() || ws) stopDrive();" in code
            assert re.search(r'PLAIN_KEYS = new Set\(\["KeyW", "KeyS", "KeyA", "KeyD", "KeyQ", "KeyE"\]\)', code)
            # No key both records and moves the robot: R records, and R is no drive key.
            assert 'e.code === "KeyR"' in code and "KeyR:" not in code and 'e.code === "KeyS"' not in code
        # Other ways out of a page: none is used.
        for way in ("EventSource", "sendBeacon", "RTCPeerConnection", "XMLHttpRequest"):
            if way == "RTCPeerConnection" and address.startswith(VOICE_FILES):
                continue  # sound and picture: the card's files only, see VOICE_FILES
            assert way + "(" not in code, f"{address} uses {way}"
        # The voice routes are the card's, and the card's files name nothing else of this server.
        voice_named = re.findall(r"""["'`](/voice\b[^"'`?]*)""", code)
        if address.startswith(VOICE_FILES):
            for named in re.findall(r"""["'`](/[a-z][^"'`?]*)""", code):
                assert named.startswith(VOICE_ADDRESSES), f"{address} asks for {named}"
        else:
            assert not voice_named, f"{address} names {voice_named}: the voice routes are the card's"
        sockets += [(address, line.strip()) for line in code.splitlines() if "new WebSocket" in line]
    # Three sockets in the whole page. Two in api.js: the twin's, and the real walk's (refused without --allow-walk).
    # One in the drive bar: the drive socket, in the Focus view or at a drive key.
    assert sorted(a for a, _ in sockets) == ["/static/panel/api.js"] * 2 + [DRIVE_BAR], sockets
    assert sorted(re.search(r'"(/ws/\w+)"', line).group(1) for a, line in sockets if a != DRIVE_BAR) == ["/ws/twin", "/ws/walk"], sockets


# --- 2. a session of twin commands --------------------------------------------------------


def test_a_session_of_twin_commands_sends_the_robot_nothing(made, robot):
    link, driver = made.state.driver.link, made.state.driver
    with TestClient(made, base_url=BASE) as client:
        # What the page does when it opens.
        for read in ("/panel", "/api/map", "/api/map/cells", "/api/map/cloud", "/api/incident-types", "/api/incidents", "/api/events", "/api/wifi", "/api/twin/state", "/api/twin/walkable"):
            assert client.get(read).status_code == 200, read
        with client.websocket_connect("/ws/twin", headers=HOST) as tab:
            assert until(tab, "hello")["v"] == 1
            # A walk, faster, replaced, refused, stopped; a teleport; a walk to its end.
            tab.send_json({"t": "scale", "value": 8})
            tab.send_json({"t": "goto", "id": 1, "x": 4.0, "y": 3.0})
            assert until(tab, "path")["id"] == 1
            tab.send_json({"t": "ping"})
            tab.send_json({"t": "goto", "id": 2, "x": 1.2, "y": 2.5})
            assert until(tab, "path")["id"] == 2
            tab.send_json({"t": "goto", "id": 3, "x": -1.4, "y": -0.4})  # in the cabinet
            assert until(tab, "rejected")["reason"] == "occupied"
            tab.send_json({"t": "stop"})
            assert until(tab, "stopped")["reason"] == "operator"
            tab.send_json({"t": "teleport", "x": 1.0, "y": 1.0, "yaw": 0})
            tab.send_json({"t": "goto", "id": 4, "x": 1.0, "y": 2.0})
            assert until(tab, "path")["id"] == 4
            assert until(tab, "stopped", limit=2000)["reason"] == "arrived"
            # Search this room: the simulated search walks, looks round, and is stopped. The robot hears none of it.
            tab.send_json({"t": "search"})
            assert until(tab, "path")["goal"] is not None
            tab.send_json({"t": "stop"})
            assert until(tab, "stopped")["reason"] == "operator"
            tab.send_json({"t": "not one of ours"})
            assert until(tab, "rejected")["reason"] == "invalid"
        # The same over REST, and the incidents.
        assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["t"] == "path"
        assert client.post("/api/twin/stop").json()["t"] == "stopped"
        assert client.post("/api/twin/teleport", json={"x": 3.0, "y": 3.0, "yaw": 1.0}).status_code == 200
        fire = client.post("/api/incidents", json={"type": "fire", "x": 1.0, "y": 1.0}).json()
        assert client.post("/api/incidents", json={"type": "access_point", "x": 4.0, "y": 3.0}).status_code == 201
        assert client.patch(f"/api/incidents/{fire['id']}", json={"status": "resolved", "outcome": "put out", "x": 1.5}).status_code == 200
        assert client.delete(f"/api/incidents/{fire['id']}").status_code == 204
        assert client.get("/api/events/export").status_code == 200
        kinds = {e["kind"] for e in client.get("/api/events?limit=1000").json()["events"]}
        assert {"twin.goto", "twin.arrived", "twin.stopped", "twin.rejected", "twin.teleport", "incident.created", "incident.updated", "incident.deleted", "search.started", "search.stopped"} <= kinds

        # Not one datagram, no socket to the robot was ever made, and nobody took the drive.
        assert robot.heard() == []
        assert link._sock is None and link.last_error is None and driver.link_ok is None
        assert driver.owner is None and not driver.moving and driver.applied is None

        # The fake robot does hear this medbot: the drive page's own stop arrives.
        assert client.post("/api/stop").json()["sent"] is True
        assert robot.heard() == ["vx=+0.000", "vy=+0.000", "yaw(-)=-0.000"] * 3 + ["MANUAL-MODE"]
    # Stopping medbot sends nothing more: the robot was not moving.
    assert robot.heard() == []


# --- 3. the drive page beside the panel -------------------------------------------------------


def test_the_drive_page_works_with_the_panel_open(made, robot):
    driver, hub = made.state.driver, made.state.twin_hub
    walk = ["heartbeat#1", "auto-mode", "vx=+0.300", "vy=+0.000", "yaw(-)=-0.000"]
    stop = ["vx=+0.000", "vy=+0.000", "yaw(-)=-0.000"] * 3 + ["MANUAL-MODE"]
    with TestClient(made, base_url=BASE) as client:
        # The panel in two tabs, its twin walking.
        with client.websocket_connect("/ws/twin", headers=HOST) as panel, client.websocket_connect("/ws/twin", headers=HOST) as second:
            until(panel, "hello"), until(second, "hello")
            panel.send_json({"t": "goto", "id": 1, "x": 4.0, "y": 3.0})
            assert until(panel, "path")["id"] == 1 and until(second, "path")["id"] == 1  # every tab hears the walk
            assert driver.owner is None  # the panel's sockets are not the driver's

            # The drive page opens: it is there, it gets the drive, its keys reach the robot.
            page = client.get("/")
            assert page.status_code == 200 and "/static/app.js" in page.text and 'href="/panel"' in page.text
            with client.websocket_connect("/ws/drive", headers=HOST) as drive:
                assert drive.receive_json()["t"] == "hello"  # not closed with 4409: no other tab drives
                assert driver.owner is not None
                drive.send_json({"t": "cmd", "vx": 0.5, "vy": 0, "yaw": 0})
                deadline = time.monotonic() + 2
                while not driver.moving and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert driver.moving and robot.heard() == walk

                # The twin's stop message is the twin's: the twin stops, the robot hears nothing and walks on.
                # (The panel's Stop button sends POST /api/walk/stop as well: test 5 below.)
                panel.send_json({"t": "stop"})
                assert until(panel, "stopped")["reason"] == "operator"
                assert hub.twin.mode == "idle" and driver.moving and robot.heard() == []
                # And the twin's walk is not the robot's: a new goal sends the robot nothing.
                second.send_json({"t": "goto", "id": 2, "x": 1.2, "y": 2.5})
                assert until(second, "path")["id"] == 2 and until(panel, "path")["id"] == 2
                assert robot.heard() == []

                # The drive page's stop is the robot's: it goes out, and the twin walks on.
                drive.send_json({"t": "stop"})
                deadline = time.monotonic() + 2
                while driver.moving and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert not driver.moving and robot.heard() == stop
                assert hub.twin.mode in ("walking", "turning")
                # Space and STOP on the drive page: the route, with the panel still open.
                assert client.post("/api/stop").json()["sent"] is True
                assert robot.heard() == stop
            # The drive tab closed and the panel's are open: the drive is free again, for the next drive tab.
            deadline = time.monotonic() + 2
            while driver.owner is not None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert driver.owner is None
            with client.websocket_connect("/ws/drive", headers=HOST) as again:
                assert again.receive_json()["t"] == "hello"
        assert robot.heard() == []


# --- 4. the guard ---------------------------------------------------------------------------------


def test_every_changing_route_refuses_a_wrong_origin(made, robot):
    """Every route of the app that is not a GET, found in the app itself: a route added later is tried too."""
    routes = [(method, r.path) for r in made.routes if isinstance(r, APIRoute) for method in sorted(r.methods & CHANGING)]
    sockets = [r.path for r in made.routes if isinstance(r, APIWebSocketRoute)]
    panel = {("POST", "/api/twin/goto"), ("POST", "/api/twin/stop"), ("POST", "/api/twin/teleport"), ("POST", "/api/twin/search"),
             ("POST", "/api/incidents"), ("PATCH", "/api/incidents/{id}"), ("DELETE", "/api/incidents/{id}")}  # fmt: skip
    assert panel <= set(routes) and {"/ws/twin", "/ws/drive", "/ws/walk"} == set(sockets), (routes, sockets)
    # A body each of them would take from its own page.
    bodies = {"/api/twin/goto": {"x": 4.0, "y": 3.0}, "/api/twin/teleport": {"x": 3.0, "y": 3.0, "yaw": 1.0}, "/api/incidents": {"type": "fire", "x": 2.0, "y": 2.0}, "/api/incidents/{id}": {"name": "taken over", "status": "false_alarm"}}
    driver, hub = made.state.driver, made.state.twin_hub
    with TestClient(made, base_url=BASE) as client:
        fire = client.post("/api/incidents", json={"type": "fire", "x": 1.0, "y": 1.0, "name": "Fire 1"}).json()

        def facts() -> tuple:
            state = client.get("/api/twin/state").json()
            return client.get("/api/incidents").json(), client.get("/api/events").json()["last"], state["pose"], state["mode"], state["goal"], driver.owner, driver.link_ok

        before = facts()
        for method, path in routes:
            address = path.replace("{id}", fire["id"]).replace("{session}", "0" * 8)
            for wrong in EVIL:
                r = client.request(method, address, json=bodies.get(path), headers=wrong)
                assert r.status_code == 403 and r.json() == {"detail": "wrong host or origin"}, (method, path, wrong)
        for path in sockets:
            for wrong in ({**HOST, **EVIL[0]}, EVIL[1]):
                with client.websocket_connect(path, headers=wrong) as ws:
                    with pytest.raises(WebSocketDisconnect) as e:
                        ws.receive_json()
                    assert e.value.code == 4403, path
        # Nothing was changed, nothing was logged, nothing went to the robot, and no tab was counted as watching.
        assert facts() == before and robot.heard() == [] and hub.tabs == set() and hub.twin.sockets == 0

        # From its own page each of the panel's is taken.
        own = {"Origin": "http://127.0.0.1:8000"}
        assert client.post("/api/twin/goto", json=bodies["/api/twin/goto"], headers=own).json()["t"] == "path"
        assert client.post("/api/twin/stop", headers=own).json()["t"] == "stopped"
        assert client.patch(f"/api/incidents/{fire['id']}", json={"status": "confirmed"}, headers=own).json()["status"] == "confirmed"
        assert client.delete(f"/api/incidents/{fire['id']}", headers=own).status_code == 204
        assert robot.heard() == []


# --- 5. Stop and Space ------------------------------------------------------------------------------


def test_stop_and_space_send_the_robot_a_stop_each_time(made, robot):
    """Not only the twin's stop, and not only when the page knows of a real walk (state.walk, isReal()).

    With --fleet, /api/walk once needed the verification: a panel opened before it never learnt of the
    real walk another tab started, and its Space went to the twin alone. Now each Stop sends all three.
    """
    with TestClient(made, base_url=BASE) as client:
        loaded = everything_the_page_loads(client)
        cerber = code_of(next(t for a, t in loaded.items() if a.endswith("/panel/menu/cerber.js")))
        api = code_of(next(t for a, t in loaded.items() if a.endswith("/panel/api.js")))
        stop_now = re.search(r"function stopNow\(\) \{(.*?)\n  \}", cerber, re.S).group(1)
        assert stop_now.strip().startswith("api.stopAll();"), stop_now  # first, and with no condition before it
        assert "isReal" not in stop_now and "return" not in stop_now, stop_now
        assert not re.search(r"\bstop\.disabled\s*=", cerber)  # the button is never off
        stop_all = re.search(r"async stopAll\(\) \{(.*?)\n    \},", api, re.S).group(1)
        assert 'ask("POST", "/api/walk/stop")' in stop_all and "return" not in stop_all, stop_all
        assert 'tell({ t: "stop" }' in stop_all and 'tellWalk({ t: "stop" })' in stop_all, stop_all
        # The route sends the robot a stop with no walk under way: the same datagrams as the drive page's stop.
        assert client.post("/api/walk/stop").status_code == 200
        assert robot.heard() == ["vx=+0.000", "vy=+0.000", "yaw(-)=-0.000"] * 3 + ["MANUAL-MODE"]
