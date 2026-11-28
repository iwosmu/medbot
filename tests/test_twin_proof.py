"""The proof that the twin never enters an obstacle (docs/panel/CONTRACTS.md §4).

The checker here knows nothing of the planner: it reads the map's bytes and
measures, for a place, how near the nearest cell that is not floor is. Every
path, looked at every quarter cell, and every step of random
goto/stop/replan/teleport episodes must keep the robot's whole circle on
floor. Then the line-of-sight check is broken on purpose, and the same
checks must fail.

To see the whole suite fail with the check broken:
    MEDBOT_TWIN_BREAK_SIGHT=1 uv run pytest tests/test_twin_proof.py
"""

import ast
import math
import os
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from medbot.twin import params, planner
from medbot.twin.grid import Grid
from medbot.twin.sim import Twin

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "medbot" / "twin"
RADIUS = params.ROBOT_RADIUS_M
# The checker's slack, in metres: 8 cells of 0.05 m must count as 0.40 m whatever the last bit of the sum says.
SLACK = 1e-6


# --- maps for the tests (the other twin tests take them from here) ----------------


def a_map(cells: np.ndarray, res: float = 0.05, origin=(0.0, 0.0)) -> dict:
    """What medbot.app.load_map returns, from rows of 0 (not seen), 1 (floor) and 2 (in the way), the top row first."""
    h, w = cells.shape
    return {"cells": cells.astype(np.uint8).tobytes(), "width": w, "height": h, "resolution": res, "origin": [origin[0], origin[1], 0.0]}


def fill(cells: np.ndarray, res: float, origin, x0: float, x1: float, y0: float, y1: float, value: int) -> None:
    """Set the cells of the box x0..x1, y0..y1 (map metres)."""
    h = cells.shape[0]
    c0, c1 = round((x0 - origin[0]) / res), round((x1 - origin[0]) / res)
    r0, r1 = h - round((y1 - origin[1]) / res), h - round((y0 - origin[1]) / res)
    cells[max(r0, 0) : max(r1, 0), max(c0, 0) : max(c1, 0)] = value


HOUSE_ORIGIN = (-2.0, -1.5)


def house() -> dict:
    """Two rooms of an 8 x 6 m house, in 5 cm cells. Map (0, 0) is free floor in the left room.

        4.5 +--------------------+-------------------+
            |        pillar      |             ??????|   ?: 1 x 1 m not seen
            |          #         |             ??????|
        2.0 |                    door, 1 m wide      |   the door lets the robot's radius through,
        1.0 |                                        |   not the comfort clearance
            |####                |       +-----------+
            |#### cabinet        |       |  closet   |   the closet has floor, and no way in
       -1.5 +--------------------+-------+-----------+
           -2                    2       4           6
    """
    res, origin = 0.05, HOUSE_ORIGIN
    cells = np.ones((120, 160), dtype=np.uint8)
    box = lambda *a: fill(cells, res, origin, *a)  # noqa: E731
    box(-2.0, 6.0, -1.5, -1.4, 2), box(-2.0, 6.0, 4.4, 4.5, 2), box(-2.0, -1.9, -1.5, 4.5, 2), box(5.9, 6.0, -1.5, 4.5, 2)  # the outer walls
    box(2.0, 2.1, -1.5, 1.0, 2), box(2.0, 2.1, 2.0, 4.5, 2)  # the wall between the rooms, with the door
    box(0.0, 0.3, 3.0, 3.3, 2)  # a pillar
    box(-1.9, -0.9, -1.4, 0.6, 2)  # a cabinet, thick enough that its middle is far from any free place
    box(4.9, 5.9, 3.4, 4.4, 0)  # not seen
    box(3.9, 4.0, -1.4, 0.6, 2), box(3.9, 5.9, 0.5, 0.6, 2)  # the closet's walls
    return a_map(cells, res, origin)


