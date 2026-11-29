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
    assert s2model.main([str(scan), "--map", str(room["yaml"]), "--out", str(tmp_path / "out"), "--picture", str(tmp_path / "over.png"), "--compare", str(tmp_path / "both.png")]) == 0
    said = capsys.readouterr().out
    assert (tmp_path / "both.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and "compare" in said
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
    # A map with no floor and a scan with no walls: nothing to draw, and it says so.
    empty = s2model.MapFile(room["map"].matrix, room["map"].origin, room["map"].resolution, np.zeros_like(room["map"].cells))
    with pytest.raises(s2model.ModelError, match="nothing to draw"):
        s2model.build_model(room["points"][np.abs(room["points"][:, 2]) < 0.05], None, empty)


# --- a scan that does not reach the wall top: never no model -----------------------------------------


def test_a_full_scan_keeps_the_wall_top_asked_for(room):
    """The room reaches its ceiling: walls are read to above 2 m, as always, and there is no note for the panel."""
    model = room["model"]
    assert model["walls_from"]["wall_top"] == 2.0 and model["walls_from"]["asked"] == 2.0 and model["walls_from"]["why"] is None
    assert model["walls_from"]["reach"] > 2.4 and "note" not in model
    assert any(line.startswith("height     the scan reaches") and "not 2" not in line for line in room["report"])


def test_the_wall_top_comes_from_how_high_the_scan_reaches():
    assert s2model.choose_wall_top(2.0, 3.1) == (2.0, None)
    assert s2model.choose_wall_top(2.0, 2.2)[0] == 2.0  # just enough: seen 0.2 m above it
    used, why = s2model.choose_wall_top(2.0, 1.39)
    assert used == 1.1 and "1.39 m" in why and "above 1.1 m" in why
    assert s2model.choose_wall_top(2.0, 1.2)[0] == 1.0
    assert s2model.choose_wall_top(2.0, 0.5)[0] == s2model.LOWEST_TOP  # never under a counter's height
    assert s2model.choose_wall_top(1.0, 1.39) == (1.0, None)  # a wall top asked for low stays


def test_the_reach_is_the_height_under_which_nearly_all_points_lie(room):
    points = room["points"]
    assert abs(s2model.scan_reach(points, room["map"]) - np.percentile(points[points[:, 2] >= 0, 2], 99.5)) < 0.05
    low = points[points[:, 2] < 1.4]
    assert 1.3 < s2model.scan_reach(low, room["map"]) < 1.4
    # Points off the map do not count: a stray point high above is no wall.
    stray = np.concatenate([low, np.full((len(low) // 10, 3), [500.0, 500.0, 9.0], np.float32)])
    assert s2model.scan_reach(stray, room["map"]) == s2model.scan_reach(low, room["map"])


def test_a_scan_from_a_phone_held_low_still_gets_its_walls(room):
    """The room seen to 1.4 m only, as from a phone held low: the walls are read to above 1.1 m, and the model says so."""
    place = room["place"]
    model, report = s2model.build_model(room["points"][room["points"][:, 2] < 1.4], None, room["map"])
    assert model["walls_from"] == {"wall_top": 1.1, "asked": 2.0, "reach": model["walls_from"]["reach"], "why": model["walls_from"]["why"]}
    assert "1.1 m" in model["walls_from"]["why"] and 1.3 < model["walls_from"]["reach"] < 1.4
    assert model["note"].startswith("A low scan:") and "1.1 m" in model["note"] and model["note"].endswith(".")
    assert any(line.startswith("note       A low scan") for line in report)
    X, Y, _ = R.SIZE
    for a, b in (((0, 0), (0, Y)), ((X, 0), (X, Y)), ((0, Y), (X, Y)), ((0, 0), (R.DOOR[0], 0)), ((R.DOOR[1], 0), (X, 0))):
        for k in np.linspace(0.05, 0.95, 20):
            assert to_wall(model, place(a[0] + k * (b[0] - a[0]), a[1] + k * (b[1] - a[1]))) < 0.05, f"no wall at the room's {a} to {b}"
    for x in np.linspace(R.DOOR[0] + 0.12, R.DOOR[1] - 0.12, 8):
        assert to_wall(model, place(x, 0.0)) > 0.05, "a wall stands in the doorway"
    # The cabinet (1.8 m) reaches over the scan's top: in a low scan it cannot be told from a wall. Said in docs/mapping.md.
    assert model["height"] < 1.6  # the ceiling was not seen: the walls are as high as what was seen


def test_a_scan_with_nothing_upright_gets_the_floor_alone(room):
    floor_only = room["points"][np.abs(room["points"][:, 2]) < 0.05]
    model, report = s2model.build_model(floor_only, None, room["map"])
    assert model["walls"] == [] and len(model["floor"]) == 1
    assert model["note"].startswith("No walls:") and "floor" in model["note"]
    assert model["walls_from"]["why"].startswith("no walls:")
    assert any(line.startswith("walls      none:") for line in report)
    lo = np.array(model["floor"][0]["outline"]).min(axis=0)
    assert np.allclose(model["min"][:2], lo, atol=0.001)


def test_the_command_line_makes_a_model_of_a_low_scan_and_ends_with_0(room, tmp_path, capsys):
    scan = tmp_path / "low.ply"
    room_points = R.as_phone_scan(R.make_room())
    # Cut in the map's frame: the scan's own frame is turned and moved (tests/room.py, as_phone_scan).
    m = room["map"].matrix
    heights = room_points @ m[2, :3] + m[2, 3]
    R.write_ply(scan, room_points[heights < 1.4])
    assert s2model.main([str(scan), "--map", str(room["yaml"]), "--out", str(tmp_path / "low")]) == 0
    said = capsys.readouterr().out
    assert "walls are read to above 1.1 m, not 2 m" in said and "note       A low scan" in said
    written = json.loads((tmp_path / "low.model.json").read_text())
    assert written["walls_from"]["wall_top"] == 1.1 and written["note"].startswith("A low scan")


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


def test_drifted_courtyard_hall_keeps_courtyard_hole_and_true_reach(tmp_path):
    """A 24 x 16 m corridor loop with +0.45 m non-planar z-drift and a 18 x 10 m unseen central courtyard:
    local floor tracking keeps reach true to the walls' height above local floor, finds straight walls
    on the drifted wings, and keeps the large central courtyard as a floor hole rather than fake floor."""
    rng = np.random.default_rng(11)
    parts = []

    def strip(x0, x1, y0, y1, z_fn, density=800.0):
        n = max(50, int(density * (x1 - x0) * (y1 - y0)))
        x, y = rng.uniform(x0, x1, n), rng.uniform(y0, y1, n)
        return np.stack([x, y, z_fn(x, y) + rng.normal(0.0, 0.005, n)], axis=1)

    def wall(x0, y0, x1, y1, z0_fn, height=1.7, density=600.0):
        n = max(50, int(density * float(np.hypot(x1 - x0, y1 - y0)) * height))
        t = rng.uniform(0.0, 1.0, n)
        x, y = x0 + t * (x1 - x0), y0 + t * (y1 - y0)
        return np.stack([x, y, z0_fn(x, y) + rng.uniform(0.0, height, n)], axis=1)

    z_west = lambda x, y: 0.05 * np.clip(y / 16.0, 0, 1)  # noqa: E731
    z_north = lambda x, y: 0.05 + 0.20 * np.clip(x / 24.0, 0, 1)  # noqa: E731
    z_east = lambda x, y: 0.25 + 0.20 * np.clip((16.0 - y) / 16.0, 0, 1)  # noqa: E731
    z_south = lambda x, y: 0.35 + 0.10 * np.clip(x / 24.0, 0, 1)  # noqa: E731

    parts += [
        strip(0, 3, 0, 16, z_west),
        strip(3, 21, 13, 16, z_north),
        strip(21, 24, 0, 16, z_east),
        strip(0, 21, 0, 3, z_south),
        wall(0, 0, 0, 16, z_west), wall(3, 3, 3, 13, z_west),
        wall(0, 16, 24, 16, z_north), wall(3, 13, 21, 13, z_north),
        wall(24, 0, 24, 16, z_east), wall(21, 3, 21, 13, z_east),
        wall(0, 0, 24, 0, z_south), wall(3, 3, 21, 3, z_south),
    ]
    pts = np.concatenate(parts)
    fm = s2map.build_map(pts, resolution=0.1, up="+z", units="m", yaw=0.0)
    s2map.write_map(fm, tmp_path / "hall", "hall.ply")
    map_file = s2model.read_map(tmp_path / "hall.yaml")
    mpts, _ = s2model.to_map(map_file.matrix, pts.astype(np.float32))
    model, report = s2model.build_model(mpts, None, map_file, source="hall.ply")

    assert any(line.startswith("drift") for line in report)
    # True wall height is 1.7 m above local floor; without local floor correction, +0.45 m drift inflates reach to ~2.1 m.
    assert model["walls_from"]["reach"] < 1.85
    assert len(model["walls"]) >= 6
    # The 18 x 10 m central courtyard (180 m^2) must remain a hole, not filled indoor floor.
    assert len(model["floor"]) == 1 and len(model["floor"][0]["holes"]) >= 1
    assert not inside(model["floor"][0], np.array([12.0, 8.0]))
    # Open corridors on all four sides are inside the floor polygon and free of fake things.
    for pt in ((1.5, 8.0), (12.0, 14.5), (22.5, 8.0), (12.0, 1.5)):
        assert inside(model["floor"][0], np.array(pt))
        assert not any(inside(t, np.array(pt)) for t in model["things"])
