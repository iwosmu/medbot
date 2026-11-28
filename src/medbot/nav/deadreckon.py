"""Source 3: a guess. Where the robot would be if it did exactly what medbot told it.

It adds up the velocities the Driver has in force (teleop's or the
follower's), in real units. Nothing measures anything: the robot's delay,
slip, a wall, a push, a lost datagram are all invisible. So every sample
says it is a guess (`guess_m`, the metres moved since the start) and gives
an error that grows with them. The follower walks on a guess alone only for
a short move (its `guess_limit_m`, default 2 m) and then stops with "lost
pose".

It is the fallback when neither the robot's reports nor the phone are there.
"""

from __future__ import annotations

import math
import time

from ..drive import Driver
from .pose import Pose2D, PoseSample, wrap


class DeadReckoning:
    """A PoseSource. Call latest() often (the follower does, every tick)."""

    name = "dead reckoning (a guess)"

    def __init__(self, driver: Driver, *, error_per_m: float = 0.2, max_step_s: float = 0.2, clock=time.monotonic):
        self.driver = driver
        self.error_per_m = error_per_m  # assumed, not measured on the robot
        self.max_step_s = max_step_s
        self._clock = clock
        self.pose = Pose2D(0.0, 0.0, 0.0)
        self.moved_m = 0.0
        self.turned = 0.0
        self._at = clock()

    def reset(self, pose: Pose2D = Pose2D(0.0, 0.0, 0.0)) -> None:
        self.pose, self.moved_m, self.turned, self._at = pose, 0.0, 0.0, self._clock()

    def latest(self) -> PoseSample:
        now = self._clock()
        # Longer than the dead-man without a look: the robot was stopped meanwhile, do not count that time.
        dt = min(now - self._at, self.max_step_s)
        self._at = now
        sticks = self.driver.applied
        if sticks is not None and dt > 0:
            full = self.driver.link.full_stick
            vx, vy, w = sticks[0] * full.vx, sticks[1] * full.vy, sticks[2] * full.yaw
            mid = self.pose.yaw + 0.5 * w * dt
            c, s = math.cos(mid), math.sin(mid)
            self.pose = Pose2D(self.pose.x + (c * vx - s * vy) * dt, self.pose.y + (s * vx + c * vy) * dt, wrap(self.pose.yaw + w * dt))
            self.moved_m += math.hypot(vx, vy) * dt
            self.turned += abs(w) * dt
        return PoseSample(
            self.pose, now, quality="guess", frame="guess", guess_m=self.moved_m,
            sigma_m=0.05 + self.error_per_m * (self.moved_m + 0.3 * self.turned),
        )
