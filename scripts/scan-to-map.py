#!/usr/bin/env python3
"""Turn a LiDAR point cloud (PLY from an iPhone scan) into a 2D floor map.

    uv run scripts/scan-to-map.py scans/room.ply            # writes maps/room.png + maps/room.yaml
    uv run medbot --map maps/room.yaml                      # the map on the page

It finds which axis is up, the units and the floor from the points, cuts
the cloud at the robot's height above the floor, and looks at it from above.
The output is a grey PNG and a YAML file as ROS map_server reads them:
black = something in the way, white = floor seen and nothing in the way,
grey = not seen. How to scan and what the options do: docs/mapping.md.
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# map_server's values for a trinary map. With negate 0 a pixel v means
# p = (255 - v) / 255: occupied when p > occupied_thresh, free when
# p < free_thresh, else unknown. 205 gives p = 0.19608, just above 0.196.
OCCUPIED, FREE, UNKNOWN = 0, 254, 205
OCCUPIED_THRESH, FREE_THRESH = 0.65, 0.196

UNITS = {"m": 1.0, "cm": 0.01, "mm": 0.001, "in": 0.0254, "ft": 0.3048}
# Map x and y for each up direction, as (axis, sign). x cross y = up, so the
# map is not mirrored. ARKit is +y up: map x = scan x, map y = -scan z.
HORIZONTAL = {
    "+z": ((0, 1), (1, 1)), "-z": ((0, 1), (1, -1)),
    "+y": ((0, 1), (2, -1)), "-y": ((0, 1), (2, 1)),
    "+x": ((1, 1), (2, 1)), "-x": ((1, 1), (2, -1)),
}  # fmt: skip
SAMPLE = 2_000_000  # the detection steps look at this many points at most


class ScanError(Exception):
    """The file cannot be read, or the cloud cannot be made into a map."""


# --- reading ---------------------------------------------------------------------

PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1",
    "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}  # fmt: skip


@dataclass
class Cloud:
    points: np.ndarray  # (N, 3) float64, as in the file
    info: str  # one line about the file, for the report


def read_ply(path: Path) -> Cloud:
    """The x, y, z of a PLY file's vertices. ASCII or binary, either byte order."""
    with open(path, "rb") as f:
        if f.readline().strip() != b"ply":
            raise ScanError(f"{path}: not a PLY file")
        fmt = None
        elements: list[tuple[str, int, list[tuple[str, str | None]]]] = []  # name, count, [(property, type or None for a list)]
        while True:
            raw = f.readline()
            if not raw:
                raise ScanError(f"{path}: the PLY header has no end_header")
            words = raw.decode("ascii", "replace").split()
            if not words or words[0] in ("comment", "obj_info"):
                continue
            if words[0] == "end_header":
                break
            if words[0] == "format":
                fmt = words[1]
            elif words[0] == "element":
                elements.append((words[1], int(words[2]), []))
            elif words[0] == "property" and elements:
                elements[-1][2].append((words[-1], None if words[1] == "list" else words[1]))
        if fmt not in ("ascii", "binary_little_endian", "binary_big_endian"):
            raise ScanError(f"{path}: unknown PLY format {fmt!r}")
        before = []
        for name, count, props in elements:
            if name == "vertex":
                break
            before.append((name, count, props))
        else:
            raise ScanError(f"{path}: the PLY file has no vertex element")
        names = [p for p, _ in props]
        if not {"x", "y", "z"} <= set(names):
            raise ScanError(f"{path}: the vertices have no x, y, z (they have {', '.join(names)})")
        for _, kind in props:
            if kind is not None and kind not in PLY_TYPES:
                raise ScanError(f"{path}: unknown PLY type {kind!r}")
        info = f"PLY {fmt.replace('_', ' ')}, {count:,} points, properties: {' '.join(names)}"

        if fmt == "ascii":
            cols = [names.index(a) for a in "xyz"]
            first_list = next((i for i, (_, kind) in enumerate(props) if kind is None), len(props))
            if max(cols) > first_list:
                raise ScanError(f"{path}: x, y, z come after a list property; this reader cannot find them")
            for _, n, _ in before:
                for _ in range(n):  # one line for each item of an element
                    f.readline()
            # numpy reads the lines from here; what comes after the vertices is not read.
            pts = np.loadtxt(f, dtype=np.float64, usecols=cols, max_rows=count, ndmin=2, comments=None) if count else np.empty((0, 3))
        else:
            order = "<" if fmt == "binary_little_endian" else ">"
            skip = 0
            for name, n, eprops in before:
                if any(kind is None for _, kind in eprops):
                    raise ScanError(f"{path}: element {name!r} with a list comes before the vertices; this reader cannot skip it")
                skip += n * sum(np.dtype(PLY_TYPES[kind]).itemsize for _, kind in eprops)
            if any(kind is None for _, kind in props):
                raise ScanError(f"{path}: the vertices have a list property; this reader cannot read them in binary")
            dtype = np.dtype([(p, order + PLY_TYPES[kind]) for p, kind in props])
            f.seek(skip, 1)
            data = np.fromfile(f, dtype=dtype, count=count)
            if len(data) != count:
                raise ScanError(f"{path}: the file ends after {len(data):,} of {count:,} points")
            pts = np.stack([data[a].astype(np.float64) for a in "xyz"], axis=1)
    if pts.shape[0] != count:
        raise ScanError(f"{path}: the file ends after {pts.shape[0]:,} of {count:,} points")
    return Cloud(pts, info)


