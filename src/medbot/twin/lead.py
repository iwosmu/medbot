"""Lead to safety with the simulated Cerber (docs/lead.md): the twin carries out what lead/machine.py says.

The panel asks for a plan (the nearest exit by path, from <map stem>.places.json), the operator confirms, and
the twin walks the legs at the lead's speed, turns on the spot to look back, and looks for the simulated
person five times a second. The person (SimPerson) follows the robot's own track with a lag, at a slow walk;
by the "person" parameter it follows, stops for a while, leaves (stays where it is until Cerber comes back
to it), or there is nobody. Stop, Space, a click on the floor, a teleport, a search, the simulated link and a
panel nobody watches end the lead, as they end a walk. With the walk back switched on (recovery.py) a lost link
pauses the lead instead, as it pauses the search (search.py): the real watchdog has the robot until the person
answers, then the lead goes on, or asks the operator when the watchdog walked Cerber back.

A simulation. Nothing here knows where the real robot is, and nothing here can move it.
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING

import numpy as np

from ..lead.machine import Finish, Halt, Hold, Lead, LeadRules, Look, NoWay, Turn, Walk, choose, length, point_at
from . import params
from .body import wrap
from .grid import FLOOR
from .search import HELD

if TYPE_CHECKING:
    from .sim import Twin

IN_THE_WAY = 2
LOOK_EVERY_S = 0.2  # ASSUMED: 5 pictures a second, as the simulated search
DETECT_P = 0.9  # ASSUMED: a standing person in view and in reach is found in this share of the pictures
SEE_M = 6.0  # ASSUMED: the camera finds a standing person this far; the lead counts only those within near_m
HFOV_DEG = 90.0  # ASSUMED, as search/locate.Camera
PERSON_MPS = 0.25  # ASSUMED: a person with a hurt leg, a little slower than the robot leads
LAG_M = 1.5  # the person keeps this far behind the robot, along its track
PAUSE_S = 60.0  # "stops": the person stands this long once, after the first leg: longer than a turn, a leg and the wait (20 s)
COME_BACK_M = 0.5  # "leaves": the person follows again once Cerber comes back toward them by this much
PERSONS = ("follows", "stops", "leaves", "nobody")
# The twin's stop reasons, in the words the lead's end gives.
ENDED = {
    "operator": "Stop in the panel",
    "link": "the simulated link was lost: the robot stopped, as the watchdog stops it",
    "blocked": "the way is blocked",
    "silent": "nobody watched the panel for 3 s",
    "map": "a new map came",
    "goto": "a click on the floor sent Cerber elsewhere",
    "teleport": "Cerber was put in another place",
}
# Why a lead pauses (with the walk back switched on), and why it cannot start now.
PAUSED = {
    "link": "the simulated link was lost: the watchdog has Cerber",
    "recovery": "the watchdog has Cerber: it walks back or waits for the person's answer",
}


class SimPerson:
    """A made-up person who walks behind the robot along its track."""

    def __init__(self, twin: Twin, mode: str):
        self.twin, self.mode = twin, mode
        p = twin.pose
        here = (p.x, p.y)
        behind = (p.x - 1.0 * math.cos(p.yaw), p.y - 1.0 * math.sin(p.yaw))
        self.trail = [behind if self._floor(behind) else here, here]
        self.lengths = [0.0, math.dist(*self.trail)]  # metres along the track at each point
        self.s = 0.0  # how far along the track the person is
        self.pause_until: float | None = None
        self.paused = self.left = self.came_back = False
        self.farthest = 0.0  # "leaves": the farthest Cerber has been from the person since they stayed
        self.doing = "nobody" if mode == "nobody" else "follows"

    def _floor(self, xy) -> bool:
        g = self.twin.grid
        c, r = g.cell(*xy)
        return g.inside(c, r) and int(g.cells[r, c]) == FLOOR

    def _clear(self, a, b) -> bool:
        """Nothing in the way on the straight line from a to b, every half cell."""
        g = self.twin.grid
        n = max(1, int(math.dist(a, b) / (g.res / 2)))
        for i in range(n + 1):
            c, r = g.cell(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
            if not g.inside(c, r) or int(g.cells[r, c]) != FLOOR:
                return False
        return True

    @property
    def xy(self) -> tuple[float, float] | None:
        if self.mode == "nobody":
            return None
        return point_at(self.trail, self.s)

    def step(self, dt: float, legs_done: int, now: float) -> None:
        p = self.twin.pose
        robot = (p.x, p.y)
        if math.dist(self.trail[-1], robot) >= 0.05:
            self.lengths.append(self.lengths[-1] + math.dist(self.trail[-1], robot))
            self.trail.append(robot)
        if self.mode == "nobody":
            return
        me = self.xy
        if self.mode == "stops" and legs_done >= 1 and not self.paused:
            self.paused, self.pause_until = True, now + PAUSE_S
        if self.pause_until is not None and now < self.pause_until:
            self.doing = "stopped"
            return
        if self.mode == "leaves" and legs_done >= 1 and not self.came_back:
            self.left = True
        if self.left:
            d = math.dist(me, robot)
            self.farthest = max(self.farthest, d)
            if self.farthest - d < COME_BACK_M:
                self.doing = "stays"
                return
            self.left, self.came_back = False, True
        # The robot came back toward the person: a new track from here, not the old one with its fold.
        if self.lengths[-1] - self.s > math.dist(me, robot) + 1.0 and self._clear(me, robot):
            self.trail, self.lengths, self.s = [me, robot], [0.0, math.dist(me, robot)], 0.0
        self.doing = "follows"
        target = self.lengths[-1] - LAG_M
        if target > self.s:
            self.s = min(target, self.s + PERSON_MPS * dt)

    def report(self) -> dict:
        xy = self.xy
        return {"mode": self.mode, "doing": self.doing, "x": None if xy is None else round(xy[0], 3), "y": None if xy is None else round(xy[1], 3)}


class TwinLead:
    """One lead of the twin: its plan until the confirm, then the lead itself."""

    def __init__(self, twin: Twin, plan, rules: LeadRules, id: int, seed: int = 11):
        self.twin, self.rules, self.id = twin, rules, id
        self.machine = Lead(plan, rules, emit=twin._say)
        self.planned_at = twin.time
        self.person: SimPerson | None = None
        self.watched = False
        self.next_look = twin.time
        self.looks = 0
        self.rng = random.Random(seed)
        self.walked_back = False  # the watchdog walked Cerber back during this pause
        g = twin.grid
        self.res, self.origin, self.opaque = g.res, (g.origin_x, g.origin_y), g.cells == IN_THE_WAY

    @property
    def active(self) -> bool:
        return self.machine.active

    def _pose(self) -> tuple[float, float, float]:
        p = self.twin.pose
        return p.x, p.y, p.yaw

    # --- the machine's commands ---

    def _do(self, commands: list) -> None:
        tw = self.twin
        for c in commands:
            if isinstance(c, Walk):
                answer = tw.goto(c.to[0], c.to[1], own=True, v_max=self.rules.mps)
                if answer.get("t") == "rejected" and answer.get("reason") in HELD:
                    self.pause(answer["reason"])  # the watchdog or the lost link: wait for them, as the search does
                    return
                if answer.get("t") != "path":
                    self._do(self.machine.walked(tw.time, self._pose(), False, f"no way to the next point of the path ({answer.get('reason')})"))
                    return
            elif isinstance(c, Turn):
                turn = wrap(c.heading - tw.pose.yaw)
                if abs(turn) < math.radians(2):
                    self._do(self.machine.turned(tw.time, self._pose(), True))
                    return
                tw.spin(turn)
            elif isinstance(c, Halt):
                tw.stop("lead")
            elif isinstance(c, (Look, Hold, Finish)):
                pass

    # --- what the twin tells it ---

    def begin(self, person: str) -> None:
        self.person = SimPerson(self.twin, person)
        self.watched = self.twin.sockets > 0
        self.next_look = self.twin.time
        self._do(self.machine.start(self.twin.time, self._pose()))

    def arrived(self) -> None:
        self._do(self.machine.walked(self.twin.time, self._pose(), True))

    def spun(self) -> None:
        self._do(self.machine.turned(self.twin.time, self._pose(), True))

    def end(self, reason: str) -> None:
        self._do(self.machine.stop(self.twin.time, self._pose(), ENDED.get(reason, reason)))

    def pause(self, why: str) -> None:
        """The link went with the walk back switched on: the watchdog has the robot now. The lead waits (search.py does the same)."""
        if not self.active or self.machine.state == "paused":
            return
        self.walked_back = False
        self.twin.spin(0.0)  # a look back ends here; the turn starts again after the pause
        self._do(self.machine.pause(self.twin.time, self._pose(), PAUSED.get(why, why)))

    def _go_on(self) -> None:
        """While paused: goes on once the watchdog drives again and the link is up, that is when the person answered."""
        rec = self.twin.recovery
        if rec.state in ("back", "listen", "wait", "probe"):
            self.walked_back = True
        if rec.holds_motion() or rec.refuses():
            return
        self.next_look = max(self.next_look, self.twin.time)  # no pictures were taken while paused: none are owed
        self._do(self.machine.resume(self.twin.time, self._pose(), self.walked_back))

    def tick(self) -> None:
        tw, m = self.twin, self.machine
        if self.person is not None:
            self.person.step(params.STEP_S, m.legs_done, tw.time)
        if m.state == "paused":
            self._go_on()
            return
        if m.watching:
            while tw.time >= self.next_look and m.watching:
                self.next_look += LOOK_EVERY_S
                self.looks += 1
                seen = self._sees()
                if seen is not None:
                    self._do(m.seen(tw.time, self._pose(), seen))
        else:
            self.next_look = tw.time
        if m.active:
            self._do(m.tick(tw.time, self._pose()))

    def operator(self, what: str) -> None:
        """Person follows, Go back, Go on, End. ValueError when it is not a choice now."""
        tw, m = self.twin, self.machine
        if what == "follows":
            self._do(m.follows(tw.time, self._pose()))
            return
        if what == "end" and m.active and (tw.follower is not None or tw._spin != 0):
            tw.stop("lead")  # it stands first; then the lead ends with the operator's reason
        self._do(m.choose(tw.time, self._pose(), what))

    # --- looking ---

    def _sees(self) -> float | None:
        """Metres to the person when the camera has them in view, in reach, in line of sight, and the picture finds them."""
        xy = self.person.xy if self.person is not None else None
        if xy is None:
            return None
        p = self.twin.pose
        d = math.hypot(xy[0] - p.x, xy[1] - p.y)
        if d > SEE_M or d < 0.2:
            return None
        if abs(wrap(math.atan2(xy[1] - p.y, xy[0] - p.x) - p.yaw)) > math.radians(HFOV_DEG) / 2:
            return None
        n = max(1, int((d - 0.3) / (self.res / 2)))
        t = np.arange(1, n + 1) * (self.res / 2) / d
        xs, ys = p.x + (xy[0] - p.x) * t, p.y + (xy[1] - p.y) * t
        cols = np.floor((xs - self.origin[0]) / self.res).astype(int)
        rows = self.opaque.shape[0] - 1 - np.floor((ys - self.origin[1]) / self.res).astype(int)
        inside = (rows >= 0) & (rows < self.opaque.shape[0]) & (cols >= 0) & (cols < self.opaque.shape[1])
        if self.opaque[rows[inside], cols[inside]].any():
            return None
        if self.rng.random() > DETECT_P:
            return None
        return d

    # --- for the page ---

    def report(self) -> dict:
        tw = self.twin
        r = self.machine.report(tw.time) | {"id": self.id, "source": "sim", "looks": self.looks, "hfov_deg": HFOV_DEG, "see_m": SEE_M}
        r["person"] = None if self.person is None else self.person.report()
        if self.machine.state == "planned":
            r["age_s"] = round(tw.time - self.planned_at, 1)
        return r


# --- the panel's requests ---------------------------------------------------------------


def _rejected(twin: Twin, code: str, text: str) -> dict:
    twin._say("lead.refused", {"reason": text, "code": code, "x": round(twin.pose.x, 3), "y": round(twin.pose.y, 3)})
    return {"t": "rejected", "what": "lead", "reason": code, "detail": text}


def _route(twin: Twin, rules: LeadRules):
    """route(start, goal) for lead/machine.choose, on the twin's own planner: the path, or why not."""

    def route(start, goal):
        here = twin._start()
        if here is None:
            return "Cerber stands where it may not walk"
        area = twin.mask.area_at(*here[1])
        near = twin._nearest(goal[0], goal[1], area)
        if near is None or near[2] > rules.short_m:
            return f"no floor Cerber can reach within {rules.short_m:.1f} m of it"
        answer = twin._route(near[0], near[1])
        if len(answer) == 2:
            return {"unreachable": "no way there", "blocked": "a Blocked path tag closes the way"}.get(answer[0], answer[0])
        return [tuple(p) for p in answer[0].points]

    return route


