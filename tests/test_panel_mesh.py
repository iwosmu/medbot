"""The solid model beside the map: medbot.panel.mesh serves it, scripts/scan-to-mesh.py writes it.

The script's heavy part (the surface, with open3d) is not run here: medbot
does not have open3d. What is checked is what the viewer depends on: the
two routes, the checks at the start, and the file itself, read back byte by
byte as glTF 2.0 describes it and not through the script's own code.
"""

import importlib.util
import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import room as R
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.panel.mesh import MAX_BYTES, load_mesh

from test_map_page import YAML, png

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"


def script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_for_mesh_tests", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


s2mesh = script("scan-to-mesh")
s2map = script("scan-to-map")


def app(map_file=None, **more):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file, **more)


@pytest.fixture
def map_file(tmp_path):
    (tmp_path / "room.png").write_bytes(png(40, 30))
    (tmp_path / "room.yaml").write_text(YAML)
    return tmp_path / "room.yaml"


def a_part(**more):
    """Two triangles: one on the floor, one at 2.5 m. In the map's frame: x, y, z up."""
    positions = np.array([[1.0, 2.0, 0.0], [3.0, 2.0, 0.0], [1.0, 4.5, 0.0], [1.0, 2.0, 2.5], [3.0, 2.0, 2.5], [1.0, 4.5, 2.5]])
    normals = np.array([[0, 0, 1.0]] * 3 + [[0, 0, -1.0]] * 3)
    colours = np.array([[255, 0, 0], [0, 128, 0], [10, 10, 10], [255, 255, 255], [0, 0, 0], [188, 188, 188]], np.uint8)
    shade = np.array([1.0, 0.5, 0.0, 1.0, 1.0, 0.25])
    return s2mesh.Part(positions, np.array([[0, 1, 2], [3, 5, 4]]), normals=normals, colours=colours, occlusion=shade, **more)


def write_mesh(map_file: Path, **changed) -> tuple[dict, bytes]:
    """A model of two triangles beside the map, as scripts/scan-to-mesh.py writes one: its facts and its bytes.

    'changed' goes into the facts only: the GLB stays as written.
    """
    model = s2mesh.Model([a_part()], below_ceiling=3)
    meta, glb = s2mesh.write_model(model, map_file.with_suffix(""), ceiling=2.2, source="room.ply")
    facts = json.loads(meta.read_text()) | changed
    meta.write_text(json.dumps(facts))
    return facts, glb.read_bytes()


def read_glb(data: bytes):
    """A GLB as glTF 2.0 describes it: the JSON, and a function that gives an accessor's numbers."""
    magic, version, length = struct.unpack("<4sII", data[:12])
    assert (magic, version, length) == (b"glTF", 2, len(data))
    size, kind = struct.unpack("<I4s", data[12:20])
    assert kind == b"JSON" and size % 4 == 0
    doc = json.loads(data[20 : 20 + size])
    at = 20 + size
    size, kind = struct.unpack("<I4s", data[at : at + 8])
    assert kind == b"BIN\0" and at + 8 + size == len(data) and size == doc["buffers"][0]["byteLength"]
    binary = data[at + 8 :]
    types = {5120: "i1", 5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    widths = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}

    def numbers(index: int) -> np.ndarray:
        a = doc["accessors"][index]
        view = doc["bufferViews"][a["bufferView"]]
        t, n = np.dtype(types[a["componentType"]]), widths[a["type"]]
        stride = view.get("byteStride", n * t.itemsize)
        assert stride % 4 == 0 or "byteStride" not in view  # glTF: a vertex's data starts on a 4-byte edge
        start = view["byteOffset"] + a.get("byteOffset", 0)
        rows = [np.frombuffer(binary, t, n, start + i * stride) for i in range(a["count"])]
        out = np.array(rows, dtype=np.float64)
        if a.get("normalized"):
            out /= {"u1": 255, "<u2": 65535, "i1": 127}[types[a["componentType"]]]
        return out

    return doc, numbers


# --- the two routes -------------------------------------------------------------------------


def test_no_model_without_the_files(map_file):
    for which in (None, map_file):
        with TestClient(app(which), base_url=BASE) as client:
            r = client.get("/api/map/mesh")
            assert r.status_code == 200 and r.json() == {"mesh": None}
            r = client.get("/api/map/mesh.glb")
            assert r.status_code == 404 and "scan-to-mesh.py" in r.json()["detail"]
    assert load_mesh(map_file) is None


