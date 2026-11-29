"""One space for every simulation (issue #32): a folder made from one scan by scripts/make-space.py.

    spaces/space-v1/
        space-v1.yaml + .png                 the map as scanned: what the operator sees, what a real walk plans on
        space-v1.closed.yaml + .png          the true world for simulations: floor or wall, nothing unknown
        space-v1.guessed.png                 which floor of the closed map nobody saw (white): guessed, not scanned
        space-v1.cloud.json, .points.bin, .model.json, .mesh.json, .mesh.glb    the 3D panel's pieces
        space-v1.space.json                  this module: the rest

The closed map marks candidate simulation floor. The simulation intersects it
with the clean model's floor outline and excludes scanned obstacles and the
footprints of the rendered walls and furniture. Without a floor outline,
only scanned floor is traversable. An opening missed by the scan can connect
rooms when both the closed map and the model support it. The panel can draw
guessed plan floor separately, including areas the robot cannot reach.

'<name>.space.json':

    {
      "schema": "medbot.space/1",
      "name": "space-v1",
      "scanned_map": "space-v1.yaml",
      "closed_map": "space-v1.closed.yaml" | null,
      "guessed_map": "space-v1.guessed.png" | null,
      "start": {"x": 0.03, "y": 0.03, "yaw_deg": 90.0},   # where Cerber stands at the start
      "access_point": {"x": 0.03, "y": 0.03} | null,      # where the wifi is
      "people": [{"x": 7.1, "y": -3.2, "name": "person 1"}, ...],   # test people, for the explore simulation (#30)
      "made_from": {"scan": "...", "scan_sha256": "...", "made": "...", "commit": "...", "cut_m": [0.08, 0.6]},
      "checked_against_building": false                   # a person sets it, after one door and one corner were compared
    }

For simulations: `load_space(folder)` (or a map's YAML, or the JSON) gives a
`Space`; `space.closed(for_motion=True)` gives its collision world as arrays. For the server:
`find_space(map_file)` gives the space beside `--map`, or None. The twin
then walks in the closed map, starts at "start", and takes "access_point"
for its signal model until an Access point tag on the panel says another.

    GET /api/map/space   {"space": <Space.to_dict()>} or {"space": null}
"""

from __future__ import annotations

import io
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from .files import MB, checked
from .mapfile import load_map

if TYPE_CHECKING:
    from .twin.sim import Twin

SPACE_SCHEMA = "medbot.space/1"
MAX_BYTES = 256 * 1024
MAX_PEOPLE = 100
LIMIT_M = 10_000.0  # a place further than this from the map's origin is a mistake, not a building
NOT_SEEN, FLOOR, IN_THE_WAY = 0, 1, 2  # as medbot.app's map cells
GREY_FREE, GREY_OCCUPIED = 254, 0  # map_server's picture


# --- what a space holds ------------------------------------------------------------------


@dataclass(frozen=True)
class Start:
    """Where Cerber stands at the start: map metres, the yaw in degrees."""

    x: float
    y: float
    yaw_deg: float

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.yaw_deg)


@dataclass(frozen=True)
class Person:
    """A test person: map metres and a name."""

    x: float
    y: float
    name: str


@dataclass(frozen=True)
class Closed:
    """The true world of a space, as arrays of the map's shape, row 0 the top row."""

    walls: np.ndarray  # bool: wall, or anything the robot cannot be in
    guessed: np.ndarray  # bool: floor nobody saw (inside the building's outline); never a wall
    resolution: float
    origin: tuple[float, float]  # the map point of the lower-left corner


@dataclass(frozen=True)
class Space:
    name: str
    folder: Path
    file: Path
    scanned_map: Path
    closed_map: Path | None
    guessed_map: Path | None
    start: Start
    access_point: tuple[float, float] | None
    people: tuple[Person, ...]
    made_from: dict
    checked_against_building: bool = False

    def closed(self, *, for_motion: bool = False) -> Closed:
        """Read the published plan; for simulated motion, also enforce scan and model geometry."""
        m = simulation_map(self.scanned_map, load_map(self.scanned_map), self) if for_motion else load_map(self.closed_map or self.scanned_map)
        cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"])
        guessed = np.zeros(cells.shape, dtype=bool)
        if self.closed_map is not None and self.guessed_map is not None:
            guessed = _read_mask(self.guessed_map, cells.shape)
        return Closed(cells != FLOOR, guessed & (cells == FLOOR), float(m["resolution"]), (float(m["origin"][0]), float(m["origin"][1])))

    def to_dict(self) -> dict:
        """As the JSON file holds it, map files named relative to the folder."""

        def rel(p: Path | None) -> str | None:
            return None if p is None else p.relative_to(self.folder).as_posix()

        return {
            "schema": SPACE_SCHEMA,
            "name": self.name,
            "scanned_map": rel(self.scanned_map),
            "closed_map": rel(self.closed_map),
            "guessed_map": rel(self.guessed_map),
            "start": {"x": self.start.x, "y": self.start.y, "yaw_deg": self.start.yaw_deg},
            "access_point": None if self.access_point is None else {"x": self.access_point[0], "y": self.access_point[1]},
            "people": [{"x": p.x, "y": p.y, "name": p.name} for p in self.people],
            "made_from": dict(self.made_from),
            "checked_against_building": self.checked_against_building,
        }


