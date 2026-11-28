"""The simulated search: "Search this room" with the simulated Cerber (docs/search.md).

The twin walks a sweep (search/sweep.py: viewpoints, nearest first), turns once on the spot at each, and
looks five times a second. It "sees" the Person (simulation) tags the operator dropped on the map when one
is within reach, inside the camera's field of view and in line of sight (nothing is seen through what is in
the way on the map). A sighting is a made-up box in a picture of the robot camera's size, with noise, put
on the map by the same code the real robot uses (search/locate.py). After CONFIRM sightings of one person
the search stops looking and the robot goes to report (search/ret.py): to the nearest place where the
simulated signal is good, or back to the start when the signal is good everywhere.

The find is held on the robot until the signal there is good: only then does it become an Injured person
incident, with its error radius. In this model the mission runs on the robot itself (the Jetson, later), so
a weak signal does not stop it, as it stops a plain twin walk (#2): the point of the search is to walk where
the link is gone and come back. The log says each step, with "source": "sim".

A simulation. Nothing here knows where the real robot is, and nothing here can move it.
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Callable

import numpy as np

from ..search import locate, ret, sweep
from . import params, signal
from .body import wrap
from .grid import FLOOR

if TYPE_CHECKING:
    from .sim import Twin

IN_THE_WAY = 2
LOOK_EVERY_S = 0.2  # ASSUMED: 5 pictures a second; the detector does 13 on the laptop, the Jetson more
DETECT_P = 0.7  # ASSUMED: a person in view and in reach is found in this share of the pictures
PICTURE = (900, 506)  # the robot camera's picture (a frame of it, 2026-11-28)
PERSON_H_M = 0.35  # a person lying on the floor is about this high
PERSON_LEN_M = 1.7
NEAR_M = 0.3  # the box's foot is the near edge of the body: this much nearer than the tag's place
PIXEL_SD, PITCH_SD_DEG, FRONT_SD_M = 4.0, 1.5, 0.05  # the made-up picture's noise
LOOK_FROM_FLOOR_M = 1.0  # the floor to look at: seen floor within this of where the robot may stand
FACE_S = 1.0  # facing a find, it looks this long more: the phone's depth reading needs the person near the picture's middle
ACTIVE = ("walking", "looking", "facing", "returning")
LOOKS = ("walking", "looking", "facing")  # the phases that take pictures
SETTLE_S = 3 * params.SIGNAL_SMOOTH_S  # at the report point it waits this long at most for its own (smoothed) reading to come up


def _grow(mask: np.ndarray, cells: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(cells):
        g = out.copy()
        g[1:, :] |= out[:-1, :]
        g[:-1, :] |= out[1:, :]
        g[:, 1:] |= out[:, :-1]
        g[:, :-1] |= out[:, 1:]
        out = g
    return out


class TwinSearch:
    def __init__(self, twin: Twin, people: Callable[[], list], report: Callable[[dict], dict | None] | None, seed: int = 7):
        self.twin = twin
        g, m = twin.grid, twin.mask
        self.res, self.origin = g.res, (g.origin_x, g.origin_y)
        self.stand = m.ok[1:-1, 1:-1] & (m.area[1:-1, 1:-1] == twin.area)
        self.opaque = g.cells == IN_THE_WAY
        look = (g.cells == FLOOR) & _grow(self.stand, round(LOOK_FROM_FLOOR_M / g.res))
        self.start = (twin.pose.x, twin.pose.y)
        self.plan = sweep.plan(self.stand, look, self.opaque, g.res, self.origin, self.start)
        self.people, self.report_fn = people, report
        self.cam = locate.Camera()
        self.finds = locate.Finds()
        self.rng = random.Random(seed)
        self.t0, self.metres0 = twin.time, twin.odometer
        self.phase = "starting"  # walking | looking | facing | returning | done | stopped
        self.facing: locate.Find | None = None  # the find it turns to (facing)
        self.face_until: float | None = None  # twin time the facing ends; None while it still turns
        self.settle_until: float | None = None  # at the report point: twin time it stops waiting for a good reading
        self.t_end: float | None = None  # twin time it ended (done or stopped)
        self.i = 0  # the viewpoint walked to or looked from
        self.next_look = twin.time
        self.looks = 0
        self.found: locate.Find | None = None
        self.found_s: float | None = None
        self.incident: dict | None = None
        self.reported_s: float | None = None
        self.report_to: dict | None = None
        self.reason: str | None = None
        self.seen_people = 0

    # --- the steps ---

    @property
    def active(self) -> bool:
        return self.phase in ACTIVE

    def seconds(self) -> float:
        """Twin seconds since the start; after the end, how long it ran."""
        return (self.t_end if self.t_end is not None else self.twin.time) - self.t0

    def begin(self) -> None:
        self.twin._say("search.started", {"viewpoints": len(self.plan.points), "covered": round(self.plan.covered, 3), "see_m": sweep.SEE_M,
                                          "hfov_deg": self.cam.hfov_deg, "x": round(self.start[0], 3), "y": round(self.start[1], 3)})  # fmt: skip
        if not self.plan.points:
            self._go_report("no floor to search from here")
            return
        self._walk_to(0)

    def _walk_to(self, i: int) -> None:
        while i < len(self.plan.points):
            self.i = i
            answer = self.twin.goto(*self.plan.points[i], own=True)
            if answer.get("t") == "path":
                self.phase = "walking"
                return
            i += 1  # a viewpoint the twin cannot reach now (a Blocked path tag since): the next
        self._go_report("every viewpoint looked from")

    def arrived(self) -> None:
        """The twin arrived where it was sent."""
        if self.phase == "walking":
            self.phase = "looking"
            self.twin.spin(2 * math.pi)
        elif self.phase == "returning":
            if self.found is None or self.incident is not None:
                self._finish()
            else:  # the find is still held: the reading lags the place (sim.py smooths it), so wait for it a little
                self.settle_until = self.twin.time + SETTLE_S

    def spun(self) -> None:
        """The turn on the spot is done."""
        if self.phase == "looking":
            self._walk_to(self.i + 1)
        elif self.phase == "facing":
            self.face_until = self.twin.time + FACE_S

    def tick(self) -> None:
        """After each step of the twin."""
        if self.phase in LOOKS:
            while self.twin.time >= self.next_look and self.phase in LOOKS:
                self.next_look += LOOK_EVERY_S
                self._look()
        if self.phase == "facing" and self.face_until is not None and self.twin.time >= self.face_until:
            self._found(self.facing)
        if self.phase == "returning" and self.found is not None and self.incident is None and self._dbm() >= ret.REPORT_DBM:
            self._report("the signal is good here")
        if self.phase == "returning" and self.settle_until is not None and (self.incident is not None or self.twin.time >= self.settle_until):
            self._finish()

    def end(self, reason: str) -> None:
        """Stopped by the operator, a Blocked path, a page that left: the search ends where the robot is."""
        if not self.active:
            return
        self.phase, self.reason, self.t_end = "stopped", reason, self.twin.time
        if self.found is not None and self.incident is None:
            self._report("the search was stopped before the signal was good")
        self.twin._say("search.stopped", {"reason": reason, "seconds": round(self.seconds(), 1), "x": round(self.twin.pose.x, 3), "y": round(self.twin.pose.y, 3)})

    # --- looking ---

    def _dbm(self) -> float:
        return round(self.twin._dbm)

    def _sees(self, px: float, py: float) -> tuple[float, float] | None:
        """(range to the near edge, bearing) when the camera has the place in view, in reach and in line of sight; else None."""
        p = self.twin.pose
        cx, cy = p.x + self.cam.forward_m * math.cos(p.yaw), p.y + self.cam.forward_m * math.sin(p.yaw)
        d = math.hypot(px - cx, py - cy)
        if d > sweep.SEE_M or d < 0.2:
            return None
        b = wrap(math.atan2(py - cy, px - cx) - p.yaw)
        if abs(b) > math.radians(self.cam.hfov_deg) / 2:
            return None
        # Line of sight: every half cell from the camera to the person, the last 0.3 m left out (the person's own cell).
        n = max(1, int((d - 0.3) / (self.res / 2)))
        t = np.arange(1, n + 1) * (self.res / 2) / d
        xs, ys = cx + (px - cx) * t, cy + (py - cy) * t
        cols = np.floor((xs - self.origin[0]) / self.res).astype(int)
        rows = self.opaque.shape[0] - 1 - np.floor((ys - self.origin[1]) / self.res).astype(int)
        inside = (rows >= 0) & (rows < self.opaque.shape[0]) & (cols >= 0) & (cols < self.opaque.shape[1])
        if self.opaque[rows[inside], cols[inside]].any():
            return None
        return max(0.2, d - NEAR_M), b

    def _picture_box(self, r: float, b: float):
        """A made-up box for a person lying r metres away at bearing b, with noise: what the detector would give."""
        w, h = PICTURE
        f = self.cam.focal(w)
        rng = self.rng
        bn = b + rng.gauss(0, math.atan2(PIXEL_SD, f))
        cx = w / 2 - f * math.tan(bn)
        below = math.atan2(self.cam.height_m, r) - math.radians(rng.gauss(0, PITCH_SD_DEG))
        y1 = min(h - 1.0, h / 2 + f * math.tan(below) + rng.gauss(0, PIXEL_SD))
        y0 = h / 2 + f * math.tan(math.atan2(self.cam.height_m - PERSON_H_M, r + 0.4))
        half = f * min(PERSON_LEN_M, 2 * r) / (2 * max(r, 0.3))
        return _Box(max(0.0, cx - half), max(0.0, min(y0, y1 - 4)), min(float(w), cx + half), y1, round(rng.uniform(0.55, 0.9), 2))

    def _look(self) -> None:
        self.looks += 1
        try:
            people = list(self.people())
        except Exception:
            people = []
        self.seen_people = len(people)
        p = self.twin.pose
        for px, py in people:
            seen = self._sees(px, py)
            if seen is None or self.rng.random() > DETECT_P:
                continue
            r, b = seen
            box = self._picture_box(r, b)
            front = r + self.rng.gauss(0, FRONT_SD_M) if abs(b) <= math.radians(locate.CENTRE_DEG) else None
            s = locate.place((p.x, p.y, p.yaw), box, PICTURE, self.cam, front_m=front, pose_err_m=0.2)
            if s is None:
                continue
            find, confirmed = self.finds.add(s)
            if confirmed and self.found is None and self.phase != "facing":
                self._face(find)
                return

    def _face(self, find: locate.Find) -> None:
        """A person confirmed: stop, turn the camera to it and look a little longer, for the phone's depth reading
        near the picture's middle (locate.CENTRE_DEG). A range from the foot point alone is poor far away."""
        if find.how == "depth":
            self._found(find)
            return
        tw = self.twin
        self.phase, self.facing, self.face_until = "facing", find, None
        tw.stop("search")  # the walk to the viewpoint ends here, and its path goes from the page; the search goes on
        turn = wrap(math.atan2(find.y - tw.pose.y, find.x - tw.pose.x) - tw.pose.yaw)  # the short way round
        if abs(turn) < math.radians(2):
            self.face_until = tw.time + FACE_S
        else:
            tw.spin(turn)

    # --- found, report, return ---

    def _found(self, f: locate.Find) -> None:
        self.found, self.found_s = f, self.seconds()
        self.twin._say("search.found", {"x": round(f.x, 3), "y": round(f.y, 3), "radius": round(f.radius, 2), "seen": f.seen, "how": f.how,
                                        "seconds": round(self.found_s, 1), "rssi": self._dbm()})  # fmt: skip
        self._go_report("a person found")

    def _go_report(self, why: str) -> None:
        tw = self.twin
        here = tw.standing_cell(tw.pose.x, tw.pose.y)
        g = tw.grid
        if here is None:
            self.report_to = {"x": self.start[0], "y": self.start[1], "dbm": None, "metres": None, "why": "start", "because": "the robot stands on no allowed cell"}
        else:
            c, r = here
            self.report_to = ret.report_point(
                self.stand, (r, c), self.start, g.res,
                lambda rr, cc: (g.origin_x + (cc + 0.5) * g.res, g.origin_y + (g.height - rr - 0.5) * g.res),
                lambda x, y: signal.measure(tw._walls_between, tw._ap, (x, y))[0],
            )  # fmt: skip
        self.phase = "returning"
        tw._say("search.returning", {"because": why, "x": round(self.report_to["x"], 3), "y": round(self.report_to["y"], 3), "dbm": self.report_to["dbm"],
                                     "to": self.report_to["why"], "metres": self.report_to["metres"], "rssi": self._dbm()})  # fmt: skip
        answer = tw.goto(self.report_to["x"], self.report_to["y"], own=True)
        if answer.get("t") != "path":
            self._finish()

    def _report(self, how: str) -> None:
        f = self.found
        note = (f"Found by the simulated search after {self.found_s:.0f} s, seen in {f.seen} pictures. Within {f.radius:.1f} m of this place "
                f"(ASSUMED camera; docs/search.md). Reported at {self._dbm():.0f} dBm: {how}.")  # fmt: skip
        try:
            self.incident = (self.report_fn({"x": f.x, "y": f.y, "radius": f.radius, "note": note}) if self.report_fn else None) or {}
        except Exception:
            self.incident = {}
        self.reported_s = self.seconds()
        self.twin._say("search.reported", {"id": self.incident.get("id"), "x": round(f.x, 3), "y": round(f.y, 3), "radius": round(f.radius, 2),
                                           "rssi": self._dbm(), "held_s": round(self.reported_s - self.found_s, 1), "how": how})  # fmt: skip

    def _finish(self) -> None:
        if self.found is not None and self.incident is None:
            self._report("back where the search reports from" if self._dbm() >= ret.REPORT_DBM else "back where it reports from, the signal still weak")
        self.phase, self.t_end = "done", self.twin.time
        self.twin._say("search.returned", {"x": round(self.twin.pose.x, 3), "y": round(self.twin.pose.y, 3), "seconds": round(self.seconds(), 1),
                                           "metres": round(self.twin.odometer - self.metres0, 1), "found": self.found is not None, "rssi": self._dbm()})  # fmt: skip

    # --- what the page gets ---

    def report(self) -> dict:
        f = self.found
        return {
            "phase": self.phase, "reason": self.reason, "seconds": round(self.seconds(), 1),
            "points": [[round(x, 2), round(y, 2)] for x, y in self.plan.points], "next": self.i, "covered": round(self.plan.covered, 3),
            "see_m": sweep.SEE_M, "hfov_deg": self.cam.hfov_deg, "looks": self.looks, "people": self.seen_people,
            "find": None if f is None else f.as_dict() | {"at_s": round(self.found_s, 1)},
            "reported": None if self.incident is None else {"id": self.incident.get("id"), "at_s": round(self.reported_s, 1)},
            "report_to": None if self.report_to is None else {k: self.report_to[k] for k in ("x", "y", "dbm", "why", "metres")} | {"x": round(self.report_to["x"], 3), "y": round(self.report_to["y"], 3)},
            "start": {"x": round(self.start[0], 3), "y": round(self.start[1], 3)}, "report_dbm": ret.REPORT_DBM,
        }  # fmt: skip


class _Box:
    """The detector's box, made up (detect.person.Box has the same fields)."""

    def __init__(self, x0, y0, x1, y1, score):
        self.x0, self.y0, self.x1, self.y1, self.score = x0, y0, x1, y1, score
