"""Areas (medbot/areas.py): the rooms and zones of a floor, read from the file beside the map. Information only.

A made-up floor:

    10 +---------------------------+
       |  Hall (zone, 0..20 x 0..10)
       |   +-------+   +--------+  |
       |   |Kitchen|   |Lab     |  |      Kitchen  2..6 x 2..6, code K.1
       |   | +--+  |   |        |  |      Pantry   3..4 x 3..4, inside the kitchen
       |   | +--+  |   +--------+  |      Lab      10..16 x 2..8
     0 +---------------------------+
       0                           20
"""

import json
import math

import pytest
from fastapi.testclient import TestClient

from medbot.areas import KINDS, SCHEMA, Areas, areas_file

from test_places import BASE, app, map_file, two_rooms  # noqa: F401  (map_file: a fixture)


def box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


AREAS = [
    {"id": "hall", "name": "Hall", "kind": "zone", "polygon": box(0, 0, 20, 10), "source": "plan"},
    {"id": "kitchen", "name": "Kitchen", "code": "K.1", "kind": "kitchen", "polygon": box(2, 2, 6, 6), "label": [4, 5], "source": "plan",
     "facts": {"seats": 12, "plan_colour": "light", "nested": {"a": [1, 2]}}},
    {"id": "pantry", "name": "Pantry", "kind": "room", "polygon": box(3, 3, 4, 4)},
    {"id": "lab", "name": "Lab", "code": "B.2", "kind": "workshop", "polygon": box(10, 2, 16, 8), "note": "the tools", "source": "operator"},
]  # fmt: skip


def write(map_file, areas=AREAS, **more):
    areas_file(map_file).write_text(json.dumps({"schema": SCHEMA, "areas": areas} | more), encoding="utf-8")


def test_no_file_is_no_areas(map_file):
    areas = Areas.load(map_file)
    assert areas.all() == [] and areas.at(1, 1) is None and areas.named("x") == []


def test_the_file_reads_back_as_written_and_keeps_its_other_keys(map_file):
    write(map_file, made_from="a photo of the plan")
    areas = Areas.load(map_file)
    assert [a.id for a in areas.all()] == ["hall", "kitchen", "pantry", "lab"]
    k = areas.get("kitchen")
    assert (k.name, k.code, k.kind, k.label, k.source) == ("Kitchen", "K.1", "kitchen", (4.0, 5.0), "plan")
    assert k.facts == {"seats": 12, "plan_colour": "light", "nested": {"a": [1, 2]}}  # kept as it is
    assert k.to_dict()["facts"] == AREAS[1]["facts"] and areas.extra == {"made_from": "a photo of the plan"}
    assert areas.get("pantry").source == "plan" and areas.get("pantry").label is None and areas.get("pantry").label_at == pytest.approx((3.5, 3.5))
    assert areas.get("hall").area_m2 == 200 and k.label_at == (4.0, 5.0)


def test_at_gives_the_smallest_area_that_holds_the_point(map_file):
    write(map_file)
    areas = Areas.load(map_file)
    assert areas.at(3.5, 3.5).id == "pantry"  # inside the kitchen and the hall too
    assert areas.at(5, 5).id == "kitchen"
    assert areas.at(12, 5).id == "lab"
    assert areas.at(8, 5).id == "hall"
    assert areas.at(-1, 5) is None and areas.at(25, 25) is None  # outside all


@pytest.mark.parametrize("x, y", [(2, 4), (6, 2), (4, 2), (2, 2), (6, 6)])
def test_a_point_on_an_edge_or_a_corner_is_in(map_file, x, y):
    write(map_file)
    assert Areas.load(map_file).at(x, y).id == "kitchen"


def test_a_concave_area_is_not_its_hull(map_file):
    l_shape = [[0, 0], [4, 0], [4, 1], [1, 1], [1, 4], [0, 4]]
    write(map_file, [{"id": "l", "name": "Corridor", "kind": "corridor", "polygon": l_shape}])
    areas = Areas.load(map_file)
    assert areas.at(0.5, 3).id == "l" and areas.at(3, 0.5).id == "l" and areas.at(3, 3) is None
    assert areas.get("l").area_m2 == 7


def test_named_finds_by_name_or_code_exact_first(map_file):
    write(map_file, AREAS + [{"id": "lab2", "name": "Lab annex", "kind": "room", "polygon": box(16, 2, 18, 4)}])
    areas = Areas.load(map_file)
    assert [a.id for a in areas.named("lab")] == ["lab", "lab2"]
    assert [a.id for a in areas.named("  k.1 ")] == ["kitchen"]
    assert [a.id for a in areas.named("annex")] == ["lab2"] and areas.named("") == []


@pytest.mark.parametrize("bad, words", [
    ({"kind": "cellar"}, "'kind' must be one of room"),
    ({"polygon": [[0, 0], [1, 1]]}, "'polygon' must be a list of 3"),
    ({"polygon": [[0, 0], [1, 1], [1, math.inf]]}, "'polygon' must be [x, y]"),
    ({"polygon": [[0, 0], [1, 1], [1, "2"]]}, "'polygon' must be [x, y]"),
    ({"name": ""}, "'name' must be text"),
    ({"name": 3}, "'name' must be text"),
    ({"label": [1]}, "'label' must be [x, y]"),
    ({"source": "guess"}, "'source' must be one of plan"),
    ({"facts": [1]}, "'facts' must be an object"),
    ({"id": ""}, "'id' must be text"),
])  # fmt: skip
def test_a_bad_area_is_an_error_that_says_which_and_why(map_file, bad, words):
    write(map_file, [AREAS[0] | bad])
    with pytest.raises(ValueError, match="area 1: " + words.replace("[", r"\[").replace("]", r"\]").replace(".", r"\.")):
        Areas.load(map_file)


