"""Places on the map (medbot/places.py): the file beside the map, the nearest by path, the routes.

A place is information: exits, ways in, AEDs. It never changes what the robot may do.
"""

import json
import math
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app, load_map
from medbot.lite3 import FullStick, Lite3Link
from medbot.places import KINDS, SCHEMA, Places, Routes, places_file

from test_twin_proof import a_map, fill, write_map

BASE = "http://127.0.0.1:8000"
RES = 0.05


def two_rooms() -> dict:
    """8 x 4 m of floor, a wall across it at x = 4 with a door at its top end (y 2.8 to 4.0).

        4.0 +-------------- door --------------+
            |                 |                |
            |    left room    |   right room   |
            |   B .     * P   |   . A          |    P: a person at (3.0, 0.5)
        0.0 +-----------------+----------------+    A: 2.0 m away in a straight line, through the wall
            0                 4                8    B: 2.7 m away, and nothing in between
    """
    cells = np.ones((80, 160), dtype=np.uint8)
    fill(cells, RES, (0.0, 0.0), 3.9, 4.1, 0.0, 2.8, 2)
    return a_map(cells, RES, (0.0, 0.0)) | {"name": "two-rooms"}


@pytest.fixture
def map_file(tmp_path):
    return write_map(tmp_path, two_rooms(), "two-rooms")


def app(map_file=None, data_dir=None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file, data_dir=data_dir)


# --- the file -----------------------------------------------------------------------------


def test_no_file_is_no_places_and_a_change_writes_the_file(map_file):
    places = Places.load(map_file)
    assert places.all() == [] and not places_file(map_file).exists()
    exit_ = places.add("exit", 1.2, 3.4, name="  Main   entrance ")
    aed = places.add("aed", 5.0, 0.5, note="on the wall, by the lift")
    assert (exit_.name, exit_.source, aed.name) == ("Main entrance", "operator", "AED 1")
    data = json.loads(places_file(map_file).read_text())
    assert data["schema"] == SCHEMA == "medbot.places/1"
    assert data["places"][0] == {"id": exit_.id, "kind": "exit", "name": "Main entrance", "x": 1.2, "y": 3.4, "note": "", "source": "operator"}


def test_round_trip_add_update_remove(map_file):
    places = Places.load(map_file)
    a = places.add("exit", 1.0, 2.0)
    b = places.add("first_aid_kit", 3.0, 1.0, source="plan")
    c = places.add("stairs", 6.0, 3.0)
    moved = places.update(a.id, x=1.5, y=2.5, name="Back door")
    places.remove(c.id)
    again = Places.load(map_file)
    assert again.all() == places.all() == [moved, b]
    assert again.get(b.id).source == "plan" and again.of_kind("exit") == [moved] and again.of_kind("exit", "first_aid_kit") == [moved, b]
    with pytest.raises(KeyError):
        places.update(c.id, name="gone")
    with pytest.raises(KeyError):
        places.remove(c.id)


def test_a_name_left_out_is_the_label_and_the_next_free_number(map_file):
    places = Places.load(map_file)
    names = [places.add("exit", 1, 1).name, places.add("exit", 2, 1).name, places.add("aed", 1, 2).name]
    places.update(places.all()[0].id, name="Exit 3")
    assert names == ["Exit 1", "Exit 2", "AED 1"] and places.add("exit", 3, 1).name == "Exit 4"


@pytest.mark.parametrize("bad, words", [
    ({"kind": "door"}, "'kind' must be one of aed"),
    ({"x": float("nan")}, "'x' must be a number"),
    ({"y": True}, "'y' must be a number"),
    ({"x": 1e9}, "'x' must be a number"),
    ({"name": ""}, "'name' cannot be empty"),
    ({"name": "x" * 81}, "at most 80"),
    ({"source": "guess"}, "'source' must be one of operator, plan, scan"),
])  # fmt: skip
def test_a_wrong_field_is_refused_and_nothing_is_written(map_file, bad, words):
    places = Places.load(map_file)
    keep = places.add("exit", 1, 1)
    before = places_file(map_file).read_bytes()
    args = {"kind": "aed", "x": 1.0, "y": 1.0, "name": "AED"} | bad
    if bad != {"name": ""}:  # add() with no name gives one: "AED 1"
        with pytest.raises(ValueError, match=words):
            places.add(**args)
    with pytest.raises(ValueError, match=words):
        places.update(keep.id, **{k: v for k, v in bad.items()})
    assert places_file(map_file).read_bytes() == before and places.all() == [keep]


