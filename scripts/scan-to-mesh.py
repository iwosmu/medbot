#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["numpy>=1.26", "open3d>=0.19", "scipy>=1.11", "trimesh>=4", "pillow>=10"]
# ///
"""Turn a LiDAR scan into a solid model of the space for the 3D panel.

    uv run scripts/scan-to-map.py scans/room.ply --cloud             # first the map: maps/room.yaml
    uv run scripts/scan-to-mesh.py scans/room.ply --map maps/room.yaml   # then maps/room.mesh.glb + maps/room.mesh.json
    uv run medbot --map maps/room.yaml                                # the panel shows the model

The panel's point cloud is points; a person sees a place when the points
are surfaces. This script closes the scan's points into one surface
(Poisson reconstruction, from the normals the scan file holds), cuts away
what the solver made up where the scan has no points, darkens the corners
(ambient occlusion, for each vertex), and writes a GLB in the map's frame:
the same matrix as the map, the one in the YAML's comments. So the model
stands exactly where the map, the cloud and the robot are.

    uv run scripts/scan-to-mesh.py --textured export.glb --map maps/room.yaml

With --textured it takes a mesh the phone's scanner app exported (GLB or
OBJ, with its pictures), in the scan's own frame, and writes it in the
map's frame, pictures kept. Not tried on a real export yet.

The heavy tools (open3d, scipy, trimesh) are this script's own, named at
its top: `uv run` fetches them for the script and medbot never needs them.
How it works and what the files hold: docs/mapping.md, section 6.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SCHEMA = "medbot.mesh/1"
FLOAT, UBYTE, USHORT, UINT, BYTE = 5126, 5121, 5123, 5125, 5120  # glTF's number types
PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1",
    "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}  # fmt: skip


class MeshError(Exception):
    """A file cannot be read, or the scan cannot be made into a model."""


# --- the map: its matrix and its edges ---------------------------------------------------


@dataclass
class MapFrame:
    matrix: np.ndarray  # 4 x 4: [x, y, height, 1] = matrix @ [scan x, scan y, scan z, 1]
    bounds: tuple[float, float, float, float]  # x0, y0, x1, y1 of the map's picture, metres


def read_map_frame(yaml_file: Path) -> MapFrame:
    """The scan-to-map matrix from the YAML's comments, and the picture's edges from the YAML and the PNG."""
    try:
        text = yaml_file.read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise MeshError(f"{yaml_file}: cannot read the map file: {e}") from None
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("#") and "From a point in the scan to the map" in line), None)
    rows = []
    for line in lines[start + 1 : start + 5] if start is not None else []:
        numbers = re.findall(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?", line)
        if line.startswith("#") and len(numbers) == 4:
            rows.append([float(n) for n in numbers])
    if len(rows) != 4:
        raise MeshError(f"{yaml_file}: no matrix in its comments. Make the map with scripts/scan-to-map.py: it writes the matrix from the scan to the map there")
    matrix = np.array(rows)
    # scan-to-map's matrix turns, moves, scales evenly (the units) and levels a leaning floor (a shear of
    # a part in a hundred or less). One that mirrors or bends more than that is not from scan-to-map.
    turn = matrix[:3, :3]
    volume = np.linalg.det(turn)
    scale = np.cbrt(abs(volume))
    if volume <= 0 or not np.allclose(turn @ turn.T, scale**2 * np.eye(3), atol=0.05 * scale**2):
        raise MeshError(f"{yaml_file}: the matrix in its comments is not a turn, a move and one scale")

    def value(key: str) -> str:
        m = re.search(rf"^{key}:\s*(.+?)\s*$", text, re.M)
        if not m:
            raise MeshError(f"{yaml_file}: no '{key}'")
        return m.group(1)

    try:
        res = float(value("resolution"))
        origin = [float(v) for v in value("origin").strip("[]").split(",")]
        image = (yaml_file.parent / value("image").strip("'\"")).resolve()
        with open(image, "rb") as f:
            head = f.read(24)
    except (OSError, ValueError) as e:
        raise MeshError(f"{yaml_file}: cannot read the map's size: {e}") from None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        raise MeshError(f"{image}: not a PNG")
    width, height = struct.unpack(">II", head[16:24])
    return MapFrame(matrix, (origin[0], origin[1], origin[0] + width * res, origin[1] + height * res))


# --- reading the scan -------------------------------------------------------------------


@dataclass
class Scan:
    points: np.ndarray  # (N, 3) float64, as in the file
    normals: np.ndarray  # (N, 3) float32
    colours: np.ndarray  # (N, 3) uint8
    info: str


def read_scan(path: Path) -> Scan:
    """The points of a PLY file with their normals and colours. ASCII or binary, either byte order."""
    wanted = ["x", "y", "z", "nx", "ny", "nz"]
    try:
        f = open(path, "rb")
    except OSError as e:
        raise MeshError(f"{path}: {e.strerror}") from None
    with f:
        if f.readline().strip() != b"ply":
            raise MeshError(f"{path}: not a PLY file")
        fmt, elements = None, []
        while True:
            raw = f.readline()
            if not raw:
                raise MeshError(f"{path}: the PLY header has no end_header")
            words = raw.decode("ascii", "replace").split()
            if not words or words[0] in ("comment", "obj_info"):
                continue
            if words[0] == "end_header":
                break
            if words[0] == "format":
                fmt = words[1]
            elif words[0] == "element":
                elements.append((words[1], int(words[2]), []))
            elif words[0] == "property" and elements:
                elements[-1][2].append((words[-1], None if words[1] == "list" else words[1]))
        if fmt not in ("ascii", "binary_little_endian", "binary_big_endian"):
            raise MeshError(f"{path}: unknown PLY format {fmt!r}")
        if not elements or elements[0][0] != "vertex":
            raise MeshError(f"{path}: the vertices must be the file's first element")
        _, count, props = elements[0]
        names = [p for p, _ in props]
        if any(kind is None or kind not in PLY_TYPES for _, kind in props):
            raise MeshError(f"{path}: the vertices have a property this reader does not know")
        missing = [n for n in wanted if n not in names]
        if missing:
            raise MeshError(
                f"{path}: the points have no {', '.join(missing)}. The surface is made from the points' normals (nx ny nz): "
                "export the scan with normals"
            )
        rgb = next((c for c in (("red", "green", "blue"), ("r", "g", "b"), ("diffuse_red", "diffuse_green", "diffuse_blue")) if set(c) <= set(names)), None)
        columns = wanted + list(rgb or [])
        if fmt == "ascii":
            dtype = np.dtype([(n, np.float64 if n in "xyz" else np.float32 if n in wanted else PLY_TYPES[dict(props)[n]]) for n in columns])
            data = np.loadtxt(f, dtype=dtype, usecols=[names.index(n) for n in columns], max_rows=count, ndmin=1, comments=None) if count else np.empty(0, dtype)
        else:
            order = "<" if fmt == "binary_little_endian" else ">"
            data = np.fromfile(f, dtype=np.dtype([(p, order + PLY_TYPES[kind]) for p, kind in props]), count=count)
    if len(data) != count:
        raise MeshError(f"{path}: the file ends after {len(data):,} of {count:,} points")
    points = np.stack([data[a].astype(np.float64) for a in "xyz"], axis=1)
    normals = np.stack([data[a].astype(np.float32) for a in ("nx", "ny", "nz")], axis=1)
    if rgb:
        kinds = dict(props)
        shades = []
        for n in rgb:
            t = np.dtype(PLY_TYPES[kinds[n]])
            v = data[n].astype(np.float64) * (255.0 if t.kind == "f" else 1 / 257 if t.itemsize == 2 else 1.0)
            shades.append(np.clip(np.rint(v), 0, 255).astype(np.uint8))
        colours = np.stack(shades, axis=1)
    else:
        colours = np.full((count, 3), 200, np.uint8)  # as the cloud: a file with no colours gives grey
    info = f"PLY {fmt.replace('_', ' ')}, {count:,} points" + ("" if rgb else ", no colours: the model is grey")
    return Scan(points, normals, colours, info)


# --- the surface ------------------------------------------------------------------------


@dataclass
class Part:
    """One piece of the model, in the map's frame (x, y, z up), as the GLB writer takes it."""

    positions: np.ndarray  # (n, 3) float
    triangles: np.ndarray  # (m, 3) whole numbers
    normals: np.ndarray | None = None  # (n, 3)
    colours: np.ndarray | None = None  # (n, 3) uint8, as the screen shows them (sRGB)
    occlusion: np.ndarray | None = None  # (n,) 0 closed to 1 open
    uv: np.ndarray | None = None  # (n, 2), glTF's: the picture's first row at v = 0
    picture: bytes | None = None  # a PNG or JPEG file's bytes
    picture_type: str = "image/png"
    two_sided: bool = False


