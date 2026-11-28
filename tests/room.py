"""A generated room as a point cloud, to test scripts/scan-to-map.py with no scan.

The room, in metres, z up, seen from above (x to the right, y up the page):

    y=4 +--------+---------------------------+
        |cabinet |                           |
        | 0.6 x  |               +-table-+   |
        | 1.2    |               | on 4  |   |
    2.8 +--------+               | legs  |   |
        |                        +-------+   |
        |                                    |
        |      [low box]                     |
    y=0 +------------------------+  door  +--+
        x=0                     3.4      4.3 x=5

It is not symmetric: a mirrored or turned map puts the door, the cabinet
and the table in the wrong places. Only surfaces a scanner sees are in it:
no floor under the cabinet or the low box, no points inside things.
Each surface has one colour of its own (COLOURS), so a test can tell from a
point's colour which surface it came from.

    uv run python tests/room.py scans/room.ply     # the room as an iPhone would give it
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np

SIZE = (5.0, 4.0, 2.6)  # x, y, and the ceiling's height
DOOR = (3.4, 4.3, 2.0)  # along the y=0 wall: from x, to x, height
CABINET = (0.0, 0.6, 2.8, 4.0, 1.8)  # x0, x1, y0, y1, height
TABLE = (3.4, 4.6, 2.6, 3.4, 0.75)  # the top: x0, x1, y0, y1, height
LEG = 0.05
LOW_BOX = (1.0, 1.4, 0.5, 0.9, 0.15)  # lower than the robot's cut
COLOURS = {  # red, green, blue
    "floor": (150, 120, 90), "ceiling": (240, 240, 235), "wall": (205, 200, 185),
    "cabinet": (60, 90, 160), "table": (170, 60, 50), "low box": (40, 140, 70),
}  # fmt: skip


def _rect(rng, n_per_m2, origin, e1, e2) -> np.ndarray:
    """Points spread evenly over the rectangle origin + s*e1 + t*e2, s and t in 0..1."""
    origin, e1, e2 = (np.asarray(v, dtype=float) for v in (origin, e1, e2))
    n = max(1, int(n_per_m2 * np.linalg.norm(e1) * np.linalg.norm(e2)))
    return origin + rng.random((n, 1)) * e1 + rng.random((n, 1)) * e2


def _box_sides(rng, d, x0, x1, y0, y1, z0, z1) -> list[np.ndarray]:
    up = [0, 0, z1 - z0]
    return [
        _rect(rng, d, [x0, y0, z0], [x1 - x0, 0, 0], up), _rect(rng, d, [x0, y1, z0], [x1 - x0, 0, 0], up),
        _rect(rng, d, [x0, y0, z0], [0, y1 - y0, 0], up), _rect(rng, d, [x1, y0, z0], [0, y1 - y0, 0], up),
    ]  # fmt: skip


def make_room(seed: int = 1, density: float = 4000.0, noise: float = 0.004) -> np.ndarray:
    """The room's points, (N, 3), metres, z up, the floor at z = 0."""
    return make_coloured_room(seed, density, noise)[0]


