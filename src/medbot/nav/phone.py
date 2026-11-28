"""Source 2: an iPhone on the robot, sending its ARKit pose.

Wire format "medbot phone pose v1" (fixed by the coordinator; the phone app
is built in another worktree). One UDP datagram is one UTF-8 JSON object,
30 a second by default, to port 47800:

    {"v":1,"t":"pose","seq":0,"session":"<uuid>","ts":1.5,"wall":1.7e9,
     "p":[x,y,z],"q":[qx,qy,qz,qw],
     "track":"normal" | "limited:<why>" | "not_available",
     "map":"none" | "relocalized"}

p (metres) and q (unit quaternion) are ARFrame.camera.transform in ARKit's
world frame: right-handed, y up along gravity, origin and heading where the
session started. One optional key: "front", metres to the nearest obstacle
ahead from the phone's LiDAR, or null. Unknown keys are ignored. Another "v" or "t" is dropped.
A new "session" is a new origin: the frame's name changes with it, so an
old MapAnchor no longer applies. "hello" messages are kept for display.

Phone-on-robot specifics are all in PhoneMount: where the phone sits against
the robot's centre, which way it looks, and how a 6-DoF camera pose becomes
x, y, yaw on the floor.

UNVERIFIED: no datagram from a real phone had been seen when this was
written. To check with a capture (scripts/capture-phone-pose.py, then
python -m medbot.nav.track): that the axes are as ARKit documents them for
a phone in landscape, and which landscape the mount is.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass

from .pose import Pose2D, PoseSample

PORT = 47800


@dataclass(frozen=True)
class PhonePose:
    seq: int
    session: str
    ts: float
    p: tuple[float, float, float]
    q: tuple[float, float, float, float]  # qx, qy, qz, qw
    track: str
    map: str
    at: float  # receive time, time.monotonic()
    front: float | None = None  # metres to the nearest thing ahead, when the phone says


def _numbers(v, n: int) -> tuple | None:
    if isinstance(v, list) and len(v) == n and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v):
        return tuple(float(x) for x in v)
    return None


# A pose is about 300 bytes; anything far larger is not ours. A seq above this would make every later pose "late".
MAX_DATAGRAM = 4096
MAX_SEQ = 2**53


def _small_int(text: str) -> int:
    if len(text) > 20:  # a float cannot hold it: float() and isfinite() would raise OverflowError
        raise ValueError("integer too long")
    return int(text)


def decode(data: bytes, at: float | None = None) -> PhonePose | dict | None:
    """A pose, a "hello" (as its dict), or None for anything else."""
    if len(data) > MAX_DATAGRAM:
        return None
    try:
        m = json.loads(data.decode("utf-8"), parse_int=_small_int)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(m, dict) or m.get("v") != 1 or isinstance(m.get("v"), bool):
        return None
    if m.get("t") == "hello":
        return m
    if m.get("t") != "pose":
        return None
    p, q = _numbers(m.get("p"), 3), _numbers(m.get("q"), 4)
    seq, session, ts = m.get("seq"), m.get("session"), m.get("ts")
    if p is None or q is None or not isinstance(seq, int) or isinstance(seq, bool) or not 0 <= seq <= MAX_SEQ or not isinstance(session, str) or not session:
        return None
    if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not isinstance(m.get("track"), str):
        return None
    norm = math.sqrt(sum(c * c for c in q))
    if abs(norm - 1.0) > 0.01:
        return None  # not a rotation
    q = tuple(c / norm for c in q)
    front = m.get("front")
    if not isinstance(front, (int, float)) or isinstance(front, bool) or not math.isfinite(front) or front < 0:
        front = None  # null, missing or nonsense: no reading
    return PhonePose(seq, session, float(ts), p, q, m["track"], str(m.get("map", "none")), time.monotonic() if at is None else at, front)


def encode(seq: int, session: str, ts: float, p, q, track: str = "normal", map_state: str = "none", wall: float = 0.0, front=...) -> bytes:
    """A v1 pose datagram. For the stand-in robot and tests. `front`: metres, None for null, left out by default."""
    m = {"v": 1, "t": "pose", "seq": seq, "session": session, "ts": ts, "wall": wall, "p": list(p), "q": list(q), "track": track, "map": map_state}
    if front is not ...:
        m["front"] = front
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


class PhoneListener(asyncio.DatagramProtocol):
    """Keeps the newest phone pose. A PoseSource. Listens only."""

    name = "phone ARKit"

    def __init__(self, mount: PhoneMount = PhoneMount(), *, only_from: str | None = None, clock=time.monotonic):
        self.mount = mount
        self.newest: PhonePose | None = None
        self.hello: dict | None = None
        self.received = self.dropped = self.sessions = 0
        self.only_from = only_from
        self._clock = clock
        self._transport: asyncio.DatagramTransport | None = None

    async def start(self, bind: str = "0.0.0.0", port: int = PORT) -> int:  # listen-only; the phone sends from the wifi  # nosec B104
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=(bind, port))
        return self._transport.get_extra_info("sockname")[1]

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def datagram_received(self, data: bytes, addr) -> None:
        if self.only_from is not None and addr[0] != self.only_from:
            self.dropped += 1
            return
        m = decode(data, self._clock())
        if isinstance(m, dict):
            self.hello = m
            return
        if m is None:
            self.dropped += 1
            return
        old = self.newest
        if old is not None and m.session == old.session and m.seq <= old.seq:
            self.dropped += 1  # late or repeated: UDP may reorder
            return
        if old is None or m.session != old.session:
            self.sessions += 1
        self.received += 1
        self.newest = m

    def age(self) -> float | None:
        return None if self.newest is None else self._clock() - self.newest.at

    def latest(self) -> PoseSample | None:
        m = self.newest
        if m is None:
            return None
        pose, level = self.mount.floor_pose(m.p, m.q)
        ok = m.track == "normal" and level
        quality = m.track if level else m.track + ", camera not level"
        return PoseSample(pose, m.at, ok=ok, quality=quality, frame="phone:" + m.session, front_m=m.front)
