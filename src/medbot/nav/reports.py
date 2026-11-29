"""Source 1: the robot's own reports.

The Lite3's controller sends UDP datagrams with its state to one address
from its configuration (port 43897). The layout here is from the vendor's
public header, DeepRoboticsLab/Lite3_ROS src/transfer/include/protocol.hpp
(RobotStateReceived), and from how Jetson2Motion.cpp reads it:

  * 12 bytes of header: code, size, cons_code (int32). Code 2305.
  * then struct RobotState. The header file packs the wrapper with
    #pragma pack(4) but defines RobotState itself under default packing. So
    RobotState keeps its 8-byte alignment inside (4 padding bytes after the
    three ints) and starts at offset 12. 220 bytes in all. A test compiles
    the header's text and compares every offset (tests/test_nav_reports.py).
  * rpy is in DEGREES (the vendor divides by 180 and multiplies by pi).
    pos_world is taken as metres, vel_body as m/s.

UNVERIFIED: no datagram from Cerber had been seen when this was written.
Not known: whether the controller's compiler lays the struct out the same
way, the report rate, what the state numbers mean, the yaw's sign and zero,
whether pos_world and yaw share one frame, whether pos_world resets. So the
decoder is strict: exactly 220 bytes, code 2305, finite numbers. Anything
else is counted and ignored. Check it against a capture
(scripts/capture-reports.py) before the robot walks on it.

The vendor's format has no authentication: a datagram that decodes is a
report. So the listener takes reports from one sender only. It binds to
loopback by default; a bind to another address needs `only_from` (the robot,
or the relay), or `subscribe` (then the relay's address is the one sender).
The count of what came (`seen`) keeps at most MAX_SEEN kinds of datagram:
a flood of rubbish cannot grow it.

The listener only listens. With `subscribe` set it also asks medbot's own
relay on the robot for the reports (onboard/medbot_reports.py); that
datagram goes to the relay, never to the controller.
"""

from __future__ import annotations

import asyncio
import ipaddress
import math
import struct
import time
from collections import Counter
from dataclasses import dataclass

from .pose import Pose2D, PoseSample, wrap

PORT = 43897
STATE_CODE, JOINT_CODE, HANDLE_CODE, IMU_CODE = 2305, 2306, 2309, 0x010901
# header | 3 ints, pad | rpy rpy_vel xyz_acc pos_world vel_world vel_body | touch, charging, pad | error, motion |
# battery | task, need_move, zero_flag, pad | ultrasound[2]
STATE = struct.Struct("<3i 3i4x 18d I?3x I i d i??2x 2d")
JOINT = struct.Struct("<3i 12d")
HANDLE = struct.Struct("<3i 6d")
IMU = struct.Struct("<3i I 9f")
if (STATE.size, JOINT.size, HANDLE.size, IMU.size) != (220, 108, 60, 52):  # the vendor's sizes; checked under python -O too
    raise ImportError(f"report layouts do not match the vendor's sizes: {(STATE.size, JOINT.size, HANDLE.size, IMU.size)}")
SUBSCRIBE = b"MBRPsub1"  # the same bytes as in onboard/medbot_reports.py
LOOPBACK = "127.0.0.1"
KNOWN = frozenset({(STATE.size, STATE_CODE), (JOINT.size, JOINT_CODE), (HANDLE.size, HANDLE_CODE), (IMU.size, IMU_CODE)})
MAX_SEEN = 32  # kinds of datagram counted one by one in ReportListener.seen; the rest go under OTHER
OTHER = ("other", None)


@dataclass(frozen=True)
class RobotReport:
    """One state report. Numbers as the robot sent them, yaw turned to radians."""

    x: float  # pos_world, metres
    y: float
    z: float
    roll: float  # radians
    pitch: float
    yaw: float
    vx: float  # vel_body, m/s: forward, left
    vy: float
    yaw_rate: float  # rpy_vel[2], as sent
    battery: float  # percent
    basic_state: int  # meanings not known yet
    gait_state: int
    motion_state: int
    error_state: int
    charging: bool
    at: float  # receive time, time.monotonic()

    @property
    def pose(self) -> Pose2D:
        return Pose2D(self.x, self.y, self.yaw)


