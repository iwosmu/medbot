"""load_map reads only a picture in the map's own folder, and only a regular file.

The picture's name comes from the YAML file. Before this check a map could name
/etc/... or ../.. (read at start, served by /api/map/image) or a device such as
/dev/zero (read for ever at start).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from medbot.mapfile import load_map
from medbot.panel import CLOUD_SCHEMA, load_cloud
from medbot.panel.mesh import MESH_SCHEMA, load_mesh

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo-floor"


def map_yaml(folder: Path, image: str, name: str = "m") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.yaml"
    path.write_text(f"image: {image}\nresolution: 0.05\norigin: [0, 0, 0]\n")
    return path


@pytest.fixture
def png(tmp_path) -> Path:
    """A real map picture, outside the folder of the maps below."""
    out = tmp_path / "elsewhere" / "secret.png"
    out.parent.mkdir()
    shutil.copy(DEMO / "demo-floor.png", out)
    return out


def test_a_picture_beside_the_yaml_loads(tmp_path, png):
    (tmp_path / "maps").mkdir()
    shutil.copy(png, tmp_path / "maps" / "room.png")
    m = load_map(map_yaml(tmp_path / "maps", "room.png"))
    assert m["file"] == (tmp_path / "maps" / "room.png").resolve() and m["width"] > 0


def test_a_picture_in_a_subfolder_loads(tmp_path, png):
    (tmp_path / "maps" / "pictures").mkdir(parents=True)
    shutil.copy(png, tmp_path / "maps" / "pictures" / "room.png")
    assert load_map(map_yaml(tmp_path / "maps", "pictures/room.png"))["width"] > 0


@pytest.mark.parametrize("name", ["../elsewhere/secret.png", "ABSOLUTE"])
def test_a_picture_outside_the_maps_folder_is_refused(tmp_path, png, name):
    name = str(png) if name == "ABSOLUTE" else name
    with pytest.raises(ValueError, match="outside the map's folder"):
        load_map(map_yaml(tmp_path / "maps", name))


def test_a_link_beside_the_yaml_that_points_outside_is_refused(tmp_path, png):
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "room.png").symlink_to(png)
    with pytest.raises(ValueError, match="outside the map's folder"):
        load_map(map_yaml(tmp_path / "maps", "room.png"))


def test_a_linked_yaml_still_finds_the_picture_beside_the_link(tmp_path, png):
    # As before: the picture is looked up beside the YAML file as it was named.
    target = map_yaml(tmp_path / "store", "room.png", "room")
    (tmp_path / "maps").mkdir()
    shutil.copy(png, tmp_path / "maps" / "room.png")
    (tmp_path / "maps" / "room.yaml").symlink_to(target)
    assert load_map(tmp_path / "maps" / "room.yaml")["width"] > 0


def test_a_map_inside_maps_may_name_a_picture_elsewhere_in_maps(tmp_path, png, monkeypatch):
    monkeypatch.chdir(tmp_path)  # medbot's maps/ is relative to where it runs
    (tmp_path / "maps").mkdir()
    shutil.copy(png, tmp_path / "maps" / "shared.png")
    assert load_map(map_yaml(tmp_path / "maps" / "cerber", "../shared.png", "space"))["width"] > 0
    with pytest.raises(ValueError, match="outside the map's folder"):  # but not out of maps/
        load_map(map_yaml(tmp_path / "maps" / "cerber", "../../elsewhere/secret.png", "space"))
    with pytest.raises(ValueError, match="outside the map's folder"):  # and a map outside maps/ gets no such room
        load_map(map_yaml(tmp_path / "other", "../maps/shared.png"))


@pytest.mark.skipif(not Path("/dev/zero").exists(), reason="needs /dev/zero")
def test_a_device_is_not_read_even_inside_the_folder(tmp_path):
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "room.png").symlink_to("/dev/zero")
    with pytest.raises(ValueError):
        load_map(map_yaml(tmp_path / "maps", "room.png"))
    with pytest.raises(ValueError, match="outside the map's folder"):
        load_map(map_yaml(tmp_path / "maps2", "/dev/zero.png"))


def test_a_folder_named_like_a_picture_is_refused(tmp_path):
    (tmp_path / "maps" / "room.png").mkdir(parents=True)
    with pytest.raises(ValueError, match="not a regular file"):
        load_map(map_yaml(tmp_path / "maps", "room.png"))


@pytest.mark.parametrize("yaml_file", sorted(DEMO.glob("*.yaml")), ids=lambda p: p.name)
def test_every_map_in_the_repo_still_loads(yaml_file):
    assert load_map(yaml_file)["width"] > 0


# The point cloud and the solid model follow the map's rule: their files are served (/api/map/points,
# /api/map/mesh.glb and the fleet's scan routes), so their names must not reach outside the map's folder.


def cloud_json(map_file: Path, points: str) -> None:
    facts = {"schema": CLOUD_SCHEMA, "count": 0, "min": [0, 0, 0], "max": [1, 1, 1], "points": points}
    map_file.with_name(map_file.stem + ".cloud.json").write_text(json.dumps(facts))


def mesh_json(map_file: Path, mesh: str) -> None:
    facts = {"schema": MESH_SCHEMA, "min": [0, 0, 0], "max": [1, 1, 1], "triangles": 0, "mesh": mesh}
    map_file.with_name(map_file.stem + ".mesh.json").write_text(json.dumps(facts))


@pytest.mark.parametrize(("write", "load", "what"), [(cloud_json, load_cloud, "the points file"), (mesh_json, load_mesh, "the GLB file")])
def test_a_cloud_or_model_file_outside_the_maps_folder_is_refused(tmp_path, write, load, what):
    secret = tmp_path / "elsewhere" / "secret.bin"
    secret.parent.mkdir()
    secret.write_bytes(b"")
    map_file = map_yaml(tmp_path / "maps", "room.png")
    for name in ("../elsewhere/secret.bin", str(secret)):
        write(map_file, name)
        with pytest.raises(ValueError, match=f"{what} .* is outside the map's folder"):
            load(map_file)
    (tmp_path / "maps" / "linked.bin").symlink_to(secret)
    write(map_file, "linked.bin")
    with pytest.raises(ValueError, match="outside the map's folder"):
        load(map_file)
    os.mkfifo(tmp_path / "maps" / "pipe.bin")  # a FIFO would hang the open: refused before it
    write(map_file, "pipe.bin")
    with pytest.raises(ValueError, match="not a regular file"):
        load(map_file)


def test_an_empty_cloud_beside_the_map_still_loads(tmp_path):
    map_file = map_yaml(tmp_path / "maps", "room.png")
    (tmp_path / "maps" / "room.points.bin").write_bytes(b"")
    cloud_json(map_file, "room.points.bin")
    assert load_cloud(map_file)["file"] == (tmp_path / "maps" / "room.points.bin").resolve()