def test_a_map_with_no_model_answers_as_before(map_file):
    """The model is one more thing beside the map: the map's and the cloud's routes do not know of it."""
    with TestClient(app(map_file), base_url=BASE) as client:
        before = {path: client.get(path).content for path in ("/api/map", "/api/map/cells", "/api/map/cloud")}
    write_mesh(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        assert {path: client.get(path).content for path in before} == before


def test_the_model_beside_the_map(map_file):
    facts, glb = write_mesh(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        r = client.get("/api/map/mesh")
        assert r.json() == {"mesh": facts | {"mesh": "/api/map/mesh.glb"}}
        assert r.headers["cache-control"] == "no-store" and r.headers["cross-origin-resource-policy"] == "same-origin"
        r = client.get("/api/map/mesh.glb")
        assert r.status_code == 200 and r.content == glb
        assert r.headers["content-type"] == "model/gltf-binary"
        assert r.headers["cache-control"] == "no-store" and r.headers["cross-origin-resource-policy"] == "same-origin"
    # The page never learns where the file is on the disk.
    assert "file" not in facts and str(map_file.parent) not in json.dumps(facts)


def test_the_models_routes_are_behind_the_host_and_origin_guard(map_file):
    write_mesh(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        for path in ("/api/map/mesh", "/api/map/mesh.glb"):
            assert client.get(path, headers={"Origin": "https://evil.example"}).status_code == 403, path
            assert client.get(path, headers={"Host": "evil.example"}).status_code == 403, path  # DNS rebinding
            assert client.get(path, headers={"Origin": "http://localhost:8000"}).status_code == 200, path


def test_a_model_in_another_folder_and_a_map_named_otherwise(tmp_path, map_file):
    facts, glb = write_mesh(map_file)
    (tmp_path / "sub").mkdir()
    (tmp_path / "room.mesh.glb").rename(tmp_path / "sub" / "m.glb")
    (tmp_path / "room.mesh.json").write_text(json.dumps(facts | {"mesh": "sub/m.glb"}))
    assert load_mesh(map_file)["file"] == (tmp_path / "sub" / "m.glb").resolve()
    (tmp_path / "hall.yaml").write_text(YAML)
    assert load_mesh(tmp_path / "hall.yaml") is None  # it looks for its own model, not for this one


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({"schema": "medbot.mesh/2"}, "'schema' must be \"medbot.mesh/1\""),
        ({"min": [0, 0]}, "'min' must be [x, y, z] in metres"),
        ({"max": [1, "2", 3]}, "'max' must be [x, y, z] in metres"),
        ({"min": [9, 0, 0]}, "'min' must not be above 'max'"),
        ({"triangles": -1}, "'triangles' must be a whole number"),
        ({"triangles": 2.5}, "'triangles' must be a whole number"),
        ({"ceiling_z": "high"}, "'ceiling_z' must be a height in metres"),
        ({"ranges": {"below_ceiling": 4}}, "'ranges.below_ceiling' must be a number of indices"),
        ({"ranges": {"below_ceiling": 9}}, "'ranges.below_ceiling' must be a number of indices"),
        ({"ranges": []}, "'ranges.below_ceiling' must be a number of indices"),
        ({"mesh": 7}, "'mesh' must name the GLB file"),
        ({"mesh": "gone.glb"}, "cannot read the GLB file"),
        ({"bytes": 12}, "The two files are not from the same run"),
    ],
)
def test_a_wrong_model_says_what_is_wrong(map_file, changed, says):
    write_mesh(map_file, **changed)
    with pytest.raises(ValueError) as e:
        load_mesh(map_file)
    assert says in str(e.value) and "room.mesh.json" in str(e.value)


def test_a_file_that_is_not_a_glb(map_file):
    facts, glb = write_mesh(map_file)
    target = map_file.parent / "room.mesh.glb"
    for data, says in [
        (b"not a model at all, but as long as one", "is not a GLB file"),
        (b"glTF" + struct.pack("<II", 1, len(glb)) + glb[12:], "must be glTF version 2 and whole"),
        (glb[:-4], "must be glTF version 2 and whole"),  # cut short: its own length says more
    ]:
        target.write_bytes(data)
        (map_file.parent / "room.mesh.json").write_text(json.dumps(facts | {"bytes": len(data)}))
        with pytest.raises(ValueError, match=says):
            load_mesh(map_file)
    (map_file.parent / "room.mesh.json").write_text("{not json")
    with pytest.raises(ValueError, match="cannot read the mesh file"):
        load_mesh(map_file)
    assert MAX_BYTES >= 100 * 1024 * 1024  # the first scan's model is 68 MB


def test_medbot_refuses_to_start_with_a_wrong_model(map_file, tmp_path):
    write_mesh(map_file, bytes=5)  # the facts are of another run
    # Should the check ever miss, what starts here speaks to this laptop only, on a port of its own.
    harmless = ["--host", "127.0.0.1", "--no-auto-mode", "--no-video", "--port", "18474"]
    cmd = [sys.executable, "-m", "medbot", "--direct-insecure", "--map", str(map_file), "--data-dir", str(tmp_path / "missions"), *harmless]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=ROOT)
    # One plain line after the usage, as for a wrong map and a wrong cloud: no traceback.
    assert r.returncode == 2 and "Traceback" not in r.stderr and r.stderr.count("room.mesh.json") == 1
    assert ": error: " in r.stderr.splitlines()[-1] and "The two files are not from the same run" in r.stderr.splitlines()[-1]
    # A model whose GLB is not there, and one whose facts no float can hold, stop it the same way.
    (map_file.parent / "room.mesh.glb").unlink()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=ROOT)
    assert r.returncode == 2 and "Traceback" not in r.stderr and "cannot read the GLB file" in r.stderr.splitlines()[-1]
    (map_file.parent / "room.mesh.json").write_text('{"schema": "medbot.mesh/1", "min": [0, 0, 1' + "0" * 400 + '], "max": [1, 1, 1]}')
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=ROOT)
    assert r.returncode == 2 and "Traceback" not in r.stderr and "'min' must be [x, y, z] in metres" in r.stderr.splitlines()[-1]


