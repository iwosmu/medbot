"""Places: the fixed things of a building that a rescuer and the robot need.

Exits, ways in for rescuers, stairs, elevators, assembly points, and the
emergency equipment: AEDs, first aid kits, fire extinguishers, fire alarms,
stretchers. The operator puts them on the map in the panel; a building plan
or a scan can bring them too.

One file beside each map, '<map stem>.places.json':

    {"schema": "medbot.places/1",
     "places": [{"id": "<uuid>", "kind": "exit", "name": "Main entrance", "x": 1.20, "y": 3.40,
                 "note": "", "source": "operator"}]}

x, y: metres in the map's frame (the frame of the map's YAML, the robot's
pose and the panel's tags). source: "operator" (clicked on the map), "plan"
(taken from a building plan, not measured), "scan" (from a scan).

A place is information. It never changes what the robot may do: it is not
an obstacle and not a goal by itself. Nothing here imports the drive.

    places = Places.load(map_yaml)             # empty when the file is not there; a bad file raises ValueError
    places.add("aed", 3.1, 0.4, name="AED by the lift")
    routes = Routes.on(floor_map_dict)         # the walk planner on the map (nav/planner.py)
    places.nearest(("exit", "entry"), x, y, path_length=routes)   # (Place, metres by path) or None

docs/places.md says the rest; the HTTP routes are below (mount).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import tempfile
import threading
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .mapfile import FLOOR, IN_THE_WAY, load_map
from .space import find_space, simulation_map

if TYPE_CHECKING:  # medbot.panel imports this module: the other way round only for the type
    from .nav.floor import FloorMap
    from .nav.planner import GridPlanner
    from .panel import PanelContext

log = logging.getLogger("medbot.places")

SCHEMA = "medbot.places/1"


@dataclass(frozen=True)
class Kind:
    kind: str
    label: str
    group: str  # "way" | "equipment"
    proper: bool = False  # the label keeps its capital inside a sentence: "no AED on this map", but "no exit on this map"

    @property
    def in_text(self) -> str:
        return self.label if self.proper else self.label[0].lower() + self.label[1:]


# The kinds, in the order the panel lists them. A new kind is one line here (and, for its own picture, one line in
# static/places-icons.js; without that the panel draws a plain sign in its group's colour).
# AED and the Stop the bleed kit first: the two a rescuer needs fastest, so the panel offers and lists them first.
KINDS: tuple[Kind, ...] = (
    Kind("aed", "AED", "equipment", proper=True),
    Kind("bleeding_control_kit", "Stop the bleed kit", "equipment", proper=True),  # tourniquet and gauze, for heavy bleeding
    Kind("exit", "Exit", "way"),
    Kind("entry", "Entry for rescuers", "way"),
    Kind("assembly_point", "Assembly point", "way"),
    Kind("stairs", "Stairs", "way"),
    Kind("elevator", "Elevator", "way"),
    Kind("first_aid_kit", "First aid kit", "equipment"),
    Kind("stretcher", "Stretcher", "equipment"),
    Kind("fire_extinguisher", "Fire extinguisher", "equipment"),
    Kind("fire_alarm", "Fire alarm", "equipment"),
)
GROUPS = {"equipment": "Emergency equipment", "way": "Ways out and in"}  # in this order in the panel's list
LABELS = {k.kind: k.label for k in KINDS}
IN_TEXT = {k.kind: k.in_text for k in KINDS}
SOURCES = ("operator", "plan", "scan")

MAX_PLACES = 2000
MAX_BYTES = 2 * 1024 * 1024
MAX_NAME = 80
MAX_NOTE = 2000
LIMIT_M = 10_000.0  # a place further than this from the map's origin is a mistake, not a building (as medbot.space)
ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")


@dataclass(frozen=True)
class Place:
    id: str
    kind: str
    name: str
    x: float
    y: float
    note: str = ""
    source: str = "operator"

    def to_dict(self) -> dict:
        return asdict(self)


# --- checks: one plain sentence for each wrong field ------------------------------------


def _kind(v) -> str:
    if not isinstance(v, str) or v not in LABELS:
        raise ValueError(f"'kind' must be one of {', '.join(LABELS)}")
    return v


def _name(v) -> str:
    if not isinstance(v, str):
        raise ValueError("'name' must be text")
    v = " ".join(v.split())  # one line: it is a label on the map
    if not v:
        raise ValueError("'name' cannot be empty")
    if len(v) > MAX_NAME:
        raise ValueError(f"'name' must be at most {MAX_NAME} characters")
    return v


def _note(v) -> str:
    if not isinstance(v, str):
        raise ValueError("'note' must be text")
    v = v.strip()
    if len(v) > MAX_NOTE:
        raise ValueError(f"'note' must be at most {MAX_NOTE} characters")
    return v


def _metres(key: str, v) -> float:
    # bool is a number to Python, and JSON as Python reads it has NaN and Infinity: all three fail here.
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not -LIMIT_M <= v <= LIMIT_M:
        raise ValueError(f"'{key}' must be a number of metres, within {LIMIT_M:,.0f} m of the map's origin")
    return float(v)


def _source(v) -> str:
    if not isinstance(v, str) or v not in SOURCES:
        raise ValueError(f"'source' must be one of {', '.join(SOURCES)}")
    return v


def _place(d) -> Place:
    if not isinstance(d, dict):
        raise ValueError("each place must be a JSON object")
    known = {"id", "kind", "name", "x", "y", "note", "source"}
    extra = set(d) - known
    if extra:
        raise ValueError(f"unknown field '{sorted(extra)[0][:40]}'; the fields are {', '.join(sorted(known))}")
    if not isinstance(d.get("id"), str) or not ID.match(d["id"]):
        raise ValueError("'id' must be a uuid")
    for key in ("kind", "name", "x", "y"):
        if key not in d:
            raise ValueError(f"'{key}' is missing")
    return Place(d["id"], _kind(d["kind"]), _name(d["name"]), _metres("x", d["x"]), _metres("y", d["y"]),
                 _note(d.get("note", "")), _source(d.get("source", "operator")))  # fmt: skip


def places_file(map_file: str | Path) -> Path:
    """'<map stem>.places.json' beside a map."""
    map_file = Path(map_file)
    return map_file.with_name(map_file.stem + ".places.json")


def _kinds(kinds: str | Iterable[str]) -> set[str]:
    return {kinds} if isinstance(kinds, str) else set(kinds)


# --- the places of one map --------------------------------------------------------------


class Places:
    """The places of one map, and their file. Each change writes the whole file atomically, then holds the new list.

    Places.load(map_yaml) gives an empty one when the file is not there. Places.none() is for a medbot with
    no map: nothing to hold, and every change refused (there is no frame to put a place in).
    """

    def __init__(self, path: Path | None, places: Iterable[Place] = ()):
        self.path = path
        self._places: list[Place] = list(places)
        self._lock = threading.Lock()

    @classmethod
    def none(cls) -> Places:
        return cls(None)

    @classmethod
    def load(cls, map_yaml_path: str | Path) -> Places:
        """The places beside this map. Raises ValueError that says what is wrong with the file, and where."""
        path = places_file(map_yaml_path)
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
            raise ValueError(f"{path}: cannot read the places file: {' '.join(str(e).split())}") from None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise ValueError(f"{path}: 'schema' must be \"{SCHEMA}\"")
        raw = data.get("places")
        if not isinstance(raw, list) or len(raw) > MAX_PLACES:
            raise ValueError(f"{path}: 'places' must be a list of {MAX_PLACES} at most")
        places, seen = [], set()
        for i, d in enumerate(raw):
            try:
                place = _place(d)
            except ValueError as e:
                raise ValueError(f"{path}: place {i + 1}: {e}") from None
            if place.id in seen:
                raise ValueError(f"{path}: place {i + 1}: the id {place.id} is there twice")
            seen.add(place.id)
            places.append(place)
        return cls(path, places)

    # --- reading ---

    def all(self) -> list[Place]:
        return list(self._places)

    def get(self, id: str) -> Place | None:
        return next((p for p in self._places if p.id == id), None)

    def of_kind(self, *kinds: str) -> list[Place]:
        want = set()
        for k in kinds:
            want |= _kinds(k)
        return [p for p in self._places if p.kind in want]

    def to_dict(self) -> dict:
        return {"schema": SCHEMA, "places": [p.to_dict() for p in self._places]}

    # --- changes: each one writes the file ---

    def add(self, kind: str, x: float, y: float, name: str | None = None, note: str = "", source: str = "operator") -> Place:
        """A new place. With no name it is the kind's label and the next free number: "Exit 2"."""
        kind = _kind(kind)
        with self._lock:
            if len(self._places) >= MAX_PLACES:
                raise ValueError(f"a map holds {MAX_PLACES} places at most")
            if name is None or not str(name).strip():
                used = {p.name for p in self._places}
                n = 1 + sum(p.kind == kind for p in self._places)
                while f"{LABELS[kind]} {n}" in used:
                    n += 1
                name = f"{LABELS[kind]} {n}"
            place = Place(str(uuid.uuid4()), kind, _name(name), _metres("x", x), _metres("y", y), _note(note), _source(source))
            self._write([*self._places, place])
            return place

    def update(self, id: str, **changes) -> Place:
        """Change some of kind, name, x, y, note, source. Raises KeyError when there is no such place."""
        allowed = {"kind": _kind, "name": _name, "note": _note, "source": _source,
                   "x": lambda v: _metres("x", v), "y": lambda v: _metres("y", v)}  # fmt: skip
        for key in changes:
            if key not in allowed:
                raise ValueError(f"unknown field '{str(key)[:40]}'; the fields are {', '.join(allowed)}")
        tidy = {k: allowed[k](v) for k, v in changes.items()}
        with self._lock:
            at = next((i for i, p in enumerate(self._places) if p.id == id), None)
            if at is None:
                raise KeyError(id)
            place = replace(self._places[at], **tidy)
            self._write([*self._places[:at], place, *self._places[at + 1 :]])
            return place

    def remove(self, id: str) -> Place:
        """Raises KeyError when there is no such place. Returns the place as it was."""
        with self._lock:
            gone = self.get(id)
            if gone is None:
                raise KeyError(id)
            self._write([p for p in self._places if p.id != id])
            return gone

    def _write(self, places: list[Place]) -> None:
        """The whole file, atomically: a temporary file in the same folder, flushed to disk, then renamed over the old one.

        A crash or a full disk leaves the old file whole. Only when the write worked does this object hold the new list.
        """
        if self.path is None:
            raise ValueError("there is no map: start medbot with --map to put places on it")
        body = json.dumps({"schema": SCHEMA, "places": [p.to_dict() for p in places]}, ensure_ascii=False, indent=1) + "\n"
        size = len(body.encode("utf-8"))
        if size > MAX_BYTES:  # load() would refuse the file at the next start: never write one
            raise ValueError(f"the places file would be {size:,} bytes, more than the {MAX_BYTES:,} it may be: shorten notes or remove places")
        fd, tmp = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        try:  # the rename itself on disk
            dir_fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass  # not every file system lets a folder be synced; the file itself is whole
        self._places = places

    # --- the nearest ---

    def nearest(
        self, kinds: str | Iterable[str], x: float, y: float, path_length: Callable[[tuple[float, float], tuple[float, float]], float | None] | None = None
    ) -> tuple[Place, float] | None:
        """The nearest place of these kinds to (x, y), and its distance in metres. None when there is none (or none reachable).

        With path_length (a Routes, or any callable (start, goal) -> metres | None, None for "no path") the distance is
        by path; without it, a straight line. A path is never shorter than the straight line, so places are tried
        nearest first by the straight line (the MAX_CANDIDATES nearest only), and the search ends when the next one is
        already farther than the best path.
        """
        want = _kinds(kinds)
        here = (float(x), float(y))
        candidates = sorted((math.dist(here, (p.x, p.y)), i, p) for i, p in enumerate(self._places) if p.kind in want)
        if path_length is None:
            return (candidates[0][2], candidates[0][0]) if candidates else None
        best: tuple[Place, float] | None = None
        for straight, _, place in candidates[:MAX_CANDIDATES]:
            if best is not None and straight >= best[1]:
                break
            metres = path_length(here, (place.x, place.y))
            if metres is not None and (best is None or metres < best[1]):
                best = (place, metres)
        return best


