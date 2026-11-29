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
from typing import Callable, Iterable

import numpy as np

from . import params, planner, signal
from .battery import Battery
from .body import Pose, moved, wrap
from .follower import Follower
from .grid import Grid, Mask
from .recovery import Recovery

log = logging.getLogger("medbot.twin")

ROBOT = {"radius": params.ROBOT_RADIUS_M, "length": params.ROBOT_LENGTH_M, "width": params.ROBOT_WIDTH_M, "v_max": params.V_MAX_MPS, "w_max": params.W_MAX_RADPS}
SMOOTHING = 1.0 - math.exp(-params.STEP_S / params.SIGNAL_SMOOTH_S)  # how much of the way to the new signal one step goes
# How far around itself a robot with a Blocked path tag put on it looks for a way out, in metres, and how many cells it tries.
WAY_OUT_M = 2 * params.BLOCKED_KEEP_M
WAY_OUT_TRIES = 400
Point = tuple[float, float]
# A place counts as inside a cell from this far outside it, in cells: the sums that put the robot on a
# cell's edge may leave it a hair to either side. Far below anything the proof's checker could see.
EDGE = 1e-9


def _r(v: float, places: int) -> float:
    """Rounded for a message; a zero is written 0.0, never -0.0."""
    return round(v, places) + 0.0


