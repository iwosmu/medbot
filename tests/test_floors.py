"""Floors (medbot/floors.py): the building's levels beside the map, the switch the panel makes, and when it refuses.

The made-up building in examples/demo-floor has two floors: Level 0 (demo-floor.yaml) and Level 1
(demo-floor-1.yaml), whose map has a frame of its own, turned a quarter and moved (its offset).
"""

import json
import math
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.floors import SCHEMA, Floors, floors_file
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.walk import WalkRules
from medbot.places import Places

from test_places import map_file, two_rooms  # noqa: F401  (map_file: a fixture)
from test_twin_proof import write_map

BASE = "http://127.0.0.1:8000"
DEMO = Path(__file__).parent.parent / "examples" / "demo-floor" / "demo-floor.yaml"
SAME = {"Origin": BASE}


def app(map_file, tmp_path, *, relay=False, **more):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, relay=relay, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file, data_dir=tmp_path / "missions", **more)


@pytest.fixture
def building(tmp_path):
    """Two small floors: 'ground' (the map medbot starts with) and 'upper', 3 m east and turned 90 degrees."""
    ground = write_map(tmp_path, two_rooms() | {"name": "ground"}, "ground")
    write_map(tmp_path, two_rooms() | {"name": "upper"}, "upper")
    write(ground, [{"id": "g", "name": "Ground", "level": 0, "map": "ground.yaml"},
                   {"id": "u", "name": "Upper", "level": 1, "map": "upper.yaml", "offset": {"x": 3, "yaw_deg": 90}}])  # fmt: skip
    return ground


def write(map_file, floors, **more):
    floors_file(map_file).write_text(json.dumps({"schema": SCHEMA, "floors": floors} | more), encoding="utf-8")


# --- the file -----------------------------------------------------------------------------------


def test_no_file_is_no_floors(map_file):
    floors = Floors.load(map_file)
    assert floors.all() == [] and floors.of_map(map_file) is None and floors.joins(lambda f: []) == []


def test_the_file_reads_back_with_its_maps_and_keeps_its_other_keys(building):
    write(building, json.loads(floors_file(building).read_text())["floors"], made_from="a test")
    floors = Floors.load(building)
    assert [(f.id, f.name, f.level) for f in floors.all()] == [("g", "Ground", 0), ("u", "Upper", 1)]
    up = floors.get("u")
    assert (up.x, up.y, up.yaw_deg) == (3.0, 0.0, 90.0) and up.facts["name"] == "upper" and "cells" not in up.facts
    assert floors.of_map(building) is floors.get("g") and floors.extra == {"made_from": "a test"}
    assert up.to_dict()["offset"] == {"x": 3.0, "y": 0.0, "yaw_deg": 90.0}


def test_a_point_of_a_floor_lies_where_its_offset_puts_it(building):
    up = Floors.load(building).get("u")
    x, y = up.to_building(1.0, 0.0)  # turned a quarter: +x of the floor is +y of the building
    assert (x, y) == pytest.approx((3.0, 1.0))
    assert up.to_building(0.0, 2.0) == pytest.approx((1.0, 0.0))