def decode(data: bytes, at: float | None = None) -> RobotReport | None:
    """A state report, or None for anything that is not exactly one."""
    if len(data) != STATE.size:
        return None
    v = STATE.unpack(data)
    if v[0] != STATE_CODE:
        return None
    floats = (*v[6:24], v[28])
    if not all(math.isfinite(f) for f in floats):
        return None
    rpy, pos, body = v[6:9], v[15:18], v[21:24]
    if any(abs(a) > 360.0 for a in rpy) or any(abs(p) > 1e5 for p in pos):
        return None  # not angles in degrees, not a position on this planet's floor
    return RobotReport(
        x=pos[0], y=pos[1], z=pos[2],
        roll=math.radians(rpy[0]), pitch=math.radians(rpy[1]), yaw=wrap(math.radians(rpy[2])),
        vx=body[0], vy=body[1], yaw_rate=v[11],
        battery=v[28], basic_state=v[3], gait_state=v[4], motion_state=v[27], error_state=v[26], charging=v[25],
        at=time.monotonic() if at is None else at,
    )  # fmt: skip


def encode(
    pose: Pose2D, *, vel_body=(0.0, 0.0, 0.0), yaw_rate=0.0, battery=100.0, z=0.0,
    basic_state=0, gait_state=0, motion_state=0, size_field=STATE.size - 12, cons_code=1,
) -> bytes:  # fmt: skip
    """A state report as the vendor's header lays it out. For the stand-in robot and tests only."""
    c, s = math.cos(pose.yaw), math.sin(pose.yaw)
    world = (c * vel_body[0] - s * vel_body[1], s * vel_body[0] + c * vel_body[1], 0.0)
    return STATE.pack(
        STATE_CODE, size_field, cons_code, basic_state, gait_state, 0,
        0.0, 0.0, math.degrees(pose.yaw), 0.0, 0.0, yaw_rate, 0.0, 0.0, 9.81,
        pose.x, pose.y, z, *world, *vel_body,
        0, False, 0, motion_state, battery, 0, False, False, 0.0, 0.0,
    )  # fmt: skip


def _ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _loopback(host: str) -> bool:
    return host == "localhost" or (_ip(host) and ipaddress.ip_address(host).is_loopback)


class ReportListener(asyncio.DatagramProtocol):
    """Keeps the newest state report and its age. A PoseSource."""

    name = "robot reports"

    def __init__(self, *, only_from: str | None = None, clock=time.monotonic):
        self.state: RobotReport | None = None
        self.seen: Counter = Counter()  # (bytes, code) -> how many; at most MAX_SEEN keys, then OTHER
        self.ignored = 0
        self.only_from = only_from
        self._clock = clock
        self._transport: asyncio.DatagramTransport | None = None
        self._subscribe: asyncio.Task | None = None

    async def start(self, bind: str = LOOPBACK, port: int = PORT, *, subscribe: tuple[str, int] | None = None) -> int:
        """Open the socket. Returns the port it listens on.

        Loopback by default. Another address (e.g. "0.0.0.0" for the robot on the wifi) needs one sender:
        only_from, or subscribe (then the relay's address is the sender). Raises ValueError without one."""
        if subscribe is not None and self.only_from is None and _ip(subscribe[0]):
            self.only_from = subscribe[0]  # the relay sends the reports: nobody else may
        if not _loopback(bind) and self.only_from is None:
            raise ValueError(f"reports on {bind}: give only_from (the robot's or the relay's address); the reports have no authentication")
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=(bind, port))
        if subscribe is not None:
            self._subscribe = asyncio.create_task(self._ask(subscribe))
        return self._transport.get_extra_info("sockname")[1]

    async def _ask(self, relay: tuple[str, int]) -> None:
        while True:
            self._transport.sendto(SUBSCRIBE, relay)
            await asyncio.sleep(1.0)

    def close(self) -> None:
        if self._subscribe is not None:
            self._subscribe.cancel()
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def datagram_received(self, data: bytes, addr) -> None:
        if self.only_from is not None and addr[0] != self.only_from:
            self.ignored += 1
            return
        code = struct.unpack_from("<i", data)[0] if len(data) >= 4 else None
        kind = (len(data), code)
        # The sender chooses both numbers: a new key only while there is room, else one shared count.
        self.seen[kind if kind in self.seen or kind in KNOWN or len(self.seen) < MAX_SEEN - 1 else OTHER] += 1
        report = decode(data, self._clock())
        if report is not None:
            self.state = report  # only a valid state report makes the pose fresh
        elif kind not in KNOWN or kind == (STATE.size, STATE_CODE):
            self.ignored += 1

    def error_received(self, exc) -> None:  # an ICMP error after a subscribe to a relay that is not there
        pass

    def age(self) -> float | None:
        """Seconds since the newest state report, or None before the first."""
        return None if self.state is None else self._clock() - self.state.at

    def latest(self) -> PoseSample | None:
        s = self.state
        return None if s is None else PoseSample(s.pose, s.at, frame="odom")
