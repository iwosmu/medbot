"""The clean model beside the map: medbot.panel.model serves it, scripts/scan-to-model.py writes it.

What is checked is what the viewer depends on: the route, the guard, and
the checks at the start. The script itself, on the generated room, is in
tests/test_scan_to_model.py.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.panel.model import MAX_BYTES, MAX_PARTS, load_model, wall_segments

from test_map_page import YAML, png

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"

spec = importlib.util.spec_from_file_location("scan_to_model_for_panel_tests", ROOT / "scripts" / "scan-to-model.py")
s2model = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = s2model  # dataclasses look the module up by name
spec.loader.exec_module(s2model)


def app(map_file=None, **more):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file, **more)


@pytest.fixture
def map_file(tmp_path):
    (tmp_path / "room.png").write_bytes(png(40, 30))
    (tmp_path / "room.yaml").write_text(YAML)
    return tmp_path / "room.yaml"


def a_model(**changed) -> dict:
    """A room of two walls, a floor with a hole and one thing, as scripts/scan-to-model.py writes it."""
    return {
        "schema": "medbot.model/1", "source": "room.ply", "height": 2.6, "min": [0, 0, 0], "max": [5, 4, 2.6],
        "walls": [{"a": [0, 0], "b": [5, 0], "t": 0.1}, {"a": [0, 0], "b": [0, 4], "t": 0.25, "h": 1.8}],
        "floor": [{"outline": [[0, 0], [5, 0], [5, 4], [0, 4]], "holes": [[[1, 1], [1, 2], [2, 2]]]}],
        "things": [{"outline": [[3, 1], [4, 1], [4, 2], [3, 2]], "holes": [], "h": 0.8}],
    } | changed  # fmt: skip


def write_model(map_file: Path, **changed) -> dict:
    model = a_model(**changed)
    map_file.with_name(map_file.stem + ".model.json").write_text(json.dumps(model))
    return model


# --- the route ------------------------------------------------------------------------------


def test_no_model_without_the_file(map_file):
    for which in (None, map_file):
        with TestClient(app(which), base_url=BASE) as client:
            r = client.get("/api/map/model")
            assert r.status_code == 200 and r.json() == {"model": None}
    assert load_model(map_file) is None


def test_a_map_with_no_model_answers_as_before(map_file):
    """The model is one more thing beside the map: the map's, the cloud's and the mesh's routes do not know of it."""
    paths = ("/api/map", "/api/map/cells", "/api/map/cloud", "/api/map/mesh", "/api/twin/walkable")
    with TestClient(app(map_file), base_url=BASE) as client:
        before = {path: client.get(path).content for path in paths}
    write_model(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        assert {path: client.get(path).content for path in paths} == before


def test_the_model_beside_the_map(map_file):
    model = write_model(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        r = client.get("/api/map/model")
        assert r.status_code == 200 and r.json() == {"model": model}
        assert r.headers["cache-control"] == "no-store" and r.headers["cross-origin-resource-policy"] == "same-origin"
    # The page never learns where the file is on the disk.
    assert str(map_file.parent) not in r.text


def test_a_fallback_model_and_a_floor_alone_are_served_with_their_note(map_file):
    """A model made with a lower wall top, or with no walls, carries "note" and "walls_from": medbot takes and serves both."""
    note = "A low scan: it reaches only 1.4 m high, so walls are what stands to above 1.1 m, not 2 m."
    walls_from = {"wall_top": 1.1, "asked": 2.0, "reach": 1.39, "why": "the scan reaches only 1.39 m above the floor"}
    model = write_model(map_file, note=note, walls_from=walls_from)
    with TestClient(app(map_file), base_url=BASE) as client:
        assert client.get("/api/map/model").json() == {"model": model}
    floor_alone = write_model(map_file, walls=[], note="No walls: nothing in the scan stands upright to above 0.8 m, so the model is the floor and the things only.")
    assert load_model(map_file) == floor_alone and wall_segments(floor_alone) == []


def test_the_panel_shows_the_models_note_in_one_line():
    """The scene keeps the file's "note" (hidden caption, and the hint on the look's buttons), and only while the clean
    model is the look shown."""
    scene = (ROOT / "src" / "medbot" / "static" / "panel" / "scene" / "index.js").read_text()
    assert 'typeof facts.note === "string"' in scene and "const said = clean ? modelNote" in scene and "looks.title = said" in scene
    assert ".scene-caption" in (ROOT / "src" / "medbot" / "static" / "panel" / "scene" / "style.js").read_text()


def test_a_new_map_brings_its_model_and_a_wrong_one_is_none(map_file, tmp_path):
    """ctx.use_map and ctx.model_changed, as a scan from the phone calls them: the route serves the new map's model,
    and a wrong model file is logged and served as none: medbot goes on with the map."""
    import asyncio

    write_model(map_file)
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "room.png").write_bytes(png(40, 30))
    (tmp_path / "new" / "room.yaml").write_text(YAML)
    new = tmp_path / "new" / "room.yaml"
    made = app(map_file)
    ctx = made.state.panel
    from medbot.app import load_map

    async def use(path):
        ctx.use_map(path, load_map(path))

    with TestClient(made, base_url=BASE) as client:
        assert client.get("/api/map/model").json()["model"] is not None
        client.portal.call(use, new)
        assert client.get("/api/map/model").json() == {"model": None}  # no model beside the new map yet
        newer = write_model(new, height=2.4)
        ctx.model_changed()
        assert client.get("/api/map/model").json() == {"model": newer}
        new.with_name("room.model.json").write_text("{not json")
        ctx.model_changed()
        assert client.get("/api/map/model").json() == {"model": None}
        assert client.get("/api/map").json()["map"]["model_rev"] == 3


def test_the_models_route_is_behind_the_host_and_origin_guard(map_file):
    write_model(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        assert client.get("/api/map/model", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.get("/api/map/model", headers={"Host": "evil.example"}).status_code == 403  # DNS rebinding
        assert client.get("/api/map/model", headers={"Origin": "http://localhost:8000"}).status_code == 200


def test_a_map_named_otherwise_looks_for_its_own_model(tmp_path, map_file):
    write_model(map_file)
    (tmp_path / "hall.yaml").write_text(YAML)
    assert load_model(tmp_path / "hall.yaml") is None
    assert load_model(map_file)["source"] == "room.ply"


# --- the checks at the start ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({"schema": "medbot.model/2"}, "'schema' must be \"medbot.model/1\""),
        ({"min": [0, 0]}, "'min' must be [x, y, z] in metres"),
        ({"max": [1, "2", 3]}, "'max' must be [x, y, z] in metres"),
        ({"min": [9, 0, 0]}, "'min' must not be above 'max'"),
        ({"height": 0}, "'height' must be the walls' height"),
        ({"height": "high"}, "'height' must be the walls' height"),
        ({"walls": {}}, "'walls' must be a list"),
        ({"walls": [[0, 0, 1, 1]]}, "'walls' must be a list"),
        ({"walls": [{"a": [0, 0], "b": [1], "t": 0.1}]}, "wall 0 must have 'a' and 'b' as [x, y]"),
        ({"walls": [{"a": [0, 0], "b": [1, 1], "t": 0}]}, "wall 0 must have 'a' and 'b' as [x, y]"),
        ({"walls": [{"a": [0, 0], "b": [1, float("nan")], "t": 0.1}]}, "wall 0 must have 'a' and 'b' as [x, y]"),
        ({"walls": [{"a": [0, 0], "b": [1, 1], "t": 0.1, "h": -1}]}, "wall 0: 'h' must be a height"),
        ({"walls": [{"a": [0, 0], "b": [1, 1], "t": 0.1}] * (MAX_PARTS + 1)}, "'walls' must be a list of at most"),
        ({"floor": [{"outline": [[0, 0], [1, 1]]}]}, "floor 0 must have an 'outline' of 3 or more"),
        ({"floor": [{"outline": [[0, 0], [1, 0], [1, 1]], "holes": [[[0, 0]]]}]}, "floor 0 must have an 'outline' of 3 or more"),
        ({"things": [{"outline": [[0, 0], [1, 0], [1, True]], "h": 1}]}, "things 0 must have an 'outline' of 3 or more"),
        ({"things": [{"outline": [[0, 0], [1, 0], [1, 1]]}]}, "things 0: 'h' must be a height"),
    ],
)
def test_a_wrong_model_says_what_is_wrong(map_file, changed, says):
    write_model(map_file, **changed)
    with pytest.raises(ValueError) as e:
        load_model(map_file)
    assert says in str(e.value) and "room.model.json" in str(e.value)


def test_a_file_that_is_no_model(map_file):
    target = map_file.with_name("room.model.json")
    target.write_text("{not json")
    with pytest.raises(ValueError, match="cannot read the model file"):
        load_model(map_file)
    target.write_text("[1, 2]")
    with pytest.raises(ValueError, match="'schema' must be"):
        load_model(map_file)
    target.write_text(json.dumps(a_model()) + " " * MAX_BYTES)
    with pytest.raises(ValueError, match="a model is .* at most"):
        load_model(map_file)


def test_medbot_refuses_to_start_with_a_wrong_model(map_file, tmp_path):
    write_model(map_file, height=-3)
    # Should the check ever miss, what starts here speaks to this laptop only, on a port of its own.
    harmless = ["--host", "127.0.0.1", "--no-auto-mode", "--no-video", "--port", "18475"]
    cmd = [sys.executable, "-m", "medbot", "--direct-insecure", "--map", str(map_file), "--data-dir", str(tmp_path / "missions"), *harmless]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=ROOT)
    assert r.returncode != 0 and "'height' must be the walls' height" in r.stderr and "room.model.json" in r.stderr


# --- for whoever needs the walls in Python --------------------------------------------------


def test_the_walls_as_segments(map_file):
    write_model(map_file)
    assert wall_segments(load_model(map_file)) == [((0, 0), (5, 0), 0.1), ((0, 0), (0, 4), 0.25)]
    assert wall_segments(None) == []


def test_the_script_and_the_server_agree(map_file):
    """What the script writes is what the server takes, and it is small."""
    path = s2model.write_model(a_model(), map_file.with_suffix(""))
    assert path == map_file.with_name("room.model.json") and path.stat().st_size < 2000
    assert load_model(map_file) == a_model()
    assert s2model.SCHEMA == "medbot.model/1"


def test_the_panel_package_still_keeps_away_from_the_robot():
    """A viewer: the new module imports nothing that can move the robot."""
    text = (ROOT / "src" / "medbot" / "panel" / "model.py").read_text()
    assert "drive" not in text and "lite3" not in text
