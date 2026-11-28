"""A robot on a flat floor, to try the watchdog without Cerber.

`Floor` is the robot: it takes body velocities, as the Lite3's controller
does, and keeps a position. `SimRun` puts the real watchdog
(onboard/medbot_watchdog.py) between a laptop and that robot. The laptop
is heard only where there is coverage, so walking out of it loses the link,
and walking back in finds it again. Time is a fake clock: a minute of
walking runs in milliseconds.

This shows the watchdog's logic. It does not show how the real Lite3 walks:
the knobs on `Floor` are guesses until they are measured on the robot.

By default the floor is an open plane and the coverage is whatever the
caller says (medbot.floor.coverage: an edge some metres ahead). With a
`SpaceWorld` it is the one space every simulation shares (issue #32,
medbot.space): the robot starts at the space's start, its body cannot
enter a wall of the closed map, and the link is there where the twin's
signal model says the access point is heard.

The Floor also keeps the robot's leg odometry (`Floor.odometry`): its true
movement, scaled (`odom_scale`), drifting (`odom_yaw_drift`) and jittered
(`odom_noise`). With `SimRun(odom_hz=...)` the watchdog hears it as it hears
onboard/odom_bridge.py with --odom-link, so its walk back goes by odometry.
"""

from __future__ import annotations

import collections
import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from .lite3 import AUTO_MODE, HEARTBEAT, RELAY_PING, command, simple
from .onboard import load_watchdog

wd = load_watchdog()

if TYPE_CHECKING:
    from .space import Space

STEP_S = 0.02
LAPTOP, CONTROLLER = ("laptop", 1), ("controller", 43893)
JETSON = ("jetson", 43992)  # where the simulated odometry comes from
STILL = 1e-3  # below this the robot stands


