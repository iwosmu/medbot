"""The phone's position: listen for "medbot phone pose v1" and put the pose on the floor map.

An iPhone with our app (phone/) sends its ARKit pose over UDP, 30 times a
second. This module has these parts:

  parse()        one datagram -> Pose or Hello. Strict. It accepts and refuses
                 the same datagrams as the app's reference parser, phone/receiver.py.
  floor_pose()   the 6-DoF pose -> x, y and heading on the floor, in the phone's frame.
  Alignment      a turn about up plus a shift: the phone's floor frame -> the map's frame.
  PlaceFrame     a map made from a scan by our app carries the transform from the app's
                 saved place to the map (scan-to-map.py writes it as medbot_place). Then a
                 pose with "map":"relocalized" goes on the map with no click.
  PhonePose      the listener, the newest pose and its counts, and the routes.

It sends one thing back: an "ack" to the phone, once a second, so the app can show
whether the laptop hears it (PhonePose.send_acks). Nothing here reaches the robot.

Frames. ARKit's world: right-handed, y up, metres; the camera looks along its
own -z. Seen from above, the floor frame is (x, -z): right-handed with up out
of the floor, as the map's frame is (docs/mapping.md). A heading is the angle
from +x toward +y, in radians: a left turn makes it larger.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import socket
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml
from fastapi import FastAPI, HTTPException, Request

from .files import MB, read_text

DEFAULT_PORT = 47800
EVERY_INTERFACE = "0.0.0.0"  # the phone is another device on the wifi (docs/security.md)  # nosec B104
VERSION = 1
TRACK_STATES = frozenset(
    {"normal", "limited:initializing", "limited:excessive_motion", "limited:insufficient_features", "limited:relocalizing", "not_available"}
)
MAP_STATES = frozenset({"none", "relocalized"})
MOUNTS = frozenset({"landscape_left", "landscape_right", "portrait"})
ACK_EVERY_S = 1.0  # at most one ack a second to each sender
# Acks go on this long after a sender's last valid pose. On some wifi the path from the phone to the
# laptop works again only once the laptop speaks to the phone first (seen 2026-11-28 after a roam).
ACK_KEEP_S = 600.0
ACK_PEERS = 4  # at most this many senders get acks
QUAT_NORM_TOLERANCE = 1e-3  # q comes from 32-bit floats: its length is 1 only to about 1e-6
# A pose is about 300 bytes. Anything far larger is not ours, and is refused before it is parsed.
MAX_DATAGRAM = 4096
MAX_SEQ = 2**53  # 30 a second for 9 million years; a larger one would freeze the marker ("late" for ever)
STALE_S = 0.5  # no pose for this long (15 missed at 30 a second) and the position is old
# The listener's work limits, before any parsing. The app sends 30 poses a second on each path (two paths: wifi
# and Tailscale), so these leave room for four times that. Anything over them is dropped and counted.
SENDER_RATE = 120.0  # datagrams a second from one sender address
TOTAL_RATE = 400.0  # datagrams a second from all senders together
SESSION_SENDERS = 8  # addresses kept for one session (Tracker.session_senders)
RATE_SENDERS = 64  # sender addresses with a budget of their own; the one heard from longest ago goes first
# Steeper than this the camera's forward says little about the heading: the phone looks at the floor or the ceiling.
STEEP = 0.34  # cos 70 deg


# --- the wire format ---------------------------------------------------------------


class WireError(ValueError):
    """The datagram is not a valid v1 message."""


class Foreign(WireError):
    """A JSON object with another "v" or "t": drop it without alarm."""


AHEAD_VERSION = 1  # the "ahead" object's own "v"
AHEAD_WHY = frozenset({"tracking", "no_depth", "covered", "tilted"})
# Where the height the sectors used came from (FloorLevel.Source): a floor plane ARKit holds, the app's
# phone-height setting (no floor plane yet), or the setting because the floor plane gave a height that cannot be right.
AHEAD_FLOOR = frozenset({"plane", "setting", "floor_unknown"})
MAX_SECTORS = 64


@dataclass(frozen=True)
class Ahead:
    """The phone's "ahead" report, version 1 (phone/README.md): the nearest thing in each sector
    across the depth camera's view, in the phone's own frame, from the floor + 5 cm to the robot's height.

    Sectors go from the left edge of the view (`left_deg`, positive) to the right edge (`right_deg`).
    """

    age: float  # seconds from the depth picture to the pose's sending, on the phone
    left_deg: float
    right_deg: float
    d: tuple[float | None, ...]  # metres along the floor to the nearest obstacle in each sector; None: none
    seen: tuple[float, ...]  # metres each sector is seen; 0: not seen
    c: tuple[float, ...]  # the share of each sector's pixels the LiDAR trusts, 0 to 1
    ok: bool  # False: the phone says the report cannot be trusted; why says why
    why: str | None = None
    height: float | None = None  # metres: the phone's height above the floor the sectors used; None: not sent
    floor: str | None = None  # where that height came from (AHEAD_FLOOR); None: not sent

    def bearings(self) -> list[float]:
        """Each sector's middle, in radians left of where the camera looks."""
        n = len(self.d)
        step = (self.left_deg - self.right_deg) / n
        return [math.radians(self.left_deg - (i + 0.5) * step) for i in range(n)]

    @property
    def half_width(self) -> float:
        """Half a sector, in radians."""
        return math.radians(self.left_deg - self.right_deg) / len(self.d) / 2


