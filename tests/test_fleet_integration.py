"""The assembled HTTP and WebSocket boundaries, with no network or robot attached."""

import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_nav_walk import Phone, room

from medbot import fleet_geography, fleet_partners, phonefind
from medbot.app import create_app
from medbot.fleet import PRIMARY
from medbot.fleet_events import FleetRecorder
from medbot.fleet_sites import SITES, SimulatedLink
from medbot.nav.walk import WalkRules

BASE = "http://127.0.0.1:8000"
SOCKET = "ws://127.0.0.1:8000"
SIM = next(site.robot_id for site in SITES.values() if site.simulated)
WRONG = next(
    site.robot_id for site in SITES.values() if site.simulated and site.robot_id != SIM
)


class TestLink(SimulatedLink):
    __test__ = False

    def __init__(self):
        super().__init__()
        self.command_received = Event()
        self.stopped = Event()
        self.commands = []

    def send(self, vx, vy, yaw):
        self.commands.append((vx, vy, yaw))
        if (vx, vy, yaw) != (0, 0, 0):
            self.command_received.set()
        return super().send(vx, vy, yaw)

    def stop(self):
        self.stopped.set()
        return super().stop()


@contextmanager
def assembled(account, db):
    link = TestLink()
    recorder = FleetRecorder(db)
    app = create_app(
        link,
        "rtsp://127.0.0.1:1/test",
        8000,
        spawn_video=False,
        deadman_s=10,
        auth=account.auth,
        recorder=recorder,
    )
    with TestClient(
        app, base_url=BASE, follow_redirects=False, client=("127.0.0.1", 49001)
    ) as client:
        yield app, client, link


def denied_socket(client, path):
    with (
        client.websocket_connect(SOCKET + path) as ws,
        pytest.raises(WebSocketDisconnect) as refused,
    ):
        ws.receive_json()
    assert refused.value.code == 4403


def test_station_walk_and_alignment_require_the_station_grant(enrolled_medic, tmp_path):
    routes = [
        ("POST", "/api/walk/plan"),
        ("DELETE", "/api/walk/plan"),
        ("POST", "/api/pose/robot/alignment"),
        ("POST", "/api/pose/robot/alignment/phone"),
        ("DELETE", "/api/pose/robot/alignment"),
    ]
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (_app, client, link):
        def refused(status):
            for method, path in routes:
                assert client.request(method, path, json={"x": 1, "y": 1}).status_code == status, path
            denied_socket(client, "/ws/walk")
            assert not link.commands and not link.stopped.is_set()

        refused(401)
        assert client.get("/api/walk").status_code == 401
        # A stop is the exception: it never waits for a sign-in (medbot.app STOPS, tests/test_fleet_stops.py).
        assert client.post("/api/walk/stop").status_code == 200 and link.stopped.is_set()
        link.stopped.clear()
        link.commands.clear()
        enrolled_medic.login(client)
        refused(403)
        # Reading the walk state needs the sign-in only: the panel must learn of a real walk before the
        # verification, or its Stop would go to the twin alone (tests/test_fleet_stops.py).
        assert client.get("/api/walk").status_code == 200
        enrolled_medic.connect(client, SIM)
        refused(403)
        enrolled_medic.connect(client, PRIMARY)
        state = client.get("/api/walk")
        assert state.is_success and state.json()["walk"]["allowed"] is False
        assert client.post("/api/walk/plan", json={"x": 1, "y": 1}).status_code == 409
        assert not link.commands and not link.stopped.is_set()


def test_station_phone_evidence_requires_the_station_grant(enrolled_medic, tmp_path):
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (app, client, _link):
        # Install the production routes with no device, pictures or listening socket.
        phonefind.mount(app, app.state.panel, None)
        routes = ("/api/finds", "/api/finds/11111111-1111-4111-8111-111111111111/p1.jpg")

        def statuses():
            return tuple(client.get(path).status_code for path in routes)

        assert statuses() == (401, 401)
        enrolled_medic.login(client)
        assert statuses() == (403, 403)
        enrolled_medic.connect(client, SIM)
        assert statuses() == (403, 403)
        enrolled_medic.connect(client, PRIMARY)
        assert statuses() == (200, 404)
        assert client.get(routes[0]).json()["finds"] == []
        assert client.post(f"/api/auth/robots/{PRIMARY}/disconnect").is_success
        assert statuses() == (403, 403)


