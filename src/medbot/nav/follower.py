"""Walks a planned path by sending sticks through drive.Driver.

One Follower is one goal. It ends with one of four outcomes and never starts
again by itself:

    arrived     within `tolerance_m` of the goal; the normal stop was sent
    cancelled   teleop took over (any command or stop from the driving tab,
                the stop route, a closed socket, medbot shutting down, the
                dead-man), or the link to the robot failed
    blocked     the robot does not get closer although it is told to, it is
                too far off the path, or the corridor check (nav.guard)
                held it still for longer than `front_wait_s` (3 s)
    lost pose   the pose source went stale, jumped, changed its frame, said
                it cannot be trusted, or was a guess for too long

Holding (`hold_s` > 0, a real walk: --walk-hold-s, default 2.5 s): a pose older
than `max_age_s`, or no fresh report ahead, does not end the goal at once. The
robot stands at once (zero speeds, the token kept) and the goal "holds": no
fresh position, or no fresh view ahead. It goes on by itself only when all hold:
the gap stayed under hold_s, the pose is of the same frame, it moved
`hold_move_m` (0.3 m) or less during the gap, the report ahead is fresh, and
the corridor check has no latch. A longer gap ends the goal as before. A stop
always ends it.

Safety, in the order it is checked every tick:
  * Teleop wins. The follower is never the Driver's owner; it holds a token
    the Driver kills on anything teleop does. After that nothing more is
    sent, not even a stop: teleop's own command or stop is already out.
  * The pose must be fresh (`max_age_s`, default 0.5 s) and must not jump.
  * Speeds are capped here in m/s and rad/s (`Limits`). "Full stick" is
    only used to turn a speed into a stick value, so raising full stick does
    not make the follower faster. A lower full stick makes it slower.
  * Every command passes the Driver, so the 300 ms dead-man covers it.
  * It never sends stand/sit.

Every command passes the corridor check (nav.guard.Guard) before it is
sent: the robot's body, grown by a margin, swept along the command, against
what the phone sees ahead (its sectors, or the old single "front"), the
front ultrasound and the people the camera sees. The follower multiplies
its speeds by the check's scale. A guard that requires a reading (every real
walk) stands the robot still without one. Without a guard the follower uses
one that does not require a reading (the bench's odometry-only cases). It
can never see its pose source drift. See docs/autonomy.md.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from enum import Enum

from ..drive import Driver
from .guard import Guard, Verdict
from .pose import MapAnchor, Pose2D, PoseSource, wrap

POSITION, VIEW, ROBOT = "no fresh position", "no fresh view ahead", "the robot does not answer"  # why a goal holds
HOLD = object()  # _check: the pose is stale but the gap is short: stand and wait


class Outcome(str, Enum):
    ARRIVED = "arrived"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"
    LOST_POSE = "lost pose"


@dataclass(frozen=True)
class Limits:
    """The follower's own speed cap, in real units."""

    vx: float = 0.3  # m/s forward and back
    vy: float = 0.15  # m/s sideways
    yaw: float = 0.5  # rad/s


@dataclass
class Result:
    outcome: Outcome
    reason: str
    pose: Pose2D | None  # the last map pose the follower believed
    seconds: float
    believed_m: float  # the length of the track it believed it walked
    track: list[tuple[float, float, float, float]] = field(default_factory=list)  # (t, x, y, yaw) on the map, as believed


def _clamp(v: float, limit: float) -> float:
    return max(-limit, min(limit, v))


