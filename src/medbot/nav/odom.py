"""Source 4: the robot's leg odometry, from the ROS 2 topics on the robot's Jetson.

The Jetson publishes /leg_odom2 (nav_msgs/Odometry, odom -> base_link, about 80 a
second), /imu/data and /us_publisher/ultrasound_distance. onboard/jetson_odom_reader.py
subscribes to them and prints one JSON line 10 times a second:

    {"n": odometry messages so far, "st": the robot's stamp (s since its boot, or since 1970 once its clock is set),
     "x", "y", "z", "yaw": metres and radians in the odom frame,
     "vx", "vy", "wz": body velocity, "iyaw", "ax", "az", "gz": the IMU, "us": ultrasound m}

Any key but "n" can be missing (no message on that topic yet). Lines that do not
start with "{" are noise (a DDS notice, an SSH message) and are counted, not read.

medbot reads those lines from a stream (RobotOdom, --robot-odom SOURCE):
    a path   a file another program appends to; read from its end on, as tail -f
    -        medbot's stdin
    cmd:...  a command medbot starts and reads (the operator's own SSH command)
The source is set on the command line only. A cmd: command runs with no shell: its words are
split as a shell splits them (quotes work), and the first word is the program. For a pipe or
a ";", name a script ("cmd:sh odom.sh") or say the shell yourself ("cmd:sh -c '...'"). medbot does not start the command again when
it ends: the reader stops by itself after its time, and the page says so.

What the recording of 2026-11-28 showed, and the rules here:
  * The reader prints every 0.1 s even when no odometry came: the line repeats the
    last message with the same "n". Only a line whose "n" grew is fresh odometry.
    A lower "n" means the reader started again: the count starts again.
  * The Jetson's clock is wrong (1970): the time of a pose is its arrival on the laptop.
  * Lying, x = y = z = 0. Standing, z is about 0.32 m. The odom frame starts where the
    robot stood up. So a placement on the map belongs to one stand-up: it is dropped
    when the robot lies down, stands up again, or restarts (its stamp goes back).
    ASSUMED: only one stand-up was recorded. What x and y do when it lies down after
    a walk is not seen yet.
  * The odometry read 10-20 % shorter than the ultrasound on the one leg recorded, with
    no tape measure: so --robot-odom-scale (default 1.0) multiplies x and y.
  * The twist (vx...) stays non-zero while x and y stand still: it is not a "moving" signal.

This is not source 1 (reports.py): that one decodes the motion controller's own UDP
reports, which no one has seen from Cerber. This one reads the Jetson's ROS topics,
seen and recorded.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import shlex
import signal
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import HTTPException, Request

from ..phonepose import STALE_S as PHONE_STALE_S
from ..phonepose import Alignment, NotNow, wrap
from .phone import PhoneMount
from .pose import Pose2D, PoseSample

STALE_S = 1.0  # 10 lines a second over SSH; gaps of 1.4 s were seen once in 10 minutes, the 99th percentile is 0.27 s
STAND_Z = 0.15  # lying, z is 0; standing, about 0.32 m
MAX_LINE = 4096  # a line is about 230 bytes
MAX_N = 2**53
MAX_ABS = 1e6  # metres, radians, m/s: anything larger is not a reading
MAX_STAMP = 1e11  # "st" is seconds since the robot's boot, or since 1970 once its clock is set (seen 2026-11-28)
NUMBERS = ("st", "x", "y", "z", "yaw", "vx", "vy", "wz", "iyaw", "ax", "az", "gz", "us")
POSE = ("x", "y", "z", "yaw")
WALK_STEP_M = 0.02  # the walked distance grows in steps this long: a robot that stands and sways adds nothing
WALK_JUMP_M = 1.5  # a step this long between two fresh lines is not a walk (the robot walks at 0.6 m/s at most): not counted


class Noise(Exception):
    """A line that is not ours: it does not start with "{"."""


class BadLine(Exception):
    """A line that starts like ours but is not a reading."""


@dataclass(frozen=True)
class OdomLine:
    n: int
    st: float | None = None
    x: float | None = None
    y: float | None = None
    z: float | None = None
    yaw: float | None = None
    vx: float | None = None
    vy: float | None = None
    wz: float | None = None
    iyaw: float | None = None
    ax: float | None = None
    az: float | None = None
    gz: float | None = None
    us: float | None = None

    @property
    def has_pose(self) -> bool:
        return self.x is not None


def _small_int(text: str) -> int:
    if len(text) > 20:  # a float cannot hold it: float() would raise OverflowError
        raise ValueError("integer too long")
    return int(text)


def _refuse_constant(name: str):
    raise ValueError(f"{name} is not a number")


def parse(line: str | bytes) -> OdomLine:
    """One line of the reader. Raises Noise for a line that is not ours, BadLine for a broken one."""
    if isinstance(line, bytes):
        if len(line) > MAX_LINE:
            raise BadLine("line too long")
        try:
            line = line.decode("utf-8")
        except UnicodeDecodeError:
            raise BadLine("not UTF-8") from None
    text = line.strip()
    if not text.startswith("{"):
        raise Noise(text[:80])
    if len(text) > MAX_LINE:
        raise BadLine("line too long")
    try:
        obj = json.loads(text, parse_constant=_refuse_constant, parse_int=_small_int)
    except (ValueError, RecursionError) as e:
        raise BadLine(f"not JSON: {str(e)[:60]}") from None
    if not isinstance(obj, dict):
        raise BadLine("not a JSON object")
    n = obj.get("n")
    if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= MAX_N:
        raise BadLine('no "n", or not a count')
    values = {}
    for key in NUMBERS:
        v = obj.get(key)
        if v is None:
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or abs(v) > (MAX_STAMP if key == "st" else MAX_ABS):
            raise BadLine(f"{key} is not a reading")
        values[key] = float(v)
    present = [k in values for k in POSE]
    if any(present) and not all(present):
        raise BadLine("a pose needs x, y, z and yaw together")
    return OdomLine(n, **values)


SHELL_WORDS = {"|", "||", "&", "&&", ";", ">", ">>", "<", "2>", "2>&1"}


def command_argv(cmd: str) -> list[str]:
    """The words of a --robot-odom cmd: command, run with no shell. Raises ValueError that says what is wrong."""
    try:
        argv = shlex.split(cmd)
    except ValueError as e:
        raise ValueError(f"--robot-odom cmd: cannot split the command: {e}") from None
    if not argv:
        raise ValueError("--robot-odom cmd: the command is empty")
    if shell := [w for w in argv if w in SHELL_WORDS]:
        raise ValueError(
            f"--robot-odom cmd: {shell[0]!r} needs a shell, and medbot starts the command without one. "
            "Put the command in a script (cmd:sh odom.sh) or say the shell (cmd:sh -c '...')"
        )
    return argv


class RobotOdom:
    """The newest odometry, its age, standing or lying, and its place on the map.

    clock: time.monotonic on this laptop, the same clock as the phone's (phonepose).
    """

    def __init__(self, source: str | None = None, *, scale: float = 1.0, stand_z: float = STAND_Z, mount: PhoneMount | None = None, clock=time.monotonic) -> None:
        if not (math.isfinite(scale) and 0.1 <= scale <= 10):
            raise ValueError("the odometry scale must be between 0.1 and 10")
        self.source, self.scale, self.stand_z, self.clock = source, scale, stand_z, clock
        self.mount = mount or PhoneMount()
        self.kind = None if source is None else "cmd" if source.startswith("cmd:") else "stdin" if source == "-" else "file"
        self.argv = command_argv(source[4:]) if self.kind == "cmd" else None
        self.newest: OdomLine | None = None  # the newest line with fresh odometry
        self.at: float | None = None  # when it came
        self.heard_at: float | None = None  # when any line came
        self.lines = self.noise = self.invalid = self.repeats = self.restarts = self.stand_ups = 0
        self.last_error: str | None = None
        self.standing: bool | None = None
        self.alignment: Alignment | None = None
        self.placed_by: str | None = None
        self.dropped_why: str | None = None  # why the last placement was dropped
        self.walked = 0.0  # metres walked while standing, from the odometry (scaled), since medbot started
        self.turned_rad = 0.0  # radians turned while standing since the last placement or stand-up (OdomWithView)
        self._yaw: float | None = None
        self._walk_from: tuple[float, float] | None = None  # the odom-frame point the next step is measured from
        self.ended: str | None = None  # the command's end, for the operator
        self._n: int | None = None
        self._total = 0  # odometry messages, over the reader's restarts
        self._counts: deque[tuple[float, int]] = deque()
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None

    # --- the lines ---------------------------------------------------------------------

    def feed(self, line: str | bytes, now: float) -> OdomLine | None:
        """Take one line. Returns the reading when it is one (even a repeat), else None."""
        try:
            m = parse(line)
        except Noise:
            self.noise += 1
            return None
        except BadLine as e:
            self.invalid += 1
            self.last_error = str(e)
            return None
        self.lines += 1
        self.heard_at = now
        if self._n is None:
            grew = None  # the first line: nothing to compare with
        elif m.n < self._n:
            self.restarts += 1  # the reader started again: its count starts again, the robot's odom frame does not
            grew = m.n
        else:
            grew = m.n - self._n
        self._n = m.n
        if grew == 0:
            self.repeats += 1  # no odometry since the last line: not fresh
            return m
        if not m.has_pose:
            return m
        self._total += grew or 0
        if self.newest is not None and m.st is not None and self.newest.st is not None and m.st < self.newest.st - 1.0:
            self._drop("the robot restarted: its odometry starts again")
        standing = m.z > self.stand_z
        if self.standing is False and standing:
            self.stand_ups += 1
            self._drop("the robot stood up again: its odometry starts again from here")
        elif self.standing and not standing:
            self._drop("the robot lay down: its odometry starts again when it stands up")
        self.standing = standing
        self.newest, self.at = m, now
        self._walk(m)
        self._turn(m)
        self._counts.append((now, self._total))
        while len(self._counts) > 2 and self._counts[1][0] <= now - 1.0:
            self._counts.popleft()
        return m

    def _walk(self, m: OdomLine) -> None:
        """Add the step since the last counted point to the walked distance. Only while standing, in one odom frame."""
        if not self.standing:
            self._walk_from = None
            return
        here = (self.scale * m.x, self.scale * m.y)
        if self._walk_from is None:
            self._walk_from = here
            return
        step = math.hypot(here[0] - self._walk_from[0], here[1] - self._walk_from[1])
        if step >= WALK_JUMP_M:
            self._walk_from = here  # a jump: start again from here
        elif step >= WALK_STEP_M:
            self.walked += step
            self._walk_from = here

    def _turn(self, m: OdomLine) -> None:
        """Add the heading change since the last line to the angle turned since the placement (OdomWithView)."""
        if self._yaw is not None and self.standing:
            self.turned_rad += abs(wrap(m.yaw - self._yaw))
        self._yaw = m.yaw if self.standing else None

    def _drop(self, why: str) -> None:
        self._walk_from = None  # a new odom frame: the next step starts from its first point
        self.turned_rad, self._yaw = 0.0, None
        if self.alignment is not None:
            self.dropped_why = why
        self.alignment = self.placed_by = None

    def rate(self, now: float) -> float:
        """Odometry messages a second on the robot, over about the last second."""
        if len(self._counts) < 2 or now - self.at > STALE_S:
            return 0.0
        (t0, c0), (t1, c1) = self._counts[0], self._counts[-1]
        return (c1 - c0) / (t1 - t0) if t1 > t0 else 0.0

    def state(self, now: float) -> str:
        if self.at is None:
            return "none"
        return "fresh" if now - self.at <= STALE_S else "stale"

    # --- on the map --------------------------------------------------------------------

    def floor(self) -> tuple[float, float, float]:
        m = self.newest
        return self.scale * m.x, self.scale * m.y, m.yaw

    def map_pose(self) -> tuple[float, float, float] | None:
        """(x, y, heading) on the map, or None when not placed or lying."""
        if self.alignment is None or self.newest is None or not self.standing:
            return None
        return self.alignment.apply(self.floor())

    def why_not(self, now: float) -> str | None:
        """Why there is no position on the map now, for the operator; None when there is one."""
        if self.newest is None:
            return "no odometry from the robot yet"
        if self.state(now) == "stale":
            return f"no odometry for {now - self.at:.1f} s"
        if not self.standing:
            return "the robot is lying: its odometry starts when it stands up"
        if self.alignment is None:
            return 'not placed on the map: press "The robot is here" or "From the phone"'
        return None

    def _ready(self, now: float) -> None:
        if self.newest is None:
            raise NotNow("no odometry from the robot yet")
        if self.state(now) != "fresh":
            raise NotNow(f"the odometry is {now - self.at:.1f} s old")
        if not self.standing:
            raise NotNow("the robot is lying: its odometry starts again when it stands up, so place it after that")

    def set_alignment(self, x: float, y: float, heading: float, now: float, by: str = "operator") -> Alignment:
        """The robot stands at map (x, y), facing heading, now."""
        self._ready(now)
        self.alignment, self.placed_by, self.dropped_why = Alignment.from_here(self.floor(), (x, y, wrap(heading))), by, None
        self.turned_rad = 0.0  # placed: the turns count from here
        return self.alignment

    def place_from_phone(self, tracker, now: float) -> Alignment:
        """Take the phone's placed pose at this moment, the phone fixed on the robot as self.mount says."""
        self._ready(now)
        pose = tracker.pose
        if pose is None:
            raise NotNow("no pose from the phone")
        if now - tracker.at > PHONE_STALE_S:
            raise NotNow(f"the phone's pose is {now - tracker.at:.1f} s old")
        if pose.track != "normal":
            raise NotNow(f"the phone's tracking is {pose.track}")
        alignment, _, why = tracker.placed()
        if alignment is None:
            raise NotNow('the phone is not placed on the map yet: press "The robot is here" and click where it stands, that places the phone too' + (f" ({why})" if why else ""))
        robot, level = self.mount.floor_pose(pose.p, pose.q)
        if not level:
            raise NotNow("the phone looks too far up or down to give a heading")
        x, y, heading = alignment.apply((robot.x, robot.y, robot.yaw))
        return self.set_alignment(x, y, heading, now, by="phone")

    def snapshot(self, now: float) -> dict:
        m, a, pose = self.newest, self.alignment, self.map_pose()
        r = lambda v, k=4: None if v is None else round(v, k)  # noqa: E731
        return {
            "source": self.kind,  # file, stdin or cmd: never the command itself
            "state": self.state(now),  # none: nothing yet. fresh. stale: nothing for stale_after
            "age": None if self.at is None else round(now - self.at, 3),
            "stale_after": STALE_S,
            "rate": round(self.rate(now), 1),
            "standing": self.standing,
            "stand_z": self.stand_z,
            "stand_ups": self.stand_ups,
            "x": r(m and m.x), "y": r(m and m.y), "z": r(m and m.z), "yaw": r(m and m.yaw),  # the odom frame, as the robot sent them
            "us": r(m and m.us, 3),
            "scale": self.scale,
            "placed_by": self.placed_by,  # operator, phone or null
            "alignment": None if a is None else {"theta": a.theta, "x": a.tx, "y": a.ty, "source": self.placed_by},
            "not_placed_why": self.why_not(now),
            "dropped_why": self.dropped_why,
            "pose": None if pose is None else {"x": pose[0], "y": pose[1], "heading": pose[2]},
            "walked_m": round(self.walked, 2),  # walked while standing, from the odometry, since medbot started
            "lines": self.lines, "noise": self.noise, "invalid": self.invalid, "repeats": self.repeats, "restarts": self.restarts,
            "error": self.last_error,
            "ended": self.ended,
        }  # fmt: skip

    # --- the stream --------------------------------------------------------------------

    async def start(self) -> None:
        if self.source is not None:
            self._task = asyncio.create_task(self._run())

    def close(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)  # the whole group: no SSH stays behind
            except (ProcessLookupError, PermissionError):
                pass

    async def _run(self) -> None:
        try:
            if self.kind == "cmd":
                await self._from_command(self.argv)
            elif self.kind == "stdin":
                await self._from_stdin()
            else:
                await self._from_file(Path(self.source).expanduser())
        except asyncio.CancelledError:
            raise
        except Exception as e:  # the page says it; medbot goes on
            self.ended = f"the source failed: {type(e).__name__}: {e}"

    def _splitter(self):
        buf, skipping = bytearray(), False

        def take(chunk: bytes) -> None:
            nonlocal buf, skipping
            buf += chunk
            while True:
                i = buf.find(b"\n")
                if i < 0:
                    if len(buf) > MAX_LINE:
                        if not skipping:
                            self.invalid += 1
                            self.last_error = "line too long"
                        buf.clear()
                        skipping = True
                    return
                line = bytes(buf[:i])
                del buf[: i + 1]
                if skipping:
                    skipping = False
                    continue
                self.feed(line, self.clock())

        return take

    async def _from_command(self, argv: list[str]) -> None:
        # No shell: the operator's own words from medbot's command line (--robot-odom), never from a route.
        self._proc = proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, start_new_session=True
        )  # stderr: medbot's own, so the operator sees what SSH says
        take = self._splitter()
        while chunk := await proc.stdout.read(65536):
            take(chunk)
        code = await proc.wait()
        self.ended = f"the source ended (exit {code})"

    async def _from_stdin(self) -> None:
        loop, take, done = asyncio.get_running_loop(), self._splitter(), asyncio.Event()

        def pump() -> None:  # a thread of its own: a blocked read must not hold medbot's exit
            stream = sys.stdin.buffer
            while chunk := stream.read1(65536):
                loop.call_soon_threadsafe(take, chunk)
            loop.call_soon_threadsafe(done.set)

        threading.Thread(target=pump, name="robot-odom-stdin", daemon=True).start()
        await done.wait()
        self.ended = "stdin ended"

    async def _from_file(self, path: Path) -> None:
        take, f, ino = self._splitter(), None, None
        from_start = not path.exists()  # a file that comes later is new: all of it
        while True:
            if f is None:
                try:
                    f = path.open("rb")
                except FileNotFoundError:
                    await asyncio.sleep(0.5)
                    continue
                st = os.fstat(f.fileno())
                ino = st.st_ino
                if not from_start:
                    f.seek(0, os.SEEK_END)  # what is in the file is old: from its end on, as tail -f
            chunk = f.read(65536)
            if chunk:
                take(chunk)
                continue
            try:
                st = os.stat(path)
            except FileNotFoundError:
                st = None
            if st is None or st.st_ino != ino:
                f.close()
                f, from_start = None, True  # replaced: open the new one from its start
                continue
            if st.st_size < f.tell():
                f.seek(0)  # cut short: it starts again
            await asyncio.sleep(0.1)


