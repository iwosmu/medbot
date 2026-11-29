"""Floors: the levels of one building, each its own map, and where each lies against the first. For the panel.

One file beside the map medbot starts with, '<map stem>.floors.json':

    {"schema": "medbot.floors/1",
     "floors": [{"id": "level-0", "name": "Level 0", "level": 0, "map": "demo-floor.yaml"},
                {"id": "level-1", "name": "Level 1", "level": 1, "map": "demo-floor-1.yaml",
                 "offset": {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}}]}

map: the floor's map YAML, relative to this file (as a map names its picture). One of the floors is the map this
file sits beside. offset: where the floor's map frame lies in the first floor's frame (the building's frame): a point
p of the floor is Rot(yaw_deg) p + (x, y) there. Each part is optional, 0 by default; the first floor's is 0.
level: a whole number, one floor to a level; the panel stacks them by it. Other top-level keys are kept.

A floor never changes what the robot may do. Nothing here imports the drive. The panel shows one floor at a time:
POST /api/floors/current makes another floor its map (PanelContext.use_map, as a scan from the phone does), and is
refused while the panel shows or drives the real robot (ctx.real_robot says why).

    floors = Floors.load(map_yaml)      # empty when the file is not there; a bad file raises ValueError
    floors.get("level-1"); floors.of_map(path)
    floors.joins(places_of)             # stairs and elevators near the same x, y on two levels next to each other

    GET  /api/floors            {"floors": [...], "current": id | null, "switch": {"allowed": bool, "why": str | null}, "joins": [...]}
    POST /api/floors/current    {"id": "level-1"}  ->  the same answer, after the switch
    GET  /api/floors/{id}/cells the floor's cells, as /api/map/cells
"""

from __future__ import annotations

import gzip
import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .mapfile import load_map

if TYPE_CHECKING:
    from .panel import PanelContext

log = logging.getLogger("medbot.floors")

SCHEMA = "medbot.floors/1"
MAX_BYTES = 256 * 1024
MAX_FLOORS = 64
MAX_NAME = 60
LIMIT_M = 10_000.0  # as medbot.space: further from the first floor's origin is a mistake, not a building
MAX_LEVEL = 200
ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
JOIN_KINDS = ("stairs", "elevator")  # places that go from one level to the next (docs/places.md)
JOIN_M = 2.0  # two of them this close in x, y on levels next to each other are the same stairs or elevator
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


@dataclass(frozen=True)
class Floor:
    id: str
    name: str
    level: int
    map_file: Path  # resolved
    map: str  # as the file has it
    x: float = 0.0
    y: float = 0.0
    yaw_deg: float = 0.0
    facts: dict = field(default_factory=dict, hash=False, compare=False)  # the map's facts: name, size, origin

    def to_building(self, px: float, py: float) -> tuple[float, float]:
        """A point of this floor's map in the first floor's frame."""
        a = math.radians(self.yaw_deg)
        return (self.x + px * math.cos(a) - py * math.sin(a), self.y + px * math.sin(a) + py * math.cos(a))

    def to_dict(self) -> dict:
        """As the file holds it."""
        return {"id": self.id, "name": self.name, "level": self.level, "map": self.map, "offset": {"x": self.x, "y": self.y, "yaw_deg": self.yaw_deg}}


def floors_file(map_yaml_path: str | Path) -> Path:
    """'<map stem>.floors.json' beside a map."""
    p = Path(map_yaml_path)
    return p.with_name(p.stem + ".floors.json")


# --- reading --------------------------------------------------------------------------------