def random_map(rng: np.random.Generator) -> dict:
    """A room with walls, a wall with a door across it, and boxes in the way or not seen, at a random scale and place."""
    res = float(rng.choice([0.05, 0.05, 0.04, 0.1]))
    origin = (-float(rng.uniform(1.0, 3.0)), -float(rng.uniform(1.0, 3.0)))  # not round: the cell edges fall anywhere
    wide, high = float(rng.uniform(5.0, 8.0)), float(rng.uniform(4.0, 6.0))
    cells = np.ones((round(high / res), round(wide / res)), dtype=np.uint8)
    x0, y0 = origin
    x1, y1 = x0 + wide, y0 + high
    box = lambda *a: fill(cells, res, origin, *a)  # noqa: E731
    box(x0, x1, y0, y0 + 0.1, 2), box(x0, x1, y1 - 0.1, y1, 2), box(x0, x0 + 0.1, y0, y1, 2), box(x1 - 0.1, x1, y0, y1, 2)
    wall = float(rng.uniform(x0 + 2.0, x1 - 2.0))
    door = float(rng.uniform(y0 + 0.3, y1 - 2.0))
    box(wall, wall + 0.1, y0, door, 2), box(wall, wall + 0.1, door + float(rng.uniform(0.7, 1.7)), y1, 2)  # some doors are too narrow
    for _ in range(int(rng.integers(3, 9))):
        bx, by = float(rng.uniform(x0, x1)), float(rng.uniform(y0, y1))
        box(bx, bx + float(rng.uniform(0.05, 1.2)), by, by + float(rng.uniform(0.05, 1.2)), 0 if rng.random() < 0.25 else 2)
    return a_map(cells, res, origin)


def write_map(folder: Path, m: dict, name: str = "room") -> Path:
    """The map as files medbot --map reads: a grey PNG and its YAML. Returns the YAML's path."""
    cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"])
    grey = np.array([205, 254, 0], dtype=np.uint8)[cells]  # not seen, floor, in the way

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + row.tobytes() for row in grey)
    head = struct.pack(">IIBBBBB", m["width"], m["height"], 8, 0, 0, 0, 0)
    (folder / f"{name}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    ox, oy = m["origin"][:2]
    (folder / f"{name}.yaml").write_text(f"image: {name}.png\nresolution: {m['resolution']}\norigin: [{ox!r}, {oy!r}, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n")
    return folder / f"{name}.yaml"


class Log:
    """Stands in for ctx.emit: it keeps what the twin sent to the mission log.

    `events` is what each line says, without its "source"; `unmarked` is
    the lines that did not say they are of the simulation. There must be none.
    """

    def __init__(self):
        self.events: list[tuple[str, dict]] = []
        self.unmarked: list[tuple[str, dict]] = []

    def __call__(self, kind: str, data: dict) -> None:
        if data.get("source") != "sim":
            self.unmarked.append((kind, data))
        self.events.append((kind, {k: v for k, v in data.items() if k != "source"}))

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.events]


def run(twin: Twin, seconds: float, now: float = 0.0, tick: float = 0.05) -> float:
    """Pass `seconds` of the caller's clock in ticks, as the server does. Returns the clock."""
    for _ in range(round(seconds / tick)):
        now += tick
        twin.advance(now)
    return now


# --- the checker: the map's bytes and a ruler, nothing of the planner ---------------


def nearest_not_floor(m: dict, x: float, y: float, within: float) -> float:
    """Metres from (x, y) to the nearest point of the nearest cell that is not floor; `within` when none is that near.

    Everything outside the map is not floor. Brute force: every cell whose square could be within reach is measured.
    """
    w, h, res = m["width"], m["height"], m["resolution"]
    ox, oy = m["origin"][0], m["origin"][1]
    cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(h, w)
    cols = np.arange(math.floor((x - within - ox) / res) - 1, math.floor((x + within - ox) / res) + 2)
    rows = np.arange(math.floor(h - (y + within - oy) / res) - 1, math.floor(h - (y - within - oy) / res) + 2)
    left = ox + cols * res  # each cell's square, in metres
    bottom = oy + (h - rows - 1) * res
    dx = np.maximum(np.maximum(left - x, x - (left + res)), 0.0)
    dy = np.maximum(np.maximum(bottom - y, y - (bottom + res)), 0.0)
    far = np.hypot(dx[None, :], dy[:, None])
    in_rows, in_cols = (rows >= 0) & (rows < h), (cols >= 0) & (cols < w)
    floor = np.zeros(far.shape, dtype=bool)
    floor[np.ix_(in_rows, in_cols)] = cells[np.ix_(rows[in_rows], cols[in_cols])] == 1
    return float(min(far[~floor].min(initial=within), within))


