"""The ways out of the map: the exits and entries of the places file beside it.

The file is <map stem>.places.json, made by the map's places (branch feat/map-places, medbot.places):

    {"schema": "medbot.places/1",
     "places": [{"id": "p1", "kind": "exit", "name": "Front door", "x": 3.2, "y": -0.4, "note": "", "source": "operator"}, ...]}

x and y are map metres. Kinds "exit" and "entry" are ways out; nothing else is (an elevator never is: in a fire
it is not a way out).

This is a small reader of that same file, behind one function (ways_out). When medbot.places is on main it
replaces this module: Places.load(map_yaml).of_kind("exit", "entry") gives the same list.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "medbot.places/1"
WAYS_OUT = ("exit", "entry")
MAX_ABS = 1_000_000.0
MAX_BYTES = 1_000_000

_cache: dict[Path, tuple[float, int, tuple]] = {}  # file -> (mtime, size, what ways_out said)


@dataclass(frozen=True)
class Exit:
    id: str
    kind: str  # "exit" | "entry"
    name: str
    x: float
    y: float
    source: str = ""  # who placed it: "operator", "plan" (the building plan, not checked on the floor), ...

    @property
    def unchecked(self) -> bool:
        """From the building plan: nobody checked it on the floor."""
        return self.source == "plan"

    def as_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "name": self.name, "x": round(self.x, 3), "y": round(self.y, 3), "source": self.source}


def places_file(map_file: Path | str) -> Path:
    p = Path(map_file)
    return p.with_name(p.stem + ".places.json")


def _number(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) and abs(v) < MAX_ABS else None


def ways_out(map_file: Path | str | None) -> tuple[list[Exit], str | None]:
    """The exits and entries beside the map, and why there are none (None when there are some).

    A place that is not whole (no name, no numbers) is left out. A file that cannot be read gives no exits
    and says why. Read again only when the file changes: the panel asks ten times a second.
    """
    if map_file is None:
        return [], "no map: start medbot with --map"
    path = places_file(map_file)
    try:
        st = path.stat()
    except OSError:
        return [], "no exit on the map: add an exit on the map first"
    key = (st.st_mtime, st.st_size)
    hit = _cache.get(path)
    if hit is not None and hit[:2] == key:
        return list(hit[2][0]), hit[2][1]
    out = _read(path, st.st_size)
    _cache[path] = (*key, (tuple(out[0]), out[1]))
    return out


def _read(path: Path, size: int) -> tuple[list[Exit], str | None]:
    if size > MAX_BYTES:
        return [], f"{path.name} is larger than {MAX_BYTES // 1000} kB"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return [], f"{path.name} cannot be read: {e}"
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("places"), list):
        return [], f"{path.name} is not a {SCHEMA} file"
    exits = []
    for i, p in enumerate(data["places"]):
        if not isinstance(p, dict) or p.get("kind") not in WAYS_OUT:
            continue
        x, y = _number(p.get("x")), _number(p.get("y"))
        if x is None or y is None:
            continue
        name = p.get("name") if isinstance(p.get("name"), str) and p.get("name").strip() else p["kind"].capitalize()
        pid = p.get("id") if isinstance(p.get("id"), str) and p.get("id") else f"place-{i}"
        source = p.get("source") if isinstance(p.get("source"), str) else ""
        exits.append(Exit(pid[:64], p["kind"], name.strip()[:80], x, y, source[:32]))
    return exits, None if exits else "no exit on the map: add an exit on the map first"