# --- the file the script writes -------------------------------------------------------------


def test_the_glb_holds_the_model_in_gltfs_frame():
    part = a_part()
    doc, numbers = read_glb(s2mesh.glb_bytes([part]))
    assert doc["asset"]["version"] == "2.0" and doc["extensionsRequired"] == ["KHR_mesh_quantization"]
    (node,), (mesh,) = doc["nodes"], doc["meshes"]
    (primitive,) = mesh["primitives"]
    names = primitive["attributes"]
    assert set(names) == {"POSITION", "NORMAL", "COLOR_0", "_AO"} and primitive.get("mode", 4) == 4
    # One scale for the three axes, so the normals need no correction.
    assert len(set(node["scale"])) == 1
    place = numbers(names["POSITION"]) * node["scale"] + node["translation"]
    # glTF has y up: map (x, y, z) is (x, z, -y). Whole numbers over 2.5 m: far finer than a millimetre.
    wanted = np.stack([part.positions[:, 0], part.positions[:, 2], -part.positions[:, 1]], axis=1)
    assert np.abs(place - wanted).max() < 1e-4
    normal = numbers(names["NORMAL"])
    assert np.allclose(normal, [[0, 1, 0]] * 3 + [[0, -1, 0]] * 3, atol=0.01)
    assert numbers(primitive["indices"]).reshape(-1, 3).tolist() == [[0, 1, 2], [3, 5, 4]]
    # The colours are linear light, as glTF wants them: the screen's 188 of 255 is a half.
    colour = numbers(names["COLOR_0"])
    assert np.allclose(colour[[0, 3, 4]], [[1, 0, 0], [1, 1, 1], [0, 0, 0]], atol=1e-4)
    assert np.allclose(colour[5], 0.5, atol=0.005) and np.allclose(colour[1], [0, 0.2158, 0], atol=0.001)
    assert np.allclose(numbers(names["_AO"]).ravel(), part.occlusion, atol=1e-4)
    # A viewer that follows glTF finds what it needs to place the camera.
    a = doc["accessors"][names["POSITION"]]
    assert a["min"] == [0, 0, 0] and max(a["max"]) == 65535
    assert doc["materials"][0]["doubleSided"] is False