def assert_clear(m: dict, x: float, y: float, radius: float = RADIUS, what: str = "") -> None:
    """The robot's whole circle at (x, y) is on floor."""
    gap = nearest_not_floor(m, x, y, radius + 0.1)  # how near exactly matters only when it is too near
    assert gap >= radius - SLACK, f"{what} at ({x:.4f}, {y:.4f}): a cell that is not floor is {gap:.4f} m away, the robot's radius is {radius}"


def assert_path_clear(m: dict, points, radius: float = RADIUS) -> None:
    """Every quarter cell along the path."""
    step = m["resolution"] / 4
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        n = max(1, math.ceil(math.hypot(bx - ax, by - ay) / step))
        for i in range(n + 1):
            assert_clear(m, ax + (bx - ax) * i / n, ay + (by - ay) * i / n, radius, "the path")


def assert_keeps_from(m: dict, points, tags, keep: float = params.BLOCKED_KEEP_M) -> None:
    """A path and the Blocked path tags, by the ruler, every quarter cell: the robot's centre is never nearer than `keep` to a tag.

    One thing is let through, as the twin lets it through: a path that
    starts inside a tag's keep (the tag was put on the robot). Then it goes
    out of it without ever coming nearer, and from there on keeps away.
    """
    step = m["resolution"] / 4
    samples = []
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        n = max(1, math.ceil(math.hypot(bx - ax, by - ay) / step))
        samples += [(ax + (bx - ax) * i / n, ay + (by - ay) * i / n) for i in range(n + 1)]
    for tag in tags:
        far = [math.dist(p, tag) for p in samples]
        out = next((i for i, d in enumerate(far) if d >= keep - SLACK), len(far))
        for i in range(1, min(out + 1, len(far))):
            assert far[i] >= far[i - 1] - 1e-9, f"the path at ({samples[i][0]:.4f}, {samples[i][1]:.4f}) comes nearer to the Blocked path tag at {tag} while inside its keep"
        for i in range(out, len(far)):
            assert far[i] >= keep - SLACK, f"the path at ({samples[i][0]:.4f}, {samples[i][1]:.4f}) is {far[i]:.4f} m from the Blocked path tag at {tag}; it must keep {keep}"


def test_the_checker_measures_from_the_bytes():
    cells = np.ones((40, 60), dtype=np.uint8)  # 3 x 2 m of floor in 5 cm cells, the corner at (10, 20)
    cells[20, 30] = 2  # one cell in the way: the square x 11.5 to 11.55, y 20.95 to 21.0
    cells[5, 10] = 0  # not seen: the square x 10.5 to 10.55, y 21.7 to 21.75
    m = a_map(cells, 0.05, (10.0, 20.0))
    assert nearest_not_floor(m, 11.0, 20.975, 3) == pytest.approx(0.5)  # straight left of the cell
    assert nearest_not_floor(m, 11.25, 20.65, 3) == pytest.approx(math.hypot(0.25, 0.3))  # off its corner
    assert nearest_not_floor(m, 11.52, 20.97, 3) == 0.0  # in it
    assert nearest_not_floor(m, 10.3, 21.0, 3) == pytest.approx(0.3)  # the left edge of the map is nearest
    assert nearest_not_floor(m, 10.5, 21.9, 3) == pytest.approx(0.1)  # the top edge
    assert nearest_not_floor(m, 10.35, 21.5, 3) == pytest.approx(math.hypot(0.15, 0.2))  # the cell not seen blocks as well
    assert nearest_not_floor(m, 99.0, 99.0, 3) == 0.0  # outside the map
    assert_clear(m, 11.0, 20.5)
    with pytest.raises(AssertionError, match="0.3900 m away"):
        assert_clear(m, 11.11, 20.975)
    with pytest.raises(AssertionError):
        assert_path_clear(m, [(11.0, 20.5), (11.0, 20.975), (12.5, 20.975)])  # through the cell
    # The tags' ruler: a path past a tag at the keep is fine, one a centimetre nearer is not.
    assert_keeps_from(m, [(10.5, 20.4), (12.5, 20.4)], [(11.5, 21.0)])
    with pytest.raises(AssertionError, match="it must keep 0.6"):
        assert_keeps_from(m, [(10.5, 20.41), (12.5, 20.41)], [(11.5, 21.0)])
    # From inside a keep: out is fine, across is not.
    assert_keeps_from(m, [(11.5, 20.8), (11.5, 20.2), (12.5, 20.2)], [(11.5, 21.0)])
    with pytest.raises(AssertionError, match="comes nearer"):
        assert_keeps_from(m, [(11.5, 20.8), (11.5, 21.5)], [(11.5, 21.0)])


