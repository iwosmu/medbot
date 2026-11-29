#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26", "opencv-python-headless>=4.8"]
# ///
"""Read the building out of a LiDAR scan and write it down clean, for the 3D panel.

    uv run scripts/scan-to-map.py scans/room.ply                       # first the map: maps/room.yaml
    uv run scripts/scan-to-model.py scans/room.ply --map maps/room.yaml   # then maps/room.model.json
    uv run medbot --map maps/room.yaml                                  # the panel draws the model

A scan is ragged: every wall is a few centimetres of noise, every table a
blob. The panel's clean look does not draw the scan. It draws what this
script read out of it: straight walls with a thickness, the floor as
polygons with straight edges, and a few low boxes where things stand in the
way. A few kilobytes of JSON in the map's frame; the browser builds the
solids from it.

What comes from where:

    walls    from the scan. A wall is what stands as one upright surface from
             near the floor to above 2 m: higher than a person, a cabinet or
             an open door leaf. Lines are fitted to it, pieces of one wall
             are joined, corners are closed. A scan that does not reach
             that high (a phone held low) gets a lower wall top, measured
             from the scan; with nothing upright at all, no walls. The
             model then says why in "note", and the panel shows it.
    floor    from the map: every cell the map has seen, plus what floor and
             walls enclose, with the edges put straight.
    things   from the map too: the cells it calls "in the way" that are no
             wall, merged into boxes. Their height is the scan's, 1 m at most.

So the model agrees with the map the twin plans on: a box stands only where
the map blocks, the floor lies where the map has seen floor. The walls are
the one thing read anew, and --picture draws them over the map to compare.

How it works and what the file holds: docs/mapping.md, section 7.
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SCHEMA = "medbot.model/1"
UNSEEN, FLOOR, IN_THE_WAY = 0, 1, 2  # the map's cells, as medbot sorts them
PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1",
    "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}  # fmt: skip


class ModelError(Exception):
    """A file cannot be read, or no building can be read out of the scan."""


# --- the map: its matrix and its cells ---------------------------------------------------


@dataclass
class MapFile:
    """The map the model is made for. `cells` has row 0 at the lowest y: the picture turned upside down."""

    matrix: np.ndarray  # 4 x 4: [x, y, height, 1] = matrix @ [scan x, scan y, scan z, 1]
    origin: tuple[float, float]  # the map point of the lower-left corner
    resolution: float
    cells: np.ndarray  # (rows, columns) uint8: UNSEEN, FLOOR, IN_THE_WAY


def read_map(yaml_file: Path) -> MapFile:
    """The scan-to-map matrix from the YAML's comments, and the cells from the picture it names."""
    import cv2

    try:
        text = yaml_file.read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise ModelError(f"{yaml_file}: cannot read the map file: {e}") from None
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("#") and "From a point in the scan to the map" in line), None)
    rows = []
    for line in lines[start + 1 : start + 5] if start is not None else []:
        numbers = re.findall(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?", line)
        if line.startswith("#") and len(numbers) == 4:
            rows.append([float(n) for n in numbers])
    if len(rows) != 4:
        raise ModelError(f"{yaml_file}: no matrix in its comments. Make the map with scripts/scan-to-map.py: it writes the matrix from the scan to the map there")

    def value(key: str, default: str | None = None) -> str:
        m = re.search(rf"^{key}:\s*(.+?)\s*$", text, re.M)
        if not m and default is None:
            raise ModelError(f"{yaml_file}: no '{key}'")
        return m.group(1) if m else default

    try:
        res = float(value("resolution"))
        origin = [float(v) for v in value("origin").strip("[]").split(",")]
        negate, occupied, free = int(float(value("negate", "0"))), float(value("occupied_thresh", "0.65")), float(value("free_thresh", "0.196"))
    except ValueError as e:
        raise ModelError(f"{yaml_file}: cannot read the map's numbers: {e}") from None
    image = (yaml_file.parent / value("image").strip("'\"")).resolve()
    grey = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
    if grey is None:
        raise ModelError(f"{image}: cannot read the map's picture")
    # map_server's rule, as medbot reads it: how sure a cell is taken, from its grey.
    taken = grey / 255.0 if negate else (255 - grey) / 255.0
    cells = np.full(grey.shape, UNSEEN, np.uint8)
    cells[taken < free] = FLOOR
    cells[taken > occupied] = IN_THE_WAY
    return MapFile(np.array(rows), (origin[0], origin[1]), res, np.ascontiguousarray(cells[::-1]))


# --- reading the scan -------------------------------------------------------------------


def read_scan(path: Path) -> tuple[np.ndarray, np.ndarray | None, str]:
    """The points of a PLY file, (N, 3), and their normals when the file has them. ASCII or binary, either byte order."""
    try:
        f = open(path, "rb")
    except OSError as e:
        raise ModelError(f"{path}: {e.strerror}") from None
    with f:
        if f.readline().strip() != b"ply":
            raise ModelError(f"{path}: not a PLY file")
        fmt, elements = None, []
        while True:
            raw = f.readline()
            if not raw:
                raise ModelError(f"{path}: the PLY header has no end_header")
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
            raise ModelError(f"{path}: unknown PLY format {fmt!r}")
        if not elements or elements[0][0] != "vertex":
            raise ModelError(f"{path}: the vertices must be the file's first element")
        _, count, props = elements[0]
        names = [p for p, _ in props]
        if any(kind is None or kind not in PLY_TYPES for _, kind in props):
            raise ModelError(f"{path}: the vertices have a property this reader does not know")
        if not all(n in names for n in "xyz"):
            raise ModelError(f"{path}: the points have no x, y, z")
        has_normals = all(n in names for n in ("nx", "ny", "nz"))
        columns = ["x", "y", "z"] + (["nx", "ny", "nz"] if has_normals else [])
        if fmt == "ascii":
            data = np.loadtxt(f, dtype=np.float32, usecols=[names.index(n) for n in columns], max_rows=count, ndmin=2, comments=None) if count else np.empty((0, len(columns)), np.float32)
        else:
            order = "<" if fmt == "binary_little_endian" else ">"
            raw = np.fromfile(f, dtype=np.dtype([(p, order + PLY_TYPES[kind]) for p, kind in props]), count=count)
            data = np.stack([raw[n].astype(np.float32) for n in columns], axis=1) if len(raw) else np.empty((0, len(columns)), np.float32)
    if len(data) != count:
        raise ModelError(f"{path}: the file ends after {len(data):,} of {count:,} points")
    info = f"PLY {fmt.replace('_', ' ')}, {count:,} points" + ("" if has_normals else ", no normals: every point counts as upright")
    return data[:, :3], (data[:, 3:6] if has_normals else None), info


def to_map(matrix: np.ndarray, points: np.ndarray, normals: np.ndarray | None = None):
    """Points of the scan's frame, and their normals, in the map's frame."""
    turn = matrix[:3, :3]
    moved = points @ turn.T.astype(np.float32) + matrix[:3, 3].astype(np.float32)
    if normals is None:
        return moved, None
    # A normal goes through the inverse, transposed: it stays square to its surface when the matrix levels the floor.
    turned = normals @ np.linalg.inv(turn).astype(np.float32)
    return moved, turned / np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-12)