def add_routes(app, guard, robot: RobotOdom | None, phone=None) -> None:
    """"The robot is here", "From the phone" and forgetting the placement. /api/pose carries the robot's block.

    phone: medbot's PhonePose, for "From the phone". Behind the same guard as medbot's other routes.
    """

    def the_robot(request: Request) -> RobotOdom:
        guard(request)
        if robot is None:
            raise HTTPException(404, "no robot odometry: start medbot with --robot-odom")
        return robot

    @app.post("/api/pose/robot/alignment")
    async def robot_here(request: Request) -> dict:
        """"The robot is here": {"x", "y", "heading"} on the map (metres, radians)."""
        o = the_robot(request)
        try:
            body = await request.json()
            x, y, heading = (float(body[k]) for k in ("x", "y", "heading"))
            if not all(math.isfinite(v) and abs(v) < MAX_ABS for v in (x, y, heading)) or any(isinstance(body[k], bool) for k in ("x", "y", "heading")):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            raise HTTPException(422, "give x, y and heading as numbers") from None
        try:
            o.set_alignment(x, y, heading, o.clock())
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"robot": o.snapshot(o.clock())}

    @app.post("/api/pose/robot/alignment/phone")
    async def robot_from_phone(request: Request) -> dict:
        """Place the robot where the placed phone says it is, now (the phone fixed on the robot, --phone-mount)."""
        o = the_robot(request)
        if phone is None:
            raise HTTPException(404, "not listening for the phone: start medbot with --phone-pose")
        try:
            o.place_from_phone(phone.tracker, o.clock())
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"robot": o.snapshot(o.clock())}

    @app.delete("/api/pose/robot/alignment")
    async def robot_forget(request: Request) -> dict:
        o = the_robot(request)
        o.alignment = o.placed_by = None
        return {"robot": o.snapshot(o.clock())}