INTERVIEW_STATES = frozenset({"none", "running", "ended", "unknown"})


def _interview(raw) -> dict | None:
    """The optional "interview" object: the phone's own interview without connection (phone/MedbotPhone/Offline/).
    {"state": none|running|ended|unknown, "why": a short word or None, "since": unix s or None}. Lenient: a
    broken one is None, never a reason to drop the pose."""
    if not isinstance(raw, dict) or raw.get("state") not in INTERVIEW_STATES:
        return None
    why = raw.get("why")
    why = why if isinstance(why, str) and len(why) <= 32 and why.replace("_", "").isalpha() else None
    since = raw.get("since")
    ok = not isinstance(since, bool) and isinstance(since, (int, float)) and math.isfinite(since) and since >= 0
    return {"state": raw["state"], "why": why if raw["state"] == "ended" else None, "since": float(since) if ok else None}


def _ahead(raw) -> Ahead | None:
    """The optional "ahead" object. None when it is missing, of another version or broken:
    a broken one is "no reading", never a reason to drop the pose."""
    if not isinstance(raw, dict) or raw.get("v") != AHEAD_VERSION or isinstance(raw.get("v"), bool):
        return None

    def num(v, low=-math.inf, high=math.inf) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not low <= v <= high:
            raise ValueError
        return float(v)

    try:
        span = raw["span"]
        d, seen, c = raw["d"], raw["seen"], raw["c"]
        if not (isinstance(span, list) and len(span) == 2 and all(isinstance(x, list) for x in (d, seen, c))):
            return None
        n = len(d)
        if not 0 < n <= MAX_SECTORS or len(seen) != n or len(c) != n:
            return None
        left, right = num(span[0], -180, 180), num(span[1], -180, 180)
        if right >= left and raw.get("ok") is True:
            return None
        why = raw.get("why")
        why = why if why in AHEAD_WHY else None
        ok = raw.get("ok") is True and why is None
        try:
            height = num(raw.get("h"), 0, 10)
        except ValueError:
            height = None  # missing (an app from before) or broken: the report stays
        floor = raw.get("floor") if raw.get("floor") in AHEAD_FLOOR else None
        return Ahead(num(raw.get("age"), 0, 3600), left, right, tuple(None if x is None else num(x, 0, 100) for x in d),
                     tuple(num(x, 0, 100) for x in seen), tuple(num(x, 0, 1) for x in c), ok, why, height, floor)  # fmt: skip
    except (KeyError, ValueError, TypeError):
        return None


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
    place: str | None = None  # the saved place's id, if the app sends one (not in the app yet); a bad value counts as none
    said_session: str = field(default="", compare=False)  # "session" as the datagram spelled it
    ahead: Ahead | None = None  # the sectors ahead (AheadSectors in the app); None: not sent, another version, or broken
    interview: dict | None = None  # the phone's own interview (phone/MedbotPhone/Offline/): {"state", "why", "since"}; None: not sent or broken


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
        place = None
        if isinstance(obj.get("place"), str):  # optional and lenient: receiver.py does not know the key, so it never refuses a datagram
            try:
                place = str(uuid.UUID(obj["place"]))
            except ValueError:
                pass
        return Pose(
            seq, _session(obj), _number(obj, "ts"), _number(obj, "wall"), _vector(obj, "p", 3), q, track, map_state, front, place, obj["session"],
            _ahead(obj.get("ahead")), _interview(obj.get("interview")),
        )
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


