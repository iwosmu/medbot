"""The routes of docs/panel/CONTRACTS.md §5: incidents, the mission log, the wifi reading.

Bodies are read and checked by hand, so a wrong one gets 422 with one plain
sentence the page shows to the operator as it is.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .folder import Hold, adopt_old, mission_name
from .store import LABELS, STATUSES, TYPES, Store, Taken, utc_now
from .wifi import Probe

if TYPE_CHECKING:  # medbot.panel imports this package: the other way round only for the type
    from ..panel import PanelContext

log = logging.getLogger("medbot.incidents")

MAX_BODY = 16_384  # bytes; an incident is a few hundred
MAX_NAME = 80
MAX_TEXT = 2000  # a note, an outcome
MAX_METRES = 1_000_000.0  # no map is this large: a place beyond it is a mistake
MAX_LIMIT = 1000
NEW = ("type", "x", "y", "z", "name", "note")  # what POST takes
# The kinds the simulated Cerber writes (twin/sim.py). Each line of them says "source": "sim" since
# 2026-11-28; the export says it for the older ones too, so no file taken away reads as a measurement.
SIMULATED = ("twin.", "battery.low", "signal.low", "search.", "explore.", "recovery.")  # explore.: the old exploration's lines, before it became a start of the search
ABOUT = 'Events whose data has "source": "sim" are of the simulated Cerber (the twin): where it walked, its battery and its signal are a model. Nothing in them was measured on the robot.'
CHANGE = ("name", "type", "note", "x", "y", "z", "status", "outcome")  # what PATCH takes


def wrong(reason: str) -> HTTPException:
    return HTTPException(422, reason)


def one_of(names) -> str:
    return ", ".join(names)


async def body_of(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, f"the request is larger than {MAX_BODY} bytes")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise wrong("the body must be JSON") from None
    if not isinstance(body, dict):
        raise wrong("the body must be a JSON object")
    return body


def checked(body: dict, allowed: tuple[str, ...]) -> dict:
    """The body's fields, each checked and tidied. Raises 422 that says which field and why."""
    out = {}
    for key, v in body.items():
        if key not in allowed:
            raise wrong(f"unknown field '{str(key)[:40]}'; the fields are {one_of(allowed)}")
        if key == "type":
            if not isinstance(v, str) or v not in LABELS:
                raise wrong(f"'type' must be one of {one_of(LABELS)}")
        elif key == "status":
            if not isinstance(v, str) or v not in STATUSES:
                raise wrong(f"'status' must be one of {one_of(STATUSES)}")
        elif key in ("x", "y", "z"):
            # bool is a number to Python, and JSON as Python reads it has NaN and Infinity: both fail the
            # comparison. Compared, not converted: a whole number of 400 digits is too large for a float.
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not -MAX_METRES <= v <= MAX_METRES:
                raise wrong(f"'{key}' must be a number, in metres")
            v = float(v)
        elif key == "name":
            if not isinstance(v, str):
                raise wrong("'name' must be text")
            v = " ".join(v.split())  # one line: it is a label on the map
            if len(v) > MAX_NAME:
                raise wrong(f"'name' must be at most {MAX_NAME} characters")
        else:  # note, outcome
            if not isinstance(v, str):
                raise wrong(f"'{key}' must be text")
            v = v.strip()
            if len(v) > MAX_TEXT:
                raise wrong(f"'{key}' must be at most {MAX_TEXT} characters")
        out[key] = v
    return out


def marked(event: dict) -> dict:
    """An event as the export gives it: a line of the simulation says so, also one written before the twin did."""
    if event["kind"].startswith(SIMULATED) and "source" not in event["data"]:
        return event | {"data": event["data"] | {"source": "sim"}}
    return event


