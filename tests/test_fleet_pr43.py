"""PR #43 (the medic fleet's second round), as merged: what it changed outside --fleet is tested here.

- A probe (the "look for connection" answer after a walk back) that a --fleet medic started stops when the
  robot's verification ends before the probe does (drive.py). Without a verification it runs as before.
- A scan's new map brings its own mission log, and a find stays on the map where it was reported.
- The simulated search after a new map is the new twin's.
- A hub machine token is no medic: it opens no medic route, and no stop needs either.
- The fleet's trial list restricts to archived missions with one bound parameter (the semgrep fix).
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.drive import Driver
from medbot.fleet_events import FleetRecorder
from medbot.lite3 import WAIT, FullStick, Lite3Link
from test_recovery import FakeRelay
from test_twin_api import _use
from test_twin_proof import house, write_map

BASE = "http://127.0.0.1:8000"


@pytest.fixture
def relay():
    r = FakeRelay()
    yield r
    r.sock.close()
    r.link.close()


def waiting_driver(relay):
    d = Driver(relay.link, tick_s=0.01)
    relay.link.ping()
    relay.answer(WAIT)
    return d


@pytest.mark.parametrize("ends", [True, False])
def test_a_probe_stops_when_its_verification_ends(relay, ends):
    async def go():
        d = waiting_driver(relay)
        ok = [True]
        d.start()
        try:
            assert d.probe(1, 0, 5, verified=lambda: ok[0])
            await asyncio.sleep(0.05)
            assert d.stops == 0
            ok[0] = not ends
            await asyncio.sleep(0.1)
            return d.stops
        finally:
            await d.close()

    stops = asyncio.run(go())
    assert stops == (1 if ends else 0)  # (close() then stops it once more: a stop too many costs nothing)


def test_a_probe_without_a_verification_is_as_before(relay):
    d = waiting_driver(relay)
    assert d.probe(1, 0, 5) and d._probe_grant is None


def app_on(map_file, tmp_path):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file, data_dir=tmp_path / "data")


def test_a_find_stays_on_the_map_where_it_was_reported(tmp_path):
    first, second = write_map(tmp_path, house(), name="first"), write_map(tmp_path, house(), name="second")
    made = app_on(first, tmp_path)
    with TestClient(made, base_url=BASE) as client:
        panel = made.state.panel
        find = panel.report_find({"x": 1.4, "y": 1.2, "radius": 0.4, "note": "Person sighting"})
        assert find["type"] == "casualty" and client.get("/api/incidents").json()["incidents"] == [find]
        client.portal.call(_use, panel, second)  # a scan from the phone: another map, its own mission
        assert client.get("/api/incidents").json()["incidents"] == []
        client.portal.call(_use, panel, first)
        assert client.get("/api/incidents").json()["incidents"] == [find]


def test_the_simulated_search_after_a_new_map_is_the_new_twins(tmp_path):
    (tmp_path / "other").mkdir()
    first, other = write_map(tmp_path, house()), write_map(tmp_path / "other", house())
    made = app_on(first, tmp_path)
    with TestClient(made, base_url=BASE) as client:
        old = made.state.twin_hub.twin
        client.portal.call(_use, made.state.panel, other)
        new = made.state.twin_hub.twin
        assert new is not old
        assert client.post("/api/twin/search").json()["t"] == "search"
        assert old.search is None and new.search is not None


def test_a_hub_token_is_no_medic_and_no_stop_needs_one(tmp_path, enrolled_medic):
    from starlette.websockets import WebSocketDisconnect

    from medbot.fleet_auth import FleetAuth
    from medic_gateway import credentials
    from test_drive import FakeCerber, link_to

    cerber = FakeCerber()
    try:
        auth = FleetAuth("medic", credentials()[1], "12025550145", enrolled_medic)
        app = create_app(link_to(cerber), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False, data_dir=tmp_path,
                         auth=auth, recorder=FleetRecorder(tmp_path / "events.sqlite"))  # fmt: skip
        with TestClient(app, base_url=BASE) as client:
            from test_hub import make

            token, _ = make(app.state.hub, scopes={"record:read"})
            bearer = {"Authorization": "Bearer " + token}
            assert client.post("/api/v1/hub/plugins", json={}, headers=bearer).status_code == 200
            for method, path in (("POST", "/api/walk/plan"), ("POST", "/api/search/plan"), ("POST", "/api/recovery/resume"),
                                 ("GET", "/voice/operator/transcript"), ("GET", "/api/incidents"), ("POST", "/whep")):  # fmt: skip
                assert client.request(method, path, headers=bearer).status_code == 401, path
            with client.websocket_connect("ws://127.0.0.1:8000/ws/walk", headers=bearer) as ws:
                with pytest.raises(WebSocketDisconnect) as denied:
                    ws.receive_json()
                assert denied.value.code == 4403
            cerber.drain()
            assert client.post("/api/stop").status_code == 200  # a stop needs neither a medic nor a token
            assert any(cerber.drain()[i:i + 3] == [(320, 0.0), (325, 0.0), (321, -0.0)] for i in range(3))
    finally:
        cerber.sock.close()


async def test_the_trial_list_can_keep_to_archived_missions(tmp_path):
    rec = FleetRecorder(tmp_path / "history")
    await rec.start()
    for mission in ("m1", "m2", "m3"):
        rec.record(mission, "cerber", "mission_started")
    rec.record("m2", "another", "mission_started")
    await rec.stop()
    reopened = FleetRecorder(tmp_path / "history")
    assert {r["mission_id"] for r in reopened._local_trials("cerber", 10)} == {"m1", "m2", "m3"}
    assert [r["mission_id"] for r in reopened._local_trials("cerber", 10, archived_ids=["m2"])] == ["m2"]
    assert [r["mission_id"] for r in reopened._local_trials("cerber", 10, archived_ids=["m1'; DROP TABLE events; --"])] == []
    assert len(reopened._local_trials("cerber", 10)) == 3  # the table is still there
