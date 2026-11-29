"""Per-site planning simulations using the floor published in each fleet scan."""

import asyncio
from functools import partial

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import Response

from .fleet import PRIMARY
from .fleet_native import SIMULATOR_SOURCE, SimulatorTelemetry
from .fleet_sites import SITES
from .twin.api import PRIVATE, GrantedHub, path_id
from .twin.sim import Twin

NO_FLOOR = "No walkable starting position on this site's scan."
# Measured reference scan coordinates used by the panel's corridor views.
REFERENCE_STARTS = {"cerber-02": (10.0, 5.2), "cerber-03": (4.6, -7.0)}


class SiteHub(GrantedHub):
    def __init__(
        self, floor, grant_for, emit, preferred_start=None, finished=lambda: False
    ):
        self.telemetry = SimulatorTelemetry(emit)
        super().__init__(Twin(floor, emit=self.record, preferred_start=preferred_start), grant_for, finished, search_enabled=False)

    def record(self, kind, data):
        self.telemetry.record(self.twin, kind, data, self.clock())

    def tick(self):
        super().tick()
        self.telemetry.tick(self.twin, self.clock())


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
        if robot_id == PRIMARY:
            app.state.twin_hub.check_owner()
        hub = hubs.get(robot_id)
        if hub is not None:
            hub.check_owner()

    fleet.stop_finished_walk = stop_finished_walk
    base = "/api/fleet/{robot_id}/twin"

    @app.get(base + "/state")
    async def state(robot_id: str, request: Request):
        twin = (await checked(request, robot_id)).twin
        return twin.state() | {
            "path": twin.path,
            "robot": twin.hello()["robot"],
            "source": SIMULATOR_SOURCE,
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
