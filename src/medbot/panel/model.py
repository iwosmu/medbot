"""The clean model of the space: walls, floor and things as a small JSON file beside the map.

scripts/scan-to-model.py reads the building out of the scan and writes
'<map yaml stem>.model.json', in the map's frame (docs/mapping.md §7). The
panel's 3D view builds its clean look from it: straight walls, a flat
floor, low solids for what stands in the way. The model is optional: a map
with no such file works as before.

    GET /api/map/model   {"model": <the JSON>} or {"model": null}

Behind the guard, as the map's other routes are. The twin does not read
this file: it plans on the map's cells. `wall_segments` gives the walls to
whoever wants them in Python (the signal model's count of walls).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

if TYPE_CHECKING:  # not at run time: medbot.panel imports this module
    from . import PanelContext

MODEL_SCHEMA = "medbot.model/1"
MAX_BYTES = 2 * 1024 * 1024  # a building is a few kilobytes; the page builds every solid of it at once
MAX_PARTS = 5000  # walls, and floor polygons, and things: each
MAX_CORNERS = 20000  # of one outline
# As the other map routes: no other page may read the building's plan.
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


def load_model(map_file: Path) -> dict | None:
    """Read the model from '<map yaml stem>.model.json' beside the map file.

    None when that file is not there. Else the JSON as written. Raises
    ValueError that says what is wrong, so a bad model stops medbot at the
    start as a bad map does, and not later with an empty picture in the
    viewer.
    """
    path = map_file.with_name(map_file.stem + ".model.json")
    if not path.exists():
        return None
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            raise ValueError(f"{path}: {size:,} bytes; a model is {MAX_BYTES:,} at most")
        model = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{path}: cannot read the model file: {' '.join(str(e).split())}") from None
    if not isinstance(model, dict) or model.get("schema") != MODEL_SCHEMA:
        raise ValueError(f"{path}: 'schema' must be \"{MODEL_SCHEMA}\"")

    def is_number(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    def is_point(v) -> bool:
        return isinstance(v, list) and len(v) == 2 and all(is_number(n) for n in v)

    def is_ring(v) -> bool:
        return isinstance(v, list) and 3 <= len(v) <= MAX_CORNERS and all(is_point(p) for p in v)

    def parts(key: str) -> list:
        v = model.get(key)
        if not isinstance(v, list) or len(v) > MAX_PARTS or not all(isinstance(part, dict) for part in v):
            raise ValueError(f"{path}: '{key}' must be a list of at most {MAX_PARTS:,} objects")
        return v

    # The viewer fits the camera to these two, and cuts the walls under 'height'.
    for key in ("min", "max"):
        v = model.get(key)
        if not isinstance(v, list) or len(v) != 3 or not all(is_number(n) for n in v):
            raise ValueError(f"{path}: '{key}' must be [x, y, z] in metres")
    if any(lo > hi for lo, hi in zip(model["min"], model["max"])):
        raise ValueError(f"{path}: 'min' must not be above 'max'")
    if not is_number(model.get("height")) or model["height"] <= 0:
        raise ValueError(f"{path}: 'height' must be the walls' height in metres, more than 0")
    for i, wall in enumerate(parts("walls")):
        if not (is_point(wall.get("a")) and is_point(wall.get("b")) and is_number(wall.get("t")) and wall["t"] > 0):
            raise ValueError(f"{path}: wall {i} must have 'a' and 'b' as [x, y] and a thickness 't' above 0, in metres")
        if "h" in wall and not (is_number(wall["h"]) and wall["h"] > 0):
            raise ValueError(f"{path}: wall {i}: 'h' must be a height in metres, more than 0")
    for key in ("floor", "things"):
        for i, shape in enumerate(parts(key)):
            holes = shape.get("holes", [])
            if not is_ring(shape.get("outline")) or not isinstance(holes, list) or not all(is_ring(h) for h in holes):
                raise ValueError(f"{path}: {key} {i} must have an 'outline' of 3 or more [x, y] corners, and 'holes' of the same kind")
            if key == "things" and not (is_number(shape.get("h")) and shape["h"] > 0):
                raise ValueError(f"{path}: things {i}: 'h' must be a height in metres, more than 0")
    return model


def wall_segments(model: dict | None) -> list[tuple[tuple[float, float], tuple[float, float], float]]:
    """The walls as ((ax, ay), (bx, by), thickness): each one's middle line, in the map's metres. None gives no walls."""
    if not model:
        return []
    return [((w["a"][0], w["a"][1]), (w["b"][0], w["b"][1]), float(w["t"])) for w in model["walls"]]


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """Add the model's route. Raises ValueError on a bad model: medbot does not start with one."""
    held = {"model": load_model(ctx.map_file) if ctx.map_file else None}

    def reload() -> None:
        """A new map, or a model made beside it after the map: read it again. A wrong one is logged, and none is shown."""
        held["model"] = None
        held["model"] = load_model(ctx.map_file) if ctx.map_file else None

    ctx.on_map.append(reload)
    ctx.on_model.append(reload)

    @app.get("/api/map/model")
    async def clean_model(request: Request) -> JSONResponse:
        ctx.guard(request)
        return JSONResponse({"model": held["model"]}, headers=PRIVATE)
