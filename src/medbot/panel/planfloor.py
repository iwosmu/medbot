"""The floor known from the building plan but not scanned: a layer of the panel, information only.

A space (medbot.space, spaces/<name>/) can hold a closed map: the scan where
it measured, and elsewhere the floor of the building plan. '<name>.guessed.png'
marks the floor cells of the closed map that nobody saw. The panel draws them
apart, pale and hatched: "From the plan, not scanned". So places taken from
the plan (an exit at the far end of the building) do not hang in empty space.

Nothing here changes a walk. A real walk plans on the map as scanned
(medbot.nav); the closed map is used by the simulated Cerber (twin/api.py)
and by the nearest place by path (medbot.places), and nowhere else.

    GET /api/map/plan-floor
        {"plan_floor": null}   no space beside the map, or one without a guessed map, or nothing guessed
        {"plan_floor": {"width", "height", "resolution", "origin": [x, y], "cells": "/api/map/plan-floor/cells",
                        "scanned_m2", "known_m2", "guessed_m2", "version"}}
    GET /api/map/plan-floor/cells
        one byte for each cell of the map, the top row first: 1 from the plan, not scanned; 0 not. Gzipped.

The grid is the scanned map's: the closed map must have its cells, size and origin (the twin checks the same).
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from ..space import FLOOR, Space, find_space

if TYPE_CHECKING:
    from . import PanelContext

log = logging.getLogger("medbot.panel.planfloor")

PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


@dataclass(frozen=True)
class PlanFloor:
    """The cells from the plan, not scanned, and the areas. Areas in m², from the cells, not typed anywhere."""

    guessed: np.ndarray  # bool, the map's shape, row 0 the top row
    resolution: float
    origin: tuple[float, float]
    scanned_m2: float  # floor the scan saw
    known_m2: float  # the closed map's floor: scanned and from the plan

    @property
    def guessed_m2(self) -> float:
        return float(self.guessed.sum()) * self.resolution**2


def plan_floor(space: Space | None, floor_map: dict | None) -> PlanFloor | None:
    """The plan's floor beside a scanned map (app.load_map's dict), or None when there is none to draw.

    Raises ValueError when the closed map does not fit the scanned map's cells.
    """
    if space is None or floor_map is None or space.closed_map is None or space.guessed_map is None:
        return None
    closed = space.closed()  # reads the closed map and the guessed cells; a guessed PNG of another size raises
    w, h, res = floor_map["width"], floor_map["height"], float(floor_map["resolution"])
    origin = (float(floor_map["origin"][0]), float(floor_map["origin"][1]))
    if closed.walls.shape != (h, w) or abs(closed.resolution - res) > 1e-9 or np.hypot(closed.origin[0] - origin[0], closed.origin[1] - origin[1]) > 1e-6:
        raise ValueError(f"{space.closed_map}: the closed map must have the scanned map's cells, size and origin")
    seen = np.frombuffer(floor_map["cells"], dtype=np.uint8).reshape(h, w) == FLOOR
    guessed = closed.guessed & ~seen  # what the scan saw as floor is scanned, whatever the plan says
    if not guessed.any():
        return None
    return PlanFloor(guessed, res, origin, float(seen.sum()) * res * res, float((~closed.walls | seen).sum()) * res * res)


def mount(app: FastAPI, ctx: PanelContext) -> None:
    held: dict = {"version": None, "floor": None, "gz": None, "error": None}
    lock = threading.Lock()

    def now() -> tuple[PlanFloor | None, bytes | None]:
        """For the map in use: made once for each map, off the event loop."""
        with lock:
            if held["version"] != ctx.map_version:
                floor = gz = None
                try:
                    space = find_space(ctx.map_file) if ctx.map_file else None
                    floor = plan_floor(space, ctx.floor_map)
                    gz = None if floor is None else gzip.compress(floor.guessed.astype(np.uint8).tobytes(), 6)
                except (OSError, ValueError) as e:
                    # A space medbot started with was read already (the twin's mount): this is a new map's. No layer.
                    log.warning("no plan floor for %s: %s", ctx.map_file, e)
                held.update(version=ctx.map_version, floor=floor, gz=gz)
            return held["floor"], held["gz"]

    async def warm() -> None:
        await asyncio.to_thread(now)

    ctx.startup.append(warm)

    @app.get("/api/map/plan-floor")
    async def map_plan_floor(request: Request) -> Response:
        ctx.guard(request)
        floor, _ = await asyncio.to_thread(now)
        if floor is None:
            body = {"plan_floor": None}
        else:
            h, w = floor.guessed.shape
            body = {"plan_floor": {
                "width": w, "height": h, "resolution": floor.resolution, "origin": list(floor.origin),
                "cells": "/api/map/plan-floor/cells", "version": ctx.map_version,
                "scanned_m2": round(floor.scanned_m2, 1), "known_m2": round(floor.known_m2, 1), "guessed_m2": round(floor.guessed_m2, 1),
            }}  # fmt: skip
        return Response(json.dumps(body), media_type="application/json", headers=PRIVATE)

    @app.get("/api/map/plan-floor/cells")
    async def map_plan_floor_cells(request: Request) -> Response:
        ctx.guard(request)
        _, gz = await asyncio.to_thread(now)
        if gz is None:
            raise HTTPException(404, "this map has no floor from a building plan")
        return Response(gz, media_type="application/octet-stream", headers={**PRIVATE, "Content-Encoding": "gzip"})