@dataclass
class Model:
    parts: list[Part]
    below_ceiling: int | None  # how many indices of the one part are under the ceiling; None with several parts
    report: list[str] = field(default_factory=list)


def to_map(frame: MapFrame, points: np.ndarray, normals: np.ndarray | None = None):
    """Points of the scan's frame, and their normals, in the map's frame."""
    turn = frame.matrix[:3, :3]
    moved = points @ turn.T + frame.matrix[:3, 3]
    if normals is None:
        return moved, None
    # A normal goes through the inverse, transposed: so it stays square to its surface when the matrix levels the floor.
    turned = normals.astype(np.float64) @ np.linalg.inv(turn)
    return moved, turned / np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-12)


def occlusion(positions: np.ndarray, normals: np.ndarray, triangles: np.ndarray, reach: float, rays: int) -> np.ndarray:
    """For each vertex, how open the space in front of it is: 1 nothing within `reach`, 0 closed all around.

    The same `rays` directions for every vertex, turned to its normal, more
    of them near the normal (a wall beside counts less than one in front).
    A hit near by closes more than a far one.
    """
    import open3d as o3d

    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.core.Tensor(positions.astype(np.float32)), o3d.core.Tensor(triangles.astype(np.uint32)))
    rng = np.random.default_rng(1)
    u1, u2 = rng.random(rays), rng.random(rays)
    r, phi = np.sqrt(u1), 2 * np.pi * u2
    local = np.stack([r * np.cos(phi), r * np.sin(phi), np.sqrt(1 - u1)], axis=1)
    helper = np.where(np.abs(normals[:, [2]]) < 0.9, [[0, 0, 1.0]], [[1.0, 0, 0]])
    side = np.cross(helper, normals)
    side /= np.maximum(np.linalg.norm(side, axis=1, keepdims=True), 1e-12)
    other = np.cross(normals, side)
    start = positions + normals * 0.02  # off the surface, so a ray does not hit where it starts
    total = np.zeros(len(positions), np.float32)
    for x, y, z in local:
        aim = x * side + y * other + z * normals
        hit = scene.cast_rays(o3d.core.Tensor(np.concatenate([start, aim], axis=1).astype(np.float32)))["t_hit"].numpy()
        total += np.clip(hit / reach, 0, 1)
    return total / rays


