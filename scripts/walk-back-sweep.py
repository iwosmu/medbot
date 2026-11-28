#!/usr/bin/env python3
"""How often does the walk back bring the robot into coverage again?

It runs the real watchdog against a simulated robot (medbot.sim) many times:
the robot walks straight out of the coverage, loses the link, and walks back.
Each line is one kind of imperfect robot, 100 runs with different noise.

    uv run scripts/walk-back-sweep.py
    uv run scripts/walk-back-sweep.py --record-s 5 --speed 0.6

Two things are tried in each run:
  * walk back: the robot crosses the edge with the key held. "back" is the part
    of runs that ended inside the coverage, "past edge" the furthest any run got
    beyond the edge before it stopped.
  * look: then the person answers "look for connection" forward, with nothing
    but dead zone ahead. The robot walks out for --look-s and must come back the
    same way. "back" again, and "worst" is how far outside the worst run ended.
    This is the hard one: a long way back with nothing to correct it.
A line with "-" never reached the edge: that robot turns too much to walk there.

The knobs are guesses until they are measured on Cerber (docs/plans, Part B).
"""

import argparse
import itertools
import math

from medbot import sim
from medbot.sim import Floor, SimRun

EDGE = 2.0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--record-s", type=float, default=10.0, help="how much movement the watchdog remembers")
    p.add_argument("--pause-ms", type=int, default=2000, help="silence after the stop before the walk back")
    p.add_argument("--speed", type=float, default=0.3, help="m/s forward")
    p.add_argument("--look-s", type=float, default=5.0, help="how long 'look for connection' walks")
    p.add_argument("--runs", type=int, default=100)
    a = p.parse_args()
    sim.wd.log = lambda *parts: None  # thousands of runs: no log lines

    walk_s = EDGE / a.speed + 5.0  # across the edge, the key held on
    # The walk back: the record's ground at --back-mps, in legs, with a listen after each.
    ground = a.record_s * a.speed
    walk_back_s = ground / sim.wd.BACK_MPS * 1.5 + math.ceil(ground / sim.wd.LEG_M) * sim.wd.LISTEN_S
    wait_s = a.pause_ms / 1000 + walk_back_s + 3.0
    look = sim.wd.PROBE_CMD.pack(sim.wd.PROBE_MAGIC, a.speed, 0.0, 0.0, a.look_s)
    print(f"edge at {EDGE} m, {a.speed} m/s, record {a.record_s} s, pause {a.pause_ms} ms, look {a.look_s} s, {a.runs} runs a line")
    print(f"{'':28}{'walk back':^17} {'look, dead end':^15}")
    print(f"{'back_gain':>9} {'yaw_drift':>9} {'lag_s':>6}   {'back':>5} {'past edge':>10}  {'back':>5} {'worst':>8}")
    # back_gain 1.2: Cerber at 0.3 m/s on 2026-11-28 (1.14-1.20); lag_s 0.3: its start from standing.
    for back_gain, yaw_drift, lag_s in itertools.product((1.2, 1.0, 0.8, 0.6), (0.0, 0.05, 0.1, 0.2), (0.0, 0.3)):
        lost = back = looked_back = 0
        furthest = worst = 0.0
        for seed in range(a.runs):
            floor = Floor(lag_s=lag_s, back_gain=back_gain, yaw_drift=yaw_drift, noise=0.1, seed=seed)
            run = SimRun(floor, lambda x, y: x < EDGE, record_s=a.record_s, pause_s=a.pause_ms / 1000)
            reached = 0.0
            for _ in range(round((walk_s + wait_s) * 10)):
                run.drive(0.1, vx=a.speed)
                reached = max(reached, floor.x)
            if reached < EDGE:
                continue  # it never left the coverage
            lost += 1
            back += floor.x < EDGE
            furthest = max(furthest, reached - EDGE)
            if run.dog.state != sim.wd.WAIT:
                continue
            run.send(look)
            run.idle(a.look_s + a.pause_ms / 1000 + walk_back_s + 3.0)  # the look, then back along it and the older record
            looked_back += floor.x < EDGE
            worst = max(worst, floor.x - EDGE)
        head = f"{back_gain:9.1f} {yaw_drift:9.2f} {lag_s:6.1f}   "
        if not lost:
            print(head + f"{'-':>5} {'-':>10}  {'-':>5} {'-':>8}")
        else:
            print(head + f"{back / lost:5.0%} {furthest:9.2f}m  {looked_back / lost:5.0%} {worst:7.2f}m")


if __name__ == "__main__":
    main()
