"""The twin in the server: the REST routes and /ws/twin through the test client, behind the Host/Origin guard.

One twin for all tabs: every socket hears the same, and any of them may command it.
"""

import asyncio
import gzip
import json
import time

import numpy as np
import pytest
from medic_gateway import create_enrolled_app, medic_client
from starlette.websockets import WebSocketDisconnect

from medbot.app import load_map
from medbot.fleet_sites import SimulatedLink
from medbot.twin import api as twin_api
from medbot.twin.sim import Twin

from test_twin_proof import Log, assert_path_clear, house, write_map

BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}  # the test client's sockets do not take it from BASE
CHANGES = ["/api/twin/goto", "/api/twin/stop", "/api/twin/teleport", "/api/twin/search"]
HUGE = "1" + "0" * 400  # a whole number too large for a float
STATE_KEYS = {"t", "seq", "ts", "pose", "v", "w", "mode", "goal", "path_id", "odometer_m", "scale", "walkable_rev", "battery", "signal", "search"}


def app(map_file=None):
    link = SimulatedLink()
    return create_enrolled_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file)


@pytest.fixture
def house_file(tmp_path):
    return write_map(tmp_path, house())


def until(ws, kind: str, limit: int = 400) -> tuple[dict, list[dict]]:
    """Read from a socket up to the first message of this kind: it, and what came before it."""
    before = []
    for _ in range(limit):
        message = ws.receive_json()
        if message["t"] == kind:
            return message, before
        before.append(message)
    raise AssertionError(f"no '{kind}' in {limit} messages")


def wait_for(done, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.02)


def test_the_map_files_of_these_tests_are_the_house(house_file):
    m = house()
    loaded = load_map(house_file)
    assert loaded["cells"] == m["cells"] and (loaded["width"], loaded["height"], loaded["resolution"], loaded["origin"]) == (160, 120, 0.05, [-2.0, -1.5, 0.0])


