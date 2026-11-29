"""The pose filter: odometry increments in, tag fixes in, the robot's map pose out.

numpy only. Nothing here knows where the odometry comes from: the iPhone's
ARKit pose, the legs, or the commanded speeds all arrive as OdomIncrement.

It is an extended Kalman filter on (x, y, yaw). Odometry moves the pose and
grows the uncertainty. A tag fix shrinks it. A fix that is far outside what
the filter expects is rejected and reported; it never moves the pose.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np


def _wrap(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


@dataclass(frozen=True)
class OdomIncrement:
    """How the robot moved since the last increment of the same source, in its own
    frame at the start of the step: dx ahead, dy to the left (metres), dyaw
    counter-clockwise (radians). stamp is the time at the end of the step, in
    seconds on any one clock; fixes must use the same clock.

    cov: the 3x3 covariance of (dx, dy, dyaw), if the source knows it. None: the
    filter's OdomNoise is used. trust below 1 scales that noise up (1 / trust
    squared): use it when the source says its tracking is limited.
    """

    stamp: float
    dx: float
    dy: float
    dyaw: float
    source: str = "odometry"
    cov: tuple | None = None
    trust: float = 1.0


def increment_between(a: tuple[float, float, float], b: tuple[float, float, float], stamp: float, source: str = "odometry", **kw) -> OdomIncrement:
    """The step from pose a to pose b (x, y, yaw in the source's own fixed frame).
    For sources that give a pose, such as ARKit: only the step is used, so the
    source's frame need not be the map."""
    c, s = math.cos(a[2]), math.sin(a[2])
    dx, dy = b[0] - a[0], b[1] - a[1]
    return OdomIncrement(stamp, c * dx + s * dy, -s * dx + c * dy, _wrap(b[2] - a[2]), source, **kw)


class Stepper:
    """Turns the poses of one source into increments.

        step = Stepper("arkit")
        inc = step(x, y, yaw, stamp, ok=sample_ok, frame=session_id)   # None: nothing to add

    The first pose gives no increment. Nor does the first pose after the frame's
    name changes (a new ARKit session has a new origin): the jump between two
    frames is not a movement. ok=False (the source says its tracking is limited)
    gives an increment with trust 0.1, which SourcePicker does not let through.
    """

    def __init__(self, source: str):
        self.source = source
        self._last: tuple[float, float, float] | None = None
        self._frame: str | None = None

    def __call__(self, x: float, y: float, yaw: float, stamp: float, *, ok: bool = True, frame: str = "") -> OdomIncrement | None:
        last, self._last = self._last, (x, y, yaw)
        same, self._frame = frame == self._frame, frame
        if last is None or not same:
            return None
        return increment_between(last, (x, y, yaw), stamp, self.source, trust=1.0 if ok else 0.1)


def increment_from_velocity(vx: float, vy: float, wz: float, dt: float, stamp: float, source: str = "commanded") -> OdomIncrement:
    """The step for body speeds held for dt seconds. The last resort: commanded speeds."""
    return OdomIncrement(stamp, vx * dt, vy * dt, wz * dt, source)


@dataclass(frozen=True)
class OdomNoise:
    """How fast odometry is taken to drift. Variances add up along the way, so a
    value "per root metre" of 0.08 means 0.08 m after 1 m and 0.25 m after 10 m."""

    xy_per_root_m: float = 0.08
    yaw_per_root_m: float = math.radians(2.0)
    yaw_per_root_rad: float = math.radians(3.0)
    xy_per_root_s: float = 0.005
    yaw_per_root_s: float = math.radians(0.1)

    def Q(self, inc: OdomIncrement, dt: float) -> np.ndarray:
        if inc.cov is not None:
            return np.asarray(inc.cov, dtype=float).reshape(3, 3)
        d, dt = math.hypot(inc.dx, inc.dy), max(dt, 0.0)
        vxy = self.xy_per_root_m ** 2 * d + self.xy_per_root_s ** 2 * dt
        vyaw = self.yaw_per_root_m ** 2 * d + self.yaw_per_root_rad ** 2 * abs(inc.dyaw) + self.yaw_per_root_s ** 2 * dt
        return np.diag([vxy, vxy, vyaw]) / max(inc.trust, 1e-3) ** 2


# Starting points, not measurements: none of these has been checked on Cerber.
NOISE = {
    "arkit": OdomNoise(0.03, math.radians(0.7), math.radians(1.0), 0.003, math.radians(0.05)),
    "legs": OdomNoise(0.08, math.radians(2.0), math.radians(3.0), 0.005, math.radians(0.1)),
    "commanded": OdomNoise(0.20, math.radians(5.0), math.radians(8.0), 0.02, math.radians(0.5)),
}


@dataclass(frozen=True)
class TagFix:
    """One tag seen in one picture. Plain data; pose.fix_from_detection makes it.

    ahead, left: the tag's centre in the robot's frame, on the floor plane (metres).
    turn: the yaw of the tag's facing in the robot's frame, or None when the picture
    could not tell it. cov: 3x3 for (ahead, left, turn). tag_x, tag_y, tag_facing:
    the tag on the map (metres, radians). stamp: when the picture was taken.
    """

    stamp: float
    tag_id: int
    tag_x: float
    tag_y: float
    tag_facing: float
    ahead: float
    left: float
    turn: float | None
    cov: tuple
    pose_on_map: tuple[float, float, float] | None = None  # the robot's pose this one tag alone gives
    quality: float = 1.0


@dataclass(frozen=True)
class FixResult:
    accepted: bool
    stamp: float
    tag_id: int | None
    reason: str             # "" when accepted
    distance: float         # how far the fix is from what was expected, in sigmas (Mahalanobis)
    limit: float
    innovation: tuple       # measured minus expected


@dataclass(frozen=True)
class Estimate:
    """The best estimate of the robot's pose on the map."""

    ok: bool                # False: no start pose yet
    x: float
    y: float
    yaw: float              # radians
    cov: tuple              # 3x3 for (x, y, yaw)
    sigma_xy: float         # metres, 1 sigma, along the worst direction
    sigma_yaw: float        # radians, 1 sigma
    stamp: float            # the time this pose is for
    sources: tuple[str, ...]  # what fed it lately: odometry sources, and "tags"
    last_fix_stamp: float | None
    last_fix_tag: int | None
    distance_since_fix: float  # metres walked on odometry alone
    fixes_accepted: int
    fixes_rejected: int
    rejected_in_a_row: int
    lost: bool              # fixes kept disagreeing with the pose for a while: do not trust it

    def as_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        d["cov"] = [list(r) for r in self.cov]
        d["sources"] = list(self.sources)
        return d


# Chi-square limits at 99.9 %: a good fix is outside them once in a thousand.
_GATE = {2: 13.82, 3: 16.27}


@dataclass
class _Step:
    inc: OdomIncrement
    t0: float               # time at the start of the step
    x: np.ndarray           # state before the step
    P: np.ndarray


@dataclass
class PoseFilter:
    noise: OdomNoise | dict[str, OdomNoise] = field(default_factory=OdomNoise)
    history_s: float = 3.0      # how late a fix may come and still be put at its own time
    lost_after: int = 5         # this many rejected fixes in a row ...
    lost_span_s: float = 1.5    # ... spread over at least this long: lost
    sources_window_s: float = 5.0
    # A printed tag is no proof of where it hangs: anyone can print a tag of the map and hold it up. So by default the
    # first pose comes from the operator (reset) or from a source the caller trusts (update_pose). True: the first tag
    # fix that knows its turn may set it (the bench, a building whose tags nobody can move).
    tag_may_start: bool = False

    def __post_init__(self):
        self.x = np.zeros(3)
        self.P = np.diag([1e6, 1e6, 1e6])
        self.ok = False
        self.stamp: float | None = None
        self._steps: deque[_Step] = deque()
        self._seen: dict[str, float] = {}
        self._last_fix: tuple[float, int | None] | None = None
        self._since_fix = 0.0
        self.accepted = 0
        self.rejected = 0
        self.rejected_in_a_row = 0
        self._streak_from: float | None = None
        self._streak_to: float | None = None
        self.rejections: deque[FixResult] = deque(maxlen=50)

    # -- start ---------------------------------------------------------------

    def reset(self, x: float, y: float, yaw: float, *, sigma_xy: float = 0.15, sigma_yaw: float = math.radians(8.0), stamp: float | None = None) -> None:
        """Set the pose by hand: the operator's start pose, or a new one after "lost"."""
        self.x = np.array([x, y, _wrap(yaw)], dtype=float)
        self.P = np.diag([sigma_xy ** 2, sigma_xy ** 2, sigma_yaw ** 2])
        self.ok, self.stamp = True, stamp
        self._steps.clear()
        self.rejected_in_a_row = 0
        self._streak_from = self._streak_to = None
        self._since_fix = 0.0

    # -- odometry ------------------------------------------------------------

    def _noise_for(self, source: str) -> OdomNoise:
        if isinstance(self.noise, OdomNoise):
            return self.noise
        return self.noise.get(source) or self.noise.get("default") or OdomNoise()

    def _apply(self, inc: OdomIncrement, t0: float) -> None:
        c, s = math.cos(self.x[2]), math.sin(self.x[2])
        F = np.array([[1, 0, -s * inc.dx - c * inc.dy], [0, 1, c * inc.dx - s * inc.dy], [0, 0, 1.0]])
        G = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
        Q = self._noise_for(inc.source).Q(inc, inc.stamp - t0)
        self.x = np.array([self.x[0] + c * inc.dx - s * inc.dy, self.x[1] + s * inc.dx + c * inc.dy, _wrap(self.x[2] + inc.dyaw)])
        self.P = F @ self.P @ F.T + G @ Q @ G.T

    def predict(self, inc: OdomIncrement) -> None:
        """Move by one odometry increment. Before a start pose is set, increments are dropped."""
        self._seen[inc.source] = inc.stamp
        if not self.ok:
            return
        t0 = inc.stamp if self.stamp is None else min(self.stamp, inc.stamp)
        self._steps.append(_Step(inc, t0, self.x.copy(), self.P.copy()))
        self._apply(inc, t0)
        self.stamp = inc.stamp
        self._since_fix += math.hypot(inc.dx, inc.dy)
        while self._steps and self._steps[0].inc.stamp < inc.stamp - self.history_s:
            self._steps.popleft()

    # -- fixes ---------------------------------------------------------------

    def _rewind(self, stamp: float) -> list[_Step]:
        """Put the state back to the given time. Returns the steps to walk again after it."""
        steps = list(self._steps)
        k = next((i for i, s in enumerate(steps) if s.inc.stamp > stamp), None)
        if k is None:
            return []
        first = steps[k]
        self.x, self.P = first.x.copy(), first.P.copy()
        del_from = k
        todo = steps[k:]
        span = first.inc.stamp - first.t0
        a = 0.0 if span <= 0 else min(max((stamp - first.t0) / span, 0.0), 1.0)
        for _ in range(len(steps) - del_from):
            self._steps.pop()
        if a > 0:
            # The fix falls inside this step: walk the part before it now.
            i = first.inc
            scale = None if i.cov is None else tuple(map(tuple, (np.asarray(i.cov) * a).tolist()))
            head = replace(i, stamp=first.t0 + a * span, dx=i.dx * a, dy=i.dy * a, dyaw=i.dyaw * a, cov=scale)
            self._steps.append(_Step(head, first.t0, self.x.copy(), self.P.copy()))
            self._apply(head, first.t0)
            scale = None if i.cov is None else tuple(map(tuple, (np.asarray(i.cov) * (1 - a)).tolist()))
            tail = replace(i, dx=i.dx * (1 - a), dy=i.dy * (1 - a), dyaw=i.dyaw * (1 - a), cov=scale)
            todo = [_Step(tail, head.stamp, first.x, first.P)] + todo[1:]
        return todo

    def _replay(self, todo: list[_Step]) -> None:
        for s in todo:
            self._steps.append(_Step(s.inc, s.t0, self.x.copy(), self.P.copy()))
            self._apply(s.inc, s.t0)

    def _measure(self, z: np.ndarray, zhat: np.ndarray, H: np.ndarray, R: np.ndarray, angle_row: int | None, stamp: float, tag_id: int | None) -> FixResult:
        nu = z - zhat
        if angle_row is not None:
            nu[angle_row] = _wrap(nu[angle_row])
        S = H @ self.P @ H.T + R
        Sinv = np.linalg.inv(S)
        d2 = float(nu @ Sinv @ nu)
        limit = _GATE[len(z)]
        if d2 > limit:
            return FixResult(False, stamp, tag_id, f"disagrees with the pose by {math.sqrt(d2):.1f} sigma (limit {math.sqrt(limit):.1f})",
                             math.sqrt(d2), math.sqrt(limit), tuple(nu.tolist()))
        K = self.P @ H.T @ Sinv
        self.x = self.x + K @ nu
        self.x[2] = _wrap(self.x[2])
        A = np.eye(3) - K @ H
        self.P = A @ self.P @ A.T + K @ R @ K.T
        return FixResult(True, stamp, tag_id, "", math.sqrt(d2), math.sqrt(limit), tuple(nu.tolist()))

    def _book(self, res: FixResult) -> FixResult:
        if res.accepted:
            self.accepted += 1
            self.rejected_in_a_row = 0
            self._streak_from = self._streak_to = None
            self._last_fix = (res.stamp, res.tag_id)
            self._since_fix = 0.0
        else:
            self.rejected += 1
            self.rejected_in_a_row += 1
            self._streak_from = res.stamp if self._streak_from is None else min(self._streak_from, res.stamp)
            self._streak_to = res.stamp if self._streak_to is None else max(self._streak_to, res.stamp)
            self.rejections.append(res)
        return res

    def update_tag(self, fix: TagFix) -> FixResult:
        """Use one tag fix, at the time its picture was taken."""
        if not self.ok:
            if not self.tag_may_start:
                return FixResult(False, fix.stamp, fix.tag_id, "no start pose yet: the operator gives one (a tag alone does not)", 0.0, 0.0, ())
            # No start pose, and tags may give one: a fix that knows the tag's turn does.
            if fix.turn is None or fix.pose_on_map is None:
                return FixResult(False, fix.stamp, fix.tag_id, "no start pose yet, and this fix alone cannot give one", 0.0, 0.0, ())
            c = np.asarray(fix.cov, dtype=float)
            r = math.hypot(fix.ahead, fix.left)
            s_yaw = math.sqrt(c[2, 2])
            self.reset(*fix.pose_on_map, sigma_xy=math.sqrt(max(c[0, 0], c[1, 1])) + r * s_yaw, sigma_yaw=s_yaw, stamp=fix.stamp)
            return self._book(FixResult(True, fix.stamp, fix.tag_id, "", 0.0, 0.0, ()))
        todo = self._rewind(fix.stamp)
        x, y, yaw = self.x
        c, s = math.cos(yaw), math.sin(yaw)
        dx, dy = fix.tag_x - x, fix.tag_y - y
        ahead, left = c * dx + s * dy, -s * dx + c * dy
        cov = np.asarray(fix.cov, dtype=float).reshape(3, 3)
        if fix.turn is None:
            z, zhat = np.array([fix.ahead, fix.left]), np.array([ahead, left])
            H = np.array([[-c, -s, left], [s, -c, -ahead]])
            res = self._measure(z, zhat, H, cov[:2, :2], None, fix.stamp, fix.tag_id)
        else:
            z, zhat = np.array([fix.ahead, fix.left, fix.turn]), np.array([ahead, left, _wrap(fix.tag_facing - yaw)])
            H = np.array([[-c, -s, left], [s, -c, -ahead], [0, 0, -1.0]])
            res = self._measure(z, zhat, H, cov, 2, fix.stamp, fix.tag_id)
        self._replay(todo)
        return self._book(res)

    def update_pose(self, x: float, y: float, yaw: float, cov, stamp: float, tag_id: int | None = None) -> FixResult:
        """Use a whole map pose as a fix (any other source of absolute position)."""
        if not self.ok:
            c = np.asarray(cov, dtype=float)
            self.reset(x, y, yaw, sigma_xy=math.sqrt(max(c[0, 0], c[1, 1])), sigma_yaw=math.sqrt(c[2, 2]), stamp=stamp)
            return self._book(FixResult(True, stamp, tag_id, "", 0.0, 0.0, ()))
        todo = self._rewind(stamp)
        res = self._measure(np.array([x, y, yaw], dtype=float), self.x.copy(), np.eye(3), np.asarray(cov, dtype=float), 2, stamp, tag_id)
        self._replay(todo)
        return self._book(res)

    # -- out -----------------------------------------------------------------

    @property
    def lost(self) -> bool:
        """Many fixes in a row, over some time, disagree with the pose. One bad picture,
        or one burst at 30 pictures a second, is not enough."""
        if self.rejected_in_a_row < self.lost_after or self._streak_from is None:
            return False
        return self._streak_to - self._streak_from >= self.lost_span_s

    def estimate(self, now: float | None = None) -> Estimate:
        t = self.stamp if self.stamp is not None else (now or 0.0)
        ref = now if now is not None else t
        sources = [s for s, at in sorted(self._seen.items()) if ref - at <= self.sources_window_s]
        if self._last_fix is not None and ref - self._last_fix[0] <= self.sources_window_s:
            sources.append("tags")
        Pxy = self.P[:2, :2]
        return Estimate(
            ok=self.ok, x=float(self.x[0]), y=float(self.x[1]), yaw=float(self.x[2]),
            cov=tuple(map(tuple, self.P.tolist())),
            sigma_xy=float(math.sqrt(max(np.linalg.eigvalsh(Pxy).max(), 0.0))), sigma_yaw=float(math.sqrt(max(self.P[2, 2], 0.0))),
            stamp=float(t), sources=tuple(sources),
            last_fix_stamp=None if self._last_fix is None else self._last_fix[0],
            last_fix_tag=None if self._last_fix is None else self._last_fix[1],
            distance_since_fix=self._since_fix, fixes_accepted=self.accepted, fixes_rejected=self.rejected,
            rejected_in_a_row=self.rejected_in_a_row, lost=self.lost)
