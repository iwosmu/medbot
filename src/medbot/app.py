"""The web server: the page, the drive socket, stop, stand/sit, and the video session.

It listens on 127.0.0.1 only and has no login. Because of that it checks
Host and Origin on every request that can move the robot: without that
check, any web page open in this browser could drive it.

With --fleet (an `auth` here, PR #38) the medic fleet is on: a medic signs
in to see it and verifies each robot before commanding it (fleet_auth.py).
A stop never waits for that: a stop route (fleet.STOPS, also with a trailing
slash) needs only the Host and Origin check, as without --fleet, and sends the
stop with no session and after the verification ended (docs/FLEET_SETUP.md,
tests/test_fleet_stops.py).
"""

from __future__ import annotations

import gzip
import json
import logging
import struct
import zlib
from contextlib import asynccontextmanager
from pathlib import Path

import yaml

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .drive import POSTURE_PAUSE_S, STATES, Busy, Driver, Moving, NotWaiting, TooSoon
from .events import Events
from .fleet import PRIMARY, Fleet, is_stop
from .fleet_drill_reports import mount_drill_reports
from .fleet_scans import mount_scans
from .fleet_sites import SITES, SimulatedLink
from .fleet_twins import mount_site_twins
from .files import MB, checked, read_text
from .hub import mount_hub
from .lite3 import Lite3Link
from .links import Links, Network
from .panel import PanelContext, mount_panel, scratch_data_dir
from .nav.odom import RobotOdom, add_routes as add_robot_routes
from .nav.walk import RealWalk, WalkRules, add_routes as add_walk_routes
from .detect.person import PersonDetector
from .search.real import Frames, RealSearch, SearchRules, add_routes as add_search_routes
from .nav.phone import PhoneMount
from .phonepose import PhonePose, add_routes as add_pose_routes, read_place_frame
from .video import SESSION_ID, Video
from .voice import mount as mount_voice

log = logging.getLogger("medbot")
STATIC = Path(__file__).parent / "static"
# --fleet: what a request needs. A stop (fleet.STOPS) needs nothing more than on main, Host and Origin: it never waits for a sign-in.
# What moves the robot (or its twin) needs the robot's verification; every other route a signed-in medic.
MOVES_THE_ROBOT = ("/api/pose/", "/api/twin/", "/api/stand-sit", "/api/recovery/", "/api/search/")
# --fleet (PR #43): these need Cerber 01's verification for every method, reads too: the mission log, the links, the call.
FLEET_VERIFIED = ("/api/incidents", "/api/events", "/api/links", "/api/search", "/voice/", "/api/voice")  # a stop is exempt first
# The largest request body medbot reads: a WebRTC offer is a few kB, the alignment under 200 bytes.
MAX_BODY = 64 * 1024


