"""The tag map: which tag hangs where on the floor map."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .frames import T_map_tag

FAMILIES = ("tag36h11", "tag25h9", "tag16h5", "aruco4x4", "aruco5x5")


@dataclass(frozen=True)
class Tag:
    id: int
    size: float      # one side of the black square, metres
    x: float         # centre on the floor map, metres
    y: float
    z: float         # centre above the floor, metres
    facing: float    # degrees on the map: the way the printed side looks, away from the wall
    note: str = ""

    @property
    def T_map_tag(self) -> np.ndarray:
        return T_map_tag(self.x, self.y, self.z, math.radians(self.facing))


@dataclass(frozen=True)
class TagMap:
    tags: dict[int, Tag]
    family: str = "tag36h11"
    map: str = ""  # the floor map these positions are on (its YAML), for people

    def __post_init__(self):
        if self.family not in FAMILIES:
            raise ValueError(f"tag family {self.family!r}: use one of {', '.join(FAMILIES)}")

    @classmethod
    def load(cls, path: str | Path) -> "TagMap":
        import yaml

        from ..files import MB, read_text

        d = yaml.safe_load(read_text(path, (".yaml", ".yml"), MB))
        size, z = d.get("size"), d.get("height")
        tags = {}
        for t in d.get("tags", []):
            tid = int(t["id"])
            if tid in tags:
                raise ValueError(f"{path}: tag {tid} is listed twice")
            s, h = t.get("size", size), t.get("height", z)
            if s is None or h is None:
                raise ValueError(f"{path}: tag {tid} has no size or no height, and the file sets no default")
            tags[tid] = Tag(tid, float(s), float(t["x"]), float(t["y"]), float(h), float(t["facing"]), str(t.get("note", "")))
        return cls(tags, d.get("family", "tag36h11"), d.get("map", ""))

    def save(self, path: str | Path, head: str = "") -> None:
        import yaml

        d = {"family": self.family, "map": self.map, "tags": [
            {"id": t.id, "size": t.size, "x": round(t.x, 3), "y": round(t.y, 3), "height": round(t.z, 3), "facing": round(t.facing, 1), **({"note": t.note} if t.note else {})}
            for t in self.tags.values()]}
        from ..files import out_path

        out_path(path, (".yaml", ".yml")).write_text(head + yaml.safe_dump(d, sort_keys=False))
