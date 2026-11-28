"""A robot on a flat floor, to try the watchdog without Cerber.

`Floor` is the robot: it takes body velocities, as the Lite3's controller
does, and keeps a position. `SimRun` puts the real watchdog
(onboard/medbot_watchdog.py) between a laptop and that robot. The laptop
is heard only where there is coverage, so walking out of it loses the link,
and walking back in finds it again. Time is a fake clock: a minute of
walking runs in milliseconds.

This shows the watchdog's logic. It does not show how the real Lite3 walks:
the knobs on `Floor` are guesses until they are measured on the robot.
"""

from __future__ import annotations

import importlib.util
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .lite3 import AUTO_MODE, HEARTBEAT, RELAY_PING, command, simple

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("medbot_watchdog", ROOT / "onboard" / "medbot_watchdog.py")
wd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wd)

STEP_S = 0.02
LAPTOP, CONTROLLER = ("laptop", 1), ("controller", 43893)
STILL = 1e-3  # below this the robot stands


@dataclass
class Floor:
    """A robot on a flat floor. It holds the last speed it was given, like the controller."""

    x: float = 0.0
    y: float = 0.0
    heading: float = 0.0
    lag_s: float = 0.0  # how slowly the real speed follows the asked one
    back_gain: float = 1.0  # the part of a backward speed the robot really does
    yaw_drift: float = 0.0  # rad/s it turns by itself while it moves
    noise: float = 0.0  # spread of each speed, as a part of it
    seed: int = 0

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        self._asked = (0.0, 0.0, 0.0)
        self._real = (0.0, 0.0, 0.0)

    def command(self, vx: float, vy: float, yaw: float) -> None:
        """m/s and rad/s in the robot's own frame, yaw positive to the left."""
        self._asked = (vx, vy, yaw)

    def step(self, dt: float) -> None:
        if self.lag_s > 0:
            k = min(1.0, dt / self.lag_s)
            self._real = tuple(r + (a - r) * k for r, a in zip(self._real, self._asked))
        else:
            self._real = self._asked
        vx, vy, yaw = self._real
        if max(abs(vx), abs(vy), abs(yaw)) < STILL:
            return
        if vx < 0:
            vx *= self.back_gain
        if self.noise:
            vx, vy, yaw = (v * (1 + self._rng.gauss(0, self.noise)) for v in (vx, vy, yaw))
        yaw += self.yaw_drift
        mid = self.heading + yaw * dt / 2  # the same forwards and backwards: an ideal robot retraces exactly
        self.x += (vx * math.cos(mid) - vy * math.sin(mid)) * dt
        self.y += (vx * math.sin(mid) + vy * math.cos(mid)) * dt
        self.heading += yaw * dt


class SimRun:
    """The real watchdog, a Floor, and a laptop that is heard only inside the coverage."""

    def __init__(self, floor: Floor, covered: Callable[[float, float], bool], **watchdog_options):
        self.floor = floor
        self.covered = covered
        self.cut = False  # True: the laptop is gone, wherever the robot is
        self.acked_state: int | None = None  # the state in the last ack that reached the laptop
        self.t = 0.0
        self._steps = 0
        self._beats = 0
        self._axes = {wd.VX: 0.0, wd.VY: 0.0, wd.YAW: 0.0}
        self.dog = wd.Watchdog(None, CONTROLLER, clock=lambda: self.t, sock=self, **{"walk_back": True, **watchdog_options})

    @property
    def linked(self) -> bool:
        return not self.cut and self.covered(self.floor.x, self.floor.y)

    # --- the watchdog's socket ---------------------------------------------------

    def sendto(self, frame: bytes, address) -> None:
        if address == CONTROLLER:
            if len(frame) == wd.VELOCITY.size:
                code, _, _, value = wd.VELOCITY.unpack(frame)
                self._axes[code] = value
                self.floor.command(self._axes[wd.VX], self._axes[wd.VY], -self._axes[wd.YAW])  # the wire's yaw is flipped
        elif self.linked:
            self.acked_state = wd.ACK.unpack(frame)[3] & 0xFF  # the high byte is the leg of a walk back

    def getsockname(self):
        return ("sim", 43990)

    def close(self) -> None:
        pass

    # --- the laptop --------------------------------------------------------------

    def send(self, datagram: bytes) -> None:
        """One datagram from the laptop. It arrives only where there is coverage."""
        if self.linked:
            self.dog.on_datagram(datagram, LAPTOP)

    def drive(self, seconds: float, vx: float = 0.0, vy: float = 0.0, yaw: float = 0.0) -> None:
        """The laptop holds this speed (m/s, rad/s, yaw positive to the left), ten commands a second."""

        def frames() -> list[bytes]:
            self._beats += 1
            return [simple(HEARTBEAT, self._beats), simple(AUTO_MODE), *command(vx, vy, yaw)]

        self._run(seconds, frames, every=5)

    def idle(self, seconds: float) -> None:
        """The laptop sends nothing but its ping, every 0.2 s."""
        self._run(seconds, lambda: [RELAY_PING], every=10)

    def _run(self, seconds: float, frames: Callable[[], list[bytes]], every: int) -> None:
        for i in range(round(seconds / STEP_S)):
            if i % every == 0:
                for datagram in frames():
                    self.send(datagram)
            self._steps += 1
            self.t = self._steps * STEP_S
            self.dog.tick()
            self.floor.step(STEP_S)
