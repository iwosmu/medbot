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
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import fleet_partners as partners
from .drive import Driver, Moving, TooSoon
from .fleet_auth import FleetAuth
from .fleet_events import FleetRecorder
from .fleet_handoff_context import collect_handoff_context
from .fleet_handoffs import mount_handoffs
from .fleet_media import mount_clips
from .fleet_native import NativeTelemetry
from .fleet_notes import mount_notes
from .fleet_pose import GPS_FRESH_SECONDS, GPS_PATH, POSE_PATH, mount_station_pose
from .fleet_sites import SITES, SimulatedLink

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


class BriefInput(BaseModel):
    observation: str = Field(default="", max_length=400)
    image_base64: str = Field(default="", max_length=1_400_000)
    drill_consent: bool = False
    location: DeviceFix | PublicPin | None = None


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
            details["planning_map_label"] = (
                station_map.get("display_name", station_map["name"])
                if station_map
                else None
            )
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

    async def lookup_venue(self, request, robot_id, mission, location):
        if robot_id in self._service_calls:
            raise HTTPException(
                409, "Venue lookup already running. Try again when it finishes."
            )
        self.require_app(request)
        if isinstance(location, DeviceFix):
            pin = location.public_pin()
        elif location is not None:
            pin = {
                **location.model_dump(),
                "origin": "manual_pin",
                "observed_at": None,
                "fix_stale": False,
            }
        else:
            pin = self.station_pose.gps_context(SITES[robot_id], for_lookup=True)
        if pin["origin"] == "unknown":
            raise HTTPException(
                422,
                "Enter public coordinates in Venue research or wait for a fresh station GPS fix.",
            )
        correlation = request.state.research_id
        self._service_calls.add(robot_id)
        try:
            started = time.monotonic()
            self.recorder.record(
                mission, robot_id, "reference_requested", correlation_id=correlation
            )
            result = await partners.research_location(pin)
            self.require_app(request)
            if self.missions[robot_id] != mission:
                raise HTTPException(
                    409,
                    "The mission changed. Select the current mission and try again.",
                )
            duration_ms = (time.monotonic() - started) * 1000
            try:
                await self.recorder.save_venue_research(
                    mission,
                    robot_id,
                    partners.venue_review_evidence(result),
                    correlation,
                    duration_ms,
                )
            except (OSError, sqlite3.Error):
                # The live response remains usable if historical review storage is down.
                result["archive_status"] = "unavailable"
                self.recorder.record(
                    mission,
                    robot_id,
                    "reference_returned",
                    correlation_id=correlation,
                    duration_ms=duration_ms,
                )
            return result
        finally:
            self._service_calls.discard(robot_id)

    async def start(self):
        await self.recorder.start()
        for key, driver in self.drivers.items():
            driver.on_deadman = partial(self.emit, key, "drive_timeout")
            driver.on_relay_change = partial(self.emit, key)
            driver.on_auto_event = partial(self.emit, key, source="nav_follower")
            if key != PRIMARY:
                driver.start()
            self.emit(
                key, "mission_started",
                source="simulator" if isinstance(driver.link, SimulatedLink) else "station",
            )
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
                "mission_finished": self.drill_reports.finished(robot_id),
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
                # Older clients accept null. Only a new POST to /research serves venue results.
                "research": None,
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
        async def partner_error(request, exc):
            robot_id = request.path_params.get("robot_id")
            if robot_id in SITES:
                mission = getattr(
                    request.state, "research_mission", self.missions[robot_id]
                )
                self.recorder.record(
                    mission,
                    robot_id,
                    "provider_error",
                    correlation_id=getattr(request.state, "research_id", None),
                )
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

        @app.post("/api/fleet/{robot_id}/research")
        async def research(robot_id: str, request: Request):
            self.require_app(request)
            if robot_id not in SITES:
                raise HTTPException(404, "Unknown robot")
            raw = await self.bounded_body(request, 1024)
            try:
                query = json.loads(raw) if raw else {}
                location = None
                if query != {}:
                    model = (
                        DeviceFix
                        if isinstance(query, dict)
                        and query.get("origin") == "device_gps"
                        else PublicPin
                    )
                    location = model.model_validate(query)
            except (TypeError, ValueError, RecursionError):
                raise HTTPException(
                    422,
                    "Supply numeric latitude and longitude, or use the assigned location.",
                ) from None
            request.state.research_mission = mission = self.missions[robot_id]
            request.state.research_id = uuid4().hex
            return await self.lookup_venue(
                request, robot_id, mission, location
            )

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
                    422, "Invalid mission observation, image or location"
                ) from None
            if not body.drill_consent:
                raise HTTPException(
                    400,
                    "Confirm sharing the venue location with Tavily and mission evidence with Gemini.",
                )
            grant = self.auth.robot_grant(request, robot_id)
            image = None
            if body.image_base64:
                self.require_robot(request, robot_id)
                try:
                    image = base64.b64decode(body.image_base64, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise HTTPException(422, "Invalid scene JPEG") from exc
                if (
                    len(image) > partners.MAX_JPEG_BYTES
                    or not image.startswith(b"\xff\xd8\xff")
                    or not image.endswith(b"\xff\xd9")
                ):
                    raise HTTPException(
                        422, "Use one consented scene JPEG, up to 1 MB."
                    )
            request.state.research_mission = mission = self.missions[robot_id]
            request.state.research_id = correlation = uuid4().hex

            def check_access():
                self.require_app(request)
                if self.missions[robot_id] != mission:
                    raise HTTPException(
                        409, "The mission changed. Generate a new handoff."
                    )
                if grant and self.auth.robot_grant(request, robot_id) != grant:
                    raise HTTPException(403, "Robot verification expired.")

                if self.drill_reports.finished(robot_id):
                    raise HTTPException(409, "This mission's evidence is already frozen.")

            check_access()
            self.recorder.record(
                mission, robot_id, "handoff_requested", correlation_id=correlation
            )
            lookup = await self.lookup_venue(request, robot_id, mission, body.location)
            check_access()
            context = await collect_handoff_context(
                self, robot_id, mission, include_private=bool(grant)
            )
            place = lookup.get("location_context") or {}
            schedule = lookup.get("schedule") or {}
            context["A10"] = {
                "venue": lookup["venue"],
                "venue_match": place.get("method"),
                "location_source": place.get("origin"),
                "researched_at": lookup["retrieved_at"],
                "calendar_date": lookup.get("calendar_date"),
                "schedule_status": schedule.get("status"),
                "schedule_scope": schedule.get("scope"),
                "schedule_source_id": schedule.get("source_id"),
                "unavailable_categories": lookup.get("unavailable_categories", []),
            }
            observations = (
                [body.observation.strip()] if body.observation.strip() else []
            )
            sources = lookup["sources"]
            check_access()
            self.recorder.record(
                mission,
                robot_id,
                "handoff_generation_started",
                correlation_id=correlation,
            )
            started = time.monotonic()
            result = await partners.logistics_brief(
                lookup["venue"],
                observations,
                sources,
                image_jpeg=image,
                mission_context=context,
            )
            check_access()
            self.recorder.record(
                mission,
                robot_id,
                "handoff_ready",
                correlation_id=correlation,
                duration_ms=(time.monotonic() - started) * 1000,
            )
            result["observations"] = (
                {"O1": observations[0]}
                if observations and "O1" in result["source_ids"]
                else {}
            )
            result["robot_scoped"] = bool(grant)
            result["researched_at"] = lookup["retrieved_at"]
            result["sources"] = [
                {key: row[key] for key in ("id", "url", "title")} for row in sources
            ]
            evidence = {**context, **{
                row["id"]: row for row in partners.brief_source_records(observations, sources)
            }}
            if image:
                evidence["F1"] = {"source": "operator_selected_jpeg", "sha256": sha256(image).hexdigest()}
            result["draft_id"] = self.handoffs.draft(
                request, robot_id, result, sources, correlation_id=correlation, robot_grant=grant,
                evidence={key: evidence[key] for key in result["source_ids"] if key in evidence},
            )
            return result
