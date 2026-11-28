"""Per-site planning simulations using the floor published in each fleet scan."""

import asyncio
from functools import partial

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import Response

from .fleet_encounters import mount_encounters
from .fleet_sites import SITES
from .twin.api import PRIVATE, Hub, path_id
from .twin.sim import Twin

SOURCE = "map_simulator"
SAMPLE_PERIOD_S = 0.5
NO_FLOOR = "No walkable starting position on this site's scan."
# Measured reference scan coordinates used by the panel's corridor views.
REFERENCE_STARTS = {"cerber-02": (10.0, 5.2), "cerber-03": (4.6, -7.0)}


class SiteHub(Hub):
    def __init__(
        self, floor, grant_for, emit, preferred_start=None, finished=lambda: False
    ):
        self.grant_for = grant_for
        self.emit = emit
        self.owner = None
        self.last_sample = 0.0
        self.finished = finished
        super().__init__(Twin(floor, emit=self.record, preferred_start=preferred_start))

    def sample(self):
        twin = self.twin
        self.emit(
            "simulated_position",
            source=SOURCE,
            x=twin.pose.x,
            y=twin.pose.y,
            z=0.0,
            vx=twin.v,
            vy=0.0,
            yaw=twin.w,
        )
        self.last_sample = self.clock()

    def record(self, kind, data):
        if kind == "twin.goto":
            self.emit("simulated_goal", source=SOURCE, x=data["x"], y=data["y"])
        elif kind == "twin.rejected" and data["what"] == "goto":
            self.emit("simulated_goal_rejected", source=SOURCE)
        elif kind == "twin.teleport":
            self.sample()
        elif kind in {"twin.stopped", "twin.blocked", "twin.arrived"}:
            self.sample()
            self.emit(
                "simulated_arrived" if kind == "twin.arrived" else "simulated_stopped",
                source=SOURCE,
            )

    def goto(self, connection, x, y, ident):
        if self.finished():
            self.check_owner()
            return {
                "t": "rejected",
                "id": ident,
                "reason": "exercise_finished",
                "nearest": None,
            }
        grant = self.grant_for(connection)
        answer = super().goto(connection, x, y, ident)
        if answer["t"] == "path":
            self.owner = (connection, grant)
        return answer

    def hear(self, tab, raw, control=True):
        if self.finished():
            self.check_owner()
            super().hear(tab, raw, False, "exercise_finished")
        else:
            super().hear(tab, raw, control)

    def check_owner(self):
        if self.finished() and self.twin.path is not None:
            self.twin.stop("exercise_finished")
            self.owner = None
            self.flush(state=True)
            return
        if self.owner is None:
            return
        connection, grant = self.owner
        if self.twin.path is None:
            self.owner = None
        elif grant is None or self.grant_for(connection) != grant:
            self.twin.stop("verification_expired")
            self.owner = None
            self.flush(state=True)

    def leave(self, tab):
        super().leave(tab)
        if self.owner and self.owner[0] is tab.ws:
            self.owner = None
            if self.twin.path:
                self.twin.stop("disconnected")

    def tick(self):
        self.check_owner()
        super().tick()
        if self.twin.path and self.clock() - self.last_sample >= SAMPLE_PERIOD_S:
            self.sample()

    async def close(self):
        await super().close()
        if self.twin.path:
            self.twin.stop("shutdown")
        self.owner = None


def mount_site_twins(app: FastAPI, fleet, site_floor):
    hubs = {}
    locks = {robot_id: asyncio.Lock() for robot_id in SITES}

    def make_hub(robot_id):
        floor, reference = site_floor(robot_id)
        if floor is None:
            return None
        hub = SiteHub(
            floor,
            partial(fleet.auth.robot_grant, robot_id=robot_id),
            partial(fleet.emit, robot_id),
            preferred_start=REFERENCE_STARTS.get(robot_id) if reference else None,
            finished=lambda: fleet.drill_reports.finished(robot_id),
        )
        return hub if hub.twin.area else None

    async def site_hub(robot_id):
        # Make the masks off the gateway event loop. Two tabs opening the same map share the result.
        async with locks[robot_id]:
            if robot_id not in hubs:
                hub = await asyncio.to_thread(make_hub, robot_id)
                if hub is not None:
                    await hub.start()
                hubs[robot_id] = hub
        return hubs[robot_id]

    async def checked(request, robot_id):
        fleet.require_robot(request, robot_id)
        grant = fleet.auth.robot_grant(request, robot_id)
        hub = await site_hub(robot_id)
        if not grant or fleet.auth.robot_grant(request, robot_id) != grant:
            raise HTTPException(403, "Robot verification expired")
        if hub is None:
            raise HTTPException(409, NO_FLOOR)
        hub.check_owner()
        return hub

    def stop_finished_walk(robot_id):
        hub = hubs.get(robot_id)
        if hub is not None:
            hub.check_owner()

    fleet.stop_finished_walk = stop_finished_walk
    mount_encounters(app, fleet, checked)
    base = "/api/fleet/{robot_id}/twin"

    @app.get(base + "/state")
    async def state(robot_id: str, request: Request):
        twin = (await checked(request, robot_id)).twin
        return twin.state() | {
            "path": twin.path,
            "robot": twin.hello()["robot"],
            "source": SOURCE,
        }

    @app.get(base + "/walkable")
    async def walkable(robot_id: str, request: Request):
        hub = await checked(request, robot_id)
        return Response(
            hub.walkable_gz(),
            media_type="application/octet-stream",
            headers=PRIVATE | {"Content-Encoding": "gzip"},
        )

    @app.post(base + "/goto")
    async def goto(robot_id: str, request: Request):
        hub = await checked(request, robot_id)
        if hub.finished():
            raise HTTPException(409, "This exercise has finished.")
        grant = hub.grant_for(request)
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            raise HTTPException(422, "Expected a JSON map goal.") from None
        if not grant or hub.grant_for(request) != grant:
            raise HTTPException(403, "Robot verification expired")
        try:
            answer = hub.goto(request, body["x"], body["y"], path_id(body.get("id")))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise HTTPException(422, "Invalid map coordinates or path ID.") from None
        hub.flush(state=True)
        return answer

    @app.post(base + "/stop")
    async def stop(robot_id: str, request: Request):
        hub = await checked(request, robot_id)
        if hub.finished():
            return {"t": "stopped", "reason": "exercise_finished"}
        answer = hub.twin.stop()
        hub.flush(state=True)
        return answer

    @app.websocket("/ws/fleet/{robot_id}/twin")
    async def socket(ws: WebSocket, robot_id: str):
        await ws.accept()
        grant = fleet.auth.robot_grant(ws, robot_id)
        if not fleet.trusted(ws.headers) or not grant or robot_id not in SITES:
            await ws.close(code=4403)
            return
        hub = await site_hub(robot_id)

        def same_grant(connection):
            return fleet.auth.robot_grant(connection, robot_id) == grant

        if not same_grant(ws):
            await ws.close(code=4403)
        elif hub is None:
            await ws.close(code=4409, reason=NO_FLOOR)
        else:
            hub.check_owner()
            await hub.serve(ws, same_grant)

    async def close():
        for hub in hubs.values():
            if hub is not None:
                await hub.close()
        hubs.clear()

    return close
