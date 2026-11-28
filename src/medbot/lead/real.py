"""Lead to safety with the REAL robot, behind --allow-lead (it needs --allow-walk and the camera). Wired, off by
default, never run on the robot. The bench: python -m medbot.nav.bench_walk --case lead lead-alone.

It carries out what lead/machine.py says, and moves the robot only through the RealWalk it is given:
  plan     POST /api/lead/plan: the nearest exit by path from where the robot stands. Nothing moves. The panel
           shows it: this is the confirm.
  start    {"t": "lead", "id"} on /ws/walk, from the page that confirms. That page owns every leg and turn, as it
           owns a walk: it must stay connected and keep pinging.
  Walk     a leg: a RealWalk plan + start (every rule of nav/walk.py), slower when --lead-mps asks. A leg the
           walk's margin refuses is tried at half and a quarter; one that ends for any reason but its arrival
           ends the lead. On the way back toward the person the detector reads the camera while it walks.
  Turn     RealWalk.turn: on the spot, every check of a walk (nav/follower.py Turner).
  Look     the robot stands; the camera's newest picture goes through the person detector four times a second;
           each box is placed on the map (search/locate.py) and its distance from the robot is what counts.
  Hold     the robot stands and the panel asks the operator.
Stops: Stop in the panel, Space, POST /api/lead/stop and /api/walk/stop, the drive page's STOP, any teleop key,
the dead-man, the watchdog, a page that closes or says nothing for 3 s: each ends the lead, also between two
legs and during a wait (Driver.stops: a leg that arrives ends with Driver.release, which is not a stop). The
lead's own stop, when it sees the person on its way back, is the only one that does not end it.

The link: when it is lost, the dead-man and the watchdog stop the robot, as always. The lead does nothing more
about it in this version (docs/lead.md).
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable

import numpy as np
from fastapi import HTTPException, Request

from ..nav.follower import Limits
from ..nav.walk import Refused
from ..search import locate
from ..search.real import along
from .machine import Finish, Halt, Hold, Lead, LeadRules, Look, NoWay, Turn, Walk, choose

SEEN = "the lead saw the person"  # the reason the lead gives the walk it stops on its way back
OPERATOR = ("follows", "back", "on", "end")


def reach(ok: np.ndarray, start: tuple[int, int] | None) -> np.ndarray:
    """The cells joined to start through ok cells (8 neighbours), as the planner moves. None: no cell."""
    out = np.zeros_like(ok, dtype=bool)
    if start is None:
        return out
    h, w = ok.shape
    free, seen = ok.tolist(), out.tolist()
    todo = deque([start])
    seen[start[0]][start[1]] = True
    while todo:
        r, c = todo.popleft()
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                nr, nc = r + dr, c + dc
                if 0 <= nr < h and 0 <= nc < w and free[nr][nc] and not seen[nr][nc]:
                    seen[nr][nc] = True
                    todo.append((nr, nc))
    return np.array(seen, dtype=bool)


class RealLead:
    """The one real lead medbot may have at a time. It walks and turns only through the RealWalk it is given."""

    def __init__(self, walk, frames: Callable[[], object], detector: Callable[[], object], rules: LeadRules = LeadRules(), *,
                 allowed: bool = False, exits: Callable[[], tuple[list, str | None]] = lambda: ([], "no map"),
                 emit=lambda kind, data: None, clock: Callable[[], float] = time.monotonic, cam: locate.Camera = locate.Camera(),
                 look_every_s: float = 0.25, arrive_m: float = 0.3, max_legs: int = 12, owner_quiet_s: float = 3.0) -> None:  # fmt: skip
        self.walk, self.rules, self.allowed, self.exits, self.emit, self.clock, self.cam = walk, rules, allowed, exits, emit, clock, cam
        self.look_every_s, self.arrive_m, self.max_legs, self.owner_quiet_s = look_every_s, arrive_m, max_legs, owner_quiet_s
        self._frames_of, self._detector_of = frames, detector
        self.frames = None
        self.detector = None
        self.detector_why: str | None = None
        self.machine: Lead | None = None
        self.id = 0
        self.planned_at = 0.0
        self.owner: object | None = None
        self.owner_heard = 0.0
        self.task: asyncio.Task | None = None
        self.halted: str | None = None
        self.asks: deque[str] = deque()
        self.looks = 0
        self._stops = 0
        self._verified: Callable[[], bool] | None = None  # --fleet: the starting page's robot verification

    # --- what may happen now ------------------------------------------------------

    def why_off(self) -> str | None:
        if not self.allowed:
            return "real leads are off: start medbot with --allow-lead (and --allow-walk)"
        return self.walk.why_off() or self.detector_why

    @property
    def running(self) -> bool:
        return self.machine is not None and self.machine.active

    def _log(self, kind: str, data: dict) -> None:
        try:
            self.emit(kind, {**data, "source": "real"})
        except Exception:  # a log that cannot be written must not stop a stop
            pass

    def _pose(self) -> tuple[float, float, float]:
        p = self.walk.pose_now()
        return p.x, p.y, p.yaw

    def _pose_or_last(self) -> tuple[float, float, float]:
        try:
            return self._pose()
        except Refused:
            f = getattr(self.walk, "follower", None)
            p = getattr(f, "pose", None)
            return (p.x, p.y, p.yaw) if p is not None else (math.nan, math.nan, math.nan)

    # --- plan (the confirm), start, stop -----------------------------------------

    def _route(self, floor, start):
        """The route to each exit: from the robot to the nearest place it may stand within short_m of the exit, in
        its own part of the floor (the parts are found once: a failed search over the whole floor is slow)."""
        planner = self.walk.planner
        ok = planner.allowed(floor)[0]
        s = floor.cell(*start)
        s = planner._nearest(ok, s, int(planner.start_snap_m / floor.resolution)) if floor.inside(*s) else None
        rows, cols = np.nonzero(reach(ok, s))
        xs = floor.origin[0] + (cols + 0.5) * floor.resolution
        ys = floor.origin[1] + (floor.shape[0] - 1 - rows + 0.5) * floor.resolution

        def route(start, goal):
            if not len(xs):
                return "the robot does not stand on floor it may walk on"
            d = np.hypot(xs - goal[0], ys - goal[1])
            near = int(d.argmin())
            if d[near] > self.rules.short_m:
                return f"no floor joined to the robot's within {self.rules.short_m:.1f} m of it"
            for i in np.argsort(d)[:5].tolist():
                if d[i] > self.rules.short_m:
                    break
                plan = planner.plan(floor, start, (float(xs[i]), float(ys[i])))
                if plan.ok:
                    return plan.path
                if plan.reason in ("start blocked", "start off the map"):
                    return plan.reason + (f": {plan.detail}" if plan.detail else "")
            return "no path there"

        return route

    async def make_plan(self) -> dict:
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.running:
                raise Refused("a lead is under way: stop it first")
            if self.walk.state == "walking" or (self.walk.search is not None and self.walk.search.running):
                raise Refused("the robot is walking: stop it first")
            if self.detector is None:
                try:
                    self.detector = await asyncio.to_thread(self._detector_of)
                except (FileNotFoundError, ValueError, OSError) as e:
                    self.detector_why = f"no person detector: {e}"
                    raise Refused(self.detector_why) from None
            self.machine = None
            x, y, yaw = self._pose()
            exits, why = self.exits()
            route = await asyncio.to_thread(self._route, self.walk.floor, (x, y))
            try:
                plan = await asyncio.to_thread(choose, (x, y), exits, route, self.rules)
            except NoWay as e:
                raise Refused(str(e) if e.code != "no_exit" else "Add an exit on the map first") from None
        except Refused as e:
            self._log("lead.refused", {"reason": str(e)})
            raise
        self.id += 1
        self.planned_at = self.clock()
        self.machine = Lead(plan, self.rules, emit=self._log)
        self._log("lead.planned", {"id": self.id, "exit": plan.exit["name"], "length_m": round(plan.length_m, 2), "walk_m": round(plan.walk_m, 2),
                                   "legs": len(plan.bounds), "x": round(x, 3), "y": round(y, 3), "heading": round(yaw, 3)})  # fmt: skip
        return self.snapshot()

    def start(self, plan_id, owner: object, *, verified: Callable[[], bool] | None = None) -> None:
        """`verified` (--fleet): the robot verification of the page that confirms. No leg and no turn starts once it
        is false, and each one checks it on every tick too (nav/walk.py RealWalk._run)."""
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.running:
                raise Refused("a lead is under way")
            m = self.machine
            if m is None or m.state != "planned" or plan_id != self.id:
                raise Refused("that lead plan is gone: press Lead to safety again")
            age = self.clock() - self.planned_at
            if age > self.rules.plan_age_s:
                raise Refused(f"the lead plan is {age:.0f} s old: press Lead to safety again")
            if self.walk.state == "walking" or self.walk.driver.moving or self.walk.driver.auto:
                raise Refused("the robot is driven now: let it stand first")
            x, y, yaw = self._pose()
            moved = math.dist((x, y), m.plan.start)
            if moved > self.rules.plan_moved_m:
                raise Refused(f"the robot is {moved:.2f} m from where the lead plan starts: press Lead to safety again")
        except Refused as e:
            self._log("lead.refused", {"id": plan_id, "reason": str(e)})
            raise
        self.owner, self.owner_heard, self.halted, self.looks = owner, self.clock(), None, 0
        self._verified = verified
        self.asks.clear()
        self.frames = self._frames_of()
        self.frames.start()
        self._stops = getattr(self.walk.driver, "stops", 0)
        commands = m.start(self.clock(), (x, y, yaw))
        self.task = asyncio.create_task(self._run(commands))

    def stop(self, why: str) -> bool:
        """End the lead: a leg or a turn under way stops at once. False when none runs (a plan is forgotten)."""
        if not self.running:
            if self.machine is not None and self.machine.state == "planned":
                self.machine = None
            return False
        self.halted = self.halted or why
        self.walk.stop(why)
        return True

    def ask(self, what: str) -> None:
        """The operator's buttons: follows, back, on, end; cancel (a plan), clear (a lead that ended). Refused when not now."""
        if what == "cancel":
            if self.machine is not None and self.machine.state == "planned":
                self.machine = None
            return
        if what == "clear":
            if self.machine is not None and not self.machine.active and self.machine.state != "planned":
                self.machine = None
            return
        if what not in OPERATOR:
            raise Refused("not a choice: follows, back, on, end, cancel or clear")
        if not self.running:
            raise Refused("no lead is under way")
        if what in ("back", "on") and self.machine.state != "not_following":
            raise Refused(f"not now: the lead is {self.machine.state}")
        if what == "end":  # the robot stands at once, whatever it does: a leg, a turn, a look
            self.stop("the operator ended it")
            return
        self.asks.append(what)

    def heard(self, who: object) -> None:
        if who is self.owner:
            self.owner_heard = self.clock()

    async def close(self) -> None:
        self.stop("medbot shuts down")
        if self.task is not None:
            try:
                await asyncio.wait_for(self.task, 3.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass

    # --- the lead -----------------------------------------------------------------

    def _guard(self) -> str | None:
        """Why the lead must end now, between and around the legs. None: go on."""
        if self.halted:
            return self.halted
        if self._verified is not None and not self._verified():
            return "Robot verification expired"
        if getattr(self.walk.driver, "stops", 0) != self._stops:
            return "a stop came (STOP, Space, the drive page, the dead-man or the watchdog)"
        if self.walk.driver.moving:
            return "teleop took over"
        if self.clock() - self.owner_heard > self.owner_quiet_s:
            return f"the page that started the lead said nothing for {self.owner_quiet_s:.0f} s"
        return None

    def _end(self, why: str) -> list:
        return self.machine.stop(self.clock(), self._pose_or_last(), why)

    def _operator(self) -> list | None:
        """The operator's newest button, as the machine answers it. None when there is none."""
        if not self.asks:
            return None
        what = self.asks.popleft()
        m, now, pose = self.machine, self.clock(), self._pose_or_last()
        if what == "follows":
            return m.follows(now, pose)
        try:
            return m.choose(now, pose, what)
        except ValueError:
            return []

    def _checked(self) -> dict:
        """--fleet: the starting page's verification goes into each leg and turn (nothing without --fleet)."""
        return {} if self._verified is None else {"verified": self._verified}

    def _own_stop(self, why: str) -> None:
        """Stop the leg or the turn under way, as the lead itself: the only stop that does not end it."""
        if self.walk.stop(why):
            self._stops += 1

    async def _run(self, commands: list) -> None:
        try:
            while self.machine.active:
                commands = await self._carry(commands)
        except Exception as e:  # the lead's own failure: the robot stops
            self.walk.stop(f"the lead failed: {type(e).__name__}: {e}")
            if self.machine.active:
                self._end(f"the lead failed: {type(e).__name__}: {e}")
        finally:
            if self.frames is not None:
                self.frames.stop()
            self.owner = None

    async def _carry(self, commands: list) -> list:
        for c in commands:
            if isinstance(c, Walk):
                return await self._walk_to(c)
            if isinstance(c, Turn):
                return await self._turn(c)
            if isinstance(c, (Look, Hold)):
                return await self._stand()
            if isinstance(c, Finish):
                return []
        if self.machine.active:  # nothing to carry out (a button that changed nothing): stand and wait
            return await self._stand()
        return []

    async def _walk_to(self, c: Walk) -> list:
        """Legs to the point of the path. The machine's answer to how it ended."""
        m = self.machine
        limits = Limits(vx=self.rules.mps, vy=0.0, yaw=self.rules.turn_rad_s)
        for _ in range(self.max_legs):
            why = self._guard()
            if why:
                return self._end(why)
            try:
                x, y, yaw = self._pose()
            except Refused as e:
                return m.walked(self.clock(), self._pose_or_last(), False, str(e))
            if math.dist((x, y), c.to) <= self.arrive_m:
                return m.walked(self.clock(), (x, y, yaw), True)
            route = await asyncio.to_thread(self.walk.planner.plan, self.walk.floor, (x, y), c.to)
            if not route.ok:
                return m.walked(self.clock(), (x, y, yaw), False, f"no way to the next point of the path: {route.reason}")
            started, reason = False, ""
            for leg in (self.rules.leg_m, self.rules.leg_m / 2, self.rules.leg_m / 4):
                end = along(route.path, leg)
                try:
                    await self.walk.make_plan(*end)
                    why = self._guard()
                    if why:  # a stop while the leg was planned
                        self.walk.forget_plan()
                        return self._end(why)
                    self.walk.start(self.walk.plan["id"], self.owner, limits, **self._checked())
                    started = True
                    break
                except Refused as e:
                    reason = str(e)
                    if not reason.startswith("the path passes"):  # only the margin is worth a shorter leg
                        break
            if not started:
                return m.walked(self.clock(), (x, y, yaw), False, f"a leg was refused: {reason}")
            answer = await self._while_moving(looking=c.back)
            if answer is not None:
                return answer
            r = self.walk.result or {}
            if r.get("outcome") != "arrived":
                return m.walked(self.clock(), self._pose_or_last(), False, self.halted or f"a leg ended: {r.get('reason') or r.get('outcome') or 'no result'}")
        return m.walked(self.clock(), self._pose_or_last(), False, f"more than {self.max_legs} legs to one point of the path")

    async def _while_moving(self, looking: bool) -> list | None:
        """Wait for the leg or the turn under way. Commands when the lead goes another way meanwhile (the person seen,
        or "Person follows", on the way back); None when the motion ended by itself (its result says how)."""
        while self.walk.state == "walking":
            answer = self._operator()
            if not answer and looking:
                answer = await self._look_once()
            if answer:  # the lead stops this motion itself: the one stop that does not end it
                self._own_stop(SEEN)
                while self.walk.state == "walking":
                    await asyncio.sleep(0.02)
                return [c for c in answer if not isinstance(c, Halt)]
            await asyncio.sleep(self.look_every_s if looking else 0.05)
        return [] if not self.machine.active else None

    async def _turn(self, c: Turn) -> list:
        m = self.machine
        why = self._guard()
        if why:
            return self._end(why)
        limits = Limits(vx=0.0, vy=0.0, yaw=self.rules.turn_rad_s)
        try:
            self.walk.turn(c.heading, self.owner, limits, **self._checked())
        except Refused as e:
            return m.turned(self.clock(), self._pose_or_last(), False, f"the turn was refused: {e}")
        answer = await self._while_moving(looking=False)
        if answer is not None:
            return answer
        r = self.walk.result or {}
        ok = r.get("outcome") == "arrived"
        return m.turned(self.clock(), self._pose_or_last(), ok, "" if ok else self.halted or f"the turn ended: {r.get('reason') or r.get('outcome')}")

    async def _stand(self) -> list:
        """It stands: it looks (looking, waiting) or waits for the operator (not following)."""
        m = self.machine
        while m.active:
            why = self._guard()
            if why:
                return self._end(why)
            answer = self._operator()
            if answer:
                return answer
            if m.watching:
                answer = await self._look_once()
                if answer:
                    return answer
            answer = m.tick(self.clock(), self._pose_or_last())
            if answer:
                return answer
            await asyncio.sleep(self.look_every_s)
        return []

    async def _look_once(self) -> list:
        """One picture through the detector; the machine's answer when a person was seen near enough."""
        f = self.frames.latest() if self.frames is not None else None
        if f is None or self.clock() - f[1] > 1.0 or self.detector is None:
            return []
        try:
            x, y, yaw = self._pose()
        except Refused:
            return []
        frame, _ = f
        boxes = await asyncio.to_thread(self.detector.detect, frame)
        self.looks += 1
        h, w = frame.shape[:2]
        near = None
        for box in boxes:
            s = locate.place((x, y, yaw), box, (w, h), self.cam, front_m=getattr(self.walk, "front_m", None), pose_err_m=0.3)
            if s is not None:
                d = math.dist((s.x, s.y), (x, y))
                near = d if near is None else min(near, d)
        if near is None:
            return []
        return self.machine.seen(self.clock(), (x, y, yaw), near)

    # --- for the page -----------------------------------------------------------

    def snapshot(self) -> dict:
        off = self.why_off()
        if self.machine is None:
            try:
                exits, why = self.exits()
            except Exception:
                exits, why = [], "the places file cannot be read"
            return {"state": "idle", "exits": len(exits), "why_off": off or why, "allowed": off is None, "source": "real"}
        r = self.machine.report(self.clock()) | {"id": self.id, "source": "real", "person": None, "looks": self.looks, "allowed": off is None, "why_off": off}
        if self.machine.state == "planned":
            r["age_s"] = round(self.clock() - self.planned_at, 1)
        return r


def add_routes(app, guard, lead: RealLead) -> None:
    """GET /api/lead, POST /api/lead/plan, POST /api/lead/do, POST /api/lead/stop. The start is {"t": "lead", "id"} on /ws/walk."""
    app.state.lead = lead

    @app.get("/api/lead")
    async def lead_state(request: Request) -> dict:
        guard(request)
        return {"lead": lead.snapshot()}

    @app.post("/api/lead/plan")
    async def lead_plan(request: Request) -> dict:
        """The nearest exit by path from where the robot stands. Nothing moves: the operator confirms with the plan's id."""
        guard(request)
        try:
            await lead.make_plan()
        except Refused as e:
            raise HTTPException(409, str(e)) from None
        return {"walk": lead.walk.snapshot()}

    @app.post("/api/lead/do")
    async def lead_do(request: Request) -> dict:
        """{"do": "follows" | "back" | "on" | "end" | "cancel" | "clear"}: the operator's buttons."""
        guard(request)
        try:
            body = await request.json()
        except ValueError:
            body = None
        what = body.get("do") if isinstance(body, dict) else None
        try:
            lead.ask(what)
        except Refused as e:
            raise HTTPException(409, str(e)) from None
        await asyncio.sleep(0.15)  # the lead takes the button at its next look
        return {"walk": lead.walk.snapshot()}

    @app.post("/api/lead/stop")
    async def lead_stop(request: Request) -> dict:
        guard(request)
        stopped = lead.stop("the lead's stop route")
        if not stopped:
            lead.walk.driver.stop()  # a stop is always sent
        return {"stopped": stopped, "walk": lead.walk.snapshot()}
