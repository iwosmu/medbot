"""The simulated body: a pose on the floor that turns and walks forward, never faster than the limits.

It is not the robot. It has no legs, no slip and no delay: it goes exactly
where the speeds say. No clock: the caller says how much time passed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import params


@dataclass(frozen=True)
class Pose:
    x: float  # metres, the map's frame
    y: float
    yaw: float  # radians, counter-clockwise from +x, from -pi to pi


def wrap(angle: float) -> float:
    """The same direction, from -pi to pi."""
    return math.atan2(math.sin(angle), math.cos(angle))


def moved(pose: Pose, v: float, w: float, dt: float) -> Pose:
    """Where the body is after dt seconds at v m/s forward and w rad/s: the turn first, then the way.

    More than the limits is cut to the limits, and it never walks backwards:
    what the follower may ask is decided here, not there.
    """
    v = max(0.0, min(params.V_MAX_MPS, v))
    w = max(-params.W_MAX_RADPS, min(params.W_MAX_RADPS, w))
    yaw = wrap(pose.yaw + w * dt)
    return Pose(pose.x + v * dt * math.cos(yaw), pose.y + v * dt * math.sin(yaw), yaw)