def local_floor_offset(
    points: np.ndarray,
    *,
    tile: float = 1.0,
    bin_size: float = 0.03,
    max_step: float = 0.09,
    max_drift: float = 1.2,
    min_deviation: float = 0.04,
) -> tuple[np.ndarray, dict] | None:
    """Per-point local floor height offset in the map frame for scans with non-planar vertical drift.

    Mirrors scan-to-map.py's geodesic floor surface tracker so walls, scan reach, and obstacle heights
    are measured relative to the local floor rather than a single drifted global plane. Returns
    (z_offset, info) or None when the floor is already flat within `min_deviation`.
    """
    z = points[:, 2].astype(np.float64, copy=False)
    keep = (z >= -max_drift) & (z <= max_drift)
    if int(keep.sum()) < 500:
        return None
    kx, ky, kz = points[keep, 0].astype(np.float64), points[keep, 1].astype(np.float64), z[keep]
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
    nbins = int(math.ceil((2 * max_drift) / bin_size)) + 1
    min_tile_pts = 15
    tile_peaks: dict[tuple[int, int], list[tuple[float, int]]] = {}
    for u, s, c in zip(uniq, starts, counts):
        if c < min_tile_pts:
            continue
        zs = kz_s[s : s + c]
        bi = np.clip(np.floor((zs - lo_z) / bin_size).astype(np.int32), 0, nbins - 1)
        h = np.bincount(bi, minlength=nbins)
        p = np.pad(h, 1)
        hs = p[:-2] + p[1:-1] + p[2:]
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
        x, y = points[:, 0].astype(np.float64), points[:, 1].astype(np.float64)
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
    if n_double > 0:
        z1 = _eval(filled1)
        z_local = np.where(np.isfinite(z1) & (z >= z1 - 0.10), z1, z0)
    else:
        z_local = z0
    return z_local.astype(np.float32), {"tiles": len(tile_sheets), "overlap": n_double, "z_min": z_min_f, "z_max": z_max_f}


# --- small geometry ------------------------------------------------------------------------


def cross(a, b) -> float:
    return a[0] * b[1] - a[1] * b[0]


def unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    return v / max(float(np.hypot(v[0], v[1])), 1e-12)


def meet(p, d, q, e):
    """Where the line through p along d meets the line through q along e; None when they run side by side."""
    k = cross(d, e)
    if abs(k) < 1e-9:
        return None
    t = cross(q - p, e) / k
    return p + t * d


@dataclass
class Face:
    """One straight piece of a wall's surface, as the scan saw it: from a to b."""

    a: np.ndarray
    b: np.ndarray
    tall: float = 1.0  # the share of it that goes on above `wall_top`: a cabinet's side has none
    top: float = 0.0  # metres: how high the scan has it, for a piece that is not tall

    @property
    def length(self) -> float:
        return float(np.hypot(*(self.b - self.a)))

    @property
    def along(self) -> np.ndarray:
        return unit(self.b - self.a)


@dataclass
class Wall:
    """A wall: its middle line from a to b, and how thick it is."""

    a: np.ndarray
    b: np.ndarray
    t: float
    h: float = 0.0  # metres; 0: as high as the ceiling
    joined: list[bool] = field(default_factory=lambda: [False, False])  # each end: it meets another wall

    @property
    def length(self) -> float:
        return float(np.hypot(*(self.b - self.a)))

    @property
    def along(self) -> np.ndarray:
        return unit(self.b - self.a)

    def corners(self) -> np.ndarray:
        """The footprint's four corners, in order around it."""
        side = np.array([-self.along[1], self.along[0]]) * self.t / 2
        return np.array([self.a + side, self.b + side, self.b - side, self.a - side])


# --- the scan, sorted into the map's cells -------------------------------------------------------


@dataclass
class Columns:
    """What stands over each cell of the map. Row 0 is the lowest y, as MapFile.cells."""

    upright: np.ndarray  # bool: one upright surface from a person's waist to their head
    tall: np.ndarray  # bool: and it goes on above `wall_top`
    x: np.ndarray  # where that surface is inside the cell: the mean of its points, metres
    y: np.ndarray
    header: np.ndarray  # bool: an upright surface up high only: over a door, over glass, over a cabinet
    top: np.ndarray  # metres: how high the scan reaches over the cell, under `head` (0 with nothing)
    ceiling: float  # metres: the ceiling's level


def sort_columns(
    points: np.ndarray, normals: np.ndarray | None, map_file: MapFile, *,
    wall_top: float = 2.0, waist: float = 0.9, covered: float = 0.8, step: float = 0.1, min_points: int = 2, head: float = 1.9,
) -> Columns:  # fmt: skip
    """Sort the points into the map's cells and into steps of height, and say for each cell what stands there."""
    import cv2

    rows, cols = map_file.cells.shape
    res, (ox, oy) = map_file.resolution, map_file.origin
    z = points[:, 2]
    ix = np.floor((points[:, 0] - ox) / res).astype(np.int32)
    iy = np.floor((points[:, 1] - oy) / res).astype(np.int32)
    inside = (ix >= 0) & (ix < cols) & (iy >= 0) & (iy < rows) & (z >= 0)
    # The ceiling: the fullest flat level above a door's height. A scan with none (a yard) gets a storey's height.
    high = z[z > wall_top]
    if len(high) > 1000:
        levels, edges = np.histogram(high, bins=np.arange(wall_top, max(float(high.max()), wall_top + 0.2) + 0.05, 0.05))
        ceiling = float(edges[int(np.argmax(levels))] + 0.025)
    else:
        ceiling = 2.6
    ceiling = max(ceiling, wall_top + 0.3)
    steps = int(math.ceil((ceiling + 0.3) / step))
    level = np.floor(z / step).astype(np.int32)
    inside &= level < steps
    # Only how upright a surface is, is taken from the normals. A floor, a table top and the ceiling are not walls.
    upright_point = inside if normals is None else inside & (np.abs(normals[:, 2]) < 0.35)
    cell = np.where(inside, iy * cols + ix, 0)

    def counted(which):
        return np.bincount(cell[which] * steps + level[which], minlength=rows * cols * steps).reshape(rows, cols, steps)

    stands = counted(upright_point) >= min_points
    anything = counted(inside) >= min_points
    at = (np.arange(steps) + 0.5) * step  # the middle of each step

    # Upright: nearly every step from the waist to the head has the surface. Not from the floor: a wall behind
    # a desk or a sofa is seen above it only. Looked at over the cell and the eight around it: a wall that leans
    # or bends by a few centimetres is in one cell lower down and in the next one higher up.
    around = np.stack([cv2.dilate(stands[:, :, k].astype(np.uint8), np.ones((3, 3), np.uint8)) for k in range(steps)], axis=2).astype(bool)
    body = (at > waist) & (at < head)
    upright = (around[:, :, body].mean(axis=2) >= covered) & (stands[:, :, body].mean(axis=2) >= 0.3)
    # Tall: it goes on above `wall_top`. People, cabinets and open door leaves end under it; walls do not.
    # Two steps of the next 0.8 m are enough: a phone held at the chest sees the top of a wall thinly. Not
    # higher than that: a beam under the ceiling over a cabinet does not make it a wall.
    above = (at > wall_top) & (at < min(wall_top + 0.8, ceiling - 0.15))
    goes_on = around[:, :, above].sum(axis=2) >= min(2, above.sum())
    # A wall behind shelves or a counter is seen from the chest up only: the half metre under `wall_top`
    # and on above it is a wall too. A door's header starts higher and is none.
    chest = (at > wall_top - 0.5) & (at < wall_top)
    upright |= (around[:, :, chest].mean(axis=2) >= covered) & (stands[:, :, chest].mean(axis=2) >= 0.3) & goes_on
    tall = upright & goes_on
    # A header: upright up high, under the ceiling, and nothing upright under it.
    over = (at > wall_top + 0.1) & (at < ceiling - 0.15)
    header = (stands[:, :, over].mean(axis=2) >= 0.6) & ~upright if over.sum() >= 2 else np.zeros_like(upright)

    # Where in its cell the surface is: finer than the cell, so a line fitted to it is true to a centimetre.
    of_wall = upright_point & (z > wall_top - 0.5) & (z < wall_top) & upright.ravel()[cell]
    n = np.maximum(np.bincount(cell[of_wall], minlength=rows * cols), 1)
    x = (np.bincount(cell[of_wall], weights=points[of_wall, 0], minlength=rows * cols) / n).reshape(rows, cols)
    y = (np.bincount(cell[of_wall], weights=points[of_wall, 1], minlength=rows * cols) / n).reshape(rows, cols)

    under = anything[:, :, at < head]
    top = np.where(under.any(axis=2), (under.shape[2] - np.argmax(under[:, :, ::-1], axis=2)) * step, 0.0)
    return Columns(upright, tall, x, y, header, top, ceiling)


# --- walls ----------------------------------------------------------------------------------------


