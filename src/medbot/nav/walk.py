"""A real walk to a point the operator clicks in the panel (/panel), behind --allow-walk.

Two steps, never one:
  plan   POST /api/walk/plan {"x", "y"}: the path from where the robot is now to that point,
         its length, or why not. Nothing moves.
  walk   over /ws/walk, {"t": "go", "id": the plan's id}: the robot walks that plan. The page
         that sent "go" must stay connected: a closed socket, or one that says nothing for 3 s,
         ends the walk.
Stop: {"t": "stop"} on /ws/walk, POST /api/walk/stop, POST /api/stop (the drive page's), any
teleop command, the dead-man. GET /api/walk and the socket's messages say the walk's state.

The rules, on top of the follower's own (nav/follower.py: the dead-man through drive.Driver,
teleop wins, a dead goal never resumes, a stale or jumping pose stops it, something ahead
slows and stops it):
  * Off by default: without --allow-walk every route refuses and says how to switch it on.
  * The position is the phone's, placed on the map (nav.phone.PlacedPhone, docs/autonomy.md).
    No plan and no start when the phone is not placed, its pose is stale or its tracking is
    not normal.
  * The goal must be seen floor with room for the robot (the planner's "goal blocked"); the
    path at most --walk-max-m long (default 5 m). A plan older than 60 s, or one the robot
    has walked 0.3 m away from, must be made again.
  * The path keeps 0.46 m (the planner's) plus 25 % of the distance walked from anything that is
    not seen floor: both positions read 10 to 25 % short on the robot (2026-11-28), so the robot
    ends up farther than the map says.
  * The phone's depth reading ("front") must be there: no plan and no start without it, and a
    walk stops when it is missing for 1 s. A missing reading is never read as "nothing ahead".
    --walk-no-front (WalkRules.need_front False) drops this rule: the operator's choice to walk
    with no view ahead. The ultrasound's stop, the person check, Stop and the watchdog stay.
  * 0.3 m/s forward at most, 0.3 rad/s turning, nothing sideways.
  * The odometry (--robot-odom) is a check, not a second position, and nothing fuses the two. With
    --walk-pose odom the roles turn: the odometry is the position (nav.odom.OdomWithView), the phone
    gives only the view ahead, and the check below is a warning, never a stop.
    When it is placed at the start, everything counts from the walk's start (CrossCheck): the
    walk stops when the two drift apart by more than --walk-gap-m (0.5 m) plus --walk-gap-per-m
    (35 %) of the distance walked, when the phone's position jumps against the odometry, when
    one of them says the robot walked less than half of what the other says over the last
    metre, or when the odometry stops being fresh and placed. A plan and a start are refused
    when the two are more than --walk-gap-m apart. After a walk the odometry is placed from the
    phone again, unless this check stopped the walk.
  * The walk plans on the map medbot started with (--map). When a new map comes from the
    phone's scan (phonescan.py), the phone's poses are in the new map's frame, and the panel
    shows the new map at once; the walk does not follow: no plan, no start, and a walk under
    way stops, until medbot is restarted with --map of the new map (nobody has looked at it yet). A walk also refuses and stops when the phone's pose
    names another saved place than that map's medbot_place.
  * Every plan, refusal, start and end goes to the mission log with "source": "real".

Nothing here was tried on the robot. The bench (python -m medbot.nav.bench_walk) walks the
stand-in robot through these routes.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect

import numpy as np

from ..drive import Driver
from .floor import FloorMap
from .watch import AheadWatch
from .follower import Follower, Limits, Outcome, Turner
from .phone import PhoneMount, PlacedPhone
from .planner import GridPlanner, Plan
from .odom import OdomWithView
from .pose import Pose2D, wrap

MAX_ABS = 1e6
STEP_M = 0.02  # a source's walked length grows in steps this long: standing still and swaying adds nothing


@dataclass(frozen=True)
class WalkRules:
    allowed: bool = False  # --allow-walk
    max_plan_m: float = 5.0  # --walk-max-m
    # The check against the odometry (CrossCheck), all from the walk's start:
    gap_m: float = 0.5  # --walk-gap-m: the fixed part. Also the most the two may be apart at a plan or a start
    gap_per_m: float = 0.35  # --walk-gap-per-m: and this part of the distance walked. ASSUMED: the odometry read 30 % short of the phone on Cerber (2026-11-29), 10-25 % before
    jump_m: float = 0.15  # the two moving apart by more than this between two checks, plus:
    jump_mps: float = 0.6  # this much per second between them (ASSUMED: Cerber's top speed), is a jump of the phone's position
    ratio: float = 0.5  # one source walked less than this part of the other's distance over the window: stop
    scale_after_m: float = 1.5  # a straight walk at least this long says how the odometry's scale compares to the phone's
    straight: float = 1.15  # straight: the phone walked at most this part of its distance from the start
    window_m: float = 1.0
    plan_age_s: float = 60.0
    plan_moved_m: float = 0.3
    owner_quiet_s: float = 3.0
    margin_per_m: float = 0.25  # more room from what is not floor: this part of the distance walked to each point of the path
    front_missing_s: float = 1.0  # no depth reading ("front") from the phone for this long: stop (only with hold_s 0)
    # A short gap of the position or of the report ahead holds the walk (the robot stands) instead of ending it
    # (nav/follower.py). Through a relay the link had spikes of 0.3-2 s (2026-11-29); the median was 40 ms.
    hold_s: float = 2.5  # --walk-hold-s: a gap longer than this ends the walk as before; 0: end at once
    hold_move_m: float = 0.30  # the pose may have moved this much during the gap, else the walk ends
    need_ultrasound: bool = False  # --walk-need-ultrasound: no start without a fresh reading from the robot's ultrasound
    need_front: bool = True  # False (--walk-no-front): plan, start and walk with no depth reading from the phone: nothing ahead is seen but by the ultrasound
    # --walk-free: the operator takes the walk's own checks on themselves. No refusal for the odometry's turns, for the
    # phone and the odometry disagreeing, or for a slow link; no extra room for them either. Set with need_front False
    # and margin_per_m 0 (__main__). The planner's own room from walls, the ultrasound's stop, the person check,
    # the page that must be heard, Stop and the watchdog stay.
    free: bool = False
    # --walk-pose: where the walk's position comes from. "phone" (the default): the placed phone, the odometry a check
    # that stops the walk. "odom": the odometry placed on the map (nav.odom.OdomWithView), the phone for the view
    # ahead only, and the check against the phone a warning on the page. In a turn on the spot the phone's position
    # is not usable (measured on Cerber, 2026-11-29: docs/autonomy.md).
    pose: str = "phone"
    # --walk-pose odom: the odometry's position grows less certain with the angle turned. ASSUMED 0.05 m per 90 deg
    # (measured once: the dog slid 17 cm in a 360 deg turn on the spot, the odometry said 5 cm). It widens the
    # plan's margin, and a plan or a turn is refused when it is over gap_m: then place the odometry again.
    turn_slide_m: float = 0.05
    limits: Limits = field(default_factory=lambda: Limits(vx=0.3, vy=0.0, yaw=0.3))  # vx: --walk-speed (never above 0.3)


class Refused(Exception):
    """A plan or a start that is not allowed now. The text is for the operator."""


class CrossCheck:
    """The phone against the odometry during one walk. It only says when to stop; it never makes a position.

    Everything counts from the walk's start: how far apart the two are at the first check is the zero.
    Drift from earlier walks, turns and teleop does not count (it did until 2026-11-29: a walk then ended
    after 0.22 m, because the gap since the placement had already used the whole 0.5 m). Three rules:

      drift   the disagreement since the start is more than gap_m plus gap_per_m of the longer of the two
              walked distances: the two read the same walk with different scales (on Cerber the odometry
              read 30 % short of the phone, 2026-11-29), so the gap grows with the walk;
      jump    the disagreement changes between two checks by more than jump_m plus jump_mps x the time
              between them: more than a walking robot can explain, so the phone's position jumped (a
              relocalisation). The follower's own check (0.30 m between two samples) still holds;
      ratio   over the last window_m one of the two walked less than `ratio` of what the other walked.
    """

    def __init__(self, rules: WalkRules) -> None:
        self.rules = rules
        self.phone_m = self.odom_m = 0.0  # what each one says the robot walked since the start
        self.gap_m = 0.0  # how far the two moved apart since the start
        self.limit_m = rules.gap_m  # the drift rule's limit now: it grows with the walk
        self.start_gap_m: float | None = None  # how far apart the two were at the first check: the zero
        self._zero: tuple[float, float] | None = None  # phone minus odometry at the first check
        self._last: tuple[float, float, float | None, float | None] | None = None  # phone minus odometry, when, and the odometry line's time, at the last check
        self._start: tuple[tuple[float, float], tuple[float, float]] | None = None  # both positions at the first check
        self._now: tuple[tuple[float, float], tuple[float, float]] | None = None  # both positions at the last check
        self._from: tuple[tuple[float, float], tuple[float, float]] | None = None
        self._seen: deque[tuple[float, float]] = deque()  # (phone_m, odom_m) at each check

    def add(self, phone: tuple[float, float], odom: tuple[float, float], now: float | None = None, odom_at: float | None = None) -> str | None:
        """Both robot positions on the map, at `now` (the clock, for the jump rule), and when the odometry's newest line came.
        Returns why the walk must stop, or None."""
        r = self.rules
        d = (phone[0] - odom[0], phone[1] - odom[1])
        if self._zero is None:
            self._zero, self._start, self.start_gap_m = d, (phone, odom), math.hypot(*d)
        if self._last is not None:
            lx, ly, lt, lo = self._last
            change = math.hypot(d[0] - lx, d[1] - ly)
            dt = 0.0 if now is None or lt is None else max(0.0, now - lt)
            # The odometry is fresh for 1.0 s (nav/odom.py STALE_S): after a pause its next line catches up the whole
            # pause at once. So the time a walking robot had is the time since the odometry's last line, when longer.
            if odom_at is not None and lo is not None:
                dt = max(dt, odom_at - lo)
            explained = r.jump_m + r.jump_mps * dt
            if change > explained:
                return (f"the phone's position jumped: the phone and the odometry moved {change:.2f} m apart in {dt:.1f} s, "
                        f"more than a walking robot explains ({explained:.2f} m): the phone may have relocalised, place the robot again")  # fmt: skip
        self._last = (d[0], d[1], now, odom_at)
        self._now = (phone, odom)
        if self._from is None:
            self._from = (phone, odom)
        else:
            p0, o0 = self._from
            dp, do = math.dist(phone, p0), math.dist(odom, o0)
            if dp >= STEP_M:
                self.phone_m += dp
                p0 = phone
            if do >= STEP_M:
                self.odom_m += do
                o0 = odom
            self._from = (p0, o0)
        self.gap_m = math.hypot(d[0] - self._zero[0], d[1] - self._zero[1])
        walked = max(self.phone_m, self.odom_m)
        self.limit_m = r.gap_m + r.gap_per_m * walked
        if self.gap_m > self.limit_m:
            return (f"since the walk's start the phone and the odometry drifted {self.gap_m:.2f} m apart (limit {self.limit_m:.2f} m: "
                    f"{r.gap_m:.2f} m and {r.gap_per_m:.0%} of the {walked:.2f} m walked); the phone says it walked {self.phone_m:.2f} m, "
                    f"the odometry {self.odom_m:.2f} m")  # fmt: skip
        self._seen.append((self.phone_m, self.odom_m))
        # The window: back to the newest check from which one of the two has walked at least window_m.
        while len(self._seen) > 1 and max(self.phone_m - self._seen[1][0], self.odom_m - self._seen[1][1]) >= r.window_m:
            self._seen.popleft()
        hp, ho = self._seen[0]
        wp, wo = self.phone_m - hp, self.odom_m - ho
        big = max(wp, wo)
        if big >= r.window_m and min(wp, wo) < r.ratio * big:
            return f"over the last {big:.1f} m the phone says the robot walked {wp:.2f} m and the odometry {wo:.2f} m"
        return None

    def straight(self) -> tuple[float, float] | None:
        """(phone's, odometry's) metres from the start to now, when the walk was straight and long enough to measure a scale.

        Straight: the phone's walked distance is at most `straight` times its distance from the start (no turn, no
        detour, little sway). Long enough: the phone moved at least scale_after_m from the start. Else None.
        """
        if self._start is None or self._now is None:
            return None
        phone = math.dist(self._start[0], self._now[0])
        odom = math.dist(self._start[1], self._now[1])
        if phone < self.rules.scale_after_m or self.phone_m > self.rules.straight * phone:
            return None
        return phone, odom

    def report(self) -> dict:
        """The check block for the page and the walk's result: what each source walked, the gap and its limit."""
        s = self.straight()
        return {
            "phone_m": round(self.phone_m, 2), "odom_m": round(self.odom_m, 2), "gap_m": round(self.gap_m, 2), "limit_m": round(self.limit_m, 2),
            "start_gap_m": None if self.start_gap_m is None else round(self.start_gap_m, 2),
            "odom_of_phone": round(self.odom_m / self.phone_m, 3) if self.phone_m >= self.rules.window_m else None,
            "straight": None if s is None else {"phone_m": round(s[0], 2), "odom_m": round(s[1], 2)},
        }  # fmt: skip