@pytest.mark.parametrize("content, words", [
    ("{not json", "cannot read the places file"),
    (json.dumps({"schema": "medbot.places/2", "places": []}), "'schema' must be"),
    (json.dumps({"schema": SCHEMA, "places": {}}), "'places' must be a list"),
    (json.dumps({"schema": SCHEMA, "places": [{"id": "a1", "kind": "door", "name": "D", "x": 1, "y": 1}]}), "place 1: 'kind' must be one of"),
    (json.dumps({"schema": SCHEMA, "places": [{"id": "a1", "kind": "exit", "x": 1, "y": 1}]}), "place 1: 'name' is missing"),
    (json.dumps({"schema": SCHEMA, "places": [{"id": "a 1", "kind": "exit", "name": "E", "x": 1, "y": 1}]}), "'id' must be a uuid"),
    (json.dumps({"schema": SCHEMA, "places": [{"id": "a1", "kind": "exit", "name": "E", "x": 1, "y": 1, "colour": "red"}]}), "unknown field 'colour'"),
    (json.dumps({"schema": SCHEMA, "places": [{"id": "a1", "kind": "exit", "name": "E", "x": 1, "y": 1}] * 2}), "place 2: the id a1 is there twice"),
])  # fmt: skip
def test_a_bad_file_is_an_error_that_says_what_and_where(map_file, content, words):
    places_file(map_file).write_text(content)
    with pytest.raises(ValueError, match=words) as e:
        Places.load(map_file)
    assert str(places_file(map_file)) in str(e.value)


def test_a_bad_file_does_not_stop_medbot_it_starts_with_no_places_and_says_so(map_file, tmp_path, caplog):
    """A places file medbot cannot read must not keep the drive page (and STOP) from starting. Nothing writes over it."""
    bad = json.dumps({"schema": SCHEMA, "places": [{"id": "a1", "kind": "door", "name": "D", "x": 1, "y": 1}]})
    places_file(map_file).write_text(bad)
    with TestClient(app(map_file, tmp_path / "data"), base_url=BASE) as c:
        listed = c.get("/api/places").json()
        r = c.post("/api/places", json={"kind": "exit", "x": 1, "y": 1})
        assert c.get("/").status_code == 200 and c.post("/api/stop").status_code < 500  # the drive page and STOP are there
    assert listed["places"] == [] and listed["editable"] is False and "'kind' must be one of" in listed["error"]
    assert r.status_code == 409 and "cannot be read" in r.json()["detail"]
    assert places_file(map_file).read_text() == bad  # not written over
    assert any("THE PLACES FILE CANNOT BE READ" in rec.message for rec in caplog.records)


def test_a_change_that_would_make_the_file_too_large_is_refused(map_file, client, monkeypatch):
    """2000 places with 2000-character notes would make a file load() refuses at the next start: never written."""
    import medbot.places as module

    monkeypatch.setattr(module, "MAX_BYTES", 5000)
    assert client.post("/api/places", json={"kind": "exit", "x": 1, "y": 1, "note": "x" * 1999}).status_code == 201
    assert client.post("/api/places", json={"kind": "exit", "x": 2, "y": 1, "note": "y" * 1999}).status_code == 201
    size = places_file(map_file).stat().st_size
    r = client.post("/api/places", json={"kind": "exit", "x": 3, "y": 1, "note": "z" * 1999})
    assert r.status_code == 422 and "more than the 5,000" in r.json()["detail"]
    assert places_file(map_file).stat().st_size == size and len(Places.load(map_file).all()) == 2  # the file as it was, and it loads
    assert len(client.get("/api/places").json()["places"]) == 2
    with pytest.raises(ValueError, match="more than the"):
        Places.load(map_file).add("exit", 1.0, 1.0, note="\U0001F6A8" * 1500)


