"""scripts/scan-to-map.py: the PLY reader, finding up, units and floor, and the map itself.

The room is generated (tests/room.py); its true shape is known, so each
cell of the map can be checked. The reader tests write their files by hand,
byte by byte, so the reader is not checked against our own writer only.
"""

import importlib.util
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest
import yaml

import room as R

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("scan_to_map", ROOT / "scripts" / "scan-to-map.py")
s2m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = s2m  # dataclasses look the module up by name
spec.loader.exec_module(s2m)

YAW, SHIFT, EYE = 20.0, (1.7, -0.9), 1.3
POINTS = [(1.5, -2.25, 3.0), (0.125, 7.5, -1.0), (-4.0, 0.5, 0.25)]


@pytest.fixture(scope="module")
def flat():
    """The room, z up, floor at 0, metres."""
    return R.make_room()


@pytest.fixture(scope="module")
def scan(flat):
    """The room as the phone gives it: y up, turned 20 degrees, the floor at y = -1.3."""
    return R.as_phone_scan(flat, YAW, SHIFT, EYE)


def turned(x, y, deg):
    t = np.radians(deg)
    return np.cos(t) * x - np.sin(t) * y, np.sin(t) * x + np.cos(t) * y


def at(fm, x, y):
    row, col = fm.cell(x, y)
    return int(fm.grid[row, col])


def around(fm, x, y, r=1):
    row, col = fm.cell(x, y)
    return set(fm.grid[row - r : row + r + 1, col - r : col + r + 1].ravel().tolist())


def check_room(fm, place):
    """place(X, Y) gives the map point of the room's point (X, Y)."""
    X, Y, _ = R.SIZE
    assert at(fm, *place(2.5, 2.0)) == s2m.FREE  # the middle of the floor
    assert at(fm, *place(-0.5, 2.0)) == s2m.UNKNOWN  # behind a wall
    assert at(fm, *place(2.5, Y + 0.5)) == s2m.UNKNOWN
    for wall in ((0.0, 1.5), (X, 2.0), (2.5, Y), (1.5, 0.0), (4.7, 0.0)):
        assert s2m.OCCUPIED in around(fm, *place(*wall)), f"no wall at {wall}"
    # The doorway: open, the floor seen through it, a wall on both sides of it.
    door = (R.DOOR[0] + R.DOOR[1]) / 2
    assert around(fm, *place(door, 0.0)) == {s2m.FREE}
    assert at(fm, *place(door, -0.3)) == s2m.FREE
    assert s2m.OCCUPIED in around(fm, *place(R.DOOR[0] - 0.15, 0.0))
    # The cabinet: its faces are in the way, its inside was never seen.
    assert s2m.OCCUPIED in around(fm, *place(R.CABINET[1], 3.4))
    assert s2m.OCCUPIED in around(fm, *place(0.3, R.CABINET[2]))
    assert at(fm, *place(0.3, 3.4)) == s2m.UNKNOWN
    # The table: the top is above the cut, so only the legs are in the way.
    assert at(fm, *place(4.0, 3.0)) == s2m.FREE
    for lx in (R.TABLE[0], R.TABLE[1] - R.LEG):
        for ly in (R.TABLE[2], R.TABLE[3] - R.LEG):
            assert s2m.OCCUPIED in around(fm, *place(lx + R.LEG / 2, ly + R.LEG / 2)), f"no table leg at {lx}, {ly}"
    # The low box is under the cut: not in the way, but no floor seen there either.
    assert at(fm, *place(1.2, 0.7)) == s2m.UNKNOWN
    # Mirrored, the cabinet would be at the right and the table at the left.
    assert at(fm, *place(X - 0.2, 3.7)) == s2m.FREE
    assert s2m.OCCUPIED not in around(fm, *place(1.2, 3.0), r=2)


def ply(fmt, body_before=b"", body=b"", extra_header=""):
    header = (
        f"ply\nformat {fmt} 1.0\ncomment made by hand\n{extra_header}"
        f"element vertex {len(POINTS)}\nproperty double x\nproperty float y\nproperty float z\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\nproperty float nx\n"
        "element face 1\nproperty list uchar int vertex_indices\n"
        "end_header\n"
    )
    return header.encode("ascii") + body_before + body


# --- the reader ----------------------------------------------------------------


