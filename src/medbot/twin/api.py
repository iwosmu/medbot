"""The twin in the server: one ticker at 20 Hz, the socket /ws/twin and the REST routes.

This is the only file of the package that knows about sockets and time.
There is one Twin for the whole server: every tab gets the same messages,
and a command from any tab is a command to that one twin.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import math
import time
from typing import TYPE_CHECKING, Callable

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

from ..lead.exits import ways_out
from ..space import find_space, simulation_map
from . import params
from .recovery import NotNow
from .sim import Twin

if TYPE_CHECKING:  # medbot.panel imports this package: the other way round only for the type
    from ..panel import PanelContext

log = logging.getLogger("medbot.twin")

MAX_FRAME_BYTES = 4096  # inbound frames stay under this, CONTRACTS.md §4
WAITING_MESSAGES = 256  # a tab that has this many unsent is not reading: its socket is closed, the page opens a new one
TOO_SLOW = 1013  # the close code for that ("try again later")
MAX_ID = 2**53  # a path's id comes back in the answer: a browser's JSON holds whole numbers up to this
INVALID = {"t": "rejected", "id": None, "reason": "invalid", "nearest": None}  # a frame that is not one of ours, as /ws/drive answers it
# As the map routes: no other page may embed the walkable cells.
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


def path_id(id) -> int | None:
    """The id a goto may carry: none, or a whole number a browser can read back. Raises ValueError."""
    if id is not None and (isinstance(id, bool) or not isinstance(id, int) or abs(id) > MAX_ID):
        raise ValueError("'id' must be a whole number")
    return id


class Tab:
    """One /ws/twin socket: what waits to be sent to it."""

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.waiting: asyncio.Queue[str] = asyncio.Queue(WAITING_MESSAGES)

    async def pump(self, session_allowed=None) -> None:
        """Send what waits, in order. It ends when the socket does."""
        try:
            while True:
                message = await self.waiting.get()
                if session_allowed and not session_allowed(self.ws):
                    return
                await self.ws.send_text(message)
        except Exception:  # the socket is gone; the reading side sees it too and cleans up
            return


class Hub:
    """The twin, its ticker and its tabs."""

    def __init__(self, twin: Twin, clock: Callable[[], float] = time.monotonic, *, search_enabled: bool = True):
        self.twin = twin
        self.search_enabled = search_enabled
        self.clock = clock  # a test may put its own here
        self.tabs: set[Tab] = set()
        self.ticks = 0
        self.map = {"map": 0, "model": 0}  # the panel's map version and model revision, in each hello (PanelContext)
        self._task: asyncio.Task | None = None
        self._walkable: tuple[Twin, int, bytes] | None = None
        self._search_grid: tuple[object, int, bytes] | None = None  # (the search, its map's rev, gzip)

    async def start(self) -> None:
        self.twin.start(self.clock())  # the twin's time starts when the server does
        self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        period = 1.0 / params.TICK_HZ
        loop = asyncio.get_running_loop()
        due = loop.time()
        while True:
            due = max(due + period, loop.time())  # late ticks are lost, not made up in a burst
            await asyncio.sleep(due - loop.time())
            try:
                self.tick()
            except Exception:  # one bad tick must not end the ticker
                log.exception("the twin's tick failed")

    def tick(self) -> None:
        self.ticks += 1
        self.twin.advance(self.clock())
        self.flush(state=self.ticks % params.STATE_EVERY_TICKS == 0)

    # --- to the tabs ---

    def _send(self, tab: Tab, message: dict | str) -> None:
        try:
            tab.waiting.put_nowait(message if isinstance(message, str) else json.dumps(message))
        except asyncio.QueueFull:
            self.leave(tab)
            asyncio.create_task(self._close(tab))

    @staticmethod
    async def _close(tab: Tab) -> None:
        try:
            await tab.ws.close(code=TOO_SLOW)
        except Exception:
            pass

    def flush(self, state: bool = False) -> None:
        """Send every tab what the twin has to say, and the state too when asked."""
        messages, self.twin.outbox = self.twin.outbox, []
        if state and self.tabs:
            messages.append(self.twin.state())
        for message in messages:
            text = json.dumps(message)
            for tab in list(self.tabs):
                self._send(tab, text)

    def hello(self) -> dict:
        """The twin's hello, and which map and model the panel has now: a tab that holds another loads them."""
        return self.twin.hello() | self.map

    def replace(self, twin: Twin, version: int, model_rev: int) -> None:
        """A new map: a new twin on it, which every tab hears as a "map" message, a hello and a state.

        The old twin's walk ends there: its path was on the old map. The new twin starts where a twin
        starts on that map, and its clock starts now. The tabs stay connected.
        """
        old = self.twin
        if old.follower is not None:
            old.stop("map")
        self.twin = twin
        self.map = {"map": version, "model": model_rev}
        self._walkable = None
        self._search_grid = None
        twin.start(self.clock())
        for _ in self.tabs:
            twin.socket_opened()
        old.outbox = []  # the old twin's last words were about the old map
        for message in ({"t": "map", "version": version, "model": model_rev}, self.hello(), twin.state()):
            text = json.dumps(message)
            for tab in list(self.tabs):
                self._send(tab, text)

    def model_changed(self, model_rev: int) -> None:
        """The model beside the map was made after the map: every tab hears "model" and fetches it again."""
        self.map = self.map | {"model": model_rev}
        text = json.dumps({"t": "model", "model": model_rev})
        for tab in list(self.tabs):
            self._send(tab, text)

    def join(self, ws: WebSocket) -> Tab:
        """A new tab: it hears hello, the walk under way if there is one, and the state."""
        tab = Tab(ws)
        self.tabs.add(tab)
        self.twin.socket_opened()
        for message in (self.hello(), self.twin.path, self.twin.state()):
            if message is not None:
                self._send(tab, message)
        return tab

    def leave(self, tab: Tab) -> None:
        if tab in self.tabs:
            self.tabs.remove(tab)
            self.twin.socket_closed(self.clock())

    def command(self, connection, action, *args, **kwargs):
        return action(*args, **kwargs)

    def goto(self, connection, x, y, ident) -> dict:
        return self.command(connection, self.twin.goto, x, y, ident)

    def hear(self, tab: Tab, raw: str | None, control: bool = True, refusal: str = "verify_robot") -> None:
        """One frame from a tab."""
        try:
            if raw is None or len(raw.encode()) >= MAX_FRAME_BYTES:
                raise ValueError("not a small text frame")
            msg = json.loads(raw)
            kind = msg.get("t")
            if kind == "ping":  # it keeps proxies from closing the socket; nothing counts them
                return
            if kind in {"goto", "stop", "teleport", "scale", "search"} and not control:
                rejected = {"t": "rejected", "id": msg.get("id") if type(msg.get("id")) is int else None, "reason": refusal, "nearest": None}
                if kind == "search":
                    rejected["what"] = "search"
                self._send(tab, rejected)
                return
            if kind == "goto":
                answer = self.goto(tab.ws, msg["x"], msg["y"], path_id(msg.get("id")))
                if answer["t"] == "rejected":  # only the tab that asked hears a no
                    self._send(tab, answer)
            elif kind == "stop":
                self.twin.stop()
            elif kind == "search" and self.search_enabled:  # Search this room, or Explore the building (search.py); a no goes to the tab that asked
                answer = self.command(tab.ws, self.twin.search_start, msg.get("area", "room"), msg.get("strategy", "gain"), msg.get("budget_s", "coverage"))
                if answer["t"] == "rejected":
                    self._send(tab, answer)
            elif kind == "teleport":
                answer = self.twin.teleport(msg["x"], msg["y"], msg.get("yaw", 0.0))
                if answer is not None:
                    self._send(tab, answer)
            elif kind == "scale":
                if not self.twin.set_scale(msg.get("value")):
                    raise ValueError("scale")
            else:
                raise ValueError(kind)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            self._send(tab, INVALID)
            return
        self.flush(state=True)  # every tab sees it now, not at the next tick

    def walkable_gz(self) -> bytes:
        twin, rev = self.twin, self.twin.walkable_rev
        if self._walkable is None or self._walkable[0] is not twin or self._walkable[1] != rev:
            self._walkable = (twin, rev, gzip.compress(twin.walkable(), 6))
        return self._walkable[2]

    def search_grid_gz(self) -> bytes | None:
        """The growing map of the last Explore the building, or None when the last search was not one."""
        search = self.twin.search
        frontiers = None if search is None else search.frontiers
        if frontiers is None:
            return None
        if self._search_grid is None or self._search_grid[0] is not search or self._search_grid[1] != frontiers.rev:
            self._search_grid = (search, frontiers.rev, gzip.compress(frontiers.grid_bytes(), 6))
        return self._search_grid[2]

    async def serve(self, ws: WebSocket, session_allowed, control_allowed=None) -> None:
        """Serve an accepted socket, rechecking permission before sending and receiving."""
        tab = self.join(ws)
        pump = asyncio.create_task(tab.pump(session_allowed))
        try:
            while True:
                if session_allowed and not session_allowed(ws):
                    await ws.close(code=4403)
                    break
                try:
                    frame = await asyncio.wait_for(ws.receive(), timeout=0.25)
                except TimeoutError:
                    continue
                if frame["type"] == "websocket.disconnect":
                    break
                if session_allowed and not session_allowed(ws):
                    continue
                self.hear(tab, frame.get("text"), control_allowed is None or control_allowed(ws))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            pump.cancel()
            self.leave(tab)
            await asyncio.gather(pump, return_exceptions=True)


