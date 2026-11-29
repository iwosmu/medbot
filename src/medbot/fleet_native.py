"""Read the native station's placed estimates and durable incident log on the gateway loop."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from .incidents.store import Store
    from .nav.odom import RobotOdom
    from .phonepose import PhonePose

log = logging.getLogger(__name__)
POLL_S = 0.25
POSITION_PERIOD_S = 1.0
LOG_BATCH = 64
INCIDENT_KINDS = {
    "incident.created": "incident_created",
    "incident.updated": "incident_updated",
    "incident.deleted": "incident_deleted",
}

SIMULATOR_SOURCE = "map_simulator"
SIMULATED_SEARCH_EVENTS = {
    "search.started": "simulated_search_started",
    "search.found": "simulated_person_found",
    "search.reported": "simulated_person_reported",
    "search.returned": "simulated_search_completed",
    "search.stopped": "simulated_search_stopped",
}


class SimulatorTelemetry:
    """Export movement from a map twin using only simulated coordinates and velocities."""

    def __init__(self, emit):
        self.emit = emit
        self.last_sample = 0.0

    def sample(self, twin, now):
        self.emit(
            "simulated_position", source=SIMULATOR_SOURCE, x=twin.pose.x, y=twin.pose.y,
            z=0.0, vx=twin.v, vy=0.0, yaw=twin.w,
        )
        self.last_sample = now

    def tick(self, twin, now):
        if twin.path and now - self.last_sample >= 0.5:
            self.sample(twin, now)

    def record(self, twin, kind, data, now):
        if data.get("source") != "sim":
            return
        if kind in SIMULATED_SEARCH_EVENTS:
            attrs = {}
            if kind in {"search.found", "search.reported"}:
                attrs = {"x": data["x"], "y": data["y"]}
            if kind == "search.reported":
                # The twin can finish a report after its incident store refused the write.
                if not data.get("id"):
                    return
                attrs["correlation_id"] = data["id"]
            self.emit(SIMULATED_SEARCH_EVENTS[kind], source=SIMULATOR_SOURCE, **attrs)
        elif kind == "twin.goto":
            self.emit("simulated_goal", source=SIMULATOR_SOURCE, x=data["x"], y=data["y"])
        elif kind == "twin.rejected" and data.get("what") == "goto":
            self.emit("simulated_goal_rejected", source=SIMULATOR_SOURCE)
        elif kind == "twin.teleport":
            self.sample(twin, now)
        elif kind in {"twin.stopped", "twin.blocked", "twin.arrived"}:
            self.sample(twin, now)
            if kind == "twin.arrived":
                self.emit("simulated_arrived", source=SIMULATOR_SOURCE, x=twin.pose.x, y=twin.pose.y)
            else:
                self.emit("simulated_stopped", source=SIMULATOR_SOURCE)


class NativeTelemetry:
    def __init__(
        self,
        emit: Callable,
        *,
        phone: PhonePose | None,
        odom: RobotOdom | None,
        store: Store,
    ):
        self.emit = emit
        self.phone, self.odom, self.store = phone, odom, store
        self._seq = 0
        self._states = {}
        self._sampled = {}
        self._task: asyncio.Task | None = None
        self._sim_hub = None

    def observe_simulation(self, hub, ctx):
        # A newly scanned map replaces hub.twin in place. Always sample the current twin.
        self._sim_hub = hub
        self._sim_trace = SimulatorTelemetry(self.emit)
        append_event = ctx.emit

        def record(kind, data):
            append_event(kind, data)
            self._sim_trace.record(hub.twin, kind, data, time.monotonic())

        ctx.emit = record

    def _sources(self):
        if self.odom is not None:
            odom = self.odom
            now = odom.clock()
            state = odom.state(now)
            placed = None
            if state == "none":
                state = "waiting"
            elif state == "fresh":
                placed = odom.map_pose()
                if not odom.standing:
                    state = "lying"
                else:
                    state = "tracking" if placed is not None else "unplaced"
            pose = (
                dict(zip(("x", "y", "heading"), placed)) if placed is not None else None
            )
            age = max(0, now - odom.at) if odom.at is not None else None
            yield "robot_odometry", state, age, pose, (odom.at, odom.alignment)
        if self.phone is not None:
            tracker = self.phone.tracker
            snap = tracker.snapshot(self.phone.clock())
            state = snap["state"]
            if state == "ok":
                state = "tracking" if snap["pose"] is not None else "unplaced"
            pose = snap["pose"] if state == "tracking" else None
            yield (
                "phone_arkit",
                state,
                snap["age"],
                pose,
                (tracker.at, tracker.placed()[0]),
            )

    def snapshot(self, *, include_pose: bool):
        # The phone is its own tracked object. Neither source has the station scene's origin.
        return {
            source: {
                "state": state,
                "age_s": age,
                "pose": pose if include_pose else None,
            }
            for source, state, age, pose, _ in self._sources()
        }

    def _sample(self, now: float):
        if self._sim_hub is not None:
            self._sim_trace.tick(self._sim_hub.twin, now)
        for source, state, age, pose, token in self._sources():
            if self._states.get(source) != state:
                self.emit(
                    "tracking_available"
                    if state == "tracking"
                    else f"tracking_{state}",
                    source=source,
                )
                self._states[source] = state
            if pose is None:
                continue
            last = self._sampled.get(source)
            if last is not None and (
                token == last[0] or now - last[1] < POSITION_PERIOD_S
            ):
                continue
            self.emit(
                "position_estimated",
                source=source,
                x=pose["x"],
                y=pose["y"],
                duration_ms=age * 1000,
            )
            self._sampled[source] = (token, now)

    def _read_log(self):
        events, newest = self.store.events_after(self._seq, LOG_BATCH)
        for event in events:
            kind = INCIDENT_KINDS.get(event["kind"])
            if kind:
                # Only the native store's opaque ID. Notes, incident types and map positions stay local.
                ident = event["data"].get("id")
                opaque_id = (
                    ident
                    if isinstance(ident, str) and re.fullmatch(r"[a-z0-9]{4}", ident)
                    else None
                )
                self.emit(kind, source="incident_store", correlation_id=opaque_id)
            self._seq = event["seq"]
        return self._seq < newest

    async def _watch(self):
        while True:
            try:
                self._sample(time.monotonic())
                self._read_log()
            except Exception:
                log.exception("native telemetry read failed")
            await asyncio.sleep(POLL_S)

    def use_store(self, store):
        if store is self.store:
            return
        while self._read_log():
            pass
        self.store = store
        _, self._seq = store.events_after(0, 0)

    def start(self):
        _, self._seq = self.store.events_after(
            0, 0
        )  # previous runs belong to their original mission
        self._states.clear()
        self._sampled.clear()
        self._task = asyncio.create_task(self._watch())

    async def close(self):
        if self._task is None:
            return
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None
        # Native producers have stopped by this point. Drain successful writes before mission_ended.
        while self._read_log():
            await asyncio.sleep(0)