def test_reads_ascii_ply(tmp_path):
    body = "".join(f"{x} {y} {z} 10 20 30 0.5\n" for x, y, z in POINTS) + "3 0 1 2\n"
    for name, data in (("unix.ply", ply("ascii", body=body.encode())), ("dos.ply", ply("ascii", body=body.encode()).replace(b"\n", b"\r\n"))):
        (tmp_path / name).write_bytes(data)
        cloud = s2m.read_ply(tmp_path / name)
        assert cloud.points.tolist() == [list(p) for p in POINTS]
        assert "ascii" in cloud.info and "3 points" in cloud.info


@pytest.mark.parametrize("fmt,order", [("binary_little_endian", "<"), ("binary_big_endian", ">")])
def test_reads_binary_ply(tmp_path, fmt, order):
    # An element before the vertices must be skipped; the face list after them is not read.
    cam = "element camera 2\nproperty float focal\nproperty int viewportx\n"
    before = struct.pack(order + "fi", 1.5, 640) * 2
    body = b"".join(struct.pack(order + "dffBBBf", x, y, z, 10, 20, 30, 0.5) for x, y, z in POINTS)
    body += struct.pack(order + "Biii", 3, 0, 1, 2)
    path = tmp_path / "scan.ply"
    path.write_bytes(ply(fmt, before, body, extra_header=cam))
    assert s2m.read_ply(path).points.tolist() == [list(p) for p in POINTS]