def build_surface(
    scan: Scan, frame: MapFrame, *, depth: int = 10, voxel: float = 0.015, trim: float = 2.5, min_piece: int = 200,
    triangles: int = 0, ceiling: float = 2.2, reach: float = 0.6, rays: int = 24,
) -> Model:  # fmt: skip
    """The scan's points as one surface with colours, in the map's frame."""
    import open3d as o3d
    from scipy.spatial import cKDTree

    report, clock = [], time.monotonic()

    def took() -> str:
        nonlocal clock
        now = time.monotonic()
        text, clock = f"{now - clock:.1f} s", now
        return text

    points, normals = to_map(frame, scan.points, scan.normals)
    x0, y0, x1, y1 = frame.bounds
    inside = (points[:, 0] >= x0) & (points[:, 0] < x1) & (points[:, 1] >= y0) & (points[:, 1] < y1)
    good = inside & np.isfinite(points).all(axis=1) & np.isfinite(normals).all(axis=1) & (np.linalg.norm(scan.normals, axis=1) > 0.5)
    if good.sum() < 1000:
        raise MeshError(f"{int(good.sum())} points with a normal inside the map: too few for a surface. Is this the scan the map was made from?")
    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(points[good])
    cloud.normals = o3d.utility.Vector3dVector(normals[good])
    cloud.colors = o3d.utility.Vector3dVector(scan.colours[good].astype(np.float64) / 255)
    # One point for each small cube: the mean place, normal and colour. The solver needs no more, and it is the scan's noise averaged.
    cloud = cloud.voxel_down_sample(voxel)
    # Normals that point against each other average to nothing: such a point tells the solver no direction.
    cloud = cloud.select_by_index(np.flatnonzero(np.linalg.norm(np.asarray(cloud.normals), axis=1) > 0.5))
    cloud.normalize_normals()
    kept = np.asarray(cloud.points)
    report.append(f"{'points':<11}{int(good.sum()):,} of {len(points):,} with a normal, inside the map; one for each {voxel:g} m cube: {len(kept):,} ({took()})")

    # Poisson: the surface whose normals fit the points' normals best. depth 10 is cells of 1/1024 of the cloud's size.
    # One thread: with more, this open3d (0.19, 0.20) stops on a large scan with "Failed to close loop".
    surface, _ = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(cloud, depth=depth, n_threads=1)
    made = len(surface.triangles)
    # The solver closes every hole with a guess. A vertex with no scan point near is such a guess: cut it away.
    distance, _ = cKDTree(kept).query(np.asarray(surface.vertices), workers=-1)
    surface.remove_vertices_by_mask(distance > trim * voxel)
    cut = made - len(surface.triangles)
    # And the crumbs: pieces of a few triangles that hang in the air.
    piece, sizes, _ = surface.cluster_connected_triangles()
    small = np.asarray(sizes)[np.asarray(piece)] < min_piece
    surface.remove_triangles_by_mask(small)
    surface.remove_unreferenced_vertices()
    report.append(
        f"{'surface':<11}Poisson at depth {depth}: {made:,} triangles; {cut:,} cut away farther than {trim * voxel:g} m from every point, "
        f"{int(small.sum()):,} in pieces under {min_piece} triangles; {len(surface.triangles):,} left ({took()})"
    )
    if triangles and len(surface.triangles) > triangles:
        surface = surface.simplify_quadric_decimation(triangles)
        surface.remove_unreferenced_vertices()
        report.append(f"{'simplified':<11}to {len(surface.triangles):,} triangles (--triangles {triangles:,}) ({took()})")
    if not len(surface.triangles):
        raise MeshError("no surface left after the cuts: try a larger --trim")
    surface.compute_vertex_normals()
    v, n, t = np.asarray(surface.vertices), np.asarray(surface.vertex_normals), np.asarray(surface.triangles)
    colours = np.clip(np.rint(np.asarray(surface.vertex_colors) * 255), 0, 255).astype(np.uint8)
    shade = occlusion(v, n, t, reach, rays) if rays > 0 else None
    if shade is not None:
        report.append(f"{'corners':<11}ambient occlusion for each vertex: {rays} rays, {reach:g} m; the mean is {shade.mean():.2f} of open ({took()})")
    # Under the ceiling first, so the viewer leaves the ceiling out by drawing the start of the file.
    high = (v[:, 2][t] >= ceiling).all(axis=1)
    t = t[np.argsort(high, kind="stable")]
    below = int((~high).sum())
    report.append(f"{'model':<11}{len(v):,} vertices, {len(t):,} triangles: {below:,} under {ceiling:g} m, then {len(t) - below:,} at or above it")
    return Model([Part(v, t, normals=n, colours=colours, occlusion=shade)], 3 * below, report)


