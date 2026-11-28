"""The simulated Cerber: a stub until the twin package (T2) is here.

It holds the addresses of docs/panel/CONTRACTS.md §4 so the page and the
tests have something to talk to: the REST routes answer 501, and /ws/twin
says hello and closes with 4501. Replace this file; keep mount(app, ctx).

The twin never moves the real robot: no import of medbot.drive or medbot.lite3 here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Request, WebSocket

if TYPE_CHECKING:  # medbot.panel imports this module: the other way round only for the type
    from ..panel import PanelContext

HELLO = {"t": "hello", "v": 1, "robot": {"radius": 0.4, "length": 0.61, "width": 0.37, "v_max": 0.3, "w_max": 0.5}, "scale": 1}
NOT_BUILT = 4501  # the socket's close code for "not built yet", as 501 is for a route


def mount(app: FastAPI, ctx: PanelContext) -> None:
    async def not_built(request: Request) -> None:
        ctx.guard(request)
        raise HTTPException(501, "the twin is not built yet")

    for path in ("/api/twin/state", "/api/twin/walkable"):
        app.add_api_route(path, not_built, methods=["GET"])
    for path in ("/api/twin/goto", "/api/twin/stop", "/api/twin/teleport"):
        app.add_api_route(path, not_built, methods=["POST"])

    @app.websocket("/ws/twin")
    async def twin_socket(ws: WebSocket) -> None:
        await ws.accept()
        if not ctx.trusted(ws.headers):
            await ws.close(code=4403)
            return
        await ws.send_json(HELLO)
        await ws.close(code=NOT_BUILT)