# --- the proof ------------------------------------------------------------------


@pytest.fixture(autouse=True)
def sight_broken_from_outside(monkeypatch):
    """MEDBOT_TWIN_BREAK_SIGHT=1: every straight line counts as free, in every test. The suite must then fail."""
    if os.environ.get("MEDBOT_TWIN_BREAK_SIGHT"):
        monkeypatch.setattr(planner, "sight", lambda grid, mask, a, b: True)


def random_place(rng: np.random.Generator, m: dict) -> tuple[float, float]:
    """Anywhere on the map and a little past its edges: on floor, in walls, in what was not seen, outside."""
    ox, oy = m["origin"][:2]
    return float(rng.uniform(ox - 0.5, ox + m["width"] * m["resolution"] + 0.5)), float(rng.uniform(oy - 0.5, oy + m["height"] * m["resolution"] + 0.5))


def change_tags(rng: np.random.Generator, m: dict, twin: Twin, tags: list) -> tuple[float, float] | None:
    """The operator at the Blocked path tags: one more (often right on the walk under way, or on the robot), or one less. Returns a new one."""
    if tags and (len(tags) >= 4 or rng.random() < 0.3):
        del tags[int(rng.integers(len(tags)))]
        return None
    where = rng.random()
    points = [(twin.pose.x, twin.pose.y)] + (twin.follower.points[twin.follower.next :] if twin.follower is not None else [])
    if where < 0.4 and len(points) > 1:  # on the path ahead
        i, t = int(rng.integers(len(points) - 1)), float(rng.random())
        tag = (points[i][0] + (points[i + 1][0] - points[i][0]) * t, points[i][1] + (points[i + 1][1] - points[i][1]) * t)
    elif where < 0.6:  # on the robot, or beside it
        tag = (twin.pose.x + float(rng.uniform(-0.7, 0.7)), twin.pose.y + float(rng.uniform(-0.7, 0.7)))
    else:
        tag = random_place(rng, m)
    tags.append(tag)
    return tag


def paths_stay_clear(seeds, goals: int = 12, with_tags: bool = True) -> int:
    """Random goals on random maps, each planned from where the last one ended, with Blocked path tags coming and going. Returns how many paths were checked."""
    checked = 0
    for seed in seeds:
        rng = np.random.default_rng(seed)
        m = random_map(rng)
        tags: list[tuple[float, float]] = []
        twin = Twin(m, blocked=lambda: list(tags))
        if not twin.area:
            continue
        assert_clear(m, twin.pose.x, twin.pose.y, what="the start")
        for _ in range(goals):
            if with_tags and rng.random() < 0.5:
                change_tags(rng, m, twin, tags)
            answer = twin.goto(*random_place(rng, m))
            if answer["t"] != "path":
                continue
            points = twin.follower.points  # the exact ones; the message rounds them to the millimetre
            assert points[0] == (twin.pose.x, twin.pose.y) and len(points) >= 2
            assert_path_clear(m, points)
            assert_keeps_from(m, points, tags)
            checked += 1
            twin.teleport(*points[-1], 0.0)  # the next plan starts at this goal
            if rng.random() < 0.3:
                twin.teleport(*random_place(rng, m), 0.0)  # or somewhere else, if that place will do
    return checked


