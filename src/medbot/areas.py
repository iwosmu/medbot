"""Areas: the rooms and zones of a floor, as data. Information only.

One file beside each map, '<map stem>.areas.json' (made from the building plan, or by hand):

    {"schema": "medbot.areas/1",
     "areas": [{"id": "kitchen", "name": "Kitchen", "code": "K.1", "kind": "kitchen",
                "polygon": [[x, y], ...],      # map metres, 3 or more points, not closed
                "label": [x, y],               # where the name is drawn; optional: the polygon's centroid
                "note": "", "source": "plan",  # "plan" | "operator" | "scan"
                "facts": {"seats": 40}}]}      # free key/value, kept and returned as it is

Other top-level keys (a "made_from" text, say) are kept as they are.

An area never changes what the robot may do: it is not an obstacle and not a goal. Nothing here imports the drive.
It only names where a point is: "Injured person 1 · in Kitchen".

    areas = Areas.load(map_yaml)    # empty when the file is not there; a bad file raises ValueError
    areas.at(x, y)                  # the area the point is in (on an edge counts as in); the smallest when several
    areas.named("kit")              # the areas whose name or code holds the text, exact matches first

    GET /api/areas   {"areas": [...], "kinds": [{kind, label}], "editable": false}   read only in this version
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request
from fastapi.responses import Response

if TYPE_CHECKING:
    from .panel import PanelContext

log = logging.getLogger("medbot.areas")

SCHEMA = "medbot.areas/1"
MAX_BYTES = 4 * 1024 * 1024
MAX_AREAS = 2000
MAX_POINTS = 2000  # in one polygon
LIMIT_M = 10_000.0  # as medbot.space: further from the map's origin is a mistake, not a building
SOURCES = ("plan", "operator", "scan")
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}

# The kinds, in the order the panel lists them. A new kind is one line here (and one in static/panel/areas.js for
# a sign of its own, if it needs one).
KINDS: tuple[tuple[str, str], ...] = (
    ("room", "Room"),
    ("meeting_room", "Meeting room"),
    ("kitchen", "Kitchen"),
    ("restroom", "Restroom"),
    ("elevator", "Elevator"),
    ("stairs", "Stairs"),
    ("corridor", "Corridor"),
    ("open_space", "Open space"),
    ("library", "Library"),
    ("workshop", "Workshop"),
    ("office", "Office"),
    ("service_desk", "Service desk"),
    ("entrance", "Entrance"),
    ("atrium", "Atrium"),
    ("zone", "Zone"),
    ("other", "Other"),
)
LABELS = dict(KINDS)


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    code: str
    kind: str
    polygon: tuple[tuple[float, float], ...]
    label: tuple[float, float] | None
    note: str
    source: str
    facts: dict[str, Any] = field(default_factory=dict, hash=False, compare=True)

    @property
    def area_m2(self) -> float:
        return abs(_signed_area(self.polygon))

    @property
    def label_at(self) -> tuple[float, float]:
        """Where the name goes: the file's "label", else the polygon's centroid."""
        return self.label if self.label is not None else _centroid(self.polygon)

    def contains(self, x: float, y: float) -> bool:
        return _inside(self.polygon, x, y)

    def to_dict(self) -> dict:
        """As the file holds it."""
        out = {"id": self.id, "name": self.name, "code": self.code, "kind": self.kind, "polygon": [list(p) for p in self.polygon]}
        if self.label is not None:
            out["label"] = list(self.label)
        return out | {"note": self.note, "source": self.source, "facts": self.facts}


def areas_file(map_yaml_path: str | Path) -> Path:
    """'<map stem>.areas.json' beside a map."""
    p = Path(map_yaml_path)
    return p.with_name(p.stem + ".areas.json")


# --- geometry -------------------------------------------------------------------------------


def _signed_area(poly) -> float:
    return 0.5 * sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly)))  # counter-clockwise: positive


def _centroid(poly) -> tuple[float, float]:
    a = _signed_area(poly)
    if abs(a) < 1e-9:  # a polygon with no area: the mean of its points
        return (sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))
    cx = cy = 0.0
    for i in range(len(poly)):
        (x0, y0), (x1, y1) = poly[i - 1], poly[i]
        cross = x0 * y1 - x1 * y0
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    return (cx / (6 * a), cy / (6 * a))


def _on_segment(x, y, a, b, eps=1e-6) -> bool:
    (x0, y0), (x1, y1) = a, b
    if abs((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) > eps * max(1.0, math.hypot(x1 - x0, y1 - y0)):
        return False
    return min(x0, x1) - eps <= x <= max(x0, x1) + eps and min(y0, y1) - eps <= y <= max(y0, y1) + eps


def _inside(poly, x: float, y: float) -> bool:
    """Even-odd rule; a point on an edge or a corner is inside."""
    inside = False
    for i in range(len(poly)):
        a, b = poly[i - 1], poly[i]
        if _on_segment(x, y, a, b):
            return True
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inside = not inside
    return inside


# --- reading --------------------------------------------------------------------------------


def _metres(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= LIMIT_M


def _point(v, what: str) -> tuple[float, float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2 or not all(_metres(c) for c in v):
        raise ValueError(f"'{what}' must be [x, y], numbers of metres within {LIMIT_M:,.0f} m")
    return (float(v[0]), float(v[1]))


def _text(d: dict, key: str, most: int, need: bool = False) -> str:
    v = d.get(key, "")
    if not isinstance(v, str) or len(v) > most or (need and not v.strip()):
        raise ValueError(f"'{key}' must be text of {most} characters at most" + (", not empty" if need else ""))
    return v.strip()


def _area(d) -> Area:
    if not isinstance(d, dict):
        raise ValueError("must be an object")
    id_ = _text(d, "id", 80, need=True)
    kind = d.get("kind")
    if kind not in LABELS:
        raise ValueError(f"'kind' must be one of {', '.join(LABELS)}")
    raw = d.get("polygon")
    if not isinstance(raw, list) or not 3 <= len(raw) <= MAX_POINTS:
        raise ValueError(f"'polygon' must be a list of 3 to {MAX_POINTS} points [x, y]")
    polygon = tuple(_point(p, "polygon") for p in raw)
    if len(polygon) > 3 and polygon[0] == polygon[-1]:
        polygon = polygon[:-1]  # closed by its writer: the same shape
    label = None if d.get("label") is None else _point(d["label"], "label")
    source = d.get("source", "plan")
    if source not in SOURCES:
        raise ValueError(f"'source' must be one of {', '.join(SOURCES)}")
    facts = d.get("facts", {})
    if not isinstance(facts, dict):
        raise ValueError("'facts' must be an object of names and values")
    return Area(id_, _text(d, "name", 120, need=True), _text(d, "code", 40), kind, polygon, label, _text(d, "note", 2000), source, facts)


class Areas:
    """The areas beside one map, read once. Read only in this version."""

    def __init__(self, path: Path | None, areas: list[Area] | None = None, extra: dict | None = None):
        self.path = path
        self._areas = list(areas or [])
        self.extra = dict(extra or {})  # the file's other top-level keys, kept

    @classmethod
    def none(cls) -> Areas:
        return cls(None)

    @classmethod
    def load(cls, map_yaml_path: str | Path) -> Areas:
        """The areas beside this map. Raises ValueError that says what is wrong with the file, and where."""
        path = areas_file(map_yaml_path)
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
            raise ValueError(f"{path}: cannot read the areas file: {' '.join(str(e).split())}") from None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise ValueError(f"{path}: 'schema' must be \"{SCHEMA}\"")
        raw = data.get("areas")
        if not isinstance(raw, list) or len(raw) > MAX_AREAS:
            raise ValueError(f"{path}: 'areas' must be a list of {MAX_AREAS} at most")
        areas, seen = [], set()
        for i, d in enumerate(raw):
            try:
                area = _area(d)
            except ValueError as e:
                raise ValueError(f"{path}: area {i + 1}: {e}") from None
            if area.id in seen:
                raise ValueError(f"{path}: area {i + 1}: the id {area.id} is there twice")
            seen.add(area.id)
            areas.append(area)
        return cls(path, areas, {k: v for k, v in data.items() if k not in ("schema", "areas")})

    def all(self) -> list[Area]:
        return list(self._areas)

    def get(self, id: str) -> Area | None:
        return next((a for a in self._areas if a.id == id), None)

    def at(self, x: float, y: float) -> Area | None:
        """The area the point is in, the smallest one when several hold it (a room inside a zone). None outside all."""
        holding = [a for a in self._areas if a.contains(x, y)]
        return min(holding, key=lambda a: a.area_m2) if holding else None

    def named(self, text: str) -> list[Area]:
        """The areas whose name or code holds the text, any case: exact matches first, then the rest in file order."""
        t = " ".join(str(text).split()).casefold()
        if not t:
            return []
        hits = [a for a in self._areas if t in a.name.casefold() or (a.code and t in a.code.casefold())]
        return sorted(hits, key=lambda a: 0 if t in (a.name.casefold(), a.code.casefold()) else 1)


# --- the routes -----------------------------------------------------------------------------


def said(area: Area) -> dict:
    """An area as the route gives it: the file's fields, and where its name goes and how large it is."""
    return area.to_dict() | {"label_at": [round(c, 3) for c in area.label_at], "area_m2": round(area.area_m2, 1), "kind_label": LABELS[area.kind]}


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """GET /api/areas, behind the guard. A bad areas file beside --map raises ValueError here: medbot stops at the start.

    The mission log's events that carry a point (x, y) get "area": the name of the area it is in, when there is one.
    Tests find the areas at app.state.areas().
    """
    held = {"areas": Areas.load(ctx.map_file) if ctx.map_file and ctx.floor_map else Areas.none()}

    def new_map() -> None:
        held["areas"] = Areas.none()
        try:
            held["areas"] = Areas.load(ctx.map_file) if ctx.map_file and ctx.floor_map else Areas.none()
        except ValueError as e:
            log.error("%s", e)

    ctx.on_map.append(new_map)
    app.state.areas = lambda: held["areas"]

    # Each event with a point says which area it is in: "area" (the name), added when the data has none of its own.
    emit = ctx.emit

    def emit_with_area(kind: str, data: dict) -> None:
        if isinstance(data, dict) and "area" not in data and _metres(data.get("x")) and _metres(data.get("y")):
            area = held["areas"].at(float(data["x"]), float(data["y"]))
            if area is not None:
                data = data | {"area": area.name}
        emit(kind, data)

    ctx.emit = emit_with_area
    # The tags' own events (incident.created, a move in incident.updated) are written by the store itself.
    store = getattr(app.state, "incidents", None)
    if store is not None:
        store.area_of = lambda x, y: (lambda a: a.name if a else None)(held["areas"].at(x, y))

    @app.get("/api/areas")
    async def area_list(request: Request) -> Response:
        ctx.guard(request)
        areas = held["areas"]
        body = {"areas": [said(a) for a in areas.all()], "kinds": [{"kind": k, "label": label} for k, label in KINDS], "editable": False}
        return Response(json.dumps(body | ({"made_from": areas.extra["made_from"]} if isinstance(areas.extra.get("made_from"), str) else {})), media_type="application/json", headers=PRIVATE)