def lead_request(twin: Twin, do, body: dict) -> dict:
    rules = twin.lead_rules or LeadRules()
    lead = twin.lead
    if do == "plan":
        if twin.grid is None:
            return _rejected(twin, "no_map", "There is no map")
        if lead is not None and lead.active:
            return _rejected(twin, "busy", "A lead is under way: stop it first")
        refused = twin.recovery.refuses()
        if refused:
            return _rejected(twin, refused, "Not now: " + PAUSED[refused])
        if twin.search is not None and twin.search.active:
            return _rejected(twin, "busy", "A search is under way: stop it first")
        if twin.follower is not None or twin._spin != 0:
            return _rejected(twin, "moving", "Cerber is walking: stop it first")
        twin.lead = None
        twin._find_blocked(walk=False)
        exits, why = twin._ways_out()
        try:
            plan = choose((twin.pose.x, twin.pose.y), exits, _route(twin, rules), rules)
        except NoWay as e:
            return _rejected(twin, e.code, str(e) if e.code != "no_exit" or not why or why.startswith("no exit") else why)
        twin._lead_ids = getattr(twin, "_lead_ids", 0) + 1
        twin.lead = TwinLead(twin, plan, rules, twin._lead_ids)
        twin._say("lead.planned", {"id": twin._lead_ids, "exit": plan.exit["name"], "length_m": round(plan.length_m, 2), "walk_m": round(plan.walk_m, 2),
                                   "legs": len(plan.bounds), "x": round(twin.pose.x, 3), "y": round(twin.pose.y, 3), "heading": round(twin.pose.yaw, 3)})  # fmt: skip
        return {"t": "lead"} | twin.lead.report()
    if do == "go":
        person = body.get("person", "follows")
        if person not in PERSONS:
            raise ValueError("'person' must be one of " + ", ".join(PERSONS))
        if lead is None or lead.machine.state != "planned" or body.get("id") != lead.id:
            return _rejected(twin, "gone", "That plan is gone: press Lead to safety again")
        if twin.time - lead.planned_at > rules.plan_age_s:
            return _rejected(twin, "old", f"The plan is older than {rules.plan_age_s:.0f} s: press Lead to safety again")
        start = lead.machine.plan.start
        if math.dist((twin.pose.x, twin.pose.y), start) > rules.plan_moved_m:
            return _rejected(twin, "moved", "Cerber moved since the plan: press Lead to safety again")
        if twin.follower is not None or twin._spin != 0 or (twin.search is not None and twin.search.active):
            return _rejected(twin, "moving", "Cerber is walking: stop it first")
        refused = twin.recovery.refuses()
        if refused:
            return _rejected(twin, refused, "Not now: " + PAUSED[refused])
        lead.begin(person)
        return {"t": "lead"} | lead.report()
    if do == "cancel":
        if lead is not None and lead.machine.state == "planned":
            twin.lead = None
        return {"t": "lead"} | twin.lead_report()
    if do == "clear":  # "Done": the card of a lead that ended goes
        if lead is not None and not lead.active:
            twin.lead = None
        return {"t": "lead"} | twin.lead_report()
    if do in ("follows", "back", "on", "end"):
        if lead is None or not lead.active:
            return _rejected(twin, "none", "No lead is under way")
        try:
            lead.operator(do)
        except ValueError as e:
            return _rejected(twin, "not_now", str(e))
        return {"t": "lead"} | lead.report()
    raise ValueError("'do' must be plan, go, follows, back, on, end, cancel or clear")