def directions(x: np.ndarray, y: np.ndarray, res: float = 0.05, radius: float = 0.14, wider: float = 0.3) -> np.ndarray:
    """For each point, which way the points around it run: an angle from 0 to pi. NaN where they run no way (a blob, a lone point).

    The points are the upright cells' surfaces, one in each cell of `res`. The points within `radius` are
    looked at first. Where they run no way, those within `wider`: the two faces of a thin wall, 0.1 m apart,
    fill a band two or three cells wide, which is as wide as it is long in the small window.
    Box sums over the grid of cells, so a whole floor of upright cells takes a few milliseconds.
    """
    import cv2

    out = np.full(len(x), np.nan)
    if len(x) == 0:
        return out
    k_wide = max(1, int(round(wider / res)))
    cx, cy = float(np.mean(x)), float(np.mean(y))
    u, v = (x - cx).astype(np.float64), (y - cy).astype(np.float64)
    ix = np.floor((x - x.min()) / res).astype(np.int64) + k_wide
    iy = np.floor((y - y.min()) / res).astype(np.int64) + k_wide
    shape = (int(iy.max()) + k_wide + 1, int(ix.max()) + k_wide + 1)
    grids = []
    for values in (np.ones_like(u), u, v, u * u, v * v, u * v):
        g = np.zeros(shape, np.float64)
        np.add.at(g, (iy, ix), values)
        grids.append(g)

    def look(r: float) -> np.ndarray:
        k = max(1, int(round(r / res)))
        n, su, sv, suu, svv, suv = (cv2.boxFilter(g, -1, (2 * k + 1, 2 * k + 1), normalize=False, borderType=cv2.BORDER_CONSTANT)[iy, ix] for g in grids)
        n_ = np.maximum(n, 1)
        cxx, cyy, cxy = suu / n_ - (su / n_) ** 2, svv / n_ - (sv / n_) ** 2, suv / n_ - (su / n_) * (sv / n_)
        half, spread = (cxx + cyy) / 2, np.sqrt(((cxx - cyy) / 2) ** 2 + cxy**2)
        longer, wide = half + spread, half - spread
        # Longer than wide: a line goes through here. Its way is the long axis of the points' spread.
        line = (n >= 2.5) & (wide < 0.3 * longer) & (longer > 0)
        return np.where(line, (0.5 * np.arctan2(2 * cxy, cxx - cyy)) % math.pi, np.nan)

    out = look(radius)
    blank = np.isnan(out)
    if blank.any():
        out[blank] = look(wider)[blank]
    return out


def find_faces(
    x: np.ndarray, y: np.ndarray, tall: np.ndarray, top: np.ndarray, res: float, *,
    reach: float = 0.06, hole: float = 0.16, min_length: float = 0.3, min_oblique: float = 0.6, square: float = 2.5,
) -> tuple[list[Face], np.ndarray]:  # fmt: skip
    """Straight pieces through the upright surfaces' points: the longest line first, its points taken away, then the next.

    Returns the pieces, and for each point whether a piece took it.

    Each point votes for the lines through it that run as the points
    around it do (a Hough transform, one degree and 3 cm apart); the line
    with the most votes is fitted again to its own points, put square when
    it is within `square` degrees of the map's axes, and cut into pieces
    where more than `hole` metres are empty. A short line's direction is
    less sure (a bend, a thing against the wall): it is put square from
    farther off, and a piece that stays oblique must be `min_oblique`
    metres long.
    """
    faces: list[Face] = []
    reach = max(reach, 0.8 * res)
    way = directions(x, y, res)
    alive = ~np.isnan(way)
    taken = np.zeros(len(x), bool)
    if not alive.any():
        return faces, taken
    span = float(np.hypot(np.abs(x).max(), np.abs(y).max())) + 1
    bins = int(2 * span / 0.03) + 2
    few = max(3, int(min_length / res * 0.6))
    turned = lambda a, b: np.abs((a - b + math.pi / 2) % math.pi - math.pi / 2)  # noqa: E731  between two lines' angles
    # A line's angle here is its normal's: 0 to 180 degrees. A point votes for 8 degrees to each side of its own.
    offsets = np.arange(-8, 9)
    normal_deg = np.round(np.degrees(np.nan_to_num(way)) + 90).astype(int)
    while alive.sum() >= few:
        idx = np.flatnonzero(alive)
        k = (normal_deg[idx, None] + offsets) % 180
        rho = np.floor((x[idx, None] * np.cos(np.radians(k)) + y[idx, None] * np.sin(np.radians(k)) + span) / 0.03).astype(np.int64)
        votes = np.bincount((rho + k * bins).ravel(), minlength=180 * bins).reshape(180, bins)
        votes = votes + np.roll(votes, 1, axis=1) + np.roll(votes, -1, axis=1)  # a line between two bins is not lost
        k, r = np.unravel_index(int(np.argmax(votes)), votes.shape)
        if votes[k, r] < few:
            break
        normal, offset = np.array([math.cos(math.radians(k)), math.sin(math.radians(k))]), (r + 0.5) * 0.03 - span
        along = np.array([-normal[1], normal[0]])
        near = np.flatnonzero(alive & (np.abs(x * normal[0] + y * normal[1] - offset) < reach + 0.03) & (turned(way, math.atan2(along[1], along[0])) < math.radians(15)))
        if len(near) < 2:
            alive[np.abs(x * normal[0] + y * normal[1] - offset) < reach + 0.03] = False
            continue
        # The line crosses the whole map and may pass through another wall far off. Only the fullest stretch of
        # it is looked at now: the others get their own turn, and their own fit.
        s = x[near] * along[0] + y[near] * along[1]
        order = np.argsort(s)
        near, s = near[order], s[order]
        stretch = max(np.split(np.arange(len(s)), np.flatnonzero(np.diff(s) > 0.5) + 1), key=len)
        near, s = near[stretch], s[stretch]
        # Fitted again to its own points: the direction in which they spread most.
        pts = np.stack([x[near], y[near]], axis=1)
        _, _, axes = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)
        along = axes[0] if len(near) > 2 else along
        extent = float(np.ptp(pts @ along))
        oblique = True
        for axis in (np.array([1.0, 0.0]), np.array([0.0, 1.0])):
            # Over 2 m the direction is sure to a degree or two; over a metre, to ten.
            if abs(cross(along, axis)) < math.sin(math.radians(min(12.0, square * max(1.0, 2.0 / max(extent, 0.1)) ** 2))):
                along, oblique = axis, False  # the map's matrix has put the walls square: a wall this close to an axis is on it
        normal = np.array([-along[1], along[0]])
        offset = float(np.median(pts @ normal))
        s = x * along[0] + y * along[1]
        middle = float(np.median(pts @ along))
        on = alive & (np.abs(x * normal[0] + y * normal[1] - offset) < reach) & (turned(way, math.atan2(along[1], along[0])) < math.radians(15))
        on &= np.abs(s - middle) < extent / 2 + 0.5
        idx = np.flatnonzero(on)
        s = s[idx]
        order = np.argsort(s)
        idx, s = idx[order], s[order]
        kept = False
        for piece in np.split(np.arange(len(s)), np.flatnonzero(np.diff(s) > hole) + 1):
            if len(piece) == 0:
                continue
            # A cell's mean is in its middle: the surface goes on for half a cell at each end.
            s0, s1 = s[piece[0]] - res / 2, s[piece[-1]] + res / 2
            if s1 - s0 >= (min_oblique if oblique else min_length) and len(piece) >= 0.6 * (s1 - s0) / res:
                faces.append(Face(along * s0 + normal * offset, along * s1 + normal * offset, float(tall[idx[piece]].mean()), float(np.median(top[idx[piece]]))))
                alive[idx[piece]] = False
                taken[idx[piece]] = True
                kept = True
        if not kept:
            alive[near] = False  # nothing straight here: these points are done
    return faces, taken


def sample(grid: np.ndarray, map_file: MapFile, pts: np.ndarray, fill=False) -> np.ndarray:
    """The grid's value under each map point; `fill` outside the map."""
    c = np.floor((pts[:, 0] - map_file.origin[0]) / map_file.resolution).astype(int)
    r = np.floor((pts[:, 1] - map_file.origin[1]) / map_file.resolution).astype(int)
    ok = (c >= 0) & (c < grid.shape[1]) & (r >= 0) & (r < grid.shape[0])
    out = np.full(len(pts), fill, grid.dtype)
    out[ok] = grid[r[ok], c[ok]]
    return out


