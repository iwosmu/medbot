"""The ways out of the map: the exits and entries of the places beside it (medbot.places, docs/places.md).

The file is <map stem>.places.json; medbot.places reads it and checks every field. Kinds "exit" and "entry"
are ways out; nothing else is (an elevator never is: in a fire it is not a way out).

The lead reads them through one function, ways_out, which keeps the answer until the file changes: the panel
asks ten times a second.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..places import Places, places_file

WAYS_OUT = ("exit", "entry")

_cache: dict[Path, tuple[float, int, tuple]] = {}  # file -> (mtime, size, what ways_out said)


@dataclass(frozen=True)
class Exit:
    id: str
    kind: str  # "exit" | "entry"
    name: str
    x: float
    y: float
    source: str = ""  # who placed it: "operator", "scan", "plan" (the building plan, not checked on the floor)

    @property
    def unchecked(self) -> bool:
        """From the building plan: nobody checked it on the floor."""
        return self.source == "plan"

    def as_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "name": self.name, "x": round(self.x, 3), "y": round(self.y, 3), "source": self.source}


def ways_out(map_file: Path | str | None) -> tuple[list[Exit], str | None]:
    """The exits and entries beside the map, and why there are none (None when there are some).

    A file medbot.places cannot read gives no exits and says why.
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
    try:
        places = Places.load(map_file).of_kind(*WAYS_OUT)
        out = [Exit(p.id, p.kind, p.name, p.x, p.y, p.source) for p in places], None
    except ValueError as e:
        out = [], str(e)
    if not out[0] and out[1] is None:
        out = [], "no exit on the map: add an exit on the map first"
    _cache[path] = (*key, (tuple(out[0]), out[1]))
    return out