def read_textured(path: Path, frame: MapFrame) -> Model:
    """A mesh from the scanner app (GLB, OBJ; anything trimesh reads), put into the map's frame, its pictures kept.

    The file must be in the scan's own frame: the same frame as the PLY the
    map was made from. Not tried on a real export.
    """
    import io

    import trimesh

    try:
        loaded = trimesh.load(path, process=False)
    except Exception as e:  # trimesh raises many kinds
        raise MeshError(f"{path}: cannot read the mesh: {e}") from None
    scene = loaded if isinstance(loaded, trimesh.Scene) else trimesh.Scene(loaded)
    parts = []
    for name in scene.graph.nodes_geometry:
        place, key = scene.graph[name]
        mesh = scene.geometry[key]
        if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
            continue
        vertices = trimesh.transform_points(mesh.vertices, place)
        normals = np.asarray(mesh.vertex_normals) @ np.asarray(place)[:3, :3].T
        positions, normals = to_map(frame, vertices, normals)
        part = Part(positions, np.asarray(mesh.faces), normals=normals, two_sided=True)
        visual = mesh.visual
        uv = getattr(visual, "uv", None)
        material = getattr(visual, "material", None)
        image = getattr(material, "baseColorTexture", None) or getattr(material, "image", None)
        if uv is not None and image is not None and len(uv) == len(positions):
            part.uv = np.stack([uv[:, 0], 1 - uv[:, 1]], axis=1)  # trimesh keeps v from the bottom, glTF from the top
            out = io.BytesIO()
            if image.mode in ("RGB", "L"):
                image.save(out, "JPEG", quality=90)
                part.picture_type = "image/jpeg"
            else:
                image.save(out, "PNG")
            part.picture = out.getvalue()
        elif getattr(visual, "kind", None) == "vertex":
            part.colours = np.asarray(visual.vertex_colors)[:, :3].astype(np.uint8)
        parts.append(part)
    if not parts:
        raise MeshError(f"{path}: no triangles in the file")
    count = sum(len(p.triangles) for p in parts)
    pictures = sum(1 for p in parts if p.picture)
    report = [f"{'model':<11}{len(parts)} part(s), {sum(len(p.positions) for p in parts):,} vertices, {count:,} triangles, {pictures} with a picture; put through the map's matrix"]
    return Model(parts, None, report)


