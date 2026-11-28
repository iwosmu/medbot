"""The walk back after a lost link, in the twin: the robot's own watchdog on the twin's clock (issues #11, #14, #32).

This is what /panel's link-loss card and its "Cut link" button run. No step of the walk
back is written here. The twin runs onboard/medbot_watchdog.py, the file that runs on
Cerber (loaded by medbot.onboard, as medbot.sim loads it), with the watchdog's own
defaults, as `--walk-back` starts it. This file only connects it to the twin:

  * The laptop. The twin's follower gives the velocity medbot would send, and so does a turn
    on the spot of the simulated search (it looks round). It reaches the
    watchdog only while the link is up: not cut, and the twin's signal above
    params.SIGNAL_STOP_DBM. In DRIVE it is sent as medbot sends it (heartbeat, auto mode,
    the three axes). Otherwise, and while the twin stands, only medbot's ping goes out.
  * The clock. The watchdog's time is the twin's simulated time, one tick per twin step.
  * The controller. What the watchdog sends to the motion controller moves the twin's
    body: in DRIVE what the follower asked, after a loss the walk back and the look for
    connection. A step to a place where the robot may not stand (Twin.may_stand) is not
    made: the body stops at the wall, and may still turn there. The watchdog cannot see
    walls, so it goes on along its record as it would on Cerber.

A search (twin/search.py, either start) is medbot's mission here: when the link goes, the
watchdog wins. The twin's walk stops, the search pauses, and it goes on or goes back to report
once the person answered and the link is up (search.py says which). A lead to safety
(twin/lead.py) pauses the same way; after a walk back it asks the operator.

Off by default: the twin then walks as docs/panel/CONTRACTS.md §4 says and stops with
"link" by itself. When it is on, the body moves only by what the watchdog passes on. The
panel's Stop is medbot's stop: it reaches the robot only while the link is up, so with
the link cut a walk back goes on, as it would on Cerber.

Only the simulation shows this: the body does exactly what it is asked, with no slip, no
ramp, and the same forwards and backwards. The watchdog divides a backward command by its
BACK_GAIN, measured on Cerber, so on the twin the walk back ends that much short of where
its record began.

With the card's "by leg odometry" (configure(odom=True), off by default) the watchdog also
hears the body's leg odometry, as it hears onboard/odom_bridge.py with --odom-link on Cerber:
the body's true movement, scaled by `odom_scale` and jittered by `odom_noise` (1 and 0 by
default). It then walks back by the measured path and ends where its record began.
"""

from __future__ import annotations

import math
import random

from ..onboard import load_watchdog
from . import params
from .body import Pose, moved, wrap

wd = load_watchdog()  # the twin's own module: its log is redirected below, the other simulations' is not
_sink: list[str] | None = None


def _hear(*parts) -> None:
    """The watchdog's log: routed to whichever Recovery instance is currently calling into wd."""
    if _sink is not None:
        _sink.append(" ".join(str(p) for p in parts))


wd.log = _hear

LAPTOP = "the laptop"  # the watchdog's client; its log names it
CONTROLLER = ("controller", 43893)
JETSON = ("the Jetson", 43992)  # where the simulated leg odometry comes from
NAMES = {wd.DRIVE: "drive", wd.BACK: "back", wd.WAIT: "wait", wd.PROBE: "probe", wd.LISTEN: "listen"}
MOVING = ("pause", "back", "listen", "probe")  # the card's countdown or trail changes: a snapshot every few steps
PROBE_S = (1.0, 10.0)  # the seconds of a look medbot accepts (medbot.drive); the watchdog has its own cap
STILL = 1e-9  # below this a commanded speed is no speed


class _OdomPort:
    """The watchdog's --odom-link socket in the twin: it only needs to exist (nothing is sent on it)."""

    def getsockname(self):
        return JETSON

    def close(self) -> None:
        pass


class NotNow(ValueError):
    """An answer the robot did not ask for, or one that cannot reach it now."""