@pytest.mark.parametrize("revoke", ["disconnect", "logout"])
def test_active_station_walk_stops_on_revocation_without_another_message(enrolled_medic, tmp_path, revoke):
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (app, client, link):
        # An in-memory floor, stationary test phone and recording link exercise the real follower.
        walk = app.state.walk
        walk.floor, walk.source, walk.rules = room(), Phone(walk.clock), WalkRules(allowed=True)
        enrolled_medic.login(client)
        enrolled_medic.connect(client, PRIMARY)
        plan = client.post("/api/walk/plan", json={"x": 2, "y": 1})
        assert plan.is_success
        with client.websocket_connect(SOCKET + "/ws/walk") as ws:
            assert ws.receive_json()["t"] == "walk"
            ws.send_json({"t": "go", "id": plan.json()["walk"]["plan"]["id"]})
            assert link.command_received.wait(2)
            path = "/api/auth/logout" if revoke == "logout" else f"/api/auth/robots/{PRIMARY}/disconnect"
            assert client.post(path).is_success
            with pytest.raises(WebSocketDisconnect) as closed:
                for _ in range(10):
                    assert ws.receive_json()["t"] == "walk"
            assert closed.value.code == 4403
            assert link.stopped.wait(2)
        denied_socket(client, "/ws/walk")
        assert link.commands[-1] == (0, 0, 0)


def test_login_and_robot_gate_cover_native_and_fleet_entry_points(
    enrolled_medic, tmp_path
):
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (app, client, link):
        for path in ("/", "/workspace", "/console", "/static/index.html"):
            r = client.get(path, headers={"Accept": "text/html"})
            assert r.status_code == 303 and r.headers["location"] == "/login"
        for path in ("/api/status", "/api/fleet", "/static/app.js"):
            assert client.get(path).status_code == 401
        assert client.post("/whep").status_code == 401
        assert client.get("/login").status_code == 200
        assert client.get("/static/fleet-login.js").status_code == 200
        assert client.get("/static/fleet-login.css").status_code == 200
        denied_socket(client, "/ws/drive")
        enrolled_medic.login(client)
        assert {s["robot_id"] for s in client.get("/api/fleet").json()["sites"]} == set(
            SITES
        )
        assert client.get("/console").status_code == 403
        assert client.post("/api/stand-sit").status_code == 403
        enrolled_medic.connect(client, SIM)
        denied_socket(client, "/ws/drive")
        denied_socket(client, f"/ws/fleet/{WRONG}/drive")
        assert client.post("/whep").status_code == 403
        assert client.post(f"/api/fleet/{WRONG}/stop").status_code == 403
        with client.websocket_connect(f"{SOCKET}/ws/fleet/{SIM}/drive") as ws:
            assert ws.receive_json()["t"] == "hello"
            with client.websocket_connect(f"{SOCKET}/ws/fleet/{SIM}/drive") as second:
                with pytest.raises(WebSocketDisconnect) as busy:
                    second.receive_json()
                assert busy.value.code == 4409
            ws.send_json({"t": "cmd", "vx": 1, "vy": 0, "yaw": 0})
            # A rejected subsequent message provides a round-trip barrier.
            ws.send_json({"t": "unknown"})
            assert ws.receive_json()["t"] == "rejected"
            assert app.state.fleet.drivers[SIM].moving
        assert link.commands == []
        # A closed simulator transport stops movement. Only explicit release revokes its grant.
        with client.websocket_connect(f"{SOCKET}/ws/fleet/{SIM}/drive") as resumed:
            assert resumed.receive_json()["t"] == "hello"
        assert client.post(f"/api/auth/robots/{SIM}/disconnect").is_success
        denied_socket(client, f"/ws/fleet/{SIM}/drive")


