"""scripts/scan-to-map.py and scripts/scan-to-model.py on a whole generated floor (tests/floor.py).

Five rooms, a corridor, six doors, glass, furniture, an open door leaf, and
two edges where the scan just ends. The floor's true shape is known
(floor.TRUTH), so the model is checked against it: walls where walls are,
doors open, furniture as low blocks, no wall drawn where the scan ends.
Once as the phone sees it held up (the ceiling seen), once held low (to 1.4 m).
"""

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

import floor as F

ROOT = Path(__file__).resolve().parents[1]


def script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_for_floor_tests", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


s2model = script("scan-to-model")
s2map = script("scan-to-map")


def made(tmp_path_factory, low):
    folder = tmp_path_factory.mktemp("floor-low" if low else "floor")
    scan = F.as_phone_scan(F.make_floor(density=1500, low=low))
    s2map.write_map(s2map.build_map(scan), folder / "floor", "floor.ply")
    map_file = s2model.read_map(folder / "floor.yaml")
    points, _ = s2model.to_map(map_file.matrix, scan)
    model, report = s2model.build_model(points, None, map_file, source="floor.ply")
    # Where a point of the floor plan is in the map: scan-to-map turned the walls square and kept the scan's origin.
    t = np.radians(-12.0)
    a, b = F.as_phone_scan(np.array([[0.0, 0.0, 0.0]], np.float32))[0, [0, 2]]
    ox, oy = np.cos(t) * a - np.sin(t) * -b, np.sin(t) * a + np.cos(t) * -b
    return {"model": model, "report": report, "map": map_file, "place": lambda X, Y: np.array([X + ox, Y + oy])}


@pytest.fixture(scope="module")
def high(tmp_path_factory):
    return made(tmp_path_factory, None)


@pytest.fixture(scope="module")
def low(tmp_path_factory):
    return made(tmp_path_factory, 1.4)


def to_wall(model, p) -> float:
    """How far a map point is from the nearest wall's body. 0 inside one."""
    best = np.inf
    for w in model["walls"]:
        a, b = np.array(w["a"]), np.array(w["b"])
        s = np.clip((p - a) @ (b - a) / max((b - a) @ (b - a), 1e-12), 0, 1)
        best = min(best, max(0.0, float(np.hypot(*(p - a - s * (b - a)))) - w["t"] / 2))
    return best


def inside(shape, p) -> bool:
    return s2model.inside_ring(np.array(shape["outline"]), *p) and not any(s2model.inside_ring(np.array(h), *p) for h in shape.get("holes", []))


def missing_walls(scene):
    """The stretches of true wall with no model wall on them, as (from, to, share missing)."""
    out = []
    for a, b in F.TRUTH["walls"]:
        ks = np.linspace(0.04, 0.96, 30)
        far = [k for k in ks if to_wall(scene["model"], scene["place"](a[0] + k * (b[0] - a[0]), a[1] + k * (b[1] - a[1]))) > 0.08]
        if len(far) > 0.1 * len(ks):
            out.append((a, b, round(len(far) / len(ks), 2)))
    return out


@pytest.mark.parametrize("which", ["high", "low"])
def test_walls_are_where_walls_are(which, request):
    scene = request.getfixturevalue(which)
    assert missing_walls(scene) == []


@pytest.mark.parametrize("which", ["high", "low"])
def test_the_doors_stay_open(which, request):
    scene = request.getfixturevalue(which)
    for x, y in F.TRUTH["doors"]:
        assert to_wall(scene["model"], scene["place"](x, y)) > 0.2, f"a wall in the door at {x, y}"


@pytest.mark.parametrize("which", ["high", "low"])
def test_where_the_scan_ends_no_wall_is_drawn(which, request):
    scene = request.getfixturevalue(which)
    for x, y in F.TRUTH["open"]:
        assert to_wall(scene["model"], scene["place"](x, y)) > 0.3, f"a wall across the scan's edge at {x, y}"
    # The floor goes on to where the scan ends: past the building's west wall into the corridor, and into E's seen part.
    assert any(inside(f, scene["place"](-0.6, 6.0)) for f in scene["model"]["floor"])
    assert any(inside(f, scene["place"](17.0, 9.5)) for f in scene["model"]["floor"])


@pytest.mark.parametrize("which", ["high", "low"])
def test_open_floor_is_free(which, request):
    scene = request.getfixturevalue(which)
    for x, y in F.TRUTH["free"]:
        p = scene["place"](x, y)
        assert to_wall(scene["model"], p) > 0.3, f"a wall on open floor at {x, y}"
        assert not any(inside(t, p) for t in scene["model"]["things"]), f"a thing on open floor at {x, y}"


def test_furniture_is_low_blocks(high):
    model, place = high["model"], high["place"]
    for name, (x, y) in F.TRUTH["things"].items():
        holding = [t for t in model["things"] if inside(t, place(x, y))]
        assert len(holding) == 1 and holding[0]["h"] <= 1.0, f"{name} is not one low block"
        assert to_wall(model, place(x, y)) > 0.0, f"{name} is drawn as a wall"


def test_the_glass_is_closed_by_the_wall_over_it(high):
    """The LiDAR sees no glass: only the frame under it and the wall above. The model closes it, as the map does."""
    model, place = high["model"], high["place"]
    x, y = F.TRUTH["glass"]
    assert to_wall(model, place(x, y)) < 0.05


def test_a_low_scan_says_so(low, high):
    assert low["model"]["walls_from"]["wall_top"] == 1.1 and low["model"]["note"].startswith("A low scan")
    assert high["model"]["walls_from"]["wall_top"] == 2.0 and "note" not in high["model"]


def test_one_floor_and_thin_walls(high):
    model = high["model"]
    assert len(model["floor"]) == 1
    # The walls between rooms are 0.12 m thick, seen from both sides: one wall each, as thick as that.
    inner = [w for w in model["walls"] if abs(w["t"] - F.T) < 0.04]
    assert len(inner) >= 6
    assert all(w["t"] <= 0.2 for w in model["walls"])