def test_reader_says_what_is_wrong(tmp_path):
    def error(name, data):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(s2m.ScanError) as e:
            s2m.read_cloud(tmp_path / name)
        return str(e.value)

    assert "not a PLY" in error("a.ply", b"solid mesh\n")
    assert "ends after 1 of 3" in error("b.ply", ply("binary_little_endian", body=struct.pack("<dffBBBf", 1, 2, 3, 0, 0, 0, 0)))
    assert "no x, y, z" in error("c.ply", b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float a\nend_header\n1\n")
    assert "too few" in error("d.ply", ply("ascii", body=b"1 2 3 0 0 0 0\n" * 3))
    assert ".pcd" in error("e.pcd", b"# .PCD v0.7\n")  # no PCD reader yet: it must say so, not guess


def test_our_own_ply_writer_round_trips(tmp_path, scan):
    for fmt in ("ascii", "binary_little_endian", "binary_big_endian"):
        R.write_ply(tmp_path / "r.ply", scan[:2000], fmt=fmt)
        assert np.allclose(s2m.read_cloud(tmp_path / "r.ply").points, scan[:2000], atol=1e-4)


# --- up, units, floor ------------------------------------------------------------


def test_finds_the_up_axis(flat, scan):
    assert s2m.detect_up_axis(scan)[0] == 1  # the phone's y
    assert s2m.detect_up_axis(flat)[0] == 2
    assert s2m.detect_up_axis(flat[:, [2, 0, 1]])[0] == 0


def test_finds_the_units():
    assert s2m.detect_units(2.6) == "m"
    assert s2m.detect_units(260.0) == "cm"
    assert s2m.detect_units(2600.0) == "mm"
    assert s2m.detect_units(0.9) == "m"  # a scan with no ceiling


def test_finds_the_floor_not_the_lowest_point(scan):
    rng = np.random.default_rng(5)
    stray = np.stack([rng.uniform(1, 5, 300), rng.uniform(-2.4, -1.6, 300), rng.uniform(-4, 0, 300)], axis=1)  # e.g. a mirror
    sign, floor, _ = s2m.detect_floor(np.concatenate([scan, stray])[:, 1])
    assert sign == 1 and abs(floor - -EYE) < 0.02
    # Told that up is the other way, the floor is the level at the other end.
    sign, floor, _ = s2m.detect_floor(scan[:, 1], -1)
    assert sign == -1 and abs(floor - (R.SIZE[2] - EYE)) < 0.02


def test_one_flat_level_is_the_floor_wherever_it_is(flat):
    no_ceiling = flat[flat[:, 2] < 1.5]
    assert s2m.detect_floor(no_ceiling[:, 2])[0] == 1
    sign, floor, _ = s2m.detect_floor(-no_ceiling[:, 2])
    assert sign == -1 and abs(floor) < 0.02


def test_report_says_what_was_detected(scan):
    text = "\n".join(s2m.build_map(scan).report)
    assert "up axis    +y (detected" in text
    assert "units      m (detected" in text
    assert "floor      -1.3" in text.replace("-1.29", "-1.3") and "turn       -20." in text


# --- the map -----------------------------------------------------------------------


def test_room_in_the_scans_own_frame(scan):
    # yaw 0: map x = scan x, map y = -scan z. A room point is where the scan put it.
    fm = s2m.build_map(scan, yaw=0)
    check_room(fm, lambda X, Y: tuple(np.add(turned(X, Y, YAW), SHIFT)))
    assert fm.origin[2] == 0.0


def test_walls_are_put_square(scan):
    fm = s2m.build_map(scan)
    ox, oy = turned(*SHIFT, -YAW)  # where the room's corner lands after the turn back
    check_room(fm, lambda X, Y: (X + ox, Y + oy))
    h, w = fm.grid.shape
    assert abs(w * fm.resolution - (R.SIZE[0] + 1.0)) <= 0.15  # the room and a 0.5 m margin
    assert abs(h * fm.resolution - (R.SIZE[1] + 0.6 + 1.0)) <= 0.15  # and the floor past the door


def test_matrix_takes_a_scan_point_to_its_cell(flat, scan):
    fm = s2m.build_map(scan)
    leg = np.array([R.TABLE[0] + R.LEG / 2, R.TABLE[2] + R.LEG / 2, 0.35])  # on a table leg, in the cut
    x, y, height, _ = fm.matrix @ np.append(R.as_phone_scan(leg[None], YAW, SHIFT, EYE)[0], 1.0)
    assert abs(height - 0.35) < 0.02
    assert s2m.OCCUPIED in around(fm, x, y)
    # The lower-left corner of the picture is the origin; the top row is the largest y.
    assert fm.cell(fm.origin[0] + 0.01, fm.origin[1] + 0.01) == (fm.grid.shape[0] - 1, 0)
    assert np.isclose(np.linalg.det(fm.matrix[:3, :3]), 1.0)  # a turn, not a mirror


def test_same_map_from_z_up_centimetres(flat, scan):
    x, y = turned(flat[:, 0], flat[:, 1], YAW)
    z_up_cm = np.stack([x + SHIFT[0], y + SHIFT[1], flat[:, 2] + 0.4], axis=1) * 100
    a, b = s2m.build_map(scan), s2m.build_map(z_up_cm)
    assert "up axis    +z" in b.report[0] and "units      cm" in b.report[1]
    assert a.grid.shape == b.grid.shape and np.allclose(a.origin, b.origin)
    assert (a.grid == b.grid).mean() > 0.995
    check_room(b, lambda X, Y: tuple(np.add((X, Y), turned(*SHIFT, -YAW))))


def test_overrides(flat, scan):
    # Upside down and in inches: nothing in the data says so. The options do.
    odd = scan * [1, -1, 1] / 0.0254
    fm = s2m.build_map(odd, up="-y", units="in", floor=EYE / 0.0254, yaw=0)
    assert "given with --up" in fm.report[0] and "given with --units" in fm.report[1] and "given with --floor" in fm.report[2]
    # Flipping y mirrors the room; -y up gives map y = +scan z.
    assert at(fm, *np.add(turned(2.5, 2.0, YAW), SHIFT) * [1, -1]) == s2m.FREE
    assert s2m.OCCUPIED in around(fm, *np.add(turned(0.0, 1.5, YAW), SHIFT) * [1, -1])
    with pytest.raises(s2m.ScanError):
        s2m.build_map(scan, up="w")
    with pytest.raises(s2m.ScanError):
        s2m.build_map(scan, units="yards")


def test_cut_height_and_resolution(scan):
    place = lambda X, Y: tuple(np.add((X, Y), turned(*SHIFT, -YAW)))  # noqa: E731
    high = s2m.build_map(scan, z_min=0.6, z_max=0.9)  # the table top is at 0.75
    assert at(high, *place(4.0, 3.0)) == s2m.OCCUPIED
    low = s2m.build_map(scan, z_min=0.08, z_max=0.2)  # now the low box is in the way
    assert s2m.OCCUPIED in around(low, *place(R.LOW_BOX[0], 0.7))
    coarse = s2m.build_map(scan, resolution=0.1)
    fine = s2m.build_map(scan)
    assert abs(coarse.grid.shape[1] * 0.1 - fine.grid.shape[1] * 0.05) <= 0.2
    check_room(coarse, place)
    with pytest.raises(s2m.ScanError, match="no points between"):
        s2m.build_map(scan, z_min=5.0, z_max=6.0)


def test_leaning_floor_is_levelled(scan):
    leaning = scan.copy()
    leaning[:, 1] += np.tan(np.radians(1.5)) * scan[:, 0]  # 16 cm from one end of the room to the other
    fm = s2m.build_map(leaning, yaw=0)
    lean = float(fm.report[2].split("leaning ")[1].split(" deg")[0])
    assert abs(lean - 1.5) < 0.05 and "levelled" in fm.report[2]
    check_room(fm, lambda X, Y: tuple(np.add(turned(X, Y, YAW), SHIFT)))
    # Not levelled, part of the floor leaves the thin layer that counts as floor.
    kept = s2m.build_map(leaning, yaw=0, level=False)
    assert "taken as level" in kept.report[2]
    assert (kept.grid == s2m.FREE).sum() < 0.95 * (fm.grid == s2m.FREE).sum()


# --- the files ---------------------------------------------------------------------


def read_png(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h, depth, colour = struct.unpack(">IIBB", data[16:26])
    assert (depth, colour) == (8, 0)  # 8-bit grey
    pos, idat = 8, b""
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos : pos + 8])
        assert zlib.crc32(data[pos + 4 : pos + 8 + n]) == struct.unpack(">I", data[pos + 8 + n : pos + 12 + n])[0]
        if kind == b"IDAT":
            idat += data[pos + 8 : pos + 8 + n]
        pos += 12 + n
    rows = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(h, w + 1)
    assert not rows[:, 0].any()
    return rows[:, 1:]