# --- paths on the map -------------------------------------------------------------------

REACH_M = 1.0  # a place this close to floor the robot can stand on is reached from there: an AED hangs on a wall
MAX_CANDIDATES = 5  # places tried by path for one question: the nearest by a straight line
MAX_STEPS = 3_000_000  # cells one search may look at (a 63 x 63 m floor at 5 cm has 1.6 million, about 1 s each): then "too long"
GOAL_SIDES = 3  # a place on a wall is tried from up to this many sides (both sides of the wall)
SIDE_RAD = math.radians(75)  # two ways out of a wall closer than this in direction are the same side


@dataclass(frozen=True)
class Route:
    length_m: float
    points: list[tuple[float, float]]  # from the start to the place itself, map metres
    guessed_m: float = 0.0  # how much of it runs over floor from the building plan, not scanned (medbot.space)


class Routes:
    """Path lengths on the floor map with the walk planner (nav/planner.py): a callable for Places.nearest.

    The planner is the real walk's, for the robot's body with no extra margin. A start or a place off the allowed
    floor (a person by a wall, an AED on one) is joined to allowed floor within REACH_M by a straight piece that
    crosses no wall: it may leave the wall the point itself is in, on either side, but not go through another. A
    place is tried from the nearest floor on each side (both sides of its wall), and the shortest way is kept. The
    map's masks and the search's lists are made once; the answers are kept for the last few hundred questions.

    Slow on a large map (seconds for one path across 60 m): the server asks it in a PathWorker, another process.
    """

    def __init__(self, floor: FloorMap, planner: GridPlanner | None = None, reach_m: float = REACH_M, guessed: np.ndarray | None = None):
        from .nav.planner import GridPlanner

        self.floor = floor
        self.planner = planner or GridPlanner(margin_m=0.0)
        self.reach_m = reach_m
        self._allowed = self.planner.allowed(floor)
        self._prepared = self.planner.prepare(*self._allowed)
        self._areas = _areas(self._allowed[0])
        self.guessed = guessed if guessed is not None and guessed.shape == floor.shape else None
        self._kept: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    @classmethod
    def on(cls, floor_map: dict, planner: GridPlanner | None = None, guessed: np.ndarray | None = None) -> Routes:
        """On a map as medbot.mapfile.load_map gives it. Raises ValueError for a map the planner cannot take (a turned origin).

        guessed: the cells of floor from the building plan, not scanned (the space's guessed map), or None."""
        from .nav.floor import FloorMap

        if abs(floor_map["origin"][2] if len(floor_map["origin"]) > 2 else 0.0) > 1e-9:
            raise ValueError("a turned map origin is not supported by the planner")
        cells = np.frombuffer(floor_map["cells"], dtype=np.uint8).reshape(floor_map["height"], floor_map["width"])
        floor = FloorMap(cells == FLOOR, cells == IN_THE_WAY, float(floor_map["resolution"]),
                         (float(floor_map["origin"][0]), float(floor_map["origin"][1])), floor_map.get("name", ""))  # fmt: skip
        return cls(floor, planner, guessed=guessed)

    def _clear(self, p: tuple[float, float], cell: tuple[int, int]) -> bool:
        """The straight piece from p to the cell's centre crosses no wall, but for the one p itself is in."""
        q = self.floor.point(*cell)
        n = max(1, int(math.ceil(math.dist(p, q) / (self.floor.resolution / 2))))
        occupied, left = self.floor.occupied, False
        for k in range(n + 1):
            r, c = self.floor.cell(p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n)
            if not self.floor.inside(r, c):
                return False
            if occupied[r, c]:
                if left:
                    return False
            else:
                left = True
        return True

    def _snaps(self, p: tuple[float, float], sides: int = 1) -> list[tuple[int, int]]:
        """Allowed cells to join p to, nearest first: one, or the nearest on each of up to `sides` sides (directions from p)."""
        ok = self._allowed[0]
        r0, c0 = self.floor.cell(*p)
        if self.floor.inside(r0, c0) and ok[r0, c0]:
            return [(r0, c0)]
        reach = int(math.ceil(self.reach_m / self.floor.resolution))
        rows = slice(max(0, r0 - reach), max(0, min(ok.shape[0], r0 + reach + 1)))
        cols = slice(max(0, c0 - reach), max(0, min(ok.shape[1], c0 + reach + 1)))
        window = ok[rows, cols]
        if not window.any():
            return []
        rr, cc = np.nonzero(window)
        rr, cc = rr + rows.start, cc + cols.start
        res, (ox, oy), h = self.floor.resolution, self.floor.origin, self.floor.shape[0]
        d = np.hypot(ox + (cc + 0.5) * res - p[0], oy + (h - rr - 0.5) * res - p[1])
        out: list[tuple[int, int]] = []
        ways: list[float] = []  # the directions taken, in radians from p
        for i in np.argsort(d, kind="stable"):
            if d[i] > self.reach_m or len(out) >= sides:
                break
            cell = (int(rr[i]), int(cc[i]))
            q = self.floor.point(*cell)
            way = math.atan2(q[1] - p[1], q[0] - p[0])
            if any(abs(math.remainder(way - w, math.tau)) < SIDE_RAD for w in ways):  # nosemgrep: python.lang.compatibility.python37.python37-compatibility-math1 (medbot needs Python 3.12; math.remainder is there since 3.7)
                continue  # this side has its nearest cell already
            if self._clear(p, cell):
                out.append(cell)
                ways.append(way)
        return out

    def route(self, start: tuple[float, float], goal: tuple[float, float]) -> Route | None:
        """The path from start to the place, or None when the robot's body cannot get there (or the search is too long)."""
        key = (round(start[0], 2), round(start[1], 2), round(goal[0], 2), round(goal[1], 2))
        with self._lock:
            if key in self._kept:
                self._kept.move_to_end(key)
                return self._kept[key]
        found = self._route(start, goal)
        with self._lock:
            self._kept[key] = found
            while len(self._kept) > 512:
                self._kept.popitem(last=False)
        return found

    def _route(self, start, goal) -> Route | None:
        starts, goals = self._snaps(start)[:1], self._snaps(goal, GOAL_SIDES)
        best: Route | None = None
        for s in starts:
            for g in goals:
                if self._areas[s] != self._areas[g]:
                    continue
                a, b = self.floor.point(*s), self.floor.point(*g)
                plan = self.planner.plan(self.floor, a, b, allowed=self._allowed, prepared=self._prepared, max_steps=MAX_STEPS)
                if not plan.ok:
                    continue
                points = [(float(x), float(y)) for x, y in plan.path]
                if math.dist(start, points[0]) > 1e-6:
                    points.insert(0, (float(start[0]), float(start[1])))
                if math.dist(goal, points[-1]) > 1e-6:
                    points.append((float(goal[0]), float(goal[1])))
                length = sum(math.dist(p, q) for p, q in zip(points, points[1:]))
                if best is None or length < best.length_m:
                    best = Route(length, points, self._guessed_m(points))
        return best

    def _guessed_m(self, points: list[tuple[float, float]]) -> float:
        if self.guessed is None:
            return 0.0
        out = 0.0
        for p, q in zip(points, points[1:]):
            r, c = self.floor.cell((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
            if self.floor.inside(r, c) and self.guessed[r, c]:
                out += math.dist(p, q)
        return out

    def length(self, start: tuple[float, float], goal: tuple[float, float]) -> float | None:
        found = self.route(start, goal)
        return None if found is None else found.length_m

    __call__ = length


def nearest_route(routes: Routes, here: tuple[float, float], candidates: list[tuple[int, float, float]]) -> tuple[int, Route] | None:
    """Of the candidates (index, x, y), the one nearest by path, and its route. The MAX_CANDIDATES nearest by a straight
    line are tried, nearest first; the search ends when the next one is already farther than the best path."""
    best: tuple[int, Route] | None = None
    for straight, i, x, y in sorted((math.dist(here, (x, y)), i, x, y) for i, x, y in candidates)[:MAX_CANDIDATES]:
        if best is not None and straight >= best[1].length_m:
            break
        found = routes.route(here, (x, y))
        if found is not None and (best is None or found.length_m < best[1].length_m):
            best = (i, found)
    return best


# --- the path worker: another process, so a search never holds the server's event loop -------

_IN_WORKER: dict = {}


def _worker_start(floor_map: dict, guessed: bytes | None) -> None:
    mask = None if guessed is None else np.frombuffer(guessed, dtype=bool).reshape(floor_map["height"], floor_map["width"])
    _IN_WORKER["routes"] = Routes.on(floor_map, guessed=mask)


def _worker_ready() -> bool:
    return "routes" in _IN_WORKER


def _worker_nearest(here: tuple[float, float], candidates: list[tuple[int, float, float]]) -> tuple[int, Route] | None:
    return nearest_route(_IN_WORKER["routes"], here, candidates)


class Busy(Exception):
    """The path worker has this question, or too many, under way already: ask again in a moment."""


class PathWorker:
    """One process that plans paths on one map. Python's search holds the GIL; in a thread it would hold the event
    loop with it, and with it /api/stop and /ws/drive (seen: 0.4 s with one panel tab on a 63 m floor). In another
    process it holds nothing here. One question of a kind at a time; at most max_waiting at once; each one has
    timeout_s once the worker is up. Ask with `await nearest(...)`; close() when the map changes."""

    def __init__(self, floor_map: dict, guessed: np.ndarray | None = None, planned_on: str = "scanned",
                 timeout_s: float = 10.0, start_s: float = 60.0, max_waiting: int = 4):  # fmt: skip
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        small = {k: floor_map[k] for k in ("cells", "width", "height", "resolution", "origin", "name") if k in floor_map}
        mask = None if guessed is None else np.ascontiguousarray(guessed, dtype=bool).tobytes()
        # spawn, not fork: the server has threads, and a forked copy of them is not safe.
        self._pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), initializer=_worker_start, initargs=(small, mask))
        self.planned_on = planned_on
        self.timeout_s, self.start_s, self.max_waiting = timeout_s, start_s, max_waiting
        self._waiting: dict = {}
        self._started = self._pool.submit(_worker_ready)  # the process starts and makes its masks now

    @property
    def ready(self) -> bool:
        return self._started.done() and self._started.exception() is None

    def busy(self, key) -> bool:
        return key in self._waiting or len(self._waiting) >= self.max_waiting

    async def nearest(self, key, here: tuple[float, float], candidates: list[tuple[int, float, float]]) -> tuple[int, Route] | None:
        """Raises Busy, or TimeoutError when the answer takes longer than timeout_s."""
        if self.busy(key):
            raise Busy()
        self._waiting[key] = None  # taken now: a second question of this kind is Busy while this one waits for the start
        try:
            if not self.ready:
                await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(self._started)), self.start_s)
            job = self._pool.submit(_worker_nearest, here, candidates)
            self._waiting[key] = job
            return await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(job)), self.timeout_s)
        finally:
            job_ = self._waiting.get(key)
            if job_ is None or job_.done():
                self._waiting.pop(key, None)
            else:  # timed out: it stays in the worker (a process cannot be stopped mid-question); the key frees when it ends
                job_.add_done_callback(lambda _f, key=key: self._waiting.pop(key, None))

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def _areas(ok: np.ndarray) -> np.ndarray:
    """A number for each piece of allowed floor joined side by side (the planner's diagonal steps need both sides free,
    so this is what it can reach). 0: not allowed."""
    h, w = ok.shape
    out = np.zeros((h, w), dtype=np.int32)
    free = ok.tolist()
    seen = out.tolist()
    n = 0
    for r0 in range(h):
        row = free[r0]
        for c0 in range(w):
            if not row[c0] or seen[r0][c0]:
                continue
            n += 1
            seen[r0][c0] = n
            stack = [(r0, c0)]
            while stack:
                r, c = stack.pop()
                for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                    if 0 <= nr < h and 0 <= nc < w and free[nr][nc] and not seen[nr][nc]:
                        seen[nr][nc] = n
                        stack.append((nr, nc))
    return np.array(seen, dtype=np.int32)


