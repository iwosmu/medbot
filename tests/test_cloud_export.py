"""scripts/scan-to-map.py --cloud: the point cloud for the 3D panel, beside the map.

The room is generated (tests/room.py) and each surface has its own colour,
so the cloud can be checked against the room's known shape and against the
map made from the same points. The files are read back here byte by byte,
as docs/panel/CONTRACTS.md section 2 describes them, not through the
script's own code.
"""

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

import room as R
from medbot.panel import load_cloud

ROOT = Path(__file__).resolve().parents[1]
# Its own copy of the script, so this file does not depend on which test file is loaded first.
spec = importlib.util.spec_from_file_location("scan_to_map_cloud", ROOT / "scripts" / "scan-to-map.py")
s2m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = s2m  # dataclasses look the module up by name
spec.loader.exec_module(s2m)

YAW, SHIFT, EYE = 20.0, (1.7, -0.9), 1.3
KEYS = ["schema", "points", "count", "min", "max", "voxel", "ceiling_z", "ranges", "source"]


def turned(x, y, deg):
    t = np.radians(deg)
    return np.cos(t) * x - np.sin(t) * y, np.sin(t) * x + np.cos(t) * y


def place(X, Y):
    """The map point of the room's point (X, Y), once the script has put the walls square."""
    ox, oy = turned(*SHIFT, -YAW)
    return X + ox, Y + oy


def read_files(meta_path):
    """The cloud as a viewer reads it: the facts, the points in metres, the colours."""
    meta = json.loads(meta_path.read_text())
    raw = (meta_path.parent / meta["points"]).read_bytes()
    n = meta["count"]
    q = np.frombuffer(raw, dtype="<u2", count=n * 3).reshape(n, 3)
    rgb = np.frombuffer(raw, dtype=np.uint8, offset=n * 6).reshape(n, 3)
    lo, hi = np.array(meta["min"]), np.array(meta["max"])
    return meta, lo + q / 65535 * (hi - lo), rgb


def cells_of(fm, xy):
    """The (row, column) of each point's cell, as CONTRACTS section 2 has it."""
    col = np.floor((xy[:, 0] - fm.origin[0]) / fm.resolution).astype(int)
    row = fm.grid.shape[0] - 1 - np.floor((xy[:, 1] - fm.origin[1]) / fm.resolution).astype(int)
    return row, col


def grown(mask):
    """The mask and the cells beside it: a voxel's mean may sit one cell from a point's own cell."""
    p = np.pad(mask, 1)
    h, w = mask.shape
    return np.any([p[1 + a : 1 + a + h, 1 + b : 1 + b + w] for a in (-1, 0, 1) for b in (-1, 0, 1)], axis=0)


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """The room through the command line with --cloud: the folder, the map, and the cloud read back."""
    folder = tmp_path_factory.mktemp("cloud")
    room, colours = R.make_coloured_room()
    R.write_ply(folder / "room.ply", R.as_phone_scan(room, YAW, SHIFT, EYE), colours=colours)
    assert s2m.main([str(folder / "room.ply"), "-o", str(folder / "room"), "--cloud"]) == 0
    fm = s2m.build_map(s2m.read_cloud(folder / "room.ply").points)
    return folder, fm, *read_files(folder / "room.cloud.json")


# --- the two files ---------------------------------------------------------------


def test_files_are_as_the_contract_says(made):
    folder, _, meta, xyz, _ = made
    assert list(meta) == KEYS
    assert meta["schema"] == "medbot.cloud/1" and meta["points"] == "room.points.bin" and meta["source"] == "room.ply"
    assert meta["voxel"] == 0.03 and meta["ceiling_z"] == 2.2
    assert 0 < meta["count"] <= 2_000_000
    # Six bytes of place and three of colour for each point, and nothing else.
    assert (folder / "room.points.bin").stat().st_size == meta["count"] * 9
    assert len(meta["min"]) == len(meta["max"]) == 3
    assert sorted(p.name for p in folder.iterdir()) == ["room.cloud.json", "room.ply", "room.png", "room.points.bin", "room.yaml"]


