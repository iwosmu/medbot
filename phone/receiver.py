#!/usr/bin/env python3
"""Listen for "medbot phone pose v1" datagrams from the Medbot Phone app.

    python3 phone/receiver.py                      # port 47800, print once a second
    python3 phone/receiver.py --save run1.jsonl    # also keep the raw datagrams

Standard library only. The wire format is in phone/README.md. This file is the
laptop's reference parser: medbot's own reader must accept and refuse the same
datagrams.
"""

from __future__ import annotations

import argparse
import json
import math
import socket
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORT = 47800
VERSION = 1
TRACK_STATES = frozenset(
    {
        "normal",
        "limited:initializing",
        "limited:excessive_motion",
        "limited:insufficient_features",
        "limited:relocalizing",
        "not_available",
    }
)
MAP_STATES = frozenset({"none", "relocalized"})
MOUNTS = frozenset({"landscape_left", "landscape_right", "portrait"})
# q is sent from 32-bit floats, so its length is 1 only to about 1e-6.
QUAT_NORM_TOLERANCE = 1e-3
# After the last valid pose the laptop goes on answering that phone for this
# long, one ack a second with "heard": 0. Seen on a campus wifi: after the
# phone roamed, nothing from it arrived until the laptop spoke to it first.
ACK_AFTER_SILENCE = 600.0
REPO = Path(__file__).resolve().parents[1]


class WireError(ValueError):
    """The datagram is not a valid v1 message."""


class Foreign(WireError):
    """Well-formed JSON object with another "v" or "t": drop it without alarm."""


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
    place: str | None = None  # the saved place's id while map is "relocalized"; None = not sent


@dataclass(frozen=True)
class Hello:
    session: str
    device: str
    app: str
    rate: float
    mount: str


def _number(obj: dict, key: str) -> float:
    value = obj.get(key)
    # bool is a subclass of int in Python: true is not a number on the wire.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WireError(f'"{key}" must be a number')
    value = float(value)
    if not math.isfinite(value):
        raise WireError(f'"{key}" must be finite')
    return value


def _integer(obj: dict, key: str) -> int:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise WireError(f'"{key}" must be an integer')
    return value


