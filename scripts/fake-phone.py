#!/usr/bin/env python3
"""A stand-in for the Medbot Phone app, for the bench: it "walks" a path and sends its pose.

It speaks the real wire format, "medbot phone pose v1": one UDP datagram for
each pose, 30 a second, and a hello once a second. medbot cannot tell it from
the app. It reads medbot's acks and says whether they come back. As the real phone does, it knows nothing of the map: each session
starts at its own origin, looking along its own -z. The operator sets "The
phone is here" on the page.

    uv run medbot --direct-insecure --host 127.0.0.1 --no-video --map maps/scan-13-19-42.yaml --phone-pose 127.0.0.1:47800   # terminal 1
    uv run scripts/fake-phone.py --map maps/scan-13-19-42.yaml                                   # terminal 2

It prints where the walk starts on the map and which way it looks: set that
on the page. The path is in the map's metres. Without --path it is a loop
that fits the first real scan (scan-13-19-42).

In a saved place (--place) it is the app after "Load saved place": the poses
say "map":"relocalized" and are in the place's frame, the same on every run.
--write-scan writes the scan the app would export in that frame: a small room
and the app's PLY header. Made into a map with scripts/scan-to-map.py, the
marker stands on the true place with no click:

    uv run scripts/fake-phone.py --write-scan scans/bench-place.ply             # once
    uv run scripts/scan-to-map.py scans/bench-place.ply                         # maps/bench-place.yaml
    uv run medbot --direct-insecure --host 127.0.0.1 --no-video --map maps/bench-place.yaml --phone-pose 127.0.0.1:47800
    uv run scripts/fake-phone.py --place --map maps/bench-place.yaml

With --place the path is in the room's metres (x 0 to 6, y 0 to 4, the door in
the wall at y 0), not the map's: the phone does not know the map.

Times (AT, SECONDS) are seconds from the start of the run.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import socket
import struct
import sys
import time
import uuid
from pathlib import Path

# A loop through the first real scan: the hall, the east room, back, the middle room, the south corridor, back.
FIRST_SCAN_LOOP = (
    "2.93,4.47 10.18,4.72 12.18,3.83 14.28,2.68 12.18,3.83 10.18,4.72 2.93,4.47 1.48,1.08 0.88,-0.62 1.18,-3.07 "
    "3.98,-4.07 4.63,-5.97 4.63,-10.12 4.63,-5.97 3.98,-4.07 1.18,-3.07 0.88,-0.62 1.48,1.08"
)
# The room of --write-scan and --place, in metres, z up, the floor at z = 0, seen from above:
#
#   y=4 +------+------------------------------+
#       |cup-  |                              |
#       |board |                              |
#   y=3 +------+                              |
#       |                                     |
#       |                                     |
#   y=0 +------------------------+ door +-----+
#      x=0                      4.5    5.4   x=6
#
# Not symmetric, so a mirrored or turned map shows. Only what a phone sees: floor, walls, the cupboard.
ROOM = (6.0, 4.0, 2.4)  # x, y, wall height
ROOM_DOOR = (4.5, 5.4, 2.0)  # in the wall at y = 0: from x, to x, height
ROOM_CUPBOARD = (0.0, 1.2, 3.0, 4.0, 1.9)  # x0, x1, y0, y1, height
ROOM_LOOP = "2,1 5,1 5,2.2 2,2.2"  # the default walk in the room
PLACE_FRAME = "25,1.7,-0.9"  # where the saved place's frame is in the room: turn (deg), shift x, y
EYE = 1.3  # the saved place's origin is this high above the floor: the phone's height when the place was saved
LIDAR_REACH_M = 5.0  # past this the phone gives no "front"
TURN_RATE = math.radians(120)  # how fast the walker turns to a new direction


def mul(a, b):
    """Quaternion product a * b; each is (x, y, z, w)."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def about(axis: int, angle: float):
    q = [0.0, 0.0, 0.0, math.cos(angle / 2)]
    q[axis] = math.sin(angle / 2)
    return tuple(q)


def camera_pose(x: float, y: float, heading: float, height: float, pitch: float, roll: float):
    """A floor pose in the phone's own frame -> ARKit's p and q.

    The floor frame is (ARKit x, -ARKit z). The camera looks along its -z, so
    a heading of 90 degrees is the identity rotation. Turning left is a
    positive turn about +y (up). Pitch is about the camera's x (negative
    looks down), roll about its z.
    """
    q = mul(mul(about(1, heading - math.pi / 2), about(0, pitch)), about(2, roll))
    return (x, height, -y), q


