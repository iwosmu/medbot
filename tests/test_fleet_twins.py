"""The verified fleet map walk stays on the chosen site's floor and never touches the driver."""

import pytest
from fastapi.testclient import TestClient
from medic_gateway import create_enrolled_app
from starlette.websockets import WebSocketDisconnect
from test_fleet_integration import BASE, SOCKET, TestLink
from test_twin_api import until
from test_twin_proof import assert_path_clear, house, write_map

from medbot.fleet_events import FleetRecorder
from medbot.fleet_sites import SimulatedLink
from medbot.fleet_twins import SiteHub
from medbot.twin.sim import Twin


def gateway(folder, link):
    return create_enrolled_app(
        link,
        "rtsp://127.0.0.1:1/x",
        8000,
        spawn_video=False,
        maps_dir=folder,
        recorder=FleetRecorder(folder / "events.sqlite"),
    )


def save_site(folder, site, floor):
    (folder / site).mkdir()
    write_map(folder / site, floor, name="space")


def test_each_grant_uses_only_its_own_site_simulator(tmp_path):
    layout = house()
    save_site(tmp_path, "reference", layout)
    save_site(tmp_path, "cerber-02", layout | {"origin": [40.0, 30.0, 0.0]})
    link = TestLink()
    app = gateway(tmp_path, link)
    primary = "/api/fleet/cerber/twin"
    east = "/api/fleet/cerber-02/twin"
    with TestClient(app, base_url=BASE) as client:
        assert client.get(primary + "/state").status_code == 401
        account = app.state.test_medic
        account.login(client)
        assert client.get("/panel?site=unknown").status_code == 404
        assert client.get("/panel?site=cerber-02").status_code == 403
        assert client.get("/static/panel/site.html?site=cerber-02").status_code == 403
        for base in [primary, east]:
            assert client.get(base + "/state").status_code == 403
            assert client.get(base + "/walkable").status_code == 403
            assert client.post(base + "/goto", json={"x": 1, "y": 1}).status_code == 403
            assert client.post(base + "/stop").status_code == 403
        account.connect(client, "cerber")
        assert client.get("/panel?site=cerber-02").status_code == 403
        state = client.get(primary + "/state").json()
        assert state["source"] == "map_simulator"
        assert state["mode"] == "idle" and state["robot"]["radius"] == 0.4
        assert (
            len(client.get(primary + "/walkable").content)
            == layout["height"] * layout["width"]
        )
        assert client.get(east + "/state").status_code == 403
        path = client.post(primary + "/goto", json={"x": 4, "y": 3, "id": 9}).json()
        assert path["t"] == "path" and len(path["points"]) > 2
        assert_path_clear(layout, path["points"], 0.399)
        assert (
            client.post(primary + "/goto", json={"x": -2, "y": -4}).json()["reason"]
            == "out_of_map"
        )
        assert client.get(primary + "/state").json()["path_id"] == 9
        assert (
            client.post(primary + "/goto", json={"x": False, "y": 0}).status_code == 422
        )
        account.connect(client, "cerber-02")
        assert "/static/panel/site.js" in client.get("/panel?site=cerber-02").text
        assert client.get("/panel?site=cerber-03").status_code == 403
        east_state = client.get(east + "/state").json()
        assert east_state["path"] is None and east_state["odometer_m"] == 0
        assert east_state["pose"]["x"] > 40 and east_state["pose"]["y"] > 30
        assert client.get(primary + "/walkable").status_code == 200
        assert set(client.get("/api/auth/status").json()["robot_ids"]) == {"cerber", "cerber-02"}
        assert client.post("/api/auth/robots/cerber/disconnect").is_success
        assert client.get(primary + "/state").status_code == 403
        assert client.get(east + "/state").status_code == 200
        account.connect(client, "cerber")
        stopped = client.get(primary + "/state").json()
        assert stopped["mode"] == "idle" and stopped["path"] is None
        assert client.post(primary + "/stop").json() == {
            "t": "stopped",
            "reason": "operator",
        }
        assert not link.commands