class PlacedOdom:
    """For the walker (nav): the robot's odometry as placed on the map. A pose source like PlacedPhone.

    Not a fallback behind the phone: the follower ends a walk when its source's frame changes,
    so a switch from one source to the other mid-walk would end the walk anyway.
    """

    name = "the robot's leg odometry, placed on the map"
    max_age_s = STALE_S

    def __init__(self, odom: RobotOdom) -> None:
        self.odom = odom
        self.why_not: str | None = "no odometry from the robot yet"

    def latest(self) -> PoseSample | None:
        o = self.odom
        if o.newest is None:
            self.why_not = "no odometry from the robot yet"
            return None
        pose = o.map_pose()
        if pose is None:
            self.why_not = o.why_not(o.clock()) or "not placed"
            return None
        self.why_not = None
        a = o.alignment
        frame = f"map, odometry placed by {o.placed_by} ({a.theta:.6f}, {a.tx:.4f}, {a.ty:.4f}) after stand-up {o.stand_ups}"
        return PoseSample(Pose2D(*pose), o.at, ok=True, quality="standing", frame=frame)

    def anchor(self):
        from .pose import MapAnchor

        sample = self.latest()
        return None if sample is None else MapAnchor(Pose2D(0, 0, 0), Pose2D(0, 0, 0), sample.frame)