def _string(obj: dict, key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value:
        raise WireError(f'"{key}" must be a non-empty string')
    return value


def _session(obj: dict) -> str:
    value = _string(obj, "session")
    try:
        return str(uuid.UUID(value))  # one spelling, so sessions compare equal
    except ValueError:
        raise WireError('"session" must be a uuid') from None


def _vector(obj: dict, key: str, length: int) -> tuple[float, ...]:
    value = obj.get(key)
    if not isinstance(value, list) or len(value) != length:
        raise WireError(f'"{key}" must be a list of {length} numbers')
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise WireError(f'"{key}" must be a list of {length} finite numbers')
        out.append(float(item))
    return tuple(out)


def _refuse_constant(name: str):
    raise WireError(f"{name} is not allowed")


def parse(datagram: bytes) -> Pose | Hello:
    """One datagram -> Pose or Hello. Raises Foreign (drop quietly) or WireError."""
    try:
        obj = json.loads(datagram.decode("utf-8"), parse_constant=_refuse_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise WireError(f"not UTF-8 JSON: {error}") from None
    if not isinstance(obj, dict):
        raise WireError("not a JSON object")
    v = obj.get("v")
    if isinstance(v, bool) or v != VERSION:
        raise Foreign(f'"v" is {v!r}, not {VERSION}')
    kind = obj.get("t")
    if kind == "pose":
        seq = _integer(obj, "seq")
        if seq < 0:
            raise WireError('"seq" must not be negative')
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
        if obj.get("front") is not None:  # optional key; null means "no reading"
            front = _number(obj, "front")
            if front < 0:
                raise WireError('"front" must not be negative')
        place = None
        if isinstance(obj.get("place"), str):  # optional and lenient: a bad id is no id, not a bad pose
            try:
                place = str(uuid.UUID(obj["place"]))
            except ValueError:
                pass
        return Pose(
            front=front,
            place=place,
            seq=seq,
            session=_session(obj),
            ts=_number(obj, "ts"),
            wall=_number(obj, "wall"),
            p=_vector(obj, "p", 3),
            q=q,
            track=track,
            map=map_state,
        )
    if kind == "hello":
        rate = _number(obj, "rate")
        if rate <= 0:
            raise WireError('"rate" must be positive')
        mount = _string(obj, "mount")
        if mount not in MOUNTS:
            raise WireError(f'"mount" is {mount!r}')
        return Hello(
            session=_session(obj),
            device=_string(obj, "device"),
            app=_string(obj, "app"),
            rate=rate,
            mount=mount,
        )
    raise Foreign(f'"t" is {kind!r}')


def make_ack(session: str, seq: int, heard: int, wall: float) -> bytes:
    """Laptop to phone: "I hear you". Sent once a second while poses arrive, to
    the address and port the pose datagrams came from."""
    return json.dumps(
        {"v": VERSION, "t": "ack", "session": session, "seq": seq, "heard": heard, "wall": wall},
        separators=(",", ":"),
    ).encode()


@dataclass
class Stats:
    """Counts since the last report() plus what must outlive a report."""

    session: str | None = None
    next_seq: int | None = None
    start: tuple[float, float, float] | None = None  # first pose of the session
    last: Pose | None = None
    hello: Hello | None = None
    sessions: int = 0
    poses: int = 0
    lost: int = 0
    late: int = 0
    invalid: int = 0
    foreign: int = 0
    last_error: str = ""
    tracks: dict[str, int] = field(default_factory=dict)
    total_poses: int = 0
    total_lost: int = 0

    def add(self, message: Pose | Hello) -> None:
        if isinstance(message, Hello):
            self.hello = message
            return
        if message.session != self.session:
            # A new session is a new origin: seq starts again, so nothing is "lost".
            self.session = message.session
            self.next_seq = None
            self.start = message.p
            self.sessions += 1
        if self.next_seq is not None and message.seq < self.next_seq:
            self.late += 1  # out of order or a duplicate; already counted as lost
            return
        if self.next_seq is not None:
            gap = message.seq - self.next_seq
            self.lost += gap
            self.total_lost += gap
        self.next_seq = message.seq + 1
        self.poses += 1
        self.total_poses += 1
        self.tracks[message.track] = self.tracks.get(message.track, 0) + 1
        self.last = message

    def reject(self, error: WireError) -> None:
        if isinstance(error, Foreign):
            self.foreign += 1
        else:
            self.invalid += 1
            self.last_error = str(error)

    def distance_from_start(self) -> float | None:
        if self.last is None or self.start is None:
            return None
        return math.dist(self.last.p, self.start)

    def report(self, seconds: float, now: float | None = None) -> str:
        """One line for the last "seconds", then the per-interval counts go to zero."""
        if self.poses == 0 and self.last is None:
            line = "no pose yet"
        elif self.poses == 0:
            line = "NO POSE in this interval"
        else:
            pose = self.last
            sent = self.poses + self.lost
            loss = 100.0 * self.lost / sent if sent else 0.0
            age = ""
            if now is not None:
                # Only meaningful when the two clocks agree (same NTP source).
                age = f" age {1000 * (now - pose.wall):+.0f} ms"
            tracks = ",".join(f"{name}={count}" for name, count in sorted(self.tracks.items()))
            line = (
                f"{self.poses / seconds:5.1f}/s lost {self.lost} ({loss:.1f}%) late {self.late}"
                f" | seq {pose.seq} session {pose.session[:8]}"
                f" | p [{pose.p[0]:+.3f} {pose.p[1]:+.3f} {pose.p[2]:+.3f}] m"
                f" q [{pose.q[0]:+.3f} {pose.q[1]:+.3f} {pose.q[2]:+.3f} {pose.q[3]:+.3f}]"
                f" | from start {self.distance_from_start():.3f} m"
                f" | front {'-' if pose.front is None else f'{pose.front:.2f} m'}"
                f" | {tracks} map {pose.map}{age}"
            )
        if self.invalid:
            line += f" | INVALID {self.invalid}: {self.last_error}"
        if self.foreign:
            line += f" | other v/t dropped {self.foreign}"
        self.poses = self.lost = self.late = self.invalid = self.foreign = 0
        self.tracks = {}
        return line


def inside_git(path: Path) -> bool:
    """True when "path" would be a file that git tracks or could track in this repo."""
    resolved = path.resolve()
    if not resolved.is_relative_to(REPO):
        return False
    ignored = (REPO / "phone" / "captures").resolve()
    return not resolved.is_relative_to(ignored)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")
    parser.add_argument(
        "--save",
        type=Path,
        metavar="FILE",
        help="append every datagram as one line: receive time, tab, raw text. "
        "Must be outside the repo or in phone/captures/ (ignored by git).",
    )
    parser.add_argument("--seconds", type=float, default=0, help="stop after this long (0 = until Ctrl-C)")
    parser.add_argument("--no-ack", action="store_true", help='do not answer the phone with "ack" datagrams')
    args = parser.parse_args(argv)

    if args.save and inside_git(args.save):
        parser.error(f"{args.save} is inside the repo. Use phone/captures/ or a path outside it.")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.bind, args.port))
    sock.settimeout(0.1)
    print(f"listening on UDP {args.bind}:{args.port}", flush=True)

    save = None
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        save = args.save.open("a", encoding="utf-8")

    stats = Stats()
    seen_sessions = 0
    seen_hello = None
    senders: set[str] = set()
    pose_from = None  # where the newest pose came from: the ack goes back there
    pose_at = 0.0
    began = last_report = time.monotonic()
    try:
        while True:
            try:
                datagram, sender = sock.recvfrom(65535)
            except socket.timeout:
                datagram = None
            if datagram is not None:
                if sender[0] not in senders:
                    senders.add(sender[0])
                    print(f"first datagram from {sender[0]}", flush=True)
                if save:
                    text = datagram.decode("utf-8", errors="replace").replace("\n", " ")
                    save.write(f"{time.time():.6f}\t{text}\n")
                try:
                    message = parse(datagram)
                    stats.add(message)
                    if isinstance(message, Pose):
                        pose_from, pose_at = sender, time.monotonic()
                except WireError as error:
                    stats.reject(error)
                if stats.sessions != seen_sessions:
                    seen_sessions = stats.sessions
                    print(f"new session {stats.session}: new origin", flush=True)
                if stats.hello != seen_hello:
                    seen_hello = stats.hello
                    h = stats.hello
                    print(f"hello: {h.device}, app {h.app}, {h.rate:g}/s, mount {h.mount}", flush=True)
            now = time.monotonic()
            if now - last_report >= 1.0:
                # Only ever to an address that sent a valid pose, and once a second.
                if pose_from and stats.last and now - pose_at <= ACK_AFTER_SILENCE and not args.no_ack:
                    try:
                        sock.sendto(make_ack(stats.last.session, stats.last.seq, stats.poses, time.time()), pose_from)
                    except OSError as error:  # the phone is gone; the next line shows it anyway
                        print(f"ack not sent: {error}", flush=True)
                print(stats.report(now - last_report, time.time()), flush=True)
                last_report = now
                if save:
                    save.flush()
            if args.seconds and now - began >= args.seconds:
                break
    except KeyboardInterrupt:
        pass
    finally:
        if save:
            save.close()
        sock.close()
    sent = stats.total_poses + stats.total_lost
    loss = 100.0 * stats.total_lost / sent if sent else 0.0
    print(f"total: {stats.total_poses} poses, {stats.total_lost} lost ({loss:.2f}%), {stats.sessions} session(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