def test_a_part_with_a_picture_keeps_it():
    picture = png(4, 4)
    uv = np.array([[0, 0], [1, 0], [0, 1], [0, 0], [1, 0], [0, 1.0]])
    part = s2mesh.Part(a_part().positions, a_part().triangles, uv=uv, picture=picture, two_sided=True)
    doc, numbers = read_glb(s2mesh.glb_bytes([part, a_part()]))
    assert len(doc["nodes"]) == len(doc["meshes"]) == 2 and doc["scenes"][0]["nodes"] == [0, 1]
    first = doc["meshes"][0]["primitives"][0]
    assert set(first["attributes"]) == {"POSITION", "TEXCOORD_0"}
    assert np.allclose(numbers(first["attributes"]["TEXCOORD_0"]), uv)
    material = doc["materials"][first["material"]]
    assert material["doubleSided"] is True
    image = doc["images"][doc["textures"][material["pbrMetallicRoughness"]["baseColorTexture"]["index"]]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    data = s2mesh.glb_bytes([part, a_part()])
    start = data.index(b"BIN\0") + 4 + view["byteOffset"]
    assert image["mimeType"] == "image/png" and data[start : start + view["byteLength"]] == picture


def test_the_script_and_the_server_agree(map_file):
    model = s2mesh.Model([a_part()], below_ceiling=3)
    meta, glb = s2mesh.write_model(model, map_file.with_suffix(""), ceiling=2.2, source="room.ply")
    assert (meta.name, glb.name) == ("room.mesh.json", "room.mesh.glb")
    facts = json.loads(meta.read_text())
    assert facts == {
        "schema": "medbot.mesh/1", "mesh": "room.mesh.glb", "bytes": glb.stat().st_size, "vertices": 6, "triangles": 2,
        "min": [1.0, 2.0, 0.0], "max": [3.0, 4.5, 2.5], "ceiling_z": 2.2, "colours": "vertex", "source": "room.ply",
        "ranges": {"below_ceiling": 3},
    }  # fmt: skip
    assert load_mesh(map_file)["file"] == glb.resolve()
    # Several parts: no prefix to draw, the viewer cuts the ceiling by height alone.
    s2mesh.write_model(s2mesh.Model([a_part(), a_part()], below_ceiling=None), map_file.with_suffix(""), ceiling=2.2, source="x.glb")
    loaded = load_mesh(map_file)
    assert "ranges" not in loaded and loaded["triangles"] == 4


# --- the map's frame ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def room_map(tmp_path_factory):
    """The generated room as a phone would scan it, and the map scan-to-map makes of it."""
    folder = tmp_path_factory.mktemp("mesh-room")
    points = R.as_phone_scan(R.make_room())
    fm = s2map.build_map(points)
    s2map.write_map(fm, folder / "room", "room.ply")
    return fm, points, folder / "room.yaml"


def test_the_matrix_is_read_from_the_maps_comments(room_map):
    fm, points, yaml_file = room_map
    frame = s2mesh.read_map_frame(yaml_file)
    assert np.allclose(frame.matrix, fm.matrix, atol=1e-6)
    rows, cols = fm.grid.shape
    assert np.allclose(frame.bounds, [fm.origin[0], fm.origin[1], fm.origin[0] + cols * fm.resolution, fm.origin[1] + rows * fm.resolution])
    # So a point of the scan lands where the map has it: the floor at height 0, the room inside the picture.
    moved, _ = s2mesh.to_map(frame, points)
    x0, y0, x1, y1 = frame.bounds
    inside = (moved[:, 0] >= x0) & (moved[:, 0] < x1) & (moved[:, 1] >= y0) & (moved[:, 1] < y1)
    assert inside.mean() > 0.999
    assert abs(np.percentile(moved[:, 2], 1)) < 0.05 and 2.0 < np.percentile(moved[:, 2], 99) < 3.5


def test_normals_turn_with_the_map(room_map):
    _, _, yaml_file = room_map
    frame = s2mesh.read_map_frame(yaml_file)
    # ARKit's up is +y: the floor's normal becomes the map's +z, and it stays a unit vector.
    _, turned = s2mesh.to_map(frame, np.zeros((2, 3)), np.array([[0, 1.0, 0], [0, -2.0, 0]], np.float32))
    assert np.allclose(turned, [[0, 0, 1], [0, 0, -1]], atol=0.02)
    assert np.allclose(np.linalg.norm(turned, axis=1), 1)


def test_a_map_with_no_matrix_is_refused(tmp_path, map_file):
    with pytest.raises(s2mesh.MeshError, match="no matrix in its comments"):
        s2mesh.read_map_frame(map_file)  # a map_server map from elsewhere
    mirrored = "# From a point in the scan to the map: M =\n#   [1, 0, 0, 0]\n#   [0, 1, 0, 0]\n#   [0, 0, -1, 0]\n#   [0, 0, 0, 1]\n" + YAML
    (tmp_path / "room.yaml").write_text(mirrored)
    with pytest.raises(s2mesh.MeshError, match="not a turn, a move and one scale"):
        s2mesh.read_map_frame(tmp_path / "room.yaml")


# --- reading the scan -----------------------------------------------------------------------


def write_scan(path: Path, fmt: str, with_normals: bool = True) -> None:
    rows = [(0.5, 1.0, -2.0, 10, 20, 30, 0.0, 1.0, 0.0, 0.01), (1.5, 0.0, 3.0, 255, 0, 128, 0.6, 0.0, -0.8, 0.02)]
    names = ["float x", "float y", "float z", "uchar red", "uchar green", "uchar blue"] + (["float nx", "float ny", "float nz", "float curvature"] if with_normals else [])
    head = f"ply\nformat {fmt} 1.0\ncomment made for a test\nelement vertex {len(rows)}\n" + "".join(f"property {n}\n" for n in names) + "element camera 1\nproperty float view_px\nend_header\n"
    with open(path, "wb") as f:
        f.write(head.encode())
        for row in rows:
            row = row if with_normals else row[:6]
            if fmt == "ascii":
                f.write((" ".join(str(v) for v in row) + "\n").encode())
            else:
                order = "<" if fmt == "binary_little_endian" else ">"
                f.write(struct.pack(order + "3f3B" + ("4f" if with_normals else ""), *row))
        f.write(b"0\n" if fmt == "ascii" else struct.pack("<f", 0))


@pytest.mark.parametrize("fmt", ["ascii", "binary_little_endian", "binary_big_endian"])
def test_the_scan_is_read_with_its_normals_and_colours(tmp_path, fmt):
    write_scan(tmp_path / "scan.ply", fmt)
    scan = s2mesh.read_scan(tmp_path / "scan.ply")
    assert np.allclose(scan.points, [[0.5, 1.0, -2.0], [1.5, 0.0, 3.0]])
    assert np.allclose(scan.normals, [[0, 1, 0], [0.6, 0, -0.8]])
    assert scan.colours.tolist() == [[10, 20, 30], [255, 0, 128]] and "2 points" in scan.info


def test_a_scan_with_no_normals_is_refused(tmp_path):
    write_scan(tmp_path / "scan.ply", "ascii", with_normals=False)
    with pytest.raises(s2mesh.MeshError, match="the points have no nx, ny, nz"):
        s2mesh.read_scan(tmp_path / "scan.ply")
    (tmp_path / "other.ply").write_text("obj\n")
    with pytest.raises(s2mesh.MeshError, match="not a PLY file"):
        s2mesh.read_scan(tmp_path / "other.ply")


def test_the_script_says_what_is_wrong_and_ends_with_1(tmp_path, map_file, capsys):
    assert s2mesh.main([str(tmp_path / "none.ply"), "--map", str(map_file)]) == 1
    assert "no matrix in its comments" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        s2mesh.main(["--map", str(map_file)])  # neither a scan nor --textured


def test_the_heavy_tools_are_the_scripts_own():
    """open3d, scipy and trimesh are named in the script's header and loaded only where used: medbot never needs them."""
    text = (ROOT / "scripts" / "scan-to-mesh.py").read_text()
    head = text[: text.index('"""')]
    assert "# /// script" in head and all(name in head for name in ("open3d", "scipy", "trimesh"))
    top_level = [line for line in text.splitlines() if line.startswith(("import ", "from "))]
    assert not any(name in line for line in top_level for name in ("open3d", "scipy", "trimesh", "PIL"))
    assert not any(name in (ROOT / "pyproject.toml").read_text() for name in ("open3d", "trimesh"))
