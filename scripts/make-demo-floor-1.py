#!/usr/bin/env python3
"""Make examples/demo-floor's second floor: Level 1 of the made-up building, and the floors file that joins the two.

Not a real building: the shapes and every name are invented. The plan is drawn here in the first floor's frame (the
building's frame) and written in a frame of its own, turned a quarter and moved, as a second scan from the phone would
be: the floors file's offset puts it back. Run from the repository: uv run python scripts/make-demo-floor-1.py
"""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

import numpy as np
from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "examples" / "demo-floor"
STEM = "demo-floor-1"
RES = 0.05
OFFSET = {"x": 50.0, "y": 0.0, "yaw_deg": 90.0}  # Level 1's frame in the building's: B = Rot(90) L + (50, 0)
WALL_T, RAIL_T, OUTER_T = 0.12, 0.08, 0.25
NOTE_AREA = "Made-up demo room: invented shape and name."
NOTE_PLACE = "Made-up demo place."


def to_local(bx: float, by: float) -> tuple[float, float]:
    """The building's frame to Level 1's: the inverse of OFFSET."""
    a = math.radians(OFFSET["yaw_deg"])
    dx, dy = bx - OFFSET["x"], by - OFFSET["y"]
    return (round(dx * math.cos(a) + dy * math.sin(a), 3), round(-dx * math.sin(a) + dy * math.cos(a), 3))


# --- the plan, in the building's frame ----------------------------------------------------------

OUTER = (12.0, -34.0, 46.0, 38.0)  # x0, y0, x1, y1
ATRIUM = (24.0, -12.0, 38.0, 16.0)  # open to Level 0: no floor
walls: list[tuple[tuple[float, float], tuple[float, float], float]] = []


def wall(a, b, t=WALL_T, doors=()):
    """A straight wall from a to b with door gaps: each door (where along it, in metres from a, and how wide)."""
    (ax, ay), (bx, by) = a, b
    n = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / n, (by - ay) / n
    s = 0.0
    for at, w in sorted(doors):
        if at - w / 2 > s:
            walls.append(((ax + ux * s, ay + uy * s), (ax + ux * (at - w / 2), ay + uy * (at - w / 2)), t))
        s = at + w / 2
    if s < n:
        walls.append(((ax + ux * s, ay + uy * s), (bx, by), t))


def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


x0, y0, x1, y1 = OUTER
for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
    wall(a, b, OUTER_T)
ax0, ay0, ax1, ay1 = ATRIUM
for a, b in (((ax0, ay0), (ax1, ay0)), ((ax1, ay0), (ax1, ay1)), ((ax1, ay1), (ax0, ay1)), ((ax0, ay1), (ax0, ay0))):
    wall(a, b, RAIL_T)  # the glass rail round the atrium

areas: list[dict] = []


def area(id_, name, kind, poly, code=""):
    areas.append({"id": id_, "name": name, "code": code, "kind": kind, "polygon": poly, "note": NOTE_AREA, "source": "plan", "facts": {"level": 1}})


# West and east strips of rooms, 9 and 5 m deep, along corridors 3 m wide (x 21..24 and 38..41), y -26..30.
room = 0
for (sx0, sx1, cx, side) in ((12.0, 21.0, 21.0, "west"), (41.0, 46.0, 41.0, "east")):
    cuts = [-26.0, -20.0, -14.0, -8.0, -2.0, 5.0, 11.0, 17.0, 23.0, 30.0]
    wall((cx, -26.0), (cx, 30.0), doors=[(c - (-26.0) + (b - c) / 2, 1.2) for c, b in zip(cuts, cuts[1:])])
    for c, b in zip(cuts, cuts[1:]):
        if side == "west" and c == -2.0:
            area("elevators-west", "Elevators, west", "elevator", rect(sx0, c, sx1, b))
        else:
            room += 1
            kind = "meeting_room" if side == "east" and room % 3 == 0 else "office" if side == "east" else "room"
            label = {"room": "Room", "office": "Office", "meeting_room": "Room"}[kind]
            area(f"room-1-{room:02d}", f"{label} 1.{room:02d}", kind, rect(sx0, c, sx1, b), code=f"D.1{room:02d}")
    for c in cuts[1:-1]:
        wall((sx0, c), (sx1, c))
    wall((sx0, -26.0), (sx1, -26.0))
    wall((sx0, 30.0), (sx1, 30.0))