@pytest.mark.parametrize("revoke", ["disconnect", "logout"])
def test_revoking_control_stops_an_open_native_drive_socket(
    enrolled_medic, tmp_path, revoke
):
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (_app, client, link):
        enrolled_medic.login(client)
        enrolled_medic.connect(client, PRIMARY)
        with client.websocket_connect(SOCKET + "/ws/drive") as ws:
            assert ws.receive_json()["t"] == "hello"
            ws.send_json({"t": "cmd", "vx": 0.4, "vy": 0, "yaw": 0})
            assert link.command_received.wait(1)
            endpoint = (
                "/api/auth/logout"
                if revoke == "logout"
                else f"/api/auth/robots/{PRIMARY}/disconnect"
            )
            assert client.post(endpoint).status_code == 200
            # This is well before the test's ten-second dead-man timeout.
            assert link.stopped.wait(2)
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4403
        denied_socket(client, "/ws/drive")
        assert link.commands == [(0.4, 0, 0), (0, 0, 0)]


def test_research_then_brief_uses_live_events_and_keeps_typed_history(
    enrolled_medic, tmp_path, monkeypatch
):
    source = {
        "id": "S1",
        "title": "Official park map",
        "url": "https://example.org/park",
        "snippet": "The visitor centre is next to the gate.",
        "kind": "possible visitor map",
    }
    observation = "The test participant reports a closed gate."

    lookups = []

    async def search(venue, *, public_pin):
        assert venue == SITES[SIM].location
        assert public_pin == (round(SITES[SIM].latitude, 3), round(SITES[SIM].longitude, 3))
        count = len(lookups) + 1
        row = {**source, "title": f"Park update {count}"}
        lookups.append(row)
        if count == 4:
            raise fleet_partners.PartnerError(503, "Live research unavailable")
        return {"sources": [row], "venue": venue, "retrieved_at": f"2026-11-29T10:00:0{count}+00:00"}

    async def generate(venue, observations, sources, *, image_jpeg=None, mission_context):
        assert (
            venue == SITES[SIM].location and sources == [lookups[-1]] and image_jpeg is None
        )
        assert len(observations) <= 12 and observation in observations
        assert mission_context["A1"]["counts"]["drive_commanded"] == 15
        assert mission_context["A10"]["researched_at"].endswith(f"0{len(lookups)}+00:00")
        assert "A6" in mission_context
        return {
            "summary": "Verify the gate.",
            "unknowns": ["Current access"],
            "source_ids": ["S1"],
        }

    monkeypatch.setattr(fleet_partners, "search_venue", search)
    monkeypatch.setattr(fleet_partners, "logistics_brief", generate)
    db = tmp_path / "events.sqlite"
    with assembled(enrolled_medic, db) as (_app, client, _link):
        enrolled_medic.login(client)
        enrolled_medic.connect(client, SIM)
        assert client.post(f"/api/fleet/{SIM}/research").json()["sources"] == [lookups[0]]
        with client.websocket_connect(f"{SOCKET}/ws/fleet/{SIM}/drive") as ws:
            assert ws.receive_json()["t"] == "hello"
            for _ in range(15):
                ws.send_json({"t": "cmd", "vx": 0.25, "vy": 0, "yaw": -0.5})
            ws.send_json({"t": "unknown"})
            assert ws.receive_json()["t"] == "rejected"
            endpoint = f"/api/fleet/{SIM}/brief"
            assert (
                client.post(endpoint, json={"observation": observation}).status_code
                == 400
            )
            r = client.post(
                endpoint, json={"observation": observation, "drill_consent": True}
            )
            assert r.status_code == 200 and r.json()["source_ids"] == ["S1"]
            assert r.headers["cache-control"] == "no-store"
            assert (
                client.get(f"/api/fleet/{SIM}/overview").json()["approved_handoff"]
                is None
            )
            accepted = client.post(
                endpoint + "/approve", json={"draft_id": r.json()["draft_id"]}
            )
            assert accepted.status_code == 200
            assert accepted.json()["sources"][0]["title"] == "Park update 2"
            assert accepted.json()["researched_at"] == r.json()["researched_at"]
            other = client.post(endpoint, json={"drill_consent": True, "observation": observation})
            assert other.is_success
            assert other.json()["sources"][0]["title"] == "Park update 3"
            assert other.json()["researched_at"] != r.json()["researched_at"]
            failed = client.post(endpoint, json={"drill_consent": True})
            assert failed.status_code == 503 and "draft_id" not in failed.json()
        overview = client.get(f"/api/fleet/{SIM}/overview").json()
        mission_id = overview["mission_id"]
        assert overview["research"] is None
        assert overview["approved_handoff"]["sources"][0]["url"] == source["url"]

    # Reopen the spool after application shutdown. Commands remain numeric, scoped and free of text.
    with sqlite3.connect(db) as con:
        events = [
            json.loads(row[0])
            for row in con.execute(
                "SELECT body FROM events WHERE mission_id=? ORDER BY row_num",
                (mission_id,),
            )
        ]
    commands = [e for e in events if e["kind"] == "drive_commanded"]
    assert len(commands) == 15
    assert all(
        e["robot_id"] == SIM and (e["vx"], e["vy"], e["yaw"]) == (0.25, 0.0, -0.5)
        for e in commands
    )
    assert {
        "reference_requested",
        "reference_returned",
        "handoff_ready",
        "simulated_position",
    } <= {e["kind"] for e in events}
    reviewed = next(e for e in events if e["kind"] == "handoff_reviewed")
    correlated = [e for e in events if e["correlation_id"] == reviewed["correlation_id"]]
    assert [e["kind"] for e in correlated] == [
        "handoff_requested", "reference_requested", "reference_returned",
        "handoff_generation_started", "handoff_ready", "handoff_reviewed",
    ]
    assert all(e["duration_ms"] is not None for e in correlated if e["kind"] in {"reference_returned", "handoff_ready"})
    failed_id = next(e["correlation_id"] for e in events if e["kind"] == "provider_error")
    assert [e["kind"] for e in events if e["correlation_id"] == failed_id] == [
        "handoff_requested", "reference_requested", "provider_error",
    ]
    assert observation not in json.dumps(events)


