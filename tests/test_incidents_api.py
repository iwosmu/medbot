"""The routes of CONTRACTS.md §5: incidents, the mission log, the export, the wifi reading, behind the guard."""

import json
import re
import time

import pytest
from medic_gateway import create_enrolled_app, medic_client

from medbot.incidents.folder import NO_MAP
from medbot.incidents.store import FILE
from medbot.lite3 import FullStick, Lite3Link

BASE = "http://127.0.0.1:8000"
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def app(data_dir):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False)  # the discard port: nothing is sent anyway
    return create_enrolled_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, data_dir=data_dir)


@pytest.fixture
def client(tmp_path):
    with medic_client(app(tmp_path / "missions"), base_url=BASE, control=True) as c:
        yield c


def post(client, **body) -> dict:
    r = client.post("/api/incidents", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def events(client) -> list[dict]:
    return client.get("/api/events?after=0&limit=1000").json()["events"]


def test_the_types():
    with medic_client(app(None), base_url=BASE, control=True) as c:
        types = c.get("/api/incident-types").json()
    assert [(t["type"], t["label"], t["plural"]) for t in types] == [
        ("fire", "Fire", "Fires"), ("casualty", "Injured person", "Injured people"), ("hazard", "Hazard", "Hazards"),
        ("blocked", "Blocked path", "Blocked paths"), ("access_point", "Access point", "Access points"), ("note", "Note", "Notes"),
        ("sim_person", "Person (simulation)", "People (simulation)"),  # for the simulated search: docs/search.md
    ]  # fmt: skip


def test_create_list_update_delete(client):
    assert client.get("/api/incidents").json() == {"incidents": []}
    fire = post(client, type="fire", x=3.2, y=-1.5)
    assert fire == {
        "id": fire["id"], "type": "fire", "name": "Fire 1", "note": "", "x": 3.2, "y": -1.5, "z": 0,
        "status": "open", "outcome": "", "created_at": fire["created_at"], "updated_at": fire["created_at"],
    }  # fmt: skip
    assert TS.fullmatch(fire["created_at"]) and re.fullmatch(r"[a-z0-9]{4}", fire["id"])
    assert post(client, type="fire", x=1, y=1)["name"] == "Fire 2"  # names count up for each type
    person = post(client, type="casualty", x=0, y=0, z=0.3, name="  Man   by the\ndoor ", note=" awake ")
    assert (person["name"], person["note"], person["z"]) == ("Man by the door", "awake", 0.3)  # a name is one line
    assert post(client, type="casualty", x=0, y=0, name="")["name"] == "Injured person 1"  # an empty name is no name
    assert [i["name"] for i in client.get("/api/incidents").json()["incidents"]] == ["Fire 1", "Fire 2", "Man by the door", "Injured person 1"]

    r = client.patch(f"/api/incidents/{fire['id']}", json={"status": "resolved", "outcome": "put out", "x": 3, "name": "Kitchen fire"})
    assert r.status_code == 200
    changed = r.json()
    assert changed == fire | {"status": "resolved", "outcome": "put out", "x": 3.0, "name": "Kitchen fire", "updated_at": changed["updated_at"]}
    assert client.get("/api/incidents").json()["incidents"][0] == changed
    for field, value in (("type", "hazard"), ("note", "by the stove"), ("y", 2.5), ("z", 1), ("status", "false_alarm")):
        assert client.patch(f"/api/incidents/{fire['id']}", json={field: value}).json()[field] == value
    assert client.patch(f"/api/incidents/{fire['id']}", json={}).status_code == 200  # nothing to change is not a mistake

    r = client.delete(f"/api/incidents/{fire['id']}")
    assert r.status_code == 204 and r.content == b""
    assert fire["id"] not in [i["id"] for i in client.get("/api/incidents").json()["incidents"]]
    # What is gone, or never was: 404 with a plain reason.
    for r in (client.delete(f"/api/incidents/{fire['id']}"), client.patch(f"/api/incidents/{fire['id']}", json={"note": "x"}), client.delete("/api/incidents/k3f9")):
        assert r.status_code == 404 and r.json() == {"detail": "no such incident"}


LONG = "n" * 81
WRONG = [
    ({"type": "flood", "x": 0, "y": 0}, "'type' must be one of fire, casualty, hazard, blocked, access_point, note"),
    ({"type": 3, "x": 0, "y": 0}, "'type' must be one of"),
    ({"type": ["fire"], "x": 0, "y": 0}, "'type' must be one of"),
    ({"type": "fire", "x": "3.2", "y": 0}, "'x' must be a number, in metres"),
    ({"type": "fire", "x": 0, "y": None}, "'y' must be a number, in metres"),
    ({"type": "fire", "x": True, "y": 0}, "'x' must be a number, in metres"),
    ({"type": "fire", "x": 0, "y": 0, "z": [1]}, "'z' must be a number, in metres"),
    ({"type": "fire", "x": 1e9, "y": 0}, "'x' must be a number, in metres"),
    ({"type": "fire", "x": 0, "y": 0, "name": LONG}, "'name' must be at most 80 characters"),
    ({"type": "fire", "x": 0, "y": 0, "name": 7}, "'name' must be text"),
    ({"type": "fire", "x": 0, "y": 0, "note": "n" * 2001}, "'note' must be at most 2000 characters"),
    ({"type": "fire", "x": 0, "y": 0, "note": {"a": 1}}, "'note' must be text"),
    ({"type": "fire", "y": 0}, "'x' is missing"),
    ({"x": 0, "y": 0}, "'type' is missing"),
    ({}, "'type' is missing"),
    ({"type": "fire", "x": 0, "y": 0, "status": "confirmed"}, "unknown field 'status'; the fields are type, x, y, z, name, note"),
    ({"type": "fire", "x": 0, "y": 0, "colour": "red"}, "unknown field 'colour'"),
]
WRONG_CHANGE = [
    ({"status": "done"}, "'status' must be one of open, confirmed, resolved, false_alarm"),
    ({"status": 1}, "'status' must be one of"),
    ({"type": "flood"}, "'type' must be one of"),
    ({"x": "left"}, "'x' must be a number, in metres"),
    ({"name": LONG}, "'name' must be at most 80 characters"),
    ({"name": "   "}, "'name' cannot be empty"),
    ({"outcome": 5}, "'outcome' must be text"),
    ({"outcome": "o" * 2001}, "'outcome' must be at most 2000 characters"),
    ({"id": "aaaa"}, "unknown field 'id'; the fields are name, type, note, x, y, z, status, outcome"),
    ({"created_at": "2026-01-01T00:00:00Z"}, "unknown field 'created_at'"),
]


def test_a_wrong_request_gets_422_and_a_plain_reason(client):
    fire = post(client, type="fire", x=1, y=2)
    before = events(client)
    for body, says in WRONG:
        r = client.post("/api/incidents", json=body)
        assert r.status_code == 422 and says in r.json()["detail"], (body, r.text)
    for body, says in WRONG_CHANGE:
        r = client.patch(f"/api/incidents/{fire['id']}", json=body)
        assert r.status_code == 422 and says in r.json()["detail"], (body, r.text)
    # A name of 80 characters is fine; the 81st is not. Spaces around it do not count.
    assert post(client, type="note", x=0, y=0, name=" " + "n" * 80 + " ")["name"] == "n" * 80
    # Not JSON, not an object, NaN (Python reads it, JSON does not have it), too large.
    for raw, says in ((b"{type: fire}", "the body must be JSON"), (b"", "the body must be JSON"), (b"\xff\xfe", "the body must be JSON"), (b'["fire", 0, 0]', "the body must be a JSON object"), (b'{"type": "fire", "x": NaN, "y": 0}', "'x' must be a number"), (b'{"type": "fire", "x": 0, "y": -Infinity}', "'y' must be a number"),
                      # A whole number of 400 digits: a number to JSON, too large for a float. It was a 500.
                      (b'{"type": "fire", "x": 1' + b"0" * 400 + b', "y": 0}', "'x' must be a number"), (b'{"type": "fire", "x": 0, "y": 0, "z": -1' + b"0" * 400 + b"}", "'z' must be a number")):
        for r in (client.post("/api/incidents", content=raw), client.patch(f"/api/incidents/{fire['id']}", content=raw.replace(b'"type": "fire", ', b""))):
            assert r.status_code == 422 and says in r.json()["detail"], (raw, r.text)
    r = client.post("/api/incidents", content=b'{"type": "fire", "x": 0, "y": 0, "note": "' + b"n" * 20_000 + b'"}')
    assert r.status_code == 413 and "larger than 16384 bytes" in r.json()["detail"]
    # None of it changed anything but the one note.
    assert [i["name"] for i in client.get("/api/incidents").json()["incidents"]] == ["Fire 1", "n" * 80]
    assert len(events(client)) == len(before) + 1


def test_a_second_access_point_moves_the_first(tmp_path):
    made = app(tmp_path)
    ctx = made.state.panel
    with medic_client(made, base_url=BASE, control=True) as client:
        assert ctx.access_point() is None
        first = post(client, type="access_point", x=1.5, y=-2)
        assert first["name"] == "Access point 1" and ctx.access_point() == (1.5, -2.0)
        second = post(client, type="access_point", x=4, y=0.25)
        assert second["id"] == first["id"] and (second["x"], second["y"]) == (4, 0.25)
        assert [i["id"] for i in client.get("/api/incidents").json()["incidents"]] == [first["id"]]
        assert ctx.access_point() == (4.0, 0.25)  # where the twin's signal model starts from
        moved = events(client)[-1]
        assert moved["kind"] == "incident.updated" and moved["data"]["changed"] == {"x": 4.0, "y": 0.25} and moved["data"]["was"] == {"x": 1.5, "y": -2.0}
        # Dragging it is a PATCH, and the twin sees that too.
        client.patch(f"/api/incidents/{first['id']}", json={"x": 0, "y": 0})
        assert ctx.access_point() == (0.0, 0.0)
        # Another incident cannot be turned into a second one.
        fire = post(client, type="fire", x=0, y=0)
        r = client.patch(f"/api/incidents/{fire['id']}", json={"type": "access_point"})
        assert r.status_code == 409 and r.json() == {"detail": "there is already an access point: move that one"}
        assert client.delete(f"/api/incidents/{first['id']}").status_code == 204
        assert ctx.access_point() is None


def test_the_events_have_rising_seq_and_say_what_changed(tmp_path):
    made = app(tmp_path)
    with medic_client(made, base_url=BASE, control=True) as client:
        fire = post(client, type="fire", x=3.2, y=-1.5)
        client.patch(f"/api/incidents/{fire['id']}", json={"status": "confirmed", "note": "kitchen"})
        client.patch(f"/api/incidents/{fire['id']}", json={"status": "confirmed"})  # nothing changed: no event
        # The twin's events come through ctx.emit, which gives nothing back.
        assert made.state.panel.emit("twin.goto", {"x": 1.0, "y": 2.0, "snapped": False}) is None
        client.delete(f"/api/incidents/{fire['id']}")
        log = events(client)
        assert [e["seq"] for e in log] == [1, 2, 3, 4, 5]
        assert [e["kind"] for e in log] == ["mission.started", "incident.created", "incident.updated", "twin.goto", "incident.deleted"]
        assert all(set(e) == {"seq", "ts", "kind", "data"} and TS.fullmatch(e["ts"]) for e in log)
        assert log[0]["data"] == {"map": None, "incidents": 0}
        assert log[1]["data"] == fire and log[1]["ts"] == fire["created_at"]
        assert log[2]["data"] == {"id": fire["id"], "type": "fire", "name": "Fire 1", "changed": {"status": "confirmed", "note": "kitchen"}, "was": {"status": "open", "note": ""}}
        assert log[3]["data"] == {"x": 1.0, "y": 2.0, "snapped": False}
        assert log[4]["data"]["id"] == fire["id"] and log[4]["data"]["status"] == "confirmed"
        # What the twin sends wrong is not written, and the twin's ticker does not die of it.
        assert made.state.panel.emit("twin.goto", {"x": float("nan")}) is None
        assert made.state.panel.emit("twin.goto", {"at": object()}) is None
        assert client.get("/api/events").json()["last"] == 5


def test_events_after_and_limit(tmp_path):
    made = app(tmp_path)
    with medic_client(made, base_url=BASE, control=True) as client:
        for i in range(6):
            made.state.panel.emit("twin.goto", {"i": i})  # with mission.started: seq 1 to 7
        assert client.get("/api/events").json() == {"events": events(client), "last": 7}
        r = client.get("/api/events?after=2&limit=3").json()  # the oldest three after 2; last is the whole log's
        assert [e["seq"] for e in r["events"]] == [3, 4, 5] and r["last"] == 7
        assert [e["seq"] for e in client.get("/api/events?after=5").json()["events"]] == [6, 7]
        assert client.get("/api/events?after=7&limit=200").json() == {"events": [], "last": 7}
        assert client.get("/api/events?after=700").json() == {"events": [], "last": 7}
        # As the page pulls it: again and again until it has reached 'last'.
        seen, after = [], 0
        while True:
            r = client.get(f"/api/events?after={after}&limit=2").json()
            seen += [e["seq"] for e in r["events"]]
            after = seen[-1]
            if after >= r["last"]:
                break
        assert seen == [1, 2, 3, 4, 5, 6, 7]
        for query, says in (("after=-1", "'after' must be a whole number, 0 or more"), ("after=two", "'after' must be"), ("after=1.5", "'after' must be"), ("limit=0", "'limit' must be a whole number from 1 to 1000"), ("limit=1001", "'limit' must be"), ("limit=many", "'limit' must be")):
            r = client.get("/api/events?" + query)
            assert r.status_code == 422 and says in r.json()["detail"], query


def test_a_restart_keeps_everything(tmp_path):
    with medic_client(app(tmp_path), base_url=BASE, control=True) as client:
        fire = post(client, type="fire", x=3.2, y=-1.5)
        gone = post(client, type="fire", x=0, y=0)
        post(client, type="access_point", x=1, y=1)
        client.patch(f"/api/incidents/{fire['id']}", json={"status": "resolved", "outcome": "put out"})
        client.delete(f"/api/incidents/{gone['id']}")
        incidents, log = client.get("/api/incidents").json(), events(client)
    made = app(tmp_path)  # the server starts again on the same folder
    assert made.state.panel.access_point() == (1.0, 1.0)  # there before the first request: the twin may ask at once
    with medic_client(made, base_url=BASE, control=True) as client:
        assert client.get("/api/incidents").json() == incidents
        again = events(client)
        assert again[: len(log)] == log
        # Each start is in the log, with how many incidents it found.
        assert [(e["seq"], e["kind"], e["data"]) for e in again[len(log) :]] == [(len(log) + 1, "mission.started", {"map": None, "incidents": 2})]
        assert [e["kind"] for e in again].count("mission.started") == 2
        assert post(client, type="fire", x=0, y=0)["name"] == "Fire 3"


def test_a_broken_last_line_does_not_stop_the_server(tmp_path):
    with medic_client(app(tmp_path), base_url=BASE, control=True) as client:
        fire = post(client, type="fire", x=1, y=2)
    with open(tmp_path / NO_MAP / FILE, "a") as f:
        f.write('{"seq":3,"ts":"2026-11-28T15:00:03Z","kind":"incident.del')  # the laptop died here
    with medic_client(app(tmp_path), base_url=BASE, control=True) as client:
        assert client.get("/api/incidents").json() == {"incidents": [fire]}
        assert [e["kind"] for e in events(client)] == ["mission.started", "incident.created", "mission.started"]
        post(client, type="hazard", x=0, y=0)
    with medic_client(app(tmp_path), base_url=BASE, control=True) as client:
        assert [i["name"] for i in client.get("/api/incidents").json()["incidents"]] == ["Fire 1", "Hazard 1"]


def test_the_export(client):
    fire = post(client, type="fire", x=3.2, y=-1.5, note="żar")
    client.patch(f"/api/incidents/{fire['id']}", json={"status": "confirmed"})
    gone = post(client, type="note", x=0, y=0)
    client.delete(f"/api/incidents/{gone['id']}")
    r = client.get("/api/events/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    assert re.fullmatch(r'attachment; filename="medbot-mission-\d{8}T\d{6}Z\.json"', r.headers["content-disposition"])
    assert r.headers["cache-control"] == "no-store"
    file = json.loads(r.content)  # a file: it must read without the server
    assert set(file) == {"schema", "exported_at", "last", "about", "incidents", "events"} and '"source": "sim"' in file["about"]
    assert file["schema"] == "medbot.mission/1" and TS.fullmatch(file["exported_at"]) and file["last"] == 5
    # The whole log, not a page of it, and the incidents as they are now.
    assert file["events"] == events(client) and [e["seq"] for e in file["events"]] == [1, 2, 3, 4, 5]
    assert file["incidents"] == client.get("/api/incidents").json()["incidents"] and file["incidents"][0]["note"] == "żar"
    assert "żar".encode() in r.content


def test_the_export_marks_what_the_simulation_wrote(tmp_path):
    """A file taken away must not read as if the robot had walked or its link had been measured."""
    made = app(tmp_path)
    made.state.incidents.append_event("signal.low", {"rssi": -76, "walls": 2, "x": 1.0, "y": 2.0})  # as the twin wrote them until 2026-11-28: no "source"
    made.state.incidents.append_event("twin.stopped", {"reason": "link", "x": 1.0, "y": 2.0})
    made.state.incidents.append_event("battery.low", {"pct": 20.0, "used_wh": 101.4, "source": "sim"})  # as it writes them now
    made.state.incidents.append_event("battery.low", {"pct": 19.0, "source": "measured"})  # one day, from the robot: left as it says
    with medic_client(made, base_url=BASE, control=True) as client:
        post(client, type="fire", x=1, y=2)
        file = json.loads(client.get("/api/events/export").content)
        assert [(e["kind"], e["data"].get("source")) for e in file["events"]] == [
            ("signal.low", "sim"), ("twin.stopped", "sim"), ("battery.low", "sim"), ("battery.low", "measured"), ("mission.started", None), ("incident.created", None),
        ]  # fmt: skip
        # Only the file says it for the old lines: the log itself is never rewritten.
        assert [e["data"].get("source") for e in events(client)] == [None, None, "sim", "measured", None, None]
        assert [e | {"data": {k: v for k, v in e["data"].items() if k != "source"}} for e in file["events"][:2]] == [e for e in events(client)[:2]]
    assert '"source"' not in (tmp_path / NO_MAP / FILE).read_text().splitlines()[0]


def test_every_changing_route_refuses_a_wrong_host_or_origin(client):
    fire = post(client, type="fire", x=1, y=2)
    before = client.get("/api/incidents").json(), events(client)
    changes = [
        ("POST", "/api/incidents", {"type": "fire", "x": 0, "y": 0}),
        ("PATCH", f"/api/incidents/{fire['id']}", {"status": "resolved"}),
        ("DELETE", f"/api/incidents/{fire['id']}", None),
    ]
    for method, path, body in changes:
        for wrong in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Host": "127.0.0.1:9999"}, {"Origin": "http://127.0.0.1:9999"}):
            r = client.request(method, path, json=body, headers=wrong)
            assert r.status_code == 403 and r.json() == {"detail": "wrong host or origin"}, (method, path, wrong)
    # The reads too: the log says where the incidents are.
    for path in ("/api/incident-types", "/api/incidents", "/api/events", "/api/events/export", "/api/wifi"):
        assert client.get(path, headers={"Origin": "https://evil.example"}).status_code == 403, path
        assert client.get(path, headers={"Host": "evil.example"}).status_code == 403, path  # DNS rebinding
        assert client.get(path, headers={"Origin": "http://localhost:8000"}).status_code == 200, path
    # Nothing was changed and nothing was written.
    assert (client.get("/api/incidents").json(), events(client)) == before
    # The same requests from the page itself go through.
    for method, path, body in changes:
        assert client.request(method, path, json=body, headers={"Origin": "http://127.0.0.1:8000"}).status_code in (200, 201, 204)


def test_a_disk_that_refuses(tmp_path):
    made = app(tmp_path)
    with medic_client(made, base_url=BASE, control=True) as client:
        fire = post(client, type="fire", x=1, y=2)
        store = made.state.incidents
        good, store.path = store.path, tmp_path / "gone" / FILE  # no such folder: every write fails
        for r in (client.post("/api/incidents", json={"type": "fire", "x": 0, "y": 0}), client.patch(f"/api/incidents/{fire['id']}", json={"status": "resolved"}), client.delete(f"/api/incidents/{fire['id']}")):
            assert r.status_code == 500 and r.json()["detail"].startswith("the mission log cannot be written"), r.text
        assert made.state.panel.emit("twin.goto", {}) is None  # the twin goes on; the error is in the server's log
        assert client.get("/api/incidents").json() == {"incidents": [fire]}  # the page is not told of a tag that was not kept
        store.path = good
        assert post(client, type="fire", x=0, y=0)["name"] == "Fire 2"


def test_the_wifi_route(tmp_path):
    made = app(tmp_path)
    probe = made.state.wifi
    # A stand-in for macOS. The real probe has its own tests (test_wifi.py).
    probe.ask = lambda: {"rssi": -52, "noise": -90, "ssid_known": True, "on_robot_net": False, "ssid": "never shown"}
    probe.start_delay_s = 0
    with medic_client(made, base_url=BASE, control=True) as client:  # the server's start starts the probe
        deadline = time.monotonic() + 5
        while (wifi := client.get("/api/wifi").json()["wifi"]) is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert wifi == {"rssi": -52, "noise": -90, "ssid_known": True, "on_robot_net": False, "age_s": wifi["age_s"], "source": "measured"}
        assert 0 <= wifi["age_s"] < 5
        thread = probe._thread
        assert thread.is_alive() and thread.daemon
    assert not thread.is_alive()  # and the server's stop stops it
    # No reading is in the mission file: it is the laptop's, not the mission's.
    assert "rssi" not in (tmp_path / NO_MAP / FILE).read_text()


def test_no_wifi_reading_before_the_first_answer(client):
    # A server this short-lived never asks macOS: the probe waits a moment first.
    assert client.get("/api/wifi").json() == {"wifi": None}
