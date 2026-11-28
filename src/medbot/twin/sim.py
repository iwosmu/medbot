"""The twin: one simulated Cerber on the map, for every tab.

It takes the commands (goto, stop, teleport, scale), runs the simulation up
to the time it is told (`advance(now)`), and makes the messages of
docs/panel/CONTRACTS.md §4. It has no clock and no sockets of its own: the
server (api.py) or a test passes the time in and sends the messages out.

It is a simulation. Nothing here knows where the real robot is, and nothing
here can move it.
"""

from __future__ import annotations

import logging
import math
from typing import Callable

import numpy as np

from . import params, planner, signal
from .battery import Battery
from .body import Pose, moved, wrap
from .follower import Follower
from .grid import Grid, Mask

log = logging.getLogger("medbot.twin")

ROBOT = {"radius": params.ROBOT_RADIUS_M, "length": params.ROBOT_LENGTH_M, "width": params.ROBOT_WIDTH_M, "v_max": params.V_MAX_MPS, "w_max": params.W_MAX_RADPS}
SMOOTHING = 1.0 - math.exp(-params.STEP_S / params.SIGNAL_SMOOTH_S)  # how much of the way to the new signal one step goes
# A place counts as inside a cell from this far outside it, in cells: the sums that put the robot on a
# cell's edge may leave it a hair to either side. Far below anything the proof's checker could see.
EDGE = 1e-9


def _r(v: float, places: int) -> float:
    """Rounded for a message; a zero is written 0.0, never -0.0."""
    return round(v, places) + 0.0


