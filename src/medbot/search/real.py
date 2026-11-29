"""A search with the REAL robot, behind --allow-search (it needs --allow-walk). Wired, off by default, never run on the robot.

How it runs (docs/search.md):

  plan     POST /api/search/plan: the viewpoints from where the robot stands now (search/sweep.py on --map).
           Nothing moves. The operator reads the plan: this is the confirm.
  start    {"t": "search", "id": the plan's id} on /ws/walk, from the page that confirms. That page owns
           every leg, as it owns a walk: it must stay connected and keep pinging (nav/walk.py).
  legs     the way to each viewpoint is cut into legs of at most --search-leg-m (2 m). Each leg is a
           RealWalk plan and walk (make_plan, then start): every rule of nav/walk.py holds for each leg,
           with nothing taken away. A leg the walk's margin refuses is tried at half and a quarter of the
           length; a viewpoint none of them reaches is left out, and the log says so.
  look     while a leg walks, the camera's newest picture goes through the person detector
           (detect/person.py) four times a second, and each box is placed on the map (search/locate.py)
           from the phone's pose and, near the picture's middle, the phone's depth reading.
  found    three sightings of one person: the leg stops, the find is reported at once when the link is
           fresh, and the robot walks back in legs: to the last pose where the link was fresh when it is
           not fresh now, else to where the search started.
  approach with --search-approach-m M, after a find that is reported: no walk back. The robot walks toward
           the person until its front is M metres from the person, and stays there. The distance is the
           camera's own (the foot of the person's box), read again in every picture while it walks.
  stop     Stop in the panel, Space, the stop routes, the drive page, the dead-man: they end the leg under
           way, and a leg that ends for any reason but its arrival (or the search's own stop at a find)
           ends the search. Any stop but that one ends it too, also one between two legs (Driver.stops:
           a leg that arrives ends with Driver.release, which is not a stop).

"The link is fresh": the phone's pose is fresh (walk.pose_now()) and the camera's picture is less than
link_fresh_s old. Both come over the robot's wifi, as the commands do. On the laptop a link that is gone
also stops the commands: the dead-man stops the robot, and nothing here can walk it back. Walking back
where the link is gone needs the mission on the Jetson (docs/search.md): this module is written so that
it can move there, with the walk's rules.

Nothing here was run on the robot. The bench (python -m medbot.nav.bench_walk --case search) runs it on
the stand-in robot with a recorded camera picture.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from fastapi import HTTPException, Request

from . import locate, sweep
from ..nav.walk import Refused

LOOK_FROM_FLOOR_M = 1.0  # the floor to look at: seen floor within this of where the robot may stand (as twin/search.py)
FOUND = "the search found a person"  # the reason the search gives the walk it stops at a find
NEAR = "the search is near the person"  # and the one for the walk it stops in an approach
PICTURE_SUFFIXES = (".jpg", ".jpeg", ".png")


@dataclass(frozen=True)
class SearchRules:
    allowed: bool = False  # --allow-search; it needs --allow-walk as well
    leg_m: float = 2.0  # --search-leg-m: the longest leg
    look_every_s: float = 0.25  # pictures through the detector: 4 a second (it does 13 on the laptop)
    link_fresh_s: float = 1.0  # the phone's pose and the camera's picture this fresh: the link is there
    plan_age_s: float = 60.0  # a plan older than this must be made again before the start
    plan_moved_m: float = 0.3  # and so must one the robot has moved this far from
    arrive_m: float = 0.3  # a viewpoint this near is reached
    max_legs: int = 40  # to one place: more is a mistake
    approach_m: float | None = None  # --search-approach-m: after a reported find it walks until its front is this far from the person, and stays


class Frames:
    """The newest picture of the camera: an RTSP stream read by OpenCV in a thread, or a picture file (the bench).

    A picture file stands for a camera that always shows that picture: it is "new" at every read.
    """

    def __init__(self, source: str, clock: Callable[[], float] = time.monotonic):
        self.source, self.clock = source, clock
        self._latest: tuple[np.ndarray, float] | None = None
        self._still: np.ndarray | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.why_not: str | None = None

    def start(self) -> None:
        import cv2

        if Path(self.source).suffix.lower() in PICTURE_SUFFIXES:
            self._still = cv2.imread(self.source)
            self.why_not = None if self._still is not None else f"cannot read the picture {self.source}"
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._read, name="search-camera", daemon=True)
        self._thread.start()

    def _read(self) -> None:
        import cv2

        cap = cv2.VideoCapture(self.source)
        try:
            if not cap.isOpened():
                self.why_not = "the camera stream does not open"
                return
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    self.why_not = "the camera stream gives no picture"
                    time.sleep(0.2)
                    continue
                self.why_not, self._latest = None, (frame, self.clock())
        finally:
            cap.release()

    def latest(self) -> tuple[np.ndarray, float] | None:
        if self._still is not None:
            return self._still, self.clock()
        return self._latest

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        self._latest = None


def grow(mask: np.ndarray, cells: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(cells):
        g = out.copy()
        g[1:, :] |= out[:-1, :]
        g[:-1, :] |= out[1:, :]
        g[:, 1:] |= out[:, :-1]
        g[:, :-1] |= out[:, 1:]
        out = g
    return out


def along(path: list[tuple[float, float]], metres: float) -> tuple[float, float]:
    """The point this far along a path; its end when the path is shorter."""
    left = metres
    for a, b in zip(path, path[1:]):
        d = math.dist(a, b)
        if d >= left and d > 0:
            t = left / d
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        left -= d
    return path[-1]


class RealSearch:
    """The one real search medbot may have at a time. It walks only through the RealWalk it is given."""

    def __init__(self, walk, frames: Callable[[], Frames], detector: Callable[[], object], rules: SearchRules = SearchRules(), *,
                 emit=lambda kind, data: None, report: Callable[[dict], dict | None] = lambda find: None,
                 clock: Callable[[], float] = time.monotonic, cam: locate.Camera = locate.Camera(),
                 link: Callable[[], bool] | None = None) -> None:  # fmt: skip
        """`link`: is the link to the operator there now? By default: the phone's pose and the camera's picture are
        fresh, as both come over the robot's wifi to this laptop. On the Jetson it would be the operator's own link."""
        self.walk, self.rules, self.emit, self.report_fn, self.clock, self.cam = walk, rules, emit, report, clock, cam
        self.link = link or self._laptop_link
        self._frames_of, self._detector_of = frames, detector
        self.frames: Frames | None = None
        self.detector = None
        self.detector_why: str | None = None
        self.state = "idle"  # idle | planned | searching | returning | approaching | done | stopped
        self.plan: dict | None = None
        self.task: asyncio.Task | None = None
        self.owner: object | None = None
        self.reason: str | None = None
        self.halted: str | None = None
        self.finds = locate.Finds()
        self.found: locate.Find | None = None
        self.reported: dict | None = None
        self.start_xy: tuple[float, float] | None = None
        self.last_link: tuple[float, float] | None = None
        self.link_at: float | None = None
        self.return_to: dict | None = None
        self.approach: dict | None = None
        self.i = 0
        self.legs = 0
        self.looks = 0
        self.skipped: list[int] = []
        self.t0 = self.t_end = None
        self._ids = 0
        self._stops = 0
        self._verified: Callable[[], bool] | None = None  # --fleet: the starting page's robot verification

    # --- what may happen now ------------------------------------------------------

    def why_off(self) -> str | None:
        if not self.rules.allowed:
            return "real searches are off: start medbot with --allow-search (and --allow-walk)"
        return self.walk.why_off() or self.detector_why

    @property
    def running(self) -> bool:
        return self.state in ("searching", "returning", "approaching")

    def _log(self, kind: str, data: dict) -> None:
        try:
            self.emit(kind, {**data, "source": "real"})
        except Exception:  # a log that cannot be written must not stop a stop
            pass

    # --- plan (the confirm), start, stop -----------------------------------------

    async def make_plan(self, *, verify=None) -> dict:
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.running:
                raise Refused("a search is under way: stop it first")
            if self.walk.state == "walking":
                raise Refused("a walk is under way: stop it first")
            if self.detector is None:
                try:
                    self.detector = await asyncio.to_thread(self._detector_of)
                except (FileNotFoundError, ValueError, OSError) as e:
                    self.detector_why = f"no person detector: {e}"
                    raise Refused(self.detector_why) from None
            pose = self.walk.pose_now()
            floor = self.walk.floor
            stand = (await asyncio.to_thread(self.walk.planner.allowed, floor))[0]
            look = floor.floor & grow(stand, round(LOOK_FROM_FLOOR_M / floor.resolution))
            plan = await asyncio.to_thread(sweep.plan, stand, look, floor.occupied, floor.resolution, floor.origin, (pose.x, pose.y))
            if not plan.points:
                raise Refused("no viewpoint to walk to from here: the robot stands on no floor the planner allows")
        except Refused as e:
            self._log("search.refused", {"reason": str(e)})
            raise
        if verify is not None:
            verify()
        self._ids += 1
        self.plan = {"id": self._ids, "points": [[round(x, 2), round(y, 2)] for x, y in plan.points], "covered": round(plan.covered, 3),
                     "start": {"x": round(pose.x, 3), "y": round(pose.y, 3)}, "at": self.clock(), "leg_m": self.rules.leg_m}  # fmt: skip
        self.state, self.reason = "planned", None
        self._log("search.planned", {"id": self._ids, "viewpoints": len(plan.points), "covered": round(plan.covered, 3)})
        return self.plan

    def start(self, plan_id, owner: object, *, verified: Callable[[], bool] | None = None) -> None:
        """`verified` (--fleet): the robot verification of the page that started it. Each leg checks it before it
        starts and the walk checks it while it walks (nav/walk.py); when it ends the search stops."""
        try:
            off = self.why_off()
            if off:
                raise Refused(off)
            if self.running:
                raise Refused("a search is under way")
            p = self.plan
            if p is None or p["id"] != plan_id or self.state != "planned":
                raise Refused("that search plan is gone: make it again")
            age = self.clock() - p["at"]
            if age > self.rules.plan_age_s:
                raise Refused(f"the search plan is {age:.0f} s old: make it again")
            if self.walk.state == "walking" or self.walk.driver.moving or self.walk.driver.auto:
                raise Refused("the robot is driven now: let it stand first")
            pose = self.walk.pose_now()
            moved = math.dist((pose.x, pose.y), (p["start"]["x"], p["start"]["y"]))
            if moved > self.rules.plan_moved_m:
                raise Refused(f"the robot is {moved:.2f} m from where the search plan starts: make it again")
        except Refused as e:
            self._log("search.refused", {"id": plan_id, "reason": str(e)})
            raise
        self.owner, self.state, self.halted, self.reason = owner, "searching", None, None
        self._verified = verified
        self.finds, self.found, self.reported, self.return_to, self.approach = locate.Finds(), None, None, None, None
        self.start_xy, self.last_link, self.link_at = (pose.x, pose.y), None, None
        self.i, self.legs, self.looks, self.skipped = 0, 0, 0, []
        self.t0, self.t_end = self.clock(), None
        self.frames = self._frames_of()
        self.frames.start()
        self._stops = getattr(self.walk.driver, "stops", 0)
        self._log("search.started", {"id": p["id"], "viewpoints": len(p["points"]), "covered": p["covered"], "x": round(pose.x, 3), "y": round(pose.y, 3)})
        self.task = asyncio.create_task(self._run([tuple(q) for q in p["points"]]))

    def stop(self, why: str) -> bool:
        """End the search: the leg under way stops at once. False when none runs."""
        if not self.running:
            if self.state == "planned":
                self.plan, self.state = None, "idle"
            return False
        self.halted = self.halted or why
        self.walk.stop(why)
        return True

    async def close(self) -> None:
        self.stop("medbot shuts down")
        if self.task is not None:
            try:
                await asyncio.wait_for(self.task, 2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass

    # --- the mission ----------------------------------------------------------------

    async def _run(self, points: list[tuple[float, float]]) -> None:
        try:
            for i, p in enumerate(points):
                self.i = i
                reached = await self._go(p, looking=True)
                if self.found is not None or self.halted:
                    break
                if not reached:
                    self.skipped.append(i)
                    self._log("search.skipped", {"viewpoint": i, "x": p[0], "y": p[1], "reason": self.reason})
            if not self.halted:
                fresh = self._link_fresh()
                if self.found is not None and fresh:
                    self._report("the link is fresh where it found the person")
            if not self.halted and self.reported is not None and self.rules.approach_m is not None:
                await self._approach()  # it stays with the person: no walk back
            elif not self.halted:
                to_link = self.found is not None and not fresh and self.last_link is not None
                back = self.last_link if to_link else self.start_xy
                why = "the last place with a fresh link" if to_link else "where the search started"
                self.state, self.return_to = "returning", {"x": round(back[0], 3), "y": round(back[1], 3), "why": why}
                self._log("search.returning", {"x": self.return_to["x"], "y": self.return_to["y"], "to": why, "found": self.found is not None})
                await self._go(back, looking=False)
                if self.found is not None and self.reported is None:
                    self._report("back at " + why)
        except Exception as e:  # the search's own failure: the leg stops
            self.halted = self.halted or f"the search failed: {type(e).__name__}: {e}"
            self.walk.stop(self.halted)
        finally:
            if self.frames is not None:
                self.frames.stop()
            self.t_end = self.clock()
            seconds = round(self.t_end - self.t0, 1)
            if self.halted:
                self.state, self.reason = "stopped", self.halted
                if self.found is not None and self.reported is None:
                    self._report("the search was stopped")
                self._log("search.stopped", {"reason": self.halted, "seconds": seconds, "found": self.found is not None})
            else:
                self.state = "done"
                self._log("search.returned", {"seconds": seconds, "found": self.found is not None, "legs": self.legs, "skipped": self.skipped,
                                              "at_person": self.approach is not None})  # fmt: skip
            self.owner = None
            self._verified = None

    async def _go(self, target: tuple[float, float], looking: bool, watch=None) -> bool:
        """Legs to the target. True when there; False when not (the reason is in self.reason, or the search halted)."""
        for _ in range(self.rules.max_legs):
            if self.halted:
                return False
            if getattr(self.walk.driver, "stops", 0) != self._stops:
                self.halted = "a stop came between two legs"
                return False
            if self._verified is not None and not self._verified():
                self.halted = "Robot verification expired"
                return False
            try:
                pose = self.walk.pose_now()
            except Refused as e:
                self.halted = str(e)
                return False
            self._seen_link(pose)
            if math.dist((pose.x, pose.y), target) <= self.rules.arrive_m:
                return True
            route = await asyncio.to_thread(self.walk.planner.plan, self.walk.floor, (pose.x, pose.y), target)
            if not route.ok:
                self.reason = f"no way there: {route.reason}"
                return False
            started = False
            for leg in (self.rules.leg_m, self.rules.leg_m / 2, self.rules.leg_m / 4):
                end = along(route.path, leg)
                try:
                    await self.walk.make_plan(*end)
                    if getattr(self.walk.driver, "stops", 0) != self._stops:  # a stop while the leg was planned
                        self.halted = "a stop came between two legs"
                        return False
                    if self.halted or (self._verified is not None and not self._verified()):
                        self.halted = self.halted or "Robot verification expired"
                        return False
                    if self._verified is None:
                        self.walk.start(self.walk.plan["id"], self.owner)
                    else:  # the walk checks it on each tick of the leg too (nav/walk.py RealWalk._run)
                        self.walk.start(self.walk.plan["id"], self.owner, verified=self._verified)
                    started = True
                    break
                except Refused as e:
                    self.reason = str(e)
                    if not str(e).startswith("the path passes"):  # only the margin is worth a shorter leg
                        self.halted = f"a leg was refused: {e}"
                        return False
            if not started:
                return False  # too near the walls for the walk's margin, even 0.5 m at a time
            self.legs += 1
            while self.walk.state == "walking":
                if looking and self.found is None:
                    await self._look()
                elif watch is not None:
                    await watch()
                else:
                    self._seen_link(None)
                await asyncio.sleep(self.rules.look_every_s)
            r = self.walk.result or {}
            if r.get("outcome") != "arrived":
                if self.found is not None and r.get("reason") in (FOUND, NEAR):
                    return True
                self.halted = self.halted or f"a leg ended: {r.get('reason') or r.get('outcome') or 'no result'}"
                return False
        self.reason = f"more than {self.rules.max_legs} legs"
        return False

    async def _sightings(self, pose) -> list:
        """The people in the newest fresh picture, each placed by the foot of its box alone.

        No depth reading: the phone's "front" is the nearest thing straight ahead at its own height, and it can
        pass over a person who lies on the floor. The foot row is the near edge of the body.
        """
        f = self.frames.latest() if self.frames is not None else None
        if f is None or self.clock() - f[1] > self.rules.link_fresh_s:
            return []
        frame = f[0]
        boxes = await asyncio.to_thread(self.detector.detect, frame)
        self.looks += 1
        h, w = frame.shape[:2]
        placed = [locate.place((pose.x, pose.y, pose.yaw), b, (w, h), self.cam, front_m=None, pose_err_m=0.3) for b in boxes]
        return [p for p in placed if p is not None]

    async def _approach(self) -> None:
        """Walk toward the person and stop with the robot's front approach_m from the person, then stay there.

        The distance is the camera's own: the foot of the person's box in the newest picture (_sightings), or
        the nearest of the find's sightings when the picture shows nobody. While the legs walk, each picture
        is read again, and a person seen within approach_m ends the walk: an error of the find's place or of
        the robot's pose cannot walk the robot onto the person. The legs are the walk's own, with its guard
        (a person in the way doubles the guard's stop distance, nav/guard.py). A leg the guard ends, or a place
        with no way to it, ends the approach where the robot stands; that is not a failure of the search.
        A stop from a person ends the search, as in any leg.
        """
        f, keep = self.found, float(self.rules.approach_m)
        try:
            pose = self.walk.pose_now()
        except Refused as e:
            self.halted = str(e)
            return
        self.state = "approaching"
        self.approach = {"keep_m": keep, "from_m": None, "x": None, "y": None, "by": None, "outcome": None, "reason": None}
        front = (pose.x + self.cam.forward_m * math.cos(pose.yaw), pose.y + self.cam.forward_m * math.sin(pose.yaw))
        now = await self._sightings(pose)
        if self.halted:
            return
        if now:  # the person nearest to the find's place, as this picture shows it
            near = min(now, key=lambda p: math.dist((p.x, p.y), (f.x, f.y)))
            d, to, by = (0.0 if near.how == "cut" else near.range_m), (near.x, near.y), "the picture now"
        else:  # nobody in the picture now: the nearest the find's own sightings allow
            spots = [(p.x, p.y) for p in f.sightings] + [(f.x, f.y)]
            to = min(spots, key=lambda q: math.dist(front, q))
            d, by = math.dist(front, to), "the find's nearest sighting"
        self.approach |= {"from_m": round(d, 2), "by": by}
        go = d - keep
        if go <= self.rules.arrive_m:
            self.approach |= {"outcome": "near", "reason": f"its front is {d:.1f} m from the person already"}
        else:
            way = math.atan2(to[1] - pose.y, to[0] - pose.x)
            target = (pose.x + go * math.cos(way), pose.y + go * math.sin(way))
            self.approach |= {"x": round(target[0], 3), "y": round(target[1], 3)}
            self._log("search.approaching", {"x": self.approach["x"], "y": self.approach["y"], "keep_m": keep, "from_m": round(d, 2), "by": by})
            if await self._go(target, looking=False, watch=self._near):
                if self.approach["outcome"] is None:
                    self.approach |= {"outcome": "arrived", "reason": f"{keep:.1f} m from where the person was seen"}
            else:
                r = self.walk.result or {}
                by_guard = r.get("outcome") == "blocked" and str(self.halted or "").startswith("a leg ended")
                if self.halted and not by_guard:
                    return  # a person's stop, a lost pose, a refused leg: the search ends as stopped
                self.approach |= {"outcome": "short", "reason": str(r.get("reason") if by_guard else self.reason or "no way there")}
                self.halted = None
        self._log("search.approached", dict(self.approach))

    async def _near(self) -> None:
        """One picture while an approach leg walks: a person within approach_m of the camera, or cut by the picture's bottom, ends the leg."""
        try:
            pose = self.walk.pose_now()
        except Refused:
            return
        self._seen_link(pose)
        keep = float(self.rules.approach_m)
        for p in await self._sightings(pose):
            if self.halted or self.walk.state != "walking":
                return
            if p.how == "cut" or p.range_m <= keep:
                seen = "nearer than the picture shows" if p.how == "cut" else f"{p.range_m:.1f} m ahead"
                self.approach |= {"outcome": "arrived", "reason": f"the camera sees the person {seen}"}
                if self.walk.stop(NEAR):
                    self._stops += 1  # the search's own stop
                return

    def _link_fresh(self) -> bool:
        return self.link()

    def _laptop_link(self) -> bool:
        f = self.frames.latest() if self.frames is not None else None
        if f is None or self.clock() - f[1] > self.rules.link_fresh_s:
            return False
        try:
            self.walk.pose_now()
        except Refused:
            return False
        return True

    def _seen_link(self, pose) -> None:
        """Remember where the link was last fresh."""
        if pose is None:
            try:
                pose = self.walk.pose_now()
            except Refused:
                return
        if self._link_fresh():
            self.last_link, self.link_at = (pose.x, pose.y), self.clock()

    async def _look(self) -> None:
        f = self.frames.latest() if self.frames is not None else None
        if f is None or self.clock() - f[1] > self.rules.link_fresh_s:
            return
        frame, _ = f
        try:
            pose = self.walk.pose_now()
        except Refused:
            return
        self._seen_link(pose)
        raw_front = getattr(self.walk, "front_m", None)
        if raw_front is None and isinstance(getattr(self.walk, "_front", None), (int, float)):
            raw_front = self.walk._front
        front = float(raw_front) if isinstance(raw_front, (int, float)) else None
        boxes = await asyncio.to_thread(self.detector.detect, frame)
        if self.halted or (self._verified is not None and not self._verified()):
            return
        self.looks += 1
        h, w = frame.shape[:2]
        for box in boxes:
            s = locate.place((pose.x, pose.y, pose.yaw), box, (w, h), self.cam, front_m=front, pose_err_m=0.3)
            if s is None:
                continue
            find, confirmed = self.finds.add(s)
            if confirmed and self.found is None:
                self.found = find
                self._log("search.found", {"x": round(find.x, 3), "y": round(find.y, 3), "radius": round(find.radius, 2), "seen": find.seen,
                                           "how": find.how, "seconds": round(self.clock() - self.t0, 1)})  # fmt: skip
                if self.walk.stop(FOUND):
                    self._stops += 1  # the search's own stop: the only one that does not end it
                return

    def _report(self, how: str) -> None:
        f = self.found
        note = (f"Found by the REAL robot's search (person detector, {f.seen} pictures). Within {f.radius:.1f} m of this place "
                f"(ASSUMED camera; docs/search.md). Reported: {how}.")  # fmt: skip
        try:
            self.reported = (self.report_fn({"x": f.x, "y": f.y, "radius": f.radius, "note": note}) or {}) | {"at_s": round(self.clock() - self.t0, 1)}
        except Exception:
            self.reported = {"at_s": round(self.clock() - self.t0, 1)}
        self._log("search.reported", {"id": self.reported.get("id"), "x": round(f.x, 3), "y": round(f.y, 3), "radius": round(f.radius, 2), "how": how})

    # --- for the page -----------------------------------------------------------

    def snapshot(self) -> dict:
        f = self.found
        plan = None if self.plan is None else {k: v for k, v in self.plan.items() if k != "at"} | {"age_s": round(self.clock() - self.plan["at"], 1)}
        end = self.t_end if self.t_end is not None else self.clock()
        return {
            "allowed": self.why_off() is None,
            "why_off": self.why_off(),
            "state": self.state,
            "reason": self.reason if self.state != "stopped" else self.halted,
            "plan": plan,
            "next": self.i,
            "legs": self.legs,
            "looks": self.looks,
            "skipped": self.skipped,
            "find": None if f is None else f.as_dict(),
            "reported": self.reported,
            "return_to": self.return_to,
            "approach": self.approach,
            "last_link": None if self.last_link is None else {"x": round(self.last_link[0], 3), "y": round(self.last_link[1], 3)},
            "seconds": None if self.t0 is None else round(end - self.t0, 1),
            "detector_ms": None if self.detector is None else round(getattr(self.detector, "last_ms", 0.0), 1),
        }


def add_routes(app, guard, search: RealSearch) -> None:
    """GET /api/search, POST /api/search/plan, POST /api/search/stop. The start is {"t": "search", "id"} on /ws/walk."""
    app.state.search = search

    @app.get("/api/search")
    async def search_state(request: Request) -> dict:
        guard(request)
        return {"search": search.snapshot()}

    @app.post("/api/search/plan")
    async def search_plan(request: Request) -> dict:
        """The viewpoints from where the robot stands. Nothing moves: the operator confirms with the plan's id."""
        guard(request)
        try:
            # The guard again once the plan is made: with --fleet a verification that ended meanwhile refuses it (403).
            await search.make_plan(verify=lambda: guard(request))
        except Refused as e:
            raise HTTPException(409, str(e)) from None
        return {"search": search.snapshot()}

    @app.post("/api/search/stop")
    async def search_stop(request: Request) -> dict:
        guard(request)
        stopped = search.stop("the search's stop route")
        if not stopped:
            search.walk.driver.stop()  # a stop is always sent
        return {"stopped": stopped, "search": search.snapshot()}
