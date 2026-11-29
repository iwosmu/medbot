"""examples/demo-floor: the made-up floor for issue #56 loads, and has the scale of a real one."""

import json
from pathlib import Path

from medbot.areas import Areas
from medbot.floors import Floors
from medbot.mapfile import load_map
from medbot.panel import load_cloud
from medbot.panel.model import load_model
from medbot.panel.planfloor import plan_floor
from medbot.places import Places
from medbot.space import find_space

DEMO = Path(__file__).parent.parent / "examples" / "demo-floor" / "demo-floor.yaml"


def test_the_demo_floor_loads_and_has_a_plan_floor():
    space = find_space(DEMO)
    floor = plan_floor(space, load_map(DEMO))
    assert space.name == "demo-floor"
    assert 400 < floor.scanned_m2 < 900 and 2500 < floor.known_m2 < 3500  # a scan of a few hundred m² in a floor of about 3000


def test_the_demo_floor_has_rooms_places_a_cloud_and_a_model():
    areas = Areas.load(DEMO)
    assert len(areas.all()) == 45 and areas.extra == {"made_from": "made-up demo floor"}
    assert {a.kind for a in areas.all()} >= {"room", "office", "kitchen", "restroom", "elevator", "stairs"}
    assert sorted(p.kind for p in Places.load(DEMO).all()) == ["elevator"] * 3 + ["exit"] * 3
    assert load_cloud(DEMO)["count"] > 100_000
    assert load_model(DEMO)["walls"]


def test_every_name_in_the_demo_floor_is_made_up():
    folder = DEMO.parent
    areas = json.loads((folder / "demo-floor.areas.json").read_text())["areas"]
    kinds = ("Room", "Office", "Elevators", "Open space", "Zone", "Restrooms", "Stairs", "Kitchen", "Front desk", "Atrium", "Entrance hall", "Library", "Workshop")
    assert all(a["name"].startswith(kinds) for a in areas)
    assert all(a["code"] == "" or (a["code"].startswith("D.") and a["code"][2:].isdigit()) for a in areas)
    assert {a["note"] for a in areas} == {"Made-up demo room: invented shape and name."}
    places = json.loads((folder / "demo-floor.places.json").read_text())["places"]
    assert all(p["name"].startswith(("Exit, ", "Elevators, ")) and p["note"] == "Made-up demo place." for p in places)
    assert not list(folder.glob("*.jp*g")) and not list(folder.glob("*.plan.*"))  # no photo, no plan picture


def test_the_second_floor_is_made_up_too():
    folder = DEMO.parent
    level1 = folder / "demo-floor-1.yaml"
    assert [f.name for f in Floors.load(DEMO).all()] == ["Level 0", "Level 1"]
    areas = json.loads((folder / "demo-floor-1.areas.json").read_text())["areas"]
    kinds = ("Room", "Office", "Elevators", "Corridor", "Atrium", "Gallery", "Library", "Workshop", "Kitchen", "Restrooms", "Entrance hall", "Stairs", "Zone")
    assert all(a["name"].startswith(kinds) and a["note"] == "Made-up demo room: invented shape and name." for a in areas)
    assert len(Areas.load(level1).all()) == len(areas) and load_model(level1)["walls"]
    places = json.loads((folder / "demo-floor-1.places.json").read_text())["places"]
    assert all(p["note"] == "Made-up demo place." for p in places) and {p["kind"] for p in places} >= {"stairs", "elevator"}
