"""Lead to safety: the state machine. Every rule of a lead is here, once (docs/lead.md).

No clock, no robot, no sockets. The twin (twin/lead.py) and the real robot (lead/real.py) each tell it what
happened, with the time and the robot's pose, and do what it answers. So one set of tests covers both.

    planned ─confirm─► walking ─leg done─► turning ─turned─► looking ─look_s─► waiting ─wait_s─► not_following
                          ▲                                    │ seen            │ seen               │
                          └──────────── next leg ──────────────┴─────────────────┘                    │
                          ▲                                                                           │
                          ├──── "Go on anyway" ───────────────────────────────────────────────────────┤
                          └──── seen ◄── going_back ◄── "Go back to the person" ──────────────────────┘
    walking, last leg done ─► at_exit          any stop, a leg that fails, "End" ─► ended

The commands it answers, for the twin or the real robot to carry out:
    Walk(to, back)   walk to this point of the path (one leg, at most leg_m). back: toward the person, looking
    Turn(heading)    turn on the spot to this heading (to look back along the path)
    Look()           stand and look for the person with the camera
    Halt(why)        stop the motion under way at once; its end is not reported back (the lead goes on)
    Hold()           stand and wait for the operator's choice
    Finish()         the lead is over
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

Point = tuple[float, float]
EPS_M = 0.05  # nearer than this along the path is the same place
MIN_LEG_M = 0.3  # a leg shorter than this is not walked: the next boundary is taken

# What the robot "says" to the person in each state: text now, for a voice later (docs/lead.md). One table.
SAYS = {
    "planned": None,
    "walking": "Follow me. I walk slowly.",
    "turning": "I stop and look back for you.",
    "looking": "I wait for you.",
    "waiting": "I wait for you. Come to me.",
    "not_following": "I wait for you here.",
    "going_back": "I come back to you.",
    "paused": "Wait for me here.",
    "at_exit": "This is the exit.",
    "ended": None,
}

ACTIVE = ("walking", "turning", "looking", "waiting", "not_following", "going_back", "paused")
CHOICES = ("back", "on", "end")


@dataclass(frozen=True)
class LeadRules:
    leg_m: float = 3.0  # --lead-leg-m: the longest leg
    mps: float = 0.3  # --lead-mps: the fastest the robot walks while it leads (a person with a hurt leg is slow)
    near_m: float = 4.0  # --lead-near-m: the person seen this near counts as following
    wait_s: float = 20.0  # --lead-wait-s: how long the robot waits and looks after a leg before it asks the operator
    look_s: float = 3.0  # the first part of that wait, before the panel says "Waiting for the person" (ASSUMED)
    short_m: float = 1.5  # the robot stops this far before the exit point; it does not go through a door
    turn_rad_s: float = 0.3  # the turn on the spot to look back, as a real walk turns
    plan_age_s: float = 60.0  # a plan older than this must be made again
    plan_moved_m: float = 0.3  # and so must one the robot has moved this far from


# --- the commands -----------------------------------------------------------------


@dataclass(frozen=True)
class Walk:
    to: Point
    back: bool = False


@dataclass(frozen=True)
class Turn:
    heading: float


@dataclass(frozen=True)
class Look:
    pass


@dataclass(frozen=True)
class Halt:
    why: str


@dataclass(frozen=True)
class Hold:
    pass


@dataclass(frozen=True)
class Finish:
    pass


class NoWay(Exception):
    """No lead can be planned. The text is for the operator; .code is one word for the page."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


# --- the path ---------------------------------------------------------------------


def length(path: list[Point]) -> float:
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))


def point_at(path: list[Point], s: float) -> Point:
    """The point s metres along the path; its ends outside it."""
    if s <= 0:
        return path[0]
    for a, b in zip(path, path[1:]):
        d = math.dist(a, b)
        if d > 0 and s <= d:
            t = s / d
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        s -= d
    return path[-1]


def cut(path: list[Point], a: float, b: float) -> list[Point]:
    """The piece of the path from a to b metres along it (a > b: walked backwards)."""
    lo, hi = min(a, b), max(a, b)
    out, s = [point_at(path, lo)], 0.0
    for p, q in zip(path, path[1:]):
        s += math.dist(p, q)
        if lo < s < hi:
            out.append(q)
    out.append(point_at(path, hi))
    return out if a <= b else out[::-1]