# The corridor ring round the atrium, and the rooms between it and the lobbies.
area("corridor-1-west", "Corridor, west", "corridor", rect(21.0, -26.0, 24.0, 30.0))
area("corridor-1-east", "Corridor, east", "corridor", rect(38.0, -26.0, 41.0, 30.0))
area("atrium-1", "Atrium, open to Level 0", "atrium", rect(*ATRIUM))
area("gallery-1-north", "Gallery, north", "corridor", rect(24.0, 16.0, 38.0, 19.0))
area("gallery-1-south", "Gallery, south", "corridor", rect(24.0, -15.0, 38.0, -12.0))
wall((24.0, 19.0), (38.0, 19.0), doors=[(3.5, 1.2), (10.5, 1.2)])
wall((24.0, -15.0), (38.0, -15.0), doors=[(3.5, 1.2), (10.5, 1.2)])
for x in (24.0, 31.0, 38.0):
    wall((x, 19.0), (x, 30.0), doors=[(10.0, 1.2)] if x != 31.0 else [])
    wall((x, -26.0), (x, -15.0), doors=[(1.0, 1.2)] if x != 31.0 else [])
area("library-1", "Library 1", "library", rect(24.0, 19.0, 31.0, 30.0))
area("workshop-1", "Workshop 1", "workshop", rect(31.0, 19.0, 38.0, 30.0))
area("kitchen-1", "Kitchen 1", "kitchen", rect(24.0, -26.0, 31.0, -15.0))
area("restrooms-1", "Restrooms 1", "restroom", rect(31.0, -26.0, 38.0, -15.0))
# The two lobbies, north and south, with the stairs and the elevators of Level 0's cores.
wall((21.0, 30.0), (41.0, 30.0), doors=[(1.5, 2.4), (18.5, 2.4)])
wall((21.0, -26.0), (41.0, -26.0), doors=[(1.5, 2.4), (18.5, 2.4)])
wall((41.0, 30.0), (41.0, 38.0), doors=[(3.5, 1.2)])
wall((41.0, -34.0), (41.0, -26.0), doors=[(4.5, 1.2)])
area("lobby-1-north", "Entrance hall, north", "open_space", rect(12.0, 30.0, 41.0, 38.0))
area("lobby-1-south", "Entrance hall, south", "open_space", rect(12.0, -34.0, 41.0, -26.0))
area("stairs-1-north", "Stairs, north", "stairs", rect(30.5, 33.5, 35.5, 38.0))
area("stairs-1-south", "Stairs, south", "stairs", rect(30.5, -34.0, 35.5, -31.0))
area("terrace-1-north", "Zone, north terrace", "zone", rect(41.0, 30.0, 46.0, 38.0))
area("terrace-1-south", "Zone, south terrace", "zone", rect(41.0, -34.0, 46.0, -26.0))

PLACES = [  # x, y in the building's frame. The elevators lie over Level 0's, so the panel joins them.
    ("elevator", "Elevators, north", 38.5, 33.4),
    ("elevator", "Elevators, west", 18.2, 1.5),
    ("elevator", "Elevators, south", 38.5, -29.2),
    ("stairs", "Stairs, north", 33.0, 35.6),
    ("stairs", "Stairs, south", 33.0, -32.6),
    ("aed", "AED, west corridor", 22.6, 2.0),
    ("fire_extinguisher", "Fire extinguisher, east corridor", 39.6, 8.0),
]


# --- the picture ----------------------------------------------------------------------------------