def path_turn(yaw: float, path: list[tuple[float, float]], step_m: float = 0.3) -> float:
    """Radians the robot turns along a path: to its first heading, then at each bend. Points closer than step_m are
    taken together, so a grid path's small steps are not counted as turns."""
    turned, pts = 0.0, [path[0]]
    for q in path[1:]:
        if math.dist(pts[-1], q) >= step_m or q == path[-1]:
            pts.append(q)
    for a, b in pairwise(pts):
        if a == b:
            continue
        heading = math.atan2(b[1] - a[1], b[0] - a[0])
        turned += abs(wrap(heading - yaw))
        yaw = heading
    return turned


def tight_spot(floor: FloorMap, path: list[tuple[float, float]], base_m: float, per_m: float) -> tuple[float, float, float] | None:
    """The first point of the path with less room than base_m + per_m x the distance walked to it.

    Every point counts, the first one too: the robot stands there when the follower starts (Aikido 1241658537).
    Room: the distance from the point to the nearest cell that is not seen floor (in the way, not
    seen, or off the map). Returns (distance along the path, room there, room needed), or None.
    Both positions read short on the robot (docs/autonomy.md): the robot can end up to about a
    quarter of the walk past where the map says, so the room grows with the distance walked.
    """
    if not path:
        return 0.0, 0.0, base_m  # no path: nothing to check is no pass
    along, prev = 0.0, path[0]
    for x, y in path:
        along += math.dist(prev, (x, y))
        prev = (x, y)
        need = base_m + per_m * along
        room = floor.room(x, y, need + floor.resolution)  # to cell centres, as the planner measures
        if room < need:
            return along, max(room, 0.0), need
    return None