def _off_line(p: Point, a: Point, b: Point) -> float:
    """Metres from p to the nearest point of the straight line from a to b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    along = dx * dx + dy * dy
    t = 0.0 if along == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / along))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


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
        preferred_start: Point | None = None,
        emit: Callable[[str, dict], None] | None = None,
        access_point: Callable[[], tuple[float, float] | None] | None = None,
        walls: signal.WallCount | None = None,
        blocked: Callable[[], Iterable[Point]] | None = None,
        people: Callable[[], Iterable[Point]] | None = None,
        report: Callable[[dict], dict | None] | None = None,
        start: tuple[float, float, float] | None = None,
        access_point_at: Point | None = None,
        exits: Callable[[], tuple[list, str | None]] | None = None,
        lead_rules=None,
        hidden_people: Iterable[tuple[float, float, str]] = (),
    ):
        """floor_map is what medbot.app.load_map returns, or None. `now` is the caller's clock, in seconds.

        `start` (x, y, yaw in degrees) and `access_point_at` come from the
        space beside the map (medbot.space): the twin starts on the allowed
        cell nearest to `start`, and the signal model starts from
        `access_point_at` until an Access point tag says another place.

        `walls` answers "how many walls between A and B" for the signal
        model. With none it is the map's own count (signal.walls_between):
        runs of in-the-way cells, furniture too. `blocked` gives the
        places of the Blocked path tags: the twin keeps away from each.
        `people` gives the places of the Person (simulation) tags, and
        `hidden_people` (x, y, name) are the space's test people (space.json), hidden from the
        operator. Both are the one list the simulated search looks for (Twin.people), from either
        of its starts, Search this room and Explore the building (search.py). `report` makes its
        find an Injured person incident, marked as simulated.
        `exits` gives the ways out of the map and why there are none (lead/exits.py), for Lead to safety (lead.py).
        """
        self.grid = Grid.from_map(floor_map) if floor_map else None
        if walls is None and self.grid is not None:
            grid = self.grid
            walls = lambda a, b: signal.walls_between(grid, a, b)  # noqa: E731
        self._walls_between = walls
        self._emit = emit
        self._access_point = access_point
        self._blocked = blocked
        self._people = people or (lambda: [])
        self.hidden_people = [(_number(x, "x"), _number(y, "y"), str(name)) for x, y, name in hidden_people]
        self._report = report
        self.search = None  # the simulated search (search.py), the last one, of either start; .active while it runs
        self._exits = exits or (lambda: ([], "no exit on the map: add an exit on the map first"))
        self.lead = None  # Lead to safety (lead.py): the plan, or the lead under way or last ended; None for none
        self.lead_rules = lead_rules  # lead/machine.LeadRules: medbot's --lead-* options; None: the defaults
        self._spin = 0.0  # radians still to turn on the spot (a search looks around)
        self.tags: tuple[Point, ...] = ()  # the Blocked path tags, as last heard: the twin's centre keeps params.BLOCKED_KEEP_M from each
        self.mask: Mask | None = None  # the cells allowed for the robot's radius
        self.area = 0  # the number of the area the robot is in; 0 with no map, or no allowed cell at all
        self.pose = Pose(0.0, 0.0, params.START_YAW_RAD if self.grid else 0.0)
        self._places: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        if self.grid is not None:
            self.mask = self.grid.mask(params.ROBOT_RADIUS_M)
            self.grid.mask(params.COMFORT_CLEARANCE_M)  # made now, not at the first click
            self.area = self.mask.largest()
            near = None
            if start is not None:  # the space's start: in whatever area it is
                near = self._nearest(_number(start[0], "x"), _number(start[1], "y"), None)
                if near is not None:
                    self.area = self.mask.area_at(*self.grid.cell(near[0], near[1]))
            elif self.area and preferred_start and self.mask.area_at(*self.grid.cell(*preferred_start)) == self.area:
                # A suggested training start (a fleet site, PR #38) must be inside the same navigable area as the default.
                near = (float(preferred_start[0]), float(preferred_start[1]))
            else:
                near = self._nearest(0.0, 0.0, self.area)
            if near is not None:
                yaw = params.START_YAW_RAD if start is None else math.radians(_number(start[2], "yaw"))
                self.pose = Pose(near[0], near[1], yaw)
        self.home = (self.pose.x, self.pose.y)  # the access point's place until a tag or the space says another
        self._ap_default = self.home if access_point_at is None else (_number(access_point_at[0], "x"), _number(access_point_at[1], "y"))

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
        self._ap = self._ap_default
        self._dbm, self._walls = signal.measure(self._walls_between, self._ap, self.home)  # _dbm is the smoothed one; the first is taken as it is
        self.recovery = Recovery(self)  # the real watchdog on the twin's clock; off until the panel switches it on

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

    def people(self) -> list[Point]:
        """Every simulated person the search may see: the space's hidden ones, then the Person (simulation) tags."""
        try:
            tags = [(_number(x, "x"), _number(y, "y")) for x, y in self._people()]
        except Exception:
            log.exception("no Person (simulation) tags from the incidents")
            tags = []
        return [(x, y) for x, y, _ in self.hidden_people] + tags

    def _find_access_point(self) -> None:
        self._ap = self._ap_default
        if self._access_point is None:
            return
        try:
            place = self._access_point()
            if place is not None:
                self._ap = (_number(place[0], "x"), _number(place[1], "y"))
        except Exception:
            log.exception("no access point from the incidents")

    def _find_blocked(self, walk: bool = True) -> None:
        """The Blocked path tags, asked at every tick as the access point is, and before every command: a
        goal or a place is judged with the tags of now. Other tags than before close other cells.

        `walk` False: the walk under way is not looked at here (the command that asks replaces it, or looks itself).
        """
        if self._blocked is None or self.grid is None:
            return
        try:
            tags = tuple(sorted({(_number(x, "x"), _number(y, "y")) for x, y in self._blocked()}))
        except Exception:
            log.exception("no blocked paths from the incidents")
            return  # the ones known stay: a path closed a moment ago is still closed
        if tags != self.tags:
            self._close(tags)
            if walk:
                self._check_walk()

    def _close(self, tags: tuple[Point, ...]) -> None:
        """The Blocked path tags changed: other cells are allowed now."""
        self.tags = tags
        self.grid.close(list(tags), params.BLOCKED_KEEP_M)
        self.mask = self.grid.mask(params.ROBOT_RADIUS_M)
        self._places = {}
        start = self._start()
        self.area = self.mask.area_at(*start[1]) if start else 0
        self.walkable_rev += 1  # the page draws the walkable cells again

    def _check_walk(self) -> None:
        """What is left of the walk under way: still free, every line of it? Then it goes on and nothing is said. Else another way, or a stop."""
        if self.follower is None:
            return
        ahead = [(self.pose.x, self.pose.y)] + self.follower.points[self.follower.next :]
        if not all(planner.sight(self.grid, self.mask, a, b) for a, b in zip(ahead, ahead[1:])):
            self._replan()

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

    def standing_cell(self, x: float, y: float, mask: Mask | None = None) -> tuple[int, int] | None:
        """An allowed cell that (x, y) is in, or None: the robot may not stand there. `mask`: the twin's own, or another to ask.

        On the edge between two cells it is in both, and one allowed cell is enough (grid.py).
        """
        mask = mask or self.mask
        u, v = self.grid.to_cells(x, y)
        cells = {(math.floor(u + du), math.floor(v + dv)) for du in (0.0, -EDGE, EDGE) for dv in (0.0, -EDGE, EDGE)}
        for c, r in sorted(cells, key=lambda cell: cell != (math.floor(u), math.floor(v))):
            if mask.at(c, r):
                return c, r
        return None

    def may_stand(self, x: float, y: float) -> bool:
        """The follower's own look, at every step: is the robot's centre in an allowed cell?

        One step more is let through: out of the keep of a Blocked path tag
        that was put on the robot. It is on a cell the map allows, and it
        takes the robot no nearer to any tag whose keep it is in.
        """
        if self.standing_cell(x, y) is not None:
            return True
        if not self.tags or self.standing_cell(x, y, self.grid.open_mask(params.ROBOT_RADIUS_M)) is None:
            return False
        here = (self.pose.x, self.pose.y)
        return all(math.dist((x, y), tag) >= min(params.BLOCKED_KEEP_M, math.dist(here, tag)) - EDGE for tag in self.tags)

    def _start(self) -> tuple[list[Point], tuple[int, int]] | None:
        """Where a walk begins: the robot's place, and the allowed cell it is in.

        With a Blocked path tag put on the robot it stands in a closed cell:
        then the way out comes first, [its place, a place outside the keep],
        and the cell is that one's. None when it cannot move at all.
        """
        here = (self.pose.x, self.pose.y)
        cell = self.standing_cell(*here)
        if cell is not None:
            return [here], cell
        out = self._way_out(here)
        return None if out is None else ([here, out[0]], out[1])

    def _way_out(self, here: Point) -> tuple[Point, tuple[int, int]] | None:
        """From inside the keep of a Blocked path tag: the nearest allowed cell's centre the robot may walk straight to, and that cell.

        Straight to it means: over cells the map allows; at no point nearer
        to a tag whose keep it stands in than it is now (the distance to a
        point along a straight line only grows when it grows at the start);
        and never inside the keep of any other tag.
        """
        if not self.tags:
            return None
        open_mask = self.grid.open_mask(params.ROBOT_RADIUS_M)
        if self.standing_cell(*here, open_mask) is None:
            return None
        within = [tag for tag in self.tags if math.dist(here, tag) < params.BLOCKED_KEEP_M]
        others = [tag for tag in self.tags if tag not in within]
        c0, r0 = self.grid.cell(*here)
        n = math.ceil(WAY_OUT_M / self.grid.res)
        top, left = max(r0 - n, 0), max(c0 - n, 0)
        rows, cols = np.nonzero(self.mask.ok[top + 1 : r0 + n + 2, left + 1 : c0 + n + 2])
        xs = self.grid.origin_x + (cols + left + 0.5) * self.grid.res
        ys = self.grid.origin_y + (self.grid.height - (rows + top) - 0.5) * self.grid.res
        for i in np.argsort((xs - here[0]) ** 2 + (ys - here[1]) ** 2)[:WAY_OUT_TRIES].tolist():
            to = (float(xs[i]), float(ys[i]))
            if any((to[0] - here[0]) * (here[0] - tx) + (to[1] - here[1]) * (here[1] - ty) < 0 for tx, ty in within):
                continue  # it would first go nearer to a tag it stands on
            if any(_off_line(tag, here, to) < params.BLOCKED_KEEP_M for tag in others):
                continue
            if planner.sight(self.grid, open_mask, here, to):
                return to, (int(cols[i]) + left, int(rows[i]) + top)
        return None

    def _tags_keep_from(self, c: int, r: int, area: int | None) -> bool:
        """Is it the Blocked path tags that keep the robot from cell (c, r)? Without them it could stand there, and with `area` also walk there."""
        if not self.tags:
            return False
        open_mask = self.grid.open_mask(params.ROBOT_RADIUS_M)
        if not open_mask.at(c, r):
            return False
        if area is None:
            return True
        here = self.standing_cell(self.pose.x, self.pose.y, open_mask)
        return here is not None and open_mask.area_at(*here) == open_mask.area_at(c, r)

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
        else:  # floor that is too near to something, or in another area, is "unreachable"; behind a Blocked path tag it is "blocked"
            reason = {0: "unknown", 2: "occupied"}.get(int(self.grid.cells[r, c]), "unreachable")
            if reason == "unreachable" and self._tags_keep_from(c, r, area):
                reason = "blocked"
        return reason, None if near is None else {"x": round(near[0], 3), "y": round(near[1], 3)}

    def _rejected(self, what: str, id: int | None, x: float, y: float, reason: str, nearest: dict | None) -> dict:
        self._say("twin.rejected", {"what": what, "x": round(x, 3), "y": round(y, 3), "reason": reason})
        return {"t": "rejected", "id": id, "reason": reason, "nearest": nearest}

    # --- commands, from any tab ---

    def _route(self, x: float, y: float) -> tuple[planner.Route, Point, bool] | tuple[str, dict | None]:
        """A walk from where the robot is to (x, y): (the route, the goal, was it snapped), or (why not, the nearest place that would do)."""
        start = self._start()
        if start is None:  # no allowed cell under it: a map with none, or a tag put on it and no way out
            caught = bool(self.tags) and self.standing_cell(self.pose.x, self.pose.y, self.grid.open_mask(params.ROBOT_RADIUS_M)) is not None
            return ("blocked" if caught else "unreachable"), None
        points, cell = start
        aim = self._aim(x, y, self.mask.area_at(*cell))
        if len(aim) == 2:
            return aim
        goal, snapped = (aim[0], aim[1]), aim[2]
        # Comfort first, then the robot's own radius.
        route = planner.plan(self.grid, points[-1], cell, goal, (params.COMFORT_CLEARANCE_M, params.ROBOT_RADIUS_M))
        if route is None:  # the goal is in the robot's area, so this is not expected
            return "unreachable", None
        if len(points) == 2:  # first out of the tag's keep, then the route from there
            route = planner.Route([points[0]] + route.points, route.clearance, route.length + math.dist(points[0], points[1]))
        return route, goal, snapped

    def _walk(self, route: planner.Route, goal: Point, snapped: bool, id: int, v_max: float = params.V_MAX_MPS) -> None:
        """Start walking this route: the follower, the "path" message, the mode."""
        self.follower = Follower(route.points, v_max)
        self.goal, self.path_id = goal, id
        self.mode = "walking" if self.follower.command(self.pose, params.STEP_S)[0] > 0 else "turning"
        metres, turning = self.follower.left(self.pose)
        self.path = {
            "t": "path", "id": id, "points": [[round(px, 3), round(py, 3)] for px, py in route.points],
            "length_m": round(route.length, 2), "eta_s": round(metres / self.follower.v_max + turning / params.W_MAX_RADPS),
            "snapped": snapped, "goal": {"x": round(goal[0], 3), "y": round(goal[1], 3)},
        }  # fmt: skip
        self.outbox.append(self.path)

    def goto(self, x, y, id: int | None = None, own: bool = False, v_max: float = params.V_MAX_MPS) -> dict:
        """Walk to (x, y). Answers the "path" message, or "rejected": then a walk under way goes on.

        `own`: the twin's own mission sends the robot (the search, search.py, from either start, or the lead, lead.py).
        The operator's goto ends a search or a lead under way.
        `v_max`: slower than the twin's usual speed (a lead); never faster.
        """
        x, y = round(_number(x, "x"), 3), round(_number(y, "y"), 3)  # the millimetre the messages carry
        self._used = True
        if id is None:
            self._own_ids += 1
            id = self._own_ids
        if self.grid is None:
            return self._rejected("goto", id, x, y, "no_map", None)
        refused = self.recovery.refuses()  # the watchdog walks or waits, or the simulated link is down
        if refused:
            return self._rejected("goto", id, x, y, refused, None)
        self._find_blocked(walk=False)
        answer = self._route(x, y)
        if len(answer) == 2:
            self._check_walk()  # the walk under way goes on: with the tags of now
            return self._rejected("goto", id, x, y, *answer)
        if not own and self.search is not None and self.search.active:
            self.search.end("operator")
        if not own and self.lead is not None and self.lead.active:
            self.lead.end("goto")
        route, goal, snapped = answer
        if self.follower is not None:
            self.outbox.append({"t": "stopped", "reason": "replaced"})
        self._spin = 0.0
        self._walk(route, goal, snapped, id, v_max)
        self._watched = self.sockets > 0
        if round(self._dbm) <= params.SIGNAL_STOP_DBM:  # it starts where the signal is gone: no drop to stop for
            self._link_armed = False
        self._say("twin.goto", {"id": id, "x": self.path["goal"]["x"], "y": self.path["goal"]["y"], "snapped": snapped, "length_m": self.path["length_m"], "clearance": route.clearance})
        return self.path

    def _replan(self) -> None:
        """A Blocked path tag lies on the walk under way: another way to the same goal, or a stop where it is. The log says which."""
        id = self.path_id
        answer = self._route(*self.goal)
        if len(answer) == 2:
            self.stop("blocked", by="tag")
            return
        route, goal, snapped = answer
        self.outbox.append({"t": "stopped", "reason": "replaced"})  # as for a new goal: the page then shows the new path
        self._walk(route, goal, snapped, id)
        self._say("twin.replanned", {"id": id, "x": self.path["goal"]["x"], "y": self.path["goal"]["y"], "snapped": snapped, "length_m": self.path["length_m"], "clearance": route.clearance, "because": "blocked_tag"})

    def spin(self, angle: float) -> None:
        """Turn on the spot by `angle` radians (to the left; to the right when negative) at the follower's turning speed. A walk or a stop ends it."""
        self._spin = float(angle) if math.isfinite(angle) else 0.0
        self.mode = "turning" if self._spin != 0 else self.mode

    @property
    def spinning(self) -> bool:
        """Turning on the spot: the search looks round, or turns to a person."""
        return self.follower is None and self._spin != 0

    def _turned(self, turn: float) -> None:
        """The body turned this much (radians, to the left) while it was to turn on the spot: that much less to turn."""
        if turn * self._spin <= 0:
            return
        self._spin -= math.copysign(min(abs(turn), abs(self._spin)), self._spin)
        if abs(self._spin) <= 1e-6:
            self._spin = 0.0
            if not self.recovery.enabled:  # with the watchdog the body's mode follows what the controller was told
                self.mode = "idle"
            if self.search is not None:
                self.search.spun()
            if self.lead is not None and self.lead.active:
                self.lead.spun()

    def search_start(self, area: str = "room", strategy: str = "gain", budget_s: float | str = "coverage") -> dict:
        """Start the simulated search (search.py): "room" is Search this room, "building" is Explore the building.

        The "search" message with the search's report, or "rejected" (with "what": "search"). A search
        under way, of either start, ends ("replaced"). Raises ValueError for a start that is not one.
        """
        self._used = True
        if self.grid is None:
            return self._rejected("search", None, self.pose.x, self.pose.y, "no_map", None) | {"what": "search"}
        refused = self.recovery.refuses()  # the watchdog walks or waits, or the simulated link is down
        if refused:
            return self._rejected("search", None, self.pose.x, self.pose.y, refused, None) | {"what": "search"}
        self._find_blocked(walk=False)
        if self._start() is None:
            return self._rejected("search", None, self.pose.x, self.pose.y, "unreachable", None) | {"what": "search"}
        from .search import TwinSearch  # here: it imports medbot.search, which needs nothing of this module at import

        search = TwinSearch(self, self.people, self._report, area=area, strategy=strategy, budget_s=budget_s)  # raises first: the old one goes on
        if self.search is not None and self.search.active:
            self.search.end("replaced")
        if self.lead is not None and self.lead.active:
            self.lead.end("a search started")
        self.search = search
        search.begin()
        return {"t": "search"} | search.report()

    # --- Lead to safety (lead.py) ---

    def lead_report(self) -> dict:
        """The lead's block of the state: the plan, the lead under way or last ended, or what a lead would have."""
        if self.lead is not None:
            return self.lead.report()
        exits, why = self._ways_out()
        return {"state": "idle", "exits": len(exits), "why_off": why}

    def _ways_out(self) -> tuple[list, str | None]:
        try:
            return self._exits()
        except Exception:
            log.exception("no exits from the places file")
            return [], "the places file cannot be read"

    def lead_do(self, do, body: dict | None = None) -> dict:
        """One request of the panel's Lead to safety: plan, go, follows, back, on, end, cancel, clear. The "lead" message, or "rejected"."""
        from .lead import lead_request  # here: it imports medbot.lead, which needs nothing of this module at import

        self._used = True
        return lead_request(self, do, body or {})

    def stop(self, reason: str = "operator", by: str | None = None) -> dict:
        """Speed zero now, the path gone. Every tab hears it when a walk ended, or when the operator asked.

        `by`: what blocked it, when the log should say ("tag": a Blocked path tag with no way round).
        reason "search": the search itself stopped the walk (it saw a person and turns to it); the search goes on.
        reason "lead": the lead itself stopped the walk (it saw the person on its way back); the lead goes on.
        reason "link" with the walk back switched on: the watchdog has the robot now, and the search or the lead pauses.
        """
        self._used = True
        if reason == "operator":
            self.recovery.operator_stop()  # medbot's stop to the watchdog: it reaches it only over the link, and never changes the link
        walking = self.follower is not None or self._spin != 0
        self._spin = 0.0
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
            self._say("twin.blocked", place | ({"by": by} if by else {}))
        elif reason not in ("replaced", "search", "lead"):
            self._say("twin.stopped", {"reason": reason} | place)
        if self.search is not None and self.search.active:
            if reason == "arrived":
                self.search.arrived()
            elif reason == "link" and self.recovery.enabled:
                self.search.pause("link")
            elif reason not in ("replaced", "search"):
                self.search.end(reason)
        if self.lead is not None and self.lead.active:
            if reason == "arrived":
                self.lead.arrived()
            elif reason == "link" and self.recovery.enabled:
                self.lead.pause("link")
            elif reason not in ("replaced", "lead"):
                self.lead.end(reason)
        return message

    def teleport(self, x, y, yaw=0.0) -> dict | None:
        """Put the robot at (x, y), or on the nearest allowed cell within the snap distance. None, or "rejected"."""
        x, y, yaw = _number(x, "x"), _number(y, "y"), wrap(_number(yaw, "yaw"))
        self._used = True
        if self.grid is None:
            return self._rejected("teleport", None, x, y, "no_map", None)
        self._find_blocked(walk=False)
        aim = self._aim(x, y, None)
        if len(aim) == 2:
            self._check_walk()
            return self._rejected("teleport", None, x, y, *aim)
        if self.follower is not None or self._spin != 0:  # the walk ends where it was: the operator did it
            self.outbox.append({"t": "stopped", "reason": "operator"})
        if self.search is not None:
            self.search.end("operator")
        if self.lead is not None and self.lead.active:
            self.lead.end("teleport")
        self._spin = 0.0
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
        elif self.lead is not None and self.lead.active and self.lead.watched and self.sockets == 0 and self._alone_since is not None and now - self._alone_since >= params.SILENCE_STOP_S:
            self.lead.end("silent")  # it stands and waits, and nobody sees the panel: the lead ends as a walk would
        self._find_access_point()
        self._find_blocked()
        self._owed += passed * self.scale
        steps = int(self._owed / params.STEP_S + 1e-9)
        self._owed -= steps * params.STEP_S
        for _ in range(steps):
            self._step()

    def _step(self) -> None:
        """One step of simulated time."""
        dt = params.STEP_S
        self.v = self.w = 0.0
        if self.recovery.enabled:  # the follower's velocities, and a turn on the spot, go through the real watchdog, which moves the body
            yaw, spinning = self.pose.yaw, self.spinning
            self.recovery.step(dt)
            if spinning and self.spinning:  # a turn that began in this step (a walk arrived) has not turned yet
                self._turned(wrap(self.pose.yaw - yaw))
        elif self.follower is not None:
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
        if self.spinning and not self.recovery.enabled:  # looking around on the spot; to the right when negative
            turn = math.copysign(min(params.W_MAX_RADPS * dt, abs(self._spin)), self._spin)
            self.pose = Pose(self.pose.x, self.pose.y, wrap(self.pose.yaw + turn))
            self.w = turn / dt
            self.mode = "turning"
            self._turned(turn)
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
        rssi = -100 if self.recovery.cut else round(self._dbm)
        if rssi >= params.SIGNAL_LOW_DBM:
            self._signal_low_said = False
        elif not self._signal_low_said:  # once for each drop
            self._signal_low_said = True
            self._say("signal.low", {"rssi": rssi, "walls": self._walls, "x": round(self.pose.x, 3), "y": round(self.pose.y, 3)})
        searching = self.search is not None and self.search.active
        # The link is gone: stop, as #2 does to the real robot. Once for each drop: a walk the operator
        # starts from in there is let go on, else the twin could never be walked out again. The next
        # stop waits until the signal was good again, so one dead place stops a walk once.
        # With the walk back switched on the watchdog does it instead (recovery.py), as on Cerber.
        if rssi > params.SIGNAL_LINK_REARM_DBM:
            self._link_armed = True
        elif rssi <= params.SIGNAL_STOP_DBM and self._link_armed:
            self._link_armed = False
            # A search, from either start, runs on the robot in this model (search.py): it walks on where the link
            # is gone, and comes back. With the walk back switched on the watchdog wins instead (recovery.py), as
            # on Cerber: it stops the walk, and the search pauses until the person answers.
            if not self.recovery.enabled and self.follower is not None and not searching:
                self.stop("link")
        if searching:
            self.search.tick()
        if self.lead is not None and self.lead.active:
            self.lead.tick()

    # --- messages ---

    def hello(self) -> dict:
        """The hello; "hidden_people" are the space's test people, for the panel's Hidden people layer (shown only when switched on)."""
        hidden = [{"x": round(x, 3), "y": round(y, 3), "name": name} for x, y, name in self.hidden_people]
        return {"t": "hello", "v": 1, "robot": ROBOT, "scale": self.scale, "hidden_people": hidden}

    def state(self) -> dict:
        """A new "state" message: where the twin is now."""
        self.seq += 1
        shown_dbm = -100.0 if self.recovery.cut else self._dbm
        return {
            "t": "state", "seq": self.seq, "ts": round(self.time, 2),
            "pose": {"x": _r(self.pose.x, 3), "y": _r(self.pose.y, 3), "yaw": _r(self.pose.yaw, 4)},
            "v": _r(self.v, 3), "w": _r(self.w, 3), "mode": self.mode,
            "goal": None if self.goal is None else {"x": round(self.goal[0], 3), "y": round(self.goal[1], 3)},
            "path_id": self.path_id, "odometer_m": round(self.odometer, 2), "scale": self.scale, "walkable_rev": self.walkable_rev,
            "battery": self.battery.report(self.v), "signal": signal.report(shown_dbm, self._walls),
            "search": None if self.search is None else self.search.report(),
            "lead": self.lead_report(),
        }  # fmt: skip

    def walkable(self) -> bytes:
        """One byte for each cell, the top row first: 0 not allowed, 1 allowed, 2 allowed and in the robot's area."""
        if self.grid is None:
            return b""
        ok = self.mask.ok[1:-1, 1:-1]
        mine = (self.mask.area[1:-1, 1:-1] == self.area) & ok
        return (ok.astype(np.uint8) + mine.astype(np.uint8)).tobytes()
