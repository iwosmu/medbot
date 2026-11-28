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
import time
from typing import TYPE_CHECKING, Callable

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

from ..lead.exits import ways_out
from ..space import find_space
from . import params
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

    def __init__(self, twin: Twin, clock: Callable[[], float] = time.monotonic):
        self.twin = twin
        self.clock = clock  # a test may put its own here
        self.tabs: set[Tab] = set()
        self.ticks = 0
        self.map = {"map": 0, "model": 0}  # the panel's map version and model revision, in each hello (PanelContext)
        self._task: asyncio.Task | None = None
        self._walkable: tuple[Twin, int, bytes] | None = None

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

    def goto(self, connection, x, y, ident) -> dict:
        return self.twin.goto(x, y, ident)

    def hear(self, tab: Tab, raw: str | None, control: bool = True, refusal: str = "verify_robot") -> None:
        """One frame from a tab."""
        try:
            if raw is None or len(raw.encode()) >= MAX_FRAME_BYTES:
                raise ValueError("not a small text frame")
            msg = json.loads(raw)
            kind = msg.get("t")
            if kind == "ping":  # it keeps proxies from closing the socket; nothing counts them
                return
            if kind in {"goto", "stop", "teleport", "scale"} and not control:
                self._send(tab, {"t": "rejected", "id": msg.get("id") if type(msg.get("id")) is int else None, "reason": refusal, "nearest": None})
                return
            if kind == "goto":
                answer = self.goto(tab.ws, msg["x"], msg["y"], path_id(msg.get("id")))
                if answer["t"] == "rejected":  # only the tab that asked hears a no
                    self._send(tab, answer)
            elif kind == "stop":
                self.twin.stop()
            elif kind == "search":  # Search this room (search.py); a no goes to the tab that asked
                answer = self.twin.search_start()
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


def mount(app: FastAPI, ctx: PanelContext) -> None:
    """Add the twin to the app. Tests find the hub at app.state.twin_hub."""
    # The space beside the map (medbot.space): the twin walks in its closed map (the true world: no open corridor
    # ends, no strip the scan missed between rooms), starts at its start, and takes its access point. The page still
    # draws the map as scanned. A bad space file stops medbot here, as a bad map does.
    space = find_space(ctx.map_file) if ctx.map_file and ctx.floor_map else None
    start = None if space is None else space.start.as_tuple()
    ap = None if space is None else space.access_point
    world = ctx.floor_map
    if space is not None and space.closed_map is not None:
        from ..app import load_map  # here: medbot.app imports the panel, which imports this module

        world = load_map(space.closed_map)
        if (world["width"], world["height"], world["resolution"], world["origin"][:2]) != (ctx.floor_map["width"], ctx.floor_map["height"], ctx.floor_map["resolution"], ctx.floor_map["origin"][:2]):
            raise ValueError(f"{space.closed_map}: the closed map must have the scanned map's cells, size and origin")
    # ctx.emit, ctx.access_point and ctx.blocked are looked up at each call: incidents may set them after this.
    twin = Twin(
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
    )
    hub = Hub(twin)
    hub.map = {"map": ctx.map_version, "model": ctx.model_rev}
    app.state.twin_hub = hub
    ctx.startup.append(hub.start)
    ctx.shutdown.append(hub.close)

    def new_map() -> None:
        """A scan from the phone made a new map (medbot.phonescan): a new twin on it, with no restart."""
        new = Twin(ctx.floor_map, now=time.monotonic(), emit=lambda kind, data: ctx.emit(kind, data), access_point=lambda: ctx.access_point(), blocked=lambda: ctx.blocked(),
                   people=lambda: ctx.sim_people(), report=lambda find: ctx.report_find(find), exits=lambda: ways_out(ctx.map_file),
                   lead_rules=ctx.lead_rules)  # fmt: skip
        hub.replace(new, ctx.map_version, ctx.model_rev)

    ctx.on_map.append(new_map)
    ctx.on_model.append(lambda: hub.model_changed(ctx.model_rev))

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
        try:
            answer = hub.twin.goto(data.get("x"), data.get("y"), path_id(data.get("id")))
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

    @app.post("/api/twin/search")
    async def twin_search(request: Request) -> dict:
        """Search this room with the simulated Cerber: the "search" message (its plan), or "rejected"."""
        ctx.guard(request)
        answer = twin.search_start()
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
        try:
            answer = hub.twin.lead_do(data.get("do"), data)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hub.flush(state=True)
        return answer

    @app.post("/api/twin/teleport")
    async def twin_teleport(request: Request) -> dict:
        """{x, y, yaw} -> the state as GET /api/twin/state gives it, or "rejected"."""
        ctx.guard(request)
        data = await numbers(request)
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

    @app.websocket("/ws/twin")
    async def twin_socket(ws: WebSocket) -> None:
        await ws.accept()
        if not ctx.trusted(ws.headers) or (ctx.session_allowed and not ctx.session_allowed(ws)):
            await ws.close(code=4403)
            return
        await hub.serve(ws, ctx.session_allowed, ctx.control_allowed)