def _straight(start: tuple[float, float], goal: tuple[float, float], spacing_m: float = 0.10) -> Plan:
    """One straight line from start to goal, a point each spacing_m: --walk-free's plan when the map gives none."""
    n = max(1, math.ceil(math.dist(start, goal) / max(spacing_m, 0.01)))
    return Plan(True, [(start[0] + (goal[0] - start[0]) * i / n, start[1] + (goal[1] - start[1]) * i / n) for i in range(n + 1)])


def _xy(body) -> tuple[float, float]:
    try:
        x, y = body["x"], body["y"]
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (x, y)):
            raise ValueError
        x, y = float(x), float(y)
        if not all(math.isfinite(v) and abs(v) < MAX_ABS for v in (x, y)):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise HTTPException(422, "give x and y as numbers") from None
    return x, y


def _pose(p: Pose2D | None) -> dict | None:
    return None if p is None else {"x": round(p.x, 3), "y": round(p.y, 3), "heading": round(p.yaw, 4)}


class RealWalk:
    """The one real walk medbot may have at a time: its plan, its follower, its checks."""

    def __init__(self, driver: Driver, floor: FloorMap | None, phone=None, odom=None, rules: WalkRules = WalkRules(), *,
                 emit=lambda kind, data: None, mount: PhoneMount = PhoneMount(), planner: GridPlanner | None = None,
                 floor_why: str | None = None, clock=time.monotonic, map_file: Path | None = None,
                 map_place: str | None = None, map_now: Callable[[], Path | None] | None = None, watch=None) -> None:  # fmt: skip
        self.driver, self.floor, self.odom, self.rules, self.emit, self.clock = driver, floor, odom, rules, emit, clock
        self.phone = phone
        # The map the floor was built from, its saved place's id (its medbot_place), and the map in
        # use now (phonescan's newest, or None while no scan came): see new_map() and other_place().
        self.map_file, self.map_place, self.map_now = map_file, map_place, map_now
        self.source = PlacedPhone(phone, mount) if phone is not None else None  # the phone: its view ahead, and its position
        # The walk's position (--walk-pose): the phone, or the odometry with the phone's view ahead.
        self._odom_view: OdomWithView | None = None  # see walker
        self.warning: str | None = None  # --walk-pose odom: the phone and the odometry disagree (said, never a stop)
        # The corridor check's inputs (nav.watch): the phone's sectors, the ultrasound, people on the camera.
        self.watch = watch if watch is not None else AheadWatch(self.source, odom, mount)
        if self.watch.source is None:
            self.watch.source = self.source  # the same placed phone for the walk and the pages
        self.planner = planner or GridPlanner()
        self.floor_why = floor_why
        self.state = "idle"  # idle | planned | walking | ended
        self.plan: dict | None = None
        self.result: dict | None = None
        self.follower: Follower | None = None
        self.task: asyncio.Task | None = None
        self.owner: object | None = None
        self.owner_heard = 0.0
        self.cross: CrossCheck | None = None
        self._cross_stopped = False  # the check against the odometry stopped the last walk: the odometry is not placed again by itself
        self._warned = False  # --walk-pose odom: this walk's warning is in the log
        self._ids = 0
        self._front: float | None = None  # the phone's last reading ahead (its sectors, or the old "front"), from pose_now()
        self._front_why: str | None = "no pose from the phone"
        self.front_m: float | None = None
        self._front_at = 0.0  # when the walk last had one
        self.search = None  # the real search (search/real.py) that walks through this, when medbot has one
        self.lead = None  # the real lead to safety (lead/real.py) that walks through this, when medbot has one

    # --- what may happen now ------------------------------------------------------

    @property
    def walker(self):
        """The walk's position source (--walk-pose): the placed phone, or the odometry with the phone's view ahead."""
        if self.rules.pose != "odom" or self.odom is None or self.source is None:
            return self.source
        v = self._odom_view
        if v is None or v.phone is not self.source or v.placed.odom is not self.odom:
            v = self._odom_view = OdomWithView(self.odom, self.source, self.rules.turn_slide_m)
        return v

    def why_off(self) -> str | None:
        if not self.rules.allowed:
            return "real walks are off: start medbot with --allow-walk"
        if self.floor is None:
            return self.floor_why or "no map: start medbot with --map"
        if self.source is None:
            return "no phone: start medbot with --phone-pose (a real walk follows the phone placed on the map)"
        if self.rules.pose == "odom" and self.odom is None:
            return "--walk-pose odom needs the odometry: start medbot with --robot-odom"
        return self.new_map()

    def new_map(self) -> str | None:
        """Why not, when the map in use now is not the one the floor was built from: after a phone scan
        the phone is placed on the new map, and the floor (and the panel) are still the old one's."""
        now = self.map_now() if self.map_now is not None else None
        if now is None or (self.map_file is not None and Path(now).resolve() == Path(self.map_file).resolve()):
            return None
        return f"a new map came from the phone: restart medbot with --map {now}"

    def other_place(self) -> str | None:
        """Why not, when the phone's newest pose names another saved place than the map's."""
        pose = getattr(getattr(self.phone, "tracker", None), "pose", None)
        place = getattr(pose, "place", None)
        if not self.map_place or not place or place == self.map_place:
            return None
        return (f"the phone is in another saved place ({place[:8]}) than the map the walk plans on ({self.map_place[:8]}): "
                "load this map's place in the app, or restart medbot with the map of the place the phone is in")  # fmt: skip

    def pose_now(self) -> Pose2D:
        """The robot's place on the map from the walk's position source (--walk-pose), or Refused with why not."""
        if self.walker is not self.source:
            return self._odom_pose_now()
        sample = self.source.latest()
        if sample is None:
            raise Refused(self.source.why_not or "no pose from the phone")
        place = self.other_place()
        if place:
            raise Refused(place)
        age = self.clock() - sample.at
        if age > self.source.max_age_s:
            raise Refused(f"the phone's pose is {age:.1f} s old")
        if not sample.ok:
            raise Refused(f"the phone's tracking is {sample.quality}: wait until it is normal")
        self._front, self._front_why = self.watch.guard()._fresh(sample, self.clock())
        self.front_m = sample.front_m  # the old single number straight ahead, for whom wants metres (lead/real.py)
        return sample.pose

    def _odom_pose_now(self) -> Pose2D:
        """--walk-pose odom: the odometry's place, fresh, placed and standing; the phone's report for the view ahead."""
        sample = self.walker.latest()
        if sample is None:
            raise Refused(f"the odometry: {self.walker.why_not or 'not placed'} (--walk-pose odom walks on it)")
        age = self.clock() - sample.at
        if age > self.walker.max_age_s:
            raise Refused(f"the odometry is {age:.1f} s old (--walk-pose odom walks on it)")
        place = self.other_place()
        if place:
            raise Refused(place)
        phone = self.source.latest()
        self._front, self._front_why = self.watch.guard()._fresh(phone, self.clock())
        self.front_m = None if phone is None else phone.front_m
        return sample.pose

    def _turned_too_much(self) -> None:
        """--walk-pose odom: no plan, start or turn when the odometry's position may be more than gap_m off from its turns."""
        if self.rules.free or self.walker is self.source:
            return
        off = self.walker.uncertainty_m()
        if off > self.rules.gap_m:
            raise Refused(f"the odometry turned {math.degrees(self.walker.turned_rad):.0f} deg since it was placed: its position may be {off:.2f} m off "
                          f"(ASSUMED {self.rules.turn_slide_m:.2f} m per 90 deg; limit {self.rules.gap_m:.2f} m): place the robot again")  # fmt: skip

    def _turn_margin(self, pose: Pose2D, path) -> float:
        """--walk-pose odom: the room the plan adds for the odometry's turns, those since its placement and those the
        path will make (to its first heading, then at each bend). 0 with the phone."""
        if self.rules.free or self.walker is self.source:
            return 0.0
        return self.walker.uncertainty_m() + self.rules.turn_slide_m * path_turn(pose.yaw, path) / (math.pi / 2)

    def _depth(self) -> None:
        if self.rules.need_front and self._front is None:
            raise Refused(f"{self._front_why}: without a depth reading nothing ahead of the robot is seen")

    def odom_now(self) -> tuple[float, float] | None:
        """The odometry's place on the map when it is placed and fresh, else None."""
        o = self.odom
        if o is None or o.state(o.clock()) != "fresh":
            return None
        pose = o.map_pose()
        return None if pose is None else (pose[0], pose[1])

    def _gap(self, pose: Pose2D) -> None:
        if self.walker is not self.source:  # --walk-pose odom: the phone against the odometry is only said
            phone = self.source.latest()
            gap = None if phone is None else math.dist((phone.pose.x, phone.pose.y), (pose.x, pose.y))
            self.warning = None
            if gap is not None and gap > self.rules.gap_m:
                self.warning = f"the phone and the odometry disagree by {gap:.2f} m (limit {self.rules.gap_m:.2f} m); the walk uses the odometry"
            return
        odom = self.odom_now()
        if odom is not None and not self.rules.free:
            gap = math.dist((pose.x, pose.y), odom)
            if gap > self.rules.gap_m:
                raise Refused(f"the phone and the odometry disagree by {gap:.2f} m (limit {self.rules.gap_m:.2f} m): place the odometry again, or check the phone")

    def link_now(self) -> dict:
        """The delay to the robot and the stop distance the walk needs with it, at the walk's speed (docs/autonomy.md).

        Measured: the round trip to the watchdog on the robot (nav: lite3.Lite3Link.round_trip), from pings sent while
        nothing else was in flight: no synced clock is needed. ASSUMED: half of it each way, and the phone's poses
        come the same way (through the same relay), so the same one-way delay holds for them; without a measurement
        the guard's own link_s (0.05 s) stands for the phone and no delay for the commands.
        """
        r, g = self.rules, self.watch.rules
        rtt = None
        link = getattr(self.driver, "link", None)
        measure = getattr(link, "round_trip", None)
        if callable(measure):
            rtt = measure()
        one_way = None if rtt is None else rtt / 2
        phone_s = g.link_s if one_way is None else max(g.link_s, one_way)
        command_s = 0.0 if one_way is None else one_way
        reaction = g.robot_stop_s + g.report_s + g.max_age_s + phone_s + command_s + g.tick_s
        speed = r.limits.vx
        need = speed * reaction + g.noise_m
        return {"round_trip_s": None if rtt is None else round(rtt, 3), "measured": rtt is not None, "phone_s": round(phone_s, 3), "command_s": round(command_s, 3),
                "reaction_s": round(reaction, 3), "speed": speed, "stop_needed_m": round(need, 3), "stop_m": g.stop_m}  # fmt: skip

    def _stop_distance(self, speed: float) -> None:
        """No start when the robot could not stand within the guard's stop distance at this speed with the measured delay."""
        link = self.link_now()
        g = self.watch.rules
        need = speed * link["reaction_s"] + g.noise_m
        if need > g.stop_m and not self.rules.free:
            fits = max(0.0, (g.stop_m - g.noise_m) / link["reaction_s"])
            raise Refused(f"the link to the robot is slow (round trip {link['round_trip_s']:.2f} s): at {speed:.2f} m/s the robot needs {need:.2f} m to stand, "
                          f"more than the {g.stop_m:.2f} m it keeps from things; start medbot with --walk-speed {math.floor(fits * 100) / 100:.2f} or less")  # fmt: skip

    def ultrasound_fresh(self) -> float | None:
        """The robot's front ultrasound in metres when its reading is fresh, else None (no --robot-odom: never)."""
        us = self.watch.ultrasound()
        if us is None:
            return None
        metres, at = us
        return metres if self.clock() - at <= self.watch.rules.us_max_age_s else None

    def _ultrasound_needed(self) -> None:
        if self.rules.need_ultrasound and self.ultrasound_fresh() is None:
            raise Refused("no fresh reading from the robot's ultrasound (--walk-need-ultrasound): without it the robot does not see glass")

    def _log(self, kind: str, data: dict) -> None:
        try:
            self.emit(kind, {**data, "source": "real"})
        except Exception:  # a log that cannot be written must not stop a stop
            pass

    # --- plan, start, stop --------------------------------------------------------

    async def make_plan(self, x: float, y: float, *, verify: Callable[[], None] | None = None) -> dict:
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.state == "walking":
                raise Refused("a walk is under way: stop it first")
            # A new click replaces the old plan, also when the new one is refused:
            # "Walk here" must never walk to a goal the operator clicked before.
            self.forget_plan()
            pose = self.pose_now()
            self._depth()
            self._gap(pose)
            self._turned_too_much()
            plan = await asyncio.to_thread(self.planner.plan, self.floor, (pose.x, pose.y), (x, y))
            if verify:
                verify()  # the robot grant can change during the threaded planner
            direct = None
            if not plan.ok and self.rules.free:
                # --walk-free: the operator sees the floor, the map may not. No path on the map is not a refusal:
                # the walk goes straight to the click, and the plan says so.
                direct = plan.reason + (f": {plan.detail}" if plan.detail else "")
                plan = _straight((pose.x, pose.y), (x, y), getattr(self.planner, "spacing_m", 0.10))
            if not plan.ok:
                raise Refused(plan.reason + (f": {plan.detail}" if plan.detail else ""))
            if plan.length_m > self.rules.max_plan_m:
                raise Refused(f"the path is {plan.length_m:.1f} m, longer than the {self.rules.max_plan_m:.1f} m a walk may be (--walk-max-m)")
            turns = self._turn_margin(pose, plan.path)
            tight = None if self.rules.free else tight_spot(self.floor, plan.path, self.planner.inflate_m + turns, self.rules.margin_per_m)
            if tight:
                at, room, need = tight
                extra = f", {turns:.2f} m for the odometry's turns" if turns else ""
                raise Refused(f"the path passes {room:.2f} m from what is not floor, {at:.1f} m into the walk; it needs {need:.2f} m there "
                              f"({self.planner.inflate_m:.2f} m and {self.rules.margin_per_m:.0%} of the distance walked, as the positions read short{extra}): "
                              "choose a goal nearer, or farther from the walls")  # fmt: skip
        except Refused as e:
            self._log("walk.refused", {"x": round(x, 3), "y": round(y, 3), "reason": str(e)})
            raise
        self._ids += 1
        self.plan = {"id": self._ids, "goal": {"x": round(x, 3), "y": round(y, 3)}, "start": _pose(pose), "length_m": round(plan.length_m, 2),
                     "path": [[round(px, 3), round(py, 3)] for px, py in plan.path], "at": self.clock()}  # fmt: skip
        if direct:
            self.plan["direct"] = direct  # a straight line: why the map gave no path
        self.state, self.result = "planned", None
        self._log("walk.planned", {"id": self._ids, "x": round(x, 3), "y": round(y, 3), "length_m": round(plan.length_m, 2)})
        return self.plan

    def forget_plan(self) -> None:
        if self.state == "planned":
            self.plan, self.state = None, "idle"

    def _limits(self, slower: Limits | None) -> Limits:
        """The walk's own limits, or slower ones when asked (a lead: lead/real.py). Never faster."""
        r = self.rules.limits
        if slower is None:
            return r
        return Limits(vx=min(r.vx, slower.vx), vy=min(r.vy, slower.vy), yaw=min(r.yaw, slower.yaw))

    def start(self, plan_id, owner: object, limits: Limits | None = None, *, verified: Callable[[], bool] | None = None) -> None:
        """Walk the plan. `limits`: slower than the walk's own, when asked; never faster."""
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.state == "walking":
                raise Refused("a walk is under way")
            p = self.plan
            if p is None or p["id"] != plan_id or self.state != "planned":
                raise Refused("that plan is gone: click the goal again")
            age = self.clock() - p["at"]
            if age > self.rules.plan_age_s:
                raise Refused(f"the plan is {age:.0f} s old: click the goal again")
            if self.driver.moving:
                raise Refused("the robot is moving under the Drive page: let go of the keys first")
            if self.driver.auto:
                raise Refused("another walk drives the robot")
            pose = self.pose_now()
            moved = math.dist((pose.x, pose.y), (p["start"]["x"], p["start"]["y"]))
            if moved > self.rules.plan_moved_m:
                raise Refused(f"the robot is {moved:.2f} m from where the plan starts: click the goal again")
            self._depth()
            self._gap(pose)
            self._stop_distance(self._limits(limits).vx)
            self._ultrasound_needed()
            self._turned_too_much()
            anchor = self.walker.anchor()
            if anchor is None:
                raise Refused(self.walker.why_not or "the phone is not placed on the map")
            path = [tuple(q) for q in p["path"]]
            # The follower sends commands only along a path checked here, on the map the walk uses now, from its
            # first point on (Aikido 1241658537). --walk-free: the operator took the map's checks on themselves.
            if not self.rules.free:
                tight = tight_spot(self.floor, path, self.planner.inflate_m, self.rules.margin_per_m)
                if tight:
                    at, room, need = tight
                    raise Refused(f"the plan's path passes {room:.2f} m from what is not floor, {at:.1f} m into the walk; it needs {need:.2f} m there: click the goal again")
        except Refused as e:
            self._log("walk.refused", {"id": plan_id, "reason": str(e)})
            raise
        self.cross = CrossCheck(self.rules) if self.odom_now() is not None else None
        self._cross_stopped = self._warned = False
        self.follower = Follower(self.driver, self.walker, anchor, path, limits=self._limits(limits), max_age_s=self.walker.max_age_s,
                                 guard=self.watch.guard(require=self.rules.need_front), ultrasound=self.watch.ultrasound, people=self.watch.people,
                                 hold_s=self.rules.hold_s, hold_move_m=self.rules.hold_move_m)  # fmt: skip
        if self.watch.people_watch is not None:
            self.watch.people_watch.start()  # the person detector on the camera, while the walk runs
        self.owner, self.owner_heard = owner, self.clock()
        self._front_at = self.clock()
        self.state, self.result = "walking", None
        self._log("walk.started", {"id": p["id"], "length_m": p["length_m"], "checked_by_odometry": self.cross is not None})
        self.task = asyncio.create_task(self._run(p, verified))

    def turn(self, heading: float, owner: object, limits: Limits | None = None, *, verified: Callable[[], bool] | None = None) -> None:
        """Turn on the spot to a heading (Lead to safety looks back along its path: lead/real.py). No plan: nothing
        moves the body. Every check of a start holds, as does every check while it turns (check(): the page that
        started it, the map, the depth reading, the odometry), and the follower's own (nav/follower.py Turner)."""
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.state == "walking":
                raise Refused("a walk is under way")
            if self.driver.moving:
                raise Refused("the robot is moving under the Drive page: let go of the keys first")
            if self.driver.auto:
                raise Refused("another walk drives the robot")
            if not (isinstance(heading, (int, float)) and math.isfinite(heading)):
                raise Refused("the heading must be a number")
            pose = self.pose_now()
            self._depth()
            self._gap(pose)
            self._ultrasound_needed()
            self._turned_too_much()
            anchor = self.walker.anchor()
            if anchor is None:
                raise Refused(self.walker.why_not or "the phone is not placed on the map")
        except Refused as e:
            self._log("walk.refused", {"turn": True, "reason": str(e)})
            raise
        self.forget_plan()
        self._ids += 1
        plan = {"id": self._ids, "goal": {"x": round(pose.x, 3), "y": round(pose.y, 3)}, "start": _pose(pose), "length_m": 0.0,
                "path": [[round(pose.x, 3), round(pose.y, 3)]], "turn": round(heading, 4), "at": self.clock()}  # fmt: skip
        lim = self._limits(limits)
        self.cross = CrossCheck(self.rules) if self.odom_now() is not None else None
        self._cross_stopped = self._warned = False
        self.follower = Turner(self.driver, self.walker, anchor, heading, limits=Limits(vx=0.0, vy=0.0, yaw=lim.yaw), max_age_s=self.walker.max_age_s,
                               guard=self.watch.guard(require=self.rules.need_front), ultrasound=self.watch.ultrasound, people=self.watch.people,
                               hold_s=self.rules.hold_s, hold_move_m=self.rules.hold_move_m)  # fmt: skip
        if self.watch.people_watch is not None:
            self.watch.people_watch.start()
        self.owner, self.owner_heard = owner, self.clock()
        self._front_at = self.clock()
        self.plan, self.state, self.result = plan, "walking", None
        self._log("walk.turn", {"id": plan["id"], "heading": round(heading, 3), "from": round(pose.yaw, 3)})
        self.task = asyncio.create_task(self._run(plan, verified))

    def stop(self, why: str, outcome: Outcome = Outcome.CANCELLED) -> bool:
        """End the walk now: the stop goes out at once, the follower ends with this reason. False when none runs."""
        if self.state != "walking" or self.follower is None:
            self.forget_plan()
            return False
        self.follower.halt(why, outcome)
        self.driver.stop()  # at once, not at the follower's next tick
        return True

    def heard(self, who: object) -> None:
        if who is self.owner:
            self.owner_heard = self.clock()

    def left(self, who: object) -> None:
        if who is self.owner and self.state == "walking":
            self.stop("the page that started the walk closed")

    async def close(self) -> None:
        self.stop("medbot shuts down")
        if self.task is not None:
            try:
                await asyncio.wait_for(self.task, 2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass

    # --- while it walks -----------------------------------------------------------

    def check(self) -> tuple[str, Outcome] | None:
        """The checks the follower cannot make. A reason to stop, or None."""
        now = self.clock()
        moved = self.new_map() or self.other_place()
        if moved:
            return moved, Outcome.LOST_POSE
        if now - self.owner_heard > self.rules.owner_quiet_s:
            return f"the page that started the walk said nothing for {self.rules.owner_quiet_s:.0f} s", Outcome.CANCELLED
        sample = self.source.latest()
        reading, why = self.watch.guard()._fresh(sample, now)
        if reading is not None:
            self._front_at = now
        elif self.rules.need_front and now - self._front_at > (self.rules.hold_s or self.rules.front_missing_s):  # the follower holds meanwhile
            limit = self.rules.hold_s or self.rules.front_missing_s
            return f"{why}, for {limit:.1f} s: nothing ahead of the robot is seen", Outcome.BLOCKED
        if self.cross is not None:
            odom = self.odom_now()
            if odom is None:
                o = self.odom
                why = o.why_not(o.clock()) if o is not None else None
                return f"the odometry stopped ({why or 'not placed'}): the check against the phone cannot run", Outcome.LOST_POSE
            # A stale phone sample is left out: its catch-up after a gap is then measured over the whole gap.
            if sample is not None and sample.ok and now - sample.at <= self.source.max_age_s:
                why = self.cross.add((sample.pose.x, sample.pose.y), odom, now, getattr(self.odom, "at", None))
                if why and self.walker is not self.source:  # --walk-pose odom: said on the page, never a stop
                    if not self._warned:  # the log says it once a walk; the page keeps the newest words
                        self._warned = True
                        self._log("walk.warning", {"reason": why})
                    self.warning = why
                elif why:
                    self._cross_stopped = True
                    return why, Outcome.LOST_POSE
        return None

    async def _run(self, plan: dict, verified: Callable[[], bool] | None = None) -> None:
        follower = self.follower
        walk = asyncio.create_task(follower.run())
        try:
            held = None
            while not walk.done():
                if verified is not None and not verified():
                    self.stop("Robot verification expired")
                elif why := self.check():
                    self.stop(*why)
                if follower.holding != held:
                    if held is not None and follower.holds and follower.holds[-1]["resumed"]:
                        self._log("walk.resumed", {"id": plan["id"], "after": follower.holds[-1]["why"], "seconds": follower.holds[-1]["seconds"]})
                    held = follower.holding
                    if held is not None:
                        self._log("walk.holding", {"id": plan["id"], "why": held, "limit_s": self.rules.hold_s})
                await asyncio.wait({walk}, timeout=0.1)
            result = walk.result()
        except asyncio.CancelledError:
            walk.cancel()
            raise
        except Exception as e:  # the follower's own failure: the stop goes out
            self.driver.stop()
            result = None
            reason = f"the walk failed: {type(e).__name__}: {e}"
        finally:
            if self.watch.people_watch is not None:
                self.watch.people_watch.stop()
        if result is not None:
            outcome, reason = result.outcome.value, result.reason
            seconds, walked = round(result.seconds, 1), round(result.believed_m, 2)
        else:
            outcome, seconds, walked = Outcome.CANCELLED.value, None, None
        self.result = {"id": plan["id"], "outcome": outcome, "reason": reason, "seconds": seconds, "walked_m": walked, **({"turn": True} if "turn" in plan else {}),
                       "to_goal_m": None if follower.pose is None else round(math.hypot(follower.pose.x - plan["goal"]["x"], follower.pose.y - plan["goal"]["y"]), 2),
                       "check": None if self.cross is None else self.cross.report()}  # fmt: skip
        self.state, self.owner = "ended", None
        self._log("walk.ended", {k: v for k, v in self.result.items()})
        if self.cross is not None:
            self._offer_scale(plan)
            self._place_again(plan)

    def _offer_scale(self, plan: dict) -> None:
        """After a straight walk long enough: how the odometry's scale compares to the phone's. Only said, never applied."""
        s = self.cross.straight() if "turn" not in plan else None
        if s is None or s[0] <= 0:
            return
        phone, odom = s
        percent = 100.0 * odom / phone
        scale = getattr(self.odom, "scale", 1.0)
        self._log("walk.odom_scale", {"id": plan["id"], "percent": round(percent), "phone_m": round(phone, 2), "odom_m": round(odom, 2),
                                      "scale": scale, "suggest": round(scale * phone / odom, 2) if odom > 0 else None})  # fmt: skip

    def _place_again(self, plan: dict) -> None:
        """Place the odometry from the phone again, where the walk ended: the next plan starts from no gap.

        Not after a walk the check against the odometry stopped (a drift, a jump, the ratio): then the operator
        decides which one to believe. A jump while the robot stands is still seen at the next plan or start,
        against this new placement (_gap, at gap_m).
        """
        if self._cross_stopped:
            self._log("walk.odom_kept", {"id": plan["id"], "reason": "the check against the odometry stopped the walk: place the robot again"})
            return
        if self.walker is not self.source:  # the walk's own position: the phone's is not better (it is worse in turns)
            return
        o, tracker = self.odom, getattr(self.phone, "tracker", None)
        if o is None or getattr(o, "alignment", None) is None or tracker is None:
            return
        before = self.odom_now()
        pose = self.source.latest() if self.source is not None else None
        try:
            o.place_from_phone(tracker, o.clock())
        except Exception as e:  # NotNow: lying, stale, tracking not normal; the next plan says why it refuses
            self._log("walk.odom_kept", {"id": plan["id"], "reason": str(e)})
            return
        gap = None if before is None or pose is None else round(math.dist(before, (pose.pose.x, pose.pose.y)), 2)
        self._log("walk.odom_placed", {"id": plan["id"], "by": "phone", "gap_m": gap})

    # --- for the page -----------------------------------------------------------

    def snapshot(self) -> dict:
        off = self.why_off()
        pose, why = None, None
        if self.source is not None:
            try:
                pose = self.pose_now()
            except Refused as e:
                why = str(e)
        plan = None
        if self.plan is not None:
            plan = {k: v for k, v in self.plan.items() if k != "at"} | {"age_s": round(self.clock() - self.plan["at"], 1)}
        progress = None
        f = self.follower
        if self.state == "walking" and f is not None:
            total = f._s[-1]
            v = f.verdict
            progress = {"along_m": round(min(f._progress, total), 2), "length_m": round(total, 2), "pose": _pose(f.pose),
                        "holding": None if f.holding is None else {"why": f.holding, "seconds": round(self.clock() - f.hold_since, 1), "limit_s": self.rules.hold_s},
                        "speed": [round(v, 2) for v in f.sent], "seconds": round(self.clock() - f._t0, 1),
                        "guard": None if v is None else {"scale": round(v.scale, 2), "why": v.why, "person": v.person,
                                                         "clear_m": None if v.clear_m is None else round(v.clear_m, 2)}}  # fmt: skip
        cross = None
        if self.cross is not None and self.state == "walking":
            cross = self.cross.report()
        us = self.ultrasound_fresh()
        r = self.rules
        return {
            "allowed": off is None,
            "why_off": off,
            "phone": self.source is not None,  # a phone to walk on (--phone-pose)
            "rules": {"max_plan_m": r.max_plan_m, "gap_m": r.gap_m, "gap_per_m": r.gap_per_m, "vx": r.limits.vx, "yaw": r.limits.yaw, "hold_s": r.hold_s,
                      "need_ultrasound": r.need_ultrasound, "need_front": r.need_front, "free": r.free, "us_stop_m": self.watch.rules.us_stop_m},
            "link": self.link_now(),
            # --walk-pose: where the walk's position comes from; with "odom" the phone's disagreement is a warning only.
            "pose_source": "odom" if self.walker is not self.source else "phone",
            "warning": self.warning if self.walker is not self.source else None,
            "odom_turned_deg": round(math.degrees(self.walker.turned_rad)) if self.walker is not self.source else None,
            "odom_uncertainty_m": round(self.walker.uncertainty_m(), 2) if self.walker is not self.source else None,
            "ultrasound_m": None if us is None else round(us, 2),
            # No --robot-odom (or no fresh reading): nothing sees glass; the phone's depth sees through it.
            "glass": None if us is not None else "No ultrasound: the robot does not see glass.",
            "state": self.state,
            "plan": plan,
            "progress": progress,
            "check": cross,
            "result": self.result,
            "pose": _pose(pose),
            "pose_why": why,
            "lead": None if self.lead is None else self.lead.snapshot(),
        }


def add_routes(app: FastAPI, guard, trusted, walk: RealWalk, grant=None) -> None:
    """GET /api/walk, POST /api/walk/plan, DELETE /api/walk/plan, POST /api/walk/stop, WS /ws/walk.

    `grant` (the medic fleet, --fleet): the robot verification of a connection, or HTTPException. A walk ends
    with its stop when the verification changes or ends. Without it: Host and Origin only, as before. The stop
    route and a "stop" on the socket never ask for it: a stop never waits for a sign-in. GET /api/walk reads only:
    with --fleet it needs the sign-in (the guard), not the verification, so the panel always knows a real walk.
    """
    app.state.walk = walk

    def granted(connection) -> str | None:
        return grant(connection) if grant is not None else None

    @app.get("/api/walk")
    async def walk_state(request: Request) -> dict:
        guard(request)  # read only: no verification, or the panel could not tell a real walk from the twin's
        return {"walk": walk.snapshot()}

    @app.post("/api/walk/plan")
    async def walk_plan(request: Request) -> dict:
        """Where the robot would walk, and how far. Nothing moves."""
        guard(request)
        mine = granted(request)

        def verify() -> None:
            if grant is not None and grant(request) != mine:
                raise HTTPException(403, "Robot verification expired")

        try:
            body = await request.json()
        except ValueError:
            body = None
        verify()
        x, y = _xy(body if isinstance(body, dict) else {})
        try:
            await walk.make_plan(x, y, verify=verify if grant is not None else None)
        except Refused as e:
            raise HTTPException(409, str(e)) from None
        return {"walk": walk.snapshot()}

    @app.delete("/api/walk/plan")
    async def walk_forget(request: Request) -> dict:
        guard(request)
        granted(request)
        walk.forget_plan()
        return {"walk": walk.snapshot()}

    @app.post("/api/walk/stop")
    async def walk_stop(request: Request) -> dict:
        guard(request)  # Host and Origin; with --fleet no sign-in either (app.STOPS)
        if walk.search is not None:
            walk.search.stop("the stop route")  # also between two legs, when no walk runs
        if walk.lead is not None:
            walk.lead.stop("the stop route")  # also during a wait, when no walk runs
        stopped = walk.stop("the stop route")
        if not stopped:
            walk.driver.stop()  # a stop is always sent, as /api/stop does
        return {"stopped": stopped, "walk": walk.snapshot()}

    @app.websocket("/ws/walk")
    async def walk_socket(ws: WebSocket) -> None:
        await ws.accept()
        if not trusted(ws.headers):
            await ws.close(code=4403)
            return
        try:
            mine = granted(ws)
        except HTTPException:
            await ws.close(code=4403)  # --fleet: no verification of the robot
            return

        def verified() -> bool:
            if grant is None:
                return True
            try:
                return grant(ws) == mine
            except HTTPException:
                return False

        async def tell() -> None:
            while True:
                if not verified():  # the verification ended: the socket closes, and the walk of this page with it
                    await ws.close(code=4403)
                    return
                await ws.send_json({"t": "walk", **walk.snapshot()})
                await asyncio.sleep(0.2)

        teller = asyncio.create_task(tell())
        try:
            while True:
                raw = await ws.receive_json()
                kind = raw.get("t") if isinstance(raw, dict) else None
                if kind == "stop":  # first: a stop needs no verification and need not own the walk
                    if walk.search is not None:
                        walk.search.stop("Stop in the panel")
                    if walk.lead is not None:
                        walk.lead.stop("Stop in the panel")
                    if not walk.stop("Stop in the panel"):
                        walk.driver.stop()
                if not verified():
                    break
                walk.heard(ws)
                if walk.lead is not None:
                    walk.lead.heard(ws)
                if kind == "stop":
                    continue
                if kind == "go":
                    try:
                        walk.start(raw.get("id"), ws, verified=verified if grant is not None else None)
                    except Refused as e:
                        await ws.send_json({"t": "refused", "reason": str(e)})
                elif kind == "search" and walk.search is not None:  # the confirm of a real search's plan (search/real.py)
                    try:
                        walk.search.start(raw.get("id"), ws, verified=verified if grant is not None else None)
                    except Refused as e:
                        await ws.send_json({"t": "refused", "reason": str(e)})
                elif kind == "lead" and walk.lead is not None:  # the confirm of a real lead's plan (lead/real.py)
                    try:
                        walk.lead.start(raw.get("id"), ws, verified=verified if grant is not None else None)
                    except Refused as e:
                        await ws.send_json({"t": "refused", "reason": str(e)})
                elif kind != "ping":
                    await ws.send_json({"t": "refused", "reason": "invalid"})
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            teller.cancel()
            if walk.search is not None and walk.search.owner is ws:
                walk.search.stop("the page that started the search closed")
            if walk.lead is not None and walk.lead.owner is ws:
                walk.lead.stop("the page that started the lead closed")
            walk.left(ws)
        if not verified():
            try:
                await ws.close(code=4403)
            except RuntimeError:
                pass  # already closed