class Path_:
    """A closed walk along straight lines between points, at one speed."""

    def __init__(self, points: list[tuple[float, float]]):
        self.points = points
        self.legs = []
        for a, b in zip(points, points[1:] + points[:1]):
            length = math.dist(a, b)
            if length > 1e-6:
                self.legs.append((a, b, length))
        self.length = sum(leg[2] for leg in self.legs)

    def at(self, travelled: float) -> tuple[float, float, float]:
        """Place and the direction of travel after this many metres."""
        s = travelled % self.length
        for a, b, length in self.legs:
            if s <= length:
                k = s / length
                return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, math.atan2(b[1] - a[1], b[0] - a[0])
            s -= length
        a, b, _ = self.legs[-1]
        return b[0], b[1], math.atan2(b[1] - a[1], b[0] - a[0])


class Floor:
    """The map's cells, to give "front" by looking along the heading, and to check the path."""

    def __init__(self, yaml_file: Path):
        from medbot.app import FLOOR, IN_THE_WAY, load_map

        m = load_map(yaml_file)
        self.w, self.h, self.res, self.cells = m["width"], m["height"], m["resolution"], m["cells"]
        self.ox, self.oy = m["origin"][:2]
        self.floor, self.wall = FLOOR, IN_THE_WAY

    def kind(self, x: float, y: float) -> int | None:
        c, r = math.floor((x - self.ox) / self.res), self.h - 1 - math.floor((y - self.oy) / self.res)
        return self.cells[r * self.w + c] if 0 <= c < self.w and 0 <= r < self.h else None

    def front(self, x: float, y: float, heading: float) -> float | None:
        step = self.res / 2
        for i in range(1, int(LIDAR_REACH_M / step) + 1):
            if self.kind(x + math.cos(heading) * i * step, y + math.sin(heading) * i * step) == self.wall:
                return round(i * step, 2)
        return None  # nothing within reach: no reading, as the phone has it


class Place:
    """The saved place's frame, laid in the room: a turn and a shift on the floor, the origin EYE above it.

    ARKit's world in a saved place: y up, metres. A room point (x, y, z up) is at ARKit
    (x', z - EYE, -y'), where (x', y') = turn(x, y) + shift. That is the floor frame of
    phonepose.floor_pose, which is (ARKit x, -ARKit z).
    """

    def __init__(self, text: str):
        turn, sx, sy = (float(v) for v in text.split(","))
        self.turn, self.shift = math.radians(turn), (sx, sy)

    def floor(self, x: float, y: float) -> tuple[float, float]:
        c, s = math.cos(self.turn), math.sin(self.turn)
        return c * x - s * y + self.shift[0], s * x + c * y + self.shift[1]

    def arkit(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        fx, fy = self.floor(x, y)
        return fx, z - EYE, -fy


def room_points(seed: int = 7, step: float = 0.02, noise: float = 0.003) -> list[tuple[float, float, float]]:
    """The room's surfaces as a phone scan sees them: points on the floor, the walls and the cupboard.

    One point near each 2 cm square of a surface, as the app keeps one point in each 2 cm cube,
    with a few millimetres of noise. So every 5 cm cell of seen floor has its points: no holes.
    """
    rng = random.Random(seed)
    X, Y, H = ROOM
    cx0, cx1, cy0, cy1, ch = ROOM_CUPBOARD
    points = []

    def rect(origin, e1, e2, keep=lambda p: True):
        n1, n2 = max(1, round(math.hypot(*e1) / step)), max(1, round(math.hypot(*e2) / step))
        for i in range(n1):
            for j in range(n2):
                a, b = (i + 0.5 + rng.uniform(-0.3, 0.3)) / n1, (j + 0.5 + rng.uniform(-0.3, 0.3)) / n2
                p = tuple(o + a * u + b * v + rng.gauss(0, noise) for o, u, v in zip(origin, e1, e2))
                if keep(p):
                    points.append(p)

    rect((0, 0, 0), (X, 0, 0), (0, Y, 0), keep=lambda p: not (cx0 < p[0] < cx1 and cy0 < p[1] < cy1))  # no floor under the cupboard
    rect((ROOM_DOOR[0], -0.5, 0), (ROOM_DOOR[1] - ROOM_DOOR[0], 0, 0), (0, 0.5, 0))  # a little floor past the door
    rect((0, 0, 0), (0, Y, 0), (0, 0, H))
    rect((X, 0, 0), (0, Y, 0), (0, 0, H))
    rect((0, Y, 0), (X, 0, 0), (0, 0, H))
    rect((0, 0, 0), (X, 0, 0), (0, 0, H), keep=lambda p: not (ROOM_DOOR[0] < p[0] < ROOM_DOOR[1] and p[2] < ROOM_DOOR[2]))
    rect((cx1, cy0, 0), (0, cy1 - cy0, 0), (0, 0, ch))  # the cupboard's front and side, and its top
    rect((cx0, cy0, 0), (cx1 - cx0, 0, 0), (0, 0, ch))
    rect((cx0, cy0, ch), (cx1 - cx0, 0, 0), (0, cy1 - cy0, 0))
    return points


def write_scan(path: Path, place: Place, session: str, saved_place: bool, place_id: str | None) -> int:
    """The scan the app exports, in the saved place's frame: its PLY header, x y z as little-endian floats."""
    comments = [
        "medbot phone scan, app bench, fake-phone",
        "frame: ARKit world, right-handed, y up along gravity, metres",
        f"session {session}",
        "saved_place yes: the same frame as poses sent with map relocalized" if saved_place else "saved_place no: the frame of this session only",
        "points: LiDAR depth, high confidence, at most one in each 0.02 m cube",
    ]
    if place_id:
        comments.append(f"place {place_id}")  # not in the app yet: the key medbot asks the app for
    points = [place.arkit(*p) for p in room_points()]
    header = "ply\nformat binary_little_endian 1.0\n" + "".join(f"comment {c}\n" for c in comments)
    header += f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header.encode() + b"".join(struct.pack("<3f", *p) for p in points))
    return len(points)