def test_the_write_is_atomic_a_failed_rename_leaves_the_old_file_whole(map_file, monkeypatch):
    places = Places.load(map_file)
    keep = places.add("exit", 1, 1, name="Kept")
    before = places_file(map_file).read_bytes()

    def no_rename(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", no_rename)
    with pytest.raises(OSError):
        places.add("aed", 2, 2)
    with pytest.raises(OSError):
        places.remove(keep.id)
    monkeypatch.undo()
    assert places_file(map_file).read_bytes() == before  # the old file, whole
    assert places.all() == [keep] and Places.load(map_file).all() == [keep]  # nothing held that is not on disk
    assert [p.name for p in map_file.parent.iterdir() if p.name.endswith(".tmp")] == []  # no half-written file left


def test_a_place_is_information_the_module_has_no_way_to_the_robot(tmp_path):
    """Not its own imports only: everything medbot.places brings in, also once it has planned a path (the worker's code)."""
    import subprocess
    import sys

    floor = write_map(tmp_path, two_rooms(), "two-rooms")
    code = (
        "import sys; from pathlib import Path; import medbot.places as p; from medbot.mapfile import load_map\n"
        f"r = p.Routes.on(load_map(Path({str(floor)!r}))); assert r.route((2.0, 1.0), (6.0, 1.0)) is not None\n"
        "print(' '.join(sorted(m for m in sys.modules if m.startswith('medbot'))))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    loaded = out.stdout.split()
    assert "medbot.places" in loaded and "medbot.nav.planner" in loaded
    assert not [m for m in loaded if m in ("medbot.app", "medbot.drive", "medbot.lite3", "medbot.nav.walk", "medbot.nav.follower")], loaded


def test_every_kind_has_a_label_and_a_group_and_is_unique():
    assert len({k.kind for k in KINDS}) == len(KINDS)
    assert {k.group for k in KINDS} == {"way", "equipment"}
    want = {"bleeding_control_kit", "exit", "entry", "stairs", "elevator", "assembly_point", "aed", "first_aid_kit", "fire_extinguisher", "fire_alarm", "stretcher"}
    assert want <= {k.kind for k in KINDS}


# --- the nearest --------------------------------------------------------------------------


def test_nearest_by_path_goes_round_the_wall_and_the_straight_line_does_not(map_file):
    places = Places.load(map_file)
    a = places.add("exit", 5.0, 0.5, name="A, behind the wall")
    b = places.add("exit", 0.3, 0.5, name="B, in the same room")
    places.add("aed", 3.5, 0.5)  # another kind: never an answer for exits
    routes = Routes.on(load_map(map_file))
    near_straight = places.nearest("exit", 3.0, 0.5)
    near_path = places.nearest(("exit",), 3.0, 0.5, path_length=routes)
    assert near_straight[0] == a and near_straight[1] == pytest.approx(2.0)
    assert near_path[0] == b and near_path[1] == pytest.approx(2.7, abs=0.15)
    # A's way goes up to the door and down again: far longer than its straight line.
    assert routes.length((3.0, 0.5), (5.0, 0.5)) > 6.0
    route = routes.route((3.0, 0.5), (5.0, 0.5))
    assert route.points[0] == (3.0, 0.5) and route.points[-1] == (5.0, 0.5)
    assert max(y for _, y in route.points) > 2.8  # through the door
    assert all(not (3.9 <= x <= 4.1 and y < 2.8) for x, y in route.points)  # never through the wall


def test_nearest_none_when_no_place_of_the_kind_or_none_reachable(map_file):
    places = Places.load(map_file)
    routes = Routes.on(load_map(map_file))
    assert places.nearest("exit", 1, 1) is None and places.nearest("exit", 1, 1, path_length=routes) is None
    places.add("exit", 20.0, 20.0)  # off the map: no path
    assert places.nearest("exit", 1, 1, path_length=routes) is None
    assert places.nearest("exit", 1, 1)[1] == pytest.approx(math.dist((1, 1), (20, 20)))


def test_a_place_on_a_wall_is_reached_from_the_floor_in_front_of_it_on_either_side(map_file):
    """An AED hangs on a wall: the path ends at the floor in front of it, then a short straight piece. Asked from the
    other room, it is the floor on that side, not the far side round through the door."""
    places = Places.load(map_file)
    aed = places.add("aed", 4.0, 1.0)  # in the wall (x 3.9 to 4.1)
    routes = Routes.on(load_map(map_file))
    left = places.nearest("aed", 2.0, 1.0, path_length=routes)
    right = places.nearest("aed", 6.0, 1.0, path_length=routes)
    assert left[0] == aed and left[1] == pytest.approx(2.0, abs=0.1)
    assert right[0] == aed and right[1] == pytest.approx(2.0, abs=0.1)  # was 6.8 m: the left side, round by the door
    assert max(x for x, _ in routes.route((6.0, 1.0), (4.0, 1.0)).points) <= 6.1  # it stays in the right room


def test_a_person_in_a_closet_is_not_joined_to_the_corridor_through_its_wall(tmp_path):
    """A start off the allowed floor is joined to it by a straight piece only when that piece crosses no wall."""
    cells = np.ones((80, 160), dtype=np.uint8)
    fill(cells, RES, (0.0, 0.0), 3.9, 4.1, 0.0, 4.0, 2)  # a whole wall at x = 4: two rooms, no door
    fill(cells, RES, (0.0, 0.0), 3.5, 3.9, 0.5, 1.5, 1)  # a closet on the left, 0.4 m wide: too narrow for the robot
    fill(cells, RES, (0.0, 0.0), 3.4, 3.5, 0.4, 1.6, 2)  # its walls
    fill(cells, RES, (0.0, 0.0), 3.4, 3.9, 0.4, 0.5, 2)
    fill(cells, RES, (0.0, 0.0), 3.4, 3.9, 1.5, 1.6, 2)
    floor = write_map(tmp_path, a_map(cells, RES, (0.0, 0.0)) | {"name": "closet"}, "closet")
    routes = Routes.on(load_map(floor))
    # The right room's floor is 0.5 m away, through the wall: no.
    assert routes.route((3.7, 1.0), (6.0, 1.0)) is None
    assert routes._snaps((3.7, 1.0)) == []


# --- the routes ---------------------------------------------------------------------------


@pytest.fixture

def client(map_file, tmp_path):
    with TestClient(app(map_file, tmp_path / "data"), base_url=BASE) as c:
        yield c


def test_the_routes_add_change_and_remove_and_the_log_says_so(client, map_file):
    listed = client.get("/api/places").json()
    assert listed["places"] == [] and listed["editable"] is True
    assert [k["kind"] for k in listed["kinds"]][:2] == ["aed", "bleeding_control_kit"] and {k["group"] for k in listed["kinds"]} == {"way", "equipment"}
    assert set(listed["kinds"][0]) == {"kind", "label", "group"}
    r = client.post("/api/places", json={"kind": "exit", "x": 1.2, "y": 3.4, "name": "Main entrance"})
    assert r.status_code == 201
    place = r.json()
    assert place["kind"] == "exit" and place["source"] == "operator" and len(place["id"]) == 36
    plan = client.post("/api/places", json={"kind": "aed", "x": 5, "y": 1, "source": "plan"}).json()
    assert plan["name"] == "AED 1" and plan["source"] == "plan"
    moved = client.patch(f"/api/places/{plan['id']}", json={"x": 5.5, "note": "by the lift"}).json()
    assert moved["x"] == 5.5 and moved["note"] == "by the lift" and moved["source"] == "operator"  # moved by the operator: now clicked
    assert client.delete(f"/api/places/{place['id']}").status_code == 204
    assert [p["id"] for p in client.get("/api/places").json()["places"]] == [plan["id"]]
    assert [p.id for p in Places.load(map_file).all()] == [plan["id"]]  # on disk
    events = client.get("/api/events").json()["events"]
    mine = [(e["kind"], e["data"]) for e in events if e["kind"].startswith("place.")]
    assert [k for k, _ in mine] == ["place.added", "place.added", "place.changed", "place.removed"]
    assert all(d["by"] == "operator" for _, d in mine)
    assert mine[0][1]["name"] == "Main entrance" and mine[2][1]["changed"] == {"x": 5.5, "note": "by the lift", "source": "operator"}
    assert mine[2][1]["was"] == {"x": 5.0, "note": "", "source": "plan"}



def test_a_place_from_the_plan_is_checked_by_the_operator_where_it_is(client, map_file):
    """The panel's "It is here": the source becomes operator, the place does not move, the log says so once."""
    plan = client.post("/api/places", json={"kind": "exit", "x": 2, "y": 3, "name": "Stairs A", "source": "plan"}).json()
    checked = client.patch(f"/api/places/{plan['id']}", json={"source": "operator"}).json()
    assert checked["source"] == "operator" and (checked["x"], checked["y"]) == (2, 3)
    assert client.patch(f"/api/places/{plan['id']}", json={"source": "operator"}).status_code == 200  # again: no change, no line
    changed = [e["data"] for e in client.get("/api/events").json()["events"] if e["kind"] == "place.changed"]
    assert [(d["changed"], d["was"]) for d in changed] == [({"source": "operator"}, {"source": "plan"})]
    assert Places.load(map_file).get(plan["id"]).source == "operator"


def test_the_routes_refuse_what_is_wrong_in_plain_words(client):
    assert client.post("/api/places", json={"kind": "door", "x": 1, "y": 1}).json()["detail"].startswith("'kind' must be one of")
    assert client.post("/api/places", json={"x": 1, "y": 1}).json()["detail"] == "'kind' is missing"
    assert client.post("/api/places", json={"kind": "exit", "x": 1, "y": 1, "colour": 2}).status_code == 422
    assert client.post("/api/places", content=b"[1]", headers={"Content-Type": "application/json"}).status_code == 422
    assert client.patch("/api/places/nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/places/nope").status_code == 404
    assert client.get("/api/places/nearest?kinds=exit&x=1").status_code == 422
    assert client.get("/api/places/nearest?kinds=door&x=1&y=1").status_code == 422
    assert client.get("/api/places/nearest?x=1&y=1").status_code == 422


def test_nearest_route_answers_the_place_the_metres_and_the_path(client):
    client.post("/api/places", json={"kind": "exit", "x": 5.0, "y": 0.5, "name": "A"})
    client.post("/api/places", json={"kind": "entry", "x": 0.3, "y": 0.5, "name": "B"})
    client.post("/api/places", json={"kind": "aed", "x": 7.0, "y": 3.0, "name": "AED"})
    near = client.get("/api/places/nearest?kinds=exit,entry&x=3.0&y=0.5").json()
    assert near["planned_on"] == "scanned"
    assert near["place"]["name"] == "B" and near["by"] == "path" and near["path_m"] == pytest.approx(2.7, abs=0.15)
    assert near["path"][0] == [3.0, 0.5] and near["path"][-1] == [0.3, 0.5]
    exit_only = client.get("/api/places/nearest?kinds=exit&x=3.0&y=0.5").json()
    assert exit_only["place"]["name"] == "A" and exit_only["path_m"] > 6.0 and max(y for _, y in exit_only["path"]) > 2.8
    none = client.get("/api/places/nearest?kinds=stretcher&x=3&y=0.5").json()
    assert none == {"place": None, "path_m": None, "path": [], "by": None, "planned_on": None, "reason": "no stretcher on this map"}


def test_with_a_space_beside_the_map_the_way_is_planned_on_its_closed_map(map_file, tmp_path):
    """A strip the scan did not see cuts the scanned map in two; the space's closed map (the twin's world) has floor there.
    The answer says the way crosses floor from the building plan, not scanned, and how much of it."""
    from PIL import Image

    from medbot.space import write_space

    m = two_rooms()
    cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"]).copy()
    fill(cells, RES, (0.0, 0.0), 1.5, 2.5, 0.0, 4.0, 0)  # not seen: the left room is cut across
    scanned = write_map(tmp_path, a_map(cells, RES, (0.0, 0.0)), "cut")
    closed = write_map(tmp_path, two_rooms(), "cut.closed")
    guessed = np.zeros((m["height"], m["width"]), dtype=np.uint8)
    fill(guessed, RES, (0.0, 0.0), 1.5, 2.5, 0.0, 4.0, 255)
    Image.fromarray(guessed, "L").save(tmp_path / "cut.guessed.png")
    write_space(scanned, name="cut", start=(3.0, 1.0, 0.0), access_point=None, people=[], made_from={}, closed_map=closed, guessed_map=tmp_path / "cut.guessed.png")
    with TestClient(app(scanned, tmp_path / "data"), base_url=BASE) as c:
        c.post("/api/places", json={"kind": "aed", "x": 0.5, "y": 1.0})
        c.post("/api/places", json={"kind": "exit", "x": 3.0, "y": 3.0})
        near = c.get("/api/places/nearest?kinds=aed&x=3.0&y=1.0").json()
        same_side = c.get("/api/places/nearest?kinds=exit&x=3.0&y=1.0").json()
    assert near["place"] is not None and near["planned_on"] == "closed" and near["path_m"] == pytest.approx(2.5, abs=0.2)
    assert near["guessed"] is True and near["guessed_m"] == pytest.approx(1.0, abs=0.15)
    assert same_side["guessed"] is False and same_side["guessed_m"] == 0
    assert Routes.on(load_map(scanned)).route((3.0, 1.0), (0.5, 1.0)) is None  # the scanned map alone has no way


def test_a_map_change_while_the_worker_starts_leaves_no_old_worker_in_use(map_file, tmp_path, monkeypatch):
    """The review's race: a new map came while the routes were built for the old one; the old ones stayed in use."""
    import medbot.places as module

    other = two_rooms() | {"name": "other"}
    cells = np.frombuffer(other["cells"], dtype=np.uint8).reshape(other["height"], other["width"]).copy()
    fill(cells, RES, (0.0, 0.0), 3.9, 4.1, 0.0, 4.0, 2)  # the door walled up: no way to the right room
    new_file = write_map(tmp_path, a_map(cells, RES, (0.0, 0.0)) | {"name": "other"}, "other")
    Places.load(new_file).add("exit", 6.0, 1.0)  # the new map's places
    made, closed = [], []

    class Racing(module.PathWorker):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)
            if len(made) == 1:  # the map changes while the first one is made
                ctx.use_map(new_file, load_map(new_file))

        def close(self):
            closed.append(self)
            super().close()

    monkeypatch.setattr(module, "PathWorker", Racing)
    a = app(map_file, tmp_path / "data")
    ctx = a.state.panel
    with TestClient(a, base_url=BASE) as c:
        c.post("/api/places", json={"kind": "exit", "x": 6.0, "y": 1.0})  # the old map's
        near = c.get("/api/places/nearest?kinds=exit&x=2.0&y=1.0").json()
        assert len(made) == 2 and closed == [made[0]] and a.state.places_worker() is made[1]
    assert near["place"] is None and "no path" in near["reason"]  # planned on the new map: the door is walled up


def test_without_a_map_there_is_nothing_and_nothing_can_be_added(tmp_path):
    with TestClient(app(None, tmp_path / "data"), base_url=BASE) as c:
        assert c.get("/api/places").json()["places"] == [] and c.get("/api/places").json()["editable"] is False
        r = c.post("/api/places", json={"kind": "exit", "x": 1, "y": 1})
        assert r.status_code == 409 and "--map" in r.json()["detail"]


ROUTES = [("GET", "/api/places", None), ("POST", "/api/places", {"kind": "exit", "x": 1, "y": 1}), ("PATCH", "/api/places/x", {"name": "y"}),
          ("DELETE", "/api/places/x", None), ("GET", "/api/places/nearest?kinds=exit&x=1&y=1", None)]  # fmt: skip


@pytest.mark.parametrize("method, path, body", ROUTES)
@pytest.mark.parametrize("headers", [{"Host": "evil.example:8000"}, {"Origin": "http://evil.example"}])
def test_every_route_is_behind_the_guard(client, map_file, method, path, body, headers):
    r = client.request(method, path, json=body, headers=headers)
    assert r.status_code == 403
    assert not places_file(map_file).exists()  # nothing was written
