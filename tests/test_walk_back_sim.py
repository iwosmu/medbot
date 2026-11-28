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


def test_the_laptop_dies_it_retraces_a_curve():
    run = SimRun(Floor(), lambda x, y: True)
    run.drive(6.0, vx=0.3, yaw=0.3)
    run.cut = True
    run.idle(20.0)
    assert math.hypot(run.floor.x, run.floor.y) < 0.1  # after about 2 m of path
    assert abs(run.floor.heading) < 0.1


def test_look_for_connection_crosses_a_dead_strip():
    run = SimRun(Floor(), strip)
    run.drive(12.0, vx=0.3)
    run.send(wd.PROBE_CMD.pack(b"MBWDprob", 0.3, 0.0, 0.0, 5.0))
    run.idle(8.0)
    assert run.floor.x > EDGE + 1.0
    assert run.dog.state == wd.DRIVE


def test_look_for_connection_in_a_dead_end_comes_back():
    run = SimRun(Floor(), inside)
    run.drive(12.0, vx=0.3)
    run.send(wd.PROBE_CMD.pack(b"MBWDprob", 0.3, 0.0, 0.0, 5.0))
    run.idle(15.0)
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
