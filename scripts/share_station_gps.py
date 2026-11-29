"""One-shot browser location reporter for a station physically at Cerber 01."""

import argparse
import asyncio
import json
import os
import re
import secrets
import socket
import webbrowser
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

from medbot.fleet_pose import GPS_PATH

HOST = "127.0.0.1"
PAGE = Path(__file__).with_name("station-gps.html")
FIX_KEYS = {"latitude", "longitude", "accuracy_m", "measured_at"}


def reporter(mission, bearer, origin, nonce, gateway):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    accepted = False
    lock = asyncio.Lock()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.headers.get("host") != origin.removeprefix("http://"):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        return response

    @app.get("/")
    async def page():
        return FileResponse(PAGE)

    @app.get("/capture.js")
    async def script():
        return FileResponse(
            PAGE.with_suffix(".js"), media_type="application/javascript"
        )

    @app.post("/fix")
    async def submit(request: Request):
        nonlocal accepted
        supplied = request.headers.get("x-station-request", "").encode()
        if request.headers.get("origin") != origin or not secrets.compare_digest(
            supplied, nonce.encode()
        ):
            raise HTTPException(403, "Open the link from the station terminal.")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "Expected a browser location sample.")
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 512:
                raise HTTPException(413, "The sample exceeds the size limit.")
        try:
            fix = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise HTTPException(422, "Invalid location sample.") from None
        if not isinstance(fix, dict) or fix.keys() != FIX_KEYS:
            raise HTTPException(422, "Expected a timestamp, coordinates and accuracy.")
        async with lock:
            if accepted:
                raise HTTPException(409, "This session already submitted a location.")
            try:
                result = await gateway.post(
                    GPS_PATH,
                    json={**fix, "mission_id": mission},
                    headers={"Authorization": f"Bearer {bearer}"},
                )
            except httpx.RequestError:
                raise HTTPException(
                    503, "The local station gateway is unreachable."
                ) from None
            if result.status_code != 202:
                raise HTTPException(
                    result.status_code if 400 <= result.status_code <= 599 else 502,
                    "The gateway rejected the sample. Check the mission, station credential and measurement time.",
                )
            accepted = True
            return {"accepted": True}

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission", help="Active Cerber 01 mission ID from Activity")
    parser.add_argument(
        "--gateway-port", type=int, required=True, help="Local gateway port"
    )
    args = parser.parse_args()
    token = os.getenv("MEDBOT_STATION_POSE_TOKEN", "")
    if not (
        1 <= args.gateway_port <= 65535
        and re.fullmatch(r"[a-fA-F0-9]{32}", args.mission)
    ):
        parser.error("Use the 32-character mission ID and the local gateway's port.")
    if not re.fullmatch(r"[!-~]{32,512}", token):
        parser.error(
            "Export the gateway's MEDBOT_STATION_POSE_TOKEN in this station terminal."
        )
    asyncio.run(serve(args.mission, token, args.gateway_port))


async def serve(mission, token, gateway_port):
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        origin = f"http://{HOST}:{listener.getsockname()[1]}"
        nonce = secrets.token_urlsafe(32)
        async with httpx.AsyncClient(
            base_url=f"http://{HOST}:{gateway_port}",
            trust_env=False,
            follow_redirects=False,
            timeout=4,
        ) as gateway:
            app = reporter(mission, token, origin, nonce, gateway)
            config = uvicorn.Config(
                app, access_log=False, log_level="error", proxy_headers=False
            )
            server = uvicorn.Server(config)
            url = f"{origin}/#{nonce}"
            print(
                "On the station beside Cerber 01, open this one-use link. It expires in five minutes.",
                flush=True,
            )
            print(url, flush=True)
            loop = asyncio.get_running_loop()
            expire = loop.call_later(300, setattr, server, "should_exit", True)
            launch = loop.call_later(
                0.4,
                lambda: asyncio.create_task(asyncio.to_thread(webbrowser.open, url)),
            )
            try:
                await server.serve(sockets=[listener])
            finally:
                launch.cancel()
                expire.cancel()


if __name__ == "__main__":
    main()