@dataclass
class Floor:
    """A robot on a flat floor. It holds the last speed it was given, like the controller."""

    x: float = 0.0
    y: float = 0.0
    heading: float = 0.0
    lag_s: float = 0.0  # how slowly the real speed follows the asked one
    back_gain: float = 1.0  # the part of a backward speed the robot really does
    yaw_drift: float = 0.0  # rad/s it turns by itself while it moves
    noise: float = 0.0  # spread of each speed, as a part of it
    seed: int = 0
    world: SpaceWorld | None = None  # None: an open plane. Else the space's walls stop the robot (SpaceWorld.floor)
    odom_scale: float = 1.0  # the leg odometry's ground per true ground (1: it measures exactly)
    odom_yaw_drift: float = 0.0  # rad/s the odometry's yaw drifts by itself while the robot moves
    odom_noise: float = 0.0  # m: jitter on each odometry reading, one sigma (not summed up)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        self._odom_rng = random.Random(self.seed + 7919)  # its own: odometry noise leaves the walk's noise as it was
        self._asked = (0.0, 0.0, 0.0)
        self._real = (0.0, 0.0, 0.0)
        self._odom = (self.x, self.y, self.heading)  # the odom frame starts at the true pose
        self.bumped = False  # the last step was stopped by a wall of the world

    def command(self, vx: float, vy: float, yaw: float) -> None:
        """m/s and rad/s in the robot's own frame, yaw positive to the left."""
        self._asked = (vx, vy, yaw)

    def step(self, dt: float) -> None:
        if self.lag_s > 0:
            k = min(1.0, dt / self.lag_s)
            self._real = tuple(r + (a - r) * k for r, a in zip(self._real, self._asked))
        else:
            self._real = self._asked
        vx, vy, yaw = self._real
        if max(abs(vx), abs(vy), abs(yaw)) < STILL:
            return
        if vx < 0:
            vx *= self.back_gain
        if self.noise:
            vx, vy, yaw = (v * (1 + self._rng.gauss(0, self.noise)) for v in (vx, vy, yaw))
        yaw += self.yaw_drift
        mid = self.heading + yaw * dt / 2  # the same forwards and backwards: an ideal robot retraces exactly
        dx = (vx * math.cos(mid) - vy * math.sin(mid)) * dt
        dy = (vx * math.sin(mid) + vy * math.cos(mid)) * dt
        x0, y0 = self.x, self.y
        if self.world is None:
            self.x += dx
            self.y += dy
        else:
            self._walk(dx, dy)
        self.heading += yaw * dt
        self._odometry(self.x - x0, self.y - y0, mid, yaw * dt, dt)

    def _odometry(self, dx: float, dy: float, mid: float, turn: float, dt: float) -> None:
        """The odometry follows the true step, in the robot's own frame: scaled, its yaw drifting. Against a
        wall it counts what the body did, not what the legs did: a guess, as the wall is."""
        bx = dx * math.cos(mid) + dy * math.sin(mid)
        by = -dx * math.sin(mid) + dy * math.cos(mid)
        ox, oy, oh = self._odom
        turn += self.odom_yaw_drift * dt
        omid = oh + turn / 2
        k = self.odom_scale
        self._odom = (ox + k * (bx * math.cos(omid) - by * math.sin(omid)), oy + k * (bx * math.sin(omid) + by * math.cos(omid)), oh + turn)

    def odometry(self) -> tuple[float, float, float]:
        """The leg odometry's pose (x, y, yaw to the left) in its odom frame, which starts at the true start pose."""
        x, y, h = self._odom
        if self.odom_noise:
            x += self._odom_rng.gauss(0, self.odom_noise)
            y += self._odom_rng.gauss(0, self.odom_noise)
        return x, y, h

    def _walk(self, dx: float, dy: float) -> None:
        """Move in pieces of half a cell at most, so no wall is stepped over. A piece into a wall is not made:
        the robot stops right there, as a robot that bumps into it. That is a guess: whether the real Lite3
        stops, slides along, pushes or falls at a wall is not known. It may still turn on the spot."""
        n = max(1, math.ceil(math.hypot(dx, dy) / (self.world.grid.res / 2)))
        self.bumped = False
        for _ in range(n):
            x, y = self.x + dx / n, self.y + dy / n
            if not self.world.allows(self.x, self.y, x, y):
                self.bumped = True
                return
            self.x, self.y = x, y


