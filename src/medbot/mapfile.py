"""The floor map file: a ROS map_server YAML and its PNG, read into cells. No drive, no robot, no web app.

medbot.app re-exports all of this (load_map, FLOOR, ...): import from either. Code that must not reach the robot
(medbot.places, medbot.space, the panel's map layers) imports it from here.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import yaml

from .files import MB, checked, read_text

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# What a cell of the map is, as the page gets it: one byte for each cell.
NOT_SEEN, FLOOR, IN_THE_WAY = 0, 1, 2
# A map picture larger than this is refused (the 25 x 23 m scan is far below it).
MAP_PICTURE_MAX_BYTES = 64 * MB
# The maps folder medbot uses (relative to where it runs, as __main__ and app.py name it). A map in it may name
# a picture anywhere in it (maps/<robot>/space.yaml with ../shared.png); a map elsewhere, only in its own folder.
MAPS_DIR = Path("maps")


def beside(path: Path, name: str, what: str) -> Path:
    """The file `name` that the map file `path` (or its .cloud.json / .mesh.json) names, resolved against it.

    The name comes from a file, not from a request, but the file is served by a route: so it must not reach
    outside the map's folder (an absolute path, "..", or a link out), and it must be a regular file when it is
    there (a FIFO would hang the open). A map in maps/ may name a file anywhere in maps/. Raises ValueError.
    """
    target = (path.parent / name).resolve()  # map_server's rule: relative to the file that names it
    folder, maps = path.parent.resolve(), MAPS_DIR.resolve()
    allowed = [folder, maps] if folder.is_relative_to(maps) else [folder]
    if not any(target.is_relative_to(a) for a in allowed):
        raise ValueError(f"{path}: {what} {name!r} is outside the map's folder; put it beside the YAML file")
    if target.exists() and not target.is_file():
        raise ValueError(f"{path}: {what} {name!r} is not a regular file")
    return target


def read_png(data: bytes) -> tuple[int, int, int, bytes | None, bytes | None, list[bytes]]:
    """Decode an 8-bit PNG: width, height, colour type, palette, palette alpha, rows.

    Enough of PNG for map pictures (grey, RGB, palette, with or without
    alpha; all five row filters), with no picture library. Raises ValueError.
    """
    if data[:8] != PNG_SIGNATURE:
        raise ValueError("not a PNG; the page shows PNG maps only")
    head = palette = alpha = None
    packed = []
    pos = 8
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR" and n == 13:
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            alpha = body
        elif kind == b"IDAT":
            packed.append(body)
        elif kind == b"IEND":
            break
    if head is None:
        raise ValueError("a damaged PNG: no header")
    width, height, depth, colour, _, _, interlace = head
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour)
    if depth != 8 or channels is None or interlace or (colour == 3 and not palette):
        raise ValueError(f"a {depth}-bit{' interlaced' if interlace else ''} PNG of colour type {colour}; save it as a plain 8-bit PNG")
    stride = width * channels
    try:
        raw = zlib.decompress(b"".join(packed))
    except zlib.error:
        raw = b""
    if len(raw) != height * (stride + 1):
        raise ValueError("a damaged PNG: the picture data does not fit its size")
    rows: list[bytes] = []
    prev = bytes(stride)
    for y in range(height):
        start = y * (stride + 1)
        mode, line = raw[start], bytearray(raw[start + 1 : start + 1 + stride])
        if mode == 1:  # each byte is stored as its difference from the pixel to the left
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif mode == 2:  # from the pixel above
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif mode == 3:  # from the mean of left and above
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif mode == 4:  # Paeth: from whichever of left, above, upper-left is nearest to left + above - upper-left
            for i in range(stride):
                a, b, c = (line[i - channels], prev[i], prev[i - channels]) if i >= channels else (0, prev[i], 0)
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif mode != 0:
            raise ValueError("a damaged PNG: unknown row filter")
        rows.append(bytes(line))
        prev = line
    return width, height, colour, palette, alpha, rows


def map_cells(png: bytes, negate: int, occupied_thresh: float, free_thresh: float) -> tuple[int, int, bytes]:
    """Sort each pixel of a map picture as map_server does: width, height, one byte for each cell.

    A pixel's grey v (the mean of its colours) gives p = (255 - v) / 255, or
    v / 255 with negate. IN_THE_WAY when p > occupied_thresh, FLOOR when
    p < free_thresh, else NOT_SEEN. A see-through pixel is NOT_SEEN. Done
    here and not in the page: some browsers add noise when a page reads a
    picture's pixels, and the grey for "not seen" is close to a threshold.
    """
    width, height, colour, palette, alpha, rows = read_png(png)

    def sort(v: float) -> int:
        p = v / 255 if negate else (255 - v) / 255
        return IN_THE_WAY if p > occupied_thresh else FLOOR if p < free_thresh else NOT_SEEN

    if colour == 3:
        seen = (alpha or b"") + b"\xff" * 256
        entry = [sort(sum(palette[3 * i : 3 * i + 3]) / 3) if 3 * i + 3 <= len(palette) and seen[i] >= 128 else NOT_SEEN for i in range(256)]
        table = bytes(entry)
    else:
        table = bytes(sort(v) for v in range(256))
    by_sum = bytes(sort(s / 3) for s in range(766))
    out = []
    for row in rows:
        if colour in (0, 3):
            cells = row.translate(table)
        elif colour == 4:
            cells = bytes(k if a >= 128 else NOT_SEEN for k, a in zip(row[0::2].translate(table), row[1::2]))
        elif colour == 2:
            cells = bytes(by_sum[r + g + b] for r, g, b in zip(row[0::3], row[1::3], row[2::3]))
        else:
            cells = bytes(by_sum[r + g + b] if a >= 128 else NOT_SEEN for r, g, b, a in zip(row[0::4], row[1::4], row[2::4], row[3::4]))
        out.append(cells)
    return width, height, b"".join(out)


def load_map(path: Path) -> dict:
    """Read a floor map: a ROS map_server YAML file and the PNG it names.

    Returns what the page needs to turn a pixel into metres and back, and two
    things that stay here: "file", the picture's path, and "cells", each
    cell sorted (see map_cells). Raises ValueError that says what is wrong.
    The frame: origin is the map point of the picture's lower-left corner,
    x goes right, y goes up, one pixel is 'resolution' metres.
    """
    try:
        meta = yaml.safe_load(read_text(path, (".yaml", ".yml"), MB))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as e:
        raise ValueError(f"{path}: cannot read the map file: {' '.join(str(e).split())}") from None
    if not isinstance(meta, dict):
        raise ValueError(f"{path}: not a map_server YAML file")

    def is_number(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    def number(key: str, default: float | None = None) -> float:
        v = meta.get(key, default)
        if not is_number(v):
            raise ValueError(f"{path}: '{key}' must be a number")
        return float(v)

    resolution = number("resolution")
    if resolution <= 0:
        raise ValueError(f"{path}: 'resolution' must be more than 0")
    origin = meta.get("origin")
    if not isinstance(origin, list) or len(origin) not in (2, 3) or not all(is_number(v) for v in origin):
        raise ValueError(f"{path}: 'origin' must be [x, y, yaw]")
    if not isinstance(meta.get("image"), str):
        raise ValueError(f"{path}: 'image' must name the picture")
    negate, occupied, free = int(number("negate", 0)), number("occupied_thresh", 0.65), number("free_thresh", 0.196)
    image = beside(path, meta["image"], "the picture")  # read at start and served by /api/map/image
    if image.suffix.lower() != ".png":
        raise ValueError(f"{path}: {image.name} is not a PNG; the page shows PNG maps only")
    try:
        png = checked(image, (".png",), MAP_PICTURE_MAX_BYTES).read_bytes()
    except OSError as e:
        raise ValueError(f"{path}: cannot read the picture {image}: {e.strerror}") from None
    except ValueError as e:
        raise ValueError(f"{path}: cannot use the picture: {e}") from None
    try:
        width, height, cells = map_cells(png, negate, occupied, free)
    except ValueError as e:
        raise ValueError(f"{path}: {image.name} is {e}") from None
    label = meta.get("display_name")
    return {
        **({"display_name": label.strip()} if isinstance(label, str) and label.strip() else {}),
        "file": image,
        "cells": cells,
        "name": path.stem,
        "width": width,
        "height": height,
        "resolution": resolution,
        "origin": [float(v) for v in origin] + [0.0] * (3 - len(origin)),
        "negate": negate,
        "occupied_thresh": occupied,
        "free_thresh": free,
    }
