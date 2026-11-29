#!/usr/bin/env python3
"""A stand-in for Cerber on this laptop, to try medbot with the robot off.

It does two things:
  * listens on UDP 127.0.0.1:43893 and prints every command, decoded;
  * publishes a moving test picture (ffmpeg testsrc, H.264, "STAND-IN CAMERA"
    on it when ffmpeg has drawtext) to medbot's MediaMTX at
    rtsp://127.0.0.1:8554/fake.

    uv run medbot --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake   # terminal 1
    uv run scripts/fake-robot.py                                         # terminal 2

The test picture goes into medbot's MediaMTX, so it appears once medbot runs.

With --floor it is also the robot's computer: it runs the real watchdog, with
the walk back on (issue #11), and a simulated robot on a floor where the link
ends --edge metres ahead. Walk out of the coverage from the medbot page and
watch what the robot does, on http://127.0.0.1:8001.

    uv run scripts/fake-robot.py --floor                                                          # terminal 1
    uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2

With --space the floor is the space every simulation shares (issue #32,
docs/mapping.md section 8): the robot starts at its start, stops at the
walls of its closed map, and the link is the twin's signal model from its
access point, lost at -88 dBm or lower as the twin's (--lost-dbm).

    uv run scripts/fake-robot.py --floor --space spaces/space-v1 --lost-dbm -70

With --odom the watchdog also hears the simulated robot's leg odometry, as it
hears onboard/odom_bridge.py with --odom-link on Cerber, and walks back by
it. --back-gain and --floor-lag-s make the simulated robot walk as Cerber did
(farther backwards than asked; slow to follow), --odom-scale and --odom-noise
make the odometry imperfect. Its log says which way each walk back went.

    uv run scripts/fake-robot.py --floor --odom --back-gain 1.35 --floor-lag-s 0.3

With --reports-to or --phone-to it is also a robot with a pose (off by
default; docs/autonomy.md). It turns the velocity commands into movement the
way the real one does as far as we know: only in auto mode, only while
commands keep coming. It sends:
  * --reports-to HOST:PORT  the controller's state reports in the vendor's
    format (code 2305, with joint-less IMU and pad frames mixed in), at
    --report-hz. The pose in them is odometry: it starts at --odom-start and
    can drift (--drift-scale, --drift-yaw) and jitter (--noise).
  * --phone-to HOST:PORT    "medbot phone pose v1" as a phone on its back
    would, with its own drift (--phone-scale, --phone-drift-yaw), short
    tracking losses (--phone-loss), a session reset (--phone-reset-at) and
    something in the way ahead (--phone-obstacle, the optional "front" key).
    With --phone-sectors the poses also carry the app's "ahead" report: 9
    sectors, made 10 times a second from the things in the true world
    (--phone-thing X,Y,R) and a person who steps in from the side
    (--phone-person AFTER,AHEAD,SIDE,SPEED). The room's walls are not in it.
    With --phone-place TURN,X,Y it is the app after "Load saved place": the
    poses say "map":"relocalized" and are in the saved place's frame, laid in
    the true world as scripts/fake-phone.py lays it (--place-frame there).
    The true world is then fake-phone.py's room, and a map made from
    fake-phone.py --write-scan with the same frame fits it.
The true pose never goes on the wire. --truth-log FILE writes it to a file.

    uv run scripts/fake-robot.py --port 43950 --no-camera --quiet \\
        --reports-to 127.0.0.1:43951 --start 10,5.2,180 --drift-yaw 2 --truth-log truth.csv
"""

import argparse
import math
import random
import select
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

NAMES = {320: "vx", 325: "vy", 321: "yaw(-)"}
SIMPLE = {0x21010202: "STAND/SIT", 0x21010C03: "auto-mode", 0x21010C02: "MANUAL-MODE", 0x21040001: "heartbeat"}


def decode(d: bytes) -> str:
    if len(d) == 20:
        code, size, kind, value = struct.unpack("<iiid", d)
        return f"{NAMES.get(code, code)}={value:+.3f}"
    if len(d) == 12:
        code, value, _ = struct.unpack("<III", d)
        return f"{SIMPLE.get(code, hex(code))}" + (f"#{value}" if code == 0x21040001 else "")
    return f"?{d.hex()}"