def test_the_server_takes_the_files(made):
    folder, _, meta, _, _ = made
    facts = load_cloud(folder / "room.yaml")
    assert facts["file"] == (folder / "room.points.bin").resolve()
    assert {k: facts[k] for k in KEYS} == meta


def test_ranges_are_in_order(made):
    _, _, meta, _, _ = made
    r = meta["ranges"]
    assert list(r) == ["coarse", "medium", "below_ceiling"]
    assert 0 < r["coarse"] < r["medium"] < r["below_ceiling"] < meta["count"]


def test_every_point_is_inside_min_and_max(made):
    _, fm, meta, xyz, _ = made
    lo, hi = np.array(meta["min"]), np.array(meta["max"])
    assert (xyz >= lo).all() and (xyz <= hi).all()
    # The bounds are tight: a point sits on each of the six faces.
    assert np.allclose(xyz.min(axis=0), lo, atol=1e-3) and np.allclose(xyz.max(axis=0), hi, atol=1e-3)
    # And they are the room, in the map's frame: floor at 0, ceiling at 2.6, inside the map's picture.
    x0, y0 = place(0, -0.6)
    x1, y1 = place(R.SIZE[0], R.SIZE[1])
    assert np.allclose(lo, [x0, y0, 0], atol=0.03) and np.allclose(hi, [x1, y1, R.SIZE[2]], atol=0.03)
    h, w = fm.grid.shape
    assert fm.origin[0] <= lo[0] and hi[0] <= fm.origin[0] + w * fm.resolution
    assert fm.origin[1] <= lo[1] and hi[1] <= fm.origin[1] + h * fm.resolution


def test_ceiling_points_are_all_in_the_last_range(made):
    _, _, meta, xyz, rgb = made
    last = np.arange(meta["count"]) >= meta["ranges"]["below_ceiling"]
    assert np.array_equal(xyz[:, 2] >= meta["ceiling_z"], last)
    # The room's ceiling is at 2.6 m: all of it is there, and the floor is not.
    flat_top = xyz[:, 2] > R.SIZE[2] - 0.05
    assert flat_top.sum() > 15_000 and last[flat_top].all()
    assert not last[xyz[:, 2] < 0.1].any()
    # With the ceiling cut above the room, the last range is empty.
    room, colours = R.make_coloured_room(density=500)
    scan = R.as_phone_scan(room, YAW, SHIFT, EYE)
    pc = s2m.build_cloud(scan, colours, s2m.build_map(scan), ceiling=3.0)
    assert pc.ranges["below_ceiling"] == len(pc.q)


# --- the cloud and the map agree ---------------------------------------------------


def test_a_wall_is_where_the_map_has_it(made):
    _, fm, _, xyz, rgb = made
    # The wall at the room's x = 0, away from the cabinet and the corners, in the robot's cut.
    x, _ = place(0.0, 0.0)
    wall = (np.abs(xyz[:, 0] - x) < 0.03) & (xyz[:, 1] > place(0, 0.5)[1]) & (xyz[:, 1] < place(0, 2.3)[1])
    cut = wall & (xyz[:, 2] > 0.22) & (xyz[:, 2] < 0.48)
    assert cut.sum() > 300
    row, col = cells_of(fm, xyz[cut])
    assert (fm.grid[row, col] == s2m.OCCUPIED).all()
    assert (rgb[cut] == R.COLOURS["wall"]).all()
    # The wall is whole in the cloud, floor to ceiling, in its own colour.
    assert xyz[wall, 2].min() < 0.05 and xyz[wall, 2].max() > R.SIZE[2] - 0.05
    assert (np.abs(rgb[wall].astype(int) - R.COLOURS["wall"]).max(axis=1) <= 2).mean() > 0.9


