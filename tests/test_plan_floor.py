"""The floor from the building plan, not scanned (medbot/panel/planfloor.py): the route, the cells and the numbers.

Information only: the map a real walk plans on stays the scanned one.
"""

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from medbot.app import load_map
from medbot.panel.planfloor import plan_floor
from medbot.space import find_space, write_space

from test_places import BASE, RES, app, two_rooms
from test_twin_proof import a_map, fill, write_map


def a_space(tmp_path, guessed_size=None, guessed=True):
    """two_rooms (8 x 4 m, a wall at x = 4) as the closed map; the scan did not see x 6 to 8 (8 m²).

    The guessed picture is white from x = 5.5: half a metre of it lies over floor the scan saw, which stays scanned.
    """
    m = two_rooms()
    cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"]).copy()
    fill(cells, RES, (0.0, 0.0), 6.0, 8.0, 0.0, 4.0, 0)
    scanned = write_map(tmp_path, a_map(cells, RES, (0.0, 0.0)), "hall")
    closed = write_map(tmp_path, two_rooms(), "hall.closed")
    picture = None
    if guessed:
        white = np.zeros((m["height"], m["width"]), dtype=np.uint8)
        fill(white, RES, (0.0, 0.0), 5.5, 8.0, 0.0, 4.0, 255)
        picture = tmp_path / "hall.guessed.png"
        image = Image.fromarray(white, "L")
        image.resize(guessed_size).save(picture) if guessed_size else image.save(picture)
    write_space(scanned, name="hall", start=(1.0, 1.0, 0.0), access_point=None, people=[], made_from={}, closed_map=closed, guessed_map=picture)
    return scanned


def test_the_numbers_come_from_the_two_pictures(tmp_path):
    scanned = a_space(tmp_path)
    floor = plan_floor(find_space(scanned), load_map(scanned))
    wall = 0.2 * 2.8
    assert floor.known_m2 == pytest.approx(32 - wall)
    assert floor.scanned_m2 == pytest.approx(32 - wall - 8)
    assert floor.guessed_m2 == pytest.approx(8)  # not 10: the half metre the scan saw is scanned


def test_the_route_gives_the_layer_and_its_cells(tmp_path):
    scanned = a_space(tmp_path)
    with TestClient(app(scanned, tmp_path / "data"), base_url=BASE) as c:
        got = c.get("/api/map/plan-floor").json()["plan_floor"]
        r = c.get(got["cells"])
        map_cells = c.get("/api/map/cells").content
    assert (got["width"], got["height"], got["resolution"], got["origin"]) == (160, 80, RES, [0.0, 0.0])
    assert got["scanned_m2"] == pytest.approx(23.4, abs=0.05) and got["known_m2"] == pytest.approx(31.4, abs=0.05) and got["guessed_m2"] == 8.0
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    cells = np.frombuffer(r.content, dtype=np.uint8).reshape(80, 160)
    assert set(np.unique(cells)) == {0, 1} and cells.sum() * RES * RES == pytest.approx(8)
    assert cells[:, int(6.0 / RES) :].all() and not cells[:, : int(6.0 / RES)].any()  # row 0 the top row, as the map's cells
    # Information only: the map the page draws and a real walk plans on is still the scan.
    assert map_cells == load_map(scanned)["cells"]


@pytest.mark.parametrize("case", ["no space", "no guessed map", "a guessed map of another size"])
def test_no_plan_floor_is_null_and_no_cells(tmp_path, case):
    if case == "no space":
        scanned = write_map(tmp_path, two_rooms(), "hall")
    else:
        scanned = a_space(tmp_path, guessed=case != "no guessed map", guessed_size=(80, 40) if "size" in case else None)
    with TestClient(app(scanned, tmp_path / "data"), base_url=BASE) as c:
        assert c.get("/api/map/plan-floor").json() == {"plan_floor": None}
        assert c.get("/api/map/plan-floor/cells").status_code == 404


def test_without_a_map_there_is_no_plan_floor(tmp_path):
    with TestClient(app(None, tmp_path / "data"), base_url=BASE) as c:
        assert c.get("/api/map/plan-floor").json() == {"plan_floor": None}


@pytest.mark.parametrize("path", ["/api/map/plan-floor", "/api/map/plan-floor/cells"])
@pytest.mark.parametrize("headers", [{"Host": "evil.example:8000"}, {"Origin": "http://evil.example"}])
def test_both_routes_are_behind_the_guard(tmp_path, path, headers):
    with TestClient(app(a_space(tmp_path), tmp_path / "data"), base_url=BASE) as c:
        assert c.get(path, headers=headers).status_code == 403


def test_the_module_has_no_way_to_the_robot():
    import ast
    from pathlib import Path

    import medbot.panel.planfloor as module

    tree = ast.parse(Path(module.__file__).read_text())
    names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(part in name for name in names for part in ("drive", "lite3", "nav", "walk"))