def test_writes_a_map_server_map(tmp_path, scan):
    fm = s2m.build_map(scan)
    png, yml = s2m.write_map(fm, tmp_path / "out" / "room", "room.ply")
    assert (png.name, yml.name) == ("room.png", "room.yaml")
    assert np.array_equal(read_png(png), fm.grid)
    meta = yaml.safe_load(yml.read_text())
    assert set(meta) == {"image", "resolution", "origin", "negate", "occupied_thresh", "free_thresh"}
    assert meta["image"] == "room.png" and meta["resolution"] == 0.05 and meta["negate"] == 0
    assert np.allclose(meta["origin"], fm.origin, atol=1e-6)
    # map_server reads a pixel v as p = (255 - v) / 255.
    p = lambda v: (255 - v) / 255  # noqa: E731
    assert p(s2m.OCCUPIED) > meta["occupied_thresh"]
    assert p(s2m.FREE) < meta["free_thresh"]
    assert meta["free_thresh"] < p(s2m.UNKNOWN) < meta["occupied_thresh"]
    assert set(np.unique(fm.grid)) == {s2m.OCCUPIED, s2m.FREE, s2m.UNKNOWN}


def test_command_line(tmp_path, scan, capsys):
    R.write_ply(tmp_path / "room.ply", scan)
    assert s2m.main([str(tmp_path / "room.ply"), "-o", str(tmp_path / "m"), "--resolution", "0.1"]) == 0
    out = capsys.readouterr().out
    assert "up axis    +y" in out and "units      m" in out and "floor" in out
    assert yaml.safe_load((tmp_path / "m.yaml").read_text())["resolution"] == 0.1
    assert read_png(tmp_path / "m.png").shape[1] > 50
    assert s2m.main([str(tmp_path / "missing.ply")]) == 1
    assert "scan-to-map:" in capsys.readouterr().err


# --- a scan from our own app: the map carries the place frame -------------------------

APP_HEADER = [  # as phone/MedbotPhone/App/AppModel.swift (exportScan) writes it
    "medbot phone scan, app 0.1.0, iPhone17,2",
    "frame: ARKit world, right-handed, y up along gravity, metres",
    "session 3F2504E0-4F89-41D3-9A0C-0305E82C3301",
    "saved_place yes: the same frame as poses sent with map relocalized",
    "points: LiDAR depth, high confidence, at most one in each 0.02 m cube",
]


def app_ply(path, points, comments=APP_HEADER):
    """A binary PLY as the app's PointCloud.ply writes it: the comments, then x y z as little-endian floats."""
    header = "ply\nformat binary_little_endian 1.0\n" + "".join(f"comment {c}\n" for c in comments)
    header += f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    path.write_bytes(header.encode() + np.asarray(points, dtype="<f4").tobytes())
    return path