def test_websocket_arrival_telemetry_and_revocation(tmp_path):
    save_site(tmp_path, "reference", house())
    link = TestLink()
    app = gateway(tmp_path, link)
    with TestClient(app, base_url=BASE) as client:
        account = app.state.test_medic
        account.login(client)
        account.connect(client, "cerber-03")
        with client.websocket_connect(SOCKET + "/ws/fleet/cerber/twin") as denied:
            with pytest.raises(WebSocketDisconnect) as error:
                denied.receive_json()
            assert error.value.code == 4403
        site = "/api/fleet/cerber-03"
        with client.websocket_connect(SOCKET + "/ws/fleet/cerber-03/twin") as ws:
            assert ws.receive_json()["t"] == "hello"
            start = ws.receive_json()["pose"]
            ws.send_json({"t": "search"})
            assert until(ws, "rejected")[0]["reason"] == "invalid"
            assert client.get(site + "/twin/state").json()["search"] is None
            ws.send_json({"t": "scale", "value": 8})
            ws.send_json({"t": "goto", "x": start["x"], "y": start["y"] + 0.9})
            assert until(ws, "path")[0]["length_m"] == 0.9
            stopped, states = until(ws, "stopped")
            assert stopped["reason"] == "arrived"
            assert any(s["t"] == "state" and s["v"] > 0 for s in states)
            arrived = client.get(site + "/twin/state").json()
            assert arrived["path"] is None and arrived["odometer_m"] > 0.7
            # A command over HTTP is visible on the socket and subject to the same grant.
            assert (
                client.post(site + "/twin/goto", json={"x": 4, "y": 3}).json()["t"]
                == "path"
            )
            assert until(ws, "path")[0]["goal"] == {"x": 4, "y": 3}
            assert (
                client.post("/api/auth/robots/cerber-03/disconnect").status_code == 200
            )
            with pytest.raises(WebSocketDisconnect) as error:
                until(ws, "hello")
            assert error.value.code == 4403
        account.connect(client, "cerber-03")
        assert client.get(site + "/twin/state").json()["path"] is None
        events = client.get(site + "/overview").json()["events"]
        rows = [r for r in events if r["source"] == "map_simulator"]
        assert {r["kind"] for r in rows} >= {
            "simulated_goal",
            "simulated_arrived",
            "simulated_stopped",
            "simulated_position",
        }
        assert all(r["robot_id"] == "cerber-03" for r in rows)
        assert any(r["kind"] == "simulated_position" and r["vx"] > 0 for r in rows)
        assert not link.commands


def test_no_walk_without_a_scan_or_clear_start(tmp_path):
    floor = house()
    save_site(
        tmp_path,
        "cerber-02",
        floor | {"cells": bytes(floor["width"] * floor["height"])},
    )
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as client:
        account = app.state.test_medic
        account.login(client)
        for site in ["cerber-02", "cerber-03"]:
            account.connect(client, site)
            base = f"/api/fleet/{site}/twin"
            assert client.get(base + "/state").status_code == 409
            assert client.post(base + "/goto", json={"x": 0, "y": 0}).status_code == 409
            with client.websocket_connect(f"{SOCKET}/ws/fleet/{site}/twin") as ws:
                with pytest.raises(WebSocketDisconnect) as error:
                    ws.receive_json()
                assert error.value.code == 4409


def test_corridor_starts_are_only_used_on_reachable_reference_floor(tmp_path):
    # The common floor covers both reference views. An identical site-specific floor
    # exercises the ordinary map start even though it contains the suggested coordinate.
    floor = house() | {
        "resolution": 0.25,
        "origin": [-12, -15, 0],
        "cells": bytes([1]) * (160 * 120),
    }
    save_site(tmp_path, "reference", floor)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as client:
        account = app.state.test_medic
        account.login(client)
        for site, x, y in [("cerber-02", 10, 5.2), ("cerber-03", 4.6, -7)]:
            account.connect(client, site)
            pose = client.get(f"/api/fleet/{site}/twin/state").json()["pose"]
            assert (pose["x"], pose["y"]) == (x, y)
    save_site(tmp_path, "cerber-03", floor)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as client:
        account = app.state.test_medic
        account.login(client)
        account.connect(client, "cerber-03")
        pose = client.get("/api/fleet/cerber-03/twin/state").json()["pose"]
        assert abs(pose["x"]) <= 0.25 and abs(pose["y"]) <= 0.25

    isolated_room = (4.95, -0.45)
    original = Twin(house())
    twin = Twin(house(), preferred_start=isolated_room)
    assert twin.may_stand(*isolated_room)
    assert twin.pose == original.pose