def project(path: list[Point], xy: Point) -> float:
    """How far along the path the point nearest to xy is."""
    best, best_d, s = 0.0, math.inf, 0.0
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        dx, dy = bx - ax, by - ay
        seg = dx * dx + dy * dy
        t = 0.0 if seg == 0 else max(0.0, min(1.0, ((xy[0] - ax) * dx + (xy[1] - ay) * dy) / seg))
        d = math.hypot(xy[0] - (ax + t * dx), xy[1] - (ay + t * dy))
        if d < best_d:
            best, best_d = s + t * math.sqrt(seg), d
        s += math.sqrt(seg)
    return best


# --- the plan -----------------------------------------------------------------------


@dataclass
class LeadPlan:
    """The way to one exit: the path to where the robot stops (short_m before the exit), cut into even legs."""

    exit: dict  # {id, kind, name, x, y}
    path: list[Point]  # from the robot to where it stops
    length_m: float  # by path, from the robot to the exit point itself
    walk_m: float  # by path, to where it stops
    bounds: list[float]  # metres along the path where each leg ends; the last is walk_m
    start: Point
    others: list[dict] = field(default_factory=list)  # the other ways out: {name, length_m} or {name, why}

    def as_dict(self) -> dict:
        return {"exit": self.exit, "length_m": round(self.length_m, 2), "walk_m": round(self.walk_m, 2), "legs": len(self.bounds),
                "path": [[round(x, 3), round(y, 3)] for x, y in self.path], "start": {"x": round(self.start[0], 3), "y": round(self.start[1], 3)},
                "others": self.others}  # fmt: skip


def legs(walk_m: float, leg_m: float) -> list[float]:
    """Even legs, none longer than leg_m: where each ends, in metres along the path."""
    n = max(1, math.ceil(walk_m / leg_m - 1e-9))
    return [walk_m * (k + 1) / n for k in range(n)]


def first_within(path: list[Point], goal: Point, r: float) -> float:
    """How far along the path it first comes within r of the goal; the path's length when it never does."""
    s = 0.0
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        dx, dy, fx, fy = bx - ax, by - ay, ax - goal[0], ay - goal[1]
        seg2 = dx * dx + dy * dy
        if fx * fx + fy * fy <= r * r:
            return s
        if seg2 > 0:
            # |f + t d|^2 = r^2: the smaller root, when it is on this piece
            b, c = 2 * (fx * dx + fy * dy), fx * fx + fy * fy - r * r
            disc = b * b - 4 * seg2 * c
            if disc >= 0:
                t = (-b - math.sqrt(disc)) / (2 * seg2)
                if 0.0 <= t <= 1.0:
                    return s + t * math.sqrt(seg2)
        s += math.sqrt(seg2)
    return s


def choose(start: Point, exits: list, route: Callable[[Point, Point], list[Point] | str], rules: LeadRules) -> LeadPlan:
    """The nearest way out BY PATH, not in a straight line. NoWay when there is none.

    exits: objects with id, kind, name, x, y (lead/exits.py). route(start, goal): the path (its first point the
    start, its last a place the robot may stand within short_m of the goal), or why not, in words.
    """
    if not exits:
        raise NoWay("no_exit", "Add an exit on the map first")
    found, refused = [], []
    for e in exits:
        goal = (e.x, e.y)
        if math.dist(start, goal) <= rules.short_m:
            raise NoWay("at_exit", f"Cerber is already within {rules.short_m:.1f} m of {e.name}")
        r = route(start, goal)
        if isinstance(r, str):
            refused.append({"name": e.name, "why": r})
            continue
        full = length(r) + math.dist(r[-1], goal)
        found.append((full, e, r))
    if not found:
        raise NoWay("unreachable", "No exit can be reached from here: " + "; ".join(f"{o['name']}: {o['why']}" for o in refused))
    found.sort(key=lambda f: f[0])
    full, e, path = found[0]
    stop = first_within(path, (e.x, e.y), rules.short_m)
    if stop < MIN_LEG_M:
        raise NoWay("at_exit", f"Cerber is already near {e.name}")
    others = [{"name": o.name, "length_m": round(f, 2)} for f, o, _ in found[1:]] + refused
    return LeadPlan(e.as_dict() if hasattr(e, "as_dict") else dict(e.__dict__), cut(path, 0.0, stop), full, stop, legs(stop, rules.leg_m), start, others)


