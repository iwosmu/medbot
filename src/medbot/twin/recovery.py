"""Simulated link-loss & walk-back-in-legs inside Twin (issues #11, #14).

Pure and clockless: models onboard/medbot_watchdog.py's slow walk-back in 1 m
legs with 5 s listens so the operator can visualize and test link loss inside
/panel's 3D space (both from RSSI dropping below -88 dBm and from an explicit
"Cut link" button).

Off by default (`enabled=False`) so Twin keeps its exact CONTRACT behaviour
until switched on in the panel. Never imports drive, lite3, sockets or time.
"""

from __future__ import annotations

import collections
import math

from . import params
from .body import Pose, wrap

RECORD_S = 10.0  # last 10 s of movement remembered
RECORD_STEP_S = 0.1  # 10 Hz breadcrumb sampling
REST_CLEAR_S = 5.0  # 5 s standing with link up clears old record
PAUSE_S = 2.0  # silence pause after stop before walking back
BACK_MPS = 0.15  # slow walk-back speed (matches feat/11-walk-back-legs)
BACK_YAW = 0.5  # rad/s
LEG_M = 1.0  # 1 m per walk-back leg
LISTEN_S = 5.0  # 5 s stand-and-listen after each leg
PROBE_MPS = 0.30  # "look for connection" cap
PROBE_S = (1.0, 10.0)