def episode(seed: int, moves: int = 160, guard_steps: bool = True, check_paths: bool = True) -> dict:
    """Random goto, stop, teleport, scale and Blocked path tags against a clock passed in.

    After every step the robot's circle is on floor, and its centre keeps
    the distance from every tag: by the map's bytes and a ruler.
    """
    rng = np.random.default_rng(seed)
    m = random_map(rng)
    log = Log()
    tags: list[tuple[float, float]] = []  # what the operator has put down: the twin asks for them, as it asks the incidents
    twin = Twin(m, emit=log, blocked=lambda: list(tags))
    if not guard_steps:  # the follower's own look at each step, taken out
        twin.may_stand = lambda x, y: True
    seen = {"steps": 0, "paths": 0, "walked": 0.0, "reasons": set(), "rejected": set(), "tags": 0, "out_of_a_keep": 0}
    leapt = [False]
    step = twin._step
    # A tag put on the robot: it is inside that keep through no step of its own. From then on it may only go out.
    inside: dict[tuple[float, float], float] = {}  # for each such tag: how far the robot was from it at the last look

    def keeps_from_tags(what: str) -> None:
        here = (twin.pose.x, twin.pose.y)
        for tag in list(inside):
            if tag not in tags:
                del inside[tag]
        for tag in tags:
            far = math.dist(here, tag)
            if far >= params.BLOCKED_KEEP_M - SLACK:
                seen["out_of_a_keep"] += inside.pop(tag, None) is not None
                continue
            assert tag in inside and far >= inside[tag] - 1e-9, f"seed {seed}, {what}: the robot is {far:.4f} m from the Blocked path tag at {tag}, and was not put there by the tag"
            inside[tag] = far

    def checked_step():
        before = twin.pose
        step()
        seen["steps"] += 1
        after = twin.pose
        assert_clear(m, after.x, after.y, what=f"seed {seed}, after step {seen['steps']}")
        keeps_from_tags(f"after step {seen['steps']}")
        if not leapt[0]:  # nothing but walking and turning moved it, within the limits
            assert math.hypot(after.x - before.x, after.y - before.y) <= params.V_MAX_MPS * params.STEP_S + 1e-9
            turned = abs(math.atan2(math.sin(after.yaw - before.yaw), math.cos(after.yaw - before.yaw)))
            assert turned <= params.W_MAX_RADPS * params.STEP_S + 1e-9
            assert turned < 1e-8 or (after.x, after.y) == (before.x, before.y)  # it turns in place
        leapt[0] = False
        assert 0 <= twin.v <= params.V_MAX_MPS and abs(twin.w) <= params.W_MAX_RADPS

    twin._step = checked_step
    now = 0.0
    for _ in range(moves):
        if rng.random() < 0.15:
            tag = change_tags(rng, m, twin, tags)
            if tag is not None:
                seen["tags"] += 1
                if math.dist((twin.pose.x, twin.pose.y), tag) < params.BLOCKED_KEEP_M:
                    inside[tag] = math.dist((twin.pose.x, twin.pose.y), tag)
        what = rng.random()
        if what < 0.55:
            now = run(twin, 0.05 * int(rng.integers(1, 21)), now)
        elif what < 0.77:  # often while a walk is under way: a replan
            answer = twin.goto(*random_place(rng, m))
            if answer["t"] == "path":
                seen["paths"] += 1
                if check_paths:
                    assert_path_clear(m, twin.follower.points)
                    assert_keeps_from(m, twin.follower.points, tags)
            else:
                seen["rejected"].add(answer["reason"])
        elif what < 0.83:
            twin.stop()
            assert twin.v == 0 and twin.w == 0 and twin.follower is None
        elif what < 0.93:
            if twin.teleport(*random_place(rng, m), float(rng.uniform(-7, 7))) is None:
                leapt[0] = True
                assert_clear(m, twin.pose.x, twin.pose.y, what=f"seed {seed}, after a teleport")
                inside.clear()  # put down somewhere: never inside a keep
                keeps_from_tags("after a teleport")
        else:
            twin.set_scale(int(rng.choice(params.SCALES)))
        for message in twin.outbox:
            if message["t"] == "stopped":
                seen["reasons"].add(message["reason"])
        twin.outbox.clear()
    seen["walked"] = twin.odometer
    seen["replanned"] = log.kinds().count("twin.replanned")
    seen["stopped_by_a_tag"] = sum(1 for kind, data in log.events if kind == "twin.blocked" and data.get("by") == "tag")
    # "blocked" with no tag behind it is the follower's own look refusing a step: a path led where the robot may not stand.
    seen["stopped_by_the_step_check"] = sum(1 for kind, data in log.events if kind == "twin.blocked" and data.get("by") != "tag")
    assert log.unmarked == []
    return seen