def test_live_camera_ends_with_its_own_grant(enrolled_medic, tmp_path, monkeypatch):
    closed = Event()

    async def signal_media(method, session, body, headers):
        if method == "POST":
            return httpx.Response(
                201,
                content=b"description",
                headers={"Location": "/cam/whep/demo-reader"},
            )
        assert method == "DELETE" and session == "demo-reader"
        closed.set()
        return httpx.Response(204)

    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (app, client, _):
        monkeypatch.setattr(app.state.fleet.video, "whep", signal_media)
        enrolled_medic.login(client)
        enrolled_medic.connect(client, PRIMARY)
        session = client.post("/whep")
        assert (
            session.status_code == 201
            and session.headers["Location"] == "/whep/demo-reader"
        )
        assert client.post(f"/api/auth/robots/{PRIMARY}/disconnect").is_success
        assert client.patch("/whep/demo-reader").status_code == 403
        assert closed.wait(timeout=2)
        enrolled_medic.connect(client, PRIMARY)
        assert client.patch("/whep/demo-reader").status_code == 404


def test_station_measurement_and_trial_history_use_independent_credentials(
    enrolled_medic, tmp_path, monkeypatch
):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("MEDBOT_STATION_POSE_TOKEN", token)
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (app, client, _):
        mission = app.state.fleet.missions[PRIMARY]
        headers = {"authorization": "Bearer " + token}
        assert client.get("/api/fleet", headers=headers).status_code == 401
        sample = {
            "mission_id": mission,
            "frame": "gateway",
            "measured_at": datetime.now(UTC).isoformat(),
            "x": 2.5,
            "y": 3,
            "z": 0,
        }
        assert (
            client.post(
                "/api/station/cerber/pose", headers=headers, json=sample
            ).status_code
            == 202
        )
        enrolled_medic.login(client)
        overview = client.get("/api/fleet/cerber/overview").json()
        assert overview["pose"] is None and overview["station_pose"]["x"] == 2.5
        event = next(
            row for row in overview["events"] if row["kind"] == "position_observed"
        )
        assert event["x"] is None and event["source"] == "station_pose"
        trials = client.get("/api/fleet/cerber/trials").json()["trials"]
        assert [row["mission_id"] for row in trials] == [mission] and trials[0][
            "current"
        ]
        assert client.get("/static/index.html").status_code == 403


