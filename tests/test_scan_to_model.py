"""scripts/scan-to-model.py on the generated room (tests/room.py): its walls, its door and its cabinet come out where they are.

The room's true shape is known, so each part of the model can be checked
against it. The map is made by scripts/scan-to-map.py from the same
points, as for a real scan.
"""

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

import room as R

ROOT = Path(__file__).resolve().parents[1]
YAW, SHIFT = 20.0, (1.7, -0.9)  # how tests/room.py turns and moves the room, as a phone would


def script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_for_model_tests", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


s2model = script("scan-to-model")
s2map = script("scan-to-map")


@pytest.fixture(scope="module")
def room(tmp_path_factory):
    """The room as a phone scans it, its map, and the model made of both. Also place(X, Y): where a room point is in the map."""
    folder = tmp_path_factory.mktemp("model-room")
    scan = R.as_phone_scan(R.make_room())
    s2map.write_map(s2map.build_map(scan), folder / "room", "room.ply")
    map_file = s2model.read_map(folder / "room.yaml")
    points, _ = s2model.to_map(map_file.matrix, scan.astype(np.float32))
    model, report = s2model.build_model(points, None, map_file, source="room.ply")
    t = np.radians(-YAW)  # scan-to-map turns the walls square: the room's corner lands here
    ox, oy = np.cos(t) * SHIFT[0] - np.sin(t) * SHIFT[1], np.sin(t) * SHIFT[0] + np.cos(t) * SHIFT[1]
    return {"model": model, "report": report, "map": map_file, "points": points, "yaml": folder / "room.yaml", "place": lambda X, Y: np.array([X + ox, Y + oy])}


