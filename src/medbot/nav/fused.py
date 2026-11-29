"""One robot pose on the map: the placed phone, the leg odometry and the IMU, fused (issue #7).

Only with --robot-odom. Without it nothing here is made and every page and walk is as before.

The filter is localize.fusion.PoseFilter, the same EKF on (x, y, yaw) the tag bench uses:
  prediction   the leg odometry between two fresh lines: the step in x and y from the odom
               frame (times --robot-odom-scale), the turn from the IMU's yaw ("iyaw"), or from
               the odometry's own yaw when the IMU said nothing. Not the body speeds (vx, vy,
               wz): the recording of 2026-11-28 showed them non-zero while the robot stood still
               (nav/odom.py), so a sum of them walks a standing robot away. gz is not used: a
               rate read 10 times a second misses turns that the IMU's yaw keeps.
  correction   the phone's placed pose (nav.phone.PlacedPhone), the main absolute source. Its
               weight comes from its tracking: normal is PHONE_SIGMA, limited is LIMITED_TIMES
               weaker; a camera that is not level gives no heading. And a tag fix, when some
               code hands one in (tag()); no live camera feeds tags yet (docs/localisation.md).

The odometry needs no placement for its steps: a step is the same in any frame. A bridge (below)
still needs the odometry placed, fresh and standing: the operator has tied it to the map
("The robot is here" or "From the phone"), and a walk then cross-checks it against the phone.

Which source the pose rests on now ("source"):
  phone     the last phone fix with normal tracking is fresh (phonepose.STALE_S) and was taken.
  odometry  a bridge: the phone is silent, limited or not level, the odometry is fresh, placed
            and standing, and the last good phone fix is at most GAP_S old and GAP_M behind on
            the odometry. A walk goes on BRIDGE_SPEED slower, and ends at the bound.
  none      anything else: no pose a walk may use.

Every number marked ASSUMED is a starting point, not a measurement on Cerber (docs/position.md).
"""

from __future__ import annotations

import math
from dataclasses import replace

from ..localize.fusion import OdomIncrement, OdomNoise, PoseFilter, TagFix, increment_between
from ..phonepose import STALE_S as PHONE_STALE_S
from .phone import PhoneMount, PlacedPhone
from .pose import MapAnchor, Pose2D, PoseSample

GAP_S = 2.0  # ASSUMED: at most this long on the odometry alone since the last good phone fix
GAP_M = 1.0  # ASSUMED: and at most this far (the odometry read 10 to 25 % short on 2026-11-28)
BRIDGE_SPEED = 0.5  # ASSUMED: a walk on a bridge goes at most this share of its speed
PHONE_SIGMA = (0.05, math.radians(3.0))  # ASSUMED: the placed phone with normal tracking, 1 sigma (m, rad)
LIMITED_TIMES = 4.0  # ASSUMED: limited tracking counts this many times less sure (0.20 m, 12 deg)
NOT_LEVEL_YAW = math.pi  # a camera too far up or down says next to nothing about the heading
# ASSUMED: the leg odometry's drift. The legs' starting point of localize/fusion.NOISE, with more per
# metre for the 10 to 25 % it read short against the phone and the ultrasound (2026-11-28).
LEGS = OdomNoise(xy_per_root_m=0.12, yaw_per_root_m=math.radians(2.0), yaw_per_root_rad=math.radians(3.0),
                 xy_per_root_s=0.005, yaw_per_root_s=math.radians(0.1))  # fmt: skip
# ASSUMED: motion no input saw, as time passes. Without it the filter would average every phone fix
# since the start and lag the phone whenever the odometry is not there (stale, lying, no placement).
UNSEEN = OdomNoise(xy_per_root_m=0.0, yaw_per_root_m=0.0, yaw_per_root_rad=0.0, xy_per_root_s=0.05, yaw_per_root_s=math.radians(2.0))
STEP_JUMP_M = 1.5  # a step this long between two lines is no walk (nav/odom.WALK_JUMP_M): not used