def test_the_rest_routes(house_file):
    made = app(house_file)
    log = Log()
    made.state.panel.emit = log  # as incidents sets it: the twin looks it up at each event
    m = house()
    with medic_client(made, base_url=BASE, control=True) as client:
        state = client.get("/api/twin/state").json()
        assert set(state) == STATE_KEYS | {"path"} and state["path"] is None and state["mode"] == "idle" and state["goal"] is None
        assert (abs(state["pose"]["x"]), abs(state["pose"]["y"])) == (0.025, 0.025) and state["scale"] == 1 and state["walkable_rev"] == 1

        r = client.get("/api/twin/walkable")
        assert r.status_code == 200 and r.headers["content-encoding"] == "gzip" and r.headers["content-type"] == "application/octet-stream"
        assert r.headers["cache-control"] == "no-store" and r.headers["cross-origin-resource-policy"] == "same-origin"
        walkable = np.frombuffer(r.content, dtype=np.uint8).reshape(120, 160)  # the client has unpacked it
        assert set(np.unique(walkable)) == {0, 1, 2} and walkable[120 - round((state["pose"]["y"] + 1.5) / 0.05 + 0.5), round((state["pose"]["x"] + 2.0) / 0.05 - 0.5)] == 2

        path = client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()
        assert path["t"] == "path" and path["id"] == 1 and path["goal"] == {"x": 4.0, "y": 3.0} and path["snapped"] is False and path["eta_s"] > 15
        assert path["points"][0] == [state["pose"]["x"], state["pose"]["y"]] and path["points"][-1] == [4.0, 3.0] and len(path["points"]) > 2
        assert_path_clear(m, path["points"], 0.4 - 0.001)  # the message rounds its points to the millimetre
        state = client.get("/api/twin/state").json()
        assert state["path"] == path and state["goal"] == {"x": 4.0, "y": 3.0} and state["path_id"] == 1 and state["mode"] in ("turning", "walking")
        assert client.post("/api/twin/goto", json={"x": 1.2, "y": 2.5, "id": 41}).json()["id"] == 41  # a script may give its own id

        rejected = client.post("/api/twin/goto", json={"x": -1.4, "y": -0.4})
        assert rejected.status_code == 200 and rejected.json() == {"t": "rejected", "id": 2, "reason": "occupied", "nearest": {"x": -0.475, "y": -0.375}}
        assert client.get("/api/twin/state").json()["path_id"] == 41  # the walk under way goes on

        assert client.post("/api/twin/stop").json() == {"t": "stopped", "reason": "operator"}
        state = client.get("/api/twin/state").json()
        assert state["path"] is None and state["goal"] is None and state["v"] == 0 and state["mode"] == "idle"

        state = client.post("/api/twin/teleport", json={"x": 3.0, "y": 3.0, "yaw": 1.0}).json()
        assert set(state) == STATE_KEYS | {"path"} and state["pose"] == {"x": 3.0, "y": 3.0, "yaw": 1.0} and state["path"] is None
        assert client.post("/api/twin/teleport", json={"x": 1.0, "y": 1.0}).json()["pose"] == {"x": 1.0, "y": 1.0, "yaw": 0.0}  # no yaw: 0
        assert client.post("/api/twin/teleport", json={"x": 4.95, "y": -0.45}).json()["walkable_rev"] == 2  # into the closet
        again = np.frombuffer(client.get("/api/twin/walkable").content, dtype=np.uint8).reshape(120, 160)
        assert np.array_equal(again > 0, walkable > 0) and not np.array_equal(again, walkable)  # the robot's area is another now
        assert client.post("/api/twin/teleport", json={"x": 10, "y": 10, "yaw": 0}).json() == {"t": "rejected", "id": None, "reason": "out_of_map", "nearest": {"x": 4.475, "y": 3.975}}
        assert client.get("/api/twin/state").json()["pose"]["x"] == 4.95

        # A body that is not what the route takes: 422 and a plain sentence, and nothing moved.
        for path_, body, says in [
            ("/api/twin/goto", {}, "'x' must be a number"), ("/api/twin/goto", {"x": 1, "y": "2"}, "'y' must be a number"),
            ("/api/twin/goto", {"x": True, "y": 2}, "'x' must be a number"), ("/api/twin/goto", {"x": 1, "y": 2, "id": "7"}, "'id' must be a whole number"),
            ("/api/twin/goto", [1, 2], "the body must be a JSON object"), ("/api/twin/teleport", {}, "'x' must be a number"),
            ("/api/twin/teleport", {"x": 1, "y": 2, "yaw": None}, "'yaw' must be a number"),
        ]:  # fmt: skip
            r = client.post(path_, json=body)
            assert r.status_code == 422 and says in r.json()["detail"], (path_, body)
        for raw in ("not json", '{"x": 1e999, "y": 0}', ""):
            r = client.post("/api/twin/goto", content=raw, headers={"Content-Type": "application/json"})
            assert r.status_code == 422, raw
        assert client.get("/api/twin/state").json()["mode"] == "idle"
    kinds = log.kinds()
    assert kinds[:5] == ["twin.goto", "twin.goto", "twin.rejected", "twin.stopped", "twin.teleport"] and kinds.count("twin.teleport") == 3 and kinds[-1] == "twin.rejected"


