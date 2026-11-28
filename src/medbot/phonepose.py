"""The phone's position: listen for "medbot phone pose v1" and put the pose on the floor map.

An iPhone with our app (phone/) sends its ARKit pose over UDP, 30 times a
second. This module has four parts:

  parse()        one datagram -> Pose or Hello. Strict. It accepts and refuses
                 the same datagrams as the app's reference parser, phone/receiver.py.
  floor_pose()   the 6-DoF pose -> x, y and heading on the floor, in the phone's frame.
  Alignment      a turn about up plus a shift: the phone's floor frame -> the map's frame.
  PhonePose      the listener, the newest pose and its counts, and the routes.

It only listens. Nothing is sent to the phone, and nothing here reaches the robot.

Frames. ARKit's world: right-handed, y up, metres; the camera looks along its
own -z. Seen from above, the floor frame is (x, -z): right-handed with up out
of the floor, as the map's frame is (docs/mapping.md). A heading is the angle
from +x toward +y, in radians: a left turn makes it larger.
"""

from __future__ import annotations

import asyncio
import json
import math
import socket
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Callable

from fastapi import FastAPI, HTTPException, Request

DEFAULT_PORT = 47800
EVERY_INTERFACE = "0.0.0.0"  # the phone is another device on the wifi (docs/security.md)  # nosec B104
VERSION = 1
TRACK_STATES = frozenset(
    {"normal", "limited:initializing", "limited:excessive_motion", "limited:insufficient_features", "limited:relocalizing", "not_available"}
)
MAP_STATES = frozenset({"none", "relocalized"})
MOUNTS = frozenset({"landscape_left", "landscape_right", "portrait"})
QUAT_NORM_TOLERANCE = 1e-3  # q comes from 32-bit floats: its length is 1 only to about 1e-6
# A pose is about 300 bytes. Anything far larger is not ours, and is refused before it is parsed.
MAX_DATAGRAM = 4096
MAX_SEQ = 2**53  # 30 a second for 9 million years; a larger one would freeze the marker ("late" for ever)
STALE_S = 0.5  # no pose for this long (15 missed at 30 a second) and the position is old
# Steeper than this the camera's forward says little about the heading: the phone looks at the floor or the ceiling.
STEEP = 0.34  # cos 70 deg


# --- the wire format ---------------------------------------------------------------


class WireError(ValueError):
    """The datagram is not a valid v1 message."""


class Foreign(WireError):
    """A JSON object with another "v" or "t": drop it without alarm."""


@dataclass(frozen=True)
class Pose:
    seq: int
    session: str
    ts: float
    wall: float
    p: tuple[float, float, float]
    q: tuple[float, float, float, float]  # x, y, z, w
    track: str
    map: str
    front: float | None = None  # metres to the nearest thing ahead; None = no reading or not sent


@dataclass(frozen=True)
class Hello:
    session: str
    device: str
    app: str
    rate: float
    mount: str


def _number(obj: dict, key: str) -> float:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):  # true is not a number on the wire
        raise WireError(f'"{key}" must be a number')
    value = float(value)
    if not math.isfinite(value):
        raise WireError(f'"{key}" must be finite')
    return value