def test_cloud_and_map_agree_cell_for_cell(made):
    _, fm, _, xyz, _ = made
    occupied = fm.grid == s2m.OCCUPIED
    # Every point of the cloud well inside the cut is in a cell in the way, or beside one.
    cut = (xyz[:, 2] > 0.23) & (xyz[:, 2] < 0.47)
    row, col = cells_of(fm, xyz[cut])
    assert grown(occupied)[row, col].all()
    # And every cell in the way has a point of the cloud in the cut, in it or beside it.
    cut = (xyz[:, 2] > 0.17) & (xyz[:, 2] < 0.53)
    row, col = cells_of(fm, xyz[cut])
    with_points = np.zeros_like(occupied)
    with_points[row, col] = True
    assert grown(with_points)[occupied].all()
    assert with_points[occupied].mean() > 0.95
    # Floor points of the cloud are over cells with floor seen.
    ground = np.abs(xyz[:, 2]) < 0.03
    row, col = cells_of(fm, xyz[ground])
    assert (fm.grid[row, col] != s2m.UNKNOWN).mean() > 0.99
    # The doorway is open in both, the cabinet's inside empty in both.
    door = (xyz[:, 0] > place(R.DOOR[0] + 0.1, 0)[0]) & (xyz[:, 0] < place(R.DOOR[1] - 0.1, 0)[0]) & (np.abs(xyz[:, 1] - place(0, 0)[1]) < 0.1)
    assert door.sum() > 50 and not (door & (xyz[:, 2] > 0.05) & (xyz[:, 2] < R.DOOR[2] - 0.05)).any()
    cx, cy = place(0.3, 3.4)
    assert not ((np.abs(xyz[:, 0] - cx) < 0.15) & (np.abs(xyz[:, 1] - cy) < 0.4) & (xyz[:, 2] < R.CABINET[4] - 0.1)).any()


def test_the_matrix_is_the_maps(made):
    # A point of the scan, put through the YAML's matrix by hand, is in the cloud.
    _, fm, _, xyz, rgb = made
    top = np.array([[4.0, 3.0, R.TABLE[4]]])  # the middle of the table top
    x, y, z, _ = fm.matrix @ np.append(R.as_phone_scan(top, YAW, SHIFT, EYE)[0], 1.0)
    near = np.linalg.norm(xyz - [x, y, z], axis=1) < 0.03
    assert near.any() and (rgb[near] == R.COLOURS["table"]).all()
    assert np.allclose([x, y], place(4.0, 3.0), atol=0.02)


# --- one point for each voxel, coarse to fine -------------------------------------------


def by_hand(points, colours=None, **options):
    """A cloud of a few points in a 2 x 2 m map whose frame is the points' own."""
    fm = s2m.FloorMap(np.full((40, 40), s2m.FREE, dtype=np.uint8), 0.05, (0.0, 0.0, 0.0), np.eye(4))
    return s2m.build_cloud(np.array(points, dtype=float), None if colours is None else np.array(colours, dtype=np.uint8), fm, **options)


def test_one_point_for_each_voxel_with_mean_place_and_colour():
    # Voxels of 0.03 m start at 0.99 and 1.05 here; the first three points share one.
    points = [(0.991, 0.991, 0.301), (0.993, 1.011, 0.303), (1.016, 0.992, 0.326), (1.060, 0.991, 0.301), (0.5, 0.5, 2.5)]
    colours = [(10, 20, 30), (20, 40, 60), (60, 0, 91), (200, 100, 50), (1, 2, 3)]
    pc = by_hand(points, colours)
    assert len(pc.q) == 3 and pc.q.dtype == np.uint16 and pc.rgb.dtype == np.uint8
    xyz = pc.xyz()
    found = {tuple(c): p for p, c in zip(xyz.tolist(), pc.rgb.tolist())}
    assert np.allclose(found[(30, 20, 60)], [1.000, 0.998, 0.310], atol=1e-4)  # the mean of the first three
    assert np.allclose(found[(200, 100, 50)], points[3], atol=1e-4)
    assert np.allclose(found[(1, 2, 3)], points[4], atol=1e-4)
    # The point above the ceiling is last; the fuller of two voxels in one coarse voxel is first.
    assert pc.ranges == {"coarse": 1, "medium": 2, "below_ceiling": 2}
    assert pc.rgb.tolist() == [[30, 20, 60], [200, 100, 50], [1, 2, 3]]
    # A point outside the map's picture is left out, and the report says so.
    pc = by_hand(points + [(2.5, 1.0, 0.3), (1.0, -0.1, 0.3)], colours + [(9, 9, 9)] * 2)
    assert len(pc.q) == 3 and "2 scan points outside the map left out" in pc.report[0]