# --- the lead ---------------------------------------------------------------------


def _pose(pose) -> dict:
    x, y, yaw = pose
    return {"x": round(x, 3), "y": round(y, 3), "heading": round(yaw, 3)}


class Lead:
    """One lead, from the confirm to its end. Each event answers the commands to carry out, in order."""

    def __init__(self, plan: LeadPlan, rules: LeadRules, emit: Callable[[str, dict], None] = lambda kind, data: None):
        self.plan, self.rules, self.emit = plan, rules, emit
        self.state = "planned"
        self.reason: str | None = None  # why it ended
        self.at_m = 0.0  # how far along the path the robot is, as the legs say
        self.target_m: float | None = None  # where the leg under way ends
        self.legs_done = 0  # forward legs walked
        self.back_legs = 0
        self.since = 0.0  # when the state began
        self.look_from = 0.0  # when this look began (looking and waiting are one look)
        self.after_back = False  # this look comes after a leg back toward the person
        self.seen_at: float | None = None
        self.seen_m: float | None = None
        self.seen_by: str | None = None
        self.follows_soon = False  # "Person follows" during a turn: counts once the turn is done
        self.t0 = self.t_end = None
        self.note: str | None = None  # one line for the operator about the last thing that happened
        self.paused_from: str | None = None  # the state a pause holds (the twin's walk back, twin/recovery.py)
        self.paused_at: float | None = None
        self.walked_back = False  # the watchdog walked the robot back during the last pause; cleared by the next leg

    # --- what the page and the adapters read ---

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def watching(self) -> bool:
        """Does the camera look for the person now? While it stands and looks, and while it walks back toward them."""
        return self.state in ("looking", "waiting", "going_back")

    def report(self, now: float) -> dict:
        r = self.rules
        end = self.t_end if self.t_end is not None else now
        return self.plan.as_dict() | {
            "state": self.state, "reason": self.reason, "note": self.note, "says": SAYS.get(self.state),
            "along_m": round(self.at_m, 2), "legs_done": self.legs_done, "leg": self._leg_number(), "back_legs": self.back_legs,
            "seen_s": None if self.seen_at is None else round(now - self.seen_at, 1), "seen_m": None if self.seen_m is None else round(self.seen_m, 1),
            "seen_by": self.seen_by, "paused_from": self.paused_from, "walked_back": self.walked_back,
            "waited_s": round(now - self.look_from, 1) if self.state in ("looking", "waiting") and not self.after_back else None,
            "choices": list(CHOICES) if self.state == "not_following" else [],
            "seconds": None if self.t0 is None else round(end - self.t0, 1),
            "rules": {"leg_m": r.leg_m, "mps": r.mps, "near_m": r.near_m, "wait_s": r.wait_s, "short_m": r.short_m},
        }  # fmt: skip

    def _leg_number(self) -> int:
        """The leg under way, or the last one done: 1 to len(bounds)."""
        at = self.target_m if self.target_m is not None and self.state == "walking" else self.at_m
        return min(len(self.plan.bounds), max(1, sum(1 for b in self.plan.bounds if b < at - EPS_M) + 1))

    # --- the log ---

    def _log(self, kind: str, pose, **data) -> None:
        try:
            self.emit(kind, data | _pose(pose))
        except Exception:  # a log that cannot be written must not stop a stop
            pass

    def _to(self, state: str, now: float) -> None:
        self.state, self.since = state, now

    # --- the legs ---

    def _next_forward(self) -> float:
        later = [b for b in self.plan.bounds if b > self.at_m + MIN_LEG_M]
        end = later[0] if later else self.plan.walk_m
        return min(end, self.at_m + self.rules.leg_m)

    def _next_back(self) -> float:
        earlier = [b for b in [0.0, *self.plan.bounds] if b < self.at_m - MIN_LEG_M]
        end = earlier[-1] if earlier else 0.0
        return max(end, self.at_m - self.rules.leg_m, 0.0)

    def _walk_on(self, now: float, pose) -> list:
        self.walked_back = False
        self.target_m = self._next_forward()
        self._to("walking", now)
        return [Walk(point_at(self.plan.path, self.target_m))]

    def _walk_back(self, now: float, pose) -> list:
        self.walked_back = False
        self.target_m = self._next_back()
        self._to("going_back", now)
        return [Walk(point_at(self.plan.path, self.target_m), back=True)]

    def _end(self, now: float, pose, reason: str) -> list:
        if not self.active:
            return []
        self.reason, self.t_end = reason, now
        self._to("ended", now)
        self.note = reason
        self._log("lead.ended", pose, reason=reason, legs_done=self.legs_done, along_m=round(self.at_m, 2), seconds=round(now - self.t0, 1))
        return [Finish()]

    # --- the events ---

    def start(self, now: float, pose) -> list:
        """The operator confirmed the plan."""
        if self.state != "planned":
            return []
        self.t0 = now
        self._log("lead.started", pose, exit=self.plan.exit["name"], length_m=round(self.plan.length_m, 2), walk_m=round(self.plan.walk_m, 2),
                  legs=len(self.plan.bounds), leg_m=self.rules.leg_m, mps=self.rules.mps)  # fmt: skip
        self.note = None
        return self._walk_on(now, pose)

    def walked(self, now: float, pose, arrived: bool, why: str = "") -> list:
        """The Walk under way ended: it arrived at its point, or it did not (then the lead ends)."""
        if self.state not in ("walking", "going_back"):
            return []
        if not arrived:
            return self._end(now, pose, why or "a leg ended before its end")
        back = self.state == "going_back"
        self.at_m = self.target_m
        self.target_m = None
        if back:
            self.back_legs += 1
            self._log("lead.leg", pose, back=True, along_m=round(self.at_m, 2))
            self.after_back, self.look_from = True, now
            self._to("looking", now)
            return [Look()]
        self.legs_done += 1
        self._log("lead.leg", pose, back=False, leg=self.legs_done, along_m=round(self.at_m, 2), of_m=round(self.plan.walk_m, 2))
        if self.at_m >= self.plan.walk_m - EPS_M:
            self._to("at_exit", now)
            self.t_end, self.reason = now, "at the exit"
            self.note = f"At the exit: {self.plan.exit['name']}"
            self._log("lead.arrived", pose, exit=self.plan.exit["name"], legs_done=self.legs_done, seconds=round(now - self.t0, 1))
            self._log("lead.ended", pose, reason="at the exit", legs_done=self.legs_done, along_m=round(self.at_m, 2), seconds=round(now - self.t0, 1))
            return [Finish()]
        self._to("turning", now)
        return [self._look_back(pose)]

    def _look_back(self, pose) -> Turn:
        """Look back along the path: to a point a metre behind, from where the robot stands."""
        bx, by = point_at(self.plan.path, max(0.0, self.at_m - 1.0))
        return Turn(math.atan2(by - pose[1], bx - pose[0]))

    def turned(self, now: float, pose, ok: bool = True, why: str = "") -> list:
        """The turn to look back is done (ok), or it failed (the lead ends)."""
        if self.state != "turning":
            return []
        if not ok:
            return self._end(now, pose, why or "the turn ended before its end")
        self.after_back, self.look_from = False, now
        self._to("looking", now)
        if self.follows_soon:
            self.follows_soon = False
            return self._seen(now, pose, None, "operator")
        return [Look()]

    def seen(self, now: float, pose, distance_m: float) -> list:
        """The camera saw a person this far from the robot."""
        if not self.watching or distance_m > self.rules.near_m:
            return []
        return self._seen(now, pose, distance_m, "camera")

    def follows(self, now: float, pose) -> list:
        """The operator pressed "Person follows" (they see the camera): it counts as seen."""
        if self.state == "turning":
            self.follows_soon = True
            return []
        if self.state not in ("looking", "waiting", "not_following", "going_back"):
            return []
        return self._seen(now, pose, None, "operator")

    def _seen(self, now: float, pose, distance_m: float | None, by: str) -> list:
        was = self.state
        self.seen_at, self.seen_m, self.seen_by = now, distance_m, by
        self._log("lead.person_seen", pose, by=by, distance_m=None if distance_m is None else round(distance_m, 2), waited_s=round(now - self.look_from, 1))
        out = []
        if was == "going_back":
            self.at_m = project(self.plan.path, (pose[0], pose[1]))  # where it stopped on the way back
            out.append(Halt("the person is seen"))
        if was in ("waiting", "not_following", "going_back") or self.after_back:
            self._log("lead.resumed", pose, how="the person is seen" if by == "camera" else "the operator: person follows")
        self.note = "The person is seen: the next leg" if by == "camera" else "Person follows: the next leg"
        return out + self._walk_on(now, pose)

    def tick(self, now: float, pose) -> list:
        """Time passed. Only the look has times."""
        if self.state not in ("looking", "waiting"):
            return []
        waited = now - self.look_from
        if self.after_back:
            if waited < self.rules.look_s:
                return []
            if self.at_m > EPS_M:
                return self._walk_back(now, pose)  # the next leg back toward the person
            return self._not_following(now, pose, "back at the start of the path; the person was not seen")
        if self.state == "looking" and waited >= self.rules.look_s:
            self._to("waiting", now)
            self._log("lead.waiting", pose, waited_s=round(waited, 1), wait_s=self.rules.wait_s)
            return []
        if self.state == "waiting" and waited >= self.rules.wait_s:
            return self._not_following(now, pose, f"not seen for {waited:.0f} s")
        return []

    def _not_following(self, now: float, pose, why: str) -> list:
        self._log("lead.person_not_seen", pose, why=why, waited_s=round(now - self.look_from, 1))
        self.note = "The person is not following: " + why
        self._to("not_following", now)
        return [Hold()]

    def choose(self, now: float, pose, what: str) -> list:
        """The operator's answer to "person not following": back, on, end. ValueError when it is not a choice now."""
        if what == "end" and self.active:
            return self._end(now, pose, "the operator ended it")
        if self.state != "not_following" or what not in CHOICES:
            raise ValueError(f"not a choice now (the lead is {self.state})")
        if what == "back":
            if self.at_m <= EPS_M:
                raise ValueError("Cerber is at the start of the path: there is no way back along it")
            self._log("lead.going_back", pose, along_m=round(self.at_m, 2))
            self.note = "Going back to the person"
            return self._walk_back(now, pose)
        self._log("lead.resumed", pose, how="the operator: go on anyway")
        self.note = "Going on without the person"
        return self._walk_on(now, pose)

    def pause(self, now: float, pose, why: str) -> list:
        """The link went with the walk back switched on (the twin, twin/recovery.py): the watchdog has the robot now.

        The lead waits where it was. No look counts and no timer runs until resume(). End still ends it.
        """
        if not self.active or self.state == "paused":
            return []
        self.paused_from, self.paused_at = self.state, now
        self._log("lead.paused", pose, why=why, was=self.state, along_m=round(self.at_m, 2))
        self.note = "Paused: " + why
        self._to("paused", now)
        return []

    def resume(self, now: float, pose, walked_back: bool) -> list:
        """The watchdog drives again and the link is up: the person answered. The lead goes on from where it was paused.

        walked_back: the watchdog walked the robot back meanwhile. Then the robot is off its leg and the person
        may be anywhere: the operator chooses (Go back, Go on, End), as for a person not following.
        """
        if self.state != "paused":
            return []
        was, held = self.paused_from, now - (self.paused_at if self.paused_at is not None else now)
        self.paused_from = self.paused_at = None
        self.look_from += held  # the pause is no part of a look or a wait
        self._log("lead.resumed", pose, how="the link is back", walked_back=walked_back, was=was)
        if walked_back:
            self.at_m = min(project(self.plan.path, (pose[0], pose[1])), self.plan.walk_m)  # where it stands now, along the path
            self.target_m = None
            self.walked_back = True
            self.note = "The link was lost and the watchdog walked Cerber back: Go back, Go on or End"
            self._to("not_following", now)
            return [Hold()]
        self._to(was, now)
        self.note = None
        if was in ("walking", "going_back"):
            return [Walk(point_at(self.plan.path, self.target_m), back=was == "going_back")]
        if was == "turning":
            return [self._look_back(pose)]
        if was == "not_following":
            return [Hold()]
        return [Look()]

    def stop(self, now: float, pose, why: str) -> list:
        """A stop from outside: STOP, Space, teleop, the dead-man, the watchdog, a page that left. The lead ends."""
        return self._end(now, pose, why)
