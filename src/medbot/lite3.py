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

Secure by default (Aikido 1241658527, 1241658544). Through the watchdog relay
a shared key is required (MEDBOT_RELAY_KEY_FILE or medbot --relay-key-file,
and the watchdog's --key-file): every datagram carries an HMAC and a counter,
and so does each ack. With a key an unsigned ack is never taken. A link with
no key, to the relay or straight to the motion controller, needs
`insecure=True` (medbot --relay-insecure or --direct-insecure): only then
are datagrams and acks unsigned.
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import ipaddress
import os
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

# The relay's HMAC (onboard/medbot_watchdog.py, --key-file). Keep in step with the watchdog.
# medbot -> watchdog: AUTH (magic, the watchdog's boot nonce as last heard, our counter), the datagram, the tag.
# watchdog -> medbot: ACK, AUTH_ACK (its boot nonce, the counter of the datagram it answers), the tag.
RELAY_KEY_ENV = "MEDBOT_RELAY_KEY_FILE"
AUTH = struct.Struct("<8s8sQ")
AUTH_MAGIC = b"MBWDauth"
AUTH_ACK = struct.Struct("<8sQ")
NO_BOOT = b"\0" * 8
TAG_SIZE = 16
KEY_MIN = 16
TO_DOG, TO_MEDBOT = b"medbot->watchdog", b"watchdog->medbot"
# Without a key: an ack whose counter came lately is a copy, not an answer.
SEEN_ACKS = 256


def mac(key: bytes, prefix: bytes, body: bytes) -> bytes:
    return hmac.new(key, prefix + body, hashlib.sha256).digest()[:TAG_SIZE]


def read_key(path: str) -> bytes:
    """The shared key: the file's bytes, without the white space around them (as the watchdog reads it)."""
    with open(path, "rb") as f:
        key = f.read().strip()
    if len(key) < KEY_MIN:
        raise ValueError(f"the key in {path} is shorter than {KEY_MIN} bytes")
    return key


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
        key: bytes | None = None,
        insecure: bool = False,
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
        self.last_sent = 0  # datagrams of the last write that left this host: a failed write may have sent some
        # The relay's HMAC: a key given, or read from MEDBOT_RELAY_KEY_FILE. Relay only.
        if relay and key is None and os.environ.get(RELAY_KEY_ENV):
            key = read_key(os.environ[RELAY_KEY_ENV])
        if key is not None and len(key) < KEY_MIN:
            raise ValueError(f"the relay key is shorter than {KEY_MIN} bytes")
        if not relay and key is not None:
            raise ValueError("a key is for the watchdog relay: the motion controller takes no HMAC")
        if key is None and not insecure:
            raise ValueError(
                f"the relay needs a key ({RELAY_KEY_ENV} or --relay-key-file), or --relay-insecure" if relay else
                "direct to the motion controller nothing is authenticated: use the watchdog relay with a key, or --direct-insecure"
            )  # fmt: skip
        self._key = key
        self.insecure = key is None  # unsigned datagrams and acks: only when the caller said insecure
        self._seq = 0  # our counter: it only goes up, also across restarts (it starts from the clock)
        self._boot = NO_BOOT  # the watchdog's nonce, from its last good ack
        self._seqs: collections.deque[tuple[float, int]] = collections.deque()  # (when, counter) sent lately
        self._acked_seq = 0  # the counter of the last datagram an ack answered
        self._seen: collections.deque[int] = collections.deque(maxlen=SEEN_ACKS)  # without a key: counters of recent acks
        self.bad_acks = 0  # acks refused: a wrong tag, an old or unknown counter, a copy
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

    @property
    def signed(self) -> bool:
        """The relay link carries an HMAC (a key is set)."""
        return self._key is not None

    def _seal(self, datagram: bytes) -> bytes:
        self._seq = max(self._seq + 1, time.time_ns() // 1000)
        body = AUTH.pack(AUTH_MAGIC, self._boot, self._seq) + datagram
        return body + mac(self._key, TO_DOG, body)

    def _fresh(self, data: bytes) -> bytes | None:
        """The ack inside, when it is a real answer to one of our recent datagrams; else None."""
        if self._key is not None:
            if len(data) != ACK.size + AUTH_ACK.size + TAG_SIZE:
                return None
            body, tag = data[:-TAG_SIZE], data[-TAG_SIZE:]
            if not hmac.compare_digest(tag, mac(self._key, TO_MEDBOT, body)):
                return None
            boot, echo = AUTH_ACK.unpack(body[ACK.size :])
            now = time.monotonic()
            while self._seqs and now - self._seqs[0][0] > RTT_LOST_S:
                self._seqs.popleft()
            if not self._seqs or not self._seqs[0][1] <= echo <= self._seq or echo <= self._acked_seq:
                return None  # not ours, too old, or answered already: a replay
            self._acked_seq = echo
            self._boot = boot
            return body[: ACK.size]
        if not self.insecure:
            return None  # never reached: a link without a key is insecure. Kept so an unsigned ack has one way in
        if len(data) != ACK.size or data[:4] != ACK_MAGIC:
            return None
        count = ACK.unpack(data)[4]
        if count in self._seen:
            return None  # the watchdog counts up: the same count again is a copy
        self._seen.append(count)
        return data

    def _read_acks(self) -> None:
        while self._sock is not None:
            try:
                data, sender = self._sock.recvfrom(64)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return  # e.g. ICMP port unreachable from an earlier send
            if tuple(sender[:2]) != self.address:
                continue  # the watchdog answers from the port we send to
            ack = self._fresh(data)
            if ack is None:
                self.bad_acks += 1
                continue
            magic, _, moving, state, _ = ACK.unpack(ack)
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
        self.last_sent = 0
        try:
            source = source_for(*self.address)
            if ipaddress.ip_address(source) not in self.robot_net:
                self.last_error = f"this laptop is not on the robot's network {self.robot_net} (it would send from {source})"
                return False
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._sock.setblocking(False)
            for d in datagrams:
                if self._key is not None:
                    d = self._seal(d)
                    now = time.monotonic()
                    self._seqs.append((now, self._seq))
                    while now - self._seqs[0][0] > RTT_LOST_S:
                        self._seqs.popleft()
                self._sock.sendto(d, self.address)
                self.last_sent += 1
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