def whole(request: Request, name: str, default: int, least: int, most: int | None = None) -> int:
    """A whole number from the address (?after=41). Raises 422."""
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 18) or int(raw) < least or (most is not None and int(raw) > most):
        raise wrong(f"'{name}' must be a whole number, {least} or more" if most is None else f"'{name}' must be a whole number from {least} to {most}")
    return int(raw)


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """Add the incidents and the mission log to the app. Raises folder.InUse when another medbot has the data folder."""
    # One writer for a data folder, from here to the server's end. Taken now, so medbot stops before it serves anything.
    hold = Hold(ctx.data_dir)
    hold.take()
    moved = adopt_old(ctx.data_dir)
    if moved:
        log.warning("%s", moved)
    # Each map has its own mission: the tags of one place never show on the map of another.
    def map_store() -> Store:
        return Store(ctx.data_dir / mission_name(ctx.floor_map["name"] if ctx.floor_map else None))

    store = map_store()
    probe = Probe()
    app.state.incidents, app.state.wifi, app.state.data_folder = store, probe, hold  # for tests, as app.state.panel is

    def available() -> Store:
        if store is None:
            raise HTTPException(503, "This map's incident log is unavailable")
        return store

    def new_map() -> None:
        nonlocal store
        app.state.incidents = store = None
        app.state.incidents = store = map_store()

    ctx.on_map.append(new_map)

    def emit(kind: str, data: dict) -> None:
        """ctx.emit: the store's append_event for the twin. A log that cannot be written must not stop the twin's ticker."""
        if store is None:
            return
        try:
            store.append_event(kind, data)
        except (OSError, TypeError, ValueError) as e:
            log.error("the mission log did not take %r: %s", kind, e)

    ctx.emit = emit
    ctx.access_point = lambda: store.access_point() if store else None
    ctx.blocked = lambda: store.blocked() if store else []
    ctx.sim_people = lambda: store.sim_people() if store else []

    def report_find(find: dict) -> dict | None:
        """A search's find as an Injured person incident, with its error radius, and "source" (the simulated search's is "sim").
        None when the log cannot be written."""
        if store is None:
            return None
        try:
            source = find.get("source")
            return store.create("casualty", float(find["x"]), float(find["y"]), note=str(find.get("note", ""))[:MAX_TEXT], radius=find.get("radius"),
                                source=source if source in ("sim", "real") else None)  # fmt: skip
        except (OSError, TypeError, ValueError, KeyError) as e:
            log.error("the search's find was not kept: %s", e)
            return None

    ctx.report_find = report_find

    async def begin() -> None:
        hold.take()  # again when the same app is started a second time (a test does that)
        emit("mission.started", {"map": ctx.floor_map["name"] if ctx.floor_map else None, "incidents": len(available().list_incidents())})
        probe.start()

    async def end() -> None:
        probe.stop()
        hold.release()

    ctx.startup.append(begin)
    ctx.shutdown.append(end)

    def written(change):
        """Run a change of the store. A disk that refuses is the operator's to know: the tag was not kept."""
        try:
            return change()
        except Taken as e:
            raise HTTPException(409, str(e)) from None
        except OSError as e:
            log.error("cannot write %s: %s", store.path, e)
            raise HTTPException(500, f"the mission log cannot be written: {e.strerror or type(e).__name__}") from None

    async def fields(request, allowed):
        version = ctx.map_version
        values = checked(await body_of(request), allowed)
        ctx.guard(request)
        if version != ctx.map_version:
            raise HTTPException(409, "The map changed while receiving this incident")
        return values

    @app.get("/api/incident-types")
    async def incident_types(request: Request) -> list[dict]:
        ctx.guard(request)
        return TYPES

    @app.get("/api/incidents")
    async def incident_list(request: Request) -> dict:
        ctx.guard(request)
        return {"incidents": available().list_incidents()}

    @app.post("/api/incidents")
    async def incident_create(request: Request) -> JSONResponse:
        """Make an incident. A second access point moves the first: the answer is then that one."""
        ctx.guard(request)
        new = await fields(request, NEW)
        for key in ("type", "x", "y"):
            if key not in new:
                raise wrong(f"'{key}' is missing")
        return JSONResponse(written(lambda: available().create(**new)), status_code=201)

    @app.patch("/api/incidents/{id}")
    async def incident_update(request: Request, id: str) -> dict:
        ctx.guard(request)
        patch = await fields(request, CHANGE)
        if patch.get("name") == "":
            raise wrong("'name' cannot be empty")
        incident = written(lambda: available().update(id, patch))
        if incident is None:
            raise HTTPException(404, "no such incident")
        return incident

    @app.delete("/api/incidents/{id}")
    async def incident_delete(request: Request, id: str) -> Response:
        ctx.guard(request)
        if not written(lambda: available().delete(id)):
            raise HTTPException(404, "no such incident")
        return Response(status_code=204)

    @app.get("/api/events")
    async def event_list(request: Request) -> dict:
        """The oldest 'limit' events after 'after', oldest first. 'last' is the last seq of the whole log."""
        ctx.guard(request)
        events, last = available().events_after(whole(request, "after", 0, 0), whole(request, "limit", 200, 1, MAX_LIMIT))
        return {"events": events, "last": last}

    @app.get("/api/events/export")
    async def event_export(request: Request) -> Response:
        """The whole log as a file to download, with the incidents as they are now."""
        ctx.guard(request)
        events, last = available().events_after(0)
        now = utc_now()
        body = {"schema": "medbot.mission/1", "exported_at": now, "last": last, "about": ABOUT, "incidents": available().list_incidents(), "events": [marked(e) for e in events]}
        name = f"medbot-mission-{now.replace('-', '').replace(':', '')}.json"
        return Response(
            json.dumps(body, ensure_ascii=False, indent=1),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
        )

    @app.get("/api/wifi")
    async def wifi_reading(request: Request) -> dict:
        ctx.guard(request)
        return {"wifi": probe.reading()}
