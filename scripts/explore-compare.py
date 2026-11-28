#!/usr/bin/env python3
"""How fast does "explore and find a human" find a person, and how far does it walk?

A simulated building (a corridor with rooms off it), or a real LiDAR floor map
(--map), with the robot at the start and one person somewhere on the floor. Two
ways of choosing the next frontier are tried on the same places for the person:

    gain per second   the frontier that shows the most not-seen floor for each second of walking
    nearest first     always the nearest frontier (the baseline)

"found after": the mean time until the camera sees the person, over all the
places tried. "nobody there": the whole space explored and the robot back.
The planner runs on the laptop against a simulated range sensor (medbot.nav.explore_sim),
not Cerber: no physics, a perfect position.

    uv run scripts/explore-compare.py
    uv run scripts/explore-compare.py --people 100 --range 6
    uv run scripts/explore-compare.py --map nav-local/maps/scan-13-19-42.yaml --start 10.0,5.2
"""

import argparse
import random
import statistics
from pathlib import Path

import numpy as np

from medbot.nav.explore import FLOOR, GrowingMap, Mission
from medbot.nav.explore_sim import World, run
from medbot.nav.floor import FloorMap
from medbot.nav.pose import Pose2D
from medbot.space import load_space

RES = 0.1


def building() -> np.ndarray:
    """20 m x 12 m: a corridor 2 m wide across the middle, four rooms above it and four below, a 1.4 m door to each."""
    w = np.zeros((120, 200), dtype=bool)
    w[0, :] = w[-1, :] = w[:, 0] = w[:, -1] = True
    w[50, :] = w[70, :] = True
    for c in (50, 100, 150):
        w[:50, c] = w[70:, c] = True
    for c in (25, 75, 125, 175):
        w[50, c - 7 : c + 7] = w[70, c - 7 : c + 7] = False
    return w


def seen_fraction_of_floor(world: World, floor: np.ndarray, grid: GrowingMap) -> float:
    """Part of the true reachable floor that is marked floor on `grid`."""
    f_rows, f_cols = np.nonzero(floor)
    if not len(f_rows):
        return 0.0
    fx = world.origin[0] + (f_cols + 0.5) * world.resolution
    fy = world.origin[1] + (world.walls.shape[0] - 1 - f_rows + 0.5) * world.resolution
    gr, gc = grid._rows_cols(fx, fy)
    ok = grid._inside(gr, gc)
    hit = np.zeros(len(f_rows), dtype=bool)
    hit[ok] = grid.cells[gr[ok], gc[ok]] == FLOOR
    return float(hit.mean())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--space", type=Path, default=None, help="a unified space folder (e.g. spaces/space-v1)")
    p.add_argument("--map", type=Path, default=None, help="a map_server YAML file to use as the hidden world")
    p.add_argument("--start", default=None, metavar="X,Y", help="start position in metres (required with --map)")
    p.add_argument("--res", type=float, default=RES, help="growing map cell size in metres")
    p.add_argument("--people", type=int, default=40, help="how many places for the person to try")
    p.add_argument("--range", type=float, default=4.0, help="the range sensor's reach, m")
    p.add_argument("--detect-range", type=float, default=3.0, help="the camera's person-detection reach, m")
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args()

    if a.space is not None:
        sp = load_space(a.space)
        home = tuple(float(v) for v in a.start.split(",")) if a.start else (sp.start.x, sp.start.y)
        base_world = World.from_space(sp)
        label = f"{sp.name} (closed), {base_world.walls.shape[1] * base_world.resolution:.1f} m x {base_world.walls.shape[0] * base_world.resolution:.1f} m"
    elif a.map is not None:
        if a.start is None:
            p.error("--start X,Y is required with --map")
        sx, sy = (float(v) for v in a.start.split(","))
        home = (sx, sy)
        fmap = FloorMap.load(a.map)
        base_world = World.from_floor_map(fmap)
        label = f"{a.map.name}, {fmap.shape[1] * fmap.resolution:.1f} m x {fmap.shape[0] * fmap.resolution:.1f} m"
    else:
        home = tuple(float(v) for v in a.start.split(",")) if a.start else (1.5, 6.0)
        base_world = World(building(), RES)
        label = "a corridor with 8 rooms, 20 m x 12 m"

    start = Pose2D(home[0], home[1], 0.0)
    walls, wres = base_world.walls, base_world.resolution
    floor = base_world.reachable_floor(*home)
    rows, cols = np.nonzero(floor)
    if not len(rows):
        p.error(f"start {home} is not on free floor")
    clear_cells = max(1, int(round(0.3 / wres)))
    rng = random.Random(a.seed)
    places: list[tuple[float, float]] = []
    tries = 0
    while len(places) < a.people and tries < a.people * 200:
        tries += 1
        i = rng.randrange(len(rows))
        r, c = int(rows[i]), int(cols[i])
        near = walls[max(0, r - clear_cells) : r + clear_cells + 1, max(0, c - clear_cells) : c + clear_cells + 1]
        if not near.any():  # a person does not lie inside a wall: 0.3 m clear of any
            x = base_world.origin[0] + (c + 0.5) * wres
            y = base_world.origin[1] + (walls.shape[0] - 1 - r + 0.5) * wres
            places.append((x, y))

    print(
        f"{label}, {floor.sum() * wres * wres:.0f} m2 of floor; "
        f"sensor {a.range} m, camera {a.detect_range} m; 0.3 m/s; {len(places)} places for the person"
    )
    print(f"{'':16} {'found after':>12} {'worst':>7} {'not found':>10}   {'nobody there: time':>19} {'walked':>8} {'floor seen':>11}")
    for name, options in (("gain per second", {}), ("nearest first", {"nearest_first": True})):
        times, missed = [], 0
        for place in places:
            m = Mission(base_world.empty_grid(a.res), home, budget_s=3600.0, sensor_range=a.range, detect_range=a.detect_range, **options)
            run(World(walls, wres, base_world.origin, people=[place]), m, start, detect_range=a.detect_range)
            if m.found:
                times.append(m.found[0].t_s)
            else:
                missed += 1
        m = Mission(base_world.empty_grid(a.res), home, budget_s=3600.0, sensor_range=a.range, detect_range=a.detect_range, **options)
        whole = run(World(walls, wres, base_world.origin), m, start, detect_range=a.detect_range)
        seen = seen_fraction_of_floor(base_world, floor, m.grid)
        mean_s = f"{statistics.mean(times):10.0f} s" if times else f"{'-':>12}"
        worst_s = f"{max(times):5.0f} s" if times else f"{'-':>7}"
        print(f"{name:16} {mean_s} {worst_s} {missed:10d}   {whole.time_s:17.0f} s {m.walked_m:6.0f} m {seen:10.1%}")


if __name__ == "__main__":
    main()
