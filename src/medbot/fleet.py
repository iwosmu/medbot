"""Fleet application boundary. Demo sites never share a hardware transport."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import sqlite3
import time
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import fleet_partners as partners
from .drive import Driver, Moving, TooSoon
from .fleet_auth import FleetAuth
from .fleet_events import FleetRecorder
from .fleet_handoffs import mount_handoffs
from .fleet_media import mount_clips
from .fleet_native import NativeTelemetry
from .fleet_notes import mount_notes
from .fleet_pose import GPS_FRESH_SECONDS, GPS_PATH, POSE_PATH, mount_station_pose
from .fleet_sites import SITES, SimulatedLink
from .fleet_voice import mount_voice

STATIC = Path(__file__).parent / "static"
PRIMARY = "cerber"
# The stop routes (medbot.app, and the fleet's own stop of each real robot): they pass the sign-in, a stop never
# waits for one. Here so app and fleet share it. A simulated robot's stop stays behind its verification.
STOPS = frozenset(
    {"/api/stop", "/api/walk/stop", "/api/search/stop", "/api/lead/stop"}
    | {f"/api/fleet/{key}/stop" for key, site in SITES.items() if not site.simulated}
)


def is_stop(method: str, path: str) -> bool:
    """A POST to a stop route. "/api/stop/" too: the router sends it on to /api/stop, so it must pass as well."""
    return method == "POST" and (path.rstrip("/") or "/") in STOPS


class BriefInput(BaseModel):
    observation: str = Field(default="", max_length=400)
    image_base64: str = Field(default="", max_length=1_400_000)
    drill_consent: bool = False


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=600)


class PublicPin(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class DeviceFix(PublicPin):
    origin: Literal["device_gps"]
    observed_ms: int = Field(ge=0, le=2**48)
    accuracy_m: float = Field(ge=0, le=10000)

    def public_pin(self):
        age = time.time() - self.observed_ms / 1000
        if not -1 <= age < GPS_FRESH_SECONDS:
            raise HTTPException(422, "That device location has expired. Request a new fix.")
        return {
            **self.model_dump(exclude={"observed_ms"}),
            "observed_at": datetime.fromtimestamp(self.observed_ms / 1000, UTC).isoformat(),
            "age_s": round(max(0, age), 1),
            "fix_stale": False,
        }


class Fleet:
    def __init__(self, trusted, primary_driver, video, *, auth=None, recorder=None):
        self.trusted = trusted
        self.auth = auth if auth is not None else FleetAuth.from_env()
        self.recorder = recorder if recorder is not None else FleetRecorder.from_env()
        self.video = video
        self.drivers = {PRIMARY: primary_driver}
        self.drivers.update(
            {
                key: Driver(SimulatedLink())
                for key, site in SITES.items()
                if site.simulated
            }
        )
        self.missions = {key: uuid4().hex for key in SITES}
        self.research = {}
        self.media = {}
        self._monitor = None
        self._service_calls = set()
        self.native = None

    def bind_native(self, *, phone, odom, store):
        self.native = NativeTelemetry(
            partial(self.emit, PRIMARY), phone=phone, odom=odom, store=store
        )

    def emit(self, robot_id, kind, **attrs):
        self.recorder.record(self.missions[robot_id], robot_id, kind, **attrs)

    def site_details(self, site, station_map=None):
        simulated = isinstance(self.drivers[site.robot_id].link, SimulatedLink)
        details = {**site.public(), "simulated": simulated, "map_control": simulated}
        if site.robot_id == PRIMARY:
            details["planning_map_name"] = station_map["name"] if station_map else None
        return details

    def require_app(self, request):
        if not self.trusted(request.headers):
            raise HTTPException(403, "wrong host or origin")
        if not self.auth.authenticated(request):
            raise HTTPException(401, "Medic sign-in required")

    def require_robot(self, request, robot_id):
        self.require_app(request)
        if robot_id not in SITES:
            raise HTTPException(404, "Unknown robot")
        if not self.auth.robot_allowed(request, robot_id):
            raise HTTPException(403, "Verify access to this robot")

    async def bounded_body(self, request, limit):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                raise HTTPException(413, "Input exceeds the size limit")
            data.extend(chunk)
        return bytes(data)

    async def start(self):
        await self.recorder.start()
        for key, driver in self.drivers.items():
            driver.on_deadman = partial(self.emit, key, "drive_timeout")
            driver.on_relay_change = partial(self.emit, key)
            driver.on_auto_event = partial(self.emit, key, source="nav_follower")
            if key != PRIMARY:
                driver.start()
            self.emit(key, "mission_started")
        if self.native is not None:
            self.native.start()
        self._monitor = asyncio.create_task(self._watch_media())

    async def close(self):
        if self.native is not None:
            await self.native.close()
        if self._monitor:
            self._monitor.cancel()
            await asyncio.gather(self._monitor, return_exceptions=True)
        for key in list(self.media):
            await self._end_media(key)
        for key, driver in self.drivers.items():
            if key != PRIMARY:
                await driver.close()
            self.emit(key, "mission_ended")
        await self.recorder.stop()

    async def _end_media(self, key):
        if key not in self.media:
            return
        try:
            result = await self.video.whep("DELETE", key, b"", {})
            if result.status_code not in (200, 204, 404, 410):
                return
        except (httpx.HTTPError, RuntimeError, OSError):
            # Keep ownership and retry on the next monitor pass.
            return
        self.media.pop(key, None)
        self.emit(PRIMARY, "camera_view_ended")

    async def _watch_media(self):
        while True:
            await asyncio.sleep(0.4)
            expired = [
                key
                for key, (request, grant) in self.media.items()
                if self.auth.robot_grant(request, PRIMARY) != grant
            ]
            await asyncio.gather(*(self._end_media(key) for key in expired))

    async def drive(self, ws: WebSocket, robot_id: str):
        await ws.accept()
        if (
            robot_id not in self.drivers
            or not self.trusted(ws.headers)
            or not self.auth.robot_allowed(ws, robot_id)
        ):
            await ws.close(code=4403)
            return
        driver = self.drivers[robot_id]
        if not driver.take(ws):
            await ws.close(code=4409)
            return
        ticket = self.auth.claim_drive(ws, robot_id)
        if not ticket:
            driver.leave(ws)
            await ws.close(code=4403)
            return
        stick = driver.link.full_stick
        self.emit(robot_id, "driver_connected")
        last_trace = 0.0
        try:
            await ws.send_json(
                {
                    "t": "hello",
                    "full_stick": {"vx": stick.vx, "vy": stick.vy, "yaw": stick.yaw},
                    "deadman_ms": round(driver.deadman_s * 1000),
                }
            )
            while True:
                if not self.auth.drive_valid(ws, robot_id, ticket):
                    driver.leave(ws)  # the stop first, if it moves; then the page hears why
                    await ws.close(code=4403)
                    break
                try:
                    raw = await asyncio.wait_for(ws.receive_text(), timeout=0.25)
                except TimeoutError:
                    continue
                if not self.auth.drive_valid(ws, robot_id, ticket):
                    # The verification ended: no command is taken. The robot stops first if it moves, then the socket closes.
                    driver.leave(ws)
                    await ws.close(code=4403)
                    break
                try:
                    message = json.loads(raw)
                    kind = message.get("t")
                    if kind == "cmd":
                        ok = driver.command(
                            ws, message["vx"], message["vy"], message["yaw"]
                        )
                        if ok:
                            x, y, yaw = driver.applied or (0.0, 0.0, 0.0)
                            self.emit(robot_id, "drive_commanded", vx=x, vy=y, yaw=yaw)
                            if (
                                SITES[robot_id].simulated
                                and time.monotonic() - last_trace >= 0.25
                            ):
                                px, py, _ = driver.link.pose()
                                self.emit(
                                    robot_id, "simulated_position", x=px, y=py, z=0.0
                                )
                                last_trace = time.monotonic()
                    elif kind == "stop":
                        ok = driver.stop()
                        self.emit(robot_id, "stop_commanded")
                    elif kind == "ping":
                        continue
                    else:
                        raise ValueError("unknown message")
                except (KeyError, ValueError, TypeError, AttributeError):
                    self.emit(robot_id, "drive_rejected")
                    await ws.send_json({"t": "rejected", "reason": "invalid"})
                    continue
                if not ok:
                    self.emit(robot_id, "drive_rejected")
                    await ws.send_json(
                        {"t": "link", "ok": False, "error": driver.link.last_error}
                    )
        except WebSocketDisconnect:
            pass
        finally:
            driver.leave(ws)
            self.auth.release_drive(ws, robot_id, ticket)
            self.emit(robot_id, "driver_disconnected")

    def mount(self, app: FastAPI):
        self.auth.mount(
            app,
            self.trusted,
            SITES.__contains__,
            simulated=lambda robot_id: isinstance(
                self.drivers[robot_id].link, SimulatedLink
            ),
        )
        mount_clips(app, self)
        mount_voice(app, self)
        mount_notes(app, self)
        self.handoffs = mount_handoffs(app, self)
        self.station_pose = mount_station_pose(app, self)

        @app.middleware("http")
        async def protect(request: Request, call_next):
            path = request.url.path
            public = (
                path
                in {
                    "/login",
                    "/static/fleet-login.html",
                    "/static/fleet-login.js",
                    "/static/fleet-login.css",
                    "/favicon.ico",
                }
                or path.startswith("/api/auth/")
                or (request.method == "POST" and path in {POSE_PATH, GPS_PATH})
                # A stop never waits for a sign-in: Host and Origin only, as without --fleet.
                or is_stop(request.method, path)
                # The hub's agent doors carry their own scoped token (docs/ARCHITECTURE.md); the /hub page does not.
                or path.startswith(("/api/v1/", "/mcp/")) or path in ("/api/v1", "/mcp")
            )
            if not self.trusted(request.headers):
                return JSONResponse({"detail": "wrong host or origin"}, status_code=403)
            # The native hub is also used by trusted local machine clients. Its token
            # carries its own scopes and robot allowlist and cannot open the medic UI.
            if path in {"/api/v1", "/mcp"} or path.startswith(("/api/v1/", "/mcp/")):
                hub = getattr(app.state, "hub", None)
                kind, _, token = request.headers.get("authorization", "").partition(" ")
                if (
                    hub is not None
                    and kind.lower() == "bearer"
                    and hub.tokens.verify(token) is not None
                ):
                    public = True
            if not public and not self.auth.authenticated(request):
                if request.method == "GET" and "text/html" in request.headers.get(
                    "accept", ""
                ):
                    return RedirectResponse("/login", status_code=303)
                return JSONResponse(
                    {"detail": "Medic sign-in required"}, status_code=401
                )
            if path in {"/static/panel/index.html", "/static/panel/site.html"}:
                return RedirectResponse(request.url.replace(path="/panel"), status_code=307, headers={"Cache-Control": "no-store"})
            if path == "/static/index.html" and not self.auth.robot_allowed(
                request, PRIMARY
            ):
                return JSONResponse(
                    {"detail": "Verify access to this robot"}, status_code=403
                )
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            if request.method == "POST" and path.startswith("/api/auth/"):
                pieces = path.strip("/").split("/")
                if path == "/api/auth/login/verify" and response.status_code == 200:
                    self.emit(PRIMARY, "app_verified")
                if (
                    len(pieces) == 5
                    and pieces[2] == "robots"
                    and pieces[3] in SITES
                    and pieces[4] == "verify"
                ):
                    self.emit(
                        pieces[3],
                        "robot_verified"
                        if response.status_code == 200
                        else "medic_denied",
                    )
            return response

        @app.get("/login")
        async def login():
            return FileResponse(STATIC / "fleet-login.html")

        @app.get("/api/fleet")
        async def listing(request: Request):
            self.require_app(request)
            station_map = app.state.panel.floor_map
            return {
                "sites": [
                    {
                        **self.site_details(s, station_map),
                        "mission_id": self.missions[k],
                        "location_context": self.station_pose.gps_context(s),
                    }
                    for k, s in SITES.items()
                ],
                "telemetry": self.recorder.status(),
            }

        @app.get("/api/fleet/{robot_id}/overview")
        async def overview(robot_id: str, request: Request):
            self.require_app(request)
            if robot_id not in SITES:
                raise HTTPException(404, "Unknown robot")
            site = SITES[robot_id]
            try:
                approved = await self.handoffs.approved(robot_id)
                handoff_status = "available"
            except HTTPException as exc:
                if exc.status_code != 503:
                    raise
                approved, handoff_status = None, "storage unavailable"
            return {
                "site": self.site_details(site, app.state.panel.floor_map),
                "mission_id": self.missions[robot_id],
                "control": self.auth.robot_allowed(request, robot_id),
                "pose": self.drivers[robot_id].link.pose() if site.simulated else None,
                "native_tracking": self.native.snapshot(
                    include_pose=self.auth.robot_allowed(request, robot_id)
                )
                if robot_id == PRIMARY and self.native is not None
                else {},
                "location_context": self.station_pose.gps_context(site),
                "station_pose": self.station_pose.current()
                if robot_id == PRIMARY
                else None,
                "research": self.research.get(robot_id),
                "approved_handoff": approved,
                "handoff_status": handoff_status,
                "events": await self.recorder.timeline(self.missions[robot_id], 80),
                "telemetry": self.recorder.status(),
            }

        @app.get("/api/fleet/{robot_id}/trials")
        async def trials(robot_id: str, request: Request):
            self.require_app(request)
            if robot_id not in SITES:
                raise HTTPException(404, "Unknown robot")
            rows, archive_status = await self.recorder.trial_history(robot_id)
            return {
                "archive_status": archive_status,
                "trials": [
                    {**row, "current": row["mission_id"] == self.missions[robot_id]}
                    for row in rows
                ]
            }

        @app.websocket("/ws/fleet/{robot_id}/drive")
        async def drive(ws: WebSocket, robot_id: str):
            await self.drive(ws, robot_id)

        @app.post("/api/fleet/{robot_id}/stop")
        async def stop(robot_id: str, request: Request):
            if robot_id not in self.drivers:
                raise HTTPException(404, "Unknown robot")
            if not self.trusted(request.headers):
                raise HTTPException(403, "wrong host or origin")
            if not is_stop("POST", request.url.path):
                self.require_robot(request, robot_id)  # a simulated robot: its verification, as before
            # A real robot (STOPS): the stop goes out with no session and after the verification ended.
            ok = self.drivers[robot_id].stop()
            self.emit(robot_id, "stop_commanded")
            return JSONResponse({"sent": ok}, status_code=200 if ok else 503)

        @app.post("/api/fleet/{robot_id}/posture")
        async def posture(robot_id: str, request: Request):
            self.require_robot(request, robot_id)
            try:
                ok = self.drivers[robot_id].stand_sit()
            except (Moving, TooSoon) as exc:
                raise HTTPException(
                    409, "Stop the robot and wait before changing posture"
                ) from exc
            self.emit(robot_id, "posture_toggle_commanded" if ok else "drive_rejected")
            return JSONResponse({"sent": ok}, status_code=200 if ok else 503)

        @app.exception_handler(partners.PartnerError)
        async def partner_error(_request, exc):
            robot_id = _request.path_params.get("robot_id")
            if robot_id in SITES:
                self.emit(robot_id, "provider_error")
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

        @app.post("/api/fleet/{robot_id}/research")
        async def research(robot_id: str, request: Request):
            self.require_app(request)
            if robot_id not in SITES:
                raise HTTPException(404, "Unknown robot")
            if robot_id in self._service_calls:
                raise HTTPException(409, "Venue lookup already running")
            self._service_calls.add(robot_id)
            self.emit(robot_id, "reference_requested")
            try:
                started = time.monotonic()
                site = SITES[robot_id]
                pin = self.station_pose.gps_context(site, for_lookup=True)
                raw = await self.bounded_body(request, 1024)
                try:
                    query = json.loads(raw) if raw else {}
                    if isinstance(query, dict) and query.get("origin") == "device_gps":
                        pin = DeviceFix.model_validate(query).public_pin()
                    elif query != {}:
                        coordinates = PublicPin.model_validate(query)
                        pin = {
                            **coordinates.model_dump(),
                            "origin": "manual_pin",
                            "observed_at": None,
                            "fix_stale": False,
                        }
                except (TypeError, ValueError, RecursionError):
                    raise HTTPException(
                        422,
                        "Supply numeric latitude and longitude, or use the assigned location.",
                    ) from None
                self.require_app(request)
                if pin["origin"] == "unknown":
                    raise HTTPException(422, "Enter public coordinates or wait for a fresh station GPS fix.")
                result = await partners.research_location(pin)
                self.require_app(request)
                try:
                    await self.recorder.save_venue_research(
                        self.missions[robot_id],
                        robot_id,
                        partners.venue_review_evidence(result),
                    )
                except (OSError, sqlite3.Error):
                    raise HTTPException(
                        503, "Could not save the venue lookup. Try again."
                    ) from None
                self.research[robot_id] = result
                self.emit(
                    robot_id,
                    "reference_returned",
                    duration_ms=(time.monotonic() - started) * 1000,
                )
                return result
            finally:
                self._service_calls.discard(robot_id)

        @app.post("/api/fleet/{robot_id}/brief")
        async def brief(robot_id: str, request: Request):
            self.require_app(request)
            if robot_id not in SITES:
                raise HTTPException(404, "Unknown robot")
            try:
                body = BriefInput.model_validate_json(
                    await self.bounded_body(request, 1_410_000)
                )
            except ValidationError:
                raise HTTPException(
                    422, "Invalid mission observation or image"
                ) from None
            if (body.observation or body.image_base64) and not body.drill_consent:
                raise HTTPException(
                    400, "Confirm sharing this nonclinical evidence with Gemini"
                )
            image = None
            grant = None
            if body.image_base64:
                self.require_robot(request, robot_id)
                grant = self.auth.robot_grant(request, robot_id)
                try:
                    image = base64.b64decode(body.image_base64, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise HTTPException(422, "Invalid scene JPEG") from exc
            milestones = await self.recorder.milestones(self.missions[robot_id], robot_id)
            observations = []
            for row in milestones:
                metrics = ", ".join(
                    f"{k}={row[k]}"
                    for k in (
                        "vx",
                        "vy",
                        "yaw",
                        "width",
                        "height",
                        "frame_count",
                        "duration_ms",
                    )
                    if row.get(k) is not None
                )
                observations.append(
                    f"{row['captured_at']} UTC: {row['kind']} ({row['source']}) {metrics}".strip()
                )
            if body.observation.strip():
                observations.append(body.observation.strip())
            sources = (self.research.get(robot_id) or {}).get("sources", [])
            self.require_app(request)
            if grant and self.auth.robot_grant(request, robot_id) != grant:
                raise HTTPException(403, "Robot verification expired")
            result = await partners.logistics_brief(
                (self.research.get(robot_id) or {}).get("venue")
                or SITES[robot_id].location,
                observations,
                sources,
                image_jpeg=image,
            )
            self.require_app(request)
            if grant and self.auth.robot_grant(request, robot_id) != grant:
                raise HTTPException(403, "Robot verification expired")
            self.emit(robot_id, "handoff_ready")
            result["observations"] = {
                f"O{i}": value
                for i, value in enumerate(observations, start=1)
                if f"O{i}" in result["source_ids"]
            }
            result["draft_id"] = self.handoffs.draft(request, robot_id, result, sources)
            return result

        @app.post("/api/fleet/{robot_id}/voice/transcribe")
        async def transcribe(
            robot_id: str, request: Request, drill_consent: bool = False
        ):
            self.require_robot(request, robot_id)
            if not drill_consent:
                raise HTTPException(400, "Confirm sharing this voice turn with Gradium")
            grant = self.auth.robot_grant(request, robot_id)
            audio = await self.bounded_body(request, 576_000)
            if self.auth.robot_grant(request, robot_id) != grant:
                raise HTTPException(403, "Robot verification expired")
            result = await partners.transcribe_drill(audio)
            if self.auth.robot_grant(request, robot_id) != grant:
                raise HTTPException(403, "Robot verification expired")
            self.emit(robot_id, "voice_input")
            return {"text": result}

        @app.post("/api/fleet/{robot_id}/voice/speak")
        async def speak(
            robot_id: str, request: Request, body: Speech, drill_consent: bool = False
        ):
            self.require_robot(request, robot_id)
            if not drill_consent:
                raise HTTPException(400, "Confirm sharing this voice turn with Gradium")
            grant = self.auth.robot_grant(request, robot_id)
            audio = await partners.speak_drill(body.text)
            if self.auth.robot_grant(request, robot_id) != grant:
                raise HTTPException(403, "Robot verification expired")
            self.emit(robot_id, "voice_output")
            return Response(audio, media_type="audio/wav")