# --- writing ----------------------------------------------------------------------------


def to_linear(colours: np.ndarray) -> np.ndarray:
    """Screen colours (sRGB bytes) as linear light, 0 to 1: glTF's vertex colours are linear."""
    c = colours.astype(np.float64) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def glb_bytes(parts: list[Part]) -> bytes:
    """The parts as one GLB (binary glTF 2.0), small: 16-bit places, 8-bit normals, 16-bit colours.

    glTF's frame has y up: map (x, y, z) is written as (x, z, -y), which is
    also three.js's frame, so the viewer draws the file as it is. Places are
    whole numbers 0 to 65535 over the part's largest side, the same scale
    for the three axes (KHR_mesh_quantization): 0.4 mm steps over 25 m.
    """
    chunks: list[bytes] = []
    views, accessors, meshes, nodes, materials, textures, images = [], [], [], [], [], [], []
    length = 0

    def view(data: bytes, stride: int | None = None, target: int | None = None) -> int:
        nonlocal length
        entry = {"buffer": 0, "byteOffset": length, "byteLength": len(data)}
        if stride:
            entry["byteStride"] = stride
        if target:
            entry["target"] = target
        views.append(entry)
        chunks.append(data + b"\0" * (-len(data) % 4))
        length += len(chunks[-1])
        return len(views) - 1

    def accessor(view_index: int, kind: int, count: int, shape: str, offset: int = 0, normalized: bool = False, **more) -> int:
        entry = {"bufferView": view_index, "componentType": kind, "count": count, "type": shape} | more
        if offset:
            entry["byteOffset"] = offset
        if normalized:
            entry["normalized"] = True
        accessors.append(entry)
        return len(accessors) - 1

    for part in parts:
        n = len(part.positions)
        if not n or not len(part.triangles):
            continue
        flipped = np.stack([part.positions[:, 0], part.positions[:, 2], -part.positions[:, 1]], axis=1)
        low = flipped.min(axis=0)
        span = max(float((flipped.max(axis=0) - low).max()), 1e-6)
        index = np.ascontiguousarray(part.triangles, "<u4").reshape(-1)
        primitive = {"attributes": {}, "indices": accessor(view(index.tobytes(), target=34963), UINT, len(index), "SCALAR")}
        place = np.zeros((n, 4), "<u2")
        place[:, :3] = np.rint((flipped - low) / span * 65535)
        top = [int(v) for v in place[:, :3].max(axis=0)]
        primitive["attributes"]["POSITION"] = accessor(view(place.tobytes(), 8, 34962), USHORT, n, "VEC3", normalized=True, min=[0, 0, 0], max=top)
        if part.normals is not None:
            packed = np.zeros((n, 4), "i1")
            packed[:, :3] = np.rint(np.clip(np.stack([part.normals[:, 0], part.normals[:, 2], -part.normals[:, 1]], axis=1), -1, 1) * 127)
            primitive["attributes"]["NORMAL"] = accessor(view(packed.tobytes(), 4, 34962), BYTE, n, "VEC3", normalized=True)
        if part.colours is not None or part.occlusion is not None:
            # Colour and corner shade side by side, 16 bits each: linear light in 8 bits would band in the dark.
            packed = np.zeros((n, 4), "<u2")
            packed[:, :3] = 65535 if part.colours is None else np.rint(to_linear(part.colours) * 65535)
            packed[:, 3] = 65535 if part.occlusion is None else np.rint(np.clip(part.occlusion, 0, 1) * 65535)
            shared = view(packed.tobytes(), 8, 34962)
            if part.colours is not None:
                primitive["attributes"]["COLOR_0"] = accessor(shared, USHORT, n, "VEC3", normalized=True)
            if part.occlusion is not None:
                primitive["attributes"]["_AO"] = accessor(shared, USHORT, n, "SCALAR", offset=6, normalized=True)
        material = {"pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 1}, "doubleSided": bool(part.two_sided), "extensions": {"KHR_materials_unlit": {}}}
        if part.uv is not None and part.picture:
            primitive["attributes"]["TEXCOORD_0"] = accessor(view(np.ascontiguousarray(part.uv, "<f4").tobytes(), 8, 34962), FLOAT, n, "VEC2")
            images.append({"bufferView": view(part.picture), "mimeType": part.picture_type})
            textures.append({"source": len(images) - 1})
            material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": len(textures) - 1}
        materials.append(material)
        primitive["material"] = len(materials) - 1
        meshes.append({"primitives": [primitive]})
        nodes.append({"mesh": len(meshes) - 1, "translation": [float(v) for v in low], "scale": [span] * 3})
    if not nodes:
        raise MeshError("nothing to write: the model has no triangles")
    doc = {
        "asset": {"version": "2.0", "generator": "medbot scripts/scan-to-mesh.py"},
        "extensionsUsed": ["KHR_mesh_quantization", "KHR_materials_unlit"],
        "extensionsRequired": ["KHR_mesh_quantization"],
        "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes, "materials": materials,
        "buffers": [{"byteLength": length}], "bufferViews": views, "accessors": accessors,
    }  # fmt: skip
    if images:
        doc |= {"textures": textures, "images": images}
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    head = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(text) + 8 + length)
    return b"".join([head, struct.pack("<I4s", len(text), b"JSON"), text, struct.pack("<I4s", length, b"BIN\0"), *chunks])