def _moved(pose: Pose, vx: float, vy: float, w: float, dt: float) -> Pose:
    """Where the body is after dt seconds of a body velocity (m/s forward and left, rad/s to the left).

    The follower's own walk (forward, no sideways, within its limits) is body.moved, the
    twin's walk without the watchdog. Anything else (backwards, sideways) turns about the
    middle of the step, as medbot.sim's Floor does, so a step walked back undoes a step walked.
    """
    if vy == 0.0 and 0.0 <= vx <= params.V_MAX_MPS and abs(w) <= params.W_MAX_RADPS:
        return moved(pose, vx, w, dt)
    mid = pose.yaw + w * dt / 2
    return Pose(pose.x + (vx * math.cos(mid) - vy * math.sin(mid)) * dt, pose.y + (vx * math.sin(mid) + vy * math.cos(mid)) * dt, wrap(pose.yaw + w * dt))


class Recovery:
    """The watchdog between the twin's laptop and the twin's body. `twin.recovery`."""

    odom_scale = 1.0  # the simulated leg odometry's ground per true ground
    odom_noise = 0.0  # m: jitter on each of its readings, one sigma

    def __init__(self, twin):
        self.twin = twin
        self.enabled = False
        self.odom = False  # the watchdog hears the body's leg odometry (--odom-link)
        self._odom_rng = random.Random(0)
        self.cut = False  # the card's "Cut link": the laptop is gone, wherever the robot is
        self.reason = ""
        self.bumped = False  # the last step the watchdog asked for went into a wall
        self.t = 0.0  # the watchdog's clock
        self._new_dog()

    def _new_dog(self) -> None:
        """A watchdog as it starts: standing, nothing recorded."""
        self.t = self.twin.time
        self._axes = {wd.VX: 0.0, wd.VY: 0.0, wd.YAW: 0.0}  # what the controller was told last
        self._beat = 0
        self._linked = self.linked()
        self._shown = ("drive", 0)  # the state the log was told last
        self._steps = 0
        self.bumped = False
        self._heard: list[str] = []
        self._odom_pose = self._odom_seen = None  # the odometry's pose (x, y, yaw), and the body's pose it last followed
        self._odom_seq = 0
        self.dog = wd.Watchdog(None, CONTROLLER, clock=lambda: self.t, sock=self, walk_back=True, odom_sock=_OdomPort() if self.odom else None)

    def _call_dog(self, fn):
        global _sink
        prev, _sink = _sink, self._heard
        try:
            return fn()
        finally:
            _sink = prev

    # --- the watchdog's socket ------------------------------------------------------

    def sendto(self, frame: bytes, address) -> None:
        """To the controller: a velocity changes what the body does. To the laptop: an ack; the twin reads the state itself."""
        if address == CONTROLLER and len(frame) == wd.VELOCITY.size:
            code, _, _, value = wd.VELOCITY.unpack(frame)
            self._axes[code] = value

    def getsockname(self):
        return ("twin", 43990)

    def close(self) -> None:
        pass

    # --- what the twin asks -----------------------------------------------------------

    def linked(self) -> bool:
        """Does the laptop reach the robot? Not when the link is cut, nor where the twin's signal is at the twin's stop or lower."""
        return not self.cut and round(self.twin._dbm) > params.SIGNAL_STOP_DBM

    @property
    def state(self) -> str:
        """drive, pause (lost, before the first leg), back, listen, wait or probe."""
        if self.dog.state == wd.BACK and self.dog.leg == 0:
            return "pause"
        return NAMES[self.dog.state]

    @property
    def leg(self) -> int:
        return self.dog.leg if self.dog.state in (wd.BACK, wd.LISTEN) else 0

    def holds_motion(self) -> bool:
        """The watchdog walks the robot, or holds it until the person answers: the follower may not."""
        return self.enabled and self.dog.state != wd.DRIVE

    def refuses(self) -> str | None:
        """Why a walk cannot start now, or None. "link": medbot hears no ack and does not drive into silence."""
        if self.holds_motion():
            return "recovery"
        if self.enabled and not self.linked():
            return "link"
        return None

    def configure(self, *, walk_back: bool | None = None, cut: bool | None = None, odom: bool | None = None) -> dict:
        """The card's switches and its Cut link button. Cutting the link switches the walk back on.
        `odom`: the watchdog hears the body's leg odometry (--odom-link); a new watchdog, with no record."""
        if odom is not None and bool(odom) != self.odom:
            self.odom = bool(odom)
            if self.enabled:
                self._switch(True)
                self.reason = "walk back by leg odometry switched " + ("on" if self.odom else "off")
            else:
                self._new_dog()
        if walk_back is not None and bool(walk_back) != self.enabled:
            self._switch(bool(walk_back))
        if cut is not None:
            if cut and not self.enabled:
                self._switch(True)  # first, with the link as it was: the cut is then a loss the twin sees
            self.cut = bool(cut)
        if self.enabled:
            self._check_link()
        return self._said(force=True)

    def _switch(self, on: bool) -> None:
        was_moving = self.enabled and any(abs(v) > STILL for v in self._axes.values())
        self.enabled = on
        self._new_dog()  # on: it starts with no record; off: the watchdog left the loop, the body stands
        if was_moving:
            self.twin.v = self.twin.w = 0.0
            self.twin.mode = "idle"
        self.reason = "walk back switched on" if on else "walk back switched off"

    def operator_stop(self) -> None:
        """The panel's Stop is medbot's stop: three zero velocities and manual mode. It reaches the watchdog only over the link."""
        if not self.enabled:
            return
        if self.linked():
            def _send():
                for frame in wd.stop_frames():
                    self.dog.on_datagram(frame, LAPTOP)

            self._call_dog(_send)
            self._said()
        elif self.dog.state != wd.DRIVE:
            self.reason = "Stop did not reach the robot: the link is down"
            self._said(force=True)

    def resume(self) -> dict:
        """The person's answer "stay in teleop"."""
        self._must_answer()
        self._call_dog(lambda: self.dog.on_datagram(wd.RESUME, LAPTOP))
        return self._said(force=True)

    def probe(self, vx: float, vy: float, seconds: float = 3.0) -> dict:
        """The answer "look for connection": m/s forward and left for this long. The watchdog caps the speed and the time."""
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not PROBE_S[0] <= seconds <= PROBE_S[1]:
            raise ValueError("seconds must be between 1 and 10")
        if isinstance(vx, bool) or isinstance(vy, bool) or not isinstance(vx, (int, float)) or not isinstance(vy, (int, float)):
            raise ValueError("vx and vy must be numbers")
        if not (math.isfinite(vx) and math.isfinite(vy)):
            raise ValueError("vx and vy must be finite")
        if math.hypot(vx, vy) < 1e-6:
            raise ValueError("no direction")
        self._must_answer()
        frame = wd.PROBE_CMD.pack(wd.PROBE_MAGIC, float(vx), float(vy), 0.0, float(seconds))
        self._call_dog(lambda: self.dog.on_datagram(frame, LAPTOP))
        if self.dog.state != wd.PROBE:
            raise NotNow("the watchdog refused the look")
        return self._said(force=True)

    def _must_answer(self) -> None:
        if not self.enabled or self.dog.state != wd.WAIT:
            raise NotNow("not waiting for an answer")
        if not self.linked():
            raise NotNow("the link is down: the answer cannot reach the robot")

    # --- one step of the twin ---------------------------------------------------------

    def step(self, dt: float) -> None:
        """The laptop sends, the watchdog ticks, the body does what the controller was told. Only while switched on."""
        twin, dog = self.twin, self.dog
        self._check_link()
        if self.holds_motion() and twin.follower is not None:
            twin.stop("link")  # medbot does not drive while the watchdog walks or waits
        v = w = 0.0
        if twin.follower is not None:
            v, w = twin.follower.command(twin.pose, dt)
        elif twin.spinning:  # the search turns on the spot: no faster than the follower turns, and not past the angle
            w = math.copysign(min(params.W_MAX_RADPS, abs(twin._spin) / dt), twin._spin)
        def _tick_dog():
            if self._linked:
                if dog.state == wd.DRIVE and (twin.follower is not None or w != 0.0 or dog.moving):
                    self._beat += 1
                    frames = wd.drive_frames(self._beat, v, 0.0, -w)  # the wire's yaw is to the right
                else:
                    frames = [wd.PING]
                for frame in frames:
                    dog.on_datagram(frame, LAPTOP)
            self.t += dt
            dog.tick()

        self._call_dog(_tick_dog)
        self._move(dt)
        if self.odom:
            self._call_dog(self._odometry)
        if twin.follower is not None and twin.follower.done(twin.pose):
            twin.stop("arrived")
        self._said()

    def _odometry(self) -> None:
        """The body's leg odometry to the watchdog, as onboard/odom_bridge.py sends it: the body's true
        movement in its own frame, scaled by odom_scale, in an odom frame that starts at its pose."""
        pose = self.twin.pose
        if self._odom_pose is None:
            self._odom_pose = (pose.x, pose.y, pose.yaw)
        else:
            px, py, pyaw = self._odom_seen
            dx, dy, turn = pose.x - px, pose.y - py, wrap(pose.yaw - pyaw)
            mid = pyaw + turn / 2
            bx, by = dx * math.cos(mid) + dy * math.sin(mid), -dx * math.sin(mid) + dy * math.cos(mid)
            ox, oy, oyaw = self._odom_pose
            omid = oyaw + turn / 2
            k = self.odom_scale
            self._odom_pose = (ox + k * (bx * math.cos(omid) - by * math.sin(omid)), oy + k * (bx * math.sin(omid) + by * math.cos(omid)), wrap(oyaw + turn))
        self._odom_seen = (pose.x, pose.y, pose.yaw)
        x, y, yaw = self._odom_pose
        if self.odom_noise:
            x, y = x + self._odom_rng.gauss(0, self.odom_noise), y + self._odom_rng.gauss(0, self.odom_noise)
        self._odom_seq += 1
        self.dog.on_odom(wd.odom_datagram(self._odom_seq, self.t, x, y, yaw), JETSON)

    def _check_link(self) -> None:
        """With no link medbot gives up its walk, and when the link just went its search or lead pauses. The robot hears nothing of that."""
        linked = self.linked()
        twin = self.twin
        if not linked and twin.follower is not None:
            twin.stop("link")  # a search under way pauses there (Twin.stop)
        if linked == self._linked:
            return
        self._linked = linked
        if not linked and twin.search is not None and twin.search.active:
            twin.search.pause("link")  # also when it stood: it looked round, or waited at its report point
        if not linked and twin.lead is not None and twin.lead.active:
            twin.lead.pause("link")  # also when it stood and looked for the person (twin/lead.py)

    def _move(self, dt: float) -> None:
        twin = self.twin
        vx, vy, w = self._axes[wd.VX], self._axes[wd.VY], -self._axes[wd.YAW]
        if max(abs(vx), abs(vy), abs(w)) <= STILL:
            if twin.mode in ("walking", "turning"):
                twin.mode = "idle"
            return
        to = _moved(twin.pose, vx, vy, w, dt)
        if not twin.may_stand(to.x, to.y):
            if not self.bumped:
                twin._say("recovery.bumped", {"x": round(twin.pose.x, 3), "y": round(twin.pose.y, 3), "state": self.state})
            self.bumped = True
            if twin.follower is not None:
                twin.stop("blocked")
            twin.pose = Pose(twin.pose.x, twin.pose.y, to.yaw)  # against the wall it may still turn
            twin.w = w
            twin.mode = "blocked"
            return
        self.bumped = False
        twin.odometer += math.hypot(to.x - twin.pose.x, to.y - twin.pose.y)
        twin.pose = to
        twin.v, twin.w = math.hypot(vx, vy), w
        twin.mode = "walking" if twin.v > 0 else "turning"

    # --- what the panel hears -----------------------------------------------------------

    def _said(self, force: bool = False) -> dict:
        """The watchdog's news: its last log line as the reason, a log line on a new state, a "recovery" message for the tabs."""
        changed = force
        news = [line.removeprefix("STOP: ") for line in self._heard if not line.startswith(("client ", "new client "))]
        self._heard.clear()
        if news:
            self.reason = " · ".join(news)  # e.g. the stop, then what the record holds
            changed = True
        shown = (self.state, self.leg)
        if shown != self._shown:
            self._shown = shown
            self.twin._say("recovery.state", {"state": shown[0], "reason": self.reason} | ({"leg": shown[1]} if shown[1] else {}))
            changed = True
        self._steps += 1
        snap = self.snapshot()
        if changed or (snap["state"] in MOVING and self._steps % 4 == 0):
            self.twin.outbox.append({"t": "recovery"} | snap)
        return snap

    def _countdown(self) -> float:
        dog = self.dog
        if dog.state == wd.BACK and dog.leg == 0:
            left = dog.lost_at + dog.pause_s - self.t
        elif dog.state == wd.LISTEN:
            left = dog.listen_from + dog.listen_s - self.t
        elif dog.state == wd.PROBE:
            left = dog.probe_until - self.t
        else:
            return 0.0
        return round(max(0.0, left), 1)

    def _odom_trail(self) -> list[list[float]] | None:
        """The measured path the watchdog would walk back along, placed from the body: None when it walks by the velocity record."""
        dog = self.dog
        if not self.odom or self._odom_pose is None or len(dog.path) < 2:
            return None
        if dog.state == wd.DRIVE or dog.state == wd.PROBE:
            if dog._path_usable(self.t) is not None:
                return None
        elif dog.back_mode != "odometry":
            return None
        pose = self.twin.pose
        ox, oy, oyaw = self._odom_pose
        c, s = math.cos(pose.yaw - oyaw), math.sin(pose.yaw - oyaw)
        points = [(pose.x, pose.y)]
        for px, py, _, _ in reversed(dog.path):
            dx, dy = px - ox, py - oy
            points.append((pose.x + c * dx - s * dy, pose.y + s * dx + c * dy))
        return [[round(px, 2), round(py, 2)] for px, py in points[::2]]

    def _trail(self) -> list[list[float]]:
        """The watchdog's record as places: from the robot backwards, the way a walk back would take with nothing in the way."""
        by_odometry = self._odom_trail()
        if by_odometry is not None:
            return by_odometry
        pose = self.twin.pose
        x, y, yaw = pose.x, pose.y, pose.yaw
        points = [(x, y)]
        for vx, vy, wire_yaw in reversed(self.dog.record):
            w = -wire_yaw
            mid = yaw - w * wd.RECORD_STEP_S / 2
            x -= (vx * math.cos(mid) - vy * math.sin(mid)) * wd.RECORD_STEP_S
            y -= (vx * math.sin(mid) + vy * math.cos(mid)) * wd.RECORD_STEP_S
            yaw -= w * wd.RECORD_STEP_S
            points.append((x, y))
        if len(points) < 2:
            return []
        return [[round(px, 2), round(py, 2)] for px, py in points[::2]]

    def snapshot(self) -> dict:
        """GET /api/twin/recovery and the "recovery" message."""
        dog = self.dog
        return {
            "enabled": self.enabled,
            "cut": self.cut,
            "linked": self.linked(),
            "state": self.state,
            "leg": self.leg,
            "countdown_s": self._countdown(),
            "reason": self.reason,
            "record_s": round(len(dog.record) * wd.RECORD_STEP_S, 1),
            "trail": self._trail(),
            "bumped": self.bumped,
            "odom": self.odom,
            "back_by": self.dog.back_mode if self.dog.state != wd.DRIVE else None,  # "odometry" or "velocity record"
            # The watchdog's own numbers, for the card's words: never copied into the page or here.
            "watchdog": {
                "back_mps": dog.back_mps, "leg_m": dog.leg_m, "listen_s": dog.listen_s, "pause_s": dog.pause_s,
                "record_max_s": round(dog.record.maxlen * wd.RECORD_STEP_S, 1), "timeout_s": dog.timeout_s,
            },
            "source": "sim",
        }  # fmt: skip