class SpaceWorld:
    """A space (medbot.space, issue #32) as the walk back's world: the same one the twin walks in.

    * Where the robot is: it starts at the space's start (exactly there, yaw too). Its body is a
      circle of `radius` metres, the twin's robot by default, and the walls are the closed map
      (`Space.closed()`): every cell not floor. A step that would bring the body closer to a wall
      than `radius`, and closer than it is now, is not made (`Floor._walk`). So it can still walk
      away from a wall it starts close to.
    * The link: the twin's signal model (medbot.twin.signal, not a copy): dBm from the space's
      access point (the start when it has none), with the walls on the straight line counted on
      the closed map as the twin counts them (runs of 10 cm or more, at most 3 of them). The link
      is lost where the rounded dBm is `lost_dbm` or lower: the twin's SIGNAL_STOP_DBM (-88), where
      it stops with "link". Nothing is smoothed and there is no re-arming: at each place the link
      is there or it is not. A model, not a measurement; the dBm of the real wifi are not known.
    """

    def __init__(self, space: Space, radius: float | None = None, lost_dbm: float | None = None):
        import numpy as np

        from .twin import params, signal
        from .twin.grid import FLOOR, Grid

        closed = space.closed()
        h, w = closed.walls.shape
        self.space = space
        self.walls = closed.walls  # (height, width) bool, row 0 the top row
        self.grid = Grid(np.where(closed.walls, signal.IN_THE_WAY, FLOOR).astype(np.uint8), w, h, closed.resolution, *closed.origin)
        self.radius = params.ROBOT_RADIUS_M if radius is None else float(radius)
        self.lost_dbm = params.SIGNAL_STOP_DBM if lost_dbm is None else float(lost_dbm)
        self.start = space.start
        self.access_point = space.access_point if space.access_point is not None else (space.start.x, space.start.y)
        self._gap = self.grid.gap(self.radius)
        self._measure = signal.measure
        self._walls = lambda a, b: signal.walls_between(self.grid, a, b)

    def floor(self, **knobs) -> Floor:
        """A Floor at the space's start, in these walls. `knobs`: Floor's lag_s, back_gain, yaw_drift, noise, seed, odom_*."""
        return Floor(x=self.start.x, y=self.start.y, heading=math.radians(self.start.yaw_deg), world=self, **knobs)

    def clearance(self, x: float, y: float) -> float:
        """Metres from the cell of (x, y) to the nearest wall, exact up to the radius. 0 off the map."""
        c, r = self.grid.cell(x, y)
        return float(self._gap[r, c]) if self.grid.inside(c, r) else 0.0

    def allows(self, x0: float, y0: float, x1: float, y1: float) -> bool:
        """May the robot step from (x0, y0) to (x1, y1)? Not into a wall's reach, unless it is no closer than now."""
        there = self.clearance(x1, y1)
        return there >= self.radius - 1e-9 or there >= self.clearance(x0, y0)

    def signal(self, x: float, y: float) -> tuple[float, int]:
        """(dBm not rounded, walls on the line) at (x, y), as the twin measures them."""
        return self._measure(self._walls, self.access_point, (x, y))

    def covered(self, x: float, y: float) -> bool:
        """Is the link there at (x, y)?"""
        return round(self.signal(x, y)[0]) > self.lost_dbm

    def weakest(self, every_m: float = 0.25) -> tuple[float, float, float]:
        """(dBm, x, y): the weakest signal where the robot's body fits, in the area of the start, looked at every `every_m`."""
        import numpy as np

        mask = self.grid.mask(self.radius)
        rows, cols = np.nonzero(mask.ok[1:-1, 1:-1])
        if not len(rows):
            return (self.signal(self.start.x, self.start.y)[0], self.start.x, self.start.y)
        xs = self.grid.origin_x + (cols + 0.5) * self.grid.res
        ys = self.grid.origin_y + (self.grid.height - rows - 0.5) * self.grid.res
        near = int(np.argmin(np.hypot(xs - self.start.x, ys - self.start.y)))
        mine = mask.area[rows + 1, cols + 1] == mask.area[rows[near] + 1, cols[near] + 1]
        k = max(1, round(every_m / self.grid.res))
        mine &= (rows % k == 0) & (cols % k == 0)
        return min((self.signal(float(x), float(y))[0], float(x), float(y)) for x, y in zip(xs[mine], ys[mine]))

    def walls_png(self) -> bytes:
        """The closed map's walls as a PNG, row 0 the top row: walls grey and opaque, floor clear."""
        import io

        import numpy as np
        from PIL import Image

        rgba = np.zeros((*self.walls.shape, 4), dtype=np.uint8)
        rgba[self.walls] = (128, 128, 124, 255)
        out = io.BytesIO()
        Image.fromarray(rgba, "RGBA").save(out, "PNG", optimize=True)
        return out.getvalue()


class OdomFeed:
    """The robot's leg odometry as onboard/odom_bridge.py sends it: the Floor's `odometry()`, `hz` times a
    second, each datagram `delay_s` late. `cut`: the odometry stops (the bridge or the topic is gone)."""

    def __init__(self, floor: Floor, dog, hz: float = 25.0, delay_s: float = 0.0):
        self.floor = floor
        self.dog = dog
        self.every = 1.0 / hz
        self.delay_s = delay_s
        self.cut = False
        self.seq = 0
        self._next = 0.0
        self._late: collections.deque = collections.deque()

    def __call__(self, t: float) -> None:
        if not self.cut and t + 1e-9 >= self._next:
            self._next = max(self._next + self.every, t)
            self.seq += 1
            x, y, yaw = self.floor.odometry()
            self._late.append((t + self.delay_s, wd.odom_datagram(self.seq, t, x, y, yaw)))
        while self._late and self._late[0][0] <= t + 1e-9:
            self.dog.on_odom(self._late.popleft()[1], JETSON)