TEST_PICTURE = "testsrc2=size=1280x720:rate=30"
# The words on the test picture, so nobody takes it for the robot's camera. drawtext needs an ffmpeg
# built with it (libfreetype) and a font it can find: without them the picture goes without words.
STAND_IN_WORDS = "drawtext=text='STAND-IN CAMERA':fontsize=64:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=16:x=(w-text_w)/2:y=h-text_h-48"


def picture_source(ffmpeg: str) -> str:
    """The lavfi source: the test picture with the words on it when this ffmpeg can draw them, else without."""
    with_words = f"{TEST_PICTURE},{STAND_IN_WORDS}"
    try:
        r = subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", with_words, "-frames:v", "1", "-f", "null", "-"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return TEST_PICTURE
    return with_words if r.returncode == 0 else TEST_PICTURE


def camera() -> None:
    """Publish the test picture, and again whenever ffmpeg ends (medbot not up yet, or restarted)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("no ffmpeg on PATH: commands only, no picture", file=sys.stderr)
        return
    picture = picture_source(ffmpeg)
    while True:
        subprocess.run([
            ffmpeg, "-loglevel", "error", "-re", "-f", "lavfi", "-i", picture,
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
            "-profile:v", "baseline", "-bf", "0", "-g", "30",
            "-f", "rtsp", "-rtsp_transport", "tcp", "rtsp://127.0.0.1:8554/fake",
        ], stderr=subprocess.DEVNULL)  # fmt: skip
        time.sleep(1.0)


def _pose(text: str) -> tuple[float, float, float]:
    x, y, deg = (float(v) for v in text.split(","))
    return x, y, math.radians(deg)


def _address(text: str) -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    return host, int(port)


class StandIn:
    """A robot with a pose. Commands in (the vendor's frames), odometry and phone poses out.

    The true pose is on the map (metres, radians). The reports carry the
    odometry pose, the phone frames carry the phone's own estimate: each
    starts somewhere else and drifts its own way.
    """

    def __init__(
        self, *, start=(0.0, 0.0, 0.0), odom_start=(0.0, 0.0, 0.0), drift_scale=1.0, drift_yaw=0.0, noise=0.0,
        cmd_timeout_s=0.5, response_s=0.15, require_auto=True, seed=0, back_gain=1.0,
        phone_scale=1.0, phone_drift_yaw=0.0, phone_loss=None, phone_reset_at=None,
        phone_mount=(0.0, 0.0, 0.0), phone_height=0.45, phone_tilt=0.0, phone_obstacle=None, phone_front_free=None, phone_front_cut=None,
        phone_place=None, phone_place_id=None, phone_sectors=False, phone_things=(), phone_person=None, phone_jump=None,
    ):  # fmt: skip
        from medbot.nav.pose import Pose2D  # only in pose mode: the plain stand-in needs nothing from medbot

        self.P = Pose2D
        self.true = Pose2D(*start)
        self.odom = Pose2D(*odom_start)
        self.drift_scale, self.drift_yaw, self.noise = drift_scale, drift_yaw, noise  # drift_yaw: radians per metre walked
        self.cmd_timeout_s, self.response_s, self.require_auto = cmd_timeout_s, response_s, require_auto
        self.back_gain = back_gain  # ground walked backwards per m/s asked: Cerber did 1.14-1.20 at 0.3 m/s (2026-11-28)
        self.rng = random.Random(seed)
        self.auto = False
        self.cmd = [0.0, 0.0, 0.0]  # vx, vy, yaw rate (left positive)
        self.cmd_at = -math.inf
        self.vel = [0.0, 0.0, 0.0]  # what the body really does
        self.walked = 0.0
        self.moved_at: float | None = None  # when it first moved
        self.stand_sit = 0  # how many stand/sit toggles came
        self.frames = 0
        self._at: float | None = None
        # the phone
        self.phone_scale, self.phone_drift_yaw = phone_scale, phone_drift_yaw
        self.phone_loss, self.phone_reset_at = phone_loss, phone_reset_at
        self.mount = Pose2D(*phone_mount)
        self.phone_height, self.phone_tilt = phone_height, phone_tilt
        # In a saved place (fake-phone.py's Place): the phone's frame is the place's, the same in every session.
        self.place = _fake_phone().Place(phone_place) if phone_place else None
        self.phone_map = "relocalized" if self.place else "none"  # a test may set "none": the place is not found
        self.phone_place_id = phone_place_id
        self._new_session()
        self.phone_frozen = None
        # (after, distance, length): something appears `distance` m ahead `after` s into the walk, for `length` s (0: it stays)
        self.phone_obstacle = phone_obstacle
        self.phone_front_free = phone_front_free  # "front" when nothing is in the way; None: the key is left out
        self.phone_front_cut = phone_front_cut  # "front" goes null this long after the first movement
        self.phone_jump = phone_jump  # (after, dx, dy): the phone's position jumps by (dx, dy) m on the map AFTER s into the walk, and stays there
        self._obstacle_from: float | None = None  # metres walked when it appeared
        # The app's "ahead" report (phone/README.md), from the true world: things are circles (x, y, radius) on the map.
        self.phone_sectors = phone_sectors
        self.phone_things = [tuple(t) for t in phone_things]
        # (after, ahead, side, speed): AFTER s into the walk a person stands AHEAD m in front of the robot and SIDE m to
        # its left (right if negative), and walks across at SPEED m/s until they stand on the robot's line.
        self.phone_person = phone_person
        self.person: list[float] | None = None  # [x, y, to_x, to_y] on the map
        self.person_at: float | None = None
        self._ahead: tuple[float, dict] | None = None  # (made at, report)

    def _new_session(self) -> None:
        import uuid

        if self.place is not None:
            # In a saved place a new session finds the same frame: the phone's belief goes on from the truth.
            self.phone = getattr(self, "phone", None) or self.true
        else:
            # ARKit: origin and heading are the camera's when the session starts. The camera looks along -z,
            # which is +Y on the session's floor (X = x, Y = -z): so the camera starts at (0, 0, 90 deg).
            self.phone = self.P(0.0, 0.0, math.pi / 2).then(self.mount.inverse())  # the robot's centre, as the phone believes
        self.session = str(uuid.UUID(int=self.rng.getrandbits(128)))
        self.seq = 0

    # --- commands in ---------------------------------------------------

    def command(self, data: bytes, now: float) -> None:
        self.frames += 1
        if len(data) == 20:
            code, _, _, value = struct.unpack("<iiid", data)
            if code in (320, 325, 321) and math.isfinite(value):
                self.cmd[{320: 0, 325: 1, 321: 2}[code]] = -value if code == 321 else value
                self.cmd_at = now
        elif len(data) == 12:
            code = struct.unpack("<III", data)[0]
            if code == 0x21010C03:
                self.auto = True
            elif code == 0x21010C02:
                self.auto = False
            elif code == 0x21010202:
                self.stand_sit += 1

    # --- time passes ---------------------------------------------------

    def advance(self, now: float) -> None:
        if self._at is None:
            self._at = now
            return
        dt, self._at = now - self._at, now
        if dt <= 0:
            return
        obeys = (self.auto or not self.require_auto) and now - self.cmd_at <= self.cmd_timeout_s
        target = self.cmd if obeys else (0.0, 0.0, 0.0)
        k = 1.0 if self.response_s <= 0 else min(1.0, dt / self.response_s)
        self.vel = [v + (t - v) * k for v, t in zip(self.vel, target)]
        vx, vy, w = self.vel
        if vx < 0:
            vx *= self.back_gain
        step = math.hypot(vx, vy) * dt
        if step > 1e-7 or abs(w) > 1e-4:
            if self.moved_at is None:
                self.moved_at = now
        self.walked += step
        self.true = self.true.then(self.P(vx * dt, vy * dt, w * dt))
        # what the legs and the IMU believe
        s = self.drift_scale
        self.odom = self.odom.then(self.P(vx * dt * s, vy * dt * s, w * dt + self.drift_yaw * step))
        # what the phone believes
        s = self.phone_scale
        self.phone = self.phone.then(self.P(vx * dt * s, vy * dt * s, w * dt + self.phone_drift_yaw * step))

    # --- reports out ---------------------------------------------------

    def report(self) -> bytes:
        from medbot.nav import reports

        n = self.noise
        seen = self.P(self.odom.x + self.rng.gauss(0, n), self.odom.y + self.rng.gauss(0, n), self.odom.yaw + self.rng.gauss(0, n / 2)) if n else self.odom
        # The state numbers are placeholders: the real ones are not known yet.
        return reports.encode(seen, vel_body=(self.vel[0], self.vel[1], 0.0), yaw_rate=self.vel[2], battery=87.0, z=0.32,
                              basic_state=6, motion_state=1 if self.auto else 0)  # fmt: skip

    def other_frames(self) -> list[bytes]:
        """The other kinds the controller sends to the same port: a reader must not take them for the state."""
        from medbot.nav import reports

        imu = reports.IMU.pack(reports.IMU_CODE, 40, 1, self.frames, 0.0, 0.0, math.degrees(self.odom.yaw), 0.0, 0.0, self.vel[2], 0.0, 0.0, 9.81)
        return [imu, reports.HANDLE.pack(reports.HANDLE_CODE, 48, 1, 0.0, 0.0, 0.0, *self.vel), reports.JOINT.pack(reports.JOINT_CODE, 96, 1, *([0.0] * 12))]

    # The app's sectors: as phone/MedbotPhone/Wire/AheadSectors.swift makes them, from circles instead of depth.
    SECTORS, SPAN_DEG, REACH_M, PERSON_R = 9, 32.6, 5.0, 0.2
    AHEAD_EVERY_S, PICTURE_S = 0.1, 0.05  # a report each 0.1 s; the depth picture is 0.05 s old when it is made

    def _move_person(self, now: float, since_move: float | None) -> None:
        if self.phone_person is None or since_move is None:
            return
        after, ahead, side, speed = self.phone_person
        if self.person is None:
            if since_move < after:
                return
            t = self.true  # the robot's line now: the person crosses it AHEAD m in front
            c, s = math.cos(t.yaw), math.sin(t.yaw)
            self.person = [t.x + c * ahead - s * side, t.y + s * ahead + c * side, t.x + c * ahead, t.y + s * ahead]
            self.person_at = now
            print(f"person steps in: from {self.person[0]:.2f},{self.person[1]:.2f} to {self.person[2]:.2f},{self.person[3]:.2f}"
                  f" (true frame), the robot at {t.x:.2f},{t.y:.2f}", flush=True)  # fmt: skip
            return
        x, y, tx, ty = self.person
        step = speed * (now - self.person_at)
        self.person_at = now
        d = math.hypot(tx - x, ty - y)
        if d > 1e-9:
            k = min(1.0, step / d)
            self.person[0], self.person[1] = x + (tx - x) * k, y + (ty - y) * k

    def things(self) -> list[tuple[float, float, float]]:
        out = list(self.phone_things)
        if self.person is not None:
            out.append((self.person[0], self.person[1], self.PERSON_R))
        return out

    def sectors(self) -> dict:
        """The "ahead" report for the camera's true pose now."""
        cam = self.true.then(self.mount)
        n, half = self.SECTORS, math.radians(self.SPAN_DEG)
        step = 2 * half / n
        d: list[float | None] = [None] * n
        for x, y, r in self.things():
            dx, dy = x - cam.x, y - cam.y
            c, s = math.cos(-cam.yaw), math.sin(-cam.yaw)
            fx, fy = c * dx - s * dy, s * dx + c * dy  # in the camera's frame: forward, left
            dist = math.hypot(fx, fy)
            if fx <= 0 or dist - r > self.REACH_M:
                continue
            b = math.atan2(fy, fx)
            w = math.asin(min(1.0, r / dist)) if dist > r else math.pi / 2
            for i in range(n):
                hi = half - i * step
                lo = hi - step
                if b - w <= hi and b + w >= lo:  # the circle is in this sector
                    near = max(0.05, dist - r)
                    d[i] = near if d[i] is None else min(d[i], near)
        return {"v": 1, "span": [self.SPAN_DEG, -self.SPAN_DEG], "d": [None if v is None else round(v, 2) for v in d],
                "seen": [round(v, 2) if v is not None else self.REACH_M for v in d], "c": [0.9] * n, "ok": True, "why": None}  # fmt: skip

    def phone_frame(self, now: float, since_start: float) -> bytes:
        from medbot.nav import phone

        if self.phone_reset_at is not None and since_start >= self.phone_reset_at:
            self.phone_reset_at = None
            self._new_session()
        lost = self.phone_loss is not None and since_start % self.phone_loss[0] >= self.phone_loss[0] - self.phone_loss[1]
        if lost:
            self.phone_frozen = self.phone_frozen or self.phone  # tracking limited: the pose stands still
        elif self.phone_frozen is not None:
            self.phone_frozen = None
        front = ... if self.phone_front_free is None else self.phone_front_free  # the key is left out unless asked for
        since_move = None if self.moved_at is None else now - self.moved_at
        if self.phone_obstacle is not None:
            after, distance, length = self.phone_obstacle
            front = None if self.phone_front_free is None else self.phone_front_free
            if since_move is not None and since_move >= after and (length <= 0 or since_move < after + length):
                if self._obstacle_from is None:
                    self._obstacle_from = self.walked
                front = round(max(0.05, distance - (self.walked - self._obstacle_from)), 3)  # it gets closer as the robot walks on
        if self.phone_front_cut is not None and since_move is not None and since_move >= self.phone_front_cut:
            front = None  # the depth reading is gone: the key says null
        cam = (self.phone_frozen or self.phone).then(self.mount)
        if self.phone_jump is not None and since_move is not None and since_move >= self.phone_jump[0]:
            cam = self.P(cam.x + self.phone_jump[1], cam.y + self.phone_jump[2], cam.yaw)  # a relocalisation: the estimate moves at once
        if self.place is not None:  # from the true world (the room) into the saved place's frame
            fx, fy = self.place.floor(cam.x, cam.y)
            cam = self.P(fx, fy, cam.yaw + self.place.turn)
        half = (cam.yaw - math.pi / 2) / 2
        yaw_q = (0.0, math.sin(half), 0.0, math.cos(half))
        tilt_q = (math.sin(self.phone_tilt / 2), 0.0, 0.0, math.cos(self.phone_tilt / 2))  # camera looking up by phone_tilt
        ax, ay, az, aw = yaw_q
        bx, by, bz, bw = tilt_q
        q = (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)
        height = self.phone_height - (_fake_phone().EYE if self.place is not None else 0.0)
        relocalized = self.phone_map == "relocalized"
        track = "limited:insufficient_features" if lost else "normal" if (relocalized or self.place is None) else "limited:relocalizing"
        ahead = None
        if self.phone_sectors:
            self._move_person(now, since_move)
            if self._ahead is None or now - self._ahead[0] >= self.AHEAD_EVERY_S:
                self._ahead = (now, self.sectors())
            made, report = self._ahead
            ahead = {**report, "age": round(self.PICTURE_S + now - made, 3)}
            if lost:
                ahead = {**ahead, "ok": False, "why": "tracking", "d": [None] * self.SECTORS}
        frame = phone.encode(self.seq, self.session, since_start, (cam.x, height, -cam.y), q, track, self.phone_map, wall=time.time(), front=front,
                             place=self.phone_place_id if relocalized else None, ahead=ahead)  # fmt: skip
        self.seq += 1
        return frame


def _fake_phone():
    """scripts/fake-phone.py as a module: its Place and EYE are the one definition of the bench's saved place."""
    import importlib.util
    from pathlib import Path

    if "fake_phone_for_robot" not in sys.modules:
        spec = importlib.util.spec_from_file_location("fake_phone_for_robot", Path(__file__).with_name("fake-phone.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules["fake_phone_for_robot"]


class Runner(threading.Thread):
    """Runs a StandIn on real UDP sockets. A thread, so tests can hold one; main() just joins it."""

    def __init__(
        self, robot: StandIn, *, host="127.0.0.1", port=0, reports_to=None, report_hz=100.0, phone_to=None, phone_hz=30.0,
        truth_log=None, reports_cut_after=None, phone_cut_after=None, quiet=True, tick_s=0.005,
    ):  # fmt: skip
        super().__init__(daemon=True)
        self.robot = robot
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))
        self.port = self.sock.getsockname()[1]
        self.out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # reports leave from another port, like the controller's
        self.reports_to, self.report_hz, self.phone_to, self.phone_hz = reports_to, report_hz, phone_to, phone_hz
        self.truth_log, self.quiet, self.tick_s = truth_log, quiet, tick_s
        self.reports_cut_after, self.phone_cut_after = reports_cut_after, phone_cut_after  # seconds after the first movement
        self.reports_on = self.phone_on = True
        self.received: list[bytes] = []  # every command datagram, for tests
        self._halt = threading.Event()

    def stop(self) -> None:
        self._halt.set()
        self.join(2.0)
        self.sock.close()
        self.out.close()

    def _send(self, data: bytes, to) -> None:
        try:
            self.out.sendto(data, to)
        except OSError:
            pass  # nobody listens: a real controller would not care either

    def run(self) -> None:
        r = self.robot
        t0 = time.monotonic()
        next_report = next_phone = next_truth = t0
        n_report = 0
        log = open(self.truth_log, "w") if self.truth_log else None
        if log:
            log.write("t,x,y,yaw,odom_x,odom_y,odom_yaw,auto,stand_sit,vx,vy,w\n")
        try:
            while not self._halt.is_set():
                ready, _, _ = select.select([self.sock], [], [], self.tick_s)
                now = time.monotonic()
                while ready:
                    try:
                        data = self.sock.recv(64)
                    except OSError:
                        break
                    self.received.append(data)
                    r.command(data, now)
                    if not self.quiet:
                        print(f"{now - t0:8.3f}  {decode(data)}", flush=True)
                    ready, _, _ = select.select([self.sock], [], [], 0)
                r.advance(now)
                after_move = None if r.moved_at is None else now - r.moved_at
                if self.reports_cut_after is not None and after_move is not None and after_move >= self.reports_cut_after:
                    self.reports_on = False
                if self.phone_cut_after is not None and after_move is not None and after_move >= self.phone_cut_after:
                    self.phone_on = False
                if self.reports_to and now >= next_report:
                    next_report = max(next_report + 1.0 / self.report_hz, now - 0.05)
                    if self.reports_on:
                        n_report += 1
                        self._send(r.report(), self.reports_to)
                        for extra in r.other_frames()[: 1 if n_report % 2 else 3]:
                            self._send(extra, self.reports_to)
                if self.phone_to and now >= next_phone:
                    next_phone = max(next_phone + 1.0 / self.phone_hz, now - 0.05)
                    if self.phone_on:
                        self._send(r.phone_frame(now, now - t0), self.phone_to)
                if log and now >= next_truth:
                    next_truth = now + 0.05
                    log.write(f"{now - t0:.3f},{r.true.x:.4f},{r.true.y:.4f},{r.true.yaw:.4f},{r.odom.x:.4f},{r.odom.y:.4f},{r.odom.yaw:.4f},"
                              f"{int(r.auto)},{r.stand_sit},{r.vel[0]:.3f},{r.vel[1]:.3f},{r.vel[2]:.3f}\n")  # fmt: skip
                    log.flush()
        finally:
            if log:
                log.close()


def main() -> None:
    p = argparse.ArgumentParser(description="A stand-in for Cerber on this laptop.")
    p.add_argument("--port", type=int, default=43893, help="UDP port for commands (default: 43893, the robot's)")
    p.add_argument("--no-camera", action="store_true", help="no test picture")
    p.add_argument("--quiet", action="store_true", help="do not print every command")
    g = p.add_argument_group("a robot with a pose (off unless --reports-to or --phone-to is given)")
    g.add_argument("--reports-to", type=_address, metavar="HOST:PORT", help="send the controller's state reports here")
    g.add_argument("--report-hz", type=float, default=100.0, help="state reports a second (default 100: ASSUMED, the vendor's rate is not known)")
    g.add_argument("--start", type=_pose, default=(0.0, 0.0, 0.0), metavar="X,Y,DEG", help="the true pose on the map at the start")
    g.add_argument("--odom-start", type=_pose, default=(0.0, 0.0, 0.0), metavar="X,Y,DEG", help="what the odometry says at the start")
    g.add_argument("--drift-scale", type=float, default=1.0, help="odometry distance per true metre (1.05: it counts 5 %% too much)")
    g.add_argument("--drift-yaw", type=float, default=0.0, metavar="DEG_PER_M", help="odometry heading error per metre walked")
    g.add_argument("--noise", type=float, default=0.0, metavar="M", help="jitter on each reported position, one sigma")
    g.add_argument("--cmd-timeout", type=float, default=0.5, metavar="S", help="it stops this long after the last velocity (ASSUMED)")
    g.add_argument("--response", type=float, default=0.15, metavar="S", help="how fast the body follows a new velocity (Cerber: about 0.3)")
    g.add_argument("--back-gain", type=float, default=1.0, help="ground walked backwards per m/s asked (Cerber: 1.14-1.20 at 0.3 m/s); also the --floor robot's")
    g.add_argument("--reports-cut-after", type=float, metavar="S", help="the reports stop this long after the first movement")
    g.add_argument("--phone-to", type=_address, metavar="HOST:PORT", help="send 'medbot phone pose v1' here")
    g.add_argument("--phone-hz", type=float, default=30.0)
    g.add_argument("--phone-scale", type=float, default=1.0, help="the phone's distance per true metre")
    g.add_argument("--phone-drift-yaw", type=float, default=0.0, metavar="DEG_PER_M", help="the phone's heading error per metre")
    g.add_argument("--phone-loss", type=lambda t: tuple(float(v) for v in t.split(",")), metavar="EVERY,LENGTH", help="tracking is 'limited' for LENGTH s every EVERY s")
    g.add_argument("--phone-reset-at", type=float, metavar="S", help="the phone starts a new session at this time")
    g.add_argument("--phone-cut-after", type=float, metavar="S", help="the phone goes silent this long after the first movement")
    g.add_argument("--phone-mount", type=_pose, default=(0.0, 0.0, 0.0), metavar="FWD,LEFT,DEG", help="the camera against the robot's centre")
    g.add_argument("--phone-tilt", type=float, default=0.0, metavar="DEG", help="the camera looks up by this much")
    g.add_argument("--phone-obstacle", type=lambda t: tuple(float(v) for v in t.split(",")), metavar="AFTER,DISTANCE,LENGTH",
                   help="the phone's 'front' key: something DISTANCE m ahead, AFTER s into the walk, for LENGTH s (0: it stays)")  # fmt: skip
    g.add_argument("--phone-jump-at", type=lambda t: tuple(float(v) for v in t.split(",")), metavar="AFTER,DX,DY",
                   help="the phone's position jumps by DX, DY metres on the map AFTER s into the walk, and stays there (a relocalisation)")  # fmt: skip
    g.add_argument("--phone-front-free", type=float, metavar="M", help="the phone's 'front' key when nothing is in the way, e.g. 6 (default: the key is left out)")
    g.add_argument("--phone-front-cut-after", type=float, metavar="S", help="'front' becomes null this long after the first movement: the depth reading is lost")
    g.add_argument("--phone-sectors", action="store_true", help="the poses carry the app's 'ahead' report (9 sectors), 10 a second, from --phone-thing and --phone-person")
    g.add_argument("--phone-thing", action="append", default=[], type=lambda t: tuple(float(v) for v in t.split(",")), metavar="X,Y,R",
                   help="with --phone-sectors: a round thing on the map, centre X,Y and radius R in metres; again for more")  # fmt: skip
    g.add_argument("--phone-person", type=lambda t: tuple(float(v) for v in t.split(",")), metavar="AFTER,AHEAD,SIDE,SPEED",
                   help="with --phone-sectors: AFTER s into the walk a person (0.2 m radius) stands AHEAD m in front and SIDE m to the left, and walks onto the robot's line at SPEED m/s")  # fmt: skip
    g.add_argument("--phone-place", metavar="TURN,X,Y", help="in a saved place: relocalized poses in the place's frame, as fake-phone.py --place-frame lays it")
    g.add_argument("--phone-place-id", metavar="UUID", help='with --phone-place: send "place" with the poses')
    g.add_argument("--truth-log", metavar="FILE", help="write the TRUE pose here, 20 times a second (it is never sent)")
    g.add_argument("--seed", type=int, default=0)
    f = p.add_argument_group("a floor with a coverage edge, to watch the walk back after a lost link (off unless --floor)")
    f.add_argument("--floor", action="store_true", help="run the watchdog here, with a simulated robot behind it; medbot goes to --relay 127.0.0.1:43990")
    f.add_argument("--edge", type=float, default=2.0, metavar="M", help="the link ends this far ahead of the start")
    f.add_argument("--strip", type=float, default=0.0, metavar="M", help="only a strip this wide is dead, coverage again behind it")
    f.add_argument("--pause-ms", type=int, default=2000, help="silence after the stop before the walk back")
    f.add_argument("--space", metavar="PATH", help="the floor is this space (its folder, its .space.json or a map's YAML): walls, start, access point")
    f.add_argument("--lost-dbm", type=float, metavar="DBM", help="with --space: the link is lost at this signal or lower (default: the twin's, -88)")
    f.add_argument("--floor-lag-s", type=float, default=0.0, metavar="S", help="how slowly the floor robot's speed follows a command (Cerber: about 0.3)")
    f.add_argument("--odom", action="store_true", help="the watchdog hears the floor robot's leg odometry, 25 a second (--odom-link), and walks back by it")
    f.add_argument("--odom-scale", type=float, default=1.0, help="with --odom: the odometry's ground per true ground")
    f.add_argument("--odom-noise", type=float, default=0.0, metavar="M", help="with --odom: jitter on each odometry reading, one sigma")
    a = p.parse_args()
    if (a.space or a.lost_dbm is not None or a.odom or a.floor_lag_s) and not a.floor:
        p.error("--space, --lost-dbm, --floor-lag-s and --odom are for --floor")

    if not a.no_camera:
        threading.Thread(target=camera, daemon=True).start()
    if a.floor:
        from medbot.floor import run_floor

        world = None
        if a.space:
            from medbot.sim import SpaceWorld
            from medbot.space import load_space

            try:
                world = SpaceWorld(load_space(a.space), lost_dbm=a.lost_dbm)
            except ValueError as e:
                raise SystemExit(str(e)) from None
            s, (ax, ay) = world.start, world.access_point
            dbm, wx, wy = world.weakest()
            print(f"the floor is space {world.space.name}: start {s.x:.2f}, {s.y:.2f}, {s.yaw_deg:.0f} deg; access point {ax:.2f}, {ay:.2f}; "
                  f"the link is lost at {world.lost_dbm:.0f} dBm or lower", flush=True)  # fmt: skip
            print(f"the weakest signal the robot can walk to: {dbm:.0f} dBm at {wx:.2f}, {wy:.2f}"
                  + ("" if round(dbm) <= world.lost_dbm else " -- the link is never lost in this space; try --lost-dbm"), flush=True)  # fmt: skip
        elif a.lost_dbm is not None:
            p.error("--lost-dbm needs --space")
        t0 = time.monotonic()
        print("fake Cerber on a floor: start medbot with --relay 127.0.0.1:43990", flush=True)
        knobs = {"back_gain": a.back_gain, "lag_s": a.floor_lag_s, "odom_scale": a.odom_scale, "odom_noise": a.odom_noise}
        run_floor(("127.0.0.1", 43990), a.edge, a.strip, pause_s=a.pause_ms / 1000, space=world, floor_knobs=knobs, odom_hz=25.0 if a.odom else None,
                  on_frame=None if a.quiet else lambda d: print(f"{time.monotonic() - t0:8.3f}  {decode(d)}", flush=True))  # fmt: skip
        return
    if a.reports_to or a.phone_to:
        robot = StandIn(
            start=a.start, odom_start=a.odom_start, drift_scale=a.drift_scale, drift_yaw=math.radians(a.drift_yaw), noise=a.noise,
            cmd_timeout_s=a.cmd_timeout, response_s=a.response, seed=a.seed, back_gain=a.back_gain, phone_scale=a.phone_scale,
            phone_drift_yaw=math.radians(a.phone_drift_yaw), phone_loss=a.phone_loss, phone_reset_at=a.phone_reset_at,
            phone_mount=a.phone_mount, phone_tilt=math.radians(a.phone_tilt), phone_obstacle=a.phone_obstacle, phone_front_free=a.phone_front_free, phone_front_cut=a.phone_front_cut_after,
            phone_place=a.phone_place, phone_place_id=a.phone_place_id,
            phone_sectors=a.phone_sectors, phone_things=a.phone_thing, phone_person=a.phone_person, phone_jump=a.phone_jump_at,
        )  # fmt: skip
        runner = Runner(robot, port=a.port, reports_to=a.reports_to, report_hz=a.report_hz, phone_to=a.phone_to, phone_hz=a.phone_hz,
                        truth_log=a.truth_log, reports_cut_after=a.reports_cut_after, phone_cut_after=a.phone_cut_after, quiet=a.quiet)  # fmt: skip
        print(f"fake Cerber with a pose: commands on udp 127.0.0.1:{runner.port}, reports to {a.reports_to}, phone poses to {a.phone_to}", flush=True)
        try:
            runner.run()
        except KeyboardInterrupt:
            pass
        return

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", a.port))
    print(f"fake Cerber: commands on udp 127.0.0.1:{a.port}" + ("" if a.no_camera else ", picture to rtsp://127.0.0.1:8554/fake"), flush=True)
    t0 = time.monotonic()
    try:
        while True:
            data, _ = sock.recvfrom(64)
            if not a.quiet:
                print(f"{time.monotonic() - t0:8.3f}  {decode(data)}", flush=True)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
