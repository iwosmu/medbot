"""Poses, the pose-source interface, and the one transform from a source's frame to the map.

A pose source knows where the robot is in ITS OWN frame: the controller's
odometry frame, the phone's ARKit session, or the dead-reckoning guess. None
of them knows the map. The operator says once where the robot stands on the
map; MapAnchor ties that to what the source said at that moment. Everything
that turns a source pose into a map pose goes through MapAnchor.to_map.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


def wrap(angle: float) -> float:
    """An angle in (-pi, pi]."""
    a = math.fmod(angle + math.pi, 2 * math.pi)
    return a + math.pi if a <= 0 else a - math.pi


@dataclass(frozen=True)
class Pose2D:
    """Metres and radians. x forward / y left for a body, x right / y up on the map; yaw turns left."""

    x: float
    y: float
    yaw: float

    def then(self, other: Pose2D) -> Pose2D:
        """This pose, then `other` given in this pose's frame."""
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return Pose2D(self.x + c * other.x - s * other.y, self.y + s * other.x + c * other.y, wrap(self.yaw + other.yaw))

    def inverse(self) -> Pose2D:
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return Pose2D(-(c * self.x + s * self.y), s * self.x - c * self.y, wrap(-self.yaw))

    def distance(self, other: Pose2D) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


@dataclass(frozen=True)
class PoseSample:
    """The newest pose a source has, in the source's own frame.

    at       when it was received: time.monotonic() on this laptop
    ok       False when the source itself says the pose is not to be trusted
             (the phone's tracking is limited). A sample that is not ok does
             not count as fresh.
    quality  the source's own words for its state, when it has any
    frame    the frame's name. When it changes (a new ARKit session) the old
             anchor is void.
    guess_m  None for a measured pose. For a guess (dead reckoning): the
             metres moved since the guess started. Its error grows with it.
    sigma_m  the source's own idea of its position error, when it has one
    front_m  metres to the nearest thing straight ahead, when the source can
             see that (the phone's LiDAR). None: it cannot, or sees nothing.
    ahead    the phone's sectors ahead (phonepose.Ahead), when the source has
             them; nav.guard checks the robot's way with them.
    view_at  when the report ahead came, when it came apart from the pose (the
             odometry gives the pose, the phone the report: nav.odom.OdomWithView).
             None: at `at`.
    view_ok  the phone's tracking for that report (nav.guard). None: `ok`.
    """

    pose: Pose2D
    at: float
    ok: bool = True
    quality: str | None = None
    frame: str = ""
    guess_m: float | None = None
    sigma_m: float | None = None
    front_m: float | None = None
    ahead: object | None = None  # phonepose.Ahead
    view_at: float | None = None
    view_ok: bool | None = None


@runtime_checkable
class PoseSource(Protocol):
    """Anything the follower can walk on. Sources never send to the robot."""

    name: str

    def latest(self) -> PoseSample | None:
        """The newest sample, or None before the first one."""
        ...


@dataclass(frozen=True)
class MapAnchor:
    """Where the robot stood on the map when the source said `source`.

    The operator gives `on_map` (x, y, yaw on the floor map). `source` is
    the source's pose at that moment. From then on:

        map pose = on_map  o  source^-1  o  (what the source says now)

    This is right as long as the source's frame does not move against the
    floor. It drifts as the source drifts, and nothing here can see that.
    """

    on_map: Pose2D
    source: Pose2D
    frame: str = ""

    @classmethod
    def at(cls, on_map: Pose2D, sample: PoseSample) -> MapAnchor:
        return cls(on_map, sample.pose, sample.frame)

    def to_map(self, source_pose: Pose2D) -> Pose2D:
        return self.on_map.then(self.source.inverse().then(source_pose))