class FusedPose:
    """The filter and its inputs. update() takes what came since the last call; every reader calls it."""

    def __init__(self, phone, odom, mount: PhoneMount = PhoneMount(), *, clock=None) -> None:
        self.phone, self.odom = phone, odom  # phonepose.PhonePose or None; nav.odom.RobotOdom
        self.placed = PlacedPhone(phone, mount) if phone is not None else None
        self.clock = clock or odom.clock
        self.filter = PoseFilter(noise={"legs": LEGS, "unseen": UNSEEN})
        self.frame: str | None = None  # the phone's placement the filter was started on
        self.resets = 0
        self._phone_at: float | None = None  # the phone pose taken last (tracker.at)
        self._odom_at: float | None = None  # the odometry line taken last (odom.at)
        self._odom_prev = None  # (line, stand_ups) the next step starts from
        self.good_at: float | None = None  # the last phone fix with normal tracking, level, taken
        self.dead_m = 0.0  # metres on the odometry since then
        self.at: float | None = None  # the newest input the pose holds: a step or a phone fix taken
        self.rejected = 0
        self.why: str | None = "no phone fix yet"

    # --- inputs ------------------------------------------------------------------------

    def update(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        events = []
        o = self.odom
        if o is not None and o.newest is not None and o.at != self._odom_at:
            events.append((o.at, 0))
        t = self.phone.tracker if self.phone is not None else None
        if t is not None and t.pose is not None and t.at is not None and t.at != self._phone_at:
            events.append((t.at, 1))
        for _, kind in sorted(events):  # the older first: the filter's clock goes forward
            if kind == 0:
                self._odometry()
            else:
                self._phone()

    def _odometry(self) -> None:
        o = self.odom
        m, at = o.newest, o.at
        self._odom_at = at
        prev, self._odom_prev = self._odom_prev, ((m, o.stand_ups) if o.standing else None)
        if prev is None or not o.standing:
            return
        p, ups = prev
        if ups != o.stand_ups or (m.st is not None and p.st is not None and m.st < p.st - 1.0):
            return  # a new odom frame: the jump between two frames is not a step
        k = o.scale
        a, b = (k * p.x, k * p.y, p.yaw), (k * m.x, k * m.y, m.yaw)
        inc = increment_between(a, b, at, "legs")
        if math.hypot(inc.dx, inc.dy) >= STEP_JUMP_M:
            return
        if p.iyaw is not None and m.iyaw is not None:
            inc = replace(inc, dyaw=math.atan2(math.sin(m.iyaw - p.iyaw), math.cos(m.iyaw - p.iyaw)))
        self.predict(inc)

    def predict(self, inc: OdomIncrement) -> None:
        if self.filter.ok and self.filter.stamp is not None and inc.stamp < self.filter.stamp:
            inc = replace(inc, stamp=self.filter.stamp)  # a line that came late: its step now, never back in time
        self.filter.predict(inc)
        self.dead_m += math.hypot(inc.dx, inc.dy)
        if self.filter.ok:
            self.at = inc.stamp if self.at is None else max(self.at, inc.stamp)

    def _phone(self) -> None:
        t = self.phone.tracker
        self._phone_at = t.at
        sample = self.placed.latest()
        if sample is None:
            return  # not placed: placed.why_not says why
        pose = t.pose
        if pose.track == "not_available":
            return
        normal = pose.track == "normal"
        level = "not level" not in (sample.quality or "")
        sxy, syaw = PHONE_SIGMA
        if not normal:
            sxy, syaw = sxy * LIMITED_TIMES, syaw * LIMITED_TIMES
        if not level:
            syaw = NOT_LEVEL_YAW
        cov = ((sxy**2, 0.0, 0.0), (0.0, sxy**2, 0.0), (0.0, 0.0, syaw**2))
        x, y, yaw = sample.pose.x, sample.pose.y, sample.pose.yaw
        good = normal and level
        if sample.frame != self.frame or self.filter.lost or not self.filter.ok:
            # A new placement of the phone (or a new session), the filter lost, or no start yet: start
            # again at the phone, only from a good fix. A follower on the old frame stops (the frame's name).
            if not good:
                return
            self.filter.reset(x, y, yaw, sigma_xy=sxy, sigma_yaw=syaw, stamp=t.at)
            self.frame, self.resets, self.at = sample.frame, self.resets + 1, t.at
            self._took(t.at)
            return
        if self.filter.stamp is None or t.at > self.filter.stamp:
            self.filter.predict(OdomIncrement(t.at, 0.0, 0.0, 0.0, "unseen"))  # only the time's noise: UNSEEN
        stamp = t.at if self.filter.stamp is None else max(t.at, self.filter.stamp - self.filter.history_s)
        res = self.filter.update_pose(x, y, yaw, cov, stamp)
        if not res.accepted:
            self.rejected += 1
            self.why = f"the phone's pose was not taken: it {res.reason}"
            return
        self.at = t.at if self.at is None else max(self.at, t.at)
        if good:
            self._took(t.at)
        elif not level:
            self.why = "the phone's camera looks too far up or down to give a heading"

    def _took(self, at: float) -> None:
        self.good_at, self.dead_m, self.why = at, 0.0, None

    def tag(self, fix: TagFix):
        """A tag fix (localize.pose.fix_from_detection), at the time of its picture. Nothing calls it live yet."""
        self.update()
        return self.filter.update_tag(fix)

    # --- out ---------------------------------------------------------------------------

    def state(self, now: float) -> tuple[str, str | None]:
        """("phone" | "odometry" | "none", why not the phone, or why none)."""
        f, o, t = self.filter, self.odom, self.phone.tracker if self.phone is not None else None
        if not f.ok or self.good_at is None:
            return "none", self.why or "no phone fix yet"
        phone_age = None if t is None or t.at is None else now - t.at
        if phone_age is not None and phone_age <= PHONE_STALE_S and self.good_at == t.at:
            return "phone", None
        if phone_age is None or phone_age > PHONE_STALE_S:
            why = "no pose from the phone" if phone_age is None else f"no pose from the phone for {phone_age:.1f} s"
        elif t.pose.track != "normal":
            why = f"the phone's tracking is {t.pose.track}"
        else:
            why = self.why or (self.placed.why_not if self.placed else None) or "the phone's pose cannot be used"
        since = now - self.good_at
        if since > GAP_S:
            return "none", f"{why}; {since:.1f} s since the last good phone fix (the odometry may bridge {GAP_S:.0f} s)"
        if self.dead_m > GAP_M:
            return "none", f"{why}; {self.dead_m:.2f} m on the odometry since the last good phone fix (it may bridge {GAP_M:.1f} m)"
        if o is None or o.state(now) != "fresh" or not o.standing or o.alignment is None:
            return "none", f"{why}; the odometry cannot bridge: " + ((o.why_not(now) if o is not None else None) or "not fresh")
        return "odometry", why

    def snapshot(self, now: float | None = None) -> dict:
        """The "fused" block of /api/pose."""
        now = self.clock() if now is None else now
        self.update(now)
        source, why = self.state(now)
        e = self.filter.estimate(now)
        r = lambda v, k=4: None if v is None else round(v, k)  # noqa: E731
        return {
            "ok": source != "none",
            "source": source,  # phone | odometry | none
            "why": why,  # why not the phone (on a bridge), or why none
            "x": r(e.x) if e.ok else None, "y": r(e.y) if e.ok else None, "yaw": r(e.yaw) if e.ok else None,
            "sigma_xy": r(e.sigma_xy, 3) if e.ok else None,  # metres, 1 sigma, the worst direction
            "sigma_yaw": r(e.sigma_yaw, 4) if e.ok else None,  # radians, 1 sigma
            "since_phone_s": None if self.good_at is None else round(now - self.good_at, 2),
            "dead_m": round(self.dead_m, 2),  # metres on the odometry since the last good phone fix
            "age": None if self.at is None or not e.ok else round(max(0.0, now - self.at), 3),  # since the newest input
            "gap_s": GAP_S, "gap_m": GAP_M, "bridge_speed": BRIDGE_SPEED,
            "rejected": self.rejected, "resets": self.resets,
        }  # fmt: skip


class FusedSource:
    """For the walker (nav): the fused pose as a PoseSource, on the map like PlacedPhone.

    A sample is ok while the source is "phone" or "odometry"; on a bridge it asks for BRIDGE_SPEED
    (PoseSample.speed). Its time is the filter's newest input, so the follower sees it fresh while
    the odometry comes. The phone's depth report rides along only when the phone's own sample is
    ok, as the corridor check takes it today, and its age counts from when the phone sent it.
    The frame's name is the phone's placement and the filter's start: a new one ends a walk.
    """

    name = "the robot's pose: the phone fused with the leg odometry"
    max_age_s = PHONE_STALE_S

    def __init__(self, fused: FusedPose) -> None:
        self.fused = fused
        self.why_not: str | None = "no phone fix yet"

    def latest(self) -> PoseSample | None:
        f = self.fused
        now = f.clock()
        f.update(now)
        source, why = f.state(now)
        e = f.filter.estimate(now)
        if not e.ok or f.frame is None or f.at is None:
            self.why_not = why or "no phone fix yet"
            return None
        self.why_not = why
        phone = f.placed.latest() if f.placed is not None else None
        ahead, front = None, None
        if phone is not None and phone.ok:
            ahead = phone.ahead
            if ahead is not None and f.at > phone.at:
                ahead = replace(ahead, age=ahead.age + (f.at - phone.at))  # the guard adds now - at: the age from the phone's sending
            front = phone.front_m if now - phone.at <= PHONE_STALE_S else None  # the old app's single number: only while the phone pose itself is fresh
        quality = "phone" if source == "phone" else f"odometry since the last phone fix ({why})" if source == "odometry" else why
        return PoseSample(Pose2D(e.x, e.y, e.yaw), f.at, ok=source != "none", quality=quality,
                          frame=f"{f.frame}; fused, start {f.resets}", sigma_m=e.sigma_xy, front_m=front, ahead=ahead,
                          speed=BRIDGE_SPEED if source == "odometry" else 1.0)  # fmt: skip

    def anchor(self) -> MapAnchor | None:
        sample = self.latest()
        return None if sample is None else MapAnchor(Pose2D(0.0, 0.0, 0.0), Pose2D(0.0, 0.0, 0.0), sample.frame)

    def over(self) -> str | None:
        """Why a walk on this pose must stop now (the bridge is over, or there is no pose), else None."""
        f = self.fused
        now = f.clock()
        f.update(now)
        source, why = f.state(now)
        return None if source != "none" else (why or "no fused pose")
