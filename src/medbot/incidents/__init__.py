"""Incidents, the mission log and the wifi probe: a stub until that package (T3) is here.

It holds the addresses of docs/panel/CONTRACTS.md §5: the six types are
real, the lists are empty, there is no wifi reading, and every route that
would change something answers 501. Replace this file; keep mount(app, ctx),
and set ctx.emit and ctx.access_point in it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Request

if TYPE_CHECKING:  # medbot.panel imports this module: the other way round only for the type
    from ..panel import PanelContext

TYPES = [
    {"type": "fire", "label": "Fire", "plural": "Fires"},
    {"type": "casualty", "label": "Injured person", "plural": "Injured people"},
    {"type": "hazard", "label": "Hazard", "plural": "Hazards"},
    {"type": "blocked", "label": "Blocked path", "plural": "Blocked paths"},
    {"type": "access_point", "label": "Access point", "plural": "Access points"},
    {"type": "note", "label": "Note", "plural": "Notes"},
]


def mount(app: FastAPI, ctx: PanelContext) -> None:
    @app.get("/api/incident-types")
    async def incident_types(request: Request) -> list[dict]:
        ctx.guard(request)
        return TYPES

    @app.get("/api/incidents")
    async def incident_list(request: Request) -> dict:
        ctx.guard(request)
        return {"incidents": []}

    @app.get("/api/events")
    async def event_list(request: Request) -> dict:
        ctx.guard(request)
        return {"events": [], "last": 0}

    @app.get("/api/wifi")
    async def wifi(request: Request) -> dict:
        ctx.guard(request)
        return {"wifi": None}

    async def not_built(request: Request) -> None:
        ctx.guard(request)
        raise HTTPException(501, "incidents are not built yet")

    app.add_api_route("/api/incidents", not_built, methods=["POST"])
    app.add_api_route("/api/incidents/{id}", not_built, methods=["PATCH", "DELETE"])
    app.add_api_route("/api/events/export", not_built, methods=["GET"])