def to_wall(model, p) -> float:
    """How far a map point is from the nearest wall's body. 0 inside one."""
    best = np.inf
    for w in model["walls"]:
        a, b = np.array(w["a"]), np.array(w["b"])
        s = np.clip((p - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
        best = min(best, max(0.0, float(np.hypot(*(p - a - s * (b - a)))) - w["t"] / 2))
    return best


def inside(shape, p) -> bool:
    return s2model.inside_ring(np.array(shape["outline"]), *p) and not any(s2model.inside_ring(np.array(h), *p) for h in shape.get("holes", []))


def test_the_four_walls_are_where_they_are(room):
    model, place = room["model"], room["place"]
    X, Y, _ = R.SIZE
    sides = [((0, 0), (0, Y)), ((X, 0), (X, Y)), ((0, Y), (X, Y)), ((0, 0), (R.DOOR[0], 0)), ((R.DOOR[1], 0), (X, 0))]
    for a, b in sides:
        for k in np.linspace(0, 1, 40):
            p = place(a[0] + k * (b[0] - a[0]), a[1] + k * (b[1] - a[1]))
            assert to_wall(model, p) < 0.05, f"no wall at the room's {a} to {b}, {k:.2f} of the way"
    # Five walls and no more: the two beside the door are two, the cabinet and the table are none.
    assert len(model["walls"]) == 5 and all("h" not in w for w in model["walls"])
    # Straight and square, as the map is: each along an axis to a millimetre.
    for w in model["walls"]:
        assert min(abs(w["a"][0] - w["b"][0]), abs(w["a"][1] - w["b"][1])) < 0.001
    assert abs(model["height"] - R.SIZE[2]) < 0.1


def test_the_seen_face_stays_and_the_body_is_behind_it(room):
    """The room was scanned from inside: each wall's inner face is where the scan has it, its body outside the room."""
    model, place = room["model"], room["place"]
    X, Y, _ = R.SIZE
    for inner, outer in (((0.04, 2), (-0.05, 2)), ((X - 0.04, 2), (X + 0.05, 2)), ((2, Y - 0.04), (2, Y + 0.05)), ((1.5, 0.04), (1.5, -0.05))):
        assert to_wall(model, place(*inner)) > 0.0, f"a wall's body reaches into the room at {inner}"
        assert to_wall(model, place(*outer)) == 0.0, f"no wall's body behind its face at {outer}"
    assert all(w["t"] == 0.1 for w in model["walls"])


def test_the_corners_are_closed(room):
    model, place = room["model"], room["place"]
    X, Y, _ = R.SIZE
    for corner in ((0, 0), (X, 0), (0, Y), (X, Y)):
        # Just outside the room's corner, inside both walls' bodies' corner square.
        out = place(corner[0] + (-0.05 if corner[0] == 0 else 0.05), corner[1] + (-0.05 if corner[1] == 0 else 0.05))
        assert to_wall(model, out) == 0.0, f"the corner at {corner} is open"


def test_the_door_stays_open(room):
    model, place = room["model"], room["place"]
    for x in np.linspace(R.DOOR[0] + 0.12, R.DOOR[1] - 0.12, 12):
        assert to_wall(model, place(x, 0.0)) > 0.05, f"a wall stands in the doorway at x = {x:.2f}"
    # Its two sides end at the doorway's edges, to a cell.
    ends = sorted(p[0] - room["place"](0, 0)[0] for w in model["walls"] for p in (w["a"], w["b"]) if abs(p[1] - room["place"](0, -0.05)[1]) < 0.03)
    assert any(abs(e - R.DOOR[0]) < 0.06 for e in ends) and any(abs(e - R.DOOR[1]) < 0.06 for e in ends)


def test_a_narrow_hole_is_closed_and_a_door_is_not(room):
    """The same room with a slit of 0.4 m and a second door of 0.8 m cut into the far wall: only the door stays."""
    place, points = room["place"], room["points"]
    lo, hi = place(1.0, R.SIZE[1]), place(1.4, R.SIZE[1])
    slit = (points[:, 0] > lo[0]) & (points[:, 0] < hi[0]) & (np.abs(points[:, 1] - lo[1]) < 0.05)
    lo, hi = place(2.6, R.SIZE[1]), place(3.4, R.SIZE[1])
    door = (points[:, 0] > lo[0]) & (points[:, 0] < hi[0]) & (np.abs(points[:, 1] - lo[1]) < 0.05) & (points[:, 2] < 2.0)
    # The map says floor was seen through the door: a door is what one sees through.
    cut = room["map"]
    cells = cut.cells.copy()
    c0, c1 = (int((v - cut.origin[0]) / cut.resolution) for v in (lo[0], hi[0]))
    r = int((lo[1] - cut.origin[1]) / cut.resolution)
    cells[r - 1 : r + 3, c0 + 1 : c1] = s2model.FLOOR
    model, _ = s2model.build_model(points[~(slit | door)], None, s2model.MapFile(cut.matrix, cut.origin, cut.resolution, cells))
    assert to_wall(model, place(1.2, R.SIZE[1])) < 0.05, "a hole of 0.4 m was left open"
    assert to_wall(model, place(3.0, R.SIZE[1])) > 0.2, "a door of 0.8 m was closed"


def test_the_cabinet_is_a_thing_not_a_wall(room):
    model, place = room["model"], room["place"]
    x0, x1, y0, y1, _ = R.CABINET
    middle = place((x0 + x1) / 2, (y0 + y1) / 2)
    holding = [t for t in model["things"] if inside(t, middle)]
    assert len(holding) == 1, "the cabinet is not one thing"
    cabinet = holding[0]
    # All of it, its unseen inside too, and not much more: within a quarter of a metre, the grid its outline is drawn on.
    for x, y in ((x0 + 0.1, y0 + 0.1), (x1 - 0.1, y0 + 0.1), (x1 - 0.1, y1 - 0.1), (x0 + 0.1, y1 - 0.1)):
        assert inside(cabinet, place(x, y))
    for x, y in ((x1 + 0.3, 3.4), (0.3, y0 - 0.3), (x1 + 0.3, y0 - 0.3)):
        assert not inside(cabinet, place(x, y))
    # It stops at the walls: nothing of it shows on their far side.
    outline = np.array(cabinet["outline"])
    assert outline[:, 0].min() > place(-0.1, 0)[0] - 0.001 and outline[:, 1].max() < place(0, R.SIZE[1] + 0.1)[1] + 0.001
    assert cabinet["h"] == 1.0  # 1.8 m high: capped
    # Its faces are no walls.
    assert to_wall(model, place(x1, 3.4)) > 0.4


def test_things_are_few_and_only_where_the_map_blocks(room):
    model, place = room["model"], room["place"]
    assert len(model["things"]) == 1  # the cabinet. The table's legs are specks; its top and the low box are not in the way
    for free in ((2.5, 2.0), (4.0, 3.0), (1.2, 0.7), (4.7, 0.4)):
        assert not any(inside(t, place(*free)) for t in model["things"]), f"a thing over free floor at {free}"
    # Every outline is squared off: each side along an axis.
    for t in model["things"]:
        ring = np.array(t["outline"])
        steps = np.abs(np.roll(ring, -1, axis=0) - ring)
        assert (steps.min(axis=1) < 1e-6).all()


def test_the_floor_is_the_room_with_straight_edges(room):
    model, place = room["model"], room["place"]
    assert len(model["floor"]) == 1 and model["floor"][0]["holes"] == []
    floor = model["floor"][0]
    ring = np.array(floor["outline"])
    assert len(ring) == 8  # the room's four corners and the four of the floor past the door
    steps = np.abs(np.roll(ring, -1, axis=0) - ring)
    assert (steps.min(axis=1) < 1e-3).all()  # every edge along an axis
    area = 0.5 * abs(float(np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1])))
    assert abs(area - (R.SIZE[0] * R.SIZE[1] + (R.DOOR[1] - R.DOOR[0]) * 0.6)) < 1.2
    # Floor nobody saw is floor: under the cabinet and the low box. Outside the walls there is none.
    for seen in ((2.5, 2.0), (0.3, 3.4), (1.2, 0.7), ((R.DOOR[0] + R.DOOR[1]) / 2, -0.3)):
        assert inside(floor, place(*seen)), f"no floor at {seen}"
    for out in ((-0.3, 2.0), (2.5, R.SIZE[1] + 0.3), (1.0, -0.3), (R.SIZE[0] + 0.3, 1.0)):
        assert not inside(floor, place(*out)), f"floor outside the room at {out}"
    # It ends under the walls: on their middle lines.
    assert abs(ring[:, 0].min() - place(-0.05, 0)[0]) < 0.01 and abs(ring[:, 1].max() - place(0, R.SIZE[1] + 0.05)[1]) < 0.01


