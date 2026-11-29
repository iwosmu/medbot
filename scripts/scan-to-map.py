#!/usr/bin/env python3
"""Turn a LiDAR point cloud (PLY from an iPhone scan) into a 2D floor map.

    uv run scripts/scan-to-map.py scans/room.ply            # writes maps/room.png + maps/room.yaml
    uv run medbot --map maps/room.yaml                      # the map on the page

It finds which axis is up, the units and the floor from the points, cuts
the cloud at the robot's height above the floor, and looks at it from above.
The output is a grey PNG and a YAML file as ROS map_server reads them:
black = something in the way, white = floor seen and nothing in the way,
grey = not seen. How to scan and what the options do: docs/mapping.md.

    uv run scripts/scan-to-map.py scans/room.ply --cloud    # and maps/room.cloud.json + maps/room.points.bin

With --cloud it also writes the scan itself, thinned and coloured, in the
map's frame: what the 3D panel draws (docs/panel/CONTRACTS.md, section 2).
"""

from __future__ import annotations

import argparse
import contextlib
import heapq
import json
import re
import struct
import sys
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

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

# The point cloud for the panel (--cloud).
CLOUD_SCHEMA = "medbot.cloud/1"
MOST_POINTS = 2_000_000  # the panel's budget
COARSE, MEDIUM = 4, 2  # the first two ranges hold one point for each voxel this many times larger: 0.12 and 0.06 m
GREY = 200  # the colour of a point from a file with no colours

# Limits on what a scan file can make this script do. A phone scan is well under them.
MAX_SCAN_BYTES = 8 * 1024**3  # a 20 M point ASCII scan is about 1 GB
LEVEL_STEP = 0.02  # metres in one bin of the height histogram
MAX_LEVEL_BINS = 100_000  # 2 km of height: no building is taller; a crafted file could ask for billions


class ScanError(Exception):
    """The file cannot be read, or the cloud cannot be made into a map."""


# --- reading ---------------------------------------------------------------------

# The names a file may give the colours.
COLOUR_NAMES = (("red", "green", "blue"), ("r", "g", "b"), ("diffuse_red", "diffuse_green", "diffuse_blue"))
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
    comments: list[str] = field(default_factory=list)  # the header's comment lines, without "comment "
    colours: np.ndarray | None = None  # (N, 3) uint8 red, green, blue: only when asked for and in the file


def _as_bytes(column: np.ndarray, kind: str) -> np.ndarray:
    """A colour column as 0 to 255. Files hold bytes; a float colour is 0 to 1, a 16-bit one 0 to 65535."""
    t = np.dtype(PLY_TYPES[kind])
    if t == np.uint8:
        return column.astype(np.uint8)
    value = column.astype(np.float64) * (255.0 if t.kind == "f" else 1 / 257 if t.itemsize == 2 else 1.0)
    return np.clip(np.rint(value), 0, 255).astype(np.uint8)


def read_ply(path: Path, colours: bool = False) -> Cloud:
    """The x, y, z of a PLY file's vertices, and their colours when asked. ASCII or binary, either byte order."""
    with open(path, "rb") as f:
        if f.readline().strip() != b"ply":
            raise ScanError(f"{path}: not a PLY file")
        fmt = None
        comments: list[str] = []
        elements: list[tuple[str, int, list[tuple[str, str | None]]]] = []  # name, count, [(property, type or None for a list)]
        while True:
            raw = f.readline()
            if not raw:
                raise ScanError(f"{path}: the PLY header has no end_header")
            words = raw.decode("ascii", "replace").split()
            if words and words[0] == "comment":
                comments.append(raw.decode("utf-8", "replace").strip()[len("comment") :].strip())
            if not words or words[0] in ("comment", "obj_info"):
                continue
            if words[0] == "end_header":
                break
            if words[0] == "format":
                fmt = words[1]
            elif words[0] == "element":
                try:
                    n = int(words[2])
                except (IndexError, ValueError):
                    raise ScanError(f"{path}: a bad element line in the PLY header") from None
                if n < 0:
                    raise ScanError(f"{path}: element {words[1]!r} has a count below 0")
                elements.append((words[1], n, []))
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
        kinds = dict(props)
        rgb = next((c for c in COLOUR_NAMES if set(c) <= set(names) and all(kinds[n] for n in c)), None) if colours else None
        shades = None

        if fmt == "ascii":
            cols = [names.index(a) for a in "xyz"]
            first_list = next((i for i, (_, kind) in enumerate(props) if kind is None), len(props))
            if max(cols) > first_list:
                raise ScanError(f"{path}: x, y, z come after a list property; this reader cannot find them")
            for _, n, _ in before:
                for _ in range(n):  # one line for each item of an element
                    f.readline()
            if rgb and max(names.index(n) for n in rgb) > first_list:
                rgb = None  # as for x, y, z: not found behind a list
            # numpy reads the lines from here; what comes after the vertices is not read.
            if rgb and count:
                # The colours stay bytes while they are read: three more float columns would be 0.5 GB for 20 M points.
                dtype = np.dtype([(a, np.float64) for a in "xyz"] + [(n, PLY_TYPES[kinds[n]]) for n in rgb])
                data = np.loadtxt(f, dtype=dtype, usecols=cols + [names.index(n) for n in rgb], max_rows=count, ndmin=1, comments=None)
                pts = np.stack([data[a] for a in "xyz"], axis=1)
            else:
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
            left = path.stat().st_size - f.tell() - skip
            if count * dtype.itemsize > left:  # checked first: numpy would set aside memory for count points
                raise ScanError(f"{path}: the file ends after {max(0, left) // dtype.itemsize:,} of {count:,} points")
            f.seek(skip, 1)
            data = np.fromfile(f, dtype=dtype, count=count)
            if len(data) != count:
                raise ScanError(f"{path}: the file ends after {len(data):,} of {count:,} points")
            pts = np.stack([data[a].astype(np.float64) for a in "xyz"], axis=1)
    if pts.shape[0] != count:
        raise ScanError(f"{path}: the file ends after {pts.shape[0]:,} of {count:,} points")
    if rgb and count:
        shades = np.stack([_as_bytes(data[n], kinds[n]) for n in rgb], axis=1)
    return Cloud(pts, info, comments, shades)