# --- a map made in our app's place frame ---------------------------------------------

PLACE_KEY = "medbot_place"


@dataclass(frozen=True)
class PlaceFrame:
    """The medbot_place key of a map: the map was made from a scan by our app.

    alignment is the transform from the phone's floor frame (ARKit x, -z) to the map, taken from
    the matrix. None, with 'problem' saying why, when the matrix is not a turn and a shift of that
    floor frame (another up axis, other units, a mirror): then medbot does not place by itself.
    """

    saved_place: bool | None
    session: str | None
    place: str | None
    alignment: Alignment | None
    problem: str | None = None


def place_frame(meta: dict) -> PlaceFrame | None:
    """The medbot_place key of a map's YAML, already read. None when the map has none (any other scan)."""
    raw = meta.get(PLACE_KEY) if isinstance(meta, dict) else None
    if raw is None:
        return None

    def uid(v) -> str | None:
        try:
            return str(uuid.UUID(v)) if isinstance(v, str) else None
        except ValueError:
            return None

    if not isinstance(raw, dict):
        return PlaceFrame(None, None, None, None, f"{PLACE_KEY} is not a mapping")
    saved = raw.get("saved_place") if isinstance(raw.get("saved_place"), bool) else None
    session, place = uid(raw.get("session")), uid(raw.get("place"))

    def bad(why: str) -> PlaceFrame:
        return PlaceFrame(saved, session, place, None, why)

    if raw.get("frame") != "arkit_world":
        return bad(f"the frame is {raw.get('frame')!r}, not arkit_world")
    m = raw.get("matrix")
    if not (isinstance(m, list) and len(m) >= 2 and all(isinstance(r, list) and len(r) == 4 for r in m[:2])):
        return bad("no 4 x 4 matrix")
    rows = []
    for r in m[:2]:
        row = []
        for v in r:
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                return bad("the matrix has a value that is not a number")
            try:
                v = float(v)  # an integer of hundreds of digits does not fit in a float
            except OverflowError:
                return bad("the matrix has a number too large to be a float")
            if not math.isfinite(v):
                return bad("the matrix has a value that is not a number")
            row.append(v)
        rows.append(row)
    # map x, y = rows @ [ARKit x, y, z, 1]. ARKit's y (up) must not move the point on the map, and the
    # floor point is (x, -z): so map = B @ (x, -z) + t, and B must be a turn (no scale, no mirror).
    (a, b, c, tx), (d, e, f, ty) = rows
    if abs(b) > 1e-3 or abs(e) > 1e-3:
        return bad("the map's up is not the phone's up (ARKit +y); make the map again without --up")
    b00, b01, b10, b11 = a, -c, d, -f
    det, size = b00 * b11 - b01 * b10, math.hypot(b00, b10)
    if det < 0:
        return bad("the map is a mirror of the phone's frame")
    if abs(size - 1) > 1e-3 or abs(b00 - b11) > 1e-3 or abs(b01 + b10) > 1e-3:
        return bad(f"the map's scale is {size:.4g} m for the phone's metre; make the map again without --units")
    return PlaceFrame(saved, session, place, Alignment(math.atan2(b10, b00), float(tx), float(ty)))


def read_place_frame(path: Path | None) -> PlaceFrame | None:
    """place_frame() of a map file. None without a map or without the key. The map loader has checked the file."""
    if path is None:
        return None
    try:
        return place_frame(yaml.safe_load(read_text(path, (".yaml", ".yml"), MB)))  # the same checked read as the map loader
    except (OSError, ValueError, UnicodeDecodeError, yaml.YAMLError):
        return None