def floor_beside(f: Face, map_file: MapFile) -> tuple[float, float]:
    """How much of a face has the map's floor beside it, on its left and on its right: looked for 10 to 30 cm off it."""
    d, side = f.along, np.array([-f.along[1], f.along[0]])
    at = np.arange(map_file.resolution / 2, f.length, map_file.resolution)
    seen = []
    for sign in (1, -1):
        hits = np.zeros(len(at), bool)
        for off in (0.1, 0.2, 0.3):
            hits |= sample(map_file.cells, map_file, f.a + at[:, None] * d + sign * off * side, UNSEEN) == FLOOR
        seen.append(float(hits.mean()) if len(at) else 0.0)
    return seen[0], seen[1]


def join_faces(faces: list[Face], columns: Columns, map_file: MapFile, *, opening: float = 0.7, apart: float = 0.08, tall: float = 0.5, screen: float = 1.0, cupboards: float = 1.5, hidden: float = 2.0) -> list[Face]:
    """Pieces of one wall become one face. A hole stays open when it is `opening` metres wide or more.

    A wide hole is closed all the same where the map has no floor in it
    and the scan has the wall up high (a header), or the hole is under
    `hidden` metres and the map has something standing in it. There
    something stood in front of the wall. A door has floor in it.

    Then what is tall is a wall. A run of pieces of which less than
    `tall` goes on above the wall's height is something else. With floor
    on both of its sides and `screen` metres long it is a screen standing
    in the room; `cupboards` metres long it is a row of cupboards, or a
    wall of which the scan has the lower part only. Both are kept as walls
    of their own height. Anything shorter is a cabinet's side or an open
    door's leaf, and no wall. A low piece in line with a wall and beside
    it (a closed door) stays with it.
    """
    res = map_file.resolution
    faces = sorted(faces, key=lambda f: -f.length)
    lines: list[list[Face]] = []  # each: the pieces on one line, the longest first
    for f in faces:
        for line in lines:
            lead = line[0]
            d = lead.along
            if abs(cross(d, f.along)) > math.sin(math.radians(4)):
                continue
            if max(abs(cross(d, f.a - lead.a)), abs(cross(d, f.b - lead.a))) > apart:
                continue
            # On the same line. But a piece far away along it is another wall that happens to line up.
            s = sorted([(f.a - lead.a) @ d, (f.b - lead.a) @ d])
            ends = [v for g in line for v in ((g.a - lead.a) @ d, (g.b - lead.a) @ d)]
            if s[0] - max(ends) > 6 or min(ends) - s[1] > 6:
                continue
            line.append(f)
            break
        else:
            lines.append([f])

    joined: list[Face] = []
    for line in lines:
        lead = line[0]
        d, origin = lead.along, lead.a
        spans = sorted([*sorted([(g.a - origin) @ d, (g.b - origin) @ d]), g.length, g.tall * g.length, g.top * g.length] for g in line)
        merged = [list(spans[0])]  # each: from, to, the pieces' length, how much of that is tall, and their heights summed over it
        for s0, s1, length, high, tops in spans[1:]:
            gap = s0 - merged[-1][1]
            close = gap < opening
            if not close:
                # Sampled along the hole, half a cell apart, a cell to each side of the line too.
                at = np.arange(merged[-1][1] + res / 2, s0, res / 2)
                side = np.array([-d[1], d[0]])
                over = np.zeros(len(at), bool)
                floor = np.zeros(len(at), bool)
                thing = np.zeros(len(at), bool)
                for off in (-res, 0.0, res):
                    pts = origin + at[:, None] * d + off * side
                    over |= sample(columns.header, map_file, pts)
                    floor |= sample(map_file.cells, map_file, pts, UNSEEN) == FLOOR
                    thing |= sample(map_file.cells, map_file, pts, UNSEEN) == IN_THE_WAY
                close = floor.mean() <= 0.2 and (over.mean() >= 0.7 or (gap <= hidden and thing.mean() >= 0.3))
            if close:
                merged[-1] = [merged[-1][0], max(merged[-1][1], s1), merged[-1][2] + length, merged[-1][3] + high, merged[-1][4] + tops]
            else:
                merged.append([s0, s1, length, high, tops])
        for s0, s1, length, high, tops in merged:
            if high >= tall * length:
                joined.append(Face(origin + d * s0, origin + d * s1, 1.0))
                continue
            low = Face(origin + d * s0, origin + d * s1, 0.0, tops / length)
            if low.length >= cupboards or (low.length >= screen and min(floor_beside(low, map_file)) >= 0.3):
                joined.append(low)
    return joined


def thicken(faces: list[Face], map_file: MapFile, *, thickness: float = 0.1, thickest: float = 0.45, thin: float = 0.06) -> list[Wall]:
    """Faces become walls with a body.

    Two faces side by side, back to back, are the two sides of one wall:
    its thickness is what lies between them. A face alone gets `thickness`,
    behind it: away from the side the scan saw it from, which is the side
    where the map has floor. The seen face stays where the scan has it.
    """
    faces = sorted(faces, key=lambda f: -f.length)
    used = [False] * len(faces)
    walls: list[Wall] = []
    for i, f in enumerate(faces):
        if used[i]:
            continue
        used[i] = True
        d, side = f.along, np.array([-f.along[1], f.along[0]])
        if f.tall < 0.5:
            # A screen: thin, as high as the scan has it, where the scan has it.
            walls.append(Wall(f.a, f.b, thin, round(f.top / 0.05) * 0.05))
            continue
        partner = None
        for j in range(i + 1, len(faces)):
            g = faces[j]
            if used[j] or g.tall < 0.5 or abs(cross(d, g.along)) > math.sin(math.radians(4)):
                continue
            off = ((g.a + g.b) / 2 - f.a) @ side
            if not 0.07 <= abs(off) <= thickest:
                continue
            s = sorted([(g.a - f.a) @ d, (g.b - f.a) @ d])
            overlap = min(s[1], f.length) - max(s[0], 0.0)
            if overlap >= 0.6 * f.length or (overlap >= 0.8 * g.length and g.length >= 0.5 * f.length):
                partner = (j, off, s)
                break
        if partner:
            j, off, s = partner
            used[j] = True
            s0, s1 = min(0.0, s[0]), max(f.length, s[1])
            mid = f.a + side * off / 2
            walls.append(Wall(mid + d * s0, mid + d * s1, abs(off)))
            continue
        seen = floor_beside(f, map_file)
        if seen[0] > 2 * seen[1] + 0.1:
            shift = -thickness / 2
        elif seen[1] > 2 * seen[0] + 0.1:
            shift = thickness / 2
        else:
            shift = 0.0  # seen from both sides, or from neither: the face is the wall's middle
        walls.append(Wall(f.a + side * shift, f.b + side * shift, thickness))
    return walls


def drop_doubles(walls: list[Wall], *, covered: float = 0.8) -> list[Wall]:
    """A wall that lies inside a longer one is a face of it that found no partner: it is dropped.

    Inside: within 4 degrees of the same way, its middle line within the two walls' half thicknesses of
    the other's (they overlap), and `covered` of its length alongside the other. Two faces of a thin wall
    can be cut into pieces of different lengths: only one of them pairs, the others are left over.
    """
    walls = sorted(walls, key=lambda w: -w.length)
    kept: list[Wall] = []
    for w in walls:
        double = False
        for o in kept:
            if (o.h > 0) != (w.h > 0) or abs(cross(o.along, w.along)) > math.sin(math.radians(4)):
                continue
            off = abs(cross(o.along, (w.a + w.b) / 2 - o.a))
            if off > (o.t + w.t) / 2 + 0.05:  # touching or overlapping: two faces of one wall, 0.1 m apart or so
                continue
            s = sorted([(w.a - o.a) @ o.along, (w.b - o.a) @ o.along])
            if min(s[1], o.length) - max(s[0], 0.0) >= covered * w.length:
                double = True
                break
        if not double:
            kept.append(w)
    return kept


