"""One space for every simulation (issue #32): '<map yaml stem>.space.json' beside the map.

scripts/make-space.py makes a space from one LiDAR scan: the map, its cloud
and its models (docs/mapping.md), all in the map's frame, and this file with
what the map does not hold:

    {
      "schema": "medbot.space/1",
      "name": "space-v1",
      "start": {"x": 0.03, "y": 0.03, "yaw_deg": 90.0},   # where Cerber stands at the start
      "access_point": {"x": 0.03, "y": 0.03} | null,      # where the wifi is
      "people": [{"x": 7.1, "y": -3.2, "name": "person 1"}, ...],   # test people, for the explore simulation (#30)
      "made_from": {"scan": "...", "scan_sha256": "...", "made": "...", "commit": "..."},
      "checked_against_building": false                   # a person sets it, after one door and one corner were compared
    }

The twin starts at "start" and takes "access_point" for its signal model
until an Access point tag on the panel says another place. The file is
optional: a map with no such file works as before.

    GET /api/map/space   {"space": <the JSON>} or {"space": null}
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .twin.sim import Twin

SPACE_SCHEMA = "medbot.space/1"
MAX_BYTES = 256 * 1024
MAX_PEOPLE = 100
LIMIT_M = 10_000.0  # a place further than this from the map's origin is a mistake, not a building


def space_file(map_file: Path) -> Path:
    return map_file.with_name(map_file.stem + ".space.json")


def _metres(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= LIMIT_M


def _place(path: Path, key: str, v, keys: tuple[str, ...]) -> dict:
    if not isinstance(v, dict) or not all(_metres(v.get(k)) for k in keys):
        raise ValueError(f"{path}: '{key}' must be {{{', '.join(repr(k) for k in keys)}}}, numbers within {LIMIT_M:,.0f} m")
    return {k: float(v[k]) for k in keys}


def load_space(map_file: Path) -> dict | None:
    """Read '<map stem>.space.json' beside the map. None when it is not there. Raises ValueError that says what is wrong."""
    path = space_file(map_file)
    if not path.exists():
        return None
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError(f"more than {MAX_BYTES:,} bytes")
        data = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"{path}: cannot read the space file: {' '.join(str(e).split())}") from None
    if not isinstance(data, dict) or data.get("schema") != SPACE_SCHEMA:
        raise ValueError(f"{path}: 'schema' must be \"{SPACE_SCHEMA}\"")
    if not isinstance(data.get("name"), str):
        raise ValueError(f"{path}: 'name' must be text")
    start = _place(path, "start", data.get("start"), ("x", "y", "yaw_deg"))
    ap = data.get("access_point")
    ap = None if ap is None else _place(path, "access_point", ap, ("x", "y"))
    people = data.get("people", [])
    if not isinstance(people, list) or len(people) > MAX_PEOPLE:
        raise ValueError(f"{path}: 'people' must be a list of {MAX_PEOPLE} at most")
    placed = []
    for i, p in enumerate(people):
        one = _place(path, "people", p, ("x", "y"))
        name = p.get("name", f"person {i + 1}")
        placed.append(one | {"name": name if isinstance(name, str) else f"person {i + 1}"})
    checked = data.get("checked_against_building", False)
    if not isinstance(checked, bool):
        raise ValueError(f"{path}: 'checked_against_building' must be true or false")
    made_from = data.get("made_from", {})
    return {
        "schema": SPACE_SCHEMA,
        "name": data["name"],
        "start": start,
        "access_point": ap,
        "people": placed,
        "made_from": made_from if isinstance(made_from, dict) else {},
        "checked_against_building": checked,
    }


def write_space(
    map_file: Path,
    *,
    name: str,
    start: tuple[float, float, float],
    access_point: tuple[float, float] | None,
    people: list[tuple[float, float]],
    made_from: dict,
) -> Path:
    """Write '<map stem>.space.json' beside the map. `start` is x, y and the yaw in degrees."""
    path = space_file(map_file)
    data = {
        "schema": SPACE_SCHEMA,
        "name": name,
        "start": {"x": round(start[0], 3), "y": round(start[1], 3), "yaw_deg": round(start[2], 1)},
        "access_point": None if access_point is None else {"x": round(access_point[0], 3), "y": round(access_point[1], 3)},
        "people": [{"x": round(x, 3), "y": round(y, 3), "name": f"person {i + 1}"} for i, (x, y) in enumerate(people)],
        "made_from": made_from,
        "checked_against_building": False,
    }
    path.write_text(json.dumps(data, indent=2) + "\n")
    load_space(map_file)  # what was written reads back
    return path


def spread_people(twin: Twin, n: int) -> list[tuple[float, float]]:
    """n places for test people, on cells the twin can walk to from its start: the first as far from the start as
    can be, each next as far from the start and the ones before as can be (straight-line distance). Always the same
    places for the same map and start."""
    if n <= 0 or twin.grid is None or twin.mask is None or not twin.area:
        return []
    rows, cols = np.nonzero(twin.mask.area[1:-1, 1:-1] == twin.area)
    xs = twin.grid.origin_x + (cols + 0.5) * twin.grid.res
    ys = twin.grid.origin_y + (twin.grid.height - rows - 0.5) * twin.grid.res
    far = np.hypot(xs - twin.pose.x, ys - twin.pose.y)
    people: list[tuple[float, float]] = []
    for _ in range(min(n, len(xs))):
        i = int(far.argmax())
        people.append((float(xs[i]), float(ys[i])))
        far = np.minimum(far, np.hypot(xs - xs[i], ys - ys[i]))
    return people