# Why the phone is not placed by itself: a word for the page, which has the sentences.
WHY_NO_MAP_PLACE = "map_has_no_place"  # the map is not from our app: the operator places it
WHY_BAD_FRAME = "place_frame_unusable"  # the map's medbot_place cannot be used: see 'problem'
WHY_NO_SAVED_PLACE = "scan_not_in_saved_place"  # the scan was exported without a saved place
WHY_NOT_FOUND = "place_not_found"  # the phone's pose says "map":"none": it has not found the saved place yet
WHY_OTHER_PLACE = "other_place"  # the pose names another place than the map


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
        self.sessions = self.poses = self.lost = self.late = self.repeat = self.invalid = self.foreign = 0
        # The seqs taken lately in this session: a second copy (the phone sends on two paths) is a repeat, not late.
        self.taken: set[int] = set()
        self.taken_order: deque[int] = deque()
        self.last_error = ""
        self.hello: Hello | None = None
        self.sender: str | None = None
        # The addresses that sent poses of the current session (at most SESSION_SENDERS). A new session from one of them
        # takes over at once (the app was restarted); from any other address only once the current session is stale.
        self.session_senders: set[str | None] = set()
        self.refused_sessions = 0  # new sessions refused because the current one was still live
        self.alignment: Alignment | None = None  # the operator's ("The phone is here"); it wins over the place's
        self.place: PlaceFrame | None = None  # from the map, when it was made in our app's place frame

    def placed(self) -> tuple[Alignment | None, str | None, str | None]:
        """The alignment in use, who set it ("operator" or "place"), and why there is none (a WHY_ word)."""
        if self.alignment is not None:
            return self.alignment, "operator", None
        pf, pose = self.place, self.pose
        if pf is None:
            return None, None, WHY_NO_MAP_PLACE
        if pf.alignment is None:
            return None, None, WHY_BAD_FRAME
        if pf.saved_place is not True:
            return None, None, WHY_NO_SAVED_PLACE
        if pose is None or pose.map != "relocalized":
            return None, None, WHY_NOT_FOUND
        if pf.place and pose.place and pf.place != pose.place:
            return None, None, WHY_OTHER_PLACE
        return pf.alignment, "place", None

    def feed(self, datagram: bytes, now: float, sender: str | None = None) -> Pose | None:
        """Take one datagram. Returns the pose when it passed the decoder (even a late one), else None."""
        try:
            message = parse(datagram)
        except Foreign:
            self.foreign += 1
            return None
        except WireError as error:
            self.invalid += 1
            self.last_error = str(error)
            return None
        if isinstance(message, Hello):
            self.hello = message  # a greeting never starts a session: only a pose does
            return None
        if message.session != self.session:
            if message.session in self.gone:
                self.late += 1
                return message
            if self.session is not None and sender not in self.session_senders and self.at is not None and now - self.at <= STALE_S:
                # Another address with another session while the phone's own is live: not the phone. It would drop
                # the operator's alignment and the marker. The phone's next session comes from an address it used.
                self.refused_sessions += 1
                self.last_error = f"a new session from {sender} while the current session is live"
                return None
            if self.session is not None:
                self.gone.append(self.session)
            self.session_senders.clear()
            # A new session is a new origin: the old alignment is wrong for it, and seq starts again.
            self.session, self.next_seq, self.alignment = message.session, None, None
            self.lost = self.late = self.repeat = self.poses = 0
            self.taken.clear()
            self.taken_order.clear()
            self.sessions += 1
        if message.seq in self.taken:
            self.repeat += 1  # a copy of a pose already taken, e.g. the same datagram over a second path
            return message
        if self.next_seq is not None and message.seq < self.next_seq:
            self.late += 1  # really out of order: older than the newest, never shown
            self.lost = max(0, self.lost - 1)  # the gap it left is filled after all
            self._take(message.seq)
            return message
        if self.next_seq is not None:
            self.lost += message.seq - self.next_seq
        self.next_seq = message.seq + 1
        self._take(message.seq)
        self.poses += 1
        self.pose, self.at, self.sender = message, now, sender
        if len(self.session_senders) < SESSION_SENDERS:
            self.session_senders.add(sender)
        self.arrivals.append(now)
        self.rate(now)  # keeps the list to one second, also when no page asks
        return message

    def _take(self, seq: int) -> None:
        self.taken.add(seq)
        self.taken_order.append(seq)
        while len(self.taken_order) > 1024:  # 34 s at 30 a second: a repeat comes within milliseconds
            self.taken.discard(self.taken_order.popleft())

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
        pose = self.pose
        a, source, why = self.placed()
        pf = self.place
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
            "interview": pose.interview if pose else None,  # the phone's own interview without connection, if it sends one
            # The nearest thing in the "ahead" sectors (nav/guard.py checks them all), when the report is good.
            "ahead_m": min((d for d in pose.ahead.d if d is not None), default=None) if pose and pose.ahead and pose.ahead.ok else None,
            # The phone's height above the floor its sectors used, and where it came from ("floor_unknown": the app's
            # floor plane gave a height that cannot be right, so it used its setting). Check it against the mount's height.
            "ahead_height": pose.ahead.height if pose and pose.ahead else None,
            "ahead_floor": pose.ahead.floor if pose and pose.ahead else None,
            "session": self.session,
            "seq": pose.seq if pose else None,
            "rate": self.rate(now),
            "lost": self.lost,
            "late": self.late,  # older than the newest pose: out of order
            "repeat": self.repeat,  # a second copy of a pose already taken (two paths from the phone)
            "refused": self.invalid,
            "refused_sessions": self.refused_sessions,  # a new session from another address while the current one was live
            "refused_why": self.last_error,
            "device": self.hello.device if self.hello else None,
            "sender": self.sender,
            "floor": dict(zip(names, floor)) if floor else None,  # in the phone's own frame
            "height": pose.p[1] if pose else None,
            "map": pose.map if pose else None,  # "relocalized": the pose is in the app's saved place
            "aligned": a is not None,
            "alignment": {"theta": a.theta, "x": a.tx, "y": a.ty, "source": source} if a else None,
            "placed_by": source,  # "place": by itself, from the saved place. "operator": "The phone is here". None: not placed
            "not_placed_why": why,  # a WHY_ word when not placed (or placed by the operator, why the place could not)
            "place": None if pf is None else {  # the map's medbot_place, when it has one
                "usable": pf.alignment is not None and pf.saved_place is True,
                "problem": pf.problem,
                "saved_place": pf.saved_place,
                "place": pf.place,
                "pose_place": pose.place if pose else None,
                "same_session": (pose is not None and pf.session == self.session) if pf.session else None,  # the scan's own session: the same frame for sure
            },
            "pose": dict(zip(names, on_map)) if on_map else None,  # on the map; None until placed
        }


