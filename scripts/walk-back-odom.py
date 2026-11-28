#!/usr/bin/env python3
"""Where does the walk back end: by the velocity record, or by the robot's leg odometry?

It runs the real watchdog (onboard/medbot_watchdog.py) against a simulated robot
(medbot.sim): the robot walks 2.47 m forward at 0.3 m/s, as Cerber did on 2026-11-28,
then the laptop is gone for good (a crash: nothing stops the walk back early), and the
watchdog walks the whole record back. Each line is one robot: how much farther it walks
backwards than asked (back_gain; Cerber 1.14-1.20 at 0.3 m/s) and how slowly it follows
a command (lag_s; Cerber about 0.3 s).

    uv run scripts/walk-back-odom.py
    uv run scripts/walk-back-odom.py --curve 0.15 --odom-scale 1.05 --odom-noise 0.005
    uv run scripts/walk-back-odom.py --log 1.35,0.3     # the watchdog's log of that robot, both ways

The columns are where the walk back ended, from where the record began, along the way
out: "+" is past the start (it overshot), "-" is short of it; with --curve, the distance
from the start. "velocity" is the walk back without --odom-link, with the watchdog's old
gain (1.0, what ran on Cerber) and today's (1.25, a patch). "odometry" is with
--odom-link: the watchdog hears the robot's odometry (25 a second, --odom-delay-ms late,
--odom-scale and --odom-noise off from the truth) and steers to the measured start.

A simulation: the robot, its odometry and their errors are guesses until measured on Cerber.
"""

import argparse
import math

from medbot import sim
from medbot.sim import Floor, SimRun

WALK_M = 2.47  # forward on Cerber, 2026-11-28; the walk back went 3.34 m


def run(back_gain: float, lag_s: float, a: argparse.Namespace, odometry: bool, dog_gain: float, said: list[str]) -> tuple[float, str]:
    """(where it ended, the way it walked back) for one robot and one watchdog."""
    floor = Floor(lag_s=lag_s, back_gain=back_gain, odom_scale=a.odom_scale, odom_noise=a.odom_noise, seed=a.seed)
    runner = SimRun(floor, lambda x, y: True, odom_hz=25.0 if odometry else None, odom_delay_s=a.odom_delay_ms / 1000, back_gain=dog_gain)
    runner.idle(1.0)  # standing, linked: the odometry flows before the robot starts, as on the robot
    runner.drive(WALK_M / a.speed, vx=a.speed, yaw=a.curve)
    runner.cut = True  # the laptop is gone: the watchdog stops the robot, pauses, walks it back
    if a.odom_cut_s is not None and runner.odom is not None:
        runner.idle(a.odom_cut_s)
        runner.odom.cut = True  # the odometry is gone too: the rest goes by the velocity record
    for _ in range(int(a.limit_s / 0.5)):
        runner.idle(0.5)
        if runner.dog.state == sim.wd.WAIT:
            break
    way = next((line.split(":")[0].replace("the walk back by the ", "").replace("the walk back by ", "") for line in said if line.startswith("the walk back by")), "velocity record")
    if any(line.startswith("the walk back goes on by the velocity record") for line in said):
        way += ", then the velocity record"
    if runner.dog.state != sim.wd.WAIT:
        way += " (not done in %.0f s)" % a.limit_s
    if a.curve:
        return math.hypot(floor.x, floor.y), way
    return -floor.x, way  # the walk went to +x from 0: past the start is x < 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--speed", type=float, default=0.3, help="m/s forward on the way out")
    p.add_argument("--curve", type=float, default=0.0, metavar="RAD_S", help="turn while walking out, rad/s to the left (0: straight)")
    p.add_argument("--odom-scale", type=float, default=1.0, help="the odometry's ground per true ground")
    p.add_argument("--odom-noise", type=float, default=0.0, metavar="M", help="jitter on each odometry reading, one sigma")
    p.add_argument("--odom-delay-ms", type=float, default=40.0, help="each odometry reading arrives this late (the bridge, the network)")
    p.add_argument("--odom-cut-s", type=float, metavar="S", help="the odometry stops this long after the laptop went (it falls back)")
    p.add_argument("--limit-s", type=float, default=120.0, help="give each walk back this long")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--log", metavar="GAIN,LAG", help="print the watchdog's log for this robot (velocity with 1.25, then odometry)")
    a = p.parse_args()

    said: list[str] = []
    sim.wd.log = lambda *parts: said.append(" ".join(str(x) for x in parts))

    if a.log:
        gain, lag = (float(v) for v in a.log.split(","))
        for odometry in (False, True):
            said.clear()
            end, way = run(gain, lag, a, odometry, sim.wd.BACK_GAIN, said)
            print(f"--- back_gain {gain}, lag_s {lag}: by the {way}, ended {end:+.3f} m")
            print("\n".join("  " + line for line in said))
        return

    what = "from the start" if a.curve else "past the start (+) / short (-)"
    print(f"{WALK_M} m out at {a.speed} m/s" + (f", turning {a.curve} rad/s" if a.curve else "") + f", then no link: where the walk back ends, m {what}")
    print(f"odometry: 25/s, {a.odom_delay_ms:.0f} ms late, scale {a.odom_scale}, noise {a.odom_noise} m"
          + (f", gone {a.odom_cut_s} s after the link" if a.odom_cut_s is not None else ""))
    print(f"{'robot back_gain':>15} {'lag_s':>6}   {'velocity, gain 1.0':>18} {'velocity, gain 1.25':>19}   {'odometry':>9}  the odometry run walked back by")
    for back_gain in (1.0, 1.14, 1.2, 1.35):
        for lag_s in (0.0, 0.3):
            ends = []
            for odometry, dog_gain in ((False, 1.0), (False, sim.wd.BACK_GAIN), (True, sim.wd.BACK_GAIN)):
                said.clear()
                ends.append(run(back_gain, lag_s, a, odometry, dog_gain, said))
            (v1, _), (v125, _), (od, way) = ends
            print(f"{back_gain:15.2f} {lag_s:6.1f}   {v1:+17.3f}m {v125:+18.3f}m   {od:+8.3f}m  {way}")


if __name__ == "__main__":
    main()