def _number(v, name: str) -> float:
    """A place or an angle from a request. Raises ValueError: the caller answers 422, or "invalid" on the socket.

    Compared, never converted first: a whole number of 400 digits is a
    number to JSON and too large for a float, and math.isfinite raises on
    it. NaN and the infinities fail the comparison too. A number beyond
    the limit is a mistake, and as a place it has no cell to look at.
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not -params.MAX_METRES <= v <= params.MAX_METRES:
        raise ValueError(f"'{name}' must be a number, {params.MAX_METRES:,.0f} at most")
    return float(v)


class Twin:
    def __init__(
        self,
        floor_map: dict | None = None,
        *,
        now: float = 0.0,
        emit: Callable[[str, dict], None] | None = None,
        access_point: Callable[[], tuple[float, float] | None] | None = None,
        walls: signal.WallCount | None = None,
    ):
        """floor_map is what medbot.app.load_map returns, or None. `now` is the caller's clock, in seconds.

        `walls` answers "how many walls between A and B" for the signal
        model. With none it is the map's own count (signal.walls_between):
        runs of in-the-way cells, furniture too.
        """
        self.grid = Grid.from_map(floor_map) if floor_map else None
        if walls is None and self.grid is not None:
            grid = self.grid
            walls = lambda a, b: signal.walls_between(grid, a, b)  # noqa: E731
        self._walls_between = walls
        self._emit = emit
        self._access_point = access_point
        self.mask: Mask | None = None  # the cells allowed for the robot's radius
        self.area = 0  # the number of the area the robot is in; 0 with no map, or no allowed cell at all
        self.pose = Pose(0.0, 0.0, params.START_YAW_RAD if self.grid else 0.0)
        self._places: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        if self.grid is not None:
            self.mask = self.grid.mask(params.ROBOT_RADIUS_M)
            self.grid.mask(params.COMFORT_CLEARANCE_M)  # made now, not at the first click
            # The start: the allowed cell nearest to map (0, 0) in the largest area.
            self.area = self.mask.largest()
            near = self._nearest(0.0, 0.0, self.area)
            if near is not None:
                self.pose = Pose(near[0], near[1], params.START_YAW_RAD)
        self.home = (self.pose.x, self.pose.y)  # the access point's place until a tag says another

        self.battery = Battery()
        self.scale = 1
        self.seq = 0
        self.steps = 0  # of simulated time, since the start
        self.odometer = 0.0
        self.walkable_rev = 1
        self.mode = "idle"
        self.v = self.w = 0.0
        self.follower: Follower | None = None  # there while a walk is under way
        self.goal: tuple[float, float] | None = None
        self.path_id: int | None = None
        self.path: dict | None = None  # the walk's "path" message
        self.outbox: list[dict] = []  # messages for every tab, oldest first; the server empties it
        self._own_ids = 0

        self._clock = now
        self._owed = 0.0  # simulated seconds not yet run: less than one step
        self.sockets = 0  # open /ws/twin sockets
        self._alone_since: float | None = None  # when the last one closed
        self._watched = False  # did a socket see this walk?
        self._used = False  # has anybody opened the panel or commanded the twin? The battery counts from then
        self._battery_low_said = False
        self._signal_low_said = False
        self._link_armed = True  # a "link" stop is for a drop: after one, not again until the signal was good again
        self._ap = self.home
        self._dbm, self._walls = signal.measure(self._walls_between, self._ap, self.home)  # _dbm is the smoothed one; the first is taken as it is

    # --- the log and the access point: other packages' code, so nothing of theirs may stop the twin ---

    def _say(self, kind: str, data: dict) -> None:
        """One line for the mission log. Each says it is of the simulation, as the state's battery and signal do:
        a log taken away as a file must not read as if the robot had walked, or its link had been measured."""
        if self._emit is None:
            return
        try:
            self._emit(kind, data | {"source": "sim"})
        except Exception:
            log.exception("the mission log refused %s", kind)

    def _find_access_point(self) -> None:
        self._ap = self.home
        if self._access_point is None:
            return
        try:
            place = self._access_point()
            if place is not None:
                self._ap = (_number(place[0], "x"), _number(place[1], "y"))
        except Exception:
            log.exception("no access point from the incidents")

    # --- places ---

    def _nearest(self, x: float, y: float, area: int | None) -> tuple[float, float, float] | None:
        """The centre of the allowed cell nearest to (x, y), and how far it is. area None: in any area."""
        if area == 0:
            return None
        key = -1 if area is None else area
        if key not in self._places:
            rows, cols = np.nonzero(self.mask.ok[1:-1, 1:-1] if area is None else self.mask.area[1:-1, 1:-1] == area)
            self._places[key] = (self.grid.origin_x + (cols + 0.5) * self.grid.res, self.grid.origin_y + (self.grid.height - rows - 0.5) * self.grid.res)
        xs, ys = self._places[key]
        if len(xs) == 0:
            return None
        d2 = (xs - x) ** 2 + (ys - y) ** 2
        i = int(d2.argmin())
        return float(xs[i]), float(ys[i]), math.sqrt(float(d2[i]))

    def standing_cell(self, x: float, y: float) -> tuple[int, int] | None:
        """An allowed cell that (x, y) is in, or None: the robot may not stand there.

        On the edge between two cells it is in both, and one allowed cell is enough (grid.py).
        """
        u, v = self.grid.to_cells(x, y)
        cells = {(math.floor(u + du), math.floor(v + dv)) for du in (0.0, -EDGE, EDGE) for dv in (0.0, -EDGE, EDGE)}
        for c, r in sorted(cells, key=lambda cell: cell != (math.floor(u), math.floor(v))):
            if self.mask.at(c, r):
                return c, r
        return None

    def may_stand(self, x: float, y: float) -> bool:
        """The follower's own look, at every step: is the robot's centre in an allowed cell?"""
        return self.standing_cell(x, y) is not None

    def _aim(self, x: float, y: float, area: int | None) -> tuple[float, float, bool] | tuple[str, dict | None]:
        """Where a click may send the robot: (x, y, snapped), or (why not, the nearest place that would do)."""
        c, r = self.grid.cell(x, y)
        if self.mask.at(c, r) and (area is None or self.mask.area_at(c, r) == area):
            return x, y, False
        near = self._nearest(x, y, area)
        if near is not None and near[2] <= params.SNAP_DISTANCE_M:
            return near[0], near[1], True
        if not self.grid.inside(c, r):
            reason = "out_of_map"
        else:  # floor that is too near to something, or in another area, is "unreachable"
            reason = {0: "unknown", 2: "occupied"}.get(int(self.grid.cells[r, c]), "unreachable")
        return reason, None if near is None else {"x": round(near[0], 3), "y": round(near[1], 3)}

    def _rejected(self, what: str, id: int | None, x: float, y: float, reason: str, nearest: dict | None) -> dict:
        self._say("twin.rejected", {"what": what, "x": round(x, 3), "y": round(y, 3), "reason": reason})
        return {"t": "rejected", "id": id, "reason": reason, "nearest": nearest}

    # --- commands, from any tab ---

    def goto(self, x, y, id: int | None = None) -> dict:
        """Walk to (x, y). Answers the "path" message, or "rejected": then a walk under way goes on."""
        x, y = round(_number(x, "x"), 3), round(_number(y, "y"), 3)  # the millimetre the messages carry
        self._used = True
        if id is None:
            self._own_ids += 1
            id = self._own_ids
        if self.grid is None:
            return self._rejected("goto", id, x, y, "no_map", None)
        aim = self._aim(x, y, self.area) if self.area else ("unreachable", None)
        if len(aim) == 2:
            return self._rejected("goto", id, x, y, *aim)
        goal, snapped = (aim[0], aim[1]), aim[2]
        start = (self.pose.x, self.pose.y)
        cell = self.standing_cell(*start)
        # Comfort first, then the robot's own radius.
        route = planner.plan(self.grid, start, cell, goal, (params.COMFORT_CLEARANCE_M, params.ROBOT_RADIUS_M)) if cell else None
        if route is None:  # the goal is in the robot's area, so this is not expected
            return self._rejected("goto", id, x, y, "unreachable", None)
        if self.follower is not None:
            self.outbox.append({"t": "stopped", "reason": "replaced"})
        self.follower = Follower(route.points)
        self.goal, self.path_id = goal, id
        self.mode = "walking" if self.follower.command(self.pose, params.STEP_S)[0] > 0 else "turning"
        self._watched = self.sockets > 0
        if round(self._dbm) <= params.SIGNAL_STOP_DBM:  # it starts where the signal is gone: no drop to stop for
            self._link_armed = False
        metres, turning = self.follower.left(self.pose)
        self.path = {
            "t": "path", "id": id, "points": [[round(px, 3), round(py, 3)] for px, py in route.points],
            "length_m": round(route.length, 2), "eta_s": round(metres / params.V_MAX_MPS + turning / params.W_MAX_RADPS),
            "snapped": snapped, "goal": {"x": round(goal[0], 3), "y": round(goal[1], 3)},
        }  # fmt: skip
        self.outbox.append(self.path)
        self._say("twin.goto", {"id": id, "x": self.path["goal"]["x"], "y": self.path["goal"]["y"], "snapped": snapped, "length_m": self.path["length_m"], "clearance": route.clearance})
        return self.path

    def stop(self, reason: str = "operator") -> dict:
        """Speed zero now, the path gone. Every tab hears it when a walk ended, or when the operator asked."""
        self._used = True
        walking = self.follower is not None
        self.follower = self.goal = self.path_id = self.path = None
        self.v = self.w = 0.0
        self.mode = "blocked" if reason == "blocked" else "idle"
        message = {"t": "stopped", "reason": reason}
        if walking or reason == "operator":
            self.outbox.append(message)
        place = {"x": round(self.pose.x, 3), "y": round(self.pose.y, 3)}
        if reason == "arrived":
            self._say("twin.arrived", place | {"odometer_m": round(self.odometer, 2)})
        elif reason == "blocked":
            self._say("twin.blocked", place)
        elif reason != "replaced":
            self._say("twin.stopped", {"reason": reason} | place)
        return message

    def teleport(self, x, y, yaw=0.0) -> dict | None:
        """Put the robot at (x, y), or on the nearest allowed cell within the snap distance. None, or "rejected"."""
        x, y, yaw = _number(x, "x"), _number(y, "y"), wrap(_number(yaw, "yaw"))
        self._used = True
        if self.grid is None:
            return self._rejected("teleport", None, x, y, "no_map", None)
        aim = self._aim(x, y, None)
        if len(aim) == 2:
            return self._rejected("teleport", None, x, y, *aim)
        if self.follower is not None:  # the walk ends where it was: the operator did it
            self.outbox.append({"t": "stopped", "reason": "operator"})
        self.follower = self.goal = self.path_id = self.path = None
        self.v = self.w = 0.0
        self.mode = "idle"
        self.pose = Pose(aim[0], aim[1], yaw)
        area = self.mask.area_at(*self.standing_cell(aim[0], aim[1]))
        if area != self.area:  # another connected area: the page draws the walkable cells again
            self.area = area
            self.walkable_rev += 1
        # Put down somewhere else: the signal of that place at once, nothing to smooth from.
        self._find_access_point()
        self._dbm, self._walls = signal.measure(self._walls_between, self._ap, (self.pose.x, self.pose.y))
        self._say("twin.teleport", {"x": round(aim[0], 3), "y": round(aim[1], 3), "yaw": round(yaw, 3), "snapped": aim[2]})
        return None

    def set_scale(self, value) -> bool:
        """Simulated time runs this many times faster. False when it is not one of 1, 2, 4, 8."""
        if isinstance(value, bool) or value not in params.SCALES:
            return False
        self._used = True
        self.scale = int(value)
        return True

    # --- who watches ---

    def socket_opened(self) -> None:
        self.sockets += 1
        self._used = True
        self._alone_since = None
        if self.follower is not None:
            self._watched = True

    def socket_closed(self, now: float) -> None:
        self.sockets = max(0, self.sockets - 1)
        if self.sockets == 0:
            self._alone_since = now

    # --- time ---

    @property
    def time(self) -> float:
        """Simulated seconds since the start."""
        return self.steps * params.STEP_S

    def start(self, now: float) -> None:
        """The caller's clock starts here: nothing is run for the time before it."""
        self._clock = now

    def advance(self, now: float) -> None:
        """Run the simulation up to the caller's `now`: whole steps of simulated time, the rest is kept."""
        passed = min(now - self._clock, params.MAX_CATCH_UP_S)  # a held-up server does not make the twin leap
        self._clock = now
        if passed <= 0:
            return
        # Nobody watching. In real seconds: it is about the operator, not about the robot.
        if self.follower is not None and self._watched and self.sockets == 0 and self._alone_since is not None and now - self._alone_since >= params.SILENCE_STOP_S:
            self.stop("silent")
        self._find_access_point()
        self._owed += passed * self.scale
        steps = int(self._owed / params.STEP_S + 1e-9)
        self._owed -= steps * params.STEP_S
        for _ in range(steps):
            self._step()

    def _step(self) -> None:
        """One step of simulated time."""
        dt = params.STEP_S
        self.v = self.w = 0.0
        if self.follower is not None:
            v, w = self.follower.command(self.pose, dt)
            to = moved(self.pose, v, w, dt)
            # The path's lines were checked when it was planned. This looks again, at each step.
            if not self.may_stand(to.x, to.y):
                self.stop("blocked")
            else:
                self.odometer += math.hypot(to.x - self.pose.x, to.y - self.pose.y)
                self.pose, self.v, self.w = to, v, w
                self.mode = "walking" if v > 0 else "turning"
                if self.follower.done(to):
                    self.stop("arrived")
        # The battery counts from the first page or command: a medbot left running with nobody at the
        # panel must not show a half-empty pack to the first one who opens it.
        if self._used:
            self.battery.use(self.v, dt)
        self.steps += 1
        if not self._battery_low_said and self.battery.pct <= params.BATTERY_LOW_PCT:
            self._battery_low_said = True
            self._say("battery.low", {"pct": round(self.battery.pct, 1), "used_wh": round(self.battery.used_wh, 2)})

        # The signal, smoothed over simulated time: behind furniture the count of walls changes every few centimetres.
        now, self._walls = signal.measure(self._walls_between, self._ap, (self.pose.x, self.pose.y))
        self._dbm += (now - self._dbm) * SMOOTHING
        rssi = round(self._dbm)
        if rssi >= params.SIGNAL_LOW_DBM:
            self._signal_low_said = False
        elif not self._signal_low_said:  # once for each drop
            self._signal_low_said = True
            self._say("signal.low", {"rssi": rssi, "walls": self._walls, "x": round(self.pose.x, 3), "y": round(self.pose.y, 3)})
        # The link is gone: stop, as #2 does to the real robot. Once for each drop: a walk the operator
        # starts from in there is let go on, else the twin could never be walked out again. The next
        # stop waits until the signal was good again, so one dead place stops a walk once.
        if rssi > params.SIGNAL_LINK_REARM_DBM:
            self._link_armed = True
        elif rssi <= params.SIGNAL_STOP_DBM and self._link_armed:
            self._link_armed = False
            if self.follower is not None:
                self.stop("link")

    # --- messages ---

    def hello(self) -> dict:
        return {"t": "hello", "v": 1, "robot": ROBOT, "scale": self.scale}

    def state(self) -> dict:
        """A new "state" message: where the twin is now."""
        self.seq += 1
        return {
            "t": "state", "seq": self.seq, "ts": round(self.time, 2),
            "pose": {"x": _r(self.pose.x, 3), "y": _r(self.pose.y, 3), "yaw": _r(self.pose.yaw, 4)},
            "v": _r(self.v, 3), "w": _r(self.w, 3), "mode": self.mode,
            "goal": None if self.goal is None else {"x": round(self.goal[0], 3), "y": round(self.goal[1], 3)},
            "path_id": self.path_id, "odometer_m": round(self.odometer, 2), "scale": self.scale, "walkable_rev": self.walkable_rev,
            "battery": self.battery.report(self.v), "signal": signal.report(self._dbm, self._walls),
        }  # fmt: skip

    def walkable(self) -> bytes:
        """One byte for each cell, the top row first: 0 not allowed, 1 allowed, 2 allowed and in the robot's area."""
        if self.grid is None:
            return b""
        ok = self.mask.ok[1:-1, 1:-1]
        mine = (self.mask.area[1:-1, 1:-1] == self.area) & ok
        return (ok.astype(np.uint8) + mine.astype(np.uint8)).tobytes()