class Follower:
    def __init__(
        self,
        driver: Driver,
        source: PoseSource,
        anchor: MapAnchor,
        path: list[tuple[float, float]],
        *,
        limits: Limits = Limits(),
        max_age_s: float = 0.5,
        jump_m: float = 0.30,
        jump_rad: float = 0.60,
        tolerance_m: float = 0.15,
        lookahead_m: float = 0.50,
        off_path_m: float = 0.60,
        stall_s: float = 5.0,
        guess_limit_m: float = 2.0,
        front_wait_s: float = 3.0,
        tick_s: float = 0.05,
        clock=time.monotonic,
        guard: Guard | None = None,
        ultrasound=None,
        people=None,
        hold_s: float = 0.0,
        hold_move_m: float = 0.30,
    ):
        if len(path) < 1:
            raise ValueError("an empty path")
        self.driver, self.source, self.anchor, self.path = driver, source, anchor, [tuple(p) for p in path]
        self.limits = limits
        self.max_age_s, self.jump_m, self.jump_rad = max_age_s, jump_m, jump_rad
        self.tolerance_m, self.lookahead_m, self.off_path_m = tolerance_m, lookahead_m, off_path_m
        self.stall_s, self.guess_limit_m, self.tick_s = stall_s, guess_limit_m, tick_s
        self.front_wait_s = front_wait_s  # held still by the guard this long: blocked
        self.hold_s, self.hold_move_m = hold_s, hold_move_m  # 0: a stale pose ends the goal at once (as before 2026-11-29)
        self.holding: str | None = None  # "no fresh position" or "no fresh view ahead" while the goal holds
        self.hold_since: float | None = None  # when the gap began (the last fresh pose, or the first look with no report)
        self._hold_pose: Pose2D | None = None  # the last fresh pose before a gap of the position
        self.holds: list[dict] = []  # each hold that ended: {"why", "seconds", "resumed"}
        self.guard = guard if guard is not None else Guard(require=False)
        if limits.vx > self.guard.rules.top_speed:  # the stop distance holds only up to the guard's top speed
            raise ValueError(f"limits.vx {limits.vx} m/s is above the corridor check's top speed {self.guard.rules.top_speed} m/s")
        self.ultrasound = ultrasound  # () -> (metres, when) or None: the robot's front ultrasound
        self.people = people  # () -> [(bearing in the robot's frame, when)]: people the camera sees
        self.verdict: Verdict | None = None  # the guard's last word, for the pages
        self._front_since: float | None = None  # since when the guard holds the robot still
        self._clock = clock
        # distance along the path at each point
        self._s = [0.0]
        for a, b in zip(self.path, self.path[1:]):
            self._s.append(self._s[-1] + math.dist(a, b))
        self._token: object | None = None
        self._cancelled: str | None = None
        self._halt: tuple[Outcome, str] | None = None  # asked from outside (nav.walk's checks): end at the next tick
        self._result: Result | None = None
        self._last = None  # the last good sample
        self._progress = 0.0  # how far along the path the robot has come
        self._progress_at = 0.0
        self._turn_from: float | None = None  # the heading when a turn on the spot last counted as progress
        self._guess_from: float | None = None
        self._track_at: float | None = None
        self._t0 = 0.0
        self._believed = 0.0
        self.track: list[tuple[float, float, float, float]] = []
        self.pose: Pose2D | None = None
        self.sent: tuple[float, float, float] = (0.0, 0.0, 0.0)  # the last speeds asked for, m/s and rad/s

    # --- life cycle -----------------------------------------------------

    @property
    def result(self) -> Result | None:
        return self._result

    def start(self) -> Result | None:
        """Take the token. Returns a Result at once when the Driver refuses."""
        self._t0 = self._progress_at = self._clock()
        self._token = self.driver.engage(self._on_cancel, hold_unheard=True) if self.hold_s > 0 else self.driver.engage(self._on_cancel)
        if self._token is None:
            return self._end(Outcome.CANCELLED, "refused: teleop is moving the robot, or another goal is under way", stop=False)
        return None

    def halt(self, reason: str, outcome: Outcome = Outcome.CANCELLED) -> None:
        """End the goal at the next tick, with the normal stop. For checks the follower cannot make itself
        (nav.walk: the page that started the walk left, the phone and the odometry disagree). The first reason stays."""
        if self._halt is None and self._result is None:
            self._halt = (outcome, reason)

    def _on_cancel(self, why: str) -> None:
        self._cancelled = why  # called by the Driver, in the middle of teleop's own call

    async def run(self) -> Result:
        """Walk until one of the four outcomes."""
        result = self.start()
        try:
            while result is None:
                result = self.step()
                if result is None:
                    await asyncio.sleep(self.tick_s)
        finally:
            if self._result is None:  # the task was cancelled from outside: stop the robot, give the token back
                result = self._end(Outcome.CANCELLED, "the goal's task was cancelled", stop=True)
        return result

    def _end(self, outcome: Outcome, reason: str, *, stop: bool) -> Result:
        if stop and self._token is not None:
            self.driver.release(self._token)  # the normal stop; nothing is sent when teleop already took over
        self._token = None
        self.sent = (0.0, 0.0, 0.0)
        self._result = Result(outcome, reason, self.pose, self._clock() - self._t0, self._believed, self.track)
        return self._result

    # --- one tick -------------------------------------------------------

    def _check(self, now: float):
        """The checks of every tick before anything moves: a halt, teleop, the pose's frame, a jump, a stale pose, a
        guess for too long. A Result when the goal is over; else (the newest sample, the robot's pose on the map)."""
        if self._halt is not None:  # before a cancel: the halt's reason is why the Driver's stop went out
            return self._end(*self._halt, stop=True)
        if self._cancelled is not None:
            return self._end(Outcome.CANCELLED, self._cancelled, stop=False)

        sample = self.source.latest()
        if sample is not None and sample.frame != self.anchor.frame:
            return self._end(Outcome.LOST_POSE, f"the pose source started a new frame ({sample.frame!r}): the start pose no longer applies", stop=True)
        if sample is not None and sample.ok:
            if self._last is not None and sample.at != self._last.at:
                moved = sample.pose.distance(self._last.pose)
                turned = abs(wrap(sample.pose.yaw - self._last.pose.yaw))
                if moved > self.jump_m or turned > self.jump_rad:
                    return self._end(Outcome.LOST_POSE, f"the pose jumped {moved:.2f} m and {math.degrees(turned):.0f} deg between two samples", stop=True)
                self._believed += moved
            self._last = sample
        good = self._last
        if good is None or now - good.at > self.max_age_s:
            why = "no pose yet" if good is None else f"the newest good pose is {now - good.at:.2f} s old (limit {self.max_age_s:.2f} s)"
            if sample is not None and not sample.ok:
                why += f"; the source says: {sample.quality}"
            elif sample is None and getattr(self.source, "why_not", None):
                why += f"; {self.source.why_not}"  # e.g. the phone is not placed on the map
            if good is not None and self.hold_s > 0 and now - good.at <= self.hold_s:
                if self.holding != POSITION:  # a short gap: stand and wait for the pose to come back
                    since, at = good.at, self.anchor.to_map(good.pose)
                    if self.holding is not None:  # one gap: it began with the hold before
                        since, at = min(since, self.hold_since), self._hold_pose or at
                    self._hold_end(now, resumed=False)
                    self.holding, self.hold_since, self._hold_pose = POSITION, since, at
                return HOLD
            if self.holding == POSITION:
                why += f"; the robot held for {self.hold_s:.1f} s (--walk-hold-s) and the pose did not come back"
            return self._end(Outcome.LOST_POSE, why, stop=True)
        unheard = getattr(self.driver, "unheard", None)
        if self.hold_s > 0 and callable(unheard) and unheard():  # the watchdog on the robot does not answer: stand
            if self.holding != ROBOT:
                since, at = now, self.anchor.to_map(good.pose)
                if self.holding is not None:  # one gap: it began with the hold before
                    since, at = min(since, self.hold_since), self._hold_pose or at
                    self._hold_end(now, resumed=False)
                self.holding, self.hold_since, self._hold_pose = ROBOT, since, at
            if now - self.hold_since > self.hold_s:
                return self._end(Outcome.CANCELLED, f"the watchdog on the robot does not answer; the robot held for {self.hold_s:.1f} s (--walk-hold-s)", stop=True)
            return HOLD
        if self.holding in (POSITION, ROBOT):  # the pose is fresh again, of the same frame (checked above), and the robot answers
            moved = self.anchor.to_map(good.pose).distance(self._hold_pose)
            if moved > self.hold_move_m:
                return self._end(Outcome.LOST_POSE, f"the pose moved {moved:.2f} m during a gap of {now - self.hold_since:.1f} s (limit {self.hold_move_m:.2f} m)", stop=True)
            self._hold_end(now, resumed=True)
        if good.guess_m is not None:
            if self._guess_from is None:
                self._guess_from = good.guess_m
            if good.guess_m - self._guess_from > self.guess_limit_m:
                return self._end(Outcome.LOST_POSE, f"walked {self.guess_limit_m:.1f} m on a guess with no measured pose", stop=True)

        pose = self.pose = self.anchor.to_map(good.pose)
        if not self.track or good.at != self._track_at:
            self._track_at = good.at
            self.track.append((now - self._t0, pose.x, pose.y, pose.yaw))
        return sample, pose

    def _hold_end(self, now: float, *, resumed: bool) -> None:
        if self.holding is not None:
            self.holds.append({"why": self.holding, "seconds": round(now - self.hold_since, 2), "resumed": resumed})
        self.holding = self.hold_since = self._hold_pose = None

    def _guarded(self, want: tuple[float, float, float], sample, now: float) -> Result | float:
        """The corridor check for this command: the body swept along it against what is seen. 1.0: go on; less:
        slower; 0.0: stand still. A Result when it held the robot still too long. Only a fresh report counts."""
        verdict = self.verdict = self.guard.check(
            *want, sample, now, us=self.ultrasound() if self.ultrasound else None, people=self.people() if self.people else None)
        slow = verdict.scale
        blind = slow == 0.0 and not verdict.seen and self.guard.require and self.guard.latched is None
        if blind and self.hold_s > 0:  # no fresh report ahead: hold, and end only after hold_s
            if self.holding != VIEW:
                self._hold_end(now, resumed=False)
                self.holding, self.hold_since = VIEW, now
            self._front_since = None
            self._progress_at = now
            if now - self.hold_since > self.hold_s:
                return self._end(Outcome.BLOCKED, f"{verdict.why or 'no reading ahead'}, for {self.hold_s:.1f} s: nothing ahead of the robot is seen", stop=True)
            return 0.0
        if self.holding == VIEW:
            self._hold_end(now, resumed=True)
        if slow == 0.0:
            if self._front_since is None:
                self._front_since = now
            if now - self._front_since > self.front_wait_s:
                return self._end(Outcome.BLOCKED, f"{verdict.why or 'held still'}, for {self.front_wait_s:.0f} s", stop=True)
            self._progress_at = now  # waiting for it to go is not a stall
        else:
            self._front_since = None
        return slow

    def _stand(self, now: float) -> Result | None:
        """Hold: zero speeds, the token kept, the dead-man fed. Waiting is not a stall."""
        self._progress_at = now
        self._turn_from = None
        return self._send(0.0, 0.0, 0.0)

    def _send(self, vx: float, vy: float, w: float) -> Result | None:
        self.sent = (vx, vy, w)
        full = self.driver.link.full_stick
        ok = self.driver.auto_command(self._token, vx / full.vx, vy / full.vy, w / full.yaw)
        if self._cancelled is not None:
            return self._end(Outcome.CANCELLED, self._cancelled, stop=False)
        if not ok:
            return self._end(Outcome.CANCELLED, f"the link to the robot failed: {self.driver.link.last_error}", stop=True)
        return None

    def step(self) -> Result | None:
        """One control tick: check, then send one command. A Result when the goal is over."""
        if self._result is not None:
            return self._result
        now = self._clock()
        checked = self._check(now)
        if isinstance(checked, Result):
            return checked
        if checked is HOLD:
            return self._stand(now)
        sample, pose = checked

        goal = self.path[-1]
        to_goal = math.hypot(goal[0] - pose.x, goal[1] - pose.y)
        if to_goal <= self.tolerance_m:
            return self._end(Outcome.ARRIVED, f"{to_goal:.2f} m from the goal, as believed", stop=True)

        along, off = self._nearest(pose)
        if off > self.off_path_m:
            return self._end(Outcome.BLOCKED, f"{off:.2f} m off the path (limit {self.off_path_m:.2f} m)", stop=True)
        want = self._control(pose, along, to_goal)
        slow = self._guarded(want, sample, now)
        if isinstance(slow, Result):
            return slow

        if along > self._progress + 0.05:
            self._progress, self._progress_at = along, now
        elif now - self._progress_at > self.stall_s:
            return self._end(Outcome.BLOCKED, f"no progress along the path for {self.stall_s:.0f} s", stop=True)

        vx, vy, w = (v * slow for v in want)
        if vx == 0.0 and vy == 0.0 and w != 0.0:
            # Turning on the spot toward the path: the heading changing is the progress.
            if self._turn_from is None or abs(wrap(pose.yaw - self._turn_from)) > 0.15:
                self._turn_from, self._progress_at = pose.yaw, now
        else:
            self._turn_from = None
        return self._send(vx, vy, w)

    # --- geometry -------------------------------------------------------

    def _nearest(self, pose: Pose2D) -> tuple[float, float]:
        """(distance along the path of the nearest point, distance to it). Only looks ahead of where it has been."""
        best_s, best_d = self._progress, math.inf
        for i in range(len(self.path) - 1):
            if self._s[i + 1] < self._progress - 0.5:
                continue
            if self._s[i] > self._progress + 2.0:
                break
            (ax, ay), (bx, by) = self.path[i], self.path[i + 1]
            dx, dy = bx - ax, by - ay
            seg = dx * dx + dy * dy
            t = 0.0 if seg == 0 else max(0.0, min(1.0, ((pose.x - ax) * dx + (pose.y - ay) * dy) / seg))
            d = math.hypot(pose.x - (ax + t * dx), pose.y - (ay + t * dy))
            if d < best_d:
                best_s, best_d = self._s[i] + t * math.sqrt(seg), d
        if len(self.path) == 1:
            best_d = math.hypot(pose.x - self.path[0][0], pose.y - self.path[0][1])
        return best_s, best_d

    def _point_at(self, s: float) -> tuple[float, float]:
        if s >= self._s[-1]:
            return self.path[-1]
        for i in range(len(self.path) - 1):
            if self._s[i + 1] >= s:
                seg = self._s[i + 1] - self._s[i]
                t = 0.0 if seg == 0 else (s - self._s[i]) / seg
                (ax, ay), (bx, by) = self.path[i], self.path[i + 1]
                return ax + t * (bx - ax), ay + t * (by - ay)
        return self.path[-1]

    def _control(self, pose: Pose2D, along: float, to_goal: float) -> tuple[float, float, float]:
        """Speeds toward a point a little ahead on the path, inside the cap."""
        lim = self.limits
        tx, ty = self._point_at(along + self.lookahead_m)
        dx, dy = tx - pose.x, ty - pose.y
        c, s = math.cos(pose.yaw), math.sin(pose.yaw)
        ex, ey = c * dx + s * dy, -s * dx + c * dy  # the target in the robot's frame
        error = math.atan2(ey, ex)
        remaining = self._s[-1] - along
        if remaining < 0.35 and to_goal < 0.5:
            # The last steps: go straight at the goal, sideways too, without turning first.
            gx, gy = self.path[-1][0] - pose.x, self.path[-1][1] - pose.y
            return _clamp(1.2 * (c * gx + s * gy), lim.vx), _clamp(1.2 * (-s * gx + c * gy), lim.vy), 0.0
        w = _clamp(1.8 * error, lim.yaw)
        if abs(error) > 0.7:
            return 0.0, 0.0, w  # turn on the spot first
        speed = min(lim.vx, max(0.10, 0.8 * remaining)) * max(0.0, math.cos(error)) ** 2
        return _clamp(speed, lim.vx), _clamp(0.6 * ey, lim.vy) if abs(error) < 0.3 else 0.0, w


