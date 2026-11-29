"""The command link to Cerber, a DeepRobotics Lite3.

The Lite3's motion controller takes UDP datagrams on port 43893. The format
comes from the vendor's ROS package (DeepRoboticsLab/Lite3_ROS,
Jetson2Motion.cpp) and the community SDK (infodriver/lite3-sdk). It was
first tried on our robot in the robot-bridge repository, 2026-11-26.

* A velocity is three datagrams, one per axis: a 12-byte header
  (code, size 8, type 1, all int32) and one float64.
    320  forward, m/s
    325  left, m/s
    321  turn, rad/s, sign flipped (the vendor sends -angular.z)
* A "simple" command is the header alone: code, value, type 0.
* The robot obeys velocities only in auto mode. With `auto_mode` on, every
  velocity goes out with a heartbeat and the auto-mode frame, and every stop
  ends with the manual-mode frame. So the robot is in auto mode only while
  we drive, and its own pad has it back as soon as we stop.
* Stand/sit is one toggle frame. It stands a lying robot up and sits a
  standing one down. Send it once: a second one undoes the first.
"""

from __future__ import annotations

import collections
import ipaddress
import socket
import struct
import time
from dataclasses import dataclass

VX, VY, YAW = 320, 325, 321
VELOCITY = struct.Struct("<iiid")
STAND_SIT = 0x21010202
AUTO_MODE = 0x21010C03
MANUAL_MODE = 0x21010C02
HEARTBEAT = 0x21040001

# A datagram can be lost. A stop must not be.
ZERO_REPEATS = 3

# The watchdog relay on the robot (onboard/medbot_watchdog.py).
RELAY_PING = b"MBWDping"
ACK = struct.Struct("<4sBBHI")
ACK_MAGIC = b"MBWD"
# The relay counts as heard when its last ack is this recent.
ACK_FRESH_S = 1.5
# To drive, the last ack must be this recent: with only one direction of the
# link lost, the robot would hear us and we would not know what it does.
ACK_DRIVE_S = 0.5
# Link quality: the part of our datagrams that were acked, over this long.
QUALITY_S = 2.0

# What the watchdog is doing, from its ack (onboard/medbot_watchdog.py). HOLD comes only from a
# watchdog with --phone-link: the link was lost and the phone runs an interview, so the robot stays.
# An older watchdog never sends it.
DRIVE, BACK, WAIT, PROBE, LISTEN, HOLD = 0, 1, 2, 3, 4, 5
# The person's answers after a walk back.
# The round trip to the watchdog (round_trip): from pings sent while nothing else was in flight, so the first ack
# that comes after one is its own. No synced clock is needed. An ack counts from when it is read (each drive tick,
# 0.05 s), so the time is up to a tick long: on the safe side.
RTT_LOST_S = 2.0  # a datagram not acked in this long is lost: it no longer keeps a ping from being clean
RTT_WINDOW_S = 60.0  # the round trip is the median of the clean pings in this window
RTT_MIN_SAMPLES = 3
RELAY_RESUME = b"MBWDresu"
RELAY_PROBE = struct.Struct("<8sdddd")  # magic, vx, vy, yaw (wire sign), seconds
RELAY_PROBE_MAGIC = b"MBWDprob"


def velocity(code: int, value: float) -> bytes:
    return VELOCITY.pack(code, 8, 1, float(value))


def simple(code: int, value: int = 0) -> bytes:
    return struct.pack("<III", code, value & 0xFFFFFFFF, 0)


def command(vx: float, vy: float, yaw: float) -> list[bytes]:
    """The three datagrams for one body velocity. m/s and rad/s, yaw positive to the left."""
    return [velocity(VX, vx), velocity(VY, vy), velocity(YAW, -yaw)]


@dataclass(frozen=True)
class FullStick:
    """The speed a full stick (1.0) asks for: the page's Speed slider at 100 %.

    The same numbers as the watchdog's clamps (onboard/medbot_watchdog.py).
    Keep the two in step. The slider starts at 30 %.
    """

    vx: float = 0.6
    vy: float = 0.3
    yaw: float = 1.0