class RecoverySim:
    """Watchdog-like walk-back-in-legs state machine in simulated time."""

    def __init__(self, enabled: bool = False):
        self.enabled = enabled
        self.cut = False  # manual link-cut toggle in the simulation UI
        self.state = "drive"  # drive | pause | back | listen | wait | probe
        self.leg = 0
        self.countdown_s = 0.0
        self.reason = ""
        self._record: collections.deque[tuple[float, float, float]] = collections.deque(maxlen=int(round(RECORD_S / RECORD_STEP_S)))
        self._sample_accum = 0.0
        self._stood_s = 0.0
        self._timer_s = 0.0
        self._leg_walked = 0.0
        self._probe_vel: tuple[float, float] = (0.0, 0.0)
        self._probe_left = 0.0
        self._probe_lost = False
        self._dirty = False
        self._emit_tick = 0

    def holds_motion(self) -> bool:
        """True when recovery owns the robot's motion (or holds it in wait)."""
        return self.state != "drive"

    def configure(self, twin, *, walk_back: bool | None = None, cut: bool | None = None) -> dict:
        if walk_back is not None:
            self.enabled = bool(walk_back)
            if not self.enabled and self.state != "drive":
                self._to_drive(twin, "walk-back switched off")
        if cut is not None:
            new_cut = bool(cut)
            if new_cut != self.cut:
                self.cut = new_cut
                if new_cut:
                    self.enabled = True  # cutting link in UI activates recovery view
                    if self.state == "drive":
                        self._trigger_loss(twin, "simulated link cut")
                else:
                    # Link restored manually
                    if self.state == "pause":
                        self._to_drive(twin, "link restored before walk back")
                    elif self.state in ("back", "listen"):
                        self._to_wait(twin, f"link restored during {'listen' if self.state == 'listen' else f'leg {self.leg}'}")
                    elif self.state == "probe" and self._probe_lost:
                        self._to_drive(twin, "found the link")
        self._dirty = False
        snap = self.snapshot()
        twin.outbox.append({"t": "recovery"} | snap)
        return snap

    def resume(self, twin) -> dict:
        if self.state != "wait":
            raise ValueError("not waiting for an answer")
        self._to_drive(twin, "operator stayed in teleop")
        self._dirty = False
        snap = self.snapshot()
        twin.outbox.append({"t": "recovery"} | snap)
        return snap

    def probe(self, twin, vx: float, vy: float, seconds: float = 3.0) -> dict:
        if self.state != "wait":
            raise ValueError("not waiting for an answer")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not PROBE_S[0] <= seconds <= PROBE_S[1]:
            raise ValueError("seconds must be between 1 and 10")
        if isinstance(vx, bool) or isinstance(vy, bool) or not isinstance(vx, (int, float)) or not isinstance(vy, (int, float)):
            raise ValueError("vx and vy must be numbers")
        if not (math.isfinite(vx) and math.isfinite(vy)):
            raise ValueError("vx and vy must be finite")
        mag = math.hypot(vx, vy)
        if mag < 1e-6:
            raise ValueError("no direction")
        speed = min(PROBE_MPS, mag)
        self._probe_vel = (vx / mag * speed, vy / mag * speed)
        self._probe_left = float(seconds)
        self._probe_lost = self.cut or round(twin._dbm) <= params.SIGNAL_STOP_DBM
        self.state = "probe"
        self.countdown_s = round(self._probe_left, 1)
        self.reason = "looking for connection"
        twin._say("recovery.state", {"state": "probe", "seconds": round(float(seconds), 1)})
        self._dirty = False
        snap = self.snapshot()
        twin.outbox.append({"t": "recovery"} | snap)
        return snap

    def on_signal_drop(self, twin) -> bool:
        """Called by Twin._step() when RSSI drops <= SIGNAL_STOP_DBM. Returns True if recovery handled it."""
        if not self.enabled or self.state != "drive":
            return False
        self._trigger_loss(twin, "signal lost")
        return True

    def record_step(self, twin, dt: float) -> None:
        """Record robot pose while in DRIVE, clearing after 5 s standing with link up."""
        if self.state != "drive":
            return
        moving = abs(twin.v) > 1e-4 or abs(twin.w) > 1e-4
        linked = not self.cut and round(twin._dbm) > params.SIGNAL_STOP_DBM
        if moving:
            self._stood_s = 0.0
            self._sample_accum += dt
            if self._sample_accum >= RECORD_STEP_S - 1e-9 or not self._record:
                self._sample_accum = 0.0
                self._record.append((twin.pose.x, twin.pose.y, twin.pose.yaw))
        else:
            self._stood_s += dt
            if self._record and self._stood_s >= REST_CLEAR_S and linked:
                self._record.clear()

    def step(self, twin, dt: float) -> bool:
        """Advance recovery one simulated step. Returns True if recovery drove this step."""
        if self.state == "drive":
            return False

        linked = not self.cut and round(twin._dbm) > params.SIGNAL_LINK_REARM_DBM
        if self.state == "pause":
            twin.v = twin.w = 0.0
            twin.mode = "idle"
            if linked:
                self._to_drive(twin, "link returned during pause")
                self._flush(twin)
                return True
            self._timer_s -= dt
            self.countdown_s = round(max(0.0, self._timer_s), 1)
            if self._timer_s <= 1e-9:
                if not self._record:
                    self._to_wait(twin, "no recorded path to walk back")
                else:
                    self.state = "back"
                    self.leg = 1
                    self._leg_walked = 0.0
                    self.countdown_s = 0.0
                    self.reason = "walking back, leg 1"
                    twin._say("recovery.state", {"state": "back", "leg": 1})
                self._dirty = True
            self._flush(twin)
            return True

        if self.state == "listen":
            twin.v = twin.w = 0.0
            twin.mode = "idle"
            if linked:
                self._to_wait(twin, f"link returned while listening after leg {self.leg}")
                self._flush(twin)
                return True
            self._timer_s -= dt
            self.countdown_s = round(max(0.0, self._timer_s), 1)
            if self._timer_s <= 1e-9:
                self.state = "back"
                self.leg += 1
                self._leg_walked = 0.0
                self.countdown_s = 0.0
                self.reason = f"walking back, leg {self.leg}"
                twin._say("recovery.state", {"state": "back", "leg": self.leg})
                self._dirty = True
            self._flush(twin)
            return True

        if self.state == "back":
            if linked:
                self._to_wait(twin, f"link returned in leg {self.leg}")
                self._flush(twin)
                return True
            self._step_back(twin, dt)
            self._flush(twin)
            return True

        if self.state == "wait":
            twin.v = twin.w = 0.0
            twin.mode = "idle"
            return True

        if self.state == "probe":
            if not self._probe_lost and not linked:
                self._probe_lost = True
            elif self._probe_lost and linked:
                self._to_drive(twin, "found the link")
                self._flush(twin)
                return True
            self._step_probe(twin, dt)
            self._flush(twin)
            return True

        return False

    def _trigger_loss(self, twin, why: str) -> None:
        if twin.follower is not None:
            twin.stop("link")
        if twin.explore is not None and twin.explore.active:
            twin.explore.stop(twin, "link lost")
        self.state = "pause"
        self.leg = 0
        self._timer_s = PAUSE_S
        self.countdown_s = round(PAUSE_S, 1)
        self.reason = why
        twin._say("recovery.state", {"state": "pause", "reason": why})
        self._dirty = True
        self._flush(twin)

    def _to_drive(self, twin, why: str) -> None:
        self.state = "drive"
        self.leg = 0
        self.countdown_s = 0.0
        self.reason = why
        twin.v = twin.w = 0.0
        twin.mode = "idle"
        twin._say("recovery.state", {"state": "drive", "reason": why})
        self._dirty = True

    def _to_wait(self, twin, why: str) -> None:
        self.state = "wait"
        self.countdown_s = 0.0
        self.reason = why
        twin.v = twin.w = 0.0
        twin.mode = "idle"
        twin._say("recovery.state", {"state": "wait", "reason": why})
        self._dirty = True

    def _step_back(self, twin, dt: float) -> None:
        step_budget = BACK_MPS * dt
        moved_m = 0.0
        while step_budget > 1e-6 and self._record:
            tx, ty, tyaw = self._record[-1]
            d = math.hypot(tx - twin.pose.x, ty - twin.pose.y)
            if d <= 1e-4:
                self._record.pop()
                continue
            take = min(step_budget, d, max(0.0, LEG_M - self._leg_walked))
            if take <= 1e-6:
                break
            frac = take / d
            nx = twin.pose.x + (tx - twin.pose.x) * frac
            ny = twin.pose.y + (ty - twin.pose.y) * frac
            dyaw = wrap(tyaw - twin.pose.yaw)
            nyaw = wrap(twin.pose.yaw + max(-BACK_YAW * dt, min(BACK_YAW * dt, dyaw)))
            if twin.grid is not None and not twin.may_stand(nx, ny):
                self._to_wait(twin, "walk back blocked by obstacle")
                return
            twin.pose = Pose(nx, ny, nyaw)
            twin.odometer += take
            moved_m += take
            self._leg_walked += take
            step_budget -= take
            if take >= d - 1e-6:
                self._record.pop()
            if self._leg_walked >= LEG_M - 1e-6:
                break
        twin.v = moved_m / dt if dt > 0 else 0.0
        twin.w = 0.0
        twin.mode = "walking" if moved_m > 0 else "idle"
        if not self._record:
            self._to_wait(twin, "walked back all of the record")
            return
        if self._leg_walked >= LEG_M - 1e-6:
            self.state = "listen"
            self._timer_s = LISTEN_S
            self.countdown_s = round(LISTEN_S, 1)
            self.reason = f"listening after leg {self.leg}"
            twin.v = twin.w = 0.0
            twin.mode = "idle"
            twin._say("recovery.state", {"state": "listen", "leg": self.leg})
            self._dirty = True

    def _step_probe(self, twin, dt: float) -> None:
        vx, vy = self._probe_vel
        # Robot-frame (vx forward, vy left) -> world displacement
        c, s = math.cos(twin.pose.yaw), math.sin(twin.pose.yaw)
        wx = (vx * c - vy * s) * dt
        wy = (vx * s + vy * c) * dt
        nx, ny = twin.pose.x + wx, twin.pose.y + wy
        if twin.grid is not None and not twin.may_stand(nx, ny):
            self._trigger_loss(twin, "look for connection blocked")
            return
        twin.pose = Pose(nx, ny, twin.pose.yaw)
        step_d = math.hypot(wx, wy)
        twin.odometer += step_d
        twin.v = step_d / dt if dt > 0 else 0.0
        twin.w = 0.0
        twin.mode = "walking"
        self._sample_accum += dt
        if self._sample_accum >= RECORD_STEP_S - 1e-9:
            self._sample_accum = 0.0
            self._record.append((nx, ny, twin.pose.yaw))
        self._probe_left -= dt
        self.countdown_s = round(max(0.0, self._probe_left), 1)
        if self._probe_left <= 1e-9:
            if self._probe_lost:
                self._trigger_loss(twin, "no link where the robot looked: walking back")
            else:
                self._to_drive(twin, "look finished, link held")

    def _flush(self, twin) -> None:
        self._emit_tick += 1
        if self._dirty or (self.state in ("pause", "back", "listen", "probe") and self._emit_tick % 4 == 0):
            self._dirty = False
            twin.outbox.append({"t": "recovery"} | self.snapshot())

    def snapshot(self) -> dict:
        trail = [[round(x, 2), round(y, 2)] for x, y, _ in list(self._record)[::2]]
        return {
            "enabled": self.enabled,
            "cut": self.cut,
            "state": self.state,
            "leg": self.leg,
            "countdown_s": self.countdown_s,
            "reason": self.reason,
            "record_s": round(len(self._record) * RECORD_STEP_S, 1),
            "trail": trail,
            "source": "sim",
        }