def write_model(model: Model, out: Path, *, ceiling: float, source: str) -> tuple[Path, Path]:
    """<out>.mesh.glb and <out>.mesh.json, beside the map: what medbot.panel.mesh serves."""
    out.parent.mkdir(parents=True, exist_ok=True)
    glb, meta = out.with_name(out.name + ".mesh.glb"), out.with_name(out.name + ".mesh.json")
    data = glb_bytes(model.parts)
    glb.write_bytes(data)
    every = np.concatenate([p.positions for p in model.parts])
    facts = {
        "schema": SCHEMA, "mesh": glb.name, "bytes": len(data),
        "vertices": int(sum(len(p.positions) for p in model.parts)), "triangles": int(sum(len(p.triangles) for p in model.parts)),
        # Rounded outwards to a millimetre, as the cloud's.
        "min": [float(np.floor(v * 1000) / 1000) for v in every.min(axis=0)], "max": [float(np.ceil(v * 1000) / 1000) for v in every.max(axis=0)],
        "ceiling_z": ceiling,
        "colours": "picture" if any(p.picture for p in model.parts) else "vertex",
        "source": source,
    }  # fmt: skip
    if model.below_ceiling is not None:
        facts["ranges"] = {"below_ceiling": int(model.below_ceiling)}
    meta.write_text(json.dumps(facts) + "\n")
    return meta, glb


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Turn a LiDAR scan (PLY with normals) into a solid model of the space for the 3D panel: a GLB and a small JSON beside the map.")
    p.add_argument("scan", type=Path, nargs="?", help="the point cloud the map was made from, e.g. scans/room.ply")
    p.add_argument("--map", type=Path, required=True, metavar="FILE.yaml", help="the map made from the same scan by scripts/scan-to-map.py: its comments hold the matrix")
    p.add_argument("-o", "--out", type=Path, help="where to write, without .mesh.glb/.mesh.json (default: beside the map, under its name)")
    p.add_argument("--textured", type=Path, metavar="FILE", help="not a point cloud: a mesh the scanner app exported (GLB or OBJ), in the scan's frame. Put into the map's frame, pictures kept")
    p.add_argument("--depth", type=int, default=10, help="how fine the surface is: cells of 1/2^depth of the scan's size (default 10: 2.5 cm in a 25 m space). 11 is finer, slower and four times the triangles")
    p.add_argument("--voxel", type=float, default=0.015, help="the scan is thinned to one point for each cube of this many metres first (default 0.015)")
    p.add_argument("--trim", type=float, default=2.5, help="cut the surface away where it is farther than this many voxels from every point (default 2.5)")
    p.add_argument("--triangles", type=int, default=0, help="simplify to this many triangles at most (default 0: keep all)")
    p.add_argument("--ceiling", type=float, help="triangles at or above this height go last, so the panel can leave the ceiling out (default: the cloud's ceiling_z beside the map, else 2.2)")
    p.add_argument("--no-occlusion", action="store_true", help="do not darken the corners")
    a = p.parse_args(argv)
    if (a.scan is None) == (a.textured is None):
        p.error("give the scan, or --textured FILE, not both")
    began = time.monotonic()
    try:
        frame = read_map_frame(a.map)
        ceiling = a.ceiling
        if ceiling is None:
            try:
                ceiling = float(json.loads(a.map.with_name(a.map.stem + ".cloud.json").read_text())["ceiling_z"])
            except (OSError, ValueError, KeyError, TypeError):
                ceiling = 2.2
        if a.textured:
            model = read_textured(a.textured, frame)
            source = a.textured.name
        else:
            scan = read_scan(a.scan)
            print(f"{'file':<11}{a.scan.name}: {scan.info} ({time.monotonic() - began:.1f} s)", flush=True)
            model = build_surface(scan, frame, depth=a.depth, voxel=a.voxel, trim=a.trim, triangles=a.triangles, ceiling=ceiling, rays=0 if a.no_occlusion else 24)
            source = a.scan.name
        print("\n".join(model.report))
        meta, glb = write_model(model, a.out or a.map.with_suffix(""), ceiling=ceiling, source=source)
    except (MeshError, OSError) as e:
        print(f"scan-to-mesh: {e}", file=sys.stderr)
        return 1
    print(f"{'wrote':<11}{meta} and {glb} ({glb.stat().st_size / 1e6:.1f} MB), {time.monotonic() - began:.0f} s in all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
