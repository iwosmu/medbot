#!/usr/bin/env python3
"""How fast does "explore and find a human" find a person, and how far does it walk?

A simulated building (a corridor with rooms off it), the robot at one end,
one person somewhere on the floor. Two ways of choosing the next frontier
are tried on the same places for the person:

    gain per second   the frontier that shows the most not-seen floor for each second of walking
    nearest first     always the nearest frontier (the baseline)

"found after": the mean time until the camera sees the person, over all the
places tried. "nobody there": the whole space explored and the robot back.
Simulation only (medbot.nav.explore_sim): no physics, a perfect position.

    uv run scripts/explore-compare.py
    uv run scripts/explore-compare.py --people 100 --range 6
"""

import argparse
import random
import statistics

import numpy as np

from medbot.nav.explore import FLOOR, GrowingMap, Mission
from medbot.nav.explore_sim import World, run
from medbot.nav.pose import Pose2D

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


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--people", type=int, default=40, help="how many places for the person to try")
    p.add_argument("--range", type=float, default=4.0, help="the range sensor's reach, m")
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args()

    walls, start, home = building(), Pose2D(1.5, 6.0, 0.0), (1.5, 6.0)
    floor = World(walls, RES).reachable_floor(*home)
    rows, cols = np.nonzero(floor)
    rng = random.Random(a.seed)
    places = []
    while len(places) < a.people:
        i = rng.randrange(len(rows))
        x, y = (cols[i] + 0.5) * RES, (walls.shape[0] - 1 - rows[i] + 0.5) * RES
        near = walls[max(0, rows[i] - 3) : rows[i] + 4, max(0, cols[i] - 3) : cols[i] + 4]
        if not near.any():  # a person does not lie inside a wall: 0.3 m clear of any
            places.append((x, y))

    print(f"a corridor with 8 rooms, 20 m x 12 m, {floor.sum() * RES * RES:.0f} m2 of floor; sensor range {a.range} m; 0.3 m/s; {a.people} places for the person")
    print(f"{'':16} {'found after':>12} {'worst':>7} {'not found':>10}   {'nobody there: time':>19} {'walked':>8} {'floor seen':>11}")
    for name, options in (("gain per second", {}), ("nearest first", {"nearest_first": True})):
        times, missed = [], 0
        for place in places:
            m = Mission(GrowingMap(20.0, 12.0, RES), home, budget_s=3600.0, sensor_range=a.range, **options)
            run(World(walls, RES, people=[place]), m, start)
            if m.found:
                times.append(m.found[0].t_s)
            else:
                missed += 1
        m = Mission(GrowingMap(20.0, 12.0, RES), home, budget_s=3600.0, sensor_range=a.range, **options)
        whole = run(World(walls, RES), m, start)
        seen = float((m.grid.cells == FLOOR)[floor].mean())
        print(f"{name:16} {statistics.mean(times):10.0f} s {max(times):5.0f} s {missed:10d}   {whole.time_s:17.0f} s {m.walked_m:6.0f} m {seen:10.1%}")


if __name__ == "__main__":
    main()