class Turner(Follower):
    """Turns on the spot to a heading (Lead to safety looks back along the path: lead/real.py).

    Every check of a walk holds (_check: a halt, teleop, the pose's frame, a jump, a stale pose; the dead-man
    through the Driver; the corridor check slows the turn, holds it still and, after front_wait_s, ends it). On top: it ends
    "blocked" when the body moves more than drift_m from where the turn began, or the heading does not change
    for stall_s. It ends "arrived" within tolerance_rad of the heading, with the normal stop.
    """

    def __init__(self, driver: Driver, source: PoseSource, anchor: MapAnchor, heading: float, *, limits: Limits = Limits(),
                 max_age_s: float = 0.5, tolerance_rad: float = 0.10, drift_m: float = 0.30, min_rad_s: float = 0.10,
                 stall_s: float = 6.0, clock=time.monotonic, **kw):  # fmt: skip
        super().__init__(driver, source, anchor, [(0.0, 0.0)], limits=limits, max_age_s=max_age_s, stall_s=stall_s, clock=clock, **kw)
        self.heading, self.tolerance_rad, self.drift_m, self.min_rad_s = heading, tolerance_rad, drift_m, min_rad_s
        self._spot: tuple[float, float] | None = None

    def step(self) -> Result | None:
        if self._result is not None:
            return self._result
        now = self._clock()
        checked = self._check(now)
        if isinstance(checked, Result):
            return checked
        if checked is HOLD:
            return self._stand(now)
        sample, pose = checked
        if self._spot is None:
            self._spot = (pose.x, pose.y)
            self.path = [self._spot]
        moved = math.hypot(pose.x - self._spot[0], pose.y - self._spot[1])
        if moved > self.drift_m:
            # The pose is the steered point: the phone moved to the robot's centre by --phone-mount. With the mount wrong
            # (0,0,0 while the phone sits 0.3 m ahead) that point circles in a turn and ends every turn over about 60 deg.
            return self._end(Outcome.BLOCKED, f"the steered point moved {moved:.2f} m in a turn (limit {self.drift_m:.2f} m): is --phone-mount right?", stop=True)
        error = wrap(self.heading - pose.yaw)
        if abs(error) <= self.tolerance_rad:
            return self._end(Outcome.ARRIVED, f"it faces {math.degrees(pose.yaw):.0f} deg, {math.degrees(abs(error)):.0f} deg from the heading asked", stop=True)
        if self._turn_from is None or abs(wrap(pose.yaw - self._turn_from)) > 0.15:
            self._turn_from, self._progress_at = pose.yaw, now
        elif now - self._progress_at > self.stall_s:
            return self._end(Outcome.BLOCKED, f"the heading did not change for {self.stall_s:.0f} s", stop=True)
        w = math.copysign(max(self.min_rad_s, min(self.limits.yaw, 1.8 * abs(error))), error)
        slow = self._guarded((0.0, 0.0, w), sample, now)  # a turn on the spot: the corners sweep the sides
        if isinstance(slow, Result):
            return slow
        return self._send(0.0, 0.0, w * slow)