def test_a_walk_over_the_socket_and_every_tab_hears_the_same(house_file):
    made = app(house_file)
    hub = made.state.twin_hub
    with medic_client(made, base_url=BASE, control=True) as client:
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers={**HOST, "Origin": "http://localhost:8000"}) as a:
            assert a.receive_json() == {"t": "hello", "v": 1, "robot": {"radius": 0.4, "length": 0.61, "width": 0.37, "v_max": 0.3, "w_max": 0.5}, "scale": 1, "map": 0, "model": 0}
            first = a.receive_json()
            assert set(first) == STATE_KEYS and first["t"] == "state" and first["mode"] == "idle"

            a.send_json({"t": "goto", "id": 7, "x": 4.0, "y": 3.0})
            path, _ = until(a, "path")
            assert path["id"] == 7 and path["goal"] == {"x": 4.0, "y": 3.0}
            state, _ = until(a, "state")  # sent with the path, not at the next tick
            assert state["goal"] == {"x": 4.0, "y": 3.0} and state["path_id"] == 7 and state["mode"] in ("turning", "walking")

            with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as b:  # a second tab, in the middle of the walk
                assert b.receive_json()["t"] == "hello" and b.receive_json() == path  # it gets the path under way
                state_b, _ = until(b, "state")
                assert state_b["path_id"] == 7 and hub.twin.sockets == 2

                # A goal from the second tab replaces the walk, for both.
                b.send_json({"t": "goto", "id": 3, "x": 1.2, "y": 2.5})
                for tab in (a, b):
                    stopped, _ = until(tab, "stopped")
                    new, between = until(tab, "path")
                    assert stopped == {"t": "stopped", "reason": "replaced"} and new["id"] == 3 and not [m for m in between if m["t"] != "state"]

                # A goal that is refused: only the tab that asked hears it.
                a.send_json({"t": "goto", "id": 8, "x": -1.4, "y": -0.4})
                rejected, _ = until(a, "rejected")
                assert rejected == {"t": "rejected", "id": 8, "reason": "occupied", "nearest": {"x": -0.475, "y": -0.375}}

                # Stop from the first tab stops it for both, at once.
                a.send_json({"t": "stop"})
                for tab in (a, b):
                    stopped, before = until(tab, "stopped")
                    assert stopped == {"t": "stopped", "reason": "operator"} and not [m for m in before if m["t"] == "rejected"]
                    state, _ = until(tab, "state")
                    assert state["v"] == 0 and state["w"] == 0 and state["mode"] == "idle" and state["goal"] is None and state["path_id"] is None

                # The scale is one for all tabs too. Then a short walk, 8 times faster, to its end.
                b.send_json({"t": "scale", "value": 8})
                a.send_json({"t": "goto", "id": 9, "x": 0.3, "y": 0.4})
                for tab in (a, b):
                    stopped, before = until(tab, "stopped")
                    assert stopped == {"t": "stopped", "reason": "arrived"} and [m["id"] for m in before if m["t"] == "path"] == [9]
                    states = [m for m in before if m["t"] == "state"]
                    assert states and all(s["scale"] == 8 for s in states) and [s["seq"] for s in states] == sorted(s["seq"] for s in states)
                    state, _ = until(tab, "state")
                    assert state["pose"]["x"] == 0.3 and state["pose"]["y"] == 0.4 and state["mode"] == "idle" and state["odometer_m"] > 0.4
            wait_for(lambda: hub.twin.sockets == 1)
        wait_for(lambda: hub.twin.sockets == 0 and not hub.tabs)
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as c:
            assert c.receive_json()["scale"] == 8  # a new tab says hello with the scale in force


def test_frames_the_socket_does_not_take(house_file):
    made = app(house_file)
    with medic_client(made, base_url=BASE, control=True) as client:
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as ws:
            until(ws, "state")
            invalid = {"t": "rejected", "id": None, "reason": "invalid", "nearest": None}
            frames = [
                "not json", "[1, 2]", "7", json.dumps({"t": "nope"}), json.dumps({"x": 1, "y": 2}),
                json.dumps({"t": "goto", "x": "a", "y": 1}), json.dumps({"t": "goto", "x": 1}), json.dumps({"t": "goto", "id": "7", "x": 1, "y": 1}),
                json.dumps({"t": "goto", "id": True, "x": 1, "y": 1}), json.dumps({"t": "teleport", "x": 1}), json.dumps({"t": "teleport", "x": 1, "y": 1, "yaw": "north"}),
                json.dumps({"t": "scale", "value": 3}), json.dumps({"t": "scale"}), json.dumps({"t": "goto", "x": 1.2, "y": 2.5, "pad": "x" * 4096}),
                '{"t": "goto", "x": 1e999, "y": 0}',
                # A number JSON can write and a float cannot hold, and one a float holds that is no place on any map.
                *('{"t": "%s", "x": %s, "y": %s, "yaw": %s}' % (t, *(big if i == at else "1" for i in range(3))) for t in ("goto", "teleport") for big in (HUGE, "-" + HUGE, "1e308", "-1e308") for at in range(3) if (t, at) != ("goto", 2)),
                '{"t": "goto", "id": %s, "x": 1, "y": 1}' % HUGE, '{"t": "goto", "id": %d, "x": 1, "y": 1}' % (2**53 + 1), '{"t": "scale", "value": %s}' % HUGE,
            ]  # fmt: skip
            for frame in frames:
                ws.send_text(frame)
                answer, before = until(ws, "rejected")
                assert answer == invalid and not [m for m in before if m["t"] != "state"], frame
            ws.send_bytes(b'{"t": "stop"}')  # not a text frame
            assert until(ws, "rejected")[0] == invalid
            # A ping is not answered and changes nothing: the next thing heard is the answer to what comes after it.
            ws.send_json({"t": "ping"})
            ws.send_json({"t": "nope"})
            answer, before = until(ws, "rejected")
            assert answer == invalid and not [m for m in before if m["t"] != "state"]
            # A frame just under the limit is taken.
            ws.send_text(json.dumps({"t": "goto", "id": 5, "x": 1.2, "y": 2.5, "pad": "x" * 3000}))
            assert until(ws, "path")[0]["id"] == 5
        state = client.get("/api/twin/state").json()
        assert state["path_id"] == 5 and state["scale"] == 1  # none of the others did anything