# --- reading -----------------------------------------------------------------------------


def space_file(map_file: Path) -> Path:
    """'<map stem>.space.json' beside a map."""
    return map_file.with_name(map_file.stem + ".space.json")


def _metres(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= LIMIT_M


def _place(path: Path, key: str, v, keys: tuple[str, ...]) -> dict[str, float]:
    if not isinstance(v, dict) or not all(_metres(v.get(k)) for k in keys):
        raise ValueError(f"{path}: '{key}' must be {{{', '.join(repr(k) for k in keys)}}}, numbers within {LIMIT_M:,.0f} m")
    return {k: float(v[k]) for k in keys}


def _named(path: Path, key: str, value, suffixes: tuple[str, ...], max_bytes: int) -> Path:
    """A file the space names: inside its folder, there, and of the right kind."""
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError(f"{path}: '{key}' must name a file inside {path.parent}")
    try:
        return checked(path.parent / value, suffixes, max_bytes, inside=path.parent)
    except (OSError, ValueError) as e:
        raise ValueError(f"{path}: '{key}': {' '.join(str(e).split())}") from None


def _read(path: Path) -> Space:
    try:
        path = checked(path, (".json",), MAX_BYTES)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"{path}: cannot read the space file: {' '.join(str(e).split())}") from None
    if not isinstance(data, dict) or data.get("schema") != SPACE_SCHEMA:
        raise ValueError(f"{path}: 'schema' must be \"{SPACE_SCHEMA}\"")
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError(f"{path}: 'name' must be text")
    beside = path.name[: -len(".space.json")] + ".yaml" if path.name.endswith(".space.json") else f"{name}.yaml"
    scanned = _named(path, "scanned_map", data.get("scanned_map", beside), (".yaml", ".yml"), MB)
    closed = None if data.get("closed_map") is None else _named(path, "closed_map", data["closed_map"], (".yaml", ".yml"), MB)
    guessed = None if data.get("guessed_map") is None else _named(path, "guessed_map", data["guessed_map"], (".png",), 64 * MB)
    s = _place(path, "start", data.get("start"), ("x", "y", "yaw_deg"))
    ap = data.get("access_point")
    ap = None if ap is None else tuple(_place(path, "access_point", ap, ("x", "y")).values())
    raw = data.get("people", [])
    if not isinstance(raw, list) or len(raw) > MAX_PEOPLE:
        raise ValueError(f"{path}: 'people' must be a list of {MAX_PEOPLE} at most")
    people = []
    for i, p in enumerate(raw):
        one = _place(path, "people", p, ("x", "y"))
        label = p.get("name")
        people.append(Person(one["x"], one["y"], label if isinstance(label, str) and label else f"person {i + 1}"))
    checked_flag = data.get("checked_against_building", False)
    if not isinstance(checked_flag, bool):
        raise ValueError(f"{path}: 'checked_against_building' must be true or false")
    made_from = data.get("made_from", {})
    if not isinstance(made_from, dict):
        raise ValueError(f"{path}: 'made_from' must be a JSON object")
    return Space(name, path.parent, path, scanned, closed, guessed, Start(s["x"], s["y"], s["yaw_deg"]), ap, tuple(people), made_from, checked_flag)


def load_space(target: str | Path) -> Space:
    """A space from its folder, its '.space.json', or the YAML of its scanned or closed map. Raises ValueError."""
    target = Path(target)
    if target.is_dir():
        found = sorted(target.glob("*.space.json"))
        mine = target / f"{target.name}.space.json"
        if mine in found:
            return _read(mine)
        if len(found) == 1:
            return _read(found[0])
        raise ValueError(f"{target}: {'no' if not found else 'more than one'} .space.json file in the folder")
    if target.suffix in (".yaml", ".yml"):
        space = find_space(target)
        if space is None:
            raise ValueError(f"{target}: no space file beside this map")
        return space
    return _read(target)


def find_space(map_file: str | Path) -> Space | None:
    """The space beside a map ('<stem>.space.json', also for '<stem>.closed.yaml'), or None. A bad file raises ValueError."""
    map_file = Path(map_file)
    for path in (space_file(map_file), map_file.with_name(map_file.stem.removesuffix(".closed") + ".space.json")):
        if path.exists():
            return _read(path)
    return None