class OdomPort:
    """The watchdog's --odom-link socket in a simulation: it only needs to exist (nothing is sent on it)."""

    def getsockname(self):
        return JETSON

    def close(self) -> None:
        pass


class SimRun:
    """The real watchdog, a Floor, and a laptop that is heard only inside the coverage.

    `odom_hz`: the watchdog also hears the Floor's leg odometry (--odom-link), that often, each reading
    `odom_delay_s` late; `self.odom.cut = True` stops it. None (default): no odometry, as before."""

    def __init__(self, floor: Floor, covered: Callable[[float, float], bool], odom_hz: float | None = None, odom_delay_s: float = 0.0,
                 **watchdog_options):  # fmt: skip
        self.floor = floor
        self.covered = covered
        self.cut = False  # True: the laptop is gone, wherever the robot is
        self.acked_state: int | None = None  # the state in the last ack that reached the laptop
        self.t = 0.0
        self._steps = 0
        self._beats = 0
        self._axes = {wd.VX: 0.0, wd.VY: 0.0, wd.YAW: 0.0}
        if odom_hz:
            watchdog_options.setdefault("odom_sock", OdomPort())
        self.dog = wd.Watchdog(None, CONTROLLER, clock=lambda: self.t, sock=self, **{"walk_back": True, **watchdog_options})
        self.odom = OdomFeed(floor, self.dog, odom_hz, odom_delay_s) if odom_hz else None

    @property
    def linked(self) -> bool:
        return not self.cut and self.covered(self.floor.x, self.floor.y)

    # --- the watchdog's socket ---------------------------------------------------

    def sendto(self, frame: bytes, address) -> None:
        if address == CONTROLLER:
            if len(frame) == wd.VELOCITY.size:
                code, _, _, value = wd.VELOCITY.unpack(frame)
                self._axes[code] = value
                self.floor.command(self._axes[wd.VX], self._axes[wd.VY], -self._axes[wd.YAW])  # the wire's yaw is flipped
        elif self.linked:
            self.acked_state = wd.ACK.unpack(frame)[3] & 0xFF  # the high byte is the leg of a walk back

    def getsockname(self):
        return ("sim", 43990)

    def close(self) -> None:
        pass

    # --- the laptop --------------------------------------------------------------

    def send(self, datagram: bytes) -> None:
        """One datagram from the laptop. It arrives only where there is coverage."""
        if self.linked:
            self.dog.on_datagram(datagram, LAPTOP)

    def drive(self, seconds: float, vx: float = 0.0, vy: float = 0.0, yaw: float = 0.0) -> None:
        """The laptop holds this speed (m/s, rad/s, yaw positive to the left), ten commands a second."""

        def frames() -> list[bytes]:
            self._beats += 1
            return [simple(HEARTBEAT, self._beats), simple(AUTO_MODE), *command(vx, vy, yaw)]

        self._run(seconds, frames, every=5)

    def idle(self, seconds: float) -> None:
        """The laptop sends nothing but its ping, every 0.2 s."""
        self._run(seconds, lambda: [RELAY_PING], every=10)

    def _run(self, seconds: float, frames: Callable[[], list[bytes]], every: int) -> None:
        for i in range(round(seconds / STEP_S)):
            if i % every == 0:
                for datagram in frames():
                    self.send(datagram)
            self._steps += 1
            self.t = self._steps * STEP_S
            self.dog.tick()
            self.floor.step(STEP_S)
            if self.odom is not None:
                self.odom(self.t)