class OdomWithView:
    """For a walk with --walk-pose odom: the position from the odometry (PlacedOdom), the report ahead from the phone.

    Measured on Cerber (2026-11-29): in four turns of 360 deg on the spot the odometry closed within 1 deg and
    5-13 cm, and the phone's ARKit position ended 1.1 to 10.9 m from its start (its heading within 1-6 deg), with its
    tracking "normal" for a whole turn. So in a turn on the spot the phone gives the corridor check its sectors
    ahead and nothing else. The report keeps its own time and tracking (view_at, view_ok): nav.guard ages it from
    when it came, and no fresh report still means no walk.
    """

    def __init__(self, odom: RobotOdom, phone, slide_per_90_m: float = 0.05) -> None:
        self.placed, self.phone, self.slide_per_90_m = PlacedOdom(odom), phone, slide_per_90_m
        self.name = "the robot's leg odometry, placed on the map (the phone for the view ahead)"
        self.max_age_s = PlacedOdom.max_age_s
        # In a turn on the spot the robot slides more than its odometry says (measured once on Cerber, 2026-11-29: 17 cm
        # by hand in 360 deg, the odometry 5 cm), so the position grows less certain with the angle turned since the
        # placement (RobotOdom.turned_rad, from every line).

    @property
    def turned_rad(self) -> float:
        return self.placed.odom.turned_rad

    def uncertainty_m(self) -> float:
        """ASSUMED: slide_per_90_m (0.05 m) for each 90 deg turned since the placement, until measured again."""
        return self.slide_per_90_m * self.turned_rad / (math.pi / 2)

    @property
    def why_not(self) -> str | None:
        return self.placed.why_not

    def latest(self) -> PoseSample | None:
        s = self.placed.latest()
        if s is None:
            return None
        s = replace(s, sigma_m=self.uncertainty_m())
        p = self.phone.latest() if self.phone is not None else None
        if p is None:
            return replace(s, view_at=s.at, view_ok=False)  # no report: "no reading ahead from the phone"
        return replace(s, front_m=p.front_m, ahead=p.ahead, view_at=p.at, view_ok=p.ok)

    def anchor(self):
        return self.placed.anchor()