def close_corners(walls: list[Wall], *, reach: float = 0.4, fragment: float = 0.6) -> list[Wall]:
    """Wall ends that nearly meet another wall are made to meet it; short pieces that meet nothing are dropped.

    At a corner of two ends both go on to the far side of the other, so the
    corner is whole. An end that runs into the middle of another wall stops
    at that wall's middle line.
    """
    moves = []
    for i, w in enumerate(walls):
        for end in (0, 1):
            tip = w.b if end else w.a
            out = w.along if end else -w.along
            best = None
            for j, o in enumerate(walls):
                if i == j or abs(cross(w.along, o.along)) < math.sin(math.radians(20)):
                    continue
                p = meet(tip, out, o.a, o.along)
                if p is None:
                    continue
                run = (p - tip) @ out  # how far the end must go on (or back) to be on the other's line
                s = (p - o.a) @ o.along
                if abs(run) > reach + o.t / 2 or s < -reach - w.t / 2 or s > o.length + reach + w.t / 2:
                    continue
                if best is None or abs(run) < abs(best[0]):
                    # The other's end is as near: a corner of two ends. Else this end runs into the other's side.
                    corner = s < w.t / 2 + reach or s > o.length - w.t / 2 - reach
                    best = (run, p + out * (o.t / 2 if corner else 0.0))
            if best:
                moves.append((i, end, best[1]))
    for i, end, p in moves:
        if end:
            walls[i].b = p
        else:
            walls[i].a = p
        walls[i].joined[end] = True
    return [w for w in walls if w.length >= fragment or (any(w.joined) and w.length >= 0.2)]