def test_verified_simulator_has_no_operator_voice_command_routes(enrolled_medic, tmp_path):
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (_app, client, _link):
        enrolled_medic.login(client)
        enrolled_medic.connect(client, SIM)
        for method, route in (
            ("GET", "access"),
            ("POST", "intent"),
            ("POST", "workspace-transcribe"),
            ("POST", "transcribe"),
            ("POST", "speak"),
        ):
            path = f"/api/fleet/{SIM}/voice/{route}"
            assert client.request(method, path).status_code == 404, path


def test_native_exercise_panel_separates_observation_from_control(enrolled_medic, tmp_path):
    def receive_message(ws, kinds):
        for _ in range(25):
            frame = ws.receive_json()
            if frame["t"] in kinds:
                return frame
        pytest.fail(f"Expected twin message from {kinds}")

    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (_app, client, link):
        for path in ("/panel", "/api/twin/state", "/api/map", "/api/pose", "/api/incidents", "/api/events"):
            assert client.get(path).status_code == 401
        denied_socket(client, "/ws/twin")
        enrolled_medic.login(client)
        for path in ("/api/twin/state", "/api/map", "/api/pose"):
            assert client.get(path).status_code == 200
        assert client.get("/panel").status_code == 403
        for path in ("/api/incidents", "/api/events", "/api/links", "/api/search", "/api/voice", "/voice/operator/transcript"):
            assert client.get(path).status_code == 403
        assert client.post("/api/incidents", json={"type": "note", "x": 1, "y": 1}).status_code == 403
        with client.websocket_connect(SOCKET + "/ws/twin") as observer:
            assert observer.receive_json()["t"] == "hello"
            assert observer.receive_json()["t"] == "state"
            for path in ("/api/twin/goto", "/api/twin/teleport", "/api/twin/stop", "/api/pose/alignment"):
                assert client.post(path, json={"x": 1, "y": 1}).status_code == 403
            enrolled_medic.connect(client, SIM)
            assert client.get("/panel").status_code == 403
            assert "/static/panel/site.js" in client.get("/panel", params={"site": SIM}).text
            observer.send_json({"t": "goto", "id": 5, "x": 1, "y": 1})
            frame = receive_message(observer, {"rejected"})
            assert frame["t"] == "rejected" and frame["reason"] == "verify_robot"
            enrolled_medic.connect(client, PRIMARY)
            page = client.get("/panel").text
            assert "/static/panel/main.js" in page
            assert client.post("/api/twin/stop").json()["t"] == "stopped"
            observer.send_json({"t": "goto", "id": 6, "x": 1, "y": 1})
            frame = receive_message(observer, {"path", "rejected"})
            assert frame["id"] == 6 and frame["reason"] == "no_map"
            assert client.post("/api/auth/logout").is_success
            with pytest.raises(WebSocketDisconnect) as closed:
                receive_message(observer, set())
            assert closed.value.code == 4403
        assert link.commands == []


