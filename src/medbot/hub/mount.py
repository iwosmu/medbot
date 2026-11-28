"""mount_hub(app, ctx, ...): the one line create_app calls. It adds /api/v1, /mcp/ and the /hub page.

Nothing here may stop medbot: a bad hub.toml or any error while the hub is
built is logged, and medbot runs without the hub. The hub never sends to the robot.
"""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse


from .core import Hub
from .faces.http import build_api

log = logging.getLogger("medbot.hub")
PAGE = Path(__file__).parent / "page"
PAGE_FILES = {"hub.css": "text/css", "hub.js": "text/javascript"}


def mount_hub(app: FastAPI, ctx, *, phone=None, port: int, points=None) -> Hub | None:
    """Build the hub from the installed plugins and mount its faces. Returns None when it could not be built."""
    try:
        cloud = bool(ctx.map_file and ctx.map_file.with_name(ctx.map_file.stem + ".cloud.json").exists())
        services = {"phone": phone, "floor_map": ctx.floor_map, "store": getattr(app.state, "incidents", None), "cloud": cloud}
        hub = Hub(ctx.data_dir, services=services, points=points)
        api = build_api(hub, ctx.trusted)
    except Exception as e:
        log.error("the hub is off: %s: %s", type(e).__name__, e)
        return None
    app.mount("/api/v1", api)
    mcp = None
    try:
        from mcp.server.transport_security import TransportSecuritySettings
        from .faces.mcp import build_mcp

        mcp = build_mcp(hub, port=port)
        hosts = [f"127.0.0.1:{port}", f"localhost:{port}"]
        security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=[f"http://{h}" for h in hosts])
        mcp_app = mcp.streamable_http_app(streamable_http_path="/", transport_security=security)
        app.mount("/mcp", mcp_app)
    except (ImportError, TypeError) as exc:
        mcp = None
        log.warning("Hub HTTP ready, MCP unavailable: %s", exc)
    app.state.hub = hub

    def use_map():
        cloud = bool(ctx.map_file and ctx.map_file.with_name(ctx.map_file.stem + ".cloud.json").exists())
        hub.use_map(app.state.incidents, ctx.floor_map, cloud)

    ctx.on_map.append(use_map)
    stack = AsyncExitStack()

    async def begin() -> None:
        if mcp is not None:
            await stack.enter_async_context(mcp.session_manager.run())  # a mounted app's own lifespan never runs
        # No event at start: the mission log is the panel's too, and a start is not something that happened in the mission.
        log.info("hub: %s", ", ".join(f"{e['name']} {e['state']}" for e in hub.describe()))
        for e in hub.describe(check=False):
            if e["state"] == "unknown" and hub.entry(e["name"]).error:
                log.warning("plugin %s failed: %s", e["name"], hub.entry(e["name"]).error)

    async def end() -> None:
        await stack.aclose()

    ctx.startup.append(begin)
    ctx.shutdown.append(end)

    @app.get("/hub")
    async def hub_page(request: Request) -> FileResponse:
        ctx.guard(request)
        return FileResponse(PAGE / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/hub/static/{name}")
    async def hub_static(request: Request, name: str) -> FileResponse:
        ctx.guard(request)
        if name not in PAGE_FILES:
            raise HTTPException(404, "no such file")
        return FileResponse(PAGE / name, media_type=PAGE_FILES[name], headers={"Cache-Control": "no-store"})

    @app.get("/hub/api/plugins")
    async def hub_plugins(request: Request) -> JSONResponse:
        """For the /hub page on this laptop (Host/Origin guard, no token): what is installed. Never a secret's value."""
        ctx.guard(request)
        c = hub.config
        return JSONResponse({"hub": {"mission_id": c.mission_id, "robot_id": c.robot_id, "run": c.run, "software": hub.software}, "plugins": hub.describe()}, headers={"Cache-Control": "no-store"})

    return hub