@pytest.mark.parametrize(
    "floors, why",
    [
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml", "colour": 1}], "unknown field 'colour'"),
        ([{"id": "g g", "name": "G", "level": 0, "map": "ground.yaml"}], "'id' must be"),
        ([{"id": "g", "name": " ", "level": 0, "map": "ground.yaml"}], "'name' must be"),
        ([{"id": "g", "name": "G", "level": 0.5, "map": "ground.yaml"}], "'level' must be a whole number"),
        ([{"id": "g", "name": "G", "level": True, "map": "ground.yaml"}], "'level' must be a whole number"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.png"}], "'map' must name the floor's map YAML"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml", "offset": {"z": 1}}], "'offset' must be"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml", "offset": {"x": float("nan")}}], "'offset.x' must be a number"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml"}, {"id": "g", "name": "U", "level": 1, "map": "upper.yaml"}], "the id g is there twice"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml"}, {"id": "u", "name": "U", "level": 0, "map": "upper.yaml"}], "level 0 is there twice"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml"}, {"id": "u", "name": "U", "level": 1, "map": "ground.yaml"}], "the map ground.yaml is there twice"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml"}, {"id": "u", "name": "U", "level": 1, "map": "gone.yaml"}], "floor 2 (u)"),
        ([{"id": "g", "name": "G", "level": 0, "map": "ground.yaml", "offset": {"x": 1}}], "the first floor is the building's frame"),
        ([{"id": "u", "name": "U", "level": 1, "map": "upper.yaml"}], "no floor is ground.yaml"),
        ([], "'floors' must be a list of 1 to"),
    ],
)
def test_a_bad_file_says_what_is_wrong(building, floors, why):
    write(building, floors)
    with pytest.raises(ValueError, match=__import__("re").escape(why)):
        Floors.load(building)


def test_a_bad_schema_or_json_is_refused(building):
    floors_file(building).write_text('{"schema": "medbot.floors/0", "floors": []}')
    with pytest.raises(ValueError, match="'schema' must be"):
        Floors.load(building)
    floors_file(building).write_text("{not json")
    with pytest.raises(ValueError, match="cannot read the floors file"):
        Floors.load(building)


def test_a_bad_floors_file_stops_medbot_at_the_start(building, tmp_path):
    write(building, [{"id": "g", "name": "G", "level": 0, "map": "gone.yaml"}])
    with pytest.raises(ValueError, match="floors"):
        app(building, tmp_path)


def test_stairs_and_elevators_over_each_other_are_joined():
    floors = Floors.load(DEMO)
    joins = floors.joins(lambda f: Places.load(f.map_file).all())
    assert sorted(j["name"] for j in joins) == ["Elevators, centre", "Elevators, north", "Elevators, south"]
    for j in joins:  # in the building's frame: one above the other, though Level 1's map is turned a quarter
        assert (j["a"]["floor"], j["b"]["floor"]) == ("level-0", "level-1")
        assert math.dist((j["a"]["x"], j["a"]["y"]), (j["b"]["x"], j["b"]["y"])) < 0.5


# --- the routes ---------------------------------------------------------------------------------


def test_no_floors_file_answers_an_empty_list(map_file, tmp_path):
    c = TestClient(app(map_file, tmp_path), base_url=BASE)
    assert c.get("/api/floors").json() == {"floors": [], "current": None, "switch": {"allowed": False, "why": None}, "joins": []}
    r = c.post("/api/floors/current", json={"id": "x"}, headers=SAME)
    assert r.status_code == 404 and "one floor" in r.json()["detail"]


def test_the_floors_and_the_current_one(tmp_path):
    c = TestClient(app(DEMO, tmp_path), base_url=BASE)
    j = c.get("/api/floors").json()
    assert j["current"] == "level-0" and j["switch"] == {"allowed": True, "why": None} and len(j["joins"]) == 3
    assert [(f["id"], f["name"], f["level"], f["current"]) for f in j["floors"]] == [("level-0", "Level 0", 0, True), ("level-1", "Level 1", 1, False)]
    up = j["floors"][1]
    assert up["offset"] == {"x": 50.0, "y": 0.0, "yaw_deg": 90.0} and up["map"]["cells"] == "/api/floors/level-1/cells"
    cells = c.get("/api/floors/level-1/cells")
    assert cells.status_code == 200 and len(cells.content) == up["map"]["width"] * up["map"]["height"]  # the client unpacks the gzip
    assert c.get("/api/floors/nowhere/cells").status_code == 404


def test_a_switch_makes_that_floor_the_panels_map_and_everything_follows(tmp_path):
    a = app(DEMO, tmp_path)
    c = TestClient(a, base_url=BASE)
    ctx = a.state.panel
    tag = c.post("/api/incidents", json={"type": "fire", "x": 33.0, "y": -13.0}, headers=SAME)
    assert tag.status_code in (200, 201)
    names_0 = {p.name for p in a.state.places().all()}
    version = ctx.map_version
    r = c.post("/api/floors/current", json={"id": "level-1"}, headers=SAME)
    assert r.status_code == 200 and r.json()["current"] == "level-1"
    assert ctx.map_file.name == "demo-floor-1.yaml" and ctx.floor_map["name"] == "demo-floor-1" and ctx.map_version == version + 1
    assert c.get("/api/map").json()["map"]["name"] == "demo-floor-1"
    # The places, the rooms, the tags and the twin are Level 1's now.
    assert {p.name for p in a.state.places().all()} != names_0 and "Stairs, north" in {p.name for p in a.state.places().all()}
    assert any(x.name == "Library 1" for x in a.state.areas().all())
    assert c.get("/api/incidents").json()["incidents"] == []
    assert a.state.twin_hub.map["map"] == ctx.map_version
    events = c.get("/api/events?after=0&limit=200").json()["events"]
    assert any(e["kind"] == "map.changed" and e["data"].get("floor") == "level-1" for e in events)
    # Back on Level 0: its tag is there again. The same floor twice is no new map.
    assert c.post("/api/floors/current", json={"id": "level-0"}, headers=SAME).json()["current"] == "level-0"
    assert [i["type"] for i in c.get("/api/incidents").json()["incidents"]] == ["fire"]
    v = ctx.map_version
    assert c.post("/api/floors/current", json={"id": "level-0"}, headers=SAME).status_code == 200 and ctx.map_version == v


def test_the_switch_takes_an_id_and_the_guard(tmp_path):
    c = TestClient(app(DEMO, tmp_path), base_url=BASE)
    assert c.post("/api/floors/current", json={"id": 1}, headers=SAME).status_code == 400
    assert c.post("/api/floors/current", content=b"[", headers=SAME | {"Content-Type": "application/json"}).status_code == 400
    assert c.post("/api/floors/current", json={"id": "level-9"}, headers=SAME).status_code == 404
    assert c.post("/api/floors/current", json={"id": "level-1"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/api/floors", headers={"Host": "evil.example"}).status_code == 403


# --- the real robot: the floor stays ----------------------------------------------------------


def test_a_real_robot_configuration_refuses_the_switch(tmp_path):
    """--relay: medbot drives the real robot. The panel's map is the one the robot is on: no switch, and why."""
    a = app(DEMO, tmp_path, relay=True)
    c = TestClient(a, base_url=BASE)
    j = c.get("/api/floors").json()
    assert j["switch"]["allowed"] is False and "--relay" in j["switch"]["why"]
    r = c.post("/api/floors/current", json={"id": "level-1"}, headers=SAME)
    assert r.status_code == 409 and "--relay" in r.json()["detail"] and "restart medbot" in r.json()["detail"]
    assert a.state.panel.map_file.name == "demo-floor.yaml" and j["current"] == "level-0"


def test_real_walks_or_a_driving_tab_refuse_the_switch(tmp_path):
    walks = app(DEMO, tmp_path / "a", walk_rules=WalkRules(allowed=True))
    r = TestClient(walks, base_url=BASE).post("/api/floors/current", json={"id": "level-1"}, headers=SAME)
    assert r.status_code == 409 and "--allow-walk" in r.json()["detail"]
    driven = app(DEMO, tmp_path / "b")
    c = TestClient(driven, base_url=BASE)
    driven.state.driver.owner = object()  # a tab holds /ws/drive
    r = c.post("/api/floors/current", json={"id": "level-1"}, headers=SAME)
    assert r.status_code == 409 and "drives the real robot" in r.json()["detail"]
    driven.state.driver.owner = None
    assert c.post("/api/floors/current", json={"id": "level-1"}, headers=SAME).status_code == 200


def test_a_floors_file_of_a_copied_building_works_from_anywhere(tmp_path):
    folder = tmp_path / "copy"
    shutil.copytree(DEMO.parent, folder)
    floors = Floors.load(folder / "demo-floor.yaml")
    assert [f.map_file.parent for f in floors.all()] == [folder.resolve()] * 2
