"""Do not hit things: the corridor check that every walk medbot commands by itself passes.

The phone on the robot sends an "ahead" report about 10 times a second
(phonepose.Ahead): the nearest thing in each of 9 sectors across its depth
camera's view, counting only points from the floor + 5 cm to the robot's
height + a margin. Guard.check takes the speeds the follower wants to send
(vx, vy forward and left in m/s, w in rad/s) and sweeps the robot's body,
grown by a margin, along them, sideways and turning too. Anything inside
that sweep nearer than `slow_m` slows the robot in proportion; nearer than
`stop_m` stops it. What the phone does not see is not clear: a sector it
cannot read may hold a thing at its near limit, and the phone does not see
the sides in a turn. A person in the way doubles both. The robot's own front
ultrasound is a second, independent stop. Every number is in GuardRules,
with where it comes from; docs/autonomy.md, "Do not hit things", has them
all. This module sends nothing: the follower multiplies its speeds by
Verdict.scale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .floor import ROBOT_LENGTH_M, ROBOT_WIDTH_M
from .phone import PhoneMount
from .pose import Pose2D, PoseSample


def _view(sample: PoseSample) -> tuple[float, bool]:
    """When the report ahead came and whether the phone's tracking was normal for it: the sample's own, unless the
    report came apart from the pose (the odometry's pose with the phone's report: nav.odom.OdomWithView)."""
    at = sample.at if getattr(sample, "view_at", None) is None else sample.view_at
    ok = sample.ok if getattr(sample, "view_ok", None) is None else sample.view_ok
    return at, ok


@dataclass(frozen=True)
class GuardRules:
    """Every number of the check, in one place. ASSUMED: not measured."""

    # The body: Cerber standing, as the planner has it (nav/floor.py). No vendor drawing of the Lite3 is in
    # the repository; these are the team's own numbers.
    length_m: float = ROBOT_LENGTH_M  # 0.61
    width_m: float = ROBOT_WIDTH_M  # 0.37
    margin_m: float = 0.10  # ASSUMED, as the planner's margin
    # The stop distance must hold at the walk's top speed with the whole delay from a thing in front of
    # the phone to a robot that stands:
    top_speed: float = 0.30  # m/s, the walk's cap (WalkRules.limits, follower.Limits)
    robot_stop_s: float = 0.40  # MEASURED: the robot stood 0.4 s after a stop command
    report_s: float = 0.10  # the phone makes a report each 0.1 s: a thing can wait that long to be in one
    link_s: float = 0.05  # ASSUMED: the wifi from the phone to the laptop (not in a report's age)
    tick_s: float = 0.05  # the follower's tick
    noise_m: float = 0.10  # ASSUMED: the LiDAR's noise and where on the robot the phone sits
    stop_m: float = 0.50  # nearer than this along the way: stand still (needs at least stop_needed_m)
    slow_m: float = 1.00  # nearer than this: slower in proportion
    min_scale: float = 0.25  # a slowed walk goes at least this share of its speed (as before)
    person_factor: float = 2.0  # ASSUMED: a person in the way doubles stop_m and slow_m
    person_cone_deg: float = 20.0  # ASSUMED: a person this close to the way of motion is "in the way"
    person_s: float = 1.5  # a person seen this recently still counts
    # The front ultrasound under this: stop, whatever the phone says. 0.50, not 0.30: at 0.3 m/s the robot moves
    # 0.3 x (0.40 stop + 0.5 reading age + 0.05 tick + 0.05 link) + 0.10 noise = 0.39 m before it stands, so 0.30
    # was too short. The same 0.50 as stop_m. ASSUMED: the sensor's own delay is not known. It is the only sensor
    # that sees glass (the phone's depth sees through it), with --robot-odom only. --us-stop-m can lower it (0: off)
    # when a corner's side wall triggers the wide beam (0.43 m seen on Cerber with walls 0.72 m side / 0.62 m back).
    us_stop_m: float = 0.50
    us_range_m: tuple[float, float] = (0.03, 4.0)  # ASSUMED: readings outside this are no reading
    us_max_age_s: float = 0.5  # an older ultrasound reading says nothing
    max_age_s: float = 0.5  # a report older than this (its own age + since it came) is no reading
    min_confidence: float = 0.2  # a sector with less of its pixels trusted is not seen
    near_m: float = 0.12  # the phone's near limit (AheadSectors.covered): a sector it does not see may hold a thing this near
    # A non-centre sector last seen clear past slow_m keeps its reading for this long across brief confidence flickers
    # (far open hall or glass at the edge of the view; at 0.3 m/s the robot moves at most 0.15 m in 0.5 s). Straight
    # ahead is never held. 0 turns the hold off.
    unseen_hold_s: float = 0.5
    min_span_deg: float = 40.0  # ASSUMED: a report narrower than this does not cover the corridor: no reading (the app's is about 65)
    memory_s: float = 1.5  # ASSUMED: things seen are kept this long, on the pose's frame, for turns
    unseen_scale: float = 0.5  # ASSUMED: moving where the phone does not look: at most this share of the speed
    wait_s: float = 3.0  # a stop longer than this ends the walk "blocked"

    @property
    def reaction_s(self) -> float:
        """From a thing in front of the phone to a robot that stands, with the oldest report the check takes: 1.1 s.
        The report's age (max_age_s) holds the depth picture's time on the phone and the time since it came."""
        return self.robot_stop_s + self.report_s + self.max_age_s + self.link_s + self.tick_s

    @property
    def stop_needed_m(self) -> float:
        """The shortest stop distance that holds at top speed: 0.3 m/s x 1.1 s + 0.10 m = 0.43 m."""
        return self.top_speed * self.reaction_s + self.noise_m

    def check(self) -> None:
        if self.stop_m < self.stop_needed_m:
            raise ValueError(f"stop_m {self.stop_m} m is less than {self.stop_needed_m:.3f} m: at {self.top_speed} m/s the robot would not stand in time")
        if not 0 < self.stop_m < self.slow_m:
            raise ValueError("need 0 < stop_m < slow_m")
        if not 0.0 <= self.us_stop_m <= 2.0:
            raise ValueError("us_stop_m must be 0 to 2 m")
        if not 0.0 <= self.unseen_hold_s <= 2.0:
            raise ValueError("unseen_hold_s must be 0 to 2 s")


@dataclass(frozen=True)
class Verdict:
    """What the check says for one command."""

    scale: float  # multiply the command by this: 0 stands still, 1 full speed
    why: str | None  # words for the page when it slows or stops
    clear_m: float | None  # metres the grown body can go along the command before it touches something seen; None: farther than it looks
    stop_m: float  # in force now (doubled with a person in the way)
    slow_m: float
    person: bool  # a person is in the way
    us_m: float | None  # the ultrasound's fresh reading, if any
    seen: bool  # a fresh, trusted report was there
    sectors: list[dict] = field(default_factory=list)  # the fan for the pages: phone frame, left positive

    @property
    def stopped(self) -> bool:
        return self.scale == 0.0


def _rotate(x: float, y: float, a: float) -> tuple[float, float]:
    c, s = math.cos(a), math.sin(a)
    return c * x - s * y, s * x + c * y


class Guard:
    """The corridor check. One per walk (it remembers what it saw for turns), or one for the pages.

    latch: a walk's guard. Once it stops the robot for a thing seen nearer than stop_m, it keeps it stopped, and
    the walk ends "blocked" after front_wait_s: a thing that near can drop out of the phone's view (low, under
    the view's lower edge) while the sector behind it reads the floor beyond as clear. A new walk is a new
    guard. The pages' and teleop's guard does not latch."""

    def __init__(self, rules: GuardRules = GuardRules(), mount: PhoneMount = PhoneMount(), *, require: bool = True, latch: bool = False):
        rules.check()
        self.rules, self.mount = rules, mount
        self.require = require  # True: no reading stops the robot; False: a source with no depth (the bench's odometry) walks as before
        self.latch = latch
        self._memory: list[tuple[float, float, float]] = []  # (x, y, when) on the pose source's frame
        self._remembered_at: float | None = None  # the sample whose report is in the memory: each report once
        self._sector_clear: dict[tuple[float, float], tuple[float, float, str, float]] = {}  # (b, hw) -> (r, at, frame, yaw)
        self.latched: str | None = None  # why a walk's guard holds the robot still for good
        self.last: Verdict | None = None

    # --- what the phone sees ---------------------------------------------

    def _fresh(self, sample: PoseSample | None, now: float):
        """The report to use, or None, with words for why not."""
        if sample is None:
            return None, "no pose from the phone"
        ahead = getattr(sample, "ahead", None)
        at, ok = _view(sample)
        if ahead is not None:
            age = ahead.age + max(0.0, now - at)
            if not ahead.ok:
                return None, {"tracking": "the phone's tracking is not normal", "no_depth": "the phone has no depth picture",
                              "covered": "the phone's camera is covered", "tilted": "the phone looks at the floor (tilted)"}.get(ahead.why, "the phone says its report cannot be trusted")  # fmt: skip
            if not ok:
                return None, "the phone's tracking is not normal"
            if age > self.rules.max_age_s:
                return None, f"the report ahead is {age:.2f} s old"
            if ahead.left_deg - ahead.right_deg < self.rules.min_span_deg:
                return None, f"the report ahead covers only {ahead.left_deg - ahead.right_deg:.0f}°, not the corridor"
            return ahead, None
        if sample.front_m is not None and ok and now - at <= self.rules.max_age_s:
            return sample.front_m, None  # an old app: one distance straight ahead
        return None, "no reading ahead from the phone"

    def _points(
        self, ahead, pose: Pose2D | None, frame: str, now: float, slow_m: float
    ) -> tuple[list[tuple[float, float]], list[bool], list[tuple[float, float]], list[dict], list[tuple[float, float]]]:
        """Seen points and unseen points in the robot's frame, which seen points are obstacles (to remember),
        the fan (phone frame), and the bearings (robot frame) the phone sees.

        A sector the phone does not see (too few trusted pixels: a dark or glass thing, or open space past
        range) may hold a thing at the phone's near limit: its points go in at near_m as unseen points, so
        motion whose path crosses them stops without latching. A non-centre sector last seen clear past
        slow_m keeps its reading for unseen_hold_s (while the frame and heading hold) so a flickering far
        edge sector does not stop the walk. Straight ahead is never held. A distance of 0 (or less) is
        taken as 1 cm: inside the body, never "clear"."""
        m = self.mount
        points: list[tuple[float, float]] = []
        things: list[bool] = []
        unseen_points: list[tuple[float, float]] = []
        fan: list[dict] = []
        seen: list[tuple[float, float]] = []

        def to_robot(r: float, b: float) -> tuple[float, float]:
            r = max(r, 0.01)
            px, py = _rotate(r * math.cos(b), r * math.sin(b), m.look_yaw)
            return m.forward_m + px, m.left_m + py

        def add_seen(r: float, b: float, thing: bool) -> None:
            points.append(to_robot(r, b))
            things.append(thing)

        if isinstance(ahead, float):  # "front" only: a corridor as wide as the old one (0.6 m) at that distance
            ahead = max(ahead, 0.01)
            for side in (-0.3, 0.0, 0.3):
                add_seen(math.hypot(ahead, side), math.atan2(side, ahead), True)
            half = math.atan2(0.3, max(ahead, 0.3))
            seen.append((m.look_yaw - half, m.look_yaw + half))
            fan.append({"b": 0.0, "hw": half, "r": round(ahead, 2), "obstacle": True})
            return points, things, unseen_points, fan, seen
        hw = ahead.half_width
        for b, d, s, c in zip(ahead.bearings(), ahead.d, ahead.seen, ahead.c):
            lo, hi = m.look_yaw + b - hw, m.look_yaw + b + hw
            centre = lo <= 0.0 <= hi
            key = (round(b, 4), round(hw, 4))
            if c < self.rules.min_confidence or s <= 0:
                held = self._sector_clear.get(key)
                if not centre and held is not None and self.rules.unseen_hold_s > 0 and pose is not None:
                    hr, hat, hframe, hyaw = held
                    dt = now - hat
                    dyaw = abs(math.atan2(math.sin(pose.yaw - hyaw), math.cos(pose.yaw - hyaw)))
                    if hframe == frame and 0.0 <= dt <= self.rules.unseen_hold_s and dyaw <= 2.5 * hw:
                        eff_r = max(hr - self.rules.top_speed * dt, self.rules.near_m)
                        seen.append((lo, hi))
                        fan.append({"b": round(b, 4), "hw": round(hw, 4), "r": round(max(eff_r, 0.01), 2), "obstacle": False})
                        for e in (-hw, 0.0, hw):
                            add_seen(eff_r, b + e, False)
                        continue
                self._sector_clear.pop(key, None)
                fan.append({"b": round(b, 4), "hw": round(hw, 4), "r": None, "obstacle": False})
                for e in (-hw, 0.0, hw):
                    unseen_points.append(to_robot(self.rules.near_m, b + e))  # not seen: perhaps a thing at the near limit; not remembered
                continue
            seen.append((lo, hi))
            r = d if d is not None else s  # nothing in it: clear as far as it is seen
            rx, ry = to_robot(r, b)
            if not centre and pose is not None and self.gap(rx, ry) >= slow_m:
                self._sector_clear[key] = (r, now, frame, pose.yaw)
            else:
                self._sector_clear.pop(key, None)
            fan.append({"b": round(b, 4), "hw": round(hw, 4), "r": round(max(r, 0.01), 2), "obstacle": d is not None})
            for e in (-hw, 0.0, hw):
                add_seen(r, b + e, d is not None)
        return points, things, unseen_points, fan, seen

    def _remember(self, points: list[tuple[float, float]], obstacles: list[bool], pose: Pose2D, now: float) -> None:
        """Keep the things of a report on the pose's frame. The caller gives each report once."""
        keep = now - self.rules.memory_s
        self._memory = [p for p in self._memory if p[2] >= keep]
        for (x, y), hit in zip(points, obstacles):
            if hit:
                wx, wy = _rotate(x, y, pose.yaw)
                self._memory.append((pose.x + wx, pose.y + wy, now))
        del self._memory[:-600]

    def _recalled(self, pose: Pose2D, seen: list[tuple[float, float]]) -> list[tuple[float, float]]:
        """Things seen before, in the robot's frame now, but only where the phone does not look now: what it sees
        now wins."""
        m, out = self.mount, []
        for wx, wy, _ in self._memory:
            x, y = _rotate(wx - pose.x, wy - pose.y, -pose.yaw)
            b = math.atan2(y - m.left_m, x - m.forward_m)
            if not any(lo - 1e-3 <= b <= hi + 1e-3 for lo, hi in seen):
                out.append((x, y))
        return out

    def gap(self, x: float, y: float) -> float:
        """Metres from a point (robot frame) to the body grown by the margin; 0 inside."""
        r = self.rules
        dx = max(0.0, abs(x) - (r.length_m / 2 + r.margin_m))
        dy = max(0.0, abs(y) - (r.width_m / 2 + r.margin_m))
        return math.hypot(dx, dy)

    # --- the sweep ------------------------------------------------------

    def clear_along(self, vx: float, vy: float, w: float, points: list[tuple[float, float]], reach: float) -> float | None:
        """Metres the body grown by the margin can go along (vx, vy, w) before a point is inside it, counted as the
        farthest a corner moves. None: no point within `reach`. A point already inside counts only when the
        motion goes toward it."""
        r = self.rules
        hx, hy = r.length_m / 2 + r.margin_m, r.width_m / 2 + r.margin_m
        corners = [(hx, hy), (hx, -hy), (-hx, hy), (-hx, -hy)]
        speed = max(math.hypot(vx - w * cy, vy + w * cx) for cx, cy in corners)
        if speed < 1e-6 or not points:
            return None
        for px, py in points:
            if abs(px) <= hx and abs(py) <= hy:
                # Inside already: how the body moves at that point. Toward it, or turning: a hit now.
                mx, my = vx - w * py, vy + w * px
                if mx * px + my * py > 0 or (abs(vx) < 1e-6 and abs(vy) < 1e-6):
                    return 0.0
        dt = 0.02 / speed  # each step moves a corner at most 2 cm
        x = y = a = 0.0
        travel = 0.0
        inside = {i for i, (px, py) in enumerate(points) if abs(px) <= hx and abs(py) <= hy}
        while travel < reach:
            dx, dy = _rotate(vx * dt, vy * dt, a + w * dt / 2)
            x, y, a = x + dx, y + dy, a + w * dt
            travel += speed * dt
            for i, (px, py) in enumerate(points):
                if i in inside:
                    continue
                bx, by = _rotate(px - x, py - y, -a)
                if abs(bx) <= hx and abs(by) <= hy:
                    return travel
        return None

    # --- the check ------------------------------------------------------

    def check(self, vx: float, vy: float, w: float, sample: PoseSample | None, now: float, *,
              us: tuple[float, float] | None = None, people: list[tuple[float, float]] | None = None) -> Verdict:  # fmt: skip
        """The verdict for one command. us: (metres, when) of the front ultrasound. people: (bearing in the robot's frame, when)."""
        r = self.rules
        moving = abs(vx) > 1e-6 or abs(vy) > 1e-6 or abs(w) > 1e-6
        way = math.atan2(vy, vx) if math.hypot(vx, vy) > 1e-6 else 0.0
        person = any(now - at <= r.person_s and abs(math.atan2(math.sin(b - way), math.cos(b - way))) <= math.radians(r.person_cone_deg)
                     for b, at in (people or []))  # fmt: skip
        k = r.person_factor if person else 1.0
        stop_m, slow_m = r.stop_m * k, r.slow_m * k
        us_m = None
        if us is not None and now - us[1] <= r.us_max_age_s and r.us_range_m[0] <= us[0] <= r.us_range_m[1]:
            us_m = us[0]

        def verdict(scale, why, clear=None, seen=True, fan=()):
            v = Verdict(scale, why, clear, stop_m, slow_m, person, us_m, seen, list(fan))
            self.last = v
            return v

        m = self.mount

        def colour(fan: list[dict]) -> list[dict]:
            for f in fan:  # coloured by how near the thing is to the body, as the stop and slow distances count
                if f["r"] is None:
                    f["colour"] = "grey"
                    continue
                px, py = _rotate(f["r"] * math.cos(f["b"]), f["r"] * math.sin(f["b"]), m.look_yaw)
                g = self.gap(m.forward_m + px, m.left_m + py)
                f["colour"] = "red" if g < stop_m else "amber" if g < slow_m else "green"
            return fan

        ahead, why_not = self._fresh(sample, now)
        unseen_points: list[tuple[float, float]] = []
        if ahead is not None:
            pose = sample.pose if sample is not None else None
            frame = sample.frame if sample is not None else ""
            ahead_points, things, unseen_points, fan, seen_spans = self._points(ahead, pose, frame, now, slow_m)
            if not isinstance(ahead, float) and not any(lo <= 0.0 <= hi for lo, hi in seen_spans):
                ahead, why_not = None, "the phone does not see straight ahead"  # whatever else it sees
            elif not isinstance(ahead, float) and _view(sample)[0] != self._remembered_at:
                self._remembered_at = _view(sample)[0]
                self._remember(ahead_points, things, sample.pose, now)
        if ahead is None:
            if self.require:
                return verdict(0.0, f"stop: {why_not}", seen=False, fan=colour(fan) if why_not == "the phone does not see straight ahead" else ())
            ahead_points, unseen_points, fan, seen_spans = [], [], [], []
        seen_points = ahead_points + (self._recalled(sample.pose, seen_spans) if sample is not None else [])
        colour(fan)

        # The ultrasound: a second stop, whatever the phone says. Backing straight away from it is let through.
        if us_m is not None and r.us_stop_m > 0 and us_m < r.us_stop_m and moving and not (vx < 0 and abs(vy) < 1e-6 and abs(w) < 1e-6):
            return verdict(0.0, f"stop: the ultrasound reads {us_m:.2f} m", seen=ahead is not None, fan=fan)
        if not moving:
            return verdict(1.0, None, seen=ahead is not None, fan=fan)
        if self.latched is not None:
            return verdict(0.0, self.latched, seen=ahead is not None, fan=fan)

        clear_seen = self.clear_along(vx, vy, w, seen_points, slow_m + 0.05)
        clear_unseen = self.clear_along(vx, vy, w, unseen_points, slow_m + 0.05)
        clear = min((c for c in (clear_seen, clear_unseen) if c is not None), default=None)
        scale, why = 1.0, None
        what = "a person" if person else "something"
        if clear_seen is not None and clear_seen < stop_m:
            scale, why = 0.0, f"stop: {what} {clear_seen:.2f} m ahead along the way"
            if self.latch:
                self.latched = f"stop: {what} was {clear_seen:.2f} m ahead along the way; a thing that near can leave the phone's view, so the walk does not go on by itself"
        elif clear_unseen is not None and clear_unseen < stop_m:
            # A stop that comes only from unseen sectors does not latch: a flickering edge sector clears when it reads again;
            # one that stays unseen holds the robot still until wait_s ends the walk "blocked".
            scale, why = 0.0, "stop: a sector ahead along the way is not seen"
        elif clear is not None and clear < slow_m:
            scale = max(r.min_scale, (clear - stop_m) / (slow_m - stop_m))
            why = f"slow: {what} {clear:.2f} m ahead along the way"
        # Moving where the phone does not look (sideways, backwards): slower. A turn on the spot too: the body's
        # corners sweep the sides, which the phone does not see.
        if ahead is not None and scale > r.unseen_scale:
            if math.hypot(vx, vy) > 1e-6:
                heading = math.atan2(vy, vx)
                if not any(lo <= heading <= hi for lo, hi in seen_spans):
                    scale, why = r.unseen_scale, why or "slow: the phone does not see that way"
            else:
                scale, why = r.unseen_scale, why or "slow: the phone does not see the sides in a turn"
        return verdict(scale, why, clear, fan=fan)