def make_coloured_room(seed: int = 1, density: float = 4000.0, noise: float = 0.004) -> tuple[np.ndarray, np.ndarray]:
    """The room's points as make_room gives them, and their colours, (N, 3) uint8."""
    rng = np.random.default_rng(seed)
    X, Y, H = SIZE
    d = density
    parts = []
    shades = []

    def paint(name):  # the parts added since the last call are this surface
        shades.extend(np.tile(np.array(COLOURS[name], dtype=np.uint8), (len(part), 1)) for part in parts[len(shades) :])

    floor = _rect(rng, d, [0, 0, 0], [X, 0, 0], [0, Y, 0])
    for x0, x1, y0, y1, _ in (CABINET, LOW_BOX):  # the scanner does not see the floor under these
        floor = floor[~((floor[:, 0] > x0) & (floor[:, 0] < x1) & (floor[:, 1] > y0) & (floor[:, 1] < y1))]
    parts += [floor, _rect(rng, d, [DOOR[0], -0.6, 0], [DOOR[1] - DOOR[0], 0, 0], [0, 0.6, 0])]  # and a little floor past the door
    paint("floor")
    parts.append(_rect(rng, d, [0, 0, H], [X, 0, 0], [0, Y, 0]))  # ceiling
    paint("ceiling")

    parts += [_rect(rng, d, [0, 0, 0], [0, Y, 0], [0, 0, H]), _rect(rng, d, [X, 0, 0], [0, Y, 0], [0, 0, H]), _rect(rng, d, [0, Y, 0], [X, 0, 0], [0, 0, H])]
    front = _rect(rng, d, [0, 0, 0], [X, 0, 0], [0, 0, H])
    parts.append(front[~((front[:, 0] > DOOR[0]) & (front[:, 0] < DOOR[1]) & (front[:, 2] < DOOR[2]))])
    paint("wall")

    x0, x1, y0, y1, h = CABINET
    parts += [_rect(rng, d, [x1, y0, 0], [0, y1 - y0, 0], [0, 0, h]), _rect(rng, d, [x0, y0, 0], [x1 - x0, 0, 0], [0, 0, h]), _rect(rng, d, [x0, y0, h], [x1 - x0, 0, 0], [0, y1 - y0, 0])]
    paint("cabinet")

    x0, x1, y0, y1, h = TABLE
    parts.append(_rect(rng, d, [x0, y0, h], [x1 - x0, 0, 0], [0, y1 - y0, 0]))
    for lx in (x0, x1 - LEG):
        for ly in (y0, y1 - LEG):
            parts += _box_sides(rng, d, lx, lx + LEG, ly, ly + LEG, 0, h)
    paint("table")

    x0, x1, y0, y1, h = LOW_BOX
    parts += _box_sides(rng, d, x0, x1, y0, y1, 0, h)
    parts.append(_rect(rng, d, [x0, y0, h], [x1 - x0, 0, 0], [0, y1 - y0, 0]))
    paint("low box")

    pts = np.concatenate(parts)
    return pts + rng.normal(0, noise, pts.shape), np.concatenate(shades)


def as_phone_scan(room: np.ndarray, yaw_deg: float = 20.0, shift=(1.7, -0.9), eye: float = 1.3) -> np.ndarray:
    """The room as ARKit gives it: y up, the floor 'eye' metres under the origin, turned and moved on the floor."""
    t = np.radians(yaw_deg)
    x = np.cos(t) * room[:, 0] - np.sin(t) * room[:, 1] + shift[0]
    y = np.sin(t) * room[:, 0] + np.cos(t) * room[:, 1] + shift[1]
    return np.stack([x, room[:, 2] - eye, -y], axis=1)


def write_ply(path: Path, points: np.ndarray, *, fmt: str = "binary_little_endian", colours: np.ndarray | None = None) -> None:
    """A PLY file as a scanning app writes it: float x y z and a colour for each point (grey with no colours)."""
    if colours is None:
        colours = np.full((len(points), 3), 128, dtype=np.uint8)
    header = f"ply\nformat {fmt} 1.0\ncomment a generated room\nelement vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
    with open(path, "wb") as f:
        f.write(header.encode("ascii"))
        if fmt == "ascii":
            for (x, y, z), (r, g, b) in zip(points, colours):
                f.write(f"{x:.5f} {y:.5f} {z:.5f} {r} {g} {b}\n".encode("ascii"))
        else:
            order = "<" if fmt == "binary_little_endian" else ">"
            data = np.empty(len(points), dtype=[("x", order + "f4"), ("y", order + "f4"), ("z", order + "f4"), ("c", "u1", 3)])
            data["x"], data["y"], data["z"], data["c"] = points[:, 0], points[:, 1], points[:, 2], colours
            data.tofile(f)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "scans/room.ply")
    out.parent.mkdir(parents=True, exist_ok=True)
    room, colours = make_coloured_room()
    write_ply(out, as_phone_scan(room), colours=colours)
    print(f"wrote {out}")