@pytest.mark.parametrize("text", ["{", json.dumps({"schema": "medbot.areas/2", "areas": []}), json.dumps({"schema": SCHEMA, "areas": {}}),
                                  json.dumps({"schema": SCHEMA, "areas": [AREAS[0], AREAS[0]]})])  # fmt: skip
def test_a_bad_file_is_an_error_and_stops_medbot_at_the_start(map_file, tmp_path, text):
    areas_file(map_file).write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="areas"):
        Areas.load(map_file)
    with pytest.raises(ValueError, match="areas"):
        app(map_file, tmp_path / "data")


def test_every_kind_has_a_label_and_is_unique():
    kinds = [k for k, _ in KINDS]
    assert len(kinds) == len(set(kinds)) and "kitchen" in kinds and kinds[-1] == "other"
    assert all(label and label[0].isupper() for _, label in KINDS)


# --- the route, and the area in the mission log -------------------------------------------


def test_the_route_gives_the_areas_and_where_their_names_go(map_file, tmp_path):
    write(map_file, made_from="a photo of the plan")
    with TestClient(app(map_file, tmp_path / "data"), base_url=BASE) as c:
        got = c.get("/api/areas").json()
    assert got["editable"] is False and got["made_from"] == "a photo of the plan"
    assert [k["kind"] for k in got["kinds"]] == [k for k, _ in KINDS]
    kitchen = next(a for a in got["areas"] if a["id"] == "kitchen")
    assert kitchen["label_at"] == [4, 5] and kitchen["area_m2"] == 16 and kitchen["kind_label"] == "Kitchen"
    assert kitchen["facts"] == AREAS[1]["facts"] and kitchen["polygon"] == AREAS[1]["polygon"]


def test_a_name_is_text_it_comes_back_as_written(map_file, tmp_path):
    """Names and notes come from a file: the route gives them as they are, as JSON text; the page puts them in as text."""
    evil = '<img src=x onerror="alert(1)">'
    write(map_file, [{"id": "x", "name": evil, "code": "</script>", "kind": "room", "polygon": box(0, 0, 1, 1), "note": "<b>n</b>", "facts": {"<k>": "<v>"}}])
    with TestClient(app(map_file, tmp_path / "data"), base_url=BASE) as c:
        r = c.get("/api/areas")
    assert r.headers["content-type"].startswith("application/json")
    a = r.json()["areas"][0]
    assert (a["name"], a["code"], a["note"], a["facts"]) == (evil, "</script>", "<b>n</b>", {"<k>": "<v>"})


def test_events_with_a_point_say_the_area_it_is_in(map_file, tmp_path):
    write(map_file, [{"id": "left", "name": "Left room", "kind": "room", "polygon": box(0, 0, 3.9, 4)}])
    with TestClient(app(map_file, tmp_path / "data"), base_url=BASE) as c:
        tag = c.post("/api/incidents", json={"type": "casualty", "x": 1.0, "y": 1.0}).json()
        c.patch(f"/api/incidents/{tag['id']}", json={"x": 6.0, "y": 1.0})  # into the right room: no area there
        c.patch(f"/api/incidents/{tag['id']}", json={"x": 2.0, "y": 2.0})
        c.post("/api/places", json={"kind": "aed", "x": 2.0, "y": 3.0})
        c.post("/api/places", json={"kind": "exit", "x": 7.0, "y": 3.0})
        events = c.get("/api/events").json()["events"]
        listed = c.get("/api/incidents").json()
    got = [(e["kind"], e["data"].get("area")) for e in events if e["kind"].startswith(("incident.", "place."))]
    assert got == [("incident.created", "Left room"), ("incident.updated", None), ("incident.updated", "Left room"), ("place.added", "Left room"), ("place.added", None)]
    incidents = listed["incidents"] if isinstance(listed, dict) else listed
    assert all("area" not in i for i in incidents)  # a word of the log, not a field of the tag


def test_the_route_is_behind_the_guard(map_file, tmp_path):
    write(map_file)
    with TestClient(app(map_file, tmp_path / "data"), base_url=BASE) as c:
        assert c.get("/api/areas", headers={"Host": "evil.example:8000"}).status_code == 403
        assert c.get("/api/areas", headers={"Origin": "http://evil.example"}).status_code == 403


def test_the_module_has_no_way_to_the_robot():
    import ast
    from pathlib import Path

    import medbot.areas as module

    tree = ast.parse(Path(module.__file__).read_text())
    names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(part in name for name in names for part in ("drive", "lite3", "nav", "walk"))


def test_the_page_puts_names_in_as_text_only():
    """Names, codes, notes and facts come from a file: the panel's areas code never parses them as HTML."""
    from pathlib import Path

    panel = Path(__file__).parent.parent / "src" / "medbot" / "static" / "panel"
    for path in (panel / "areas.js", panel / "menu" / "areas.js", panel / "scene" / "areas.js"):
        code = path.read_text()
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser", "createContextualFragment"):
            assert sink not in code, f"{path.name} uses {sink}"
    assert "textContent: area.name" in (panel / "scene" / "areas.js").read_text()