def test_the_apps_header_is_recognised():
    app = s2m.app_scan(APP_HEADER)
    assert app.source.startswith("medbot phone scan") and app.y_up_metres
    assert (app.session, app.saved_place, app.place) == ("3f2504e0-4f89-41d3-9a0c-0305e82c3301", True, None)
    no = s2m.app_scan([*APP_HEADER[:3], "saved_place no: the frame of this session only", "session none"])
    assert no.saved_place is False and no.session is None
    with_place = s2m.app_scan([*APP_HEADER, "place 9B2C4F1A-0000-4000-8000-000000000001"])
    assert with_place.place == "9b2c4f1a-0000-4000-8000-000000000001"
    for other in ([], ["PCL generated"], ["a generated room"], ["Scaniverse export", "session 3F2504E0-4F89-41D3-9A0C-0305E82C3301"]):
        assert s2m.app_scan(other) is None


def test_a_map_from_the_app_carries_the_transform_from_the_place_frame(tmp_path, scan, capsys):
    app_ply(tmp_path / "medbot-scan.ply", scan)
    assert s2m.main([str(tmp_path / "medbot-scan.ply"), "-o", str(tmp_path / "m"), "--yaw", "37"]) == 0
    out = capsys.readouterr().out
    assert "our phone app" in out and "the saved place's frame" in out
    assert "up axis    +y (from the scan's header)" in out and "units      m (from the scan's header)" in out
    meta = yaml.safe_load((tmp_path / "m.yaml").read_text())
    # Additive: map_server's keys are all there, as before, and one more.
    assert set(meta) == {"image", "resolution", "origin", "negate", "occupied_thresh", "free_thresh", "medbot_place"}
    place = meta["medbot_place"]
    assert place["frame"] == "arkit_world" and place["saved_place"] is True and place["place"] is None
    assert place["session"] == "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
    assert (place["up"], place["map_x"], place["map_y"], place["turn_deg"], place["metres_per_unit"]) == ("+y", "+x", "-z", pytest.approx(37.0), 1)
    # The matrix is the one the points went through: a table leg seen in the scan lands on its cell.
    fm = s2m.build_map(scan, up="+y", units="m", yaw=37)
    m = np.array(place["matrix"])
    assert np.allclose(m, fm.matrix, atol=1e-8)
    leg = np.array([R.TABLE[0] + R.LEG / 2, R.TABLE[2] + R.LEG / 2, 0.35])
    x, y, height, _ = m @ np.append(R.as_phone_scan(leg[None], YAW, SHIFT, EYE)[0], 1.0)
    assert abs(height - 0.35) < 0.02 and s2m.OCCUPIED in around(fm, x, y)


@pytest.mark.parametrize("yaw", [None, 0.0, -75.0])
def test_the_words_in_medbot_place_match_what_the_script_did(scan, yaw):
    fm = s2m.build_map(scan, up="+y", units="m", yaw=yaw)
    lines = s2m.place_lines(fm, s2m.app_scan(APP_HEADER))
    place = yaml.safe_load("\n".join(lines))["medbot_place"]
    # Rebuild the floor part of the matrix from the words alone: map = turn(turn_deg) . (scan map_x, scan map_y).
    t = np.radians(place["turn_deg"])
    rows = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]]) @ np.stack([s2m.axis_vector(place["map_x"]), s2m.axis_vector(place["map_y"])])
    assert np.allclose(rows, np.array(place["matrix"])[:2, :3], atol=1e-8)
    if yaw is None:
        assert place["turn_deg"] == pytest.approx(np.degrees(fm.axes["turn"]))  # the turn the script found


def test_a_scan_not_in_a_saved_place_says_so_and_other_scans_get_no_key(tmp_path, scan, capsys):
    header = [*APP_HEADER[:3], "saved_place no: the frame of this session only", APP_HEADER[4]]
    app_ply(tmp_path / "loose.ply", scan, header)
    assert s2m.main([str(tmp_path / "loose.ply"), "-o", str(tmp_path / "loose")]) == 0
    assert "medbot cannot place the phone by itself" in capsys.readouterr().out
    assert yaml.safe_load((tmp_path / "loose.yaml").read_text())["medbot_place"]["saved_place"] is False
    R.write_ply(tmp_path / "other.ply", scan)  # "comment a generated room": not our app
    assert s2m.main([str(tmp_path / "other.ply"), "-o", str(tmp_path / "other")]) == 0
    assert "medbot_place" not in (tmp_path / "other.yaml").read_text()