def test_no_path_enters_an_obstacle():
    assert paths_stay_clear(range(40)) > 150


def test_no_step_of_a_random_episode_enters_an_obstacle():
    total = {"steps": 0, "paths": 0, "walked": 0.0, "reasons": set(), "rejected": set(), "tags": 0, "out_of_a_keep": 0, "replanned": 0, "stopped_by_a_tag": 0, "stopped_by_the_step_check": 0}
    for seed in range(100, 120):
        seen = episode(seed)
        for key, value in seen.items():
            total[key] = total[key] | value if isinstance(value, set) else total[key] + value
    # The episodes did walk, replan, arrive and get refused: the check above saw all of it.
    assert total["steps"] > 40_000 and total["paths"] > 300 and total["walked"] > 120
    assert {"operator", "arrived", "replaced"} <= total["reasons"] and total["stopped_by_the_step_check"] == 0
    assert {"occupied", "out_of_map"} & total["rejected"]
    # And with Blocked path tags: put on the path under way, on the robot, in doors. Walks went another way, stopped, were refused, and the robot walked out of keeps put on it.
    assert total["tags"] > 150 and total["replanned"] > 20 and total["stopped_by_a_tag"] > 3 and total["out_of_a_keep"] > 10 and "blocked" in total["rejected"]


def test_a_path_on_the_comfort_clearance_keeps_that_far():
    m = house()
    twin = Twin(m)
    twin.teleport(-0.5, 3.8, 0.0)
    twin.goto(1.2, -0.6)  # within the left room: no door on the way
    assert_path_clear(m, twin.follower.points, params.COMFORT_CLEARANCE_M)
    twin.goto(4.0, 3.0)  # through the door, 1 m wide: only the robot's own radius fits
    with pytest.raises(AssertionError):
        assert_path_clear(m, twin.follower.points, params.COMFORT_CLEARANCE_M)
    assert_path_clear(m, twin.follower.points)


# --- and now with the line-of-sight check broken on purpose ------------------------


@pytest.fixture
def broken_sight(monkeypatch):
    monkeypatch.setattr(planner, "sight", lambda grid, mask, a, b: True)


def sight_now_and_then(grid, mask, a, b) -> bool:
    """A check that is nearly right: it looks at the line only every 8 cells of its length, so it misses thin things and corners."""
    n = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / (8 * grid.res)))
    return all(mask.at(*grid.cell(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)) for i in range(n + 1))


def test_with_sight_looking_only_now_and_then_the_path_check_fails(monkeypatch):
    """Not only a check that is gone is caught: one that looks too seldom lets a path clip a corner by millimetres, and the proof sees it.

    (A look at every single cell is not caught on these maps: an allowed cell is safe up to its
    edges, and that margin hides a clip of less than a cell. The real check does not lean on it.)
    """
    monkeypatch.setattr(planner, "sight", sight_now_and_then)
    with pytest.raises(AssertionError, match="the path at"):
        paths_stay_clear(range(40))


def test_with_sight_broken_the_path_check_fails(broken_sight):
    """Every line counts as free, so paths cut through walls: the proof above must say so."""
    with pytest.raises(AssertionError, match="the path at"):
        paths_stay_clear(range(40))
    m = house()
    twin = Twin(m)
    assert twin.goto(3.0, -0.8)["points"] == [[round(twin.pose.x, 3), round(twin.pose.y, 3)], [3.0, -0.8]]  # straight through the wall, not round by the door
    with pytest.raises(AssertionError, match="the path at"):
        assert_path_clear(m, twin.follower.points)