def source_for(host: str, port: int) -> str:
    """The address this host would send from to reach `host`: the OS's route, no packet sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((host, port))
        return s.getsockname()[0]


class Lite3Link:
    """Sends commands to the robot.

    Direct: to the motion controller. Every method returns True when the
    datagrams left this host on the robot's network. UDP cannot tell more.

    Relay (`relay=True`): to medbot's watchdog on the robot, which passes
    them on and acks each one. Then `heard` says whether the robot side
    really answers.
    """

    def __init__(
        self,
        host: str,
        port: int = 43893,
        full_stick: FullStick = FullStick(),
        auto_mode: bool = True,
        *,
        relay: bool = False,
        robot_net: str | None = None,
    ):
        self.address = (host, port)
        self.full_stick = full_stick
        self.auto_mode = auto_mode
        self.relay = relay
        # The laptop must send from this network, or the datagrams go elsewhere
        # (seen: off the robot's wifi, 192.168.2.1 routes to the internet).
        self.robot_net = ipaddress.ip_network(robot_net or f"{host}/24", strict=False)
        self._beats = 0
        self._sock: socket.socket | None = None
        self.last_error: str | None = None
        self.acked_at: float | None = None
        self.robot_moving: bool | None = None  # as the relay last said
        self.robot_state: int | None = None  # DRIVE, BACK, WAIT, PROBE or LISTEN, as the relay last said
        self.robot_leg = 0  # the leg of a walk back, in BACK and LISTEN: 0 in the pause before the first
        self._sent_at: collections.deque[float] = collections.deque()
        self._acks_at: collections.deque[float] = collections.deque()
        self._sent_n = 0  # datagrams sent, and acks read: in flight when the first is larger
        self._acked_n = 0
        self._last_write: float | None = None
        self._ping_at: float | None = None  # a clean ping in flight: when it left
        self._rtts: collections.deque[tuple[float, float]] = collections.deque(maxlen=200)  # (when read, round trip)

    @property
    def heard(self) -> bool | None:
        """Relay only: an ack came lately. None when not using the relay."""
        if not self.relay:
            return None
        return self.heard_within(ACK_FRESH_S)

    def heard_within(self, seconds: float) -> bool:
        """Relay only: an ack was read less than this long ago."""
        self._read_acks()
        return self.acked_at is not None and time.monotonic() - self.acked_at < seconds

    @staticmethod
    def _trim(times: collections.deque[float], now: float) -> None:
        """Forget what is older than QUALITY_S: kept short even when nobody reads the quality."""
        while times and times[0] < now - QUALITY_S:
            times.popleft()

    @property
    def quality(self) -> float | None:
        """Relay only: the part of our last datagrams that were acked. None when too few went out to tell."""
        if not self.relay:
            return None
        self._read_acks()
        now = time.monotonic()
        for times in (self._sent_at, self._acks_at):
            self._trim(times, now)
        if len(self._sent_at) < 5:
            return None
        return min(1.0, len(self._acks_at) / len(self._sent_at))

    def resume(self) -> bool:
        """Relay only: the person's answer "stay in teleop"."""
        return self._write([RELAY_RESUME]) if self.relay else False

    def probe(self, vx: float, vy: float, yaw: float, seconds: float) -> bool:
        """Relay only: the answer "look for connection". Sticks from -1 to 1, as in `send`."""
        s = self.full_stick
        frame = RELAY_PROBE.pack(RELAY_PROBE_MAGIC, vx * s.vx, vy * s.vy, -(yaw * s.yaw), float(seconds))
        return self._write([frame]) if self.relay else False

    def ping(self) -> bool:
        """Relay only: ask for an ack without commanding anything. A ping sent while nothing else is in flight
        (every datagram acked, or the rest lost) measures the round trip (round_trip)."""
        if not self.relay:
            return True
        self._read_acks()
        now = time.monotonic()
        clean = self._acked_n >= self._sent_n or (self._last_write is not None and now - self._last_write > RTT_LOST_S)
        if clean:
            self._acked_n = self._sent_n  # the rest is lost
        return self._write([RELAY_PING], ping_at=now if clean else None)

    def round_trip(self, now: float | None = None) -> float | None:
        """Relay only: the median round trip to the watchdog over the last minute, in seconds, or None with too few
        clean pings (no relay, or the robot moved the whole time: pings go out only while it stands)."""
        now = time.monotonic() if now is None else now
        recent = sorted(rtt for at, rtt in self._rtts if now - at <= RTT_WINDOW_S)
        if len(recent) < RTT_MIN_SAMPLES:
            return None
        return recent[len(recent) // 2]

    def send(self, vx: float, vy: float, yaw: float) -> bool:
        """Sticks from -1 to 1, turned into speeds."""
        s = self.full_stick
        frames = command(vx * s.vx, vy * s.vy, yaw * s.yaw)
        if self.auto_mode:
            self._beats += 1  # the controller skips a zero heartbeat
            frames = [simple(HEARTBEAT, self._beats), simple(AUTO_MODE), *frames]
        return self._write(frames)

    def stop(self) -> bool:
        frames = command(0.0, 0.0, 0.0) * ZERO_REPEATS
        if self.auto_mode:
            frames.append(simple(MANUAL_MODE))  # hand the robot back to its pad
        return self._write(frames)

    def stand_sit(self) -> bool:
        return self._write([simple(STAND_SIT)])

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _read_acks(self) -> None:
        while self._sock is not None:
            try:
                data, sender = self._sock.recvfrom(64)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return  # e.g. ICMP port unreachable from an earlier send
            if sender[0] == self.address[0] and len(data) == ACK.size:
                magic, _, moving, state, _ = ACK.unpack(data)
                if magic == ACK_MAGIC:
                    self.acked_at = time.monotonic()
                    self.robot_moving = bool(moving)
                    self.robot_state = state & 0xFF  # the high byte is the leg of a walk back
                    self.robot_leg = state >> 8
                    self._acks_at.append(self.acked_at)
                    self._trim(self._acks_at, self.acked_at)
                    self._acked_n += 1
                    if self._ping_at is not None:
                        self._rtts.append((self.acked_at, self.acked_at - self._ping_at))
                        self._ping_at = None

    def _write(self, datagrams: list[bytes], *, ping_at: float | None = None) -> bool:
        self._ping_at = None
        try:
            source = source_for(*self.address)
            if ipaddress.ip_address(source) not in self.robot_net:
                self.last_error = f"this laptop is not on the robot's network {self.robot_net} (it would send from {source})"
                return False
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._sock.setblocking(False)
            for d in datagrams:
                self._sock.sendto(d, self.address)
        except OSError as e:
            # No route at all: the laptop has no network.
            self.last_error = str(e)
            self.close()
            return False
        self.last_error = None
        if self.relay:
            now = time.monotonic()
            self._sent_n += len(datagrams)
            self._last_write = now
            self._ping_at = ping_at  # any other datagram in flight makes the next ack not the ping's own
            self._sent_at.extend([now] * len(datagrams))
            self._trim(self._sent_at, now)
            self._read_acks()
        return True