def test_a_number_too_large_for_a_float_is_a_bad_request_not_a_crash(house_file):
    """A whole number of 400 digits is a number to JSON. It was a 500: math.isfinite raises on it."""
    with medic_client(app(house_file), base_url=BASE, control=True) as client:
        before = client.get("/api/twin/state").json()

        def post(path: str, **fields) -> None:
            raw = "{" + ", ".join(f'"{k}": {v}' for k, v in fields.items()) + "}"
            r = client.post(path, content=raw, headers={"Content-Type": "application/json"})
            assert r.status_code == 422 and "must be a" in r.json()["detail"], (path, raw[:60], r.status_code, r.text[:200])

        for big in (HUGE, "-" + HUGE, "1e308", "-1e308", "1000001"):
            post("/api/twin/goto", x=big, y=1)
            post("/api/twin/goto", x=1, y=big)
            post("/api/twin/teleport", x=big, y=1, yaw=0)
            post("/api/twin/teleport", x=1, y=big, yaw=0)
            post("/api/twin/teleport", x=1, y=1, yaw=big)
        post("/api/twin/goto", x=1, y=1, id=HUGE)
        post("/api/twin/goto", x=1, y=1, id=2**53 + 1)
        after = client.get("/api/twin/state").json()
        assert (after["pose"], after["mode"], after["path"]) == (before["pose"], "idle", None)
        # The limit itself is a number: no cell is there, so it is off the map, said as that.
        assert client.post("/api/twin/goto", json={"x": 1_000_000, "y": 1}).json()["reason"] == "out_of_map"
        assert client.post("/api/twin/goto", json={"x": 1, "y": 1, "id": 2**53}).json()["id"] == 2**53


def test_the_state_comes_ten_times_a_second(house_file):
    with medic_client(app(house_file), base_url=BASE, control=True) as client:
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as ws:
            until(ws, "state")
            start = time.monotonic()
            states = [ws.receive_json() for _ in range(12)]
            took = time.monotonic() - start
    assert all(s["t"] == "state" for s in states) and [s["seq"] for s in states] == list(range(states[0]["seq"], states[0]["seq"] + 12))
    assert 0.8 < took < 2.0  # 12 of them are 1.2 s; the bounds are wide for a busy machine
    assert states[-1]["ts"] - states[0]["ts"] == pytest.approx(1.1, abs=0.3)  # simulated time runs with the clock


def test_native_search_requires_the_selected_station_grant(house_file):
    made = app(house_file)
    with medic_client(made, base_url=BASE) as client:
        assert client.get("/api/twin/state").status_code == 200
        account = made.state.test_medic
        account.connect(client, "cerber-02")
        assert client.post("/api/twin/search").status_code == 403
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as tab:
            until(tab, "hello")
            tab.send_json({"t": "search"})
            assert until(tab, "rejected")[0]["reason"] == "verify_robot"
        assert made.state.twin_hub.twin.search is None
        account.connect(client, "cerber")
        assert client.post("/api/twin/search").json()["t"] == "search"


def test_a_wrong_origin_or_host_changes_nothing(house_file):
    made = app(house_file)
    twin = made.state.twin_hub.twin
    with medic_client(made, base_url=BASE, control=True) as client:
        before = twin.pose
        for wrong in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Origin": "http://127.0.0.1:9999"}):
            for path in CHANGES:
                r = client.post(path, json={"x": 1.2, "y": 2.5, "yaw": 0}, headers=wrong)
                assert r.status_code == 403 and r.json() == {"detail": "wrong host or origin"}, path
            for path in ("/api/twin/state", "/api/twin/walkable"):
                assert client.get(path, headers=wrong).status_code == 403, path
        for wrong in ({**HOST, "Origin": "https://evil.example"}, {"Host": "evil.example"}, {**HOST, "Origin": "null"}):
            with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=wrong) as ws:
                with pytest.raises(WebSocketDisconnect) as e:
                    ws.receive_json()  # not even hello
                assert e.value.code == 4403
        assert twin.pose == before and twin.follower is None and twin.outbox == [] and twin.sockets == 0 and twin.seq == 0
        # The page's own origin is let in.
        assert client.post("/api/twin/goto", json={"x": 1.2, "y": 2.5}, headers={"Origin": "http://localhost:8000"}).json()["t"] == "path"