def test_with_sight_broken_the_follower_still_stops_in_front_of_the_wall(broken_sight):
    """The second lock: each step looks at the cell it would enter, whatever the path says."""
    m = house()
    log = Log()
    twin = Twin(m, emit=log)
    twin.set_scale(8)
    assert len(twin.goto(3.0, -0.8)["points"]) == 2  # straight at the wall between the rooms; its face is at x = 2.0
    step, poses = twin._step, []
    twin._step = lambda: (step(), poses.append(twin.pose))
    run(twin, 20.0)
    assert twin.mode == "blocked" and twin.follower is None and twin.v == 0
    assert {"t": "stopped", "reason": "blocked"} in twin.outbox and "twin.blocked" in log.kinds() and "twin.arrived" not in log.kinds()
    assert 1.0 < twin.pose.x <= 2.0 - RADIUS + 1e-6  # it walked, and stopped a radius short of the wall
    for pose in poses:
        assert_clear(m, pose.x, pose.y)
    # The operator's next command takes "blocked" away.
    twin.stop()
    assert twin.mode == "idle"


def test_with_sight_and_the_step_check_broken_the_episodes_fail(broken_sight):
    """Both locks off: now the robot walks into things, and the check of every step must say so."""
    with pytest.raises(AssertionError, match="after step"):
        for seed in range(100, 120):
            episode(seed, guard_steps=False, check_paths=False)  # the paths are wrong, that is known: what do the steps say?


def test_with_the_tags_not_closing_anything_the_checker_says_so(monkeypatch):
    """The tags' ruler is not the twin's own: a twin that hears of the tags and closes no cell walks through them, and the proof sees it."""
    monkeypatch.setattr(Grid, "close", lambda self, places, keep: None)
    with pytest.raises(AssertionError, match="Blocked path tag"):
        paths_stay_clear(range(40))
    with pytest.raises(AssertionError, match="Blocked path tag"):
        for seed in range(100, 120):
            episode(seed, check_paths=False)  # the paths are wrong, that is known: what do the steps say?


# --- what the package may know ----------------------------------------------------


def imports_of(file: Path) -> list[tuple[int, str]]:
    """Every module a file imports, with its line: "from ..drive import x" and "from .. import drive" alike."""
    found = []
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            found += [(node.lineno, "." * node.level + (node.module or ""))] + [(node.lineno, "." * node.level + f"{node.module or ''}.{a.name}".lstrip(".")) for a in node.names]
    return found


def test_the_twin_cannot_reach_the_robot():
    """Nothing in the package imports medbot.drive or medbot.lite3, by any spelling."""
    files = sorted(PACKAGE.rglob("*.py"))
    assert {f.name for f in files} >= {"__init__.py", "api.py", "sim.py", "planner.py", "grid.py", "follower.py", "body.py", "battery.py", "signal.py", "params.py"}
    for f in files:
        for line, name in imports_of(f):
            assert not {"drive", "lite3"} & set(name.split(".")), f"{f.name}, line {line}: imports {name}"
        text = f.read_text()
        assert "import_module" not in text and "__import__" not in text, f"{f.name}: imports by name"
    assert imports_of(PACKAGE / "body.py")[0][1] == "__future__"  # the reader does find imports


def test_the_core_has_no_clock_and_no_sockets():
    """Only api.py knows about sockets and time: the rest gets the time passed in."""
    never = {"fastapi", "starlette", "asyncio", "time", "datetime", "socket", "threading", "uvicorn"}
    for f in sorted(PACKAGE.rglob("*.py")):
        if f.name in ("api.py", "__init__.py"):
            continue
        for line, name in imports_of(f):
            assert name.lstrip(".").split(".")[0] not in never, f"{f.name}, line {line}: imports {name}"
    assert any(name == "fastapi" for _, name in imports_of(PACKAGE / "api.py"))