# --- writing -----------------------------------------------------------------------------


def _read_mask(path: Path, shape: tuple[int, int]) -> np.ndarray:
    from PIL import Image

    with Image.open(path) as im:
        mask = np.asarray(im.convert("L")) > 127
    if mask.shape != shape:
        raise ValueError(f"{path}: {mask.shape[1]} x {mask.shape[0]} cells; the map has {shape[1]} x {shape[0]}")
    return mask


def _png(grey: np.ndarray) -> bytes:
    out = io.BytesIO()
    from PIL import Image

    Image.fromarray(grey.astype(np.uint8), "L").save(out, "PNG", optimize=True)
    return out.getvalue()


def _model_masks(model: dict, shape: tuple[int, int], resolution: float, origin) -> tuple[np.ndarray, np.ndarray]:
    """Model floor and solid footprints in the scan's top-down image frame."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    h, w = shape

    def px(p):
        return ((p[0] - origin[0]) / resolution, h - (p[1] - origin[1]) / resolution)

    def polygons(parts):
        result = Image.new("1", (w, h))
        for part in parts:
            holes = part.get("holes", [])
            # A hole removes only its own polygon. Another overlapping solid may fill it.
            layer = Image.new("1", (w, h)) if holes else result
            pen = ImageDraw.Draw(layer)
            pen.polygon([px(p) for p in part["outline"]], fill=1)
            for hole in holes:
                pen.polygon([px(p) for p in hole], fill=0)
            if holes:
                result = ImageChops.logical_or(result, layer)
        return result

    inside = polygons(model["floor"])
    solids = polygons(model["things"])
    pen = ImageDraw.Draw(solids)
    for wall in model["walls"]:
        (ax, ay), (bx, by) = wall["a"], wall["b"]
        length = math.hypot(bx - ax, by - ay)
        if length == 0:
            continue
        sx, sy = -(by - ay) * wall["t"] / (2 * length), (bx - ax) * wall["t"] / (2 * length)
        ring = [(ax - sx, ay - sy), (bx - sx, by - sy), (bx + sx, by + sy), (ax + sx, ay + sy)]
        pen.polygon([px(p) for p in ring], fill=1)
    # Rasterization rounds vertices to pixels. Exclude the one-cell boundary band so a
    # cell touching either side of a solid or the edge of the floor is never traversable.
    return np.asarray(inside.filter(ImageFilter.MinFilter(3)), dtype=bool), np.asarray(solids.filter(ImageFilter.MaxFilter(3)), dtype=bool)


def _floor_from_model(cells, model, resolution, origin):
    if model is None:
        return cells == FLOOR
    inside, solids = _model_masks(model, cells.shape, resolution, origin)
    # A closed layer can extend far outside the 3D building. Inferred openings
    # require a bounded floor polygon, and never take priority over a scanned obstacle.
    floor = inside & (cells != IN_THE_WAY) if model["floor"] else cells == FLOOR
    return floor & ~solids


def simulation_map(map_file: Path, scanned: dict, space: Space | None) -> dict:
    """The simulator can move inside the modeled floor, clear of both scanned and modeled obstacles."""
    from .panel.model import load_model

    closed = scanned
    if space and space.closed_map:
        if map_file.resolve() == space.closed_map:
            # The CLI also accepts the closed YAML. Still use the source scan and its
            # model as evidence, not the closed picture twice under different names.
            map_file = space.scanned_map
            scanned = load_map(map_file)
        else:
            closed = load_map(space.closed_map)
    if any(closed[k] != scanned[k] for k in ("width", "height", "resolution")) or closed["origin"][:2] != scanned["origin"][:2]:
        raise ValueError(f"{space.closed_map}: the closed map must have the scanned map's cells, size and origin")
    model = load_model(map_file)
    if model is None and closed is scanned:
        return scanned
    shape = (scanned["height"], scanned["width"])
    seen = np.frombuffer(scanned["cells"], dtype=np.uint8).reshape(shape)
    free = _floor_from_model(seen, model, scanned["resolution"], scanned["origin"])
    free &= np.frombuffer(closed["cells"], dtype=np.uint8).reshape(shape) == FLOOR
    return scanned | {"cells": np.where(free, FLOOR, IN_THE_WAY).astype(np.uint8).tobytes()}


def write_closed_map(map_file: Path, model_file: Path | None = None) -> tuple[Path, Path, dict]:
    """Write '<stem>.closed.yaml' + '.png' and '<stem>.guessed.png' beside the scanned map.

    `model_file`: the clean model's JSON; by default '<stem>.model.json' if it is there. With none, nothing is guessed:
    every cell not seen is wall. Returns the closed map's YAML, the guessed cells' PNG, and square metres of each kind.
    """

    m = load_map(map_file)
    h, w, res = m["height"], m["width"], float(m["resolution"])
    origin = (float(m["origin"][0]), float(m["origin"][1]))
    cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(h, w)
    model_file = model_file or map_file.with_name(map_file.stem + ".model.json")
    model = json.loads(model_file.read_text(encoding="utf-8")) if model_file.exists() else None
    floor = _floor_from_model(cells, model, res, origin)
    guessed = floor & (cells == NOT_SEEN)

    base = map_file.stem
    png, yaml_file, guessed_file = (map_file.with_name(f"{base}{tail}") for tail in (".closed.png", ".closed.yaml", ".guessed.png"))
    png.write_bytes(_png(np.where(floor, GREY_FREE, GREY_OCCUPIED)))
    guessed_file.write_bytes(_png(np.where(guessed, 255, 0)))
    yaml_file.write_text(
        f"# The closed map of {map_file.name} (issue #32, medbot.space): the true world for simulations.\n"
        f"# Floor seen, or not seen inside the clean model's floor ({guessed_file.name} says which); the rest is wall.\n"
        f"image: {png.name}\nresolution: {res!r}\norigin: [{origin[0]!r}, {origin[1]!r}, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n",
        encoding="utf-8",
    )
    load_map(yaml_file)  # what was written reads back
    cell = res * res
    stats = {"seen_floor_m2": float((floor & (cells == FLOOR)).sum() * cell), "guessed_floor_m2": float(guessed.sum() * cell), "model": model_file.exists()}
    return yaml_file, guessed_file, stats


def write_space(
    map_file: Path,
    *,
    name: str,
    start: tuple[float, float, float],
    access_point: tuple[float, float] | None,
    people: list[tuple[float, float]],
    made_from: dict,
    closed_map: Path | None = None,
    guessed_map: Path | None = None,
) -> Path:
    """Write '<map stem>.space.json' beside the scanned map. `start` is x, y and the yaw in degrees."""
    path = space_file(map_file)
    data = {
        "schema": SPACE_SCHEMA,
        "name": name,
        "scanned_map": map_file.name,
        "closed_map": None if closed_map is None else closed_map.name,
        "guessed_map": None if guessed_map is None else guessed_map.name,
        "start": {"x": round(start[0], 3), "y": round(start[1], 3), "yaw_deg": round(start[2], 1)},
        "access_point": None if access_point is None else {"x": round(access_point[0], 3), "y": round(access_point[1], 3)},
        "people": [{"x": round(x, 3), "y": round(y, 3), "name": f"person {i + 1}"} for i, (x, y) in enumerate(people)],
        "made_from": made_from,
        "checked_against_building": False,
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _read(path)  # what was written reads back
    return path


# --- where the test people stand ---------------------------------------------------------


def grow(mask: np.ndarray, cells: int) -> np.ndarray:
    """The cells within `cells` steps (up, down, left, right) of a True cell."""
    out = mask.copy()
    for _ in range(max(0, cells)):
        nxt = out.copy()
        nxt[1:] |= out[:-1]
        nxt[:-1] |= out[1:]
        nxt[:, 1:] |= out[:, :-1]
        nxt[:, :-1] |= out[:, 1:]
        out = nxt
    return out


def spread_people(twin: Twin, n: int, avoid: np.ndarray | None = None) -> list[tuple[float, float]]:
    """n places for test people, on cells the twin can walk to from its start: the first as far from the start as
    can be, each next as far from the start and the ones before as can be (straight-line distance). `avoid`: cells of
    the map (row 0 the top) to keep them off, as the scan's ragged edges; when it leaves no place, it is not used.
    Always the same places for the same map, start and `avoid`."""
    if n <= 0 or twin.grid is None or twin.mask is None or not twin.area:
        return []
    ok = twin.mask.area[1:-1, 1:-1] == twin.area
    if avoid is not None and (ok & ~avoid).any():
        ok &= ~avoid
    rows, cols = np.nonzero(ok)
    xs = twin.grid.origin_x + (cols + 0.5) * twin.grid.res
    ys = twin.grid.origin_y + (twin.grid.height - rows - 0.5) * twin.grid.res
    far = np.hypot(xs - twin.pose.x, ys - twin.pose.y)
    people: list[tuple[float, float]] = []
    for _ in range(min(n, len(xs))):
        i = int(far.argmax())
        people.append((float(xs[i]), float(ys[i])))
        far = np.minimum(far, np.hypot(xs - xs[i], ys - ys[i]))
    return people