def test_without_a_map(tmp_path):
    with medic_client(app(), base_url=BASE, control=True) as client:
        state = client.get("/api/twin/state").json()
        assert state["mode"] == "idle" and state["pose"] == {"x": 0.0, "y": 0.0, "yaw": 0.0} and state["path"] is None and state["goal"] is None
        assert client.post("/api/twin/goto", json={"x": 1, "y": 2}).json() == {"t": "rejected", "id": 1, "reason": "no_map", "nearest": None}
        assert client.post("/api/twin/teleport", json={"x": 1, "y": 2, "yaw": 0}).json() == {"t": "rejected", "id": None, "reason": "no_map", "nearest": None}
        assert client.post("/api/twin/stop").json() == {"t": "stopped", "reason": "operator"}
        r = client.get("/api/twin/walkable")
        assert r.status_code == 404 and r.json() == {"detail": "no map loaded: start medbot with --map"}
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "hello"
            state = ws.receive_json()
            assert state["t"] == "state" and state["mode"] == "idle" and state["pose"] == {"x": 0.0, "y": 0.0, "yaw": 0.0}
            ws.send_json({"t": "goto", "id": 7, "x": 3.2, "y": -1.5})
            assert until(ws, "rejected")[0] == {"t": "rejected", "id": 7, "reason": "no_map", "nearest": None}
            ws.send_json({"t": "teleport", "x": 0, "y": 0, "yaw": 0})
            assert until(ws, "rejected")[0] == {"t": "rejected", "id": None, "reason": "no_map", "nearest": None}
            ws.send_json({"t": "stop"})
            assert until(ws, "stopped")[0] == {"t": "stopped", "reason": "operator"}
            later, _ = until(ws, "state")
            assert later["mode"] == "idle" and later["pose"] == {"x": 0.0, "y": 0.0, "yaw": 0.0}


def test_nobody_watching_through_the_server(house_file):
    made = app(house_file)
    hub = made.state.twin_hub
    log = Log()
    made.state.panel.emit = log
    ahead = [0.0]
    hub.clock = lambda: time.monotonic() + ahead[0]  # the test's clock: the real one, moved on at will
    with medic_client(made, base_url=BASE, control=True) as client:
        # Over REST, with no socket ever open: left alone, however long.
        client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0})
        ahead[0] += 60.0
        time.sleep(0.15)
        assert client.get("/api/twin/state").json()["mode"] in ("turning", "walking")
        # A tab opens, sends pings late or not at all, and closes: 3 s after that the walk ends.
        with client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as ws:
            until(ws, "state")
            ahead[0] += 60.0  # a hidden tab: a minute with no ping. The socket is open, so the walk goes on
            ws.send_json({"t": "ping"})
            until(ws, "state")
            until(ws, "state")
            assert hub.twin.follower is not None
        wait_for(lambda: hub.twin.sockets == 0)
        ahead[0] += 2.0
        time.sleep(0.15)
        assert hub.twin.follower is not None  # 2 s: not yet
        ahead[0] += 1.1
        wait_for(lambda: hub.twin.follower is None)
        state = client.get("/api/twin/state").json()
        assert state["mode"] == "idle" and state["v"] == 0 and state["path"] is None
    assert log.events[-1][0] == "twin.stopped" and log.events[-1][1]["reason"] == "silent"


def test_the_access_point_and_the_log_are_the_contexts(house_file):
    """incidents sets ctx.emit and ctx.access_point, maybe after the twin is there: the twin asks the context each time."""
    made = app(house_file)
    ctx = made.state.panel
    with medic_client(made, base_url=BASE, control=True) as client:
        assert client.get("/api/twin/state").json()["signal"] == {"rssi": -38, "bars": 4, "walls": 0, "walls_counted": 0, "source": "sim"}
        ctx.access_point = lambda: (3.0, 4.0)  # the Access point tag, behind the wall
        log = Log()
        ctx.emit = log
        made.state.twin_hub.twin.set_scale(8)  # the signal is smoothed over simulated time: do not wait long for it
        wait_for(lambda: client.get("/api/twin/state").json()["signal"] == {"rssi": -57, "bars": 3, "walls": 1, "walls_counted": 1, "source": "sim"})
        client.post("/api/twin/stop")
        assert log.kinds() == ["twin.stopped"]


