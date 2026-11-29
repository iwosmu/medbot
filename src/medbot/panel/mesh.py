"""The solid model of the space: a GLB beside the map, for the panel's 3D view.

scripts/scan-to-mesh.py writes '<map yaml stem>.mesh.json' and the GLB it
names, in the map's frame (docs/mapping.md §6). The model is optional: a
map with no such file works as before, and the scene draws the point cloud.

    GET /api/map/mesh      {"mesh": <the JSON, "mesh" replaced by "/api/map/mesh.glb">} or {"mesh": null}
    GET /api/map/mesh.glb  the bytes; 404 when there is no model

Both are behind the guard, as the cloud's routes are.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ..mapfile import beside

if TYPE_CHECKING:  # not at run time: medbot.panel imports this module
    from . import PanelContext

MESH_SCHEMA = "medbot.mesh/1"
MAX_BYTES = 256 * 1024 * 1024  # the viewer holds the whole file in memory, and so does the graphics card
# As the other map routes: no other page may embed the model.
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


def load_mesh(map_file: Path) -> dict | None:
    """Read the model's facts from '<map yaml stem>.mesh.json' beside the map file.

    None when that file is not there. Else the JSON as written, plus
    "file": the path of the GLB. Raises ValueError that says what is wrong,
    so a bad model stops medbot at the start as a bad map does, and not
    later with an empty picture in the viewer.
    """
    path = map_file.with_name(map_file.stem + ".mesh.json")
    if not path.exists():
        return None
    try:
        meta = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"{path}: cannot read the mesh file: {' '.join(str(e).split())}") from None
    if not isinstance(meta, dict) or meta.get("schema") != MESH_SCHEMA:
        raise ValueError(f"{path}: 'schema' must be \"{MESH_SCHEMA}\"")

    def is_whole(v) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    def is_number(v) -> bool:
        try:
            return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        except OverflowError:  # a whole number too large for a float
            return False

    # The viewer fits the camera to these two.
    for key in ("min", "max"):
        v = meta.get(key)
        if not isinstance(v, list) or len(v) != 3 or not all(is_number(n) for n in v):
            raise ValueError(f"{path}: '{key}' must be [x, y, z] in metres")
    if any(lo > hi for lo, hi in zip(meta["min"], meta["max"])):
        raise ValueError(f"{path}: 'min' must not be above 'max'")
    triangles = meta.get("triangles")
    if not is_whole(triangles) or triangles < 0:
        raise ValueError(f"{path}: 'triangles' must be a whole number, 0 or more")
    if "ceiling_z" in meta and not is_number(meta["ceiling_z"]):
        raise ValueError(f"{path}: 'ceiling_z' must be a height in metres")
    # The viewer draws the indices up to this one when the ceiling is off: it must end on a whole triangle, inside the file.
    ranges = meta.get("ranges")
    if ranges is not None:
        below = ranges.get("below_ceiling") if isinstance(ranges, dict) else None
        if not is_whole(below) or below % 3 or not 0 <= below <= 3 * triangles:
            raise ValueError(f"{path}: 'ranges.below_ceiling' must be a number of indices: 3 for each triangle, 3 * triangles at most")
    if not isinstance(meta.get("mesh"), str):
        raise ValueError(f"{path}: 'mesh' must name the GLB file")
    glb = beside(path, meta["mesh"], "the GLB file")  # served by /api/map/mesh.glb and the fleet's mesh.glb
    try:
        size = glb.stat().st_size
        with open(glb, "rb") as f:
            head = f.read(12)
    except OSError as e:
        raise ValueError(f"{path}: cannot read the GLB file {glb}: {e.strerror}") from None
    if size > MAX_BYTES:
        raise ValueError(f"{path}: {glb.name} has {size:,} bytes; the viewer takes {MAX_BYTES:,} at most. Make it with fewer triangles (--triangles)")
    if not is_whole(meta.get("bytes")) or meta["bytes"] != size:
        raise ValueError(f"{path}: {glb.name} has {size:,} bytes; 'bytes' says {meta.get('bytes')!r}. The two files are not from the same run")
    # A GLB starts with "glTF", its version and its own length.
    if len(head) < 12 or head[:4] != b"glTF":
        raise ValueError(f"{path}: {glb.name} is not a GLB file (binary glTF)")
    version, length = struct.unpack("<II", head[4:])
    if version != 2 or length != size:
        raise ValueError(f"{path}: {glb.name} must be glTF version 2 and whole: it says version {version}, {length:,} bytes")
    return meta | {"file": glb}


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """Add the model's two routes. Raises ValueError on a bad model: medbot does not start with one."""
    held = {"mesh": load_mesh(ctx.map_file) if ctx.map_file else None}

    def new_map() -> None:
        held["mesh"] = None
        held["mesh"] = load_mesh(ctx.map_file) if ctx.map_file else None

    ctx.on_map.append(new_map)

    @app.get("/api/map/mesh")
    async def mesh_facts(request: Request) -> JSONResponse:
        ctx.guard(request)
        mesh = held["mesh"]
        facts = None if mesh is None else {k: v for k, v in mesh.items() if k != "file"} | {"mesh": "/api/map/mesh.glb"}
        return JSONResponse({"mesh": facts}, headers=PRIVATE)

    @app.get("/api/map/mesh.glb")
    async def mesh_bytes(request: Request) -> FileResponse:
        """The GLB as written: binary glTF 2.0, y up, metres."""
        ctx.guard(request)
        mesh = held["mesh"]
        if mesh is None:
            raise HTTPException(404, "no solid model: make one with scripts/scan-to-mesh.py")
        # Not under /static: this route has the guard.
        return FileResponse(mesh["file"], media_type="model/gltf-binary", headers=PRIVATE)