# One reader for each file type. To add PCD: write read_pcd(path, colours) -> Cloud and put it here.
READERS = {".ply": read_ply}


def read_cloud(path: Path, colours: bool = False) -> Cloud:
    """The points of a scan file. The colours are read only when asked: the map does not need them."""
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise ScanError(f"{path.name}: cannot read {path.suffix or 'this'} files (known: {', '.join(READERS)})")
    if not path.is_file():  # not a device, a pipe or a folder: those never end or are not a scan
        raise ScanError(f"{path}: not a regular file")
    if path.stat().st_size > MAX_SCAN_BYTES:
        raise ScanError(f"{path}: {path.stat().st_size / 1e9:.1f} GB, more than the {MAX_SCAN_BYTES / 1e9:.1f} GB this reads")
    cloud = reader(path, colours)
    good = np.isfinite(cloud.points).all(axis=1)
    if not good.all():
        kept = None if cloud.colours is None else cloud.colours[good]
        cloud = Cloud(cloud.points[good], cloud.info + f"; {int((~good).sum()):,} points with no position dropped", cloud.comments, kept)
    if len(cloud.points) < 1000:
        raise ScanError(f"{path.name}: {len(cloud.points)} points is too few for a map")
    return cloud


# --- a scan from our own app (phone/) ---------------------------------------------------

# The app's PLY header (phone/MedbotPhone/App/AppModel.swift, exportScan) has these comment lines:
#   medbot phone scan, app <version>, <device>
#   frame: ARKit world, right-handed, y up along gravity, metres
#   session <uuid> | session none
#   saved_place yes: ... | saved_place no: ...
#   points: LiDAR depth, high confidence, at most one in each <voxel> m cube
# and, if the app adds it, "place <uuid>": the saved place's own id. Lines are read by their first word,
# so the prose after it may change.
APP_MARK = "medbot phone scan"


@dataclass
class AppScan:
    """What the header of a scan from our app says. Its points are in the app's ARKit world frame."""

    source: str  # the first line, e.g. "medbot phone scan, app 0.1.0, iPhone17,2"
    frame: str  # the "frame:" line, or ""
    session: str | None  # the AR session that made the scan, lower case
    saved_place: bool | None  # True: the frame of the saved place, the one poses with "map":"relocalized" use
    place: str | None  # the saved place's id, when the header has one
    voxel: float | None = None  # the app keeps at most one point in each cube of this edge, metres

    @property
    def y_up_metres(self) -> bool:
        f = self.frame.lower()
        return "y up" in f and "metres" in f


def _uuid(text: str) -> str | None:
    try:
        return str(uuid.UUID(text.strip().rstrip(":,")))
    except ValueError:
        return None


def app_scan(comments: list[str]) -> AppScan | None:
    """The header of a scan from our app, or None for any other file (Scaniverse, 3d Scanner App, ...)."""
    source = next((c for c in comments if c.startswith(APP_MARK)), None)
    if source is None:
        return None
    frame, session, saved, place, voxel = "", None, None, None, None
    for c in comments:
        words = c.split()
        if not words:
            continue
        head = words[0].rstrip(":").lower()
        if head == "frame":
            frame = c
        elif head == "session" and len(words) > 1:
            session = _uuid(words[1])
        elif head == "saved_place" and len(words) > 1:
            saved = {"yes": True, "no": False}.get(words[1].rstrip(":,").lower())
        elif head == "place" and len(words) > 1:
            place = _uuid(words[1])
        elif head == "points" and (m := re.search(r"one in each ([0-9.]+) m cube", c)):
            with contextlib.suppress(ValueError):
                voxel = float(m.group(1)) if 0 < float(m.group(1)) < 1 else None
    return AppScan(source, frame, session, saved, place, voxel)


def floor_points(voxel: float | None, wall_points: int = 3) -> int:
    """Points a floor cell needs, for a scan thinned to one point in each cube of this edge.

    The floor is one layer of points: a 5 cm cell holds about (0.05 / voxel)^2 of them, 6 at
    the app's old 2 cm and 1.5 at 4 cm. So the floor needs fewer as the cubes grow; a wall
    cell holds many layers (the slice is 0.3 m high) and keeps its threshold.
    """
    if voxel is None or voxel <= 0.02:
        return wall_points
    return max(1, round(wall_points * (0.02 / voxel) ** 2))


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
    step = LEVEL_STEP
    lo = float(s.min())
    span = float(s.max()) - lo
    if span / step > MAX_LEVEL_BINS:  # checked before numpy sets aside one bin for each 2 cm
        raise ScanError(f"the scan is {span:,.0f} m tall, more than {MAX_LEVEL_BINS * step:,.0f} m: check --units, or give --floor")
    bins = max(3, int(np.ceil(span / step)) + 1)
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