def test_the_same_walls_with_normals(room):
    """A scan with normals: floor, ceiling and table top are told apart by them, and the walls come out the same."""
    points = room["points"]
    flat = np.zeros(len(points), bool)
    for level in (0.0, R.SIZE[2], R.CABINET[4], R.TABLE[4], R.LOW_BOX[4]):
        flat |= np.abs(points[:, 2] - level) < 0.012
    normals = np.where(flat[:, None], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]).astype(np.float32)
    model, _ = s2model.build_model(points, normals, room["map"])
    assert len(model["walls"]) == 5
    for w, v in zip(sorted(model["walls"], key=lambda w: (w["a"], w["b"])), sorted(room["model"]["walls"], key=lambda w: (w["a"], w["b"]))):
        assert np.allclose(w["a"], v["a"], atol=0.03) and np.allclose(w["b"], v["b"], atol=0.03)


def test_the_file_is_small_and_in_the_maps_frame(room, tmp_path):
    model = room["model"]
    path = s2model.write_model(model, tmp_path / "room")
    assert path.name == "room.model.json" and path.stat().st_size < 3000
    assert json.loads(path.read_text()) == model
    assert model["schema"] == "medbot.model/1" and model["source"] == "room.ply"
    lo, hi = room["place"](-0.2, -0.7), room["place"](R.SIZE[0] + 0.2, R.SIZE[1] + 0.2)
    assert lo[0] < model["min"][0] and lo[1] < model["min"][1] and model["max"][0] < hi[0] and model["max"][1] < hi[1]
    assert any("walls" in line and "5 from" in line for line in room["report"])


def test_command_line(room, tmp_path, capsys):
    scan = tmp_path / "room.ply"
    R.write_ply(scan, R.as_phone_scan(R.make_room()))
    assert s2model.main([str(scan), "--map", str(room["yaml"]), "--out", str(tmp_path / "out"), "--picture", str(tmp_path / "over.png")]) == 0
    said = capsys.readouterr().out
    assert "no normals" in said and "walls      5 from" in said and "wrote" in said
    assert json.loads((tmp_path / "out.model.json").read_text())["walls"] == room["model"]["walls"]
    assert (tmp_path / "over.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    # By default it lies beside the map, with the map's name.
    assert s2model.main([str(scan), "--map", str(room["yaml"])]) == 0
    assert room["yaml"].with_name("room.model.json").exists()


def test_the_script_says_what_is_wrong_and_ends_with_1(room, tmp_path, capsys):
    (tmp_path / "plain.yaml").write_text("image: plain.png\nresolution: 0.05\norigin: [0, 0, 0]\n")
    assert s2model.main([str(tmp_path / "none.ply"), "--map", str(tmp_path / "plain.yaml")]) == 1
    assert "no matrix in its comments" in capsys.readouterr().err
    assert s2model.main([str(tmp_path / "none.ply"), "--map", str(room["yaml"])]) == 1
    assert "none.ply" in capsys.readouterr().err
    # A scan of nothing upright: no walls, and it says so.
    floor_only = room["points"][np.abs(room["points"][:, 2]) < 0.05]
    with pytest.raises(s2model.ModelError, match="no wall found"):
        s2model.build_model(floor_only, None, room["map"])


def test_an_outline_runs_along_the_cells_edges():
    """trace(): an L with a hole, and two cells that touch at a corner only."""
    mask = np.zeros((5, 6), bool)
    mask[0:4, 0:4] = True
    mask[1, 1] = False  # a hole
    mask[3, 3] = False  # the L's notch
    mask[4, 5] = True  # alone
    mask[3, 4] = True  # touches the lone cell at a corner, and the L's cell (2, 3) at a corner too
    shapes = sorted(s2model.trace(mask), key=lambda s: -len(s["outline"]))
    assert len(shapes) == 3
    L = shapes[0]
    assert sorted(map(tuple, L["outline"])) == sorted([(0, 0), (4, 0), (4, 3), (3, 3), (3, 4), (0, 4)])
    assert s2model.ring_area(L["outline"]) == 15 and [sorted(map(tuple, h)) for h in L["holes"]] == [[(1, 1), (1, 2), (2, 1), (2, 2)]]
    assert s2model.ring_area(L["holes"][0]) == -1  # a hole runs the other way round
    assert all(s2model.ring_area(s["outline"]) == 1 and not s["holes"] for s in shapes[1:])


def test_the_tools_are_the_scripts_own():
    """numpy and opencv are named in the script's header; opencv is loaded only where used, so reading the file needs numpy only."""
    text = (ROOT / "scripts" / "scan-to-model.py").read_text()
    head = text[: text.index('"""')]
    assert "# /// script" in head and "numpy" in head and "opencv-python-headless" in head
    top_level = [line for line in text.splitlines() if line.startswith(("import ", "from "))]
    assert not any("cv2" in line or "scipy" in line for line in top_level)