class GrantedHub(Hub):
    """Bind an ongoing simulated action to the grant that started it, over REST or a socket."""

    def __init__(self, twin, grant_for, finished, *, search_enabled=True):
        super().__init__(twin, search_enabled=search_enabled)
        self.grant_for = grant_for
        self.finished = finished
        self.owner = None

    def active(self):
        twin = self.twin
        return bool(
            twin.path or twin.spinning or twin.recovery.enabled
            or (twin.search and twin.search.active) or (twin.lead and twin.lead.active)
        )

    def command(self, connection, action, *args, **kwargs):
        result = super().command(connection, action, *args, **kwargs)
        if result.get("t") != "rejected":
            self.owner = (connection, self.grant_for(connection)) if self.active() else None
        return result

    def goto(self, connection, x, y, ident):
        if self.finished():
            self.check_owner()
            return {"t": "rejected", "id": ident, "reason": "exercise_finished", "nearest": None}
        return super().goto(connection, x, y, ident)

    def hear(self, tab, raw, control=True):
        if self.finished():
            self.check_owner()
            super().hear(tab, raw, False, "exercise_finished")
        else:
            super().hear(tab, raw, control)

    def stop_owned(self, reason):
        self.owner = None
        if self.active():
            # The rehearsal watchdog can keep moving the twin after a simulated link cut.
            if self.twin.recovery.enabled:
                self.twin.recovery.configure(walk_back=False, cut=False)
            self.twin.stop(reason)
            self.flush(state=True)

    def check_owner(self):
        if self.finished():
            self.stop_owned("exercise_finished")
        elif self.owner is not None:
            connection, grant = self.owner
            if not self.active():
                self.owner = None
            elif grant is None or self.grant_for(connection) != grant:
                self.stop_owned("verification_expired")

    def leave(self, tab):
        super().leave(tab)
        if self.owner and self.owner[0] is tab.ws:
            self.stop_owned("disconnected")

    def tick(self):
        self.check_owner()
        super().tick()

    async def close(self):
        await super().close()
        self.stop_owned("shutdown")


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """Add the twin to the app. Tests find the hub at app.state.twin_hub."""
    # The twin shares one collision world across path planning, the follower and the
    # simulated sensors. The page can draw additional plan-only floor for context.
    def load_world(prior_pose=None):
        space = find_space(ctx.map_file) if ctx.map_file and ctx.floor_map else None
        start = None if space is None else space.start.as_tuple()
        if prior_pose is not None:
            start = (prior_pose.x, prior_pose.y, math.degrees(prior_pose.yaw))
        ap = None if space is None else space.access_point
        world = simulation_map(ctx.map_file, ctx.floor_map, space) if ctx.map_file and ctx.floor_map else ctx.floor_map
        # The space's hidden people: with the Person (simulation) tags, the one list the simulated search looks for, from
        # either start. A find becomes an Injured person incident marked as simulated (ctx.report_find, "source": "sim").
        people = [] if space is None else [(p.x, p.y, p.name) for p in space.people]
        # ctx.emit, ctx.access_point and ctx.blocked are looked up at each call: incidents may set them after this.
        return space, Twin(
            world,
            now=time.monotonic(),
            emit=lambda kind, data: ctx.emit(kind, data),
            access_point=lambda: ctx.access_point(),
            blocked=lambda: ctx.blocked(),
            start=start,
            access_point_at=ap,
            people=lambda: ctx.sim_people(),
            report=lambda find: ctx.report_find(find),
            exits=lambda: ways_out(ctx.map_file),
            lead_rules=ctx.lead_rules,
            hidden_people=people,
        )

    space, twin = load_world()
    hub = GrantedHub(twin, ctx.control_grant, ctx.exercise_finished) if ctx.control_grant else Hub(twin)
    hub.map = {"map": ctx.map_version, "model": ctx.model_rev}
    app.state.twin_hub = hub
    ctx.startup.append(hub.start)
    ctx.shutdown.append(hub.close)

    def new_map(*, model_only: bool = False) -> None:
        """A scan from the phone made a new map (medbot.phonescan): a new twin on it, with no restart."""
        nonlocal space
        try:
            space, new = load_world(hub.twin.pose if model_only else None)
            if model_only:
                new.walkable_rev = hub.twin.walkable_rev + 1
        except (OSError, ValueError):
            space = None
            hub.replace(Twin(None, exits=lambda: ways_out(ctx.map_file), lead_rules=ctx.lead_rules), ctx.map_version, ctx.model_rev)
            raise
        hub.replace(new, ctx.map_version, ctx.model_rev)

    def new_model() -> None:
        # A phone scan can publish the geometry after the occupancy map. Cancel routes
        # against the old solids and rebuild placement/clearance before accepting a new one.
        try:
            new_map(model_only=True)
        finally:
            hub.model_changed(ctx.model_rev)

    ctx.on_map.append(new_map)
    ctx.on_model.append(new_model)

    async def numbers(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(422, "the body must be JSON, as {\"x\": 1.5, \"y\": -2}") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "the body must be a JSON object, as {\"x\": 1.5, \"y\": -2}")
        return data

    def state() -> dict:
        return hub.twin.state() | {"path": hub.twin.path}

    @app.get("/api/twin/state")
    async def twin_state(request: Request) -> dict:
        """The "state" message of now, plus "path": the walk's "path" message, or null."""
        ctx.guard(request)
        return state()

    @app.post("/api/twin/goto")
    async def twin_goto(request: Request) -> dict:
        """{x, y} -> the "path" message, or "rejected"."""
        ctx.guard(request)
        data = await numbers(request)
        ctx.guard(request)  # verification may have changed while the body was arriving
        try:
            answer = hub.goto(request, data.get("x"), data.get("y"), path_id(data.get("id")))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hub.flush(state=True)
        return answer

    @app.post("/api/twin/stop")
    async def twin_stop(request: Request) -> dict:
        ctx.guard(request)
        answer = hub.twin.stop()
        hub.flush(state=True)
        return answer

    async def optional_json(request: Request) -> dict:
        raw = await request.body()
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPException(422, "the body must be JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "the body must be a JSON object")
        return data

    @app.post("/api/twin/search")
    async def twin_search(request: Request) -> dict:
        """Start the simulated search: {} or {"area": "room"} is Search this room, {"area": "building", "strategy", "budget_s"}
        Explore the building. The "search" message (its report), or "rejected". It ends a search under way."""
        ctx.guard(request)
        data = await optional_json(request)
        ctx.guard(request)  # verification may have changed while the body was arriving
        try:
            answer = hub.command(request, hub.twin.search_start, data.get("area", "room"), data.get("strategy", "gain"), data.get("budget_s", "coverage"))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hub.flush(state=True)
        return answer

    @app.post("/api/twin/lead")
    async def twin_lead(request: Request) -> dict:
        """Lead to safety with the simulated Cerber (twin/lead.py, docs/lead.md).

        {"do": "plan"}: the nearest exit by path, its path and length; nothing moves. {"do": "go", "id", "person"}: the confirm.
        {"do": "follows" | "back" | "on" | "end"}: the operator's buttons. {"do": "cancel"}: forget the plan. {"do": "clear"}: Done.
        The "lead" message, or "rejected" with a reason and a detail for the operator.
        """
        ctx.guard(request)
        data = await numbers(request)
        ctx.guard(request)
        try:
            answer = hub.command(request, hub.twin.lead_do, data.get("do"), data)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hub.flush(state=True)
        return answer

    @app.get("/api/twin/search")
    async def twin_search_report(request: Request) -> Response:
        """The last search's report, as in "state", and for Explore the building the exploration's own ("explore_report"):
        the panel's "Report JSON". 404 before the first search."""
        ctx.guard(request)
        search = hub.twin.search
        if search is None:
            raise HTTPException(404, "no simulated search yet")
        report = search.report() | ({} if search.frontiers is None else {"explore_report": search.frontiers.full_report(search.phase, search.why_back or search.reason)}) | {"source": "sim"}
        return Response(json.dumps(report), media_type="application/json", headers=PRIVATE)

    @app.get("/api/twin/search/grid")
    async def twin_search_grid(request: Request) -> Response:
        """gzip, one byte for each cell of the last exploration's growing map, top row first (twin/explore.py says the values)."""
        ctx.guard(request)
        raw = hub.search_grid_gz()
        if raw is None:
            raise HTTPException(404, "no exploration: the last search was not Explore the building")
        return Response(raw, media_type="application/octet-stream", headers={**PRIVATE, "Content-Encoding": "gzip"})

    @app.post("/api/twin/teleport")
    async def twin_teleport(request: Request) -> dict:
        """{x, y, yaw} -> the state as GET /api/twin/state gives it, or "rejected"."""
        ctx.guard(request)
        data = await numbers(request)
        ctx.guard(request)  # verification may have changed while the body was arriving
        try:
            answer = hub.twin.teleport(data.get("x"), data.get("y"), data.get("yaw", 0.0))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hub.flush(state=True)
        return answer or state()

    @app.get("/api/map/space")
    async def map_space(request: Request) -> Response:
        """{"space": <'<map stem>.space.json' as medbot.space reads it>} or {"space": null}."""
        ctx.guard(request)
        return Response(json.dumps({"space": None if space is None else space.to_dict()}), media_type="application/json", headers=PRIVATE)

    @app.get("/api/twin/walkable")
    async def twin_walkable(request: Request) -> Response:
        """One byte for each cell, the top row first: 0 not allowed, 1 allowed, 2 allowed and in the robot's area."""
        ctx.guard(request)
        if hub.twin.grid is None:
            raise HTTPException(404, "no map loaded: start medbot with --map")
        return Response(hub.walkable_gz(), media_type="application/octet-stream", headers={**PRIVATE, "Content-Encoding": "gzip"})

    # --- a lost link in the simulation (#11): the real watchdog on the twin's clock (recovery.py) ---

    @app.get("/api/twin/recovery")
    async def twin_recovery(request: Request) -> dict:
        ctx.guard(request)
        return hub.twin.recovery.snapshot()

    @app.post("/api/twin/recovery/config")
    async def twin_recovery_config(request: Request) -> dict:
        ctx.guard(request)
        data = await optional_json(request)
        ctx.guard(request)
        snap = hub.command(request, hub.twin.recovery.configure, walk_back=data.get("walk_back"), cut=data.get("cut"))
        hub.flush(state=True)
        return snap

    @app.post("/api/twin/recovery/resume")
    async def twin_recovery_resume(request: Request) -> dict:
        ctx.guard(request)
        try:
            snap = hub.command(request, hub.twin.recovery.resume)
        except ValueError as e:
            raise HTTPException(409, str(e)) from None
        hub.flush(state=True)
        return snap

    @app.post("/api/twin/recovery/probe")
    async def twin_recovery_probe(request: Request) -> dict:
        ctx.guard(request)
        data = await numbers(request)
        ctx.guard(request)
        try:
            snap = hub.command(request, hub.twin.recovery.probe, data.get("vx", 0.0), data.get("vy", 0.0), data.get("seconds", 3.0))
        except NotNow as e:  # the robot did not ask, or the answer cannot reach it
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hub.flush(state=True)
        return snap

    @app.websocket("/ws/twin")
    async def twin_socket(ws: WebSocket) -> None:
        await ws.accept()
        if not ctx.trusted(ws.headers) or (ctx.session_allowed and not ctx.session_allowed(ws)):
            await ws.close(code=4403)
            return
        await hub.serve(ws, ctx.session_allowed, ctx.control_grant)