class BodyLimit:
    """Refuses an HTTP request whose body is larger than MAX_BODY (413), before any route reads it."""

    def __init__(self, app, limit: int = MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/api/stop":  # a stop never reads its body, and always goes out
            return await self.app(scope, receive, send)
        parts = scope["path"].strip("/").split("/")
        if scope.get("method") == "POST" and parts[:2] == ["api", "fleet"]:  # the medic fleet (--fleet, PR #38)
            if (len(parts) == 4 and parts[3] in {"clips", "brief", "notes"}) or (len(parts) == 5 and parts[3] == "voice" and parts[4] in {"transcribe", "workspace-transcribe"}):
                return await self.app(scope, receive, send)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.limit):
            return await self._refuse(send)
        # Read the body here, at most limit bytes, also when it comes in chunks with no length; then replay it.
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return  # the client went away
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.limit:
                return await self._refuse(send)
            chunks.append(chunk)
            more = message.get("more_body", False)
        body, sent = b"".join(chunks), False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()  # after the body: a disconnect, when it comes
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)

    @staticmethod
    async def _refuse(send):
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"text/plain"), (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": f"request body larger than {MAX_BODY} bytes".encode()})


SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# What a cell of the map is, as the page gets it: one byte for each cell.
NOT_SEEN, FLOOR, IN_THE_WAY = 0, 1, 2
# A map picture larger than this is refused (the 25 x 23 m scan is far below it).
MAP_PICTURE_MAX_BYTES = 64 * MB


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
    image = (path.parent / meta["image"]).resolve()  # map_server's rule: relative to the YAML file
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
    return {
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


def create_app(
    link: Lite3Link, camera_url: str, port: int, *, deadman_s: float = 0.3, spawn_video: bool = True, map_file: Path | None = None,
    data_dir: Path | None = None,
    phone: PhonePose | None = None,
    robot: RobotOdom | None = None,
    events: Events | None = None,
    auth=None, recorder=None, maps_dir: Path | None = None,  # the medic fleet: on when auth is given (--fleet)
    walk_rules: WalkRules | None = None,
    search_rules: SearchRules | None = None,
    search_camera: str | None = None,
    network: Network | None = None,
) -> FastAPI:
    simulation = isinstance(link, SimulatedLink)
    if simulation:
        # A preview may share a laptop with an active robot station.
        spawn_video = False
        walk_rules, search_rules = WalkRules(), SearchRules()
    driver = Driver(link, deadman_s=deadman_s, events=events)
    floor_map = load_map(map_file) if map_file else None
    cells_gz = gzip.compress(floor_map["cells"], 6) if floor_map else b""
    private = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}  # no other page may embed the map
    video = Video(camera_url)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    def trusted(headers) -> bool:
        origin = headers.get("origin")
        return headers.get("host") in hosts and (origin is None or origin in origins)

    # The medic fleet (PR #38): only with an auth (--fleet). Without it medbot is as it was: no sign-in.
    fleet = Fleet(trusted, driver, video, auth=auth, recorder=recorder) if auth is not None else None

    def guard(request: Request) -> None:
        if not trusted(request.headers):
            raise HTTPException(403, "wrong host or origin")
        if fleet is not None and not is_stop(request.method, request.url.path):
            # What can move the robot needs its verification, and so do the mission log, the links and the call
            # (FLEET_VERIFIED); the rest a signed-in medic. A stop: neither.
            path = request.url.path
            if path.startswith(FLEET_VERIFIED) or (request.method not in ("GET", "HEAD") and path.startswith(MOVES_THE_ROBOT)):
                fleet.require_robot(request, PRIMARY)
            else:
                fleet.require_app(request)

    def emit(kind: str, **attrs) -> None:
        """A fleet telemetry event (fleet_events.py); nothing without --fleet. Called after the robot's command."""
        if fleet is not None:
            fleet.emit(PRIMARY, kind, **attrs)

    # The operator panel (/panel): a simulation and a viewer, see medbot.panel. With no data_dir, a scratch folder.
    ctx = PanelContext(guard=guard, trusted=trusted, floor_map=floor_map, map_file=map_file, data_dir=data_dir or scratch_data_dir())
    if fleet is not None:
        ctx.session_allowed = fleet.auth.authenticated
        ctx.control_allowed = lambda connection: fleet.auth.robot_allowed(connection, PRIMARY)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        driver.start()
        if spawn_video:
            video.start()
        if phone and not simulation:  # the fleet preview (SimulatedLink) shares the laptop with a station
            await phone.start()  # listens for the phone's pose; sends only the ack back to the phone
        if robot and not simulation:
            await robot.start()  # reads the robot's odometry lines (--robot-odom); sends nothing
        try:
            if fleet is not None:
                await fleet.start()
            for begin in ctx.startup:
                await begin()
            yield
        finally:
            if phone:
                phone.close()
            if robot:
                robot.close()
            await search.close()  # a real search stops before its walk: it must not start another leg
            await walk.close()  # a real walk ends with its stop before the Driver closes
            await driver.close()  # a stop goes out if the robot was moving
            try:
                if fleet is not None:
                    await fleet.close()  # after the robot's stop: telemetry never delays it
            finally:
                await video.close()
            for end in ctx.shutdown:  # after the robot's stop: the panel's code never delays it
                await end()

    app = FastAPI(title="medbot", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    if fleet is not None:
        fleet.mount(app)
        mount_drill_reports(app, fleet)
        site_floor = mount_scans(app, fleet.require_app, map_file, maps_dir if maps_dir is not None else Path("maps"))
        ctx.shutdown.append(mount_site_twins(app, fleet, site_floor))
    app.state.fleet = fleet
    app.state.driver = driver
    # What is connected now (links.py): read from the states above, never measured twice. app.state.links.scan: phonescan.mount.
    links = app.state.links = Links(link, driver, video, video_on=spawn_video, phone=phone, robot=robot, network=network)

    @app.middleware("http")
    async def no_framing(request: Request, call_next):
        # The guard trusts a request from medbot's own page. A page framed by another site is still
        # medbot's own page, so a click there would pass it: no other page may frame medbot.
        response = await call_next(request)
        content_policy = response.headers.get("Content-Security-Policy")
        response.headers.update(SECURITY_HEADERS)
        if content_policy:  # a page with its own policy (the fleet's) keeps it, and no frame either
            response.headers["Content-Security-Policy"] = content_policy + "; frame-ancestors 'none'"
        return response

    app.add_middleware(BodyLimit)  # outermost: the limit holds before anything reads a body
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    if fleet is None:

        @app.get("/")
        async def page() -> FileResponse:
            return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    else:  # --fleet: the fleet workspace at /, the drive page at /console once Cerber 01 is verified

        @app.get("/workspace")
        async def planner(site: str | None = None):
            target = f"/panel?site={site}" if site in SITES else "/panel"
            return RedirectResponse(target, status_code=307)

        @app.get("/")
        async def workspace() -> FileResponse:
            return FileResponse(STATIC / "fleet.html")

        @app.get("/console")
        async def console(request: Request) -> FileResponse:
            fleet.require_robot(request, PRIMARY)
            return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/status")
    async def status(request: Request) -> dict:
        if fleet is not None:
            fleet.require_robot(request, PRIMARY)
            grant = fleet.auth.robot_grant(request, PRIMARY)
        else:
            guard(request)
        s = link.full_stick
        state = link.robot_state if link.heard else None  # a state from before the link went says nothing
        camera = await video.status()
        if fleet is not None:
            if fleet.auth.robot_grant(request, PRIMARY) != grant:
                raise HTTPException(403, "Robot verification expired")
            camera_event = "camera_unavailable" if not camera["ok"] else "camera_ready" if camera["streaming"] else "camera_idle"
            if getattr(app.state, "primary_camera_status", None) != camera_event:
                app.state.primary_camera_status = camera_event
                emit(camera_event, source="mediamtx")
        return {
            # After a lost link: what the watchdog does, and how much of what we send is acked.
            # leg: the leg of a walk back ("back", "listen"); 0 in the pause before the first leg, and in the other states.
            "recovery": {"state": STATES[state] if state is not None and state < len(STATES) else None, "leg": link.robot_leg if state is not None else 0, "quality": link.quality},
            "robot": {"host": link.address[0], "port": link.address[1], "auto_mode": link.auto_mode, "relay": link.relay},
            # ok: the last write left this laptop on the robot's network.
            # heard: relay only, the watchdog on the robot acked lately.
            "link": {"ok": driver.link_ok, "error": link.last_error, "heard": link.heard},
            "driving": driver.owner is not None,
            "moving": driver.moving,
            "applied": driver.applied,
            "full_stick": {"vx": s.vx, "vy": s.vy, "yaw": s.yaw},
            "deadman_ms": round(driver.deadman_s * 1000),
            "camera": camera,
        }

    @app.get("/api/links")
    async def links_now(request: Request) -> JSONResponse:
        """Every link of the system, and whether it is up at this moment (links.py)."""
        guard(request)
        result = await links.snapshot()
        guard(request)  # --fleet: a verification that ended while the links were read refuses the answer
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    # --- the floor map ----------------------------------------------------------

    # The panel's map: the one medbot started with, until a scan from the phone makes a new one (ctx.use_map).
    # "version" goes up with each new map, "model_rev" each time the model beside it may have changed.
    packed = {"version": 0, "cells": cells_gz}

    @app.get("/api/map")
    async def map_facts(request: Request) -> dict:
        guard(request)
        if ctx.floor_map is None:
            return {"map": None}
        facts = {k: v for k, v in ctx.floor_map.items() if k not in ("file", "cells")}
        return {"map": facts | {"image": "/api/map/image", "cells": "/api/map/cells", "version": ctx.map_version, "model_rev": ctx.model_rev}}

    def the_map(request: Request) -> dict:
        guard(request)
        if ctx.floor_map is None:
            raise HTTPException(404, "no map loaded: start medbot with --map")
        return ctx.floor_map

    @app.get("/api/map/cells")
    async def map_cells_route(request: Request) -> Response:
        """One byte for each cell, the top row first: 0 not seen, 1 floor seen, 2 in the way."""
        floor = the_map(request)
        if packed["version"] != ctx.map_version:
            packed["version"], packed["cells"] = ctx.map_version, gzip.compress(floor["cells"], 6)
        return Response(packed["cells"], media_type="application/octet-stream", headers={**private, "Content-Encoding": "gzip"})

    @app.get("/api/map/image")
    async def map_image(request: Request) -> FileResponse:
        # Not under /static: these routes have the guard.
        return FileResponse(the_map(request)["file"], media_type="image/png", headers=private)

    add_pose_routes(app, guard, phone, map_file, robot)  # the phone's position on the map: /api/pose; by itself on a map from our app
    add_robot_routes(app, guard, robot, phone)  # the robot's own odometry on the map: "The robot is here", "From the phone"
    # A real walk to a clicked point (nav/walk.py): off unless walk_rules.allowed (--allow-walk).
    walk_floor, walk_floor_why = None, None
    if map_file is not None and (walk_rules or WalkRules()).allowed:
        try:
            from .nav.floor import FloorMap

            walk_floor = FloorMap.load(map_file)
        except ValueError as e:
            walk_floor_why = f"the map cannot be planned on: {e}"
    walk_place = read_place_frame(map_file) if walk_floor is not None else None
    walk = RealWalk(driver, walk_floor, phone, robot, walk_rules or WalkRules(), emit=lambda kind, data: ctx.emit(kind, data),
                    mount=robot.mount if robot else PhoneMount(), floor_why=walk_floor_why, map_file=map_file,
                    map_place=walk_place.place if walk_place else None)  # fmt: skip
    def primary_grant(connection) -> str:
        """--fleet: the robot verification of this connection, rechecked during a walk; HTTPException when there is none."""
        fleet.require_app(connection)
        grant = fleet.auth.robot_grant(connection, PRIMARY)
        if grant is None:
            raise HTTPException(403, "Verify access to this robot")
        return grant

    add_walk_routes(app, guard, trusted, walk, grant=primary_grant if fleet is not None else None)
    # A real search (search/real.py): legs of real walks, the person detector on the camera. Off unless search_rules.allowed
    # (--allow-search, which needs --allow-walk). The camera stream is opened only while a search runs.
    search = RealSearch(walk, lambda: Frames(search_camera or camera_url), PersonDetector, search_rules or SearchRules(),
                        emit=lambda kind, data: ctx.emit(kind, data), report=lambda find: ctx.report_find(find))  # fmt: skip
    walk.search = search
    add_search_routes(app, guard, search)

    @app.post("/api/stop")
    async def stop(request: Request) -> JSONResponse:
        guard(request)  # with --fleet too: Host and Origin only, never a sign-in (STOPS)
        sent = driver.stop()
        emit("stop_commanded")
        return JSONResponse({"sent": sent, "error": link.last_error}, status_code=200 if sent else 503)

    @app.post("/api/stand-sit")
    async def stand_sit(request: Request) -> JSONResponse:
        guard(request)
        try:
            sent = driver.stand_sit()
            emit("posture_toggle_commanded" if sent else "drive_rejected")
        except Moving:
            raise HTTPException(409, "the robot is walking: stop it first") from None
        except Busy as e:
            raise HTTPException(409, f"not now: {e}") from None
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
        grant = fleet.auth.robot_grant(request, PRIMARY) if fleet is not None else None
        try:
            body = await request.json()
            guard(request)  # --fleet: the verification may have ended while the body came
            # --fleet: the Driver stops the probe when this verification ends before the probe does (drive.py).
            verified = (lambda: fleet.auth.robot_grant(request, PRIMARY) == grant) if fleet is not None else None
            sent = driver.probe(body["vx"], body["vy"], body["seconds"], verified=verified)
        except NotWaiting:
            raise HTTPException(409, "the robot did not ask") from None
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "vx and vy from -1 to 1, seconds from 1 to 10") from None
        return JSONResponse({"sent": sent, "error": link.last_error}, status_code=200 if sent else 503)

    @app.websocket("/ws/drive")
    async def drive(ws: WebSocket) -> None:
        if fleet is not None:  # the socket needs Cerber 01's verification; it closes (4403) and stops the robot when that ends
            await fleet.drive(ws, PRIMARY)
            return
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
        if fleet is not None:
            fleet.require_robot(request, PRIMARY)
            grant = fleet.auth.robot_grant(request, PRIMARY)
            if session is not None and (not fleet.media.get(session) or fleet.media[session][1] != grant):
                raise HTTPException(404, "Unknown video session")
        else:
            guard(request)
        if session is not None and not SESSION_ID.match(session):
            raise HTTPException(404, "no such video session")
        passed = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "if-match")}
        body = await request.body() if fleet is None else await fleet.bounded_body(request, 256_000)
        if fleet is not None and fleet.auth.robot_grant(request, PRIMARY) != grant:
            raise HTTPException(403, "Robot verification expired")
        try:
            r = await video.whep(method, session, body, passed)
        except Exception as e:  # MediaMTX missing or not up yet
            raise HTTPException(503, f"no video server: {type(e).__name__}") from None
        headers = {k: r.headers[k] for k in ("content-type", "etag", "accept-patch") if k in r.headers}
        if "location" in r.headers:
            key = r.headers["location"].rstrip("/").rsplit("/", 1)[-1]
            if not SESSION_ID.fullmatch(key):
                raise HTTPException(502, "Invalid media signaling response")
            headers["Location"] = "/whep/" + key
            if fleet is not None and method == "POST" and r.status_code == 201:
                fleet.media[key] = (request, grant)  # ended by the fleet when the verification ends
                if fleet.auth.robot_grant(request, PRIMARY) != grant:
                    await fleet._end_media(key)
                    raise HTTPException(403, "Robot verification expired")
                emit("camera_view_started")
        if fleet is not None and method == "DELETE" and session and r.is_success:
            fleet.media.pop(session, None)
            emit("camera_view_ended")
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

    # The voice link, issue #6: the call card's routes, and the interview as text. The log is asked for at each
    # event, not now: incidents puts the real one into ctx when the panel is mounted, below.
    mount_voice(app, guard, ctx.shutdown, data_dir=ctx.data_dir, emit=lambda kind, data: ctx.emit(kind, data))
    mount_panel(app, ctx)
    mount_hub(app, ctx, phone=phone, port=port)  # /api/v1, /mcp/, /hub: read and append only, never the robot (docs/ARCHITECTURE.md)
    if fleet is not None:
        fleet.bind_native(phone=phone, odom=robot, store=app.state.incidents)
        ctx.on_map.append(lambda: fleet.native.use_store(app.state.incidents))  # a scan's new map: the new mission log
    return app