def _number(v, key: str, limit: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > limit:
        raise ValueError(f"'{key}' must be a number within {limit:,.0f}")
    return float(v)


def _floor(d, folder: Path) -> Floor:
    if not isinstance(d, dict):
        raise ValueError("must be an object")
    known = {"id", "name", "level", "map", "offset"}
    extra = set(d) - known
    if extra:
        raise ValueError(f"unknown field '{sorted(extra)[0][:40]}'; the fields are {', '.join(sorted(known))}")
    if not isinstance(d.get("id"), str) or not ID.match(d["id"]):
        raise ValueError("'id' must be 1 to 64 letters, digits, '-' or '_'")
    name = d.get("name")
    if not isinstance(name, str) or not " ".join(name.split()) or len(" ".join(name.split())) > MAX_NAME:
        raise ValueError(f"'name' must be text of 1 to {MAX_NAME} characters")
    level = d.get("level")
    if isinstance(level, bool) or not isinstance(level, int) or abs(level) > MAX_LEVEL:
        raise ValueError(f"'level' must be a whole number from -{MAX_LEVEL} to {MAX_LEVEL}")
    m = d.get("map")
    if not isinstance(m, str) or not m.strip() or not m.endswith((".yaml", ".yml")):
        raise ValueError("'map' must name the floor's map YAML, relative to this file")
    offset = d.get("offset", {})
    if not isinstance(offset, dict) or set(offset) - {"x", "y", "yaw_deg"}:
        raise ValueError("'offset' must be {\"x\": metres, \"y\": metres, \"yaw_deg\": degrees}")
    x, y = (_number(offset.get(k, 0), f"offset.{k}", LIMIT_M) for k in ("x", "y"))
    yaw = _number(offset.get("yaw_deg", 0), "offset.yaw_deg", 360)
    return Floor(d["id"], " ".join(name.split()), level, (folder / m).resolve(), m, x, y, yaw)


def _facts(floor_map: dict) -> dict:
    """What the page needs to place a floor's cells: as /api/map's, without the picture's path and the cells."""
    keep = ("name", "display_name", "resolution", "origin", "width", "height")
    return {k: floor_map[k] for k in keep if k in floor_map}


class Floors:
    """The floors of the building, read once at the start. Empty when there is no floors file."""

    def __init__(self, path: Path | None, floors: list[Floor] | None = None, extra: dict | None = None):
        self.path = path
        self._floors = list(floors or [])
        self.extra = dict(extra or {})

    @classmethod
    def none(cls) -> Floors:
        return cls(None)

    @classmethod
    def load(cls, map_yaml_path: str | Path) -> Floors:
        """The floors beside this map. Raises ValueError that says what is wrong with the file, and where.

        Each floor's map is read here, so a floor that cannot be shown stops medbot at the start, not at the switch.
        """
        path = floors_file(map_yaml_path)
        if not path.exists():
            return cls(path)
        try:
            if not path.is_file():
                raise ValueError("not a regular file")
            size = path.stat().st_size
            if size > MAX_BYTES:
                raise ValueError(f"{size:,} bytes, more than the {MAX_BYTES:,} this reads")
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
            raise ValueError(f"{path}: cannot read the floors file: {' '.join(str(e).split())}") from None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise ValueError(f"{path}: 'schema' must be \"{SCHEMA}\"")
        raw = data.get("floors")
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_FLOORS:
            raise ValueError(f"{path}: 'floors' must be a list of 1 to {MAX_FLOORS} floors")
        floors: list[Floor] = []
        for i, d in enumerate(raw):
            try:
                f = _floor(d, path.parent)
            except ValueError as e:
                raise ValueError(f"{path}: floor {i + 1}: {e}") from None
            for other in floors:
                if other.id == f.id:
                    raise ValueError(f"{path}: floor {i + 1}: the id {f.id} is there twice")
                if other.level == f.level:
                    raise ValueError(f"{path}: floor {i + 1}: level {f.level} is there twice (one floor to a level)")
                if other.map_file == f.map_file:
                    raise ValueError(f"{path}: floor {i + 1}: the map {f.map} is there twice")
            try:
                facts = _facts(load_map(f.map_file))
            except ValueError as e:
                raise ValueError(f"{path}: floor {i + 1} ({f.id}): {e}") from None
            floors.append(Floor(f.id, f.name, f.level, f.map_file, f.map, f.x, f.y, f.yaw_deg, facts))
        if (floors[0].x, floors[0].y, floors[0].yaw_deg) != (0.0, 0.0, 0.0):
            raise ValueError(f"{path}: the first floor is the building's frame: its offset must be 0")
        if not any(f.map_file == Path(map_yaml_path).resolve() for f in floors):
            raise ValueError(f"{path}: no floor is {Path(map_yaml_path).name}, the map this file sits beside")
        return cls(path, floors, {k: v for k, v in data.items() if k not in ("schema", "floors")})

    def all(self) -> list[Floor]:
        """In the file's order (the first is the building's frame)."""
        return list(self._floors)

    def get(self, id: str) -> Floor | None:
        return next((f for f in self._floors if f.id == id), None)

    def of_map(self, map_file: Path | None) -> Floor | None:
        """The floor whose map this is; None for a map of no floor (a scan from the phone, say)."""
        if map_file is None:
            return None
        p = Path(map_file).resolve()
        return next((f for f in self._floors if f.map_file == p), None)

    def joins(self, places_of: Callable[[Floor], list], near_m: float = JOIN_M) -> list[dict]:
        """Stairs and elevators that lie near the same x, y on two levels next to each other: the same way up.

        places_of(floor) gives that floor's places (medbot.places.Place). Each place pairs with the nearest one of
        its kind on the next level up, within near_m in the building's frame. x, y: the building's frame.
        """
        by_level = sorted(self._floors, key=lambda f: f.level)
        out = []
        for low, high in zip(by_level, by_level[1:]):
            ups = [(p, high.to_building(p.x, p.y)) for p in places_of(high) if p.kind in JOIN_KINDS]
            taken: set[str] = set()
            for p in places_of(low):
                if p.kind not in JOIN_KINDS:
                    continue
                a = low.to_building(p.x, p.y)
                near = [(math.dist(a, b), q, b) for q, b in ups if q.kind == p.kind and q.id not in taken and math.dist(a, b) <= near_m]
                if not near:
                    continue
                _, q, b = min(near, key=lambda t: t[0])
                taken.add(q.id)
                out.append({"kind": p.kind, "name": p.name,
                            "a": {"floor": low.id, "x": round(a[0], 3), "y": round(a[1], 3)},
                            "b": {"floor": high.id, "x": round(b[0], 3), "y": round(b[1], 3)}})  # fmt: skip
        return out


# --- the routes -----------------------------------------------------------------------------


def said(floor: Floor, current: Floor | None) -> dict:
    """A floor as the route gives it: the file's fields, its map's facts, and where its cells are."""
    return floor.to_dict() | {"current": floor is current, "map": floor.facts | {"cells": f"/api/floors/{floor.id}/cells"}, "map_file": floor.map}


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """/api/floors, behind the guard. A bad floors file beside --map raises ValueError here: medbot stops at the start.

    The floors are the ones beside the map medbot started with; they stay when the panel's map changes.
    Tests find them at app.state.floors.
    """
    from .places import Places  # medbot.places imports medbot.panel: only here

    floors = Floors.load(ctx.map_file) if ctx.map_file and ctx.floor_map else Floors.none()
    app.state.floors = floors
    cells: dict[str, tuple[float, bytes]] = {}  # id -> (the map file's mtime, its cells gzipped)

    def places_of(f: Floor) -> list:
        try:
            return Places.load(f.map_file).all()
        except ValueError as e:  # a bad places file of another floor: no joins from it, the rest as it is
            log.warning("%s", e)
            return []

    def answer() -> dict:
        current = floors.of_map(ctx.map_file)
        why = ctx.real_robot() if floors.all() else None
        return {"floors": [said(f, current) for f in floors.all()], "current": current.id if current else None,
                "switch": {"allowed": bool(floors.all()) and why is None, "why": why},
                "joins": floors.joins(places_of) if len(floors.all()) > 1 else []}  # fmt: skip

    @app.get("/api/floors")
    async def floor_list(request: Request) -> JSONResponse:
        ctx.guard(request)
        return JSONResponse(answer(), headers=PRIVATE)

    @app.post("/api/floors/current")
    async def floor_current(request: Request) -> JSONResponse:
        ctx.guard(request)
        try:
            body = await request.json()
            id_ = body["id"]
            if not isinstance(id_, str):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, 'send {"id": "<a floor id>"}') from None
        floor = floors.get(id_)
        if floor is None:
            raise HTTPException(404, "no such floor" if floors.all() else "this building has one floor: no floors file beside the map")
        why = ctx.real_robot()
        if why is not None:
            raise HTTPException(409, f"The floor stays while {why}. The panel shows one floor of the real robot: restart medbot with that floor's --map.")
        if floors.of_map(ctx.map_file) is floor:
            return JSONResponse(answer(), headers=PRIVATE)
        try:
            floor_map = load_map(floor.map_file)
        except ValueError as e:
            raise HTTPException(500, f"the map of {floor.name} cannot be read: {e}") from None
        ctx.use_map(floor.map_file, floor_map)
        ctx.emit("map.changed", {"map": floor_map["name"], "version": ctx.map_version, "from": "floor", "floor": floor.id, "floor_name": floor.name})
        log.info("the panel shows %s (%s) now", floor.name, floor.map_file.name)
        return JSONResponse(answer(), headers=PRIVATE)

    @app.get("/api/floors/{id}/cells")
    async def floor_cells(request: Request, id: str) -> Response:
        """As /api/map/cells, for any floor: one byte for each cell, the top row first: 0 not seen, 1 floor seen, 2 in the way."""
        ctx.guard(request)
        floor = floors.get(id)
        if floor is None:
            raise HTTPException(404, "no such floor")
        try:
            mtime = floor.map_file.stat().st_mtime
            if id not in cells or cells[id][0] != mtime:
                cells[id] = (mtime, gzip.compress(load_map(floor.map_file)["cells"], 6))
        except (OSError, ValueError) as e:
            raise HTTPException(500, f"the map of {floor.name} cannot be read: {' '.join(str(e).split())}") from None
        return Response(cells[id][1], media_type="application/octet-stream", headers={**PRIVATE, "Content-Encoding": "gzip"})
