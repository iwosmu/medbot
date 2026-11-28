"""The web server: the page, the drive socket, stop, stand/sit, and the video session.

It listens on 127.0.0.1 only and has no login. Because of that it checks
Host and Origin on every request that can move the robot: without that
check, any web page open in this browser could drive it.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .drive import POSTURE_PAUSE_S, Driver, Moving, NotWaiting, TooSoon
from .lite3 import Lite3Link
from .video import SESSION_ID, Video

log = logging.getLogger("medbot")
STATIC = Path(__file__).parent / "static"
# The watchdog's states, as the page gets them.
STATES = ("drive", "back", "wait", "probe")


def create_app(link: Lite3Link, camera_url: str, port: int, *, deadman_s: float = 0.3, spawn_video: bool = True) -> FastAPI:
    driver = Driver(link, deadman_s=deadman_s)
    video = Video(camera_url)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    def trusted(headers) -> bool:
        origin = headers.get("origin")
        return headers.get("host") in hosts and (origin is None or origin in origins)

    def guard(request: Request) -> None:
        if not trusted(request.headers):
            raise HTTPException(403, "wrong host or origin")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        driver.start()
        if spawn_video:
            video.start()
        try:
            yield
        finally:
            await driver.close()  # a stop goes out if the robot was moving
            await video.close()

    app = FastAPI(title="medbot", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.driver = driver
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    async def page() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/status")
    async def status(request: Request) -> dict:
        guard(request)
        s = link.full_stick
        state = link.robot_state if link.heard else None  # a state from before the link went says nothing
        return {
            # After a lost link: what the watchdog does, and how much of what we send is acked.
            "recovery": {"state": STATES[state] if state is not None and state < len(STATES) else None, "quality": link.quality},
            "robot": {"host": link.address[0], "port": link.address[1], "auto_mode": link.auto_mode, "relay": link.relay},
            # ok: the last write left this laptop on the robot's network.
            # heard: relay only, the watchdog on the robot acked lately.
            "link": {"ok": driver.link_ok, "error": link.last_error, "heard": link.heard},
            "driving": driver.owner is not None,
            "moving": driver.moving,
            "applied": driver.applied,
            "full_stick": {"vx": s.vx, "vy": s.vy, "yaw": s.yaw},
            "deadman_ms": round(driver.deadman_s * 1000),
            "camera": await video.status(),
        }

    @app.post("/api/stop")
    async def stop(request: Request) -> JSONResponse:
        guard(request)
        sent = driver.stop()
        return JSONResponse({"sent": sent, "error": link.last_error}, status_code=200 if sent else 503)

    @app.post("/api/stand-sit")
    async def stand_sit(request: Request) -> JSONResponse:
        guard(request)
        try:
            sent = driver.stand_sit()
        except Moving:
            raise HTTPException(409, "the robot is walking: stop it first") from None
        except TooSoon:
            raise HTTPException(409, f"sent less than {POSTURE_PAUSE_S:.0f} s ago: wait for the robot") from None
        return JSONResponse({"sent": sent, "error": link.last_error}, status_code=200 if sent else 503)

    @app.post("/api/recovery/resume")
    async def recovery_resume(request: Request) -> JSONResponse:
        guard(request)
        try:
            sent = driver.resume()
        except NotWaiting:
            raise HTTPException(409, "the robot did not ask") from None
        return JSONResponse({"sent": sent, "error": link.last_error}, status_code=200 if sent else 503)

    @app.post("/api/recovery/probe")
    async def recovery_probe(request: Request) -> JSONResponse:
        guard(request)
        try:
            body = await request.json()
            sent = driver.probe(body["vx"], body["vy"], body["seconds"])
        except NotWaiting:
            raise HTTPException(409, "the robot did not ask") from None
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "vx and vy from -1 to 1, seconds from 1 to 10") from None
        return JSONResponse({"sent": sent, "error": link.last_error}, status_code=200 if sent else 503)

    @app.websocket("/ws/drive")
    async def drive(ws: WebSocket) -> None:
        await ws.accept()
        if not trusted(ws.headers):
            await ws.close(code=4403)
            return
        if not driver.take(ws):
            await ws.close(code=4409)  # another tab drives
            return
        s = link.full_stick
        await ws.send_json({"t": "hello", "full_stick": {"vx": s.vx, "vy": s.vy, "yaw": s.yaw}, "deadman_ms": round(driver.deadman_s * 1000)})
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                    kind = msg.get("t")
                    if kind == "cmd":
                        ok = driver.command(ws, msg["vx"], msg["vy"], msg["yaw"])
                    elif kind == "stop":
                        ok = driver.stop()
                    elif kind == "ping":
                        continue
                    else:
                        raise ValueError(kind)
                except (ValueError, KeyError, TypeError, AttributeError):
                    await ws.send_json({"t": "rejected", "reason": "invalid"})
                    continue
                if not ok:
                    await ws.send_json({"t": "link", "ok": False, "error": link.last_error})
        except WebSocketDisconnect:
            pass
        finally:
            driver.leave(ws)  # stops the robot if this tab had it moving

    # --- live video: WHEP, passed on to MediaMTX -----------------------------

    async def _whep(request: Request, method: str, session: str | None) -> Response:
        guard(request)
        if session is not None and not SESSION_ID.match(session):
            raise HTTPException(404, "no such video session")
        passed = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "if-match")}
        try:
            r = await video.whep(method, session, await request.body(), passed)
        except Exception as e:  # MediaMTX missing or not up yet
            raise HTTPException(503, f"no video server: {type(e).__name__}") from None
        headers = {k: r.headers[k] for k in ("content-type", "etag", "accept-patch") if k in r.headers}
        if "location" in r.headers:
            headers["Location"] = "/whep/" + r.headers["location"].rstrip("/").rsplit("/", 1)[-1]
        return Response(r.content, status_code=r.status_code, headers=headers)

    @app.post("/whep")
    async def whep_offer(request: Request) -> Response:
        return await _whep(request, "POST", None)

    @app.patch("/whep/{session}")
    async def whep_patch(request: Request, session: str) -> Response:
        return await _whep(request, "PATCH", session)

    @app.delete("/whep/{session}")
    async def whep_delete(request: Request, session: str) -> Response:
        return await _whep(request, "DELETE", session)

    return app
