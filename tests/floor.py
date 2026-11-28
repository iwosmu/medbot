"""A generated whole floor as a point cloud: five rooms, a corridor, doors, glass, furniture, and two edges where the scan just ends.

To test scripts/scan-to-map.py and scripts/scan-to-model.py on more than one
room, with no scan. Metres, z up, the floor at z = 0, seen from above:

    y=12 +-------------------+--------------------+ . . . .
         |        D          |         E          |  not
         |   [table]  [box]  |  [desk]            :  scanned
    7.06 +----+ +------------+----+ +---[glass]---+ . . . .
  . . .                corridor K                          |
  . . .  (the scan ends here: no wall at the west end)     |
    4.94 +--+ +-----+------+ +--------+ +|leaf ------------+
         |cab        door  |  [shelf] |    C                |
         |   A    [desk]   B          |   [counter]         |
     y=0 +-----------------+----------+---------------------+
         x=0              5.94/6.06  11.94/12.06          x=20

Walls are 0.12 m thick, doors 0.9 m wide and 2.05 m high. Each space is
seen from inside only: its floor (not under furniture), its ceiling, and
the faces of its walls. The glass between E and the corridor gives points
only under 0.6 m (its frame) and over 2.3 m (the wall above it). Room E's
east two metres were not scanned: its floor ends ragged, and its east wall
was never seen. The corridor runs on 1.5 m past the building's west wall
and the scan ends there, also ragged. An open door leaf stands in room C.

TRUTH says what the model must show; tests/test_floor_model.py checks it.

    uv run python tests/floor.py scans/floor.ply                 # the floor as the phone app exports it
    uv run python tests/floor.py scans/floor.ply --density 9000  # more points: a bigger file
    uv run python tests/floor.py scans/floor.ply --low 1.4       # seen to 1.4 m only: a phone held low
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

H = 2.8  # the ceiling
T = 0.12  # the walls' thickness
DOOR_H = 2.05
GLASS = (0.6, 2.3)  # the glass gives no points between these heights
# The spaces' insides: x0, x1, y0, y1.
SPACES = {
    "A": (0.0, 5.94, 0.0, 4.94),
    "B": (6.06, 11.94, 0.0, 4.94),
    "C": (12.06, 20.0, 0.0, 4.94),
    "K": (-1.5, 20.0, 5.06, 6.94),
    "D": (0.0, 9.94, 7.06, 12.0),
    "E": (10.06, 20.0, 7.06, 12.0),
}
SCANNED_TO = {"E": 18.0, "K": None}  # E's floor and walls end ragged at x = 18; the corridor's west end is ragged (below)
# Doors: on which wall line, along which axis, from, to. "y" walls run along x at that y; "x" walls along y.
DOORS = [("y", 5.0, 2.0, 2.9), ("y", 5.0, 8.0, 8.9), ("y", 5.0, 15.0, 15.9), ("y", 7.0, 4.0, 4.9), ("y", 7.0, 12.0, 12.9), ("x", 6.0, 1.0, 1.9)]
GLASS_AT = ("y", 7.0, 15.0, 17.6)  # E's wall to the corridor, inside E's scanned part
LEAF = (15.9, 15.94, 4.04, 4.94, 2.0)  # the open door leaf in room C: x0, x1, y0, y1, height
# Furniture: x0, x1, y0, y1, height; "legs" only shows its top and four legs (a table: the map has only its legs).
BOXES = {
    "cabinet A": (0.0, 0.5, 3.4, 4.4, 1.8),
    "sofa B": (7.0, 9.0, 0.0, 0.9, 0.85),
    "shelf B": (11.59, 11.94, 2.0, 3.6, 2.0),
    "counter C": (13.0, 16.0, 0.0, 0.6, 0.9),
    "box D": (7.0, 7.6, 9.0, 9.6, 1.2),
}
TABLES = {"desk A": (2.0, 3.4, 1.5, 2.2, 0.75), "table D": (1.5, 3.9, 9.0, 10.0, 0.75), "desk E": (11.0, 12.6, 10.6, 11.4, 0.75)}
LEG = 0.05
TRUTH = {
    # Wall faces the model must have a wall at: (x0, y0), (x1, y1), each a stretch of a room's inside face, doors cut out.
    "walls": [
        ((0.0, 0.0), (20.0, 0.0)), ((0.0, 0.0), (0.0, 3.3)), ((20.0, 0.0), (20.0, 4.94)),  # the south side; A's west wall beside its cabinet
        ((5.94, 2.0), (5.94, 4.94)), ((11.94, 0.0), (11.94, 1.9)),  # A to B (beside its door), B to C (beside the shelf)
        ((0.0, 4.94), (2.0, 4.94)), ((2.9, 4.94), (8.0, 4.94)), ((8.9, 4.94), (15.0, 4.94)), ((16.0, 4.94), (20.0, 4.94)),  # the rooms to the corridor
        ((0.0, 7.06), (4.0, 7.06)), ((4.9, 7.06), (12.0, 7.06)), ((12.9, 7.06), (15.0, 7.06)),  # D and E to the corridor, up to the glass
        ((0.0, 7.06), (0.0, 12.0)), ((0.0, 12.0), (17.8, 12.0)), ((9.94, 7.06), (9.94, 12.0)),  # D's west, the north side, D to E
    ],
    "doors": [(2.45, 5.0), (8.45, 5.0), (15.45, 5.0), (4.45, 7.0), (12.45, 7.0), (6.0, 1.45)],
    "glass": (16.3, 7.0),  # the middle of the glass
    "open": [(-1.0, 6.0), (-0.3, 6.0), (18.8, 9.5), (19.5, 10.0)],  # where the scan just ends: no wall across
    "things": {"cabinet A": (0.25, 3.9), "sofa B": (8.0, 0.45), "counter C": (14.5, 0.3), "box D": (7.3, 9.3)},
    "free": [(4.5, 3.5), (9.5, 3.0), (17.5, 2.5), (6.0, 6.0), (5.0, 10.5), (14.0, 9.5)],  # open floor: no wall, no thing
}


def _rect(rng, density, origin, e1, e2) -> np.ndarray:
    """Points spread evenly over origin + s * e1 + t * e2, s and t in 0..1."""
    origin, e1, e2 = (np.asarray(v, float) for v in (origin, e1, e2))
    n = max(1, int(density * np.linalg.norm(e1) * np.linalg.norm(e2)))
    return origin + rng.random((n, 1)) * e1 + rng.random((n, 1)) * e2


def _openings(axis: str, at: float, lo: float, hi: float) -> list[tuple[float, float, float, float]]:
    """The holes in a wall face on the line axis = at, between lo and hi along it: (from, to, bottom, top) each."""
    holes = []
    for a, line, s0, s1 in DOORS:
        if a == axis and abs(line - at) < 0.1 and s1 > lo and s0 < hi:
            holes.append((s0, s1, 0.0, DOOR_H))
    a, line, s0, s1 = GLASS_AT
    if a == axis and abs(line - at) < 0.1:
        holes.append((s0, s1, GLASS[0], GLASS[1]))
    return holes


def _face(rng, density, axis, at, lo, hi) -> np.ndarray:
    """A wall face from floor to ceiling on the line axis = at, from lo to hi along it, with its doors and glass cut out."""
    if hi <= lo:
        return np.empty((0, 3))
    if axis == "y":
        pts = _rect(rng, density, [lo, at, 0], [hi - lo, 0, 0], [0, 0, H])
        s = pts[:, 0]
    else:
        pts = _rect(rng, density, [at, lo, 0], [0, hi - lo, 0], [0, 0, H])
        s = pts[:, 1]
    keep = np.ones(len(pts), bool)
    for s0, s1, z0, z1 in _openings(axis, at, lo, hi):
        keep &= ~((s > s0) & (s < s1) & (pts[:, 2] > z0) & (pts[:, 2] < z1))
    return pts[keep]


def _ragged(rng, pts: np.ndarray, axis: int, start: float, end: float) -> np.ndarray:
    """Thin points out from start to end along an axis, all gone past end: where a scan just ends."""
    v = pts[:, axis]
    k = np.clip((v - start) / (end - start), 0, 1)
    return pts[rng.random(len(pts)) > k ** 0.7]


def make_floor(seed: int = 2, density: float = 2500.0, noise: float = 0.004, low: float | None = None) -> np.ndarray:
    """The floor's points, (N, 3) float32, metres, z up. low: only what lies under that height, and no ceiling (a phone held low)."""
    rng = np.random.default_rng(seed)
    d = density
    parts = []
    under = [b for b in BOXES.values()]
    for name, (x0, x1, y0, y1) in SPACES.items():
        flat = [_rect(rng, d, [x0, y0, 0], [x1 - x0, 0, 0], [0, y1 - y0, 0])]
        if low is None:
            flat.append(_rect(rng, d, [x0, y0, H], [x1 - x0, 0, 0], [0, y1 - y0, 0]))
        floor = flat[0]
        for bx0, bx1, by0, by1, _ in under:  # no floor under a box
            floor = floor[~((floor[:, 0] > bx0) & (floor[:, 0] < bx1) & (floor[:, 1] > by0) & (floor[:, 1] < by1))]
        flat[0] = floor
        faces = [_face(rng, d, "y", y0, x0, x1), _face(rng, d, "y", y1, x0, x1)]
        if name != "K":  # the corridor's west end was never reached; its east end is C's and E's corner
            faces += [_face(rng, d, "x", x0, y0, y1)]
        faces += [_face(rng, d, "x", x1, y0, y1)] if name not in ("E",) else []
        space = np.concatenate(flat + faces)
        if name == "E":
            space = _ragged(rng, space, 0, SCANNED_TO["E"] - 0.6, SCANNED_TO["E"] + 0.2)
        if name == "K":
            space = space[~((space[:, 0] < 0.0) & (np.abs(space[:, 1] - 6.0) > 0.94) & (space[:, 2] > 0.0) & (space[:, 2] < H))]  # no wall faces past the building
            space = _ragged(rng, space, 0, -0.5, -1.5)  # thinner towards the west
            space = space[(space[:, 0] > -1.5)]
        parts.append(space)
    # The floor in the doorways, between the two faces of the wall: the scanner sees it through the door.
    for axis, at, s0, s1 in DOORS:
        if axis == "y":
            parts.append(_rect(rng, d, [s0, at - T / 2, 0], [s1 - s0, 0, 0], [0, T, 0]))
        else:
            parts.append(_rect(rng, d, [at - T / 2, s0, 0], [T, 0, 0], [0, s1 - s0, 0]))
    # The headers' undersides and the jambs are small: left out.
    for x0, x1, y0, y1, h in BOXES.values():  # the sides that face a room, and the top
        sides = [_rect(rng, d, [x0, y0, 0], [x1 - x0, 0, 0], [0, 0, h]), _rect(rng, d, [x0, y1, 0], [x1 - x0, 0, 0], [0, 0, h]),
                 _rect(rng, d, [x0, y0, 0], [0, y1 - y0, 0], [0, 0, h]), _rect(rng, d, [x1, y0, 0], [0, y1 - y0, 0], [0, 0, h]),
                 _rect(rng, d, [x0, y0, h], [x1 - x0, 0, 0], [0, y1 - y0, 0])]  # fmt: skip
        parts += sides
    for x0, x1, y0, y1, h in TABLES.values():
        parts.append(_rect(rng, d, [x0, y0, h], [x1 - x0, 0, 0], [0, y1 - y0, 0]))
        for lx in (x0, x1 - LEG):
            for ly in (y0, y1 - LEG):
                for e1, e2 in (([LEG, 0, 0], [0, 0, h]), ([0, LEG, 0], [0, 0, h])):
                    parts.append(_rect(rng, d, [lx, ly, 0], e1, e2))
    x0, x1, y0, y1, h = LEAF
    parts += [_rect(rng, d, [x0, y0, 0], [0, y1 - y0, 0], [0, 0, h]), _rect(rng, d, [x1, y0, 0], [0, y1 - y0, 0], [0, 0, h])]
    pts = np.concatenate(parts)
    pts = pts + rng.normal(0, noise, pts.shape)
    if low is not None:
        pts = pts[pts[:, 2] < low]
    return pts.astype(np.float32)