def test_location_research_follows_moving_station_fix_and_stores_coarse_provenance(
    enrolled_medic, tmp_path, monkeypatch
):
    from medbot.fleet_pose import GPS_PATH

    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("MEDBOT_STATION_POSE_TOKEN", token)
    searches = []

    async def search(venue, *, city="Berlin", public_pin):
        searches.append((venue, city, public_pin))
        return {
            "venue": venue,
            "sources": [
                {
                    "id": "S1",
                    "url": "https://example.org/public-visit",
                    "title": "Visitor information",
                    "category": "maps",
                    "snippet": "Please check with the public reception desk.",
                },
            ],
        }

    monkeypatch.setattr(fleet_partners, "search_venue", search)
    db = tmp_path / "gps-research.sqlite"
    endpoint = f"/api/fleet/{PRIMARY}/research"
    with assembled(enrolled_medic, db) as (app, client, link):
        assert client.post(endpoint).status_code == 401 and not searches
        enrolled_medic.login(client)
        fleet = app.state.fleet
        mission = fleet.missions[PRIMARY]
        assert client.post(endpoint).status_code == 422 and not searches
        context = client.get(f"/api/fleet/{PRIMARY}/overview").json()["location_context"]
        assert context["origin"] == "unknown" and context["latitude"] is None

        # Independent protected station messages move the fix between two public sites.
        for robot_id in (SIM, WRONG):
            site = SITES[robot_id]
            fix = {
                "mission_id": mission,
                "measured_at": datetime.now(UTC).isoformat(),
                "latitude": site.latitude + 0.00010,
                "longitude": site.longitude + 0.00001,
                "accuracy_m": 8.5,
            }
            assert (
                client.post(
                    GPS_PATH, headers={"Authorization": f"Bearer {token}"}, json=fix
                ).status_code
                == 202
            )
            research = client.post(endpoint)
            assert research.status_code == 200, research.text
            payload = research.json()
            location = payload["location_context"]
            safe_pin = (round(fix["latitude"], 3), round(fix["longitude"], 3))
            assert searches[-1] == (site.location, "Berlin", safe_pin)
            assert (
                location["origin"] == "station_gps"
                and location["venue"] == site.location
            )
            assert location["distance_m"] == 11 and location["accuracy_m"] == 8.5
            assert (location["latitude"], location["longitude"]) == safe_pin
            assert location["source_url"] == site.public()["coordinate_source"]
            assert payload["summary"]["source_ids"] == ["S1"]
            assert research.headers["cache-control"] == "no-store"
            assert client.get(f"/api/fleet/{PRIMARY}/overview").json()["research"] is None
            with sqlite3.connect(db) as conn:
                evidence = FleetRecorder.venue_research_at_finish(
                    conn, mission, PRIMARY
                )
                assert evidence["R0"]["summary"] == payload["summary"]
                assert evidence["R1"]["lookup_source_id"] == "S1"
                assert evidence["R1"]["url"] == "https://example.org/public-visit"
                assert evidence["R0"]["location"]["observed_at"] == fix["measured_at"]
                assert evidence["R0"]["location"]["latitude"] == safe_pin[0]
                assert (
                    evidence["R0"]["location"]["source_url"] == location["source_url"]
                )
                assert (
                    FleetRecorder.venue_research_at_finish(conn, mission, SIM)["R0"][
                        "status"
                    ]
                    == "no_saved_lookup"
                )
        assert not link.commands


def test_manual_research_uses_only_coordinates_and_keeps_previous_evidence_on_failure(
    enrolled_medic, tmp_path, monkeypatch
):
    calls = []
    candidates = [
        {"title": "Museum courtyard", "pageid": 81, "lat": 40.0002, "lon": 10.0002}
    ]

    async def nearby(lat, lon):
        assert (lat, lon) == (40, 10)
        return candidates

    async def search(venue, *, public_pin, city):
        calls.append((venue, public_pin, city))
        return {"venue": venue, "sources": []}

    monkeypatch.setattr(fleet_geography, "_nearby", nearby)
    monkeypatch.setattr(fleet_partners, "search_venue", search)
    fix = {"latitude": 40.00017, "longitude": 10.00013}
    db = tmp_path / "manual-research.sqlite"
    with assembled(enrolled_medic, db) as (app, client, link):
        enrolled_medic.login(client)
        endpoint = f"/api/fleet/{SIM}/research"
        assert (
            client.post(endpoint, json={**fix, "venue": "Example Campus"}).status_code
            == 422
        )
        assert not calls
        response = client.post(endpoint, json=fix)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert calls == [("Museum courtyard", (40, 10), "")]
        place = payload["location_context"]
        assert place["origin"] == "manual_pin" and place["method"] == "nearby_landmark"
        assert place["city"] is None and place["confidence"] == "research_lead"
        candidates.append(
            {"title": "Another museum", "pageid": 82, "lat": 40.00025, "lon": 10.0002}
        )
        ambiguous = client.post(endpoint, json=fix)
        assert (
            ambiguous.status_code == 422
            and "Another museum" in ambiguous.json()["detail"]
        )
        candidates.clear()
        assert client.post(endpoint, json=fix).status_code == 422

        async def offline(*_coords):
            raise httpx.ConnectError("offline")

        monkeypatch.setattr(fleet_geography, "_nearby", offline)
        assert client.post(endpoint, json=fix).status_code == 503
        assert len(calls) == 1 and not link.commands
        assert client.get(f"/api/fleet/{SIM}/overview").json()["research"] is None
        with sqlite3.connect(db) as conn:
            stored = FleetRecorder.venue_research_at_finish(
                conn, app.state.fleet.missions[SIM], SIM
            )["R0"]
        assert stored["location"]["confidence"] == "research_lead"
        assert stored["location"]["source_url"] == "https://en.wikipedia.org/?curid=81"
        assert (
            stored["summary"] == payload["summary"]
            and stored["summary"]["source_ids"] == []
        )