class MapPlace:
    """The map's medbot_place matrix, read with plain arithmetic: where the marker should stand. For the printout only."""

    def __init__(self, yaml_file: Path):
        import yaml

        key = (yaml.safe_load(yaml_file.read_text()) or {}).get("medbot_place")
        if not isinstance(key, dict) or "matrix" not in key:
            raise ValueError(f"{yaml_file}: no medbot_place: it was not made from a scan of this place (--write-scan)")
        self.m = key["matrix"]

    def pose(self, p: tuple[float, float, float], heading_arkit: tuple[float, float, float]) -> tuple[float, float, float]:
        m = self.m
        x = sum(m[0][i] * p[i] for i in range(3)) + m[0][3]
        y = sum(m[1][i] * p[i] for i in range(3)) + m[1][3]
        hx = sum(m[0][i] * heading_arkit[i] for i in range(3))
        hy = sum(m[1][i] * heading_arkit[i] for i in range(3))
        return x, y, math.atan2(hy, hx)


def span(text: str) -> tuple[float, float]:
    at, _, seconds = text.partition(":")
    return float(at), float(seconds)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--to", default="127.0.0.1:47800", metavar="HOST:PORT", help="where medbot listens (its --phone-pose)")
    p.add_argument("--path", default=FIRST_SCAN_LOOP, metavar='"X,Y X,Y ..."', help="the walk, in the map's metres; it closes back to the first point")
    p.add_argument("--map", type=Path, metavar="FILE.yaml", help='the floor map: gives "front" from its walls, and warns when the path leaves the seen floor')
    p.add_argument("--speed", type=float, default=0.8, help="m/s")
    p.add_argument("--rate", type=float, default=30, help="poses a second")
    p.add_argument("--seconds", type=float, default=0, help="stop after this long (0: until Ctrl-C)")
    p.add_argument("--drift", type=float, default=0, metavar="M_PER_MIN", help="the phone's position creeps off by this much each minute")
    p.add_argument("--yaw-drift", type=float, default=0, metavar="DEG_PER_MIN", help="the phone's heading creeps off by this much each minute")
    p.add_argument("--limited", type=span, action="append", default=[], metavar="AT:SECONDS", help="tracking limited (insufficient features) for SECONDS; the pose keeps coming")
    p.add_argument("--silence", type=span, action="append", default=[], metavar="AT:SECONDS", help="send nothing for SECONDS, as when the wifi drops")
    p.add_argument("--stand", type=span, action="append", default=[], metavar="AT:SECONDS", help="stand still for SECONDS, e.g. 0:10 to set the place on the page before the walk")
    p.add_argument("--new-session", type=float, action="append", default=[], metavar="AT", help="a new session at AT: a new origin where the phone is then, as Reset in the app")
    p.add_argument("--front", metavar="METRES|none", help='a fixed "front", or none for null (default: from --map, else null)')
    p.add_argument("--drop", type=float, default=0, metavar="PERCENT", help="lose this share of the datagrams at random")
    p.add_argument("--place", action="store_true", help='in a saved place: "map":"relocalized", the poses in the place\'s frame, the path in the room\'s metres')
    p.add_argument("--find-place", type=float, default=0, metavar="SECONDS", help='with --place: for this long after each session starts the place is not found yet ("map":"none", "limited:relocalizing", the session\'s own frame)')
    p.add_argument("--place-frame", default=PLACE_FRAME, metavar="TURN,X,Y", help=f"where the place's frame lies in the room: a turn in degrees and a shift in metres (default {PLACE_FRAME})")
    p.add_argument("--place-id", metavar="UUID", help='send "place" with the poses and write it into the scan: the key medbot asks the app for (not in the app yet)')
    p.add_argument("--write-scan", type=Path, metavar="FILE.ply", help="write the scan the app would export in the place's frame, and stop")
    p.add_argument("--saved-place", choices=("yes", "no"), default="yes", help="with --write-scan: what the scan's header says (default yes)")
    p.add_argument("--need-ack", type=float, metavar="SECONDS", help="fail (exit 3) when medbot's ack does not come for this long: for the tests")
    a = p.parse_args()
    place = Place(a.place_frame)

    if a.write_scan:
        session = str(uuid.uuid4()).upper()
        n = write_scan(a.write_scan, place, session, a.saved_place == "yes", a.place_id)
        print(f"wrote {a.write_scan}: {n:,} points, the room in the place's frame (turn, x, y = {a.place_frame}), session {session}, saved_place {a.saved_place}")
        return 0
    if a.place and a.path == FIRST_SCAN_LOOP:
        a.path = ROOM_LOOP

    try:
        points = [tuple(float(v) for v in pair.split(",")) for pair in a.path.split()]
        if len(points) < 2 or any(len(pt) != 2 for pt in points):
            raise ValueError("too few points")
    except ValueError:
        p.error('--path: give at least two points as "x,y x,y"')
    path = Path_(points)
    host, _, port = a.to.rpartition(":")
    target = (host or "127.0.0.1", int(port))
    fixed_front = None if a.front in (None, "none") else float(a.front)

    floor = map_place = None
    if a.map:
        try:
            floor = Floor(a.map)
            map_place = MapPlace(a.map) if a.place else None
        except ValueError as e:
            p.error(str(e))
    if a.map and not a.place:
        off = sum(floor.kind(*path.at(s / 10)[:2]) != floor.floor for s in range(int(path.length * 10)))
        if off:
            print(f"note: {off / 10:.1f} m of the {path.length:.1f} m path is not on seen floor of {a.map.name}", flush=True)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)  # medbot's acks come back to this socket; read them without waiting
    acks = {"last": None, "heard": None, "count": 0, "said": None}

    def read_acks(t: float) -> None:
        while True:
            try:
                data = sock.recv(65535)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break  # e.g. "connection refused" from an earlier datagram: nobody listens
            try:
                ack = json.loads(data)
            except ValueError:
                continue
            if isinstance(ack, dict) and ack.get("v") == 1 and ack.get("t") == "ack":
                acks.update(last=t, heard=ack.get("heard"), count=acks["count"] + 1)
        heard = acks["last"] is not None and t - acks["last"] <= 3.0
        if heard != acks["said"] and (heard or t > 3.0):  # give medbot 3 s before saying it does not answer
            acks["said"] = heard
            print(f"{t:6.1f} s  " + ("medbot hears the phone (acks come back)" if heard else "no answer from the laptop (old medbot, or the network blocks it)"), flush=True)

    def send(message: dict) -> None:
        try:
            sock.sendto(json.dumps(message, separators=(",", ":")).encode(), target)
        except OSError:
            pass  # nobody listens: the app drops the pose too, and its seq is used up

    # The truth: where the walker is on the map. The phone does not know it.
    x, y, heading = path.at(0)
    began = time.monotonic()
    new_sessions = sorted(a.new_session)
    session = seq = origin = None
    next_hello = 0.0
    state = ""
    tick = 0
    travelled = 0.0
    print(f"sending to UDP {target[0]}:{target[1]}, {a.rate:g} poses a second, {path.length:.1f} m loop at {a.speed:g} m/s", flush=True)
    try:
        while True:
            t = time.monotonic() - began
            if a.seconds and t >= a.seconds:
                break
            tx, ty, want = path.at(travelled)
            turn = math.atan2(math.sin(want - heading), math.cos(want - heading))
            heading += max(-TURN_RATE / a.rate, min(TURN_RATE / a.rate, turn))
            x, y = tx, ty

            if session is None or (new_sessions and t >= new_sessions[0]):
                if session is not None:
                    new_sessions.pop(0)
                # A new origin: here, and the phone's -z is the way it looks now.
                session, seq, origin, session_began = str(uuid.uuid4()).upper(), 0, (x, y, heading), t
                if a.place:
                    print(f"session {session}: in the saved place; the phone is at room x {x:+.2f} m, y {y:+.2f} m, looking {math.degrees(heading) % 360:.0f} deg", flush=True)
                else:
                    print(f"session {session}: the phone is at map x {x:+.2f} m, y {y:+.2f} m, looking {math.degrees(heading) % 360:.0f} deg (0 = right on the page, 90 = up)", flush=True)

            # The map pose in the phone's own floor frame: the origin is at (0, 0), looking along +y (its -z).
            turn_to_phone = math.pi / 2 - origin[2]
            c, s = math.cos(turn_to_phone), math.sin(turn_to_phone)
            dx, dy = x - origin[0], y - origin[1]
            minutes = (t - session_began) / 60
            fx = c * dx - s * dy + a.drift * minutes
            fy = s * dx + c * dy
            fh = heading + turn_to_phone + math.radians(a.yaw_drift) * minutes
            step = travelled * 2 * math.pi / 0.7  # one step each 0.7 m
            height, pitch, roll = 1.35 + 0.02 * math.sin(step), math.radians(-12) + 0.02 * math.sin(step / 2), 0.03 * math.sin(step / 2)
            found = a.place and t - session_began >= a.find_place
            if found:
                # In the saved place the frame is the place's, wherever the session began: no origin of its own.
                px, py = place.floor(x, y)
                ph = heading + place.turn + math.radians(a.yaw_drift) * minutes
                position, q = camera_pose(px + a.drift * minutes, py, ph, height - EYE, pitch, roll)
            else:
                position, q = camera_pose(fx, fy, fh, height, pitch, roll)
            expected = None
            if found and map_place:  # where the marker should stand, from the map's matrix
                expected = map_place.pose(position, (math.cos(ph), 0.0, -math.sin(ph)))

            limited = any(at <= t < at + n for at, n in a.limited)
            silent = any(at <= t < at + n for at, n in a.silence)
            if a.front:
                front = fixed_front
            elif a.place:
                front = floor.front(*expected) if (floor and expected) else None
            else:
                front = floor.front(x, y, heading) if floor else None
            looking = a.place and not found
            now_state = "silent" if silent else "limited" if limited else "finding the place" if looking else "in the place" if found else "tracking"
            if now_state != state:
                state = now_state
                print(f"{t:6.1f} s  {state}", flush=True)
            if not silent and random.random() * 100 >= a.drop:
                message = {
                    "v": 1, "t": "pose", "seq": seq, "session": session, "ts": round(1000 + t, 6), "wall": round(time.time(), 6),
                    "p": [round(v, 6) for v in position], "q": [round(v, 7) for v in q],
                    "track": "limited:relocalizing" if looking else "limited:insufficient_features" if limited else "normal",
                    "map": "relocalized" if found else "none", "front": front,
                }  # fmt: skip
                if found and a.place_id:
                    message["place"] = a.place_id
                send(message)
            seq += 1  # a pose that did not go out still uses up its seq
            read_acks(t)
            if a.need_ack is not None and t - (acks["last"] if acks["last"] is not None else 0.0) > a.need_ack:
                print(f"{t:6.1f} s  --need-ack: no ack from medbot for {a.need_ack:g} s", flush=True)
                return 3
            if t >= next_hello:
                next_hello = t + 1.0
                if not silent:
                    send({"v": 1, "t": "hello", "session": session, "device": "fake-phone", "app": "bench", "rate": a.rate, "mount": "landscape_right"})
                where = "room" if a.place else "map"
                line = f"{t:6.1f} s  truth: {where} x {x:+.2f} y {y:+.2f} heading {math.degrees(heading) % 360:5.1f} deg  front {front}"
                if expected:
                    line += f"  marker should be at map x {expected[0]:+.2f} y {expected[1]:+.2f} heading {math.degrees(expected[2]) % 360:5.1f} deg"
                line += f"  ack heard {acks['heard']}/s" if acks["said"] else "  no ack" if acks["said"] is False else ""
                print(line, flush=True)
            tick += 1
            if not any(at <= t < at + n for at, n in a.stand):
                travelled += a.speed / a.rate
            time.sleep(max(0.0, began + tick / a.rate - time.monotonic()))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