def as_phone_scan(floor: np.ndarray, yaw_deg: float = 12.0, shift=(2.5, -6.0), eye: float = 1.3) -> np.ndarray:
    """The floor as ARKit gives it: y up, the floor 'eye' metres under the origin, turned and moved on the floor."""
    t = np.radians(yaw_deg)
    x = np.cos(t) * floor[:, 0] - np.sin(t) * floor[:, 1] + shift[0]
    y = np.sin(t) * floor[:, 0] + np.cos(t) * floor[:, 1] + shift[1]
    return np.stack([x, floor[:, 2] - eye, -y], axis=1).astype(np.float32)


def write_app_ply(path: Path, points: np.ndarray, session: str = "3f2504e0-4f89-41d3-9a0c-0305e82c3301") -> int:
    """The scan as the phone app's Export writes it: its comments, then float x y z, little-endian. Returns the bytes written."""
    comments = [
        "medbot phone scan, app 0.1.0, generated floor (tests/floor.py)",
        "frame: ARKit world, right-handed, y up along gravity, metres",
        f"session {session}",
        "saved_place no: the frame of this session only",
        "points: LiDAR depth, high confidence, at most one in each 0.02 m cube",
    ]
    header = "ply\nformat binary_little_endian 1.0\n" + "".join(f"comment {c}\n" for c in comments)
    header += f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    with open(path, "wb") as f:
        f.write(header.encode("ascii"))
        np.ascontiguousarray(points, dtype="<f4").tofile(f)
    return path.stat().st_size


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Write the generated floor as the phone app exports a scan.")
    p.add_argument("out", type=Path)
    p.add_argument("--density", type=float, default=2500.0, help="points for each square metre of surface (default 2500: about the app's)")
    p.add_argument("--low", type=float, help="keep only what lies under this height, and no ceiling: a phone held low")
    p.add_argument("--seed", type=int, default=2)
    a = p.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    pts = make_floor(a.seed, a.density, low=a.low)
    size = write_app_ply(a.out, as_phone_scan(pts))
    print(f"wrote {a.out}: {len(pts):,} points, {size / 1e6:.1f} MB")
    sys.exit(0)