def test_live_venue_lookup_does_not_depend_on_retrospective_storage(enrolled_medic, tmp_path, monkeypatch):
    searches = []

    async def lookup(pin):
        searches.append(pin["origin"])
        return {
            "venue": "Example venue",
            "retrieved_at": f"2026-11-29T12:00:0{len(searches)}Z",
            "sources": [{"id": "S1", "url": "https://example.org/venue", "title": f"Live {len(searches)}"}],
        }

    async def unavailable(*args):
        raise sqlite3.OperationalError("unavailable")

    monkeypatch.setattr(fleet_partners, "research_location", lookup)
    with assembled(enrolled_medic, tmp_path / "mission.sqlite") as (app, client, _):
        monkeypatch.setattr(app.state.fleet.recorder, "save_venue_research", unavailable)
        enrolled_medic.login(client)
        for index in (1, 2):
            reply = client.post(f"/api/fleet/{SIM}/research")
            assert reply.is_success
            assert reply.json()["sources"][0]["title"] == f"Live {index}"
            assert reply.json()["archive_status"] == "unavailable"
            assert client.get(f"/api/fleet/{SIM}/overview").json()["research"] is None
        assert len(searches) == 2


def test_operator_device_location_is_fresh_scoped_and_distinct_from_a_station_fix(enrolled_medic, tmp_path, monkeypatch):
    from medbot.fleet_sites import DELTA

    queries = []

    async def search(venue, *, public_pin):
        queries.append((venue, public_pin))
        return {"venue": venue, "sources": []}

    monkeypatch.setattr(fleet_partners, "search_venue", search)
    fix = {"origin": "device_gps", "latitude": DELTA.latitude, "longitude": DELTA.longitude,
           "accuracy_m": 8.5, "observed_ms": round(datetime.now(UTC).timestamp() * 1000)}
    with assembled(enrolled_medic, tmp_path / "events.sqlite") as (_app, client, link):
        enrolled_medic.login(client)
        endpoint = "/api/fleet/cerber/research"
        for bad in ({"accuracy_m": 500}, {"observed_ms": fix["observed_ms"] - 130_000},
                    {"observed_ms": fix["observed_ms"] + 15_000}, {"origin": "station_gps"}):
            assert client.post(endpoint, json={**fix, **bad}).status_code == 422
        result = client.post(endpoint, json=fix)
        assert result.status_code == 200, result.text
        loc = result.json()["location_context"]
        assert loc["origin"] == "device_gps" and loc["accuracy_m"] == 8.5 and loc["observed_at"]
        assert (loc["latitude"], loc["longitude"]) == (52.480, 13.439)
        assert queries == [(DELTA.venue, (52.480, 13.439))]
        assert client.get("/api/fleet/cerber/overview").json()["location_context"]["origin"] == "unknown"
        assert not link.commands
