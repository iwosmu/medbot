"""Source 2: the iPhone on the robot, as medbot's one phone listener places it on the map.

The phone's datagrams ("medbot phone pose v1", phone/README.md) have ONE
listener and ONE parser in medbot: src/medbot/phonepose.py, on the port of
--phone-pose. That module also places the phone on the map: by itself from
the saved place (a map made from a scan in our app), or by the operator
("The phone is here"). The page shows that position. PlacedPhone hands the
same position to the follower, with the same rules: no position when the
phone is not placed, the place ids differ, or the phone has not found the
saved place; not trusted when the tracking is not "normal"; old after
phonepose.STALE_S. nav has no parser and no socket of its own for the phone.

What stays here is about the phone on the ROBOT: PhoneMount, where the
camera sits against the robot's centre and how a 6-DoF camera pose becomes
x, y, yaw on the floor. And encode(), the writer the stand-in robot uses.

UNVERIFIED: no real phone has been on the robot. Which landscape the mount
is, and its offset, are to be measured (docs/autonomy.md).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from .. import phonepose
from .pose import MapAnchor, Pose2D, PoseSample

PORT = phonepose.DEFAULT_PORT


def encode(seq: int, session: str, ts: float, p, q, track: str = "normal", map_state: str = "none", wall: float = 0.0, front=..., place=None,
           ahead: dict | None = None) -> bytes:  # fmt: skip
    """A v1 pose datagram. For the stand-in robot and tests. `front`: metres, None for null, left out by default. `place`: the saved place's id.
    `ahead`: the sectors ahead as the app sends them (phone/README.md), left out by default."""
    m = {"v": 1, "t": "pose", "seq": seq, "session": session, "ts": ts, "wall": wall, "p": list(p), "q": list(q), "track": track, "map": map_state}
    if front is not ...:
        m["front"] = front
    if place is not None:
        m["place"] = place
    if ahead is not None:
        m["ahead"] = ahead
    return json.dumps(m, separators=(",", ":")).encode()


def rotate(q, v):
    """v turned by the unit quaternion q = (x, y, z, w)."""
    x, y, z, w = q
    vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + y * tz - z * ty, vy + w * ty + z * tx - x * tz, vz + w * tz + x * ty - y * tx)


@dataclass(frozen=True)
class PhoneMount:
    """How the phone sits on the robot, and how its pose becomes x, y, yaw on the floor.

    The floor frame of a session: X = ARKit x, Y = -ARKit z, height = ARKit
    y. (ARKit's frame is right-handed with y up, so this one is right-handed
    with z up, and yaw turns left as on the map.)

    The heading is where the camera looks, projected on the floor. ARKit's
    camera looks along its own -z axis. So a phone that looks forward, level
    or tilted up or down, gives the robot's heading, and the landscape side
    does not matter. When the camera looks more than `max_tilt` away from
    level, its floor direction is too weak: the sample is marked not ok.

    forward_m, left_m   where the camera is from the robot's centre, in the
                        robot's frame, metres
    look_yaw            where the camera looks against the robot's forward,
                        radians, left positive. 0: straight ahead.
    max_tilt            radians
    """

    forward_m: float = 0.0
    left_m: float = 0.0
    look_yaw: float = 0.0
    max_tilt: float = math.radians(60)

    def __post_init__(self) -> None:
        if not all(math.isfinite(v) for v in (self.forward_m, self.left_m, self.look_yaw, self.max_tilt)):
            raise ValueError("a phone mount needs finite numbers")  # NaN would put every point nowhere: full speed

    def floor_pose(self, p, q) -> tuple[Pose2D, bool]:
        """The ROBOT's centre and heading in the session's floor frame, and whether the heading can be trusted."""
        fx, fy, fz = rotate(q, (0.0, 0.0, -1.0))  # where the camera looks, in ARKit's world
        level = math.hypot(fx, fz)
        ok = level >= math.cos(self.max_tilt)
        camera_yaw = math.atan2(-fz, fx) if level > 1e-6 else 0.0
        camera = Pose2D(p[0], -p[2], camera_yaw)
        # robot centre -> camera is Pose2D(forward, left, look_yaw) in the robot's frame
        return camera.then(Pose2D(self.forward_m, self.left_m, self.look_yaw).inverse()), ok

    def height(self, p) -> float:
        return p[1]


# Why there is no position, for the follower's reason (phonepose.WHY_...).
NOT_PLACED = {
    phonepose.WHY_NO_MAP_PLACE: 'the phone is not placed on the map: press "The phone is here"',
    phonepose.WHY_NOT_FOUND: "the phone has not found the saved place yet (Load saved place in the app)",
    phonepose.WHY_NO_SAVED_PLACE: 'the map was scanned without a saved place: press "The phone is here"',
    phonepose.WHY_OTHER_PLACE: "the phone is in another saved place than this map",
    phonepose.WHY_BAD_FRAME: "the map's place frame cannot be used",
}


class PlacedPhone:
    """The robot's pose on the MAP, from the phone as phonepose places it. A PoseSource.

    Its frame is the map, so the follower's anchor is the identity (anchor()).
    The frame's name says who placed it and how: when the operator places the
    phone again mid-walk, the name changes and the follower stops.
    """

    name = "phone, placed on the map"
    max_age_s = phonepose.STALE_S  # the page's rule for an old position

    def __init__(self, phone: phonepose.PhonePose, mount: PhoneMount = PhoneMount()):
        self.phone, self.mount = phone, mount
        self.why_not: str | None = "no pose from the phone yet"  # why latest() has nothing, in words

    def latest(self) -> PoseSample | None:
        tracker = self.phone.tracker
        pose = tracker.pose
        if pose is None or tracker.at is None:
            self.why_not = "no pose from the phone yet"
            return None
        alignment, source, why = tracker.placed()
        if alignment is None:
            self.why_not = NOT_PLACED.get(why, why or "the phone is not placed on the map")
            if why == phonepose.WHY_BAD_FRAME and tracker.place is not None and tracker.place.problem:
                self.why_not += f" ({tracker.place.problem})"
            return None
        self.why_not = None
        robot, level = self.mount.floor_pose(pose.p, pose.q)  # in the phone's floor frame (ARKit x, -z)
        x, y, yaw = alignment.apply((robot.x, robot.y, robot.yaw))
        ok = pose.track == "normal" and level
        quality = pose.track if level else pose.track + ", camera not level"
        frame = f"map, placed by {source} ({alignment.theta:.6f}, {alignment.tx:.4f}, {alignment.ty:.4f})"
        return PoseSample(Pose2D(x, y, yaw), tracker.at, ok=ok, quality=quality, frame=frame, front_m=pose.front, ahead=pose.ahead)

    def anchor(self) -> MapAnchor | None:
        """The identity anchor for the frame in use now, or None when the phone is not placed (why_not says why)."""
        sample = self.latest()
        return None if sample is None else MapAnchor(Pose2D(0.0, 0.0, 0.0), Pose2D(0.0, 0.0, 0.0), sample.frame)