def local_floor_surface(
    xy: np.ndarray,
    height: np.ndarray,
    *,
    tile: float = 1.0,
    bin_size: float = 0.03,
    max_step: float = 0.09,
    max_drift: float = 1.2,
    min_deviation: float = 0.04,
) -> tuple[np.ndarray, np.ndarray, dict] | None:
    """Track gradual local floor height drift across large scans without climbing steps or obstacles.

    Tiles the floor at `tile` metres, finds strong horizontal peaks in each tile, and propagates
    geodesically from peaks near the global floor (|height| <= 0.10 m) along gentle slopes
    (|dz| <= `max_step` per tile, ~5 deg). In double-pass loop-closure overlap zones where two
    drifted floor sheets overlap, both smoothly connected sheets are tracked so the return pass
    does not paint a solid obstacle smear over walkable floor.

    Returns (z0, z1, info) where z0 is the primary local floor offset per point and z1 is an
    optional secondary sheet offset (NaN where there is only one sheet), or None when the floor
    is already flat (within `min_deviation` everywhere and no overlap sheets).
    """
    keep = (height >= -max_drift) & (height <= max_drift)
    if int(keep.sum()) < 500:
        return None
    kx, ky, kz = xy[keep, 0], xy[keep, 1], height[keep]
    x_lo, x_hi = np.percentile(kx, [0.02, 99.98])
    y_lo, y_hi = np.percentile(ky, [0.02, 99.98])
    tx0, tx1 = int(np.floor((x_lo - 2 * tile) / tile)), int(np.floor((x_hi + 2 * tile) / tile))
    ty0, ty1 = int(np.floor((y_lo - 2 * tile) / tile)), int(np.floor((y_hi + 2 * tile) / tile))
    tw, th = tx1 - tx0 + 1, ty1 - ty0 + 1
    if tw <= 0 or th <= 0 or tw * th > 4_000_000:
        return None

    tx = np.floor(kx / tile).astype(np.int64) - tx0
    ty = np.floor(ky / tile).astype(np.int64) - ty0
    in_box = (tx >= 0) & (tx < tw) & (ty >= 0) & (ty < th)
    if int(in_box.sum()) < 500:
        return None
    tflat = ty[in_box] * tw + tx[in_box]
    kz_box = kz[in_box]
    order = np.argsort(tflat)
    tflat_s, kz_s = tflat[order], kz_box[order]
    uniq, starts, counts = np.unique(tflat_s, return_index=True, return_counts=True)

    lo_z = -max_drift
    nbins = int(np.ceil((2 * max_drift) / bin_size)) + 1
    min_tile_pts = 15
    tile_peaks: dict[tuple[int, int], list[tuple[float, int]]] = {}
    for u, s, c in zip(uniq, starts, counts):
        if c < min_tile_pts:
            continue
        zs = kz_s[s : s + c]
        bi = np.clip(np.floor((zs - lo_z) / bin_size).astype(np.int32), 0, nbins - 1)
        hs = _smooth3(np.bincount(bi, minlength=nbins))  # 9 cm slab
        peak_thresh = max(min_tile_pts, int(0.15 * c))
        peaks: list[tuple[float, int]] = []
        for k in range(1, nbins - 1):
            if hs[k] >= peak_thresh and hs[k] >= hs[k - 1] and hs[k] >= hs[k + 1]:
                zc = lo_z + (k + 0.5) * bin_size
                near = zs[np.abs(zs - zc) <= 0.06]
                if len(near) >= min_tile_pts:
                    zmed = float(np.median(near))
                    if not peaks or abs(zmed - peaks[-1][0]) > 0.14:
                        peaks.append((zmed, int(len(near))))
        if peaks:
            tile_peaks[divmod(int(u), tw)] = peaks

    if not tile_peaks:
        return None

    # Geodesic propagation over (row, col, peak_index) starting from peaks on the global floor.
    visited: dict[tuple[int, int, int], float] = {}
    heap: list[tuple[float, int, int, int, float]] = []
    for (r, c), peaks in tile_peaks.items():
        for pi, (pz, _) in enumerate(peaks):
            if abs(pz) <= 0.10:
                heapq.heappush(heap, (abs(pz), r, c, pi, pz))
    while heap:
        cost, r, c, pi, zval = heapq.heappop(heap)
        if (r, c, pi) in visited:
            continue
        visited[(r, c, pi)] = zval
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = r + dr, c + dc
                npeaks = tile_peaks.get((nr, nc))
                if not npeaks:
                    continue
                step_lim = max_step * (1.25 if (dr and dc) else 1.0)
                for npi, (npz, _) in enumerate(npeaks):
                    if (nr, nc, npi) not in visited and abs(npz - zval) <= step_lim:
                        heapq.heappush(heap, (cost + abs(npz - zval), nr, nc, npi, npz))

    if not visited:
        return None

    tile_sheets: dict[tuple[int, int], list[float]] = {}
    for (r, c, _), zval in visited.items():
        tile_sheets.setdefault((r, c), []).append(zval)
    for zs in tile_sheets.values():
        zs.sort()

    all_z = [zval for zs in tile_sheets.values() for zval in zs]
    z_min_f, z_max_f = min(all_z), max(all_z)
    n_double = sum(1 for zs in tile_sheets.values() if len(zs) >= 2)
    if n_double == 0 and max(abs(z_min_f), abs(z_max_f)) < min_deviation:
        return None

    sheet0 = np.full((th, tw), np.nan, dtype=np.float64)
    sheet1 = np.full((th, tw), np.nan, dtype=np.float64)
    for (r, c), zs in tile_sheets.items():
        sheet0[r, c] = zs[0]
        if len(zs) >= 2:
            sheet1[r, c] = zs[-1]

    # Propagate sheet0 to adjacent unvisited wall/edge tiles (up to 4 tiles) via BFS.
    filled0 = sheet0.copy()
    dist = np.full((th, tw), -1, dtype=np.int32)
    queue = list(tile_sheets.keys())
    for r, c in queue:
        dist[r, c] = 0
    head = 0
    while head < len(queue):
        r, c = queue[head]
        head += 1
        if dist[r, c] >= 4:
            continue
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nr, nc = r + dr, c + dc
            if 0 <= nr < th and 0 <= nc < tw and dist[nr, nc] < 0:
                dist[nr, nc] = dist[r, c] + 1
                filled0[nr, nc] = filled0[r, c]
                queue.append((nr, nc))
    filled0 = np.where(np.isnan(filled0), 0.0, filled0)

    # Extend sheet1 by 1 tile around double-sheet tiles so boundary points stay on their sheet.
    filled1 = sheet1.copy()
    if n_double > 0:
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                r0s, r1s = max(0, -dr), min(th, th - dr)
                c0s, c1s = max(0, -dc), min(tw, tw - dc)
                r0d, r1d = max(0, dr), min(th, th + dr)
                c0d, c1d = max(0, dc), min(tw, tw + dc)
                src, dst = sheet1[r0s:r1s, c0s:c1s], filled1[r0d:r1d, c0d:c1d]
                mask = np.isnan(dst) & np.isfinite(src)
                dst[mask] = src[mask]

    def _eval(grid: np.ndarray) -> np.ndarray:
        sm = grid.copy()
        valid = np.isfinite(sm)
        if valid.any():
            for _ in range(2):
                acc_sum = np.where(valid, sm, 0.0)
                acc_cnt = valid.astype(np.float64)
                for dr in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        if dr == 0 and dc == 0:
                            continue
                        r0s, r1s = max(0, -dr), min(th, th - dr)
                        c0s, c1s = max(0, -dc), min(tw, tw - dc)
                        r0d, r1d = max(0, dr), min(th, th + dr)
                        c0d, c1d = max(0, dc), min(tw, tw + dc)
                        nb, cur = sm[r0s:r1s, c0s:c1s], sm[r0d:r1d, c0d:c1d]
                        ok = np.isfinite(nb) & np.isfinite(cur) & (np.abs(nb - cur) <= 0.12)
                        acc_sum[r0d:r1d, c0d:c1d] += np.where(ok, nb, 0.0)
                        acc_cnt[r0d:r1d, c0d:c1d] += ok.astype(np.float64)
                sm = np.where(valid, acc_sum / np.maximum(acc_cnt, 1.0), np.nan)
        x, y = xy[:, 0], xy[:, 1]
        fx, fy = x / tile - tx0 - 0.5, y / tile - ty0 - 0.5
        c0 = np.clip(np.floor(fx).astype(np.int64), 0, tw - 1)
        r0 = np.clip(np.floor(fy).astype(np.int64), 0, th - 1)
        c1, r1 = np.clip(c0 + 1, 0, tw - 1), np.clip(r0 + 1, 0, th - 1)
        wx, wy = np.clip(fx - c0, 0.0, 1.0), np.clip(fy - r0, 0.0, 1.0)
        cc = np.clip(np.floor(x / tile).astype(np.int64) - tx0, 0, tw - 1)
        rc = np.clip(np.floor(y / tile).astype(np.int64) - ty0, 0, th - 1)
        zc = sm[rc, cc]

        def w_of(v: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            ok = np.isfinite(v) & np.isfinite(zc) & (np.abs(v - zc) <= 0.12)
            return np.where(ok, w, 0.0), np.where(ok, v, 0.0)

        w00, u00 = w_of(sm[r0, c0], (1 - wx) * (1 - wy))
        w01, u01 = w_of(sm[r0, c1], wx * (1 - wy))
        w10, u10 = w_of(sm[r1, c0], (1 - wx) * wy)
        w11, u11 = w_of(sm[r1, c1], wx * wy)
        wsum = w00 + w01 + w10 + w11
        return np.where(wsum > 1e-6, (w00 * u00 + w01 * u01 + w10 * u10 + w11 * u11) / np.maximum(wsum, 1e-6), zc)

    z0 = _eval(filled0)
    z1 = _eval(filled1) if n_double > 0 else np.full(len(xy), np.nan, dtype=np.float64)
    return z0, z1, {"tiles": len(tile_sheets), "overlap": n_double, "z_min": z_min_f, "z_max": z_max_f}


def _dilate_bin(mask: np.ndarray, radius: int) -> np.ndarray:
    """Separable square (2*radius+1) binary dilation in pure NumPy."""
    if radius <= 0:
        return mask.copy()
    k = 2 * radius + 1
    p = np.pad(mask, ((0, 0), (radius, radius)), constant_values=False)
    horiz = np.zeros_like(mask, dtype=bool)
    for dx in range(k):
        horiz |= p[:, dx : dx + mask.shape[1]]
    p2 = np.pad(horiz, ((radius, radius), (0, 0)), constant_values=False)
    out = np.zeros_like(mask, dtype=bool)
    for dy in range(k):
        out |= p2[dy : dy + mask.shape[0], :]
    return out


def _components(mask: np.ndarray, connectivity: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Label connected components of a bool 2D array in pure Python/NumPy."""
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return np.zeros((h, w), dtype=np.int32), np.array([0], dtype=np.int32)
    nbrs = ((-1, 0), (1, 0), (0, -1), (0, 1)) if connectivity == 4 else (
        (-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)
    )
    m_list = mask.tolist()
    lab = [[0] * w for _ in range(h)]
    sizes = [0]
    cur = 0
    for y0, x0 in zip(ys.tolist(), xs.tolist()):
        if lab[y0][x0] != 0:
            continue
        cur += 1
        lab[y0][x0] = cur
        q = [(y0, x0)]
        head = 0
        while head < len(q):
            y, x = q[head]
            head += 1
            for dy, dx in nbrs:
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and m_list[ny][nx] and lab[ny][nx] == 0:
                    lab[ny][nx] = cur
                    q.append((ny, nx))
        sizes.append(len(q))
    return np.array(lab, dtype=np.int32), np.array(sizes, dtype=np.int32)


def clean_grid(
    grid: np.ndarray,
    walls: np.ndarray,
    resolution: float,
    *,
    min_points: int = 3,
) -> tuple[np.ndarray, dict[str, int]]:
    """Remove isolated noise specks, tiny floor pinholes, and ragged floor fringes without eroding walls or doorways.

    1. Isolated low-support OCCUPIED specks (<= 0.02 m^2, strictly surrounded by FREE, total slice points
       <= 2 * min_points) become FREE. Real table legs, posts, walls and glass boundaries stay OCCUPIED.
    2. Tiny UNKNOWN pinholes (<= 0.04 m^2, strictly surrounded by FREE, no OCCUPIED 8-neighbors, off border)
       become FREE so sparse floor sampling does not create bogus A* blocks.
    3. Thin FREE fringes protruding into UNKNOWN (width <= ~0.24 m) are trimmed to UNKNOWN by opening
       `seen = (grid != UNKNOWN)` and updating FREE cells only; OCCUPIED cells are never touched.
    4. Tiny disconnected FREE puddles (< 0.25 m^2) floating in UNKNOWN are dropped when a main floor
       (>= 1.0 m^2) exists.
    """
    out = grid.copy()
    cell_area = resolution * resolution
    border = np.zeros_like(out, dtype=bool)
    border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True

    # 1. Isolated low-support occupied specks surrounded only by FREE.
    occ = out == OCCUPIED
    occ_lab, occ_sizes = _components(occ, connectivity=8)
    max_speck = max(1, int(round(0.02 / cell_area)))
    unk_dil = _dilate_bin(out == UNKNOWN, 1)
    keep_occ = set(np.unique(occ_lab[unk_dil | border]).tolist())
    comp_pts = np.bincount(occ_lab.ravel(), weights=walls.ravel(), minlength=len(occ_sizes))
    drop_occ = np.zeros(len(occ_sizes), dtype=bool)
    for lbl in range(1, len(occ_sizes)):
        if lbl not in keep_occ and occ_sizes[lbl] <= max_speck and comp_pts[lbl] <= 2 * min_points:
            drop_occ[lbl] = True
    n_specks = int(drop_occ.sum())
    if n_specks:
        out[drop_occ[occ_lab]] = FREE

    # 2. Tiny UNKNOWN floor pinholes strictly surrounded by FREE.
    unk = out == UNKNOWN
    unk_lab, unk_sizes = _components(unk, connectivity=4)
    max_hole = max(1, int(round(0.04 / cell_area)))
    occ_dil = _dilate_bin(out == OCCUPIED, 1)
    keep_unk = set(np.unique(unk_lab[occ_dil | border]).tolist())
    fill_unk = np.zeros(len(unk_sizes), dtype=bool)
    for lbl in range(1, len(unk_sizes)):
        if lbl not in keep_unk and unk_sizes[lbl] <= max_hole:
            fill_unk[lbl] = True
    n_holes = int(fill_unk.sum())
    if n_holes:
        out[fill_unk[unk_lab]] = FREE

    # 3. Trim ragged 1-cell FREE fringes/whiskers protruding into UNKNOWN (never modifies OCCUPIED
    # or real corners/corridors: requires >= 3 UNKNOWN 4-neighbors and >= 6 UNKNOWN 8-neighbors).
    occ_near = _dilate_bin(out == OCCUPIED, 1)
    n_fringe = 0
    for _ in range(3):
        unk = out == UNKNOWN
        p = np.pad(unk, 1, constant_values=True)
        unk4 = (
            p[:-2, 1:-1].astype(np.uint8)
            + p[2:, 1:-1].astype(np.uint8)
            + p[1:-1, :-2].astype(np.uint8)
            + p[1:-1, 2:].astype(np.uint8)
        )
        unk8 = (
            unk4
            + p[:-2, :-2].astype(np.uint8)
            + p[:-2, 2:].astype(np.uint8)
            + p[2:, :-2].astype(np.uint8)
            + p[2:, 2:].astype(np.uint8)
        )
        fringe = (out == FREE) & ~occ_near & (unk4 >= 3) & (unk8 >= 6)
        cnt = int(fringe.sum())
        if cnt == 0:
            break
        out[fringe] = UNKNOWN
        n_fringe += cnt

    # 4. Drop tiny detached FREE puddles floating in UNKNOWN when a main floor exists.
    free_lab, free_sizes = _components(out == FREE, connectivity=4)
    n_islands = 0
    if len(free_sizes) > 1 and float(free_sizes[1:].max()) * cell_area >= 1.0:
        min_island = max(1, int(round(0.25 / cell_area)))
        drop_free = np.zeros(len(free_sizes), dtype=bool)
        for lbl in range(1, len(free_sizes)):
            if free_sizes[lbl] < min_island:
                drop_free[lbl] = True
        n_islands = int(drop_free.sum())
        if n_islands:
            out[drop_free[free_lab]] = UNKNOWN

    return out, {"specks": n_specks, "holes": n_holes, "fringe": n_fringe, "islands": n_islands}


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
    # How matrix was made, in words: the scan's up direction ("+y"), the scan axes that became map x and y
    # before the turn ("+x", "-z"), the turn about up in radians, and metres for one file unit.
    axes: dict = field(default_factory=dict)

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
    floor_min: int | None = None,
    level: bool = True,
    local_floor: bool = True,
    smooth: bool = True,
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
    del z

    # 4b. Smooth local floor tracking for large scans with non-planar vertical drift (e.g. ARKit loop drift).
    # Keeps fm.matrix exact (global rigid + plane) so saved-place alignment never shifts.
    local = local_floor_surface(xy, height) if (level and local_floor and floor is None) else None
    if local is None:
        top = float(np.percentile(_sample(height), 99.5))
        said("height", f"the cloud reaches {top:.2f} m above the floor")
        in_slice = (height >= z_min) & (height <= z_max)
        on_floor = np.abs(height) <= 0.07
    else:
        z0, z1, linfo = local
        has1 = np.isfinite(z1)
        d0 = height - z0
        d1 = np.where(has1, height - z1, np.nan)
        rel = np.where(has1 & (height >= z1 - 0.10), d1, d0)
        top = float(np.percentile(_sample(rel), 99.5))
        said("height", f"the cloud reaches {top:.2f} m above the local floor")
        overlap_note = f", {linfo['overlap']:,} overlap tiles" if linfo["overlap"] else ""
        said("drift", f"local floor tracked over {linfo['tiles']:,} tiles ({linfo['z_min']:+.2f} to {linfo['z_max']:+.2f} m{overlap_note})")
        on_floor = (np.abs(d0) <= 0.07) | (has1 & (np.abs(d1) <= 0.07))
        near_any_floor = (np.abs(d0) <= 0.09) | (has1 & (np.abs(d1) <= 0.09))
        in_slice = (((d0 >= z_min) & (d0 <= z_max)) | (has1 & (d1 >= z_min) & (d1 <= z_max))) & ~near_any_floor
        del z0, z1, has1, d0, d1, rel, near_any_floor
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
    grid[floors >= (min_points if floor_min is None else floor_min)] = FREE
    grid[walls >= min_points] = OCCUPIED

    cleaned_info = None
    if smooth:
        grid, cleaned_info = clean_grid(grid, walls, resolution, min_points=min_points)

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
    if cleaned_info and any(cleaned_info.values()):
        said(
            "cleaned",
            f"{cleaned_info['specks']} noise specks, {cleaned_info['holes']} floor pinholes, "
            f"{cleaned_info['fringe']} fringe cells, {cleaned_info['islands']} detached puddles",
        )
    said("origin", f"[{origin[0]:.3f}, {origin[1]:.3f}, 0]: the map's lower-left corner; map (0, 0) is the scan's own origin")
    axis_name = lambda a, sg: ("+" if sg > 0 else "-") + "xyz"[a]  # noqa: E731
    axes = {"up": up_name, "map_x": axis_name(ax, sx), "map_y": axis_name(ay, sy), "turn": turn, "scale": scale}
    return FloorMap(grid, resolution, origin, matrix, report, axes)


# --- the point cloud for the panel -------------------------------------------------------


@dataclass
class PointCloud:
    q: np.ndarray  # (count, 3) uint16: x, y, z in the map frame, value = lo + q / 65535 * (hi - lo) for each axis
    rgb: np.ndarray  # (count, 3) uint8
    lo: tuple[float, float, float]  # "min" in the JSON, metres
    hi: tuple[float, float, float]  # "max"
    voxel: float  # one point for each cube of this size, metres
    ceiling: float
    ranges: dict[str, int]  # where each range of points ends: coarse, medium, below_ceiling
    report: list[str] = field(default_factory=list)

    def xyz(self) -> np.ndarray:
        """The points in metres, as the viewer computes them."""
        lo, hi = np.array(self.lo), np.array(self.hi)
        return lo + self.q / 65535 * (hi - lo)


def _pack(columns: list[np.ndarray], size: float = 1.0) -> np.ndarray:
    """One whole number for each row's voxel of this size: the same number for the same voxel, and only then."""
    out = None
    for a in columns:
        i = np.floor(a / size).astype(np.int64)
        i -= i.min()
        if out is None:
            out = i
            continue
        width = int(i.max()) + 1
        if int(out.max()) > (2**62) // width:
            raise ScanError("the cloud has too many voxels to count: use a larger --cloud-voxel")
        out *= width
        out += i
    return out


def _one_for_each(group: np.ndarray, counts: np.ndarray, among: np.ndarray) -> np.ndarray:
    """From the points 'among' (indices), one for each value of group: the one made from the most scan points."""
    if len(among) == 0:
        return among
    order = among[np.lexsort((-counts[among], group[among]))]
    g = group[order]
    return order[np.concatenate([[True], g[1:] != g[:-1]])]


def build_cloud(
    points: np.ndarray,
    colours: np.ndarray | None,
    fm: FloorMap,
    *,
    voxel: float = 0.03,
    ceiling: float = 2.2,
    most: int = MOST_POINTS,
) -> PointCloud:
    """The scan as a small point cloud in the map's frame, in the order the panel draws it.

    The points go through fm.matrix, the same one the map was made with, so
    a point of the cloud is over its own cell of the map. What is outside
    the map's picture is left out. One point is kept for each voxel: the
    mean place and the mean colour of the scan points in it. The order is
    coarse to fine, so a viewer draws the start of the file and never sorts:
    one point for each 4-voxel cube, then the rest of one for each 2-voxel
    cube, then the rest under the ceiling, then the ceiling.
    """
    if not (voxel > 0 and most >= 1):
        raise ScanError("need cloud-voxel > 0")
    no_colours = colours is None
    h, w = fm.grid.shape
    x0, y0 = fm.origin[0], fm.origin[1]
    # An axis at a time: three columns instead of a second copy of the whole cloud.
    m = [points @ fm.matrix[k, :3] + fm.matrix[k, 3] for k in range(3)]
    inside = (m[0] >= x0) & (m[0] < x0 + w * fm.resolution) & (m[1] >= y0) & (m[1] < y0 + h * fm.resolution)
    outside = len(points) - int(inside.sum())
    if outside == len(points):
        raise ScanError("no point of the scan is inside the map")
    if outside:
        for k in range(3):  # one at a time: no second copy of all three
            m[k] = m[k][inside]
        colours = None if colours is None else colours[inside]
    del inside

    # One point for each voxel: sort the points by voxel, then each voxel is a run of them.
    # Too many voxels for the panel: larger ones, and say so.
    asked = voxel
    while True:
        key = _pack(m, voxel)
        order = np.argsort(key, kind="stable")
        key = key[order]
        starts = np.flatnonzero(np.concatenate([[True], key[1:] != key[:-1]]))
        del key
        n = len(starts)
        if n <= most:
            break
        # Surfaces: the count falls with the square of the voxel. A step of 5 % at least, so it ends.
        voxel = float(np.ceil(voxel * max(1.05, np.sqrt(n / most) * 1.02) * 1000) / 1000)
    counts = np.diff(np.append(starts, len(order)))
    xyz = np.stack([np.add.reduceat(a[order], starts) / counts for a in m], axis=1)
    cell = [np.floor(a[order[starts]] / voxel).astype(np.int64) for a in m]  # each voxel's place in the grid
    del m
    if colours is None:
        rgb = np.full((n, 3), GREY, dtype=np.uint8)
    else:
        # A channel at a time, as floats: summed as bytes they would wrap at 255.
        rgb = np.stack([np.rint(np.add.reduceat(colours[order, k].astype(np.float64), starts) / counts) for k in range(3)], axis=1).astype(np.uint8)
    del order

    # 16 bits for each axis, between bounds rounded outwards to a millimetre: 0.4 mm steps over 25 m.
    lo, hi = np.floor(xyz.min(axis=0) * 1000) / 1000, np.ceil(xyz.max(axis=0) * 1000) / 1000
    span = np.where(hi > lo, hi - lo, 1.0)
    q = np.clip(np.rint((xyz - lo) / span * 65535), 0, 65535).astype(np.uint16)
    # The ceiling is told by the height the viewer will read, so the file agrees with itself.
    above = lo[2] + q[:, 2] / 65535 * (hi[2] - lo[2]) >= ceiling

    rank = np.where(above, 3, 2)
    below = np.flatnonzero(~above)
    coarse = _one_for_each(_pack(cell, COARSE), counts, below)
    rank[coarse] = 0
    # A medium voxel that holds a coarse point has its one point already.
    medium_of = _pack(cell, MEDIUM)
    rest = below[rank[below] != 0]
    medium = _one_for_each(medium_of, counts, rest[~np.isin(medium_of[rest], medium_of[coarse])])
    rank[medium] = 1
    order = np.argsort(rank, kind="stable")
    ends = np.cumsum(np.bincount(rank, minlength=4))
    ranges = {"coarse": int(ends[0]), "medium": int(ends[1]), "below_ceiling": int(ends[2])}

    text = (
        f"{n:,} points, one for each {voxel:g} m voxel; the ranges end at {ranges['coarse']:,} (coarse, {voxel * COARSE:g} m), "
        f"{ranges['medium']:,} (medium, {voxel * MEDIUM:g} m), {ranges['below_ceiling']:,} (all under {ceiling:g} m), "
        f"then {n - ranges['below_ceiling']:,} at or above it"
    )
    if voxel != asked:
        text += f"; the voxel was grown from {asked:g} m to stay under {most:,} points"
    if outside:
        text += f"; {outside:,} scan points outside the map left out"
    if no_colours:
        text += f"; the file has no colours, every point is grey {GREY}"
    return PointCloud(q[order], rgb[order], tuple(lo.tolist()), tuple(hi.tolist()), voxel, ceiling, ranges, [f"{'cloud':<11}{text}"])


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


def axis_vector(name: str) -> np.ndarray:
    """"+x", "-z", ... -> the unit vector along that scan axis."""
    v = np.zeros(3)
    v["xyz".index(name[1])] = 1.0 if name[0] == "+" else -1.0
    return v


def place_lines(fm: FloorMap, app: AppScan) -> list[str]:
    """The medbot_place key: the map's frame is our app's place frame, and the transform to the map.

    The words (up, map_x, map_y, turn_deg) are checked here against the matrix the points really went
    through. A reader needs only the matrix.
    """
    a = fm.axes
    c, s = np.cos(a["turn"]), np.sin(a["turn"])
    rebuilt = np.array([[c, -s], [s, c]]) @ np.stack([axis_vector(a["map_x"]), axis_vector(a["map_y"])]) * a["scale"]
    if not np.allclose(rebuilt, fm.matrix[:2, :3], atol=1e-9) or not np.allclose(fm.matrix[2, :3] @ axis_vector(a["up"]), a["scale"], atol=0.01):
        raise ScanError("internal: the map's transform does not match its description")  # never expected; better no key than a wrong one
    q = json.dumps
    return [
        "# medbot_place: this map comes from a scan made with our phone app (phone/). Its x and y come from",
        "# the app's ARKit world frame by the matrix below. With saved_place true that is the saved place's",
        "# frame, the one the app's poses use after \"Load saved place\" (\"map\":\"relocalized\"), so medbot puts",
        "# the phone on the map with no click (docs/position.md). map_server and other readers ignore this key.",
        "#   up: the scan axis that is up. map_x, map_y: the scan axes that became map x and y before the",
        "#   turn of turn_deg about up (from +x toward +y). matrix: map [x, y, height, 1] = matrix @ [x, y, z, 1].",
        "medbot_place:",
        "  frame: arkit_world",
        f"  app: {q(app.source)}",
        f"  saved_place: {'null' if app.saved_place is None else str(app.saved_place).lower()}",
        f"  session: {q(app.session) if app.session else 'null'}",
        f"  place: {q(app.place) if app.place else 'null'}",
        f"  up: {q(a['up'])}",
        f"  map_x: {q(a['map_x'])}",
        f"  map_y: {q(a['map_y'])}",
        f"  turn_deg: {np.degrees(a['turn']):.6f}",
        f"  metres_per_unit: {a['scale']:g}",
        "  matrix:",
    ] + ["    - [" + ", ".join(f"{v:.9f}" for v in row) + "]" for row in fm.matrix]


def _yaml_line(key: str, value: str) -> str:
    """'key: value' as the YAML library writes it: quoted and escaped when the value needs it, on one line."""
    line = yaml.safe_dump({key: value}, default_flow_style=False, allow_unicode=False, width=2**31).rstrip("\n")
    if "\n" in line:  # a value with a line break: double quotes, where \n is an escape, keep it on one line
        line = yaml.safe_dump({key: value}, default_style='"', allow_unicode=False, width=2**31).rstrip("\n")
    return line


def _one_line(text: str) -> str:
    """text for a comment line: control characters (a new line would end the comment) written as escapes."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def yaml_text(fm: FloorMap, image: str, source: str = "", app: AppScan | None = None) -> str:
    num = lambda v: f"{v:.6f}".rstrip("0").rstrip(".") or "0"  # noqa: E731
    lines = [
        "# A floor map for ROS map_server and for medbot (uv run medbot --map <this file>).",
        f"# Made by scripts/scan-to-map.py{' from ' + _one_line(source) if source else ''}.",
        "# Black: something in the way. White: floor seen, nothing in the way. Grey: not seen.",
        "# origin is the lower-left corner of the picture, in metres. The frame is right-handed:",
        "# x to the right, y up the picture, z up from the floor.",
    ]
    lines += ["#   " + line for line in fm.report]
    lines += ["# From a point in the scan to the map: [x, y, height, 1] = M @ [scan x, scan y, scan z, 1], M ="]
    lines += ["#   [" + ", ".join(f"{v: .6f}" for v in row) + "]" for row in fm.matrix]
    lines += [
        _yaml_line("image", image),  # a file name can hold any character: written by the YAML library, quoted
        f"resolution: {num(fm.resolution)}",
        f"origin: [{num(fm.origin[0])}, {num(fm.origin[1])}, {num(fm.origin[2])}]",
        "negate: 0",
        f"occupied_thresh: {OCCUPIED_THRESH}",
        f"free_thresh: {FREE_THRESH}",
    ]
    if app is not None:
        lines += place_lines(fm, app)
    return "\n".join(lines) + "\n"


def write_map(fm: FloorMap, out: Path, source: str = "", app: AppScan | None = None) -> tuple[Path, Path]:
    """Write <out>.png and <out>.yaml. Returns the two paths."""
    out.parent.mkdir(parents=True, exist_ok=True)
    png, yml = out.with_name(out.name + ".png"), out.with_name(out.name + ".yaml")
    png.write_bytes(png_bytes(fm.grid))
    yml.write_text(yaml_text(fm, png.name, source, app))
    return png, yml


def write_cloud(pc: PointCloud, out: Path, source: str = "") -> tuple[Path, Path]:
    """Write <out>.cloud.json and <out>.points.bin (docs/panel/CONTRACTS.md, section 2). Returns the two paths."""
    out.parent.mkdir(parents=True, exist_ok=True)
    meta, points = out.with_name(out.name + ".cloud.json"), out.with_name(out.name + ".points.bin")
    with open(points, "wb") as f:  # no header: all the places, then all the colours
        f.write(pc.q.astype("<u2").tobytes())
        f.write(pc.rgb.tobytes())
    facts = {
        "schema": CLOUD_SCHEMA, "points": points.name, "count": len(pc.q), "min": list(pc.lo), "max": list(pc.hi),
        "voxel": pc.voxel, "ceiling_z": pc.ceiling, "ranges": pc.ranges, "source": source,
    }  # fmt: skip
    meta.write_text(json.dumps(facts) + "\n")
    return meta, points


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
    p.add_argument("--min-points", type=int, help="points a cell needs to count as seen (default 3; a floor cell of an app scan thinned coarser than 2 cm needs fewer, see floor_points)")
    p.add_argument("--no-level", action="store_true", help="do not correct a leaning or drifting floor")
    p.add_argument("--no-local-floor", action="store_true", help="disable local floor surface tracking (use only the global floor plane)")
    p.add_argument("--no-smooth", action="store_true", help="disable isolated speck, pinhole, and fringe cleaning")
    p.add_argument("--cloud", action="store_true", help="also write <out>.cloud.json and <out>.points.bin: the scan as a small coloured point cloud in the map's frame, for the 3D panel")
    p.add_argument("--cloud-voxel", type=float, default=0.03, help="with --cloud: keep one point for each cube of this many metres (default 0.03)")
    p.add_argument("--ceiling", type=float, default=2.2, help="with --cloud: points at or above this height, metres above the floor, go last, so the panel can leave the ceiling out (default 2.2)")
    a = p.parse_args(argv)
    pc = None
    try:
        cloud = read_cloud(a.scan, colours=a.cloud)
        print(f"{'file':<11}{a.scan.name}: {cloud.info}")
        app = app_scan(cloud.comments)
        if app is not None:
            where = {True: "the saved place's frame", False: "the frame of one session only, not a saved place", None: "saved_place not said"}[app.saved_place]
            print(f"{'from':<11}our phone app ({app.source}); session {app.session or 'none'}; {where}")
            if app.y_up_metres:  # the header says what the file is: no guessing
                header_up, header_units = a.up == "auto", a.units == "auto"
                a.up = "+y" if header_up else a.up
                a.units = "m" if header_units else a.units
        lo, hi = cloud.points.min(axis=0), cloud.points.max(axis=0)
        print(f"{'bounds':<11}" + ", ".join(f"{n} {l:.4g} to {h:.4g}" for n, l, h in zip("xyz", lo, hi)) + " (file units)")
        wall_min = 3 if a.min_points is None else a.min_points
        floor_min = floor_points(app.voxel if app else None, wall_min) if a.min_points is None else a.min_points
        fm = build_map(
            cloud.points, resolution=a.resolution, z_min=a.z_min, z_max=a.z_max, up=a.up, units=a.units,
            floor=a.floor, yaw=a.yaw, min_points=wall_min, floor_min=floor_min, level=not a.no_level,
            local_floor=not a.no_local_floor, smooth=not a.no_smooth,
        )  # fmt: skip
        if floor_min != wall_min:
            fm.report.append(f"{'seen':<11}a wall cell needs {wall_min} points, a floor cell {floor_min}: the scan keeps one point in each {app.voxel:g} m cube")
        if a.cloud:
            pc = build_cloud(cloud.points, cloud.colours, fm, voxel=a.cloud_voxel, ceiling=a.ceiling)
    except (ScanError, OSError) as e:
        print(f"scan-to-map: {e}", file=sys.stderr)
        return 1
    if app is not None and app.y_up_metres:  # say where a value came from: the header, not the person
        told = {"up axis": header_up, "units": header_units}
        fm.report = [line.replace("(given with --up)", "(from the scan's header)") if told["up axis"] and line.startswith("up axis") else
                     line.replace("(given with --units)", "(from the scan's header)") if told["units"] and line.startswith("units") else line
                     for line in fm.report]  # fmt: skip
    print("\n".join(fm.report + (pc.report if pc else [])))
    out = a.out or Path("maps") / a.scan.stem
    try:
        png, yml = write_map(fm, out, a.scan.name, app)
    except ScanError as e:
        print(f"scan-to-map: {e}", file=sys.stderr)
        return 1
    if app is not None:
        ax = fm.axes
        print(f"{'place':<11}map x is scan {ax['map_x']}, map y is scan {ax['map_y']}, then turned {np.degrees(ax['turn']):+.2f} deg; written as medbot_place in the YAML")
        if app.saved_place is not True:
            print(f"{'note':<11}not scanned in a saved place: medbot cannot place the phone by itself on this map. Save the place in the app before the export.")
        if ax["up"] != "+y" or ax["scale"] != 1.0:
            print(f"{'note':<11}up {ax['up']} and units {a.units} are not the app's (+y, m): medbot will not place the phone by itself on this map.")
    print(f"{'wrote':<11}{png} and {yml}")
    if pc:
        meta, points = write_cloud(pc, out, a.scan.name)
        print(f"{'wrote':<11}{meta} and {points} ({points.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