def main() -> None:
    corners = [to_local(x, y) for x in (x0, x1) for y in (y0, y1)]
    lx0, ly0 = min(c[0] for c in corners) - 1.0, min(c[1] for c in corners) - 1.0
    lx1, ly1 = max(c[0] for c in corners) + 1.0, max(c[1] for c in corners) + 1.0
    w, h = round((lx1 - lx0) / RES), round((ly1 - ly0) / RES)
    # Each cell's centre in Level 1's frame, then in the building's (B = Rot(90) L + t).
    lx = lx0 + (np.arange(w) + 0.5) * RES
    ly = ly0 + (h - 1 - np.arange(h) + 0.5) * RES  # the top row first
    LX, LY = np.meshgrid(lx, ly)
    a = math.radians(OFFSET["yaw_deg"])
    BX = OFFSET["x"] + LX * math.cos(a) - LY * math.sin(a)
    BY = OFFSET["y"] + LX * math.sin(a) + LY * math.cos(a)
    img = np.full((h, w), 205, np.uint8)  # not seen
    inside = (BX > x0) & (BX < x1) & (BY > y0) & (BY < y1)
    atrium = (BX > ax0) & (BX < ax1) & (BY > ay0) & (BY < ay1)
    img[inside & ~atrium] = 254  # floor
    for (pa, pb, t) in walls:
        (px, py), (qx, qy) = pa, pb
        dx, dy = qx - px, qy - py
        k = np.clip(((BX - px) * dx + (BY - py) * dy) / (dx * dx + dy * dy), 0, 1)
        d = np.hypot(BX - (px + k * dx), BY - (py + k * dy))
        img[d <= max(t / 2, RES * 0.75)] = 0  # in the way
    Image.fromarray(img, "L").save(OUT / f"{STEM}.png", optimize=True)
    (OUT / f"{STEM}.yaml").write_text(
        "# A made-up demo floor for the panel: Level 1 of the made-up building (docs/floors.md). Not a real building; shapes and names are invented.\n"
        "# Made by scripts/make-demo-floor-1.py. Its frame is its own: demo-floor.floors.json puts it over demo-floor.yaml.\n"
        f"display_name: The Delta Campuss, Level 1\nimage: {STEM}.png\nresolution: {RES}\norigin: [{lx0:.3f}, {ly0:.3f}, 0]\n"
        "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n", encoding="utf-8")

    def local_poly(poly):
        return [list(to_local(x, y)) for x, y in poly]

    out_areas = []
    for ar in areas:
        poly = local_poly(ar["polygon"])
        cx, cy = sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)
        out_areas.append(ar | {"polygon": poly, "label": [round(cx, 3), round(cy, 3)]})
    (OUT / f"{STEM}.areas.json").write_text(json.dumps({"schema": "medbot.areas/1", "made_from": "made-up demo floor", "areas": out_areas}, indent=1) + "\n", encoding="utf-8")
    places = [{"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"medbot-demo-floor-1/{name}")), "kind": kind, "name": name,
               "x": to_local(x, y)[0], "y": to_local(x, y)[1], "note": NOTE_PLACE, "source": "plan"} for kind, name, x, y in PLACES]  # fmt: skip
    (OUT / f"{STEM}.places.json").write_text(json.dumps({"schema": "medbot.places/1", "places": places}, indent=1) + "\n", encoding="utf-8")
    model_walls = [{"a": list(to_local(*pa)), "b": list(to_local(*pb)), "t": t} | ({"h": 1.1} if t == RAIL_T else {}) for pa, pb, t in walls]
    xs = [p for wl in model_walls for p in (wl["a"][0], wl["b"][0])]
    ys = [p for wl in model_walls for p in (wl["a"][1], wl["b"][1])]
    model = {"schema": "medbot.model/1", "source": "made-up demo floor", "height": 2.3,
             "min": [min(xs), min(ys), 0.0], "max": [max(xs), max(ys), 2.3],
             "walls_from": {"wall_top": 2.0, "asked": 2.0, "reach": 2.66, "why": None}, "walls": model_walls,
             "floor": [{"outline": local_poly(rect(*OUTER)), "holes": [local_poly(rect(*ATRIUM))]}], "things": []}  # fmt: skip
    (OUT / f"{STEM}.model.json").write_text(json.dumps(model, separators=(",", ":")) + "\n", encoding="utf-8")
    sx, sy = to_local(22.5, 5.0)
    space = {"schema": "medbot.space/1", "name": STEM, "scanned_map": f"{STEM}.yaml", "start": {"x": sx, "y": sy, "yaw_deg": 0},
             "access_point": None, "people": [], "made_from": {"scan": "made-up demo floor", "made": "2026-11-29"}, "checked_against_building": False}  # fmt: skip
    (OUT / f"{STEM}.space.json").write_text(json.dumps(space, indent=2) + "\n", encoding="utf-8")
    floors = {"schema": "medbot.floors/1", "made_from": "made-up demo building",
              "floors": [{"id": "level-0", "name": "Level 0", "level": 0, "map": "demo-floor.yaml"},
                         {"id": "level-1", "name": "Level 1", "level": 1, "map": f"{STEM}.yaml", "offset": OFFSET}]}  # fmt: skip
    (OUT / "demo-floor.floors.json").write_text(json.dumps(floors, indent=1) + "\n", encoding="utf-8")
    print(f"{STEM}: {w} x {h} cells, {len(walls)} walls, {len(out_areas)} areas, {len(places)} places")


if __name__ == "__main__":
    main()