def test_each_range_has_one_point_for_each_larger_voxel(made):
    _, _, meta, xyz, _ = made
    r = meta["ranges"]
    below = xyz[: r["below_ceiling"]]

    def voxels(points, size):
        # A mean on a voxel's face may be read back on the other side: 0.1 mm steps. So count, do not compare sets.
        return len(np.unique(np.floor(points / size).astype(np.int64), axis=0))

    for end, size in ((r["coarse"], 0.12), (r["medium"], 0.06), (r["below_ceiling"], 0.03)):
        assert abs(voxels(xyz[:end], size) - end) <= 0.002 * end  # one point for each voxel
        assert abs(voxels(below, size) - end) <= 0.002 * end  # and no voxel left out
    assert abs(voxels(xyz, 0.03) - meta["count"]) <= 0.002 * meta["count"]
    # The coarse range alone already shows the whole room: its bounds are the cloud's, within a coarse voxel.
    assert np.allclose(xyz[: r["coarse"], :2].min(axis=0), meta["min"][:2], atol=0.12)
    assert np.allclose(xyz[: r["coarse"], :2].max(axis=0), meta["max"][:2], atol=0.12)


def test_too_many_points_grow_the_voxel():
    room, colours = R.make_coloured_room(density=1000)
    scan = R.as_phone_scan(room, YAW, SHIFT, EYE)
    fm = s2m.build_map(scan)
    full = s2m.build_cloud(scan, colours, fm)
    assert full.voxel == 0.03 and "grown" not in full.report[0]
    small = s2m.build_cloud(scan, colours, fm, most=20_000)
    assert len(small.q) <= 20_000 < len(full.q)
    assert small.voxel > 0.03 and "the voxel was grown from 0.03 m to stay under 20,000 points" in small.report[0]
    assert f"one for each {small.voxel:g} m voxel" in small.report[0]
    r = small.ranges
    assert 0 < r["coarse"] < r["medium"] < r["below_ceiling"] < len(small.q)
    # Not grown more than needed: half of the budget is still used.
    assert len(small.q) > 10_000
    with pytest.raises(s2m.ScanError):
        s2m.build_cloud(scan, colours, fm, voxel=0)


# --- colours ---------------------------------------------------------------------


def test_colours_come_from_the_file(made):
    _, _, _, xyz, rgb = made
    x, y = place(2.5, 1.5)  # open floor, far from everything
    floor = (np.abs(xyz[:, 0] - x) < 0.5) & (np.abs(xyz[:, 1] - y) < 0.5) & (xyz[:, 2] < 0.1)
    assert floor.sum() > 500 and (rgb[floor] == R.COLOURS["floor"]).all()
    x, y = place(R.CABINET[1], 3.4)  # the cabinet's front
    front = (np.abs(xyz[:, 0] - x) < 0.03) & (np.abs(xyz[:, 1] - y) < 0.4) & (xyz[:, 2] > 0.2) & (xyz[:, 2] < 1.6)
    assert front.sum() > 500 and (rgb[front] == R.COLOURS["cabinet"]).all()


def test_colours_are_read_from_each_kind_of_ply(tmp_path):
    room, colours = R.make_coloured_room(density=300)
    for fmt in ("ascii", "binary_little_endian", "binary_big_endian"):
        R.write_ply(tmp_path / "r.ply", room[:3000], fmt=fmt, colours=colours[:3000])
        cloud = s2m.read_cloud(tmp_path / "r.ply", colours=True)
        assert cloud.colours.dtype == np.uint8 and np.array_equal(cloud.colours, colours[:3000])
        assert np.allclose(cloud.points, room[:3000], atol=1e-4)
        assert s2m.read_cloud(tmp_path / "r.ply").colours is None  # the map alone does not read them
    # A point with no place is dropped with its colour.
    broken = room[:3000].copy()
    broken[5, 1] = np.nan
    R.write_ply(tmp_path / "r.ply", broken, colours=colours[:3000])
    cloud = s2m.read_cloud(tmp_path / "r.ply", colours=True)
    assert len(cloud.points) == len(cloud.colours) == 2999 and np.array_equal(cloud.colours, np.delete(colours[:3000], 5, axis=0))
    # Colours written as numbers from 0 to 1, as some programs do.
    rows = "".join(f"{x:.4f} {y:.4f} {z:.4f} {r / 255:.5f} {g / 255:.5f} {b / 255:.5f}\n" for (x, y, z), (r, g, b) in zip(room[:1500], colours[:1500]))
    head = "ply\nformat ascii 1.0\nelement vertex 1500\nproperty float x\nproperty float y\nproperty float z\nproperty float r\nproperty float g\nproperty float b\nend_header\n"
    (tmp_path / "f.ply").write_text(head + rows)
    assert np.array_equal(s2m.read_cloud(tmp_path / "f.ply", colours=True).colours, colours[:1500])
    # And as 16-bit numbers.
    assert s2m._as_bytes(np.array([0, 32896, 65535], dtype=np.uint16), "ushort").tolist() == [0, 128, 255]


