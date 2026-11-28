"""Link loss, the walk back and "look for connection", on a simulated floor.

The real watchdog runs against a robot on a flat floor (medbot.sim). The
laptop is heard only inside the coverage. No sockets, no waiting: a fake
clock. This shows the watchdog's logic, not how the real Lite3 walks.
"""

import math

from medbot.sim import Floor, SimRun, wd  # wd: the watchdog module, loaded by sim.py

EDGE = 2.0


def inside(x, y):
    """A wall of no signal at 2 m."""
    return x < EDGE


def strip(x, y):
    """A dead strip 1 m wide, coverage again behind it."""
    return x < EDGE or x > EDGE + 1.0


def test_walks_out_of_coverage_and_gets_back():
    run = SimRun(Floor(), inside)
    run.drive(12.0, vx=0.3)  # would reach 3.6 m
    assert run.floor.x < EDGE
    assert run.dog.state == wd.WAIT
    assert run.acked_state == wd.WAIT


def test_it_walks_back_only_as_far_as_it_needs():
    run = SimRun(Floor(), inside)
    run.drive(12.0, vx=0.3)
    assert run.floor.x > EDGE - 0.3  # not the whole 10 s of record, which would be 3 m


def test_a_held_key_does_not_send_it_back_out():
    run = SimRun(Floor(), inside)
    run.drive(30.0, vx=0.3)  # W held the whole time
    assert run.floor.x < EDGE
    assert run.dog.stops == 2  # the loss, and the end of the walk back


# A robot that walks as Cerber did on 2026-11-28: its speed follows the command in about 0.3 s,
# and backwards it covers 1.2 times the ground asked (1.14-1.20 measured at 0.3 m/s).
def cerber(**knobs):
    return Floor(**{"lag_s": 0.3, "back_gain": 1.2, **knobs})


def test_the_laptop_dies_it_retraces_a_curve():
    run = SimRun(cerber(), lambda x, y: True)
    run.drive(6.0, vx=0.3, yaw=0.3)
    run.cut = True
    run.idle(40.0)
    assert run.dog.state == wd.WAIT
    assert math.hypot(run.floor.x, run.floor.y) < 0.2  # after about 1.7 m of path, a little short
    assert 0 <= run.floor.heading < 0.2  # also short on the turn: each leg starts from standing


def walk_out_with_stutters(run):
    """About 2.5 m out, with what Tailscale did on 2026-11-28: medbot's own short stops, and
    silences that the watchdog stops for and that heal in its pause."""
    run.drive(3.0, vx=0.3)
    run.idle(0.3)  # medbot's dead-man stop, then the key again
    run.drive(2.0, vx=0.3)
    run.cut = True
    run.drive(0.7, vx=0.3)  # the watchdog stops the robot
    run.cut = False
    run.drive(3.0, vx=0.3)  # heals in the pause: driving goes on
    run.cut = True
    run.idle(60.0)


def test_never_farther_back_than_it_came():
    for gain in (1.0, 1.14, 1.2, wd.BACK_GAIN):
        run = SimRun(cerber(back_gain=gain), lambda x, y: True)
        walk_out_with_stutters(run)
        assert run.dog.state == wd.WAIT
        assert run.floor.x > -0.01, gain  # the record starts where the robot started


def test_the_old_walk_back_went_too_far():
    # As on Cerber on 2026-11-28: the old walk back replayed what was asked, at 0.3 m/s.
    old = {"back_mps": 0.3, "back_yaw": 1.0, "back_gain": 1.0, "ramp_s": 0.0, "fresh_s": float("inf"), "leg_m": 0.0}
    run = SimRun(cerber(back_gain=1.14), lambda x, y: True, **old)
    walk_out_with_stutters(run)
    assert run.floor.x < -0.2


def test_look_for_connection_crosses_a_dead_strip():
    run = SimRun(Floor(), strip)
    run.drive(12.0, vx=0.3)
    run.send(wd.PROBE_CMD.pack(b"MBWDprob", 0.3, 0.0, 0.0, 5.0))
    run.idle(8.0)
    assert run.floor.x > EDGE + 1.0
    assert run.dog.state == wd.DRIVE


def test_look_for_connection_in_a_dead_end_comes_back():
    run = SimRun(cerber(), inside)
    run.drive(12.0, vx=0.3)
    run.send(wd.PROBE_CMD.pack(b"MBWDprob", 0.3, 0.0, 0.0, 5.0))
    run.idle(40.0)
    assert run.floor.x < EDGE
    assert run.dog.state == wd.WAIT


def test_an_imperfect_robot_still_gets_back():
    ok = 0
    for seed in range(200):
        run = SimRun(Floor(lag_s=0.3, back_gain=0.8, yaw_drift=0.05, noise=0.1, seed=seed), inside)
        run.drive(12.0, vx=0.3)
        run.idle(15.0)
        ok += run.floor.x < EDGE
    assert ok >= 190