def test_what_the_twin_writes_into_the_log_says_it_is_simulated(house_file):
    """With the real mission log behind it: every line of the twin's carries "source": "sim", and so does the export."""
    with medic_client(app(house_file), base_url=BASE, control=True) as client:
        client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0})
        client.post("/api/twin/goto", json={"x": 10.0, "y": 10.0})  # refused
        client.post("/api/twin/stop")
        client.post("/api/twin/teleport", json={"x": 1.0, "y": 1.0, "yaw": 0.0})
        events = client.get("/api/events").json()["events"]
        assert [e["kind"] for e in events] == ["mission.started", "twin.goto", "twin.rejected", "twin.stopped", "twin.teleport"]
        assert [e["data"].get("source") for e in events] == [None, "sim", "sim", "sim", "sim"]  # the start of the mission is medbot's own, and real
        exported = json.loads(client.get("/api/events/export").content)["events"]
        assert exported == events


def test_the_ticker_starts_and_ends_with_the_server(house_file):
    made = app(house_file)
    hub = made.state.twin_hub
    assert isinstance(hub.twin, Twin) and hub._task is None and hub.twin.time == 0
    with medic_client(made, base_url=BASE, control=True):
        assert hub._task is not None
        wait_for(lambda: hub.ticks >= 4 and hub.twin.time >= 0.15)
    assert hub._task is None
    ticks = hub.ticks
    time.sleep(0.15)
    assert hub.ticks == ticks


async def test_a_tab_that_does_not_read_is_let_go():
    """Its queue fills: the socket is closed and the twin counts one watcher less. The page opens a new one."""

    class Socket:
        closed = None

        async def close(self, code):
            self.closed = code

    hub = twin_api.Hub(Twin(None), clock=lambda: 50.0)
    slow, fine = hub.join(Socket()), hub.join(Socket())
    assert hub.twin.sockets == 2 and slow.waiting.qsize() == 2  # hello and the state
    pump = asyncio.create_task(fine.pump())  # this one would read, if its socket could send
    for _ in range(twin_api.WAITING_MESSAGES):
        hub.flush(state=True)
        if slow not in hub.tabs:
            break
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert slow not in hub.tabs and slow.ws.closed == twin_api.TOO_SLOW and hub.twin.sockets <= 1
    hub.leave(slow)  # leaving twice counts once
    assert hub.twin.sockets <= 1
    pump.cancel()


def test_walkable_is_packed_once_for_each_change():
    hub = twin_api.Hub(Twin(house()))
    first = hub.walkable_gz()
    assert hub.walkable_gz() is first and gzip.decompress(first) == hub.twin.walkable()
    hub.twin.teleport(4.95, -0.45, 0.0)
    assert hub.walkable_gz() is not first and gzip.decompress(hub.walkable_gz()) == hub.twin.walkable()


def test_a_new_map_ends_the_walk_and_brings_a_new_twin_to_every_tab(house_file, tmp_path):
    """ctx.use_map, as a scan from the phone calls it: the walk on the old map stops, the tabs stay, and hear "map"."""
    made = app(house_file)
    (tmp_path / "other").mkdir()
    other = write_map(tmp_path / "other", house())  # the same house in another file: a new map all the same
    with medic_client(made, base_url=BASE, control=True) as client, client.websocket_connect("ws://127.0.0.1:8000/ws/twin", headers=HOST) as ws:
        hello, _ = until(ws, "hello")
        assert hello["map"] == 0 and hello["model"] == 0
        old = made.state.twin_hub.twin
        state = client.get("/api/twin/state").json()
        client.post("/api/twin/goto", json={"x": state["pose"]["x"] + 2.0, "y": state["pose"]["y"]})
        wait_for(lambda: old.follower is not None)
        ctx = made.state.panel
        client.portal.call(_use, ctx, other)  # on the server's loop, as phonescan's job calls it
        new = made.state.twin_hub.twin
        assert new is not old and old.follower is None and new.sockets == 1
        message, _ = until(ws, "map")
        assert message == {"t": "map", "version": 1, "model": 1}
        hello, _ = until(ws, "hello")
        assert hello["map"] == 1
        assert client.get("/api/map").json()["map"]["version"] == 1
        assert len(client.get("/api/twin/walkable").content) == 160 * 120
        assert client.get("/api/twin/state").json()["mode"] == "idle"
        assert client.post("/api/twin/search").json()["t"] == "search"
        assert old.search is None and new.search is not None


async def _use(ctx, map_file):
    ctx.use_map(map_file, load_map(map_file))
