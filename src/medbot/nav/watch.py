"""What the robot's way looks like now: the corridor check's inputs and its word for the pages.

AheadWatch gathers the three things nav.guard.Guard checks against: the
phone's sectors ahead (through the placed phone, nav.phone.PlacedPhone), the
robot's front ultrasound (the odometry reader's "us", nav.odom.RobotOdom),
and the people the person detector sees on the camera picture (PeopleWatch,
only while a walk runs). RealWalk gives a Guard of its own to each walk's
follower. The pages get /api/ahead: the fan, the warning, whether a person is
ahead, and whether the person check runs. With --teleop-guard it also slows
and stops the Drive page's forward motion (Driver.teleop_filter).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable

from fastapi import FastAPI, Request

from ..search.locate import Camera, bearing
from .guard import Guard, GuardRules, Verdict
from .phone import PhoneMount


class PeopleWatch:
    """The person detector on the camera's newest picture, about twice a second, while a walk runs.

    Each person becomes a bearing in the robot's frame (search.locate: the camera looks forward,
    ASSUMED 90 degrees wide). A missing model changes nothing else: `why` says so on the pages.
    """

    every_s = 0.5

    def __init__(self, frames: Callable[[], object], detector: Callable[[], object], camera: Camera = Camera(), clock=time.monotonic,
                 missing: Callable[[], str | None] | None = None):  # fmt: skip
        """missing: a cheap check for the model file, so the pages say it is missing before any walk."""
        self._frames_of, self._detector_of, self.camera, self.clock = frames, detector, camera, clock
        self._missing = missing
        self.people: list[tuple[float, float]] = []  # (bearing, when)
        self.why: str | None = self._idle()
        self.ms: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._detector = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="walk-people", daemon=True)
        self._thread.start()

    def _idle(self) -> str:
        gone = self._missing() if self._missing is not None else None
        return f"no person detector: {gone}" if gone else "off: no walk runs"

    def stop(self) -> None:
        self._stop.set()
        self.people = []
        if not (self.why or "").startswith("no person detector"):
            self.why = self._idle()

    def _run(self) -> None:
        if self._detector is None:
            self.why = "the person detector is loading"  # the trained one: 13 s the first time on a Mac (detect/person.py)
            try:
                self._detector = self._detector_of()
            except (OSError, ValueError, RuntimeError) as e:  # no model file, or OpenCV cannot load it
                gone = self._missing() if self._missing is not None else None
                self.why = f"no person detector: {gone or type(e).__name__}"  # short words: no file paths on the pages
                return
        frames = self._frames_of()
        try:
            frames.start()
            self.why = "waiting for the camera picture"
            while not self._stop.wait(self.every_s):
                got = frames.latest()
                if got is None:
                    self.why = getattr(frames, "why_not", None) or "no camera picture"
                    continue
                picture, at = got
                began = time.perf_counter()
                boxes = self._detector.detect(picture)
                self.ms = (time.perf_counter() - began) * 1000
                if self._stop.is_set():
                    break  # stopped while it looked: what it saw is not for the next walk
                width = picture.shape[1]
                self.people = [(bearing(self.camera, b.cx, width), at) for b in boxes]
                self.why = None
        finally:
            frames.stop()
            if self._stop.is_set():
                self.people = []


class AheadWatch:
    def __init__(self, source, odom=None, mount: PhoneMount = PhoneMount(), rules: GuardRules = GuardRules(), *,
                 people: PeopleWatch | None = None, teleop_guard: bool = False, clock=time.monotonic):  # fmt: skip
        self.source, self.odom, self.mount, self.rules, self.people_watch = source, odom, mount, rules, people
        self.teleop_guard = teleop_guard
        self.clock = clock
        self._page = Guard(rules, mount, require=True)  # for the pages and teleop: no walk's memory

    def guard(self, require: bool = True) -> Guard:
        """A new Guard for one walk: it latches a stop for a thing seen near (Guard). require False (--walk-no-front):
        no reading from the phone does not stand the robot still; the ultrasound and the people check still do."""
        return Guard(self.rules, self.mount, require=require, latch=True)

    def ultrasound(self) -> tuple[float, float] | None:
        o = self.odom
        m = getattr(o, "newest", None)
        if m is None or getattr(m, "us", None) is None or o.at is None:
            return None
        return float(m.us), o.at

    def people(self) -> list[tuple[float, float]]:
        return list(self.people_watch.people) if self.people_watch is not None else []

    def sample(self):
        return self.source.latest() if self.source is not None else None

    def verdict(self, vx: float, vy: float, w: float) -> Verdict:
        return self._page.check(vx, vy, w, self.sample(), self.clock(), us=self.ultrasound(), people=self.people())

    def teleop_filter(self, vx: float, vy: float, yaw: float, full) -> tuple[float, float, float]:
        """--teleop-guard: the Drive page's forward stick, slowed or stopped as a walk would be, and never faster than
        the walk's top speed: the stop distance holds only up to it. Back, sideways and turning are left as they are."""
        if not self.teleop_guard or vx <= 0:
            return vx, vy, yaw
        if full.vx > 0 and vx * full.vx > self.rules.top_speed:
            vx = self.rules.top_speed / full.vx
        v = self.verdict(vx * full.vx, 0.0, 0.0)
        return vx * v.scale, vy, yaw

    def snapshot(self) -> dict:
        """For the pages: the fan, and the warning for the way straight ahead at the walk's top speed."""
        v = self.verdict(self.rules.top_speed, 0.0, 0.0)
        warn = None
        if v.clear_m is not None and v.clear_m < v.slow_m:
            warn = f"obstacle {v.clear_m:.1f} m ahead"
        us = v.us_m
        if us is not None and self.rules.us_stop_m > 0 and us < self.rules.us_stop_m:
            warn = f"obstacle {us:.1f} m ahead (ultrasound)"
        pw = self.people_watch
        return {
            "phone": self.source is not None,  # medbot listens for the phone (--phone-pose)
            "seen": v.seen,
            "why": None if v.seen else (v.why or "").removeprefix("stop: "),
            "warning": warn,  # the Drive page shows it in red; teleop is not blocked unless --teleop-guard
            "stop": v.stopped and v.seen,
            "clear_m": None if v.clear_m is None else round(v.clear_m, 2),
            "stop_m": v.stop_m,
            "slow_m": v.slow_m,
            "us_stop_m": self.rules.us_stop_m,
            "person": v.person,
            "people": None if pw is None else {"on": pw.running and pw.why is None, "why": pw.why, "count": len(pw.people)},
            "ultrasound_m": None if us is None else round(us, 2),
            "sectors": v.sectors,  # phone frame: b bearing and hw half width in radians (left +), r metres, colour
            "mount": {"forward_m": self.mount.forward_m, "left_m": self.mount.left_m, "look": self.mount.look_yaw},
            "teleop_guard": self.teleop_guard,
            "reaction_s": round(self.rules.reaction_s, 2),
        }


def add_routes(app: FastAPI, guard, watch: AheadWatch) -> None:
    """GET /api/ahead: the fan and the warning, for the Drive page and the panel."""
    app.state.ahead = watch

    @app.get("/api/ahead")
    async def ahead(request: Request) -> dict:
        guard(request)
        return watch.snapshot()