def _string(obj: dict, key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value:
        raise WireError(f'"{key}" must be a non-empty string')
    return value


def _session(obj: dict) -> str:
    try:
        return str(uuid.UUID(_string(obj, "session")))  # one spelling: the app sends capitals
    except ValueError:
        raise WireError('"session" must be a uuid') from None


def _vector(obj: dict, key: str, length: int) -> tuple[float, ...]:
    value = obj.get(key)
    if not isinstance(value, list) or len(value) != length:
        raise WireError(f'"{key}" must be a list of {length} numbers')
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise WireError(f'"{key}" must be a list of {length} finite numbers')
    return tuple(float(item) for item in value)


def _refuse_constant(name: str):
    raise WireError(f"{name} is not allowed")


def _small_int(text: str) -> int:
    # A float cannot hold an integer of hundreds of digits: float() would raise OverflowError later.
    if len(text) > 20:
        raise WireError(f"an integer of {len(text)} digits")
    return int(text)


def _finite_number(v) -> bool:
    """A JSON number that a float can hold, and finite."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:  # an int too large for a float
        return False


def parse(datagram: bytes) -> Pose | Hello:
    """One datagram -> Pose or Hello. Raises Foreign (drop quietly) or WireError."""
    if len(datagram) > MAX_DATAGRAM:
        raise WireError(f"{len(datagram)} bytes, more than {MAX_DATAGRAM}")
    try:
        obj = json.loads(datagram.decode("utf-8"), parse_constant=_refuse_constant, parse_int=_small_int)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:  # also deep nesting and numbers of thousands of digits
        raise WireError(f"not UTF-8 JSON: {str(error)[:120]}") from None
    if not isinstance(obj, dict):
        raise WireError("not a JSON object")
    v = obj.get("v")
    if isinstance(v, bool) or v != VERSION:
        raise Foreign(f'"v" is {v!r}, not {VERSION}')
    kind = obj.get("t")
    if kind == "pose":
        seq = obj.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise WireError('"seq" must be an integer')
        if seq < 0:
            raise WireError('"seq" must not be negative')
        if seq > MAX_SEQ:
            raise WireError(f'"seq" is larger than {MAX_SEQ}')
        q = _vector(obj, "q", 4)
        norm = math.sqrt(sum(c * c for c in q))
        if abs(norm - 1.0) > QUAT_NORM_TOLERANCE:
            raise WireError(f'"q" is not a unit quaternion (length {norm:.4f})')
        track = _string(obj, "track")
        if track not in TRACK_STATES:
            raise WireError(f'"track" is {track!r}')
        map_state = _string(obj, "map")
        if map_state not in MAP_STATES:
            raise WireError(f'"map" is {map_state!r}')
        front = None
        if obj.get("front") is not None:  # an optional key; null means "no reading"
            front = _number(obj, "front")
            if front < 0:
                raise WireError('"front" must not be negative')
        return Pose(seq, _session(obj), _number(obj, "ts"), _number(obj, "wall"), _vector(obj, "p", 3), q, track, map_state, front)
    if kind == "hello":
        rate = _number(obj, "rate")
        if rate <= 0:
            raise WireError('"rate" must be positive')
        mount = _string(obj, "mount")
        if mount not in MOUNTS:
            raise WireError(f'"mount" is {mount!r}')
        return Hello(_session(obj), _string(obj, "device"), _string(obj, "app"), rate, mount)
    raise Foreign(f'"t" is {kind!r}')


# --- from the phone's frame to the map ---------------------------------------------


def wrap(angle: float) -> float:
    """The same angle in (-pi, pi]."""
    return math.atan2(math.sin(angle), math.cos(angle))


def floor_pose(p: tuple[float, float, float], q: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """ARKit's camera pose -> (x, y, heading) on the floor, still in the phone's own frame.

    The place is the camera's, seen from above: (p.x, -p.z). The heading is
    where the camera looks (its -z axis), laid flat on the floor. A phone that
    looks almost straight down or up has no such direction: then the top edge
    of the picture (the camera's +y) gives it, forward when the phone looks
    down and backward when it looks up.
    """
    x, y, z, w = q
    fx, fy, fz = -2 * (x * z + w * y), -2 * (y * z - w * x), -(1 - 2 * (x * x + y * y))  # R(q) . (0, 0, -1)
    if math.hypot(fx, fz) < STEEP:
        ux, uz = 2 * (x * y - w * z), 2 * (y * z + w * x)  # R(q) . (0, 1, 0), its floor part
        fx, fz = (ux, uz) if fy < 0 else (-ux, -uz)
    return p[0], -p[2], math.atan2(-fz, fx)


@dataclass(frozen=True)
class Alignment:
    """map = turn(theta) . floor + (tx, ty). A turn about up and a shift: no scale, no mirror."""

    theta: float
    tx: float
    ty: float

    @classmethod
    def from_here(cls, floor: tuple[float, float, float], here: tuple[float, float, float]) -> Alignment:
        """The alignment that puts the phone's floor pose 'floor' at the map pose 'here' (x, y, heading)."""
        theta = wrap(here[2] - floor[2])
        c, s = math.cos(theta), math.sin(theta)
        return cls(theta, here[0] - (c * floor[0] - s * floor[1]), here[1] - (s * floor[0] + c * floor[1]))

    def apply(self, floor: tuple[float, float, float]) -> tuple[float, float, float]:
        """A floor pose in the phone's frame -> (x, y, heading) on the map."""
        c, s = math.cos(self.theta), math.sin(self.theta)
        return c * floor[0] - s * floor[1] + self.tx, s * floor[0] + c * floor[1] + self.ty, wrap(floor[2] + self.theta)


# --- the newest pose and its counts ------------------------------------------------


class NotNow(Exception):
    """The alignment cannot be set at this moment; the text says why, for the operator."""


class Tracker:
    """Takes datagrams, keeps the newest pose of the newest session, and the alignment."""

    def __init__(self) -> None:
        self.session: str | None = None
        self.gone: deque[str] = deque(maxlen=16)  # sessions already replaced: a late datagram of one is not a new session
        self.pose: Pose | None = None
        self.at: float | None = None  # when the newest pose arrived, on the laptop's monotonic clock
        self.arrivals: deque[float] = deque()
        self.next_seq: int | None = None
        self.sessions = self.poses = self.lost = self.late = self.invalid = self.foreign = 0
        self.last_error = ""
        self.hello: Hello | None = None
        self.sender: str | None = None
        self.alignment: Alignment | None = None

    def feed(self, datagram: bytes, now: float, sender: str | None = None) -> None:
        try:
            message = parse(datagram)
        except Foreign:
            self.foreign += 1
            return
        except WireError as error:
            self.invalid += 1
            self.last_error = str(error)
            return
        if isinstance(message, Hello):
            self.hello = message  # a greeting never starts a session: only a pose does
            return
        if message.session != self.session:
            if message.session in self.gone:
                self.late += 1
                return
            if self.session is not None:
                self.gone.append(self.session)
            # A new session is a new origin: the old alignment is wrong for it, and seq starts again.
            self.session, self.next_seq, self.alignment = message.session, None, None
            self.lost = self.late = self.poses = 0
            self.sessions += 1
        if self.next_seq is not None and message.seq < self.next_seq:
            self.late += 1  # out of order or a repeat: never newer than what we have
            return
        if self.next_seq is not None:
            self.lost += message.seq - self.next_seq
        self.next_seq = message.seq + 1
        self.poses += 1
        self.pose, self.at, self.sender = message, now, sender
        self.arrivals.append(now)
        self.rate(now)  # keeps the list to one second, also when no page asks

    def rate(self, now: float) -> float:
        """Poses in the last second."""
        while self.arrivals and self.arrivals[0] <= now - 1.0:
            self.arrivals.popleft()
        return float(len(self.arrivals))

    def set_alignment(self, x: float, y: float, heading: float, session: str | None, now: float) -> Alignment:
        """"The phone is here": at map (x, y), looking along 'heading'. Uses the newest pose."""
        if self.pose is None or self.at is None:
            raise NotNow("No position from the phone yet.")
        if session is not None and session != self.session:
            raise NotNow("The phone started a new session. Set the place again.")
        if now - self.at > STALE_S:
            raise NotNow(f"No position from the phone for {now - self.at:.0f} s. Wait for it to come back.")
        if self.pose.track != "normal":
            raise NotNow("The phone's tracking is limited. Wait until it tracks well.")
        self.alignment = Alignment.from_here(floor_pose(self.pose.p, self.pose.q), (x, y, heading))
        return self.alignment

    def snapshot(self, now: float) -> dict:
        pose, a = self.pose, self.alignment
        age = None if self.at is None else max(0.0, now - self.at)
        floor = floor_pose(pose.p, pose.q) if pose else None
        on_map = a.apply(floor) if a and floor else None
        names = ("x", "y", "heading")
        if pose is None:
            state = "waiting"
        elif age > STALE_S:
            state = "stale"
        elif pose.track != "normal":
            state = "limited"
        else:
            state = "ok"
        return {
            "state": state,  # waiting: nothing came yet. stale: nothing for STALE_S. limited: see track. ok.
            "age": age,
            "stale_after": STALE_S,
            "track": pose.track if pose else None,
            "front": pose.front if pose else None,
            "session": self.session,
            "seq": pose.seq if pose else None,
            "rate": self.rate(now),
            "lost": self.lost,
            "late": self.late,
            "refused": self.invalid,
            "refused_why": self.last_error,
            "device": self.hello.device if self.hello else None,
            "sender": self.sender,
            "floor": dict(zip(names, floor)) if floor else None,  # in the phone's own frame
            "height": pose.p[1] if pose else None,
            "aligned": a is not None,
            "alignment": {"theta": a.theta, "x": a.tx, "y": a.ty} if a else None,
            "pose": dict(zip(names, on_map)) if on_map else None,  # on the map; None until "The phone is here"
        }


# --- the listener and the routes ---------------------------------------------------


def listen(spec: str) -> socket.socket:
    """Bind UDP on "[HOST:]PORT". The host is 0.0.0.0 when not given: the phone is another machine.

    No address reuse: when the port is taken, this fails, and medbot does not
    start. Raises ValueError that says what is wrong.
    """
    host, _, port = spec.rpartition(":")
    try:
        number = int(port)
        if not 0 <= number <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError(f"--phone-pose {spec}: give [HOST:]PORT, for example {DEFAULT_PORT}") from None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((host or EVERY_INTERFACE, number))
    except OSError as e:
        sock.close()
        raise ValueError(f"--phone-pose {spec}: cannot listen on UDP {host or EVERY_INTERFACE}:{number}: {e.strerror or e}") from None
    sock.setblocking(False)
    return sock


class PhonePose:
    """The UDP listener around a Tracker. start() and close() belong to the app's lifespan."""

    def __init__(self, sock: socket.socket, clock: Callable[[], float] = time.monotonic) -> None:
        self.sock, self.clock = sock, clock
        self.address = "%s:%d" % sock.getsockname()[:2]
        self.tracker = Tracker()
        self._transport: asyncio.DatagramTransport | None = None

    async def start(self) -> None:
        outer = self

        class Listener(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr) -> None:
                outer.tracker.feed(data, outer.clock(), addr[0])

        self._transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Listener, sock=self.sock)

    def close(self) -> None:
        if self._transport:
            self._transport.close()
            self._transport = None
        else:
            self.sock.close()

    def snapshot(self) -> dict:
        return {"listening": self.address} | self.tracker.snapshot(self.clock())


def add_routes(app: FastAPI, guard: Callable, phone: PhonePose | None) -> None:
    """/api/pose and the alignment, behind the same guard as medbot's other routes."""

    def the_phone(request: Request) -> PhonePose:
        guard(request)
        if phone is None:
            raise HTTPException(404, "not listening for the phone: start medbot with --phone-pose")
        return phone

    @app.get("/api/pose")
    async def pose(request: Request) -> dict:
        """The newest pose with its age, tracking state, "front" and the alignment. {"phone": null} without --phone-pose."""
        guard(request)
        return {"phone": phone.snapshot() if phone else None}

    @app.post("/api/pose/alignment")
    async def set_alignment(request: Request) -> dict:
        """"The phone is here": {"x", "y", "heading"} on the map (metres, radians), and the "session" the page saw."""
        p = the_phone(request)
        try:
            body = await request.json()
            x, y, heading = (body[k] for k in ("x", "y", "heading"))
            session = body.get("session")
            ok = all(_finite_number(v) for v in (x, y, heading))
            if not ok or not (session is None or isinstance(session, str)):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise HTTPException(422, "give x, y and heading as numbers") from None
        try:
            p.tracker.set_alignment(float(x), float(y), float(heading), session, p.clock())
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"phone": p.snapshot()}

    @app.delete("/api/pose/alignment")
    async def clear_alignment(request: Request) -> dict:
        p = the_phone(request)
        p.tracker.alignment = None
        return {"phone": p.snapshot()}
