#!/usr/bin/env python3
"""A stand-in for the Medbot Phone app, for the bench: it "walks" a path and sends its pose.

It speaks the real wire format, "medbot phone pose v1": one UDP datagram for
each pose, 30 a second, and a hello once a second. medbot cannot tell it from
the app. As the real phone does, it knows nothing of the map: each session
starts at its own origin, looking along its own -z. The operator sets "The
phone is here" on the page.

    uv run medbot --host 127.0.0.1 --no-video --map maps/scan-13-19-42.yaml --phone-pose 47800   # terminal 1
    uv run scripts/fake-phone.py --map maps/scan-13-19-42.yaml                                   # terminal 2

It prints where the walk starts on the map and which way it looks: set that
on the page. The path is in the map's metres. Without --path it is a loop
that fits the first real scan (scan-13-19-42).

Times (AT, SECONDS) are seconds from the start of the run.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import socket
import sys
import time
import uuid
from pathlib import Path

# A loop through the first real scan: the hall, the east room, back, the middle room, the south corridor, back.
FIRST_SCAN_LOOP = (
    "2.93,4.47 10.18,4.72 12.18,3.83 14.28,2.68 12.18,3.83 10.18,4.72 2.93,4.47 1.48,1.08 0.88,-0.62 1.18,-3.07 "
    "3.98,-4.07 4.63,-5.97 4.63,-10.12 4.63,-5.97 3.98,-4.07 1.18,-3.07 0.88,-0.62 1.48,1.08"
)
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
    a = p.parse_args()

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

    floor = None
    if a.map:
        try:
            floor = Floor(a.map)
        except ValueError as e:
            p.error(str(e))
        off = sum(floor.kind(*path.at(s / 10)[:2]) != floor.floor for s in range(int(path.length * 10)))
        if off:
            print(f"note: {off / 10:.1f} m of the {path.length:.1f} m path is not on seen floor of {a.map.name}", flush=True)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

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
            position, q = camera_pose(fx, fy, fh, 1.35 + 0.02 * math.sin(step), math.radians(-12) + 0.02 * math.sin(step / 2), 0.03 * math.sin(step / 2))

            limited = any(at <= t < at + n for at, n in a.limited)
            silent = any(at <= t < at + n for at, n in a.silence)
            front = fixed_front if a.front else floor.front(x, y, heading) if floor else None
            now_state = "silent" if silent else "limited" if limited else "tracking"
            if now_state != state:
                state = now_state
                print(f"{t:6.1f} s  {state}", flush=True)
            if not silent and random.random() * 100 >= a.drop:
                send({
                    "v": 1, "t": "pose", "seq": seq, "session": session, "ts": round(1000 + t, 6), "wall": round(time.time(), 6),
                    "p": [round(v, 6) for v in position], "q": [round(v, 7) for v in q],
                    "track": "limited:insufficient_features" if limited else "normal", "map": "none", "front": front,
                })  # fmt: skip
            seq += 1  # a pose that did not go out still uses up its seq
            if t >= next_hello:
                next_hello = t + 1.0
                if not silent:
                    send({"v": 1, "t": "hello", "session": session, "device": "fake-phone", "app": "bench", "rate": a.rate, "mount": "landscape_right"})
                print(f"{t:6.1f} s  truth: map x {x:+.2f} y {y:+.2f} heading {math.degrees(heading) % 360:5.1f} deg  front {front}", flush=True)
            tick += 1
            if not any(at <= t < at + n for at, n in a.stand):
                travelled += a.speed / a.rate
            time.sleep(max(0.0, began + tick / a.rate - time.monotonic()))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