def find_posts(columns: Columns, taken: np.ndarray, walls: list[Wall], map_file: MapFile, *, widest: float = 0.6) -> list[Wall]:
    """Columns and posts: small tall blobs that no straight piece took, away from every wall. Each a short, thick wall."""
    import cv2

    res, (ox, oy) = map_file.resolution, map_file.origin
    rows, cols = np.nonzero(columns.upright)
    left = np.zeros(columns.upright.shape, np.uint8)
    left[rows[~taken], cols[~taken]] = columns.tall[rows[~taken], cols[~taken]]
    band_k = 2 * max(1, int(round(0.15 / res))) + 1
    body = cv2.dilate(draw_walls(walls, map_file), np.ones((band_k, band_k), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(left, connectivity=8)
    posts = []
    for label in range(1, count):
        c, r, w, h, area = stats[label]
        if area < 3 or max(w, h) * res > widest or body[labels == label].any():
            continue
        y = oy + (r + h / 2) * res
        posts.append(Wall(np.array([ox + c * res, y]), np.array([ox + (c + w) * res, y]), h * res))
    return posts


# --- the floor ------------------------------------------------------------------------------------


def draw_walls(walls: list[Wall], map_file: MapFile, scale: int = 1) -> np.ndarray:
    """The walls' footprints as a picture of the map's cells (row 0 the lowest y), `scale` pixels for each cell."""
    import cv2

    rows, cols = map_file.cells.shape
    out = np.zeros((rows * scale, cols * scale), np.uint8)
    k = scale / map_file.resolution
    for w in walls:
        q = (w.corners() - map_file.origin) * k
        cv2.fillPoly(out, [np.round(q - 0.5).astype(np.int32)], 1)
    return out


def straighten(ring: np.ndarray, walls: list[Wall], *, near: float = 0.3, axis_deg: float = 10.0) -> np.ndarray:
    """A ring of the floor's edge with its sides put straight.

    A side that runs along a wall goes onto the wall's middle line, so the
    floor ends under the wall and no strip of it shows on either side. Any
    other long side that is nearly along an axis of the map is put along
    it. Then each corner is where its two sides meet.
    """
    n = len(ring)
    lines = []  # for each side: a point on its line, its direction, and whether it was moved
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        length = float(np.hypot(*(b - a)))
        d = (b - a) / max(length, 1e-9)
        best = None
        for w in walls:
            e = w.along
            if abs(cross(d, e)) > math.sin(math.radians(15)):
                continue
            da, db = cross(e, a - w.a), cross(e, b - w.a)
            if max(abs(da), abs(db)) > near + w.t / 2:
                continue
            s = sorted([(a - w.a) @ e, (b - w.a) @ e])
            if min(s[1], w.length) - max(s[0], 0.0) < 0.5 * min(length, w.length):
                continue
            score = abs(da) + abs(db)
            if best is None or score < best[0]:
                best = (score, w.a, e if d @ e > 0 else -e)
        if best:
            lines.append((best[1], best[2], True))
            continue
        mid = (a + b) / 2
        for axis in (np.array([1.0, 0.0]), np.array([0.0, 1.0])):
            if length > 0.5 and abs(cross(d, axis)) < math.sin(math.radians(axis_deg)):
                lines.append((mid, axis if d @ axis > 0 else -axis, True))
                break
        else:
            lines.append((a, d, False))
    out = []
    for i in range(n):
        (p, d, _), (q, e, _) = lines[i - 1], lines[i]
        v = ring[i]
        x = meet(p, d, q, e) if abs(cross(d, e)) > math.sin(math.radians(12)) else None
        if x is not None and np.hypot(*(x - v)) < 0.8:
            out.append(x)
        else:
            # Side by side, or meeting far away: the corner's own place on each of the two lines.
            out.append(p + d * ((v - p) @ d))
            out.append(q + e * ((v - q) @ e))
    # Twice the same point, or a point on a straight side, says nothing.
    tidy = []
    for v in out:
        if not tidy or np.hypot(*(v - tidy[-1])) > 0.02:
            tidy.append(v)
    if len(tidy) > 1 and np.hypot(*(tidy[0] - tidy[-1])) <= 0.02:
        tidy.pop()
    changed = True
    while changed and len(tidy) > 3:
        changed = False
        for i in range(len(tidy)):
            a, v, b = tidy[i - 1], tidy[i], tidy[(i + 1) % len(tidy)]
            if abs(cross(v - a, b - v)) < 0.01 * max(np.hypot(*(v - a)) * np.hypot(*(b - v)), 1e-9) + 1e-6:
                tidy.pop(i)
                changed = True
                break
    return np.array(tidy)


def ring_area(ring: np.ndarray) -> float:
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def find_floor(walls: list[Wall], map_file: MapFile, *, fill: float = 0.3, hair: float = 0.15, smallest: float = 1.0, bend: float = 0.12, max_pocket: float = 6.0) -> list[dict]:
    """The floor as polygons with holes: what the map has seen, and small enclosed pockets (under furniture)."""
    import cv2

    res = map_file.resolution
    seen = (map_file.cells != UNSEEN).astype(np.uint8)
    box = lambda metres: np.ones((2 * int(round(metres / res)) + 1,) * 2, np.uint8)  # noqa: E731
    # Small unseen patches (under a table, behind a chair) are floor too.
    area = cv2.morphologyEx(seen, cv2.MORPH_CLOSE, box(fill))
    body = draw_walls(walls, map_file)
    # Small enclosed pockets (under cabinets, desks, columns) are floor; large voids (courtyards, unvisited rooms) stay holes.
    outside = (1 - (area | body)).astype(np.uint8)
    padded = cv2.copyMakeBorder(outside, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    cv2.floodFill(padded, None, (0, 0), 2)
    enclosed = (padded[1:-1, 1:-1] == 1).astype(np.uint8)
    pockets, labels, stats, _ = cv2.connectedComponentsWithStats(enclosed, connectivity=4)
    for label in range(1, pockets):
        if stats[label, cv2.CC_STAT_AREA] * res * res <= max_pocket:
            area[labels == label] = 1
    # The floor goes on under a wall beside it, to the wall's middle and past it: the wall's body hides where it ends.
    area |= body & cv2.dilate(area, box(2 * res))
    # Hair-thin spikes (a ray through a gap) are cut off.
    area = cv2.morphologyEx(area, cv2.MORPH_OPEN, box(hair))

    # Traced four times finer, so the trace runs on the cells' edges and not through their middles.
    fine = cv2.resize(area, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)
    contours, tree = cv2.findContours(fine, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    to_map_xy = lambda c: (c.reshape(-1, 2) + 0.5) * (res / 4) + np.array(map_file.origin)  # noqa: E731
    floors: list[dict] = []
    owner: dict[int, dict] = {}
    for i, c in enumerate(contours):
        outer = tree[0][i][3] < 0
        if abs(cv2.contourArea(c)) * (res / 4) ** 2 < (smallest if outer else smallest / 2):
            continue
        ring = to_map_xy(cv2.approxPolyDP(c, bend / (res / 4), True))
        if len(ring) < 3:
            continue
        ring = straighten(ring, walls)
        if len(ring) < 3 or abs(ring_area(ring)) < 0.2:
            continue
        if ring_area(ring) < 0:
            ring = ring[::-1]  # counter-clockwise, seen from above
        if outer:
            owner[i] = {"outline": ring, "holes": []}
            floors.append(owner[i])
        elif tree[0][i][3] in owner:
            owner[tree[0][i][3]]["holes"].append(ring[::-1])
    return floors


# --- things ---------------------------------------------------------------------------------------


def trace(mask: np.ndarray) -> list[dict]:
    """The outlines of a picture's set cells, along the cells' edges: [{"outline": ring, "holes": [ring, …]}, …].

    Corners are (column, row) of the grid's lines. An outline runs
    counter-clockwise, a hole clockwise. Two cells that touch at a corner
    only are two outlines.
    """
    m = np.pad(mask.astype(bool), 1)
    nxt: dict[tuple, list[tuple]] = {}
    rr, cc = np.nonzero(m)
    for r, c in zip(rr - 1, cc - 1):
        # Each side with nothing beyond it, walked with the cell on the left.
        if not m[r, c + 1]:
            nxt.setdefault((c, r), []).append((c + 1, r))
        if not m[r + 1, c + 2]:
            nxt.setdefault((c + 1, r), []).append((c + 1, r + 1))
        if not m[r + 2, c + 1]:
            nxt.setdefault((c + 1, r + 1), []).append((c, r + 1))
        if not m[r + 1, c]:
            nxt.setdefault((c, r + 1), []).append((c, r))
    rings = []
    while nxt:
        start = next(iter(nxt))
        ring, at, came = [start], start, None
        while True:
            options = nxt[at]
            if len(options) > 1 and came is not None:
                # Two ways on, where two cells touch at a corner: the left turn stays with this cell.
                turn = lambda to: cross((at[0] - came[0], at[1] - came[1]), (to[0] - at[0], to[1] - at[1]))  # noqa: E731
                to = max(options, key=turn)
            else:
                to = options[0]
            options.remove(to)
            if not options:
                del nxt[at]
            came, at = at, to
            if at == start:
                break
            ring.append(at)
        pts = np.array(ring, float)
        # Only the corners: a point between two sides that run the same way says nothing.
        before, after = np.roll(pts, 1, axis=0), np.roll(pts, -1, axis=0)
        turns = (pts - before)[:, 0] * (after - pts)[:, 1] - (pts - before)[:, 1] * (after - pts)[:, 0]
        rings.append(pts[np.abs(turns) > 1e-9])
    outer = [{"outline": r, "holes": []} for r in rings if ring_area(r) > 0]
    for hole in (r for r in rings if ring_area(r) < 0):
        x, y = hole[0] + (hole[1] - hole[0]) * 0.5  # a point on its side; the cell outside the hole's ring is set
        for o in sorted(outer, key=lambda o: ring_area(o["outline"])):
            if inside_ring(o["outline"], x, y):
                o["holes"].append(hole)
                break
    return outer


def inside_ring(ring: np.ndarray, x: float, y: float) -> bool:
    """Is the point inside the ring, or on its edge."""
    a, b = ring, np.roll(ring, -1, axis=0)
    on = (np.abs((b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (b[:, 1] - a[:, 1]) * (x - a[:, 0])) < 1e-9) & (np.minimum(a[:, 0], b[:, 0]) <= x) & (x <= np.maximum(a[:, 0], b[:, 0])) & (np.minimum(a[:, 1], b[:, 1]) <= y) & (y <= np.maximum(a[:, 1], b[:, 1]))  # fmt: skip
    if on.any():
        return True
    crosses = ((a[:, 1] > y) != (b[:, 1] > y)) & (x < a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / np.where(b[:, 1] == a[:, 1], 1, b[:, 1] - a[:, 1]))
    return bool(crosses.sum() % 2)


def find_things(
    walls: list[Wall], columns: Columns, map_file: MapFile, *,
    merge: float = 0.2, coarse: int | None = None, speck: float = 0.05, cap: float = 1.0, robot: float = 0.4, inside: float = 4.0,
) -> list[dict]:  # fmt: skip
    """What stands in the way and is no wall, as low solids with squared-off outlines and one height each.

    The footprints are the map's own "in the way" cells: a solid stands
    only where the twin may not walk. Cells closer than twice `merge` grow
    together, but never over floor where the robot fits (its radius is
    `robot`); a pocket the scan never saw, with things around it, is the
    inside of one (up to `inside` square metres); the outline is drawn on
    a grid of `coarse` cells (0.25 m by default), with its small notches filled and its small
    bumps taken off; blobs under `speck` square metres are dropped. A solid has one height: what
    the scan has there, to 10 cm, `cap` at most. A blob in which the scan saw nothing standing is no thing.
    """
    import cv2

    res, (ox, oy) = map_file.resolution, map_file.origin
    if coarse is None:
        coarse = max(1, int(round(0.25 / res)))
    body = draw_walls(walls, map_file)
    # The map's cells within 15 cm of a wall are that wall's own: a wall is a few centimetres of noise in the map.
    band_k = 2 * max(1, int(round(0.15 / res))) + 1
    band = cv2.dilate(body, np.ones((band_k, band_k), np.uint8))
    blocked = ((map_file.cells == IN_THE_WAY) & (band == 0)).astype(np.uint8)
    # Where the robot's whole circle is on floor: the twin's rule (docs/panel/CONTRACTS.md §4). Nothing is drawn there.
    fits = cv2.distanceTransform((map_file.cells == FLOOR).astype(np.uint8), cv2.DIST_L2, 5) * res >= robot
    k = 2 * int(round(merge / res)) + 1
    grown = cv2.morphologyEx(blocked, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)) & ~fits & (band == 0)
    # The inside of a cabinet was never seen. A pocket of unseen cells that the edge of the picture does not
    # reach, with things or walls around most of it, is the inside of a thing. (With floor around it, it is
    # floor nobody saw: under a low box, behind a chair.)
    unseen = ((map_file.cells == UNSEEN) & (body == 0)).astype(np.uint8)
    reached = cv2.copyMakeBorder(unseen, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    cv2.floodFill(reached, None, (0, 0), 2)
    pockets, which, stats, _ = cv2.connectedComponentsWithStats(((reached[1:-1, 1:-1] == 1) & (unseen == 1)).astype(np.uint8), connectivity=4)
    solid = (map_file.cells == IN_THE_WAY) | (body == 1)
    for label in range(1, pockets):
        c, r, w, h, area = stats[label]
        if area * res * res > inside:
            continue
        r0, c0 = max(r - 1, 0), max(c - 1, 0)
        pocket = which[r0 : r + h + 1, c0 : c + w + 1] == label
        rim = cv2.dilate(pocket.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool) & ~pocket
        if solid[r0 : r + h + 1, c0 : c + w + 1][rim].mean() >= 0.5:
            grown[r0 : r + h + 1, c0 : c + w + 1] |= pocket
    # A thing beside a wall goes on to the wall, so no crack shows between them.
    core = grown.copy()
    snap_k = 2 * max(1, int(round(0.20 / res))) + 1
    grown |= cv2.dilate(grown, np.ones((snap_k, snap_k), np.uint8)) & band & ~fits
    # On a coarser grid, so the outline has few, long sides. A coarse cell is set when a sixth of it is:
    # a rail or a cabinet's face one cell thin still sets the coarse cells it runs through.
    rows, cols = grown.shape
    R, C = -(-rows // coarse), -(-cols // coarse)
    padded = lambda g: np.pad(g, ((0, R * coarse - rows), (0, C * coarse - cols)))  # noqa: E731
    blocks = lambda g: padded(g).reshape(R, coarse, C, coarse)  # noqa: E731
    free = blocks(fits).any(axis=(1, 3))
    big = (blocks(grown).mean(axis=(1, 3)) >= 1 / 6) & ~free
    # Calmer outlines: a notch one coarse cell wide is filled, a bump one cell wide on a larger body is taken
    # off. Twice. A thing that is one or two cells in all (a person, a post) is no bump: it stays.
    beside = lambda g: [np.pad(g, 1)[1 + dr : 1 + dr + R, 1 + dc : 1 + dc + C] for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1))]  # noqa: E731
    for _ in range(2):
        around = sum(n.astype(int) for n in beside(big))
        bump = big & (around == 1) & (np.max(beside(around * big), axis=0) >= 3)
        big = ((big & ~bump) | (around >= 3)) & ~free
    count, labels = cv2.connectedComponents(big.astype(np.uint8), connectivity=4)
    tops = np.where(blocked.astype(bool), columns.top, 0.0)
    things = []
    for label in range(1, count):
        blob = labels == label
        if blob.sum() * (coarse * res) ** 2 < speck:
            continue
        # Back on the map's own cells, to stop at walls: a coarse cell that lies across a wall would show on
        # its far side. Only the parts with the thing's own cells in them stay; they go one cell into the
        # wall's body, where their edge is hidden.
        under = np.kron(blob, np.ones((coarse, coarse), np.uint8))[:rows, :cols] & (1 - body)
        parts, part = cv2.connectedComponents(under, connectivity=4)
        own = np.zeros(parts, bool)
        own[np.unique(part[(core == 1) & (under == 1)])] = True
        own[0] = False
        under = own[part].astype(np.uint8)
        under |= cv2.dilate(under, np.ones((3, 3), np.uint8)) & body
        seen = tops[(under == 1) & (tops > 0)]
        if not len(seen):
            continue  # nothing was seen standing here: unseen floor between wall ends (a threshold), not the inside of a thing
        # The lower third of what stands there: a desk's top, not the screen on it or the head of who sits at it.
        height = float(np.percentile(seen, 30))
        to_map_xy = lambda ring: ring * res + np.array([ox, oy])  # noqa: E731
        for shape in trace(under):
            things.append({
                "outline": to_map_xy(shape["outline"]), "holes": [to_map_xy(h) for h in shape["holes"]],
                "h": min(cap, max(0.2, round(height / 0.1) * 0.1)),
            })  # fmt: skip
    return things


# --- the model ------------------------------------------------------------------------------------


REACH_SHARE = 99.5  # percent: the scan reaches the height under which this share of its points lie (scan-to-map.py's "height")
ABOVE = 0.2  # metres: a wall must be seen this far above the wall top, two steps of sort_columns
LOWEST_TOP = 0.8  # metres: a lower wall top would take desks, counters and sofas for walls


def scan_reach(points: np.ndarray, map_file: MapFile) -> float:
    """How high the scan reaches above the floor: the height under which REACH_SHARE % of its points over the map lie.

    The same number as scan-to-map.py's "height" line. A phone held low, or the robot, sees the walls only
    to a little above its own height; a scan made with the phone held up sees the ceiling.
    """
    res, (ox, oy) = map_file.resolution, map_file.origin
    rows, cols = map_file.cells.shape
    x, y, z = points[:, 0], points[:, 1], points[:, 2]
    over = (z >= 0) & (x >= ox) & (x < ox + cols * res) & (y >= oy) & (y < oy + rows * res)
    if not over.any():
        return 0.0
    return float(np.percentile(z[over], REACH_SHARE))


def choose_wall_top(asked: float, reach: float) -> tuple[float, str | None]:
    """The wall top to read walls with, and why it is not the one asked for (None when it is).

    A wall is what stands from the floor to above the wall top, and the scan must be seen ABOVE metres over
    it to tell. A scan that does not reach that high gets the wall top it can test: ABOVE under its reach,
    down to the tenth of a metre, LOWEST_TOP at the least.
    """
    if reach - ABOVE >= asked - 1e-9:
        return asked, None
    used = max(LOWEST_TOP, math.floor((reach - ABOVE) * 10 + 1e-6) / 10)
    return used, (
        f"the scan reaches only {reach:.2f} m above the floor ({REACH_SHARE}% of its points are lower), so nothing in it can stand "
        f"to above {asked:g} m; walls are read as what stands to above {used:g} m, {ABOVE:g} m under that reach"
    )


def build_model(points: np.ndarray, normals: np.ndarray | None, map_file: MapFile, *, opening: float = 0.7, thickness: float = 0.1, wall_top: float = 2.0, source: str = "", local_floor: bool = True) -> tuple[dict, list[str]]:
    """The model of the building, as the JSON holds it, and what to tell about it. `points` are in the map's frame.

    Never fails for want of walls. A scan that does not reach the wall top gets a lower one, measured from
    the scan (choose_wall_top); a scan in which nothing stands upright gets the floor and the things alone.
    The model then says so in "note", one sentence for the panel, and in "walls_from".
    """
    if len(points) == 0:
        raise ModelError("the scan has no points")
    report = []
    if local_floor:
        local = local_floor_offset(points)
        if local is not None:
            z_off, linfo = local
            points = points.copy()
            points[:, 2] = points[:, 2] - z_off
            overlap_note = f", {linfo['overlap']:,} overlap tiles" if linfo["overlap"] else ""
            report.append(f"drift      local floor tracked over {linfo['tiles']:,} tiles ({linfo['z_min']:+.2f} to {linfo['z_max']:+.2f} m{overlap_note})")
    asked = wall_top
    reach = scan_reach(points, map_file)
    wall_top, lowered = choose_wall_top(asked, reach)
    report.append(f"height     the scan reaches {reach:.2f} m above the floor ({REACH_SHARE}% of its points are lower); walls are read to above {wall_top:g} m" + (f", not {asked:g} m" if lowered else ""))
    columns = sort_columns(points, normals, map_file, wall_top=wall_top)
    res = map_file.resolution
    rows, cols = np.nonzero(columns.upright)
    report.append(f"ceiling    {columns.ceiling:.2f} m above the floor; {len(rows):,} cells hold an upright surface, {int(columns.tall.sum()):,} of them to above {wall_top} m")
    faces, taken = find_faces(columns.x[rows, cols], columns.y[rows, cols], columns.tall[rows, cols], columns.top[rows, cols], res)
    pieces = len(faces)
    faces = join_faces(faces, columns, map_file, opening=opening)
    walls = close_corners(drop_doubles(thicken(faces, map_file, thickness=thickness)))
    posts = find_posts(columns, taken, walls, map_file)
    walls += posts
    note = None
    if lowered:
        note = f"A low scan: it reaches only {reach:.1f} m high, so walls are what stands to above {wall_top:g} m, not {asked:g} m."
    if not walls:
        why = f"nothing in the scan stands upright from the floor to above {wall_top:g} m"
        note = f"No walls: nothing in the scan stands upright to above {wall_top:g} m, so the model is the floor and the things only."
        report.append(f"walls      none: {why}; the model is the floor and the things only. Is the map made from this scan?")
    if walls:
        report.append(f"walls      {len(walls)} from {pieces} straight pieces ({sum(1 for w in walls if w.h)} of them screens under {wall_top} m, {len(posts)} posts); {sum(w.length for w in walls):.1f} m in all; holes under {opening} m closed")
    floor = find_floor(walls, map_file)
    report.append(f"floor      {len(floor)} polygons, {sum(ring_area(f['outline']) - sum(abs(ring_area(h)) for h in f['holes']) for f in floor):.1f} m2; the map has seen {(map_file.cells != UNSEEN).sum() * res * res:.1f} m2")
    things = find_things(walls, columns, map_file)
    area = lambda shape: ring_area(shape["outline"]) - sum(abs(ring_area(h)) for h in shape["holes"])  # noqa: E731
    report.append(f"things     {len(things)} solids, {sum(area(t) for t in things):.1f} m2; the map has {(map_file.cells == IN_THE_WAY).sum() * res * res:.1f} m2 in the way")

    near = lambda v, digits=3: [round(float(n), digits) for n in v]  # noqa: E731
    parts = [w.corners() for w in walls] + [f["outline"] for f in floor] or [t["outline"] for t in things]
    if not parts:
        raise ModelError("nothing to draw: the map has no floor and the scan no walls. Is the map made from this scan?")
    every = np.concatenate(parts)
    if note:
        report.append(f"note       {note}")
    model = {
        "schema": SCHEMA,
        "source": source,
        "height": round(columns.ceiling, 2),
        "min": near(every.min(axis=0)) + [0.0],
        "max": near(every.max(axis=0)) + [round(columns.ceiling, 2)],
        # How the walls were read: the wall top used, the one asked for, how high the scan reaches, and why they differ.
        "walls_from": {"wall_top": wall_top, "asked": asked, "reach": round(reach, 2), "why": lowered if walls else f"no walls: {why}"},
        "walls": [{"a": near(w.a), "b": near(w.b), "t": round(w.t, 3)} | ({"h": round(w.h, 2)} if w.h else {}) for w in walls],
        "floor": [{"outline": [near(p) for p in f["outline"]], "holes": [[near(p) for p in h] for h in f["holes"]]} for f in floor],
        "things": [{"outline": [near(p) for p in t["outline"]], "holes": [[near(p) for p in h] for h in t["holes"]], "h": round(t["h"], 2)} for t in things],
    }
    if note:
        model["note"] = note  # one plain sentence: the panel shows it while it shows the model
    return model, report


def write_model(model: dict, out: Path) -> Path:
    """'<out>.model.json': one line, as the map's other files."""
    path = out.with_name(out.name + ".model.json")
    path.write_text(json.dumps(model, separators=(",", ":")) + "\n")
    return path


def draw_picture(model: dict, map_file: MapFile, path: Path, scale: int = 4) -> None:
    """The model drawn over the map's picture, to judge how true it is: the floor blue, things orange, walls red, screens purple."""
    import cv2

    cells = map_file.cells[::-1]
    grey = np.where(cells == FLOOR, 255, np.where(cells == IN_THE_WAY, 60, 205)).astype(np.uint8)
    img = cv2.cvtColor(cv2.resize(grey, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST), cv2.COLOR_GRAY2BGR)
    rows = cells.shape[0]

    def px(points):
        p = (np.asarray(points, float) - map_file.origin) / map_file.resolution * scale
        return np.round(np.stack([p[:, 0], rows * scale - p[:, 1]], axis=1)).astype(np.int32)

    over = img.copy()
    for f in model["floor"]:
        cv2.fillPoly(over, [px(f["outline"])] + [px(h) for h in f["holes"]], (255, 225, 190))
    img = cv2.addWeighted(over, 0.45, img, 0.55, 0)
    over = img.copy()
    for t in model["things"]:
        cv2.fillPoly(over, [px(t["outline"])] + [px(h) for h in t["holes"]], (60, 150, 255))
    img = cv2.addWeighted(over, 0.55, img, 0.45, 0)
    for f in model["floor"]:
        cv2.polylines(img, [px(f["outline"])] + [px(h) for h in f["holes"]], True, (220, 120, 0), 1, cv2.LINE_AA)
    for w in model["walls"]:
        cv2.fillPoly(img, [px(Wall(np.array(w["a"]), np.array(w["b"]), w["t"]).corners())], (200, 60, 160) if "h" in w else (40, 40, 220), cv2.LINE_AA)
    cv2.imwrite(str(path), img)


def draw_compare(model: dict, map_file: MapFile, points: np.ndarray, path: Path, *, k: int = 40, under: float = 2.2) -> None:
    """The scan from above beside the model from above, at the same scale: to judge by eye what the model got right.

    Left, each pixel is the highest point over it under `under` (the panel's ceiling cut): light low, dark high,
    the floor lightest. Right, the model: walls black, low walls purple, things blue-grey, the floor white.
    """
    import cv2

    rows, cols = map_file.cells.shape
    width, height = int(cols * map_file.resolution * k), int(rows * map_file.resolution * k)

    def px(p):
        p = (np.asarray(p, float) - map_file.origin) * k
        return np.round(np.stack([p[:, 0], height - p[:, 1]], axis=1)).astype(np.int32)

    z = points[:, 2]
    q = px(points[:, :2])
    ok = (q[:, 0] >= 0) & (q[:, 0] < width) & (q[:, 1] >= 0) & (q[:, 1] < height) & (z < under)
    top = np.full((height, width), -1.0, np.float32)
    np.maximum.at(top, (q[ok, 1], q[ok, 0]), z[ok])
    seen = top > -1
    left = np.full((height, width), 255, np.uint8)
    left[seen] = (60 + 170 * np.clip(1 - (top[seen] - 0.05) / 2.0, 0, 1)).astype(np.uint8)
    left[seen & (top < 0.08)] = 225
    left = cv2.cvtColor(left, cv2.COLOR_GRAY2BGR)
    right = np.full((height, width, 3), 245, np.uint8)
    for f in model["floor"]:
        cv2.fillPoly(right, [px(f["outline"])] + [px(h) for h in f["holes"]], (255, 255, 255))
        cv2.polylines(right, [px(f["outline"])], True, (200, 200, 200), 1, cv2.LINE_AA)
    for t in model["things"]:
        cv2.fillPoly(right, [px(t["outline"])] + [px(h) for h in t["holes"]], (150, 170, 190))
    for w in model["walls"]:
        corners = Wall(np.array(w["a"]), np.array(w["b"]), max(w["t"], 0.06)).corners()
        cv2.fillPoly(right, [px(corners)], (150, 60, 140) if "h" in w else (40, 40, 40), cv2.LINE_AA)
    img = np.concatenate([left, np.full((height, 16, 3), 255, np.uint8), right], axis=1)
    band = np.full((36, img.shape[1], 3), 255, np.uint8)
    cv2.putText(band, f"the scan from above, under {under:g} m (darker: higher)", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(band, "the model: walls black, low walls purple, things blue-grey", (width + 24, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.imwrite(str(path), np.concatenate([band, img], axis=0))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read walls, floor and things out of a LiDAR scan: the clean model for the 3D panel.")
    p.add_argument("scan", type=Path, help="the scan's PLY file: the one the map was made from")
    p.add_argument("--map", type=Path, required=True, help="the map's YAML file, made by scripts/scan-to-map.py from this scan")
    p.add_argument("--out", type=Path, help="write <out>.model.json (default: beside the map, with its name)")
    p.add_argument("--opening", type=float, default=0.7, help="a hole in a wall this wide or wider stays open, metres (default 0.7)")
    p.add_argument("--thickness", type=float, default=0.1, help="how thick a wall is drawn when the scan saw one side of it only, metres (default 0.1)")
    p.add_argument("--wall-top", type=float, default=2.0, help="a wall stands from the floor to above this height, metres (default 2.0: higher than people and furniture)")
    p.add_argument("--no-local-floor", action="store_true", help="disable local floor height adjustment before reading walls")
    p.add_argument("--picture", type=Path, help="also draw the model over the map's picture, into this PNG")
    p.add_argument("--compare", type=Path, help="also draw the scan from above beside the model from above, into this PNG")
    a = p.parse_args(argv)
    clock = time.monotonic()
    try:
        map_file = read_map(a.map)
        points, normals, info = read_scan(a.scan)
        print(f"scan       {a.scan.name}: {info}, read in {time.monotonic() - clock:.1f} s")
        points, normals = to_map(map_file.matrix, points, normals)
        model, report = build_model(points, normals, map_file, opening=a.opening, thickness=a.thickness, wall_top=a.wall_top, source=a.scan.name, local_floor=not a.no_local_floor)
        if not a.no_local_floor and a.compare:
            local = local_floor_offset(points)
            if local is not None:
                points = points.copy()
                points[:, 2] = points[:, 2] - local[0]
        out = write_model(model, a.out or a.map.with_suffix(""))
        if a.picture:
            draw_picture(model, map_file, a.picture)
        if a.compare:
            draw_compare(model, map_file, points, a.compare)
    except ModelError as e:
        print(f"scan-to-model: {e}", file=sys.stderr)
        return 1
    print("\n".join(report))
    print(f"wrote      {out} ({out.stat().st_size:,} bytes) in {time.monotonic() - clock:.1f} s" + (f"; picture {a.picture}" if a.picture else "") + (f"; compare {a.compare}" if a.compare else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