def test_up_given_by_hand_wins_over_the_header_and_is_flagged(tmp_path, scan, capsys):
    app_ply(tmp_path / "s.ply", scan)
    assert s2m.main([str(tmp_path / "s.ply"), "-o", str(tmp_path / "s"), "--up=-y"]) == 0
    out = capsys.readouterr().out
    assert "up axis    -y (given with --up)" in out and "will not place the phone by itself" in out
    assert yaml.safe_load((tmp_path / "s.yaml").read_text())["medbot_place"]["up"] == "-y"


# --- a scan thinned to 4 cm cubes (the app since 2026-11-28) -------------------------------


def thin(points: np.ndarray, voxel: float) -> np.ndarray:
    """The app's rule (PointCloud.add): the first point in each cube, in the order seen."""
    _, first = np.unique(np.floor(points / voxel).astype(np.int64), axis=0, return_index=True)
    return points[np.sort(first)]


def test_the_apps_cube_is_read_and_a_floor_cell_needs_fewer_points_in_bigger_cubes():
    assert s2m.app_scan(APP_HEADER).voxel == 0.02
    four = [c.replace("0.02 m cube", "0.04 m cube") for c in APP_HEADER]
    assert s2m.app_scan(four).voxel == 0.04
    assert s2m.app_scan(APP_HEADER[:4]).voxel is None  # an older header: no cube said
    assert [s2m.floor_points(v) for v in (None, 0.01, 0.02, 0.03, 0.04, 0.05)] == [3, 3, 3, 1, 1, 1]
    assert s2m.floor_points(0.04, wall_points=8) == 2


def test_a_scan_in_4_cm_cubes_gives_the_map_of_one_in_2_cm_cubes(tmp_path, scan, capsys):
    grids = {}
    for voxel in (0.02, 0.04):
        header = [c.replace("0.02 m cube", f"{voxel} m cube") for c in APP_HEADER]
        app_ply(tmp_path / f"{voxel}.ply", thin(scan, voxel), header)
        assert s2m.main([str(tmp_path / f"{voxel}.ply"), "-o", str(tmp_path / f"m{voxel}"), "--yaw", "-20"]) == 0
        grids[voxel] = world_cells(tmp_path / f"m{voxel}")
    out = capsys.readouterr().out
    assert "a wall cell needs 3 points, a floor cell 1: the scan keeps one point in each 0.04 m cube" in out
    two, four = grids[0.02], grids[0.04]
    # 93 % here (the generated room's floor is thinner than a real one); the two real
    # floor scans of 2026-11-28 gave 107 % and 108 % (docs/mapping.md, "4 cm cubes").
    assert len(four[s2m.FREE]) >= 0.9 * len(two[s2m.FREE])
    # Every wall cell of the 2 cm map has a wall cell on it or next to it in the 4 cm map.
    near = {(x + dx, y + dy) for x, y in four[s2m.OCCUPIED] for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    assert len(two[s2m.OCCUPIED] & near) >= 0.97 * len(two[s2m.OCCUPIED])
    # Without the rule (3 points for the floor as for a wall), the 4 cm floor would fall apart.
    app_ply(tmp_path / "strict.ply", thin(scan, 0.04), [c.replace("0.02 m cube", "0.04 m cube") for c in APP_HEADER])
    assert s2m.main([str(tmp_path / "strict.ply"), "-o", str(tmp_path / "strict"), "--yaw", "-20", "--min-points", "3"]) == 0
    assert len(world_cells(tmp_path / "strict")[s2m.FREE]) < 0.8 * len(two[s2m.FREE])


def world_cells(stem: Path) -> dict[int, set[tuple[int, int]]]:
    """The map's free and wall cells, each as (column, row) from the map frame's origin: two maps compare cell by cell."""
    meta = yaml.safe_load(Path(f"{stem}.yaml").read_text())
    g = read_png(Path(f"{stem}.png"))
    r, (ox, oy) = meta["resolution"], meta["origin"][:2]
    cells = {}
    for value in (s2m.FREE, s2m.OCCUPIED):
        rows, cols = np.nonzero(g == value)
        x = np.floor(ox / r + 0.5).astype(int) + cols
        y = np.floor(oy / r + 0.5).astype(int) + (g.shape[0] - 1 - rows)
        cells[value] = set(zip(x.tolist(), y.tolist()))
    return cells
