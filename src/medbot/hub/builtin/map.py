"""The floor map medbot shows (app.load_map): its facts, and what one cell is.

The picture and the cells stay on the page's routes. An agent gets facts and cell queries.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..api import Call, Plugin, Resource, Status, Tool

CELLS = {0: "not_seen", 1: "floor", 2: "in_the_way"}  # app.NOT_SEEN, FLOOR, IN_THE_WAY


class MapFacts(BaseModel):
    state: Literal["live", "unavailable"]
    reason: str | None = None
    name: str | None = None
    width: int | None = None  # cells
    height: int | None = None
    resolution: float | None = None  # metres per cell
    origin: list[float] | None = None  # [x, y, yaw] of the picture's lower-left corner
    cloud: bool | None = None  # a 3D point cloud is beside the map


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: float = Field(ge=-1_000_000, le=1_000_000, description="metres, map frame")
    y: float = Field(ge=-1_000_000, le=1_000_000, description="metres, map frame")


class Cell(BaseModel):
    state: Literal["live", "unavailable"]
    reason: str | None = None
    inside: bool | None = None
    cell: Literal["not_seen", "floor", "in_the_way"] | None = None
    row: int | None = None  # from the top, as the cells are stored
    col: int | None = None


def facts(call: Call) -> MapFacts:
    """The floor map's name, size, resolution and origin."""
    m = call.ctx.services.get("floor_map")
    if m is None:
        return MapFacts(state="unavailable", reason="medbot runs without --map")
    return MapFacts(state="live", name=m["name"], width=m["width"], height=m["height"], resolution=m["resolution"], origin=list(m["origin"]), cloud=bool(call.ctx.services.get("cloud")))


def cell(call: Call, p: Point) -> Cell:
    """What the map says at one point: floor, in the way, or not seen."""
    m = call.ctx.services.get("floor_map")
    if m is None:
        return Cell(state="unavailable", reason="medbot runs without --map")
    ox, oy, yaw = m["origin"]
    dx, dy = p.x - ox, p.y - oy
    c, s = math.cos(-yaw), math.sin(-yaw)  # map_server's origin may be turned: undo it
    u, v = c * dx - s * dy, s * dx + c * dy
    col, up = math.floor(u / m["resolution"]), math.floor(v / m["resolution"])
    row = m["height"] - 1 - up
    if not (0 <= col < m["width"] and 0 <= row < m["height"]):
        return Cell(state="live", inside=False)
    return Cell(state="live", inside=True, cell=CELLS.get(m["cells"][row * m["width"] + col], "not_seen"), row=row, col=col)


def check(ctx, state) -> Status:
    return Status("live") if ctx.services.get("floor_map") is not None else Status("unavailable", "medbot runs without --map")


plugin = Plugin(
    name="map",
    version="0.1.0",
    summary="The floor map: its size and frame, and what the map says at a point",
    issue=1,
    owner="iwosmu",
    scopes={"map:read": "read the floor map's facts and cells"},
    tools=[
        Tool("map.get", facts, scope="map:read", summary="The floor map's name, size, resolution and origin", robot=True),
        Tool("map.cell", cell, scope="map:read", summary="What the map says at a point (metres): floor, in the way, or not seen", robot=True),
    ],
    resources=[Resource("facts", facts, scope="map:read", summary="The floor map's facts", robot=True)],
    check=check,
)