def test_a_file_with_no_colours_gives_grey(tmp_path, capsys):
    room = R.as_phone_scan(R.make_room(density=500), YAW, SHIFT, EYE).astype("<f4")
    head = f"ply\nformat binary_little_endian 1.0\nelement vertex {len(room)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    (tmp_path / "bare.ply").write_bytes(head.encode("ascii") + room.tobytes())
    assert s2m.main([str(tmp_path / "bare.ply"), "-o", str(tmp_path / "bare"), "--cloud"]) == 0
    assert "every point is grey 200" in capsys.readouterr().out
    meta, _, rgb = read_files(tmp_path / "bare.cloud.json")
    assert meta["count"] > 5000 and (rgb == 200).all()


# --- the command line ----------------------------------------------------------------


def test_no_cloud_option_writes_no_extra_file(tmp_path, made, capsys):
    folder, _, _, _, _ = made
    assert s2m.main([str(folder / "room.ply"), "-o", str(tmp_path / "room")]) == 0
    out = capsys.readouterr().out
    assert sorted(p.name for p in tmp_path.iterdir()) == ["room.png", "room.yaml"]
    assert "\ncloud " not in out and out.count("wrote") == 1 and ".cloud.json" not in out
    # And the map is the same map, byte for byte, with the option and without it.
    assert (tmp_path / "room.png").read_bytes() == (folder / "room.png").read_bytes()
    assert (tmp_path / "room.yaml").read_bytes() == (folder / "room.yaml").read_bytes()


def test_command_line_options_and_report(tmp_path, made, capsys):
    folder, _, _, _, _ = made
    args = [str(folder / "room.ply"), "-o", str(tmp_path / "out" / "m"), "--cloud", "--cloud-voxel", "0.05", "--ceiling", "1.0"]
    assert s2m.main(args) == 0
    out = capsys.readouterr().out
    meta, xyz, _ = read_files(tmp_path / "out" / "m.cloud.json")
    assert meta["voxel"] == 0.05 and meta["ceiling_z"] == 1.0 and meta["points"] == "m.points.bin"
    assert (xyz[: meta["ranges"]["below_ceiling"], 2] < 1.0).all() and (xyz[meta["ranges"]["below_ceiling"] :, 2] >= 1.0).all()
    # One line for the cloud, in the report's style, with the numbers that are in the file.
    lines = [line for line in out.splitlines() if line.startswith("cloud      ")]
    r = meta["ranges"]
    assert len(lines) == 1
    assert lines[0] == (
        f"cloud      {meta['count']:,} points, one for each 0.05 m voxel; the ranges end at {r['coarse']:,} (coarse, 0.2 m), "
        f"{r['medium']:,} (medium, 0.1 m), {r['below_ceiling']:,} (all under 1 m), then {meta['count'] - r['below_ceiling']:,} at or above it"
    )
    assert out.count("wrote      ") == 2 and "m.cloud.json" in out and "m.points.bin" in out
    assert s2m.main([str(folder / "room.ply"), "-o", str(tmp_path / "bad"), "--cloud", "--cloud-voxel", "0"]) == 1
    assert "scan-to-map:" in capsys.readouterr().err and not list(tmp_path.glob("bad*"))