# --- the listener and the routes ---------------------------------------------------


def senders(spec: str | None) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] | None:
    """--phone-pose-from: addresses or networks, comma-separated (e.g. "100.64.0.0/10,192.168.1.23"). None: any sender."""
    if spec is None or not spec.strip():
        return None
    try:
        return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in spec.split(",") if part.strip())
    except ValueError as e:
        raise ValueError(f"--phone-pose-from {spec}: give addresses or networks, comma-separated ({e})") from None


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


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


@dataclass
class Peer:
    """A sender whose pose datagrams passed the decoder: it gets acks."""

    session: str  # the session of its newest pose, as the phone spelled it
    seq: int  # the newest seq heard in that session
    last_pose: float  # when its newest valid pose came, on the laptop's monotonic clock
    last_ack: float = -math.inf
    heard: deque = field(default_factory=deque)  # arrival times in the last second


class PhonePose:
    """The UDP listener around a Tracker, and the acks. start() and close() belong to the app's lifespan.

    The ack, laptop to phone, additive to "medbot phone pose v1":
        {"v":1,"t":"ack","session":"<as the phone sent it>","seq":<newest seq>,"heard":<poses in the last second>,"wall":<laptop unix s>}
    and "talk_when_lost": true|false once the call card's switch was set (voice/__init__.py, /voice/offline).
    It goes from the listener's own socket to the address and port the poses came from. Only a
    sender of a valid pose gets one: an address that sent only rubbish gets nothing, so this
    is no reflector. At most one a second to each sender, at most ACK_PEERS senders, and for
    ACK_KEEP_S after a sender's last valid pose, with "heard" 0 once its poses stop.
    """

    def __init__(self, sock: socket.socket, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 allow: tuple | None = None) -> None:  # fmt: skip
        """allow: the sender networks a datagram may come from (senders()). None (any sender) only on loopback:
        a listener other hosts can reach must say whose poses it takes (--phone-pose-from), else ValueError
        (Aikido 1241658539). The pose has no authentication: the sender's address is the one gate."""
        host = sock.getsockname()[0]
        if allow is None and not _loopback(host):
            sock.close()
            raise ValueError(f"--phone-pose listens on {host}, where other hosts can send it a pose, and the pose has no authentication: "
                             "give --phone-pose-from with the phone's addresses (e.g. its Tailscale address, or 100.64.0.0/10), "
                             "or listen on 127.0.0.1 only (--phone-pose 127.0.0.1:PORT)")  # fmt: skip
        self.sock, self.clock, self.wall = sock, clock, wall
        self.allow = allow
        # Datagrams dropped before the parser: from a sender not in allow, larger than MAX_DATAGRAM, over the rate limits.
        self.dropped = {"sender": 0, "size": 0, "rate": 0}
        self._budgets: dict[str, list[float]] = {}  # sender address -> [tokens, when last filled]
        self._total = [TOTAL_RATE, -math.inf]
        self.address = "%s:%d" % sock.getsockname()[:2]
        self.tracker = Tracker()
        self.peers: dict[tuple[str, int], Peer] = {}
        self.acks_sent = self.ack_errors = 0
        # The call card's switch "Talk to the person when the link is lost": None leaves the app's own setting.
        self.talk_when_lost: bool | None = None
        self._transport: asyncio.DatagramTransport | None = None
        self._ticker: asyncio.Task | None = None

    async def start(self) -> None:
        outer = self

        class Listener(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr) -> None:
                outer.received(data, addr)

            def error_received(self, exc: Exception) -> None:
                outer.ack_errors += 1  # an ack the network refused (e.g. the phone's port is closed)

        self._transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Listener, sock=self.sock)
        self._ticker = asyncio.create_task(self._tick())

    async def _tick(self) -> None:
        """Acks also when no pose comes: a path that drops the phone's datagrams may heal when the laptop speaks."""
        while True:
            await asyncio.sleep(0.2)
            self.send_acks(self.clock())

    def _allowed(self, host: str) -> bool:
        if self.allow is None:
            return True
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return False
        return any(ip in net for net in self.allow)

    def _spend(self, budget: list[float], rate: float, now: float) -> bool:
        """A token bucket: up to one second's worth at once, then `rate` a second."""
        budget[0] = min(rate, budget[0] + (now - budget[1]) * rate) if budget[1] > -math.inf else rate
        budget[1] = now
        if budget[0] < 1.0:
            return False
        budget[0] -= 1.0
        return True

    def _within_rate(self, host: str, now: float) -> bool:
        mine = self._budgets.get(host)
        if mine is None:
            if len(self._budgets) >= RATE_SENDERS:
                del self._budgets[min(self._budgets, key=lambda h: self._budgets[h][1])]
            mine = self._budgets[host] = [SENDER_RATE, -math.inf]
        return self._spend(mine, SENDER_RATE, now) and self._spend(self._total, TOTAL_RATE, now)

    def received(self, data: bytes, addr: tuple[str, int]) -> None:
        now = self.clock()
        # Cheap checks first: the parser and the tracker run in the event loop that also serves the page and the driver.
        if not self._allowed(addr[0]):
            self.dropped["sender"] += 1
            return
        if len(data) > MAX_DATAGRAM:
            self.dropped["size"] += 1
            return
        if not self._within_rate(addr[0], now):
            self.dropped["rate"] += 1
            return
        pose = self.tracker.feed(data, now, addr[0])
        if pose is None:
            return  # rubbish, a hello or a foreign message: never a reason to send
        peer = self.peers.get(addr)
        if peer is None:
            # One peer for each sender address. The phone may send one session on two paths at once
            # (Tailscale and the wifi): both get their own acks, each with its own count.
            if len(self.peers) >= ACK_PEERS:
                del self.peers[min(self.peers, key=lambda a: self.peers[a].last_pose)]  # the one heard from longest ago
            peer = self.peers[addr] = Peer(pose.said_session, pose.seq, now)
        if pose.said_session != peer.session:
            if pose.session != self.tracker.session:
                return  # a late pose of a session already replaced: it does not move the ack back
            peer.session, peer.seq = pose.said_session, pose.seq
        peer.seq, peer.last_pose = max(peer.seq, pose.seq), now
        peer.heard.append(now)
        self.send_acks(now, only=addr)  # the others get theirs from the tick: a pose on one path is no news for the other

    def send_acks(self, now: float, only: tuple[str, int] | None = None) -> None:
        """One ack to each sender that is due: heard from in the last ACK_KEEP_S, no ack for ACK_EVERY_S."""
        for addr, peer in list(self.peers.items()):
            if only is not None and addr != only:
                continue
            if now - peer.last_pose > ACK_KEEP_S:
                del self.peers[addr]
                continue
            if now - peer.last_ack < ACK_EVERY_S:
                continue
            while peer.heard and peer.heard[0] <= now - 1.0:
                peer.heard.popleft()
            ack = {"v": VERSION, "t": "ack", "session": peer.session, "seq": peer.seq, "heard": len(peer.heard), "wall": round(self.wall(), 3)}
            if self.talk_when_lost is not None:
                ack["talk_when_lost"] = self.talk_when_lost  # additive: an old app ignores it
            data = json.dumps(ack, separators=(",", ":")).encode()
            peer.last_ack = now
            try:
                if self._transport is not None:
                    self._transport.sendto(data, addr)
                else:
                    self.sock.sendto(data, addr)
                self.acks_sent += 1
            except OSError:
                self.ack_errors += 1

    def close(self) -> None:
        if self._ticker:
            self._ticker.cancel()
            self._ticker = None
        if self._transport:
            self._transport.close()
            self._transport = None
        else:
            self.sock.close()

    def paths(self, now: float) -> list[dict]:
        """The senders heard in the last second, each with its poses a second (copies included)."""
        out = []
        for addr, peer in self.peers.items():
            while peer.heard and peer.heard[0] <= now - 1.0:
                peer.heard.popleft()
            if peer.heard:
                out.append({"from": "%s:%d" % addr, "rate": len(peer.heard), "session": peer.session, "seq": peer.seq})
        return sorted(out, key=lambda p: p["from"])

    def snapshot(self) -> dict:
        now = self.clock()
        acks = {"to": sorted("%s:%d" % a for a in self.peers), "sent": self.acks_sent, "errors": self.ack_errors}
        only = None if self.allow is None else [str(n) for n in self.allow]
        return {"listening": self.address, "only_from": only, "dropped": dict(self.dropped), "acks": acks, "paths": self.paths(now)} | self.tracker.snapshot(now)


def add_routes(app: FastAPI, guard: Callable, phone: PhonePose | None, map_file: Path | None = None, robot=None) -> None:
    """/api/pose and the alignment, behind the same guard as medbot's other routes.

    map_file: the map medbot shows. When it was made in our app's place frame, the phone is
    placed on it by itself (PlaceFrame).
    robot: the robot's own odometry (nav.odom.RobotOdom), for the "robot" block of /api/pose."""
    if phone is not None and map_file is not None:
        phone.tracker.place = read_place_frame(map_file)

    def the_phone(request: Request) -> PhonePose:
        guard(request)
        if phone is None:
            raise HTTPException(404, "not listening for the phone: start medbot with --phone-pose")
        return phone

    @app.get("/api/pose")
    async def pose(request: Request) -> dict:
        """The newest pose with its age, tracking state, "front" and the alignment. {"phone": null} without --phone-pose.
        "robot": the robot's own odometry (--robot-odom), or null."""
        guard(request)
        return {"phone": phone.snapshot() if phone else None, "robot": robot.snapshot(robot.clock()) if robot else None}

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
        """Forget the operator's alignment. On a map from our app the saved place takes over again, if it can."""
        p = the_phone(request)
        p.tracker.alignment = None
        return {"phone": p.snapshot()}