# One reader for each file type. To add PCD: write read_pcd(path) -> Cloud and put it here.
READERS = {".ply": read_ply}


def read_cloud(path: Path) -> Cloud:
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise ScanError(f"{path.name}: cannot read {path.suffix or 'this'} files (known: {', '.join(READERS)})")
    cloud = reader(path)
    good = np.isfinite(cloud.points).all(axis=1)
    if not good.all():
        cloud = Cloud(cloud.points[good], cloud.info + f"; {int((~good).sum()):,} points with no position dropped")
    if len(cloud.points) < 1000:
        raise ScanError(f"{path.name}: {len(cloud.points)} points is too few for a map")
    return cloud


# --- which way is up, the units, the floor -----------------------------------------------


def _sample(a: np.ndarray, most: int = SAMPLE) -> np.ndarray:
    return a[:: max(1, -(-len(a) // most))]


def _smooth3(h: np.ndarray) -> np.ndarray:
    p = np.pad(h, 1)
    return p[:-2] + p[1:-1] + p[2:]


def detect_up_axis(points: np.ndarray) -> tuple[int, list[float]]:
    """The axis the floor is flat along: 0, 1 or 2, and each axis's score.

    A floor and a ceiling put a large share of all points at two heights.
    So for each axis, count the share of points in its two fullest thin
    slabs. The bins are a part of the cloud's size: no units needed yet.
    Walls give such slabs too, when they stand square to the axes. Then
    the larger planes win; in most rooms that is still the floor.
    """
    s = _sample(points)
    lo, hi = np.percentile(s, [0.5, 99.5], axis=0)
    width = float((hi - lo).max()) / 400
    if width <= 0:
        raise ScanError("all points are in one place")
    scores = []
    for axis in range(3):
        bins = max(3, int(np.ceil((hi[axis] - lo[axis]) / width)) + 2)
        h = _smooth3(np.histogram(s[:, axis], bins=bins, range=(lo[axis] - width, lo[axis] + (bins - 1) * width))[0])
        first = int(h.argmax())
        best = float(h[first])
        h[max(0, first - 4) : first + 5] = 0
        scores.append((best + float(h.max())) / len(s))
    return int(np.argmax(scores)), scores


def detect_units(height: float) -> str:
    """m, cm or mm: the one in which the cloud's height is nearest to a room's (2.5 m)."""
    return min(("m", "cm", "mm"), key=lambda u: abs(np.log(max(height, 1e-12) * UNITS[u] / 2.5)))


def flat_levels(s: np.ndarray) -> tuple[float, float]:
    """The lowest and the highest strong peak of the height histogram (2 cm bins)."""
    step = 0.02
    lo = float(s.min())
    bins = max(3, int(np.ceil((float(s.max()) - lo) / step)) + 1)
    h = _smooth3(np.histogram(s, bins=bins, range=(lo, lo + bins * step))[0])
    strong = np.flatnonzero(h >= 0.25 * h.max())
    i, j = int(strong[0]), int(strong[-1])
    while i + 1 < bins and h[i + 1] >= h[i]:  # from the first strong bin to the top of its peak
        i += 1
    while j >= 1 and h[j - 1] >= h[j]:
        j -= 1
    return lo + (i + 0.5) * step, lo + (j + 0.5) * step


def detect_floor(u: np.ndarray, sign: int | None = None) -> tuple[int, float, str]:
    """From heights u (metres along the up axis): the sign of up, the floor's height, and why.

    The flat levels are the peaks of the height histogram. The floor is the
    lowest strong one, the ceiling the highest: not the lowest point, which
    may be noise or a reflection.

    Which end is the floor cannot be read from a room's shape: a floor and
    a ceiling look alike, and a real ceiling has as many things on it as
    the floor (lamps, ducts). Scan files put up at the positive end, so
    that is taken, and said. Only with one flat level is there a sign in
    the data: the rest of the cloud is above a floor. Give sign (1 or -1)
    to set it.
    """
    s = _sample(u)
    low, high = flat_levels(s)
    if sign is not None:
        return sign, (low if sign > 0 else high), "the lowest strong flat level"
    if high - low < 0.5:  # one flat level only: the floor, and the rest is on one side of it
        above, below = int((s > low + 0.1).sum()), int((s < low - 0.1).sum())
        return (1 if above >= below else -1), low, f"one flat level; {max(above, below) / len(s):.0%} of the points are on one side of it"
    return 1, low, f"the lower of two flat levels {high - low:.2f} m apart; the positive end is taken as up, --up sets it"


def fit_floor(xy: np.ndarray, z: np.ndarray, floor: float) -> tuple[float, float, float] | None:
    """A plane z = a*x + b*y + c through the floor points, or None when they do not pin it down."""
    near = np.abs(z - floor) < 0.10
    x, y, zz = xy[near, 0], xy[near, 1], z[near]
    coef = np.array([0.0, 0.0, floor])
    for tol in (0.10, 0.07, 0.05, 0.03, 0.03):
        keep = np.abs(zz - (coef[0] * x + coef[1] * y + coef[2])) < tol
        if keep.sum() < 1000 or np.ptp(x[keep]) < 1.0 or np.ptp(y[keep]) < 1.0:
            return None
        A = np.stack([x[keep], y[keep], np.ones(int(keep.sum()))], axis=1)
        coef = np.linalg.lstsq(A, zz[keep], rcond=None)[0]
    a, b, c = (float(v) for v in coef)
    return (a, b, c) if np.hypot(a, b) < np.tan(np.radians(5)) else None


def detect_yaw(xy: np.ndarray, resolution: float) -> float:
    """The turn (radians, -45 to 45 degrees) that puts the walls square to the map's edges.

    Walls seen from above are lines. Turned square, they fall into few
    columns and rows, so the counts in columns and rows are most uneven.
    """
    s = _sample(xy, 150_000)
    if len(s) < 100:
        return 0.0
    s = s - s.mean(axis=0)
    best, best_score = 0.0, -1.0
    for stage, (span, n) in enumerate(((np.pi / 2, 180), (np.radians(1.0), 41))):
        angles = np.linspace(0, span, n, endpoint=False) if stage == 0 else best + np.linspace(-span, span, n)
        for t in angles:
            c, si = np.cos(t), np.sin(t)
            score = 0.0
            for v in (c * s[:, 0] - si * s[:, 1], si * s[:, 0] + c * s[:, 1]):
                k = np.floor(v / resolution).astype(np.int64)
                score += float((np.bincount(k - k.min()).astype(np.float64) ** 2).sum())
            if score > best_score:
                best, best_score = float(t), score
    best = (best + np.pi / 4) % (np.pi / 2) - np.pi / 4
    return best


# --- the map ---------------------------------------------------------------------------


@dataclass
class FloorMap:
    grid: np.ndarray  # (height, width) uint8, row 0 is the top of the picture (largest y)
    resolution: float  # metres for one cell
    origin: tuple[float, float, float]  # x, y of the lower-left corner in the map frame, and yaw (always 0)
    matrix: np.ndarray  # 4x4: map [x, y, height above the floor, 1] = matrix @ scan [x, y, z, 1]
    report: list[str] = field(default_factory=list)

    def cell(self, x: float, y: float) -> tuple[int, int]:
        """The (row, column) of the cell that holds map point (x, y)."""
        col = int(np.floor((x - self.origin[0]) / self.resolution))
        row = self.grid.shape[0] - 1 - int(np.floor((y - self.origin[1]) / self.resolution))
        return row, col


def parse_up(text: str) -> tuple[int, int] | None:
    t = text.strip().lower()
    if t == "auto":
        return None
    sign = -1 if t.startswith("-") else 1
    axis = "xyz".find(t.lstrip("+-"))
    if axis < 0 or len(t.lstrip("+-")) != 1:
        raise ScanError(f"--up {text}: use auto, x, y, z, -x, -y or -z (x means +x)")
    return axis, sign


def build_map(
    points: np.ndarray,
    *,
    resolution: float = 0.05,
    z_min: float = 0.2,
    z_max: float = 0.5,
    up: str = "auto",
    units: str = "auto",
    floor: float | None = None,
    yaw: float | None = None,
    min_points: int = 3,
    level: bool = True,
    margin: float = 0.5,
) -> FloorMap:
    """The floor map of a cloud. floor is in the file's units along the up axis; yaw in degrees, None = find it."""
    if not (resolution > 0 and z_max > z_min and min_points >= 1):
        raise ScanError("need resolution > 0, z-max > z-min and min-points >= 1")
    report: list[str] = []
    said = lambda name, text: report.append(f"{name:<11}{text}")  # noqa: E731

    # 1. Which axis is up.
    chosen = parse_up(up)
    if chosen is None:
        axis, scores = detect_up_axis(points)
        why = "detected: share of points in the two fullest flat slabs is " + ", ".join(f"{n} {s:.0%}" for n, s in zip("xyz", scores))
    else:
        axis, why = chosen[0], "given with --up"

    # 2. The units, from the cloud's height.
    column = points[:, axis]
    lo, hi = np.percentile(_sample(column), [0.5, 99.5])
    if units == "auto":
        units = detect_units(float(hi - lo))
        units_why = f"detected: the cloud is {hi - lo:.4g} high in file units, {(hi - lo) * UNITS[units]:.2f} m in {units}"
    elif units in UNITS:
        units_why = "given with --units"
    else:
        raise ScanError(f"--units {units}: use auto, {', '.join(UNITS)}")
    scale = UNITS[units]

    # 3. The sign of up and the floor.
    u = column * scale
    if floor is not None:
        floor_m = floor * scale
        # With no --up, the floor is the end with less of the cloud beyond it.
        sign = chosen[1] if chosen else (1 if (u > floor_m).sum() >= (u < floor_m).sum() else -1)
        floor_why = "given with --floor"
    else:
        sign, floor_m, floor_why = detect_floor(u, chosen[1] if chosen else None)
        floor_why = "detected: " + floor_why
    up_name = ("+" if sign > 0 else "-") + "xyz"[axis]
    said("up axis", f"{up_name} ({why})")
    said("units", f"{units} ({units_why})")

    # The map frame: x, y on the floor, z up, in metres. Still at the scan's origin.
    (ax, sx), (ay, sy) = HORIZONTAL[up_name]
    base = np.zeros((4, 4))
    base[0, ax], base[1, ay], base[2, axis], base[3, 3] = sx * scale, sy * scale, sign * scale, 1.0
    xy = np.stack([points[:, ax] * (sx * scale), points[:, ay] * (sy * scale)], axis=1)
    z = u * sign
    floor_z = floor_m * sign
    del u, column

    # 4. The floor as a plane: a phone scan can lean a little over a long floor.
    plane = fit_floor(xy, z, floor_z) if (level and floor is None) else None
    if plane is None:
        height = z - floor_z
        base[2, 3] = -floor_z
        tilt_text = "" if floor is not None else ", taken as level" + ("" if not level else " (the floor points do not pin a plane down)")
    else:
        a, b, c = plane
        height = z - (a * xy[:, 0] + b * xy[:, 1] + c)
        base[2] = base[2] - a * base[0] - b * base[1]
        base[2, 3] = -c
        tilt_text = f", leaning {np.degrees(np.arctan(np.hypot(a, b))):.2f} deg, levelled"
        floor_z = c
    said("floor", f"{sign * floor_z / scale:.4g} in file units along {'xyz'[axis]} ({floor_why}){tilt_text}")
    top = float(np.percentile(_sample(height), 99.5))
    said("height", f"the cloud reaches {top:.2f} m above the floor")
    del z

    in_slice = (height >= z_min) & (height <= z_max)
    on_floor = np.abs(height) <= 0.07
    if int(in_slice.sum()) < min_points:
        raise ScanError(f"no points between {z_min} and {z_max} m above the floor: check --up, --units and --floor")

    # 5. Turn the map so the walls are square to its edges.
    if yaw is None:
        turn = detect_yaw(xy[in_slice], resolution)
        said("turn", f"{np.degrees(turn):+.2f} deg about up, to put the walls square (detected; --yaw 0 keeps the scan's own x and y)")
    else:
        turn = float(np.radians(yaw))
        said("turn", f"{yaw:+.2f} deg about up (given with --yaw)")
    c, s = np.cos(turn), np.sin(turn)
    rot = np.eye(4)
    rot[:2, :2] = [[c, -s], [s, c]]
    matrix = rot @ base
    used = in_slice | on_floor
    mx = c * xy[used, 0] - s * xy[used, 1]
    my = s * xy[used, 0] + c * xy[used, 1]
    wall = in_slice[used]
    ground = on_floor[used]
    del xy, height, in_slice, on_floor, used

    # 6. Count points in cells. Stray far points are left out of the frame.
    i = np.floor(mx / resolution).astype(np.int64)
    j = np.floor(my / resolution).astype(np.int64)
    i0, i1 = (int(v) for v in np.percentile(i, [0.02, 99.98]))
    j0, j1 = (int(v) for v in np.percentile(j, [0.02, 99.98]))
    pad = int(round(1.0 / resolution))
    i0, i1, j0, j1 = i0 - pad, i1 + pad, j0 - pad, j1 + pad
    w, h = i1 - i0 + 1, j1 - j0 + 1
    if w * h > 400_000_000:
        raise ScanError(f"the map would be {w} x {h} cells: check --units, or use a larger --resolution")
    inside = (i >= i0) & (i <= i1) & (j >= j0) & (j <= j1)
    flat = (j[inside] - j0) * w + (i[inside] - i0)
    walls = np.bincount(flat[wall[inside]], minlength=w * h).reshape(h, w)
    floors = np.bincount(flat[ground[inside]], minlength=w * h).reshape(h, w)
    grid = np.full((h, w), UNKNOWN, dtype=np.uint8)
    grid[floors >= min_points] = FREE
    grid[walls >= min_points] = OCCUPIED

    # 7. Cut the frame down to what was seen, with a margin.
    seen = np.argwhere(grid != UNKNOWN)
    if len(seen) == 0:
        raise ScanError("no cell has enough points: try a smaller --min-points or a larger --resolution")
    m = int(np.ceil(margin / resolution))
    r0, c0 = np.maximum(seen.min(axis=0) - m, 0)
    r1, c1 = np.minimum(seen.max(axis=0) + m, [h - 1, w - 1])
    grid = grid[r0 : r1 + 1, c0 : c1 + 1]
    origin = (float((i0 + c0) * resolution), float((j0 + r0) * resolution), 0.0)
    grid = np.ascontiguousarray(grid[::-1])  # row 0 of a picture is its top: the largest y

    n_occ, n_free = int((grid == OCCUPIED).sum()), int((grid == FREE).sum())
    said("slice", f"{z_min} to {z_max} m above the floor, {int(wall.sum()):,} points")
    said("map", f"{grid.shape[1]} x {grid.shape[0]} cells of {resolution} m = {grid.shape[1] * resolution:.2f} x {grid.shape[0] * resolution:.2f} m")
    said("cells", f"{n_occ:,} occupied, {n_free:,} free ({n_free * resolution**2:.1f} m2), {grid.size - n_occ - n_free:,} unknown")
    said("origin", f"[{origin[0]:.3f}, {origin[1]:.3f}, 0]: the map's lower-left corner; map (0, 0) is the scan's own origin")
    return FloorMap(grid, resolution, origin, matrix, report)


# --- writing ---------------------------------------------------------------------------


def png_bytes(grid: np.ndarray) -> bytes:
    """An 8-bit grey PNG of a (height, width) uint8 array."""
    h, w = grid.shape

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = np.zeros((h, w + 1), dtype=np.uint8)  # each row starts with filter type 0
    rows[:, 1:] = grid
    return b"".join([
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)),
        chunk(b"IDAT", zlib.compress(rows.tobytes(), 9)),
        chunk(b"IEND", b""),
    ])  # fmt: skip


def yaml_text(fm: FloorMap, image: str, source: str = "") -> str:
    num = lambda v: f"{v:.6f}".rstrip("0").rstrip(".") or "0"  # noqa: E731
    lines = [
        "# A floor map for ROS map_server and for medbot (uv run medbot --map <this file>).",
        f"# Made by scripts/scan-to-map.py{' from ' + source if source else ''}.",
        "# Black: something in the way. White: floor seen, nothing in the way. Grey: not seen.",
        "# origin is the lower-left corner of the picture, in metres. The frame is right-handed:",
        "# x to the right, y up the picture, z up from the floor.",
    ]
    lines += ["#   " + line for line in fm.report]
    lines += ["# From a point in the scan to the map: [x, y, height, 1] = M @ [scan x, scan y, scan z, 1], M ="]
    lines += ["#   [" + ", ".join(f"{v: .6f}" for v in row) + "]" for row in fm.matrix]
    lines += [
        f"image: {image}",
        f"resolution: {num(fm.resolution)}",
        f"origin: [{num(fm.origin[0])}, {num(fm.origin[1])}, {num(fm.origin[2])}]",
        "negate: 0",
        f"occupied_thresh: {OCCUPIED_THRESH}",
        f"free_thresh: {FREE_THRESH}",
    ]
    return "\n".join(lines) + "\n"


def write_map(fm: FloorMap, out: Path, source: str = "") -> tuple[Path, Path]:
    """Write <out>.png and <out>.yaml. Returns the two paths."""
    out.parent.mkdir(parents=True, exist_ok=True)
    png, yml = out.with_name(out.name + ".png"), out.with_name(out.name + ".yaml")
    png.write_bytes(png_bytes(fm.grid))
    yml.write_text(yaml_text(fm, png.name, source))
    return png, yml


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Turn a LiDAR point cloud (PLY) into a 2D floor map: a PNG and a map_server YAML file.")
    p.add_argument("scan", type=Path, help="the point cloud, e.g. scans/room.ply")
    p.add_argument("-o", "--out", type=Path, help="where to write, without .png/.yaml (default: maps/<the scan's name>)")
    p.add_argument("--resolution", type=float, default=0.05, help="metres for one cell (default 0.05)")
    p.add_argument("--z-min", type=float, default=0.2, help="bottom of the cut, metres above the floor (default 0.2)")
    p.add_argument("--z-max", type=float, default=0.5, help="top of the cut, metres above the floor (default 0.5)")
    p.add_argument("--up", default="auto", help="the up direction in the file: x, y, z, -x, -y, -z (default: detect)")
    p.add_argument("--units", default="auto", help=f"the file's units: {', '.join(UNITS)} (default: detect m, cm or mm)")
    p.add_argument("--floor", type=float, help="the floor's place along the up axis, in the file's units (default: detect)")
    p.add_argument("--yaw", type=float, help="turn the map by this many degrees about up; 0 keeps the scan's x and y (default: put the walls square)")
    p.add_argument("--min-points", type=int, default=3, help="points a cell needs to count as seen (default 3)")
    p.add_argument("--no-level", action="store_true", help="do not correct a leaning floor")
    a = p.parse_args(argv)
    try:
        cloud = read_cloud(a.scan)
        print(f"{'file':<11}{a.scan.name}: {cloud.info}")
        lo, hi = cloud.points.min(axis=0), cloud.points.max(axis=0)
        print(f"{'bounds':<11}" + ", ".join(f"{n} {l:.4g} to {h:.4g}" for n, l, h in zip("xyz", lo, hi)) + " (file units)")
        fm = build_map(
            cloud.points, resolution=a.resolution, z_min=a.z_min, z_max=a.z_max, up=a.up, units=a.units,
            floor=a.floor, yaw=a.yaw, min_points=a.min_points, level=not a.no_level,
        )  # fmt: skip
    except (ScanError, OSError) as e:
        print(f"scan-to-map: {e}", file=sys.stderr)
        return 1
    print("\n".join(fm.report))
    png, yml = write_map(fm, a.out or Path("maps") / a.scan.stem, a.scan.name)
    print(f"{'wrote':<11}{png} and {yml}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