# --- the HTTP routes ----------------------------------------------------------------------

MAX_BODY = 16_384
NEW = ("kind", "x", "y", "name", "note", "source")
CHANGE = ("kind", "x", "y", "name", "note", "source")


def kinds_list() -> list[dict]:
    return [{"kind": k.kind, "label": k.label, "group": k.group} for k in KINDS]


def mount(app: FastAPI, ctx: PanelContext, *, simulated_routes: bool = False) -> None:
    """Add the places to the app: GET, POST /api/places; PATCH, DELETE /api/places/{id}; GET /api/places/nearest.

    Every route calls the guard first, as the panel's others do. A bad places file beside --map raises ValueError
    here, so medbot stops at the start and says why. Tests find the places at app.state.places().
    """
    held: dict = {"gen": 0, "worker": None, "routes_why": None, "last": {}, "error": None}
    lock = threading.Lock()

    def take_map() -> None:
        """The places of the map in use. A file that cannot be read does not stop medbot (no drive page, no STOP): it
        starts with no places, says so loudly here and in the panel, and refuses to write over the file."""
        held["error"] = None
        try:
            held["places"] = Places.load(ctx.map_file) if ctx.map_file and ctx.floor_map else Places.none()
        except ValueError as e:
            held["places"], held["error"] = Places.none(), str(e)
            log.error("THE PLACES FILE CANNOT BE READ; medbot goes on with no places and will not write over it. %s", e)

    take_map()

    def new_map() -> None:
        # A scan from the phone made a new map: its own places file, its own planner. A search under way is for the old one.
        with lock:
            held["gen"] += 1
            old, held["worker"], held["routes_why"], held["last"] = held["worker"], None, None, {}
        if old is not None:
            old.close()
        take_map()

    ctx.on_map.append(new_map)
    if simulated_routes:
        ctx.on_model.append(new_map)
    app.state.places = lambda: held["places"]
    app.state.places_worker = lambda: held["worker"]  # for tests

    def source() -> tuple[dict, np.ndarray | None, str]:
        """The map to plan on. With a space beside the map (medbot.space) its closed map, the twin's world: the scanned
        map alone is ragged (a strip the scan missed cuts a corridor). Then the answer says how much of the way runs over
        floor from the building plan, not scanned. Else the scanned map, as a real walk plans."""
        space = find_space(ctx.map_file) if ctx.map_file else None
        if simulated_routes and ctx.map_file and ctx.floor_map:
            floor = simulation_map(ctx.map_file, ctx.floor_map, space)
            guessed = space.closed().guessed if space and space.guessed_map else None
            return floor, guessed, "simulation"
        if space is not None and space.closed_map is not None:
            return load_map(space.closed_map), space.closed().guessed, "closed"
        return ctx.floor_map, None, "scanned"

    def worker() -> PathWorker | None:
        """The path worker for the map in use, started at the first need. Slow (a map read): call it off the event loop.
        A map that changes while it is made: the one made is closed, and one is made for the new map."""
        for _ in range(3):
            made = make_worker()
            if made is not False:
                return made
        return None

    def make_worker():
        with lock:
            gen = held["gen"]
            if held["worker"] is not None or held["routes_why"] is not None or ctx.floor_map is None:
                return held["worker"]
        try:
            floor_map, guessed, on = source()
            if abs(floor_map["origin"][2] if len(floor_map["origin"]) > 2 else 0.0) > 1e-9:
                raise ValueError("a turned map origin is not supported by the planner")
            made = PathWorker(floor_map, guessed, on)
        except (ValueError, KeyError, OSError) as e:
            with lock:
                if gen == held["gen"]:
                    held["routes_why"] = f"the map cannot be planned on: {e}"
            return None
        with lock:
            if gen != held["gen"]:  # the map changed meanwhile: this worker is the old map's
                made.close()
                return False
            if held["worker"] is not None:  # another call made one meanwhile
                made.close()
                return held["worker"]
            held["worker"] = made
            return made

    async def warm() -> None:
        # The worker takes a second or more to start on a large map: started now when there are places to ask about.
        if held["places"].all():
            await asyncio.to_thread(worker)

    async def stop_worker() -> None:
        with lock:
            old, held["worker"] = held["worker"], None
        if old is not None:
            old.close()

    ctx.startup.append(warm)
    ctx.shutdown.append(stop_worker)

    async def body_of(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise HTTPException(413, f"the request is larger than {MAX_BODY} bytes")
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise HTTPException(422, "the body must be JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(422, "the body must be a JSON object")
        return body

    def fields(body: dict, allowed: tuple[str, ...]) -> dict:
        for key in body:
            if key not in allowed:
                raise HTTPException(422, f"unknown field '{str(key)[:40]}'; the fields are {', '.join(allowed)}")
        return body

    def writable() -> Places:
        places = held["places"]
        if held["error"]:
            raise HTTPException(409, f"the places file cannot be read, so nothing is written over it: {held['error']}")
        if places.path is None:
            raise HTTPException(409, "there is no map: start medbot with --map to put places on it")
        return places

    def written(change):
        try:
            return change()
        except KeyError:
            raise HTTPException(404, "no such place") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        except OSError as e:
            log.error("cannot write %s: %s", held["places"].path, e)
            raise HTTPException(500, f"the places file cannot be written: {e.strerror or type(e).__name__}") from None

    def said(place: Place) -> dict:
        return {"id": place.id, "kind": place.kind, "label": LABELS[place.kind], "name": place.name, "x": round(place.x, 3), "y": round(place.y, 3), "source": place.source}

    @app.get("/api/places")
    async def place_list(request: Request) -> dict:
        ctx.guard(request)
        places = held["places"]
        return {"places": [p.to_dict() for p in places.all()], "kinds": kinds_list(), "groups": GROUPS,
                "editable": places.path is not None and not held["error"], "error": held["error"]}  # fmt: skip

    @app.post("/api/places")
    async def place_add(request: Request) -> JSONResponse:
        ctx.guard(request)
        body = fields(await body_of(request), NEW)
        for key in ("kind", "x", "y"):
            if key not in body:
                raise HTTPException(422, f"'{key}' is missing")
        places = writable()
        place = written(lambda: places.add(body["kind"], body["x"], body["y"], name=body.get("name"), note=body.get("note", ""), source=body.get("source", "operator")))
        ctx.emit("place.added", said(place) | {"by": "operator"})
        return JSONResponse(place.to_dict(), status_code=201)

    @app.patch("/api/places/{id}")
    async def place_change(request: Request, id: str) -> dict:
        ctx.guard(request)
        body = fields(await body_of(request), CHANGE)
        places = writable()
        was = places.get(id)
        if was is None:
            raise HTTPException(404, "no such place")
        # Moved on the map by the operator: the place is now where they clicked, whatever brought it first.
        if ("x" in body or "y" in body) and "source" not in body:
            body = body | {"source": "operator"}
        place = written(lambda: places.update(id, **body))
        changed = {k: getattr(place, k) for k in body if getattr(place, k) != getattr(was, k)}
        if changed:
            ctx.emit("place.changed", said(place) | {"changed": changed, "was": {k: getattr(was, k) for k in changed}, "by": "operator"})
        return place.to_dict()

    @app.delete("/api/places/{id}")
    async def place_remove(request: Request, id: str) -> Response:
        ctx.guard(request)
        places = writable()
        gone = written(lambda: places.remove(id))
        ctx.emit("place.removed", said(gone) | {"by": "operator"})
        return Response(status_code=204)

    @app.get("/api/places/nearest")
    async def place_nearest(request: Request) -> dict:
        """The nearest place of the kinds asked, by path on the map, and the path. Nothing moves."""
        ctx.guard(request)
        q = request.query_params
        kinds = [k for k in (q.get("kinds") or "").split(",") if k]
        if not kinds:
            raise HTTPException(422, f"'kinds' must name one or more of {', '.join(LABELS)}, joined by commas")
        for k in kinds:
            if k not in LABELS:
                raise HTTPException(422, f"'kinds': '{k[:40]}' is not one of {', '.join(LABELS)}")
        try:
            x, y = (_metres(k, float(q.get(k, ""))) for k in ("x", "y"))
        except ValueError:
            raise HTTPException(422, "'x' and 'y' must be numbers of metres in the map's frame") from None
        places = held["places"]
        words = " or ".join(IN_TEXT[k] for k in kinds)
        found = places.of_kind(*kinds)
        if not found:
            return {"place": None, "path_m": None, "path": [], "by": None, "planned_on": None, "reason": f"no {words} on this map"}
        w = await asyncio.to_thread(worker)
        gen, places = held["gen"], held["places"]  # after the worker: a new map may have come while it was made
        found = places.of_kind(*kinds)
        if not found:
            return {"place": None, "path_m": None, "path": [], "by": None, "planned_on": None, "reason": f"no {words} on this map"}
        if w is None:
            # No planner on this map: a straight line, and the answer says so. Not a path a person can walk.
            near = places.nearest(kinds, x, y)
            return {"place": near[0].to_dict(), "path_m": round(near[1], 2), "path": [[x, y], [near[0].x, near[0].y]], "by": "straight",
                    "planned_on": None, "reason": held["routes_why"] or "no map to plan on"}  # fmt: skip
        key = tuple(sorted(kinds))
        try:
            best = await w.nearest(key, (x, y), [(i, p.x, p.y) for i, p in enumerate(found)])
        except (Busy, TimeoutError) as e:
            # The worker has this question (or too many) under way, or it took too long: the last answer, marked old, or 503.
            # Nothing waits here, so a STOP is never behind a search.
            last = held["last"].get(key)
            why = "the path search took too long" if isinstance(e, TimeoutError) else "a path search is under way"
            if last is None:
                raise HTTPException(503, f"{why}: ask again in a moment") from None
            return last | {"stale": True, "reason": why}
        if gen != held["gen"]:
            raise HTTPException(503, "the map changed: ask again") from None
        if best is None:
            answer = {"place": None, "path_m": None, "path": [], "by": "path", "planned_on": w.planned_on, "guessed": False,
                      "reason": f"no path to any {words} for the robot's body"}  # fmt: skip
        else:
            place, route = found[best[0]], best[1]
            answer = {"place": place.to_dict(), "path_m": round(route.length_m, 2), "path": [[round(px, 3), round(py, 3)] for px, py in route.points],
                      "by": "path", "planned_on": w.planned_on, "guessed": route.guessed_m > 0, "guessed_m": round(route.guessed_m, 1)}  # fmt: skip
        held["last"][key] = answer
        return answer