def test_owner_socket_closure_stops_walk_even_with_an_observer(tmp_path):
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as client:
        account = app.state.test_medic
        account.login(client)
        account.connect(client, "cerber")
        url = SOCKET + "/ws/fleet/cerber/twin"
        with client.websocket_connect(url) as observer:
            with client.websocket_connect(url) as controller:
                controller.send_json({"t": "goto", "x": 4, "y": 3})
                until(observer, "path")
            message, states = until(observer, "stopped", limit=12)
            assert message["reason"] == "disconnected"
            assert len(states) <= 3
            assert client.get("/api/fleet/cerber/twin/state").json()["path"] is None


def test_revoked_or_replaced_grant_stops_before_next_motion_step():
    active_grant = "first"
    recorded = []
    hub = SiteHub(
        house(), lambda _: active_grant, lambda kind, **attrs: recorded.append(kind)
    )
    now = 1.0
    hub.clock = lambda: now
    hub.twin.start(now)
    for replacement in ["second", None]:
        before = hub.twin.pose
        assert hub.goto(object(), 4, 3, 1)["t"] == "path"
        active_grant = replacement
        now += 0.5
        hub.tick()
        assert hub.twin.pose == before and hub.twin.path is None
        assert recorded[-1] == "simulated_stopped"


def test_finishing_a_moving_drill_freezes_pose_and_refuses_new_commands(tmp_path):
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, SimulatedLink())
    base = "/api/fleet/cerber/twin"
    with TestClient(app, base_url=BASE) as client:
        app.state.test_medic.login(client)
        app.state.test_medic.connect(client, "cerber")
        with client.websocket_connect(SOCKET + "/ws/fleet/cerber/twin") as ws:
            ws.receive_json()
            ws.receive_json()
            assert (
                client.post(base + "/goto", json={"x": 4, "y": 3}).json()["t"] == "path"
            )
            app.state.fleet.drill_reports._finished.add(
                app.state.fleet.missions["cerber"]
            )
            frame, _ = until(ws, "stopped", limit=12)
            assert frame["reason"] == "exercise_finished"
            stopped = client.get(base + "/state").json()
            assert not stopped["path"] and stopped["v"] == 0
            assert client.post(base + "/goto", json={"x": 4, "y": 1}).status_code == 409
            for msg in (
                {"t": "goto", "x": 4, "y": 3},
                {"t": "teleport", "x": 4, "y": 1},
                {"t": "scale", "value": 8},
            ):
                ws.send_json(msg)
                frame, _ = until(ws, "rejected", limit=12)
                assert frame["reason"] == "exercise_finished"
            assert client.post(base + "/stop").json()["reason"] == "exercise_finished"
            assert client.get(base + "/state").json()["pose"] == stopped["pose"]


@pytest.mark.parametrize("entry", ["rest", "socket"])
@pytest.mark.parametrize("ends", ["disconnect", "finish"])
def test_native_station_planner_stops_an_active_walk_when_robot_access_ends(tmp_path, entry, ends):
    app = create_enrolled_app(
        SimulatedLink(), "", 8000, spawn_video=False,
        map_file=write_map(tmp_path, house()), maps_dir=tmp_path,
        recorder=FleetRecorder(tmp_path / "events.sqlite"),
    )
    with TestClient(app, base_url=BASE) as client:
        account = app.state.test_medic
        account.login(client)
        account.connect(client, "cerber")
        with client.websocket_connect(SOCKET + "/ws/twin") as ws:
            until(ws, "state")
            goal = {"x": 4, "y": 3, "id": 42}
            if entry == "rest":
                assert client.post("/api/twin/goto", json=goal).json()["t"] == "path"
            else:
                ws.send_json({"t": "goto", **goal})
            until(ws, "path")
            if ends == "disconnect":
                assert client.post("/api/auth/robots/cerber/disconnect").is_success
            else:
                app.state.fleet.drill_reports._finished.add(app.state.fleet.missions["cerber"])
            stopped, _ = until(ws, "stopped", limit=12)
            assert stopped["reason"] == ("verification_expired" if ends == "disconnect" else "exercise_finished")
            state = client.get("/api/twin/state").json()
            assert state["path"] is None and state["v"] == 0
            assert client.post("/api/twin/goto", json=goal).status_code == (403 if ends == "disconnect" else 409)
            ws.send_json({"t": "goto", **goal})
            rejected, _ = until(ws, "rejected", limit=12)
            assert rejected["reason"] == ("verify_robot" if ends == "disconnect" else "exercise_finished")
