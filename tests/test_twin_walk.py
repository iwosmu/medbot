"""The twin walking: turn in place and walk straight, stop, nobody watching, teleport, the time scale, battery and signal.

The clock is passed in: no test here sleeps.
"""

import math

import numpy as np
import pytest

from medbot.twin import params, signal
from medbot.twin.battery import Battery
from medbot.twin.body import Pose, moved, wrap
from medbot.twin.follower import Follower
from medbot.twin.grid import Grid
from medbot.twin.sim import Twin

from test_twin_proof import Log, a_map, assert_clear, house, run

STEP = params.STEP_S


def steps_of(twin: Twin) -> list:
    """Record (pose, v, w, mode) after every step from now on."""
    step, seen = twin._step, []
    twin._step = lambda: (step(), seen.append((twin.pose, twin.v, twin.w, twin.mode)))
    return seen


def off_the_line(p: Pose, a, b) -> float:
    """Metres from a pose to the line piece a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p.x - a[0]) * dx + (p.y - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p.x - a[0] - t * dx, p.y - a[1] - t * dy)


# --- the body and the follower ------------------------------------------------------


def test_the_body_goes_where_the_speeds_say_and_not_faster_than_the_limits():
    assert moved(Pose(1.0, 2.0, 0.0), 0.3, 0.0, 1.0) == Pose(1.3, 2.0, 0.0)
    p = moved(Pose(0.0, 0.0, 0.0), 0.0, 0.5, 1.0)
    assert (p.x, p.y) == (0.0, 0.0) and p.yaw == pytest.approx(0.5)
    p = moved(Pose(0.0, 0.0, math.pi / 2), 9.0, -9.0, 0.1)  # asked for far too much
    assert p.yaw == pytest.approx(math.pi / 2 - 0.05) and math.hypot(p.x, p.y) == pytest.approx(0.03)
    assert moved(Pose(0.0, 0.0, 0.0), -1.0, 0.0, 1.0) == Pose(0.0, 0.0, 0.0)  # never backwards
    assert wrap(3 * math.pi) == pytest.approx(math.pi) and wrap(-math.pi / 2 - 2 * math.pi) == pytest.approx(-math.pi / 2)


def test_the_follower_turns_first_then_walks_and_ends_on_the_point():
    f = Follower([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])
    pose = Pose(0.0, 0.0, math.pi / 2)
    assert f.command(pose, STEP) == (0.0, -params.W_MAX_RADPS) and not f.done(pose)  # turn right, in place
    assert f.left(pose) == pytest.approx((2.0, math.pi))  # a quarter turn now, a quarter turn at the corner
    pose = Pose(0.0, 0.0, 0.01)
    assert f.command(pose, STEP) == (0.0, pytest.approx(-0.2))  # the last of the turn is as small as what is left
    assert f.command(Pose(0.0, 0.0, 0.0), STEP) == (params.V_MAX_MPS, 0.0)
    v, w = f.command(Pose(0.99, 0.0, 0.0), STEP)
    assert v == pytest.approx(0.2) and w == 0.0  # the last step is as short as what is left
    assert f.command(Pose(1.0, 0.0, 0.0), STEP) == (0.0, params.W_MAX_RADPS) and f.next == 2  # at the corner: on to the next point
    assert f.done(Pose(1.0, 1.0, 1.0)) and f.command(Pose(1.0, 1.0, 1.0), STEP) == (0.0, 0.0) and f.left(Pose(1.0, 1.0, 1.0)) == (0.0, 0.0)


def test_a_walk_turns_in_place_walks_straight_and_arrives():
    m = house()
    twin = Twin(m)
    twin.teleport(-1.2, 3.7, 0.0)
    log = Log()
    twin._emit = log
    seen = steps_of(twin)
    start = twin.pose
    path = twin.goto(-0.2, -0.7, id=4)  # round the cabinet's corner: a path with a corner in it
    points = twin.follower.points
    assert len(points) == 3 and twin.mode == "turning" and twin.state()["goal"] == {"x": -0.2, "y": -0.7} and twin.state()["path_id"] == 4
    now = run(twin, path["eta_s"] + 2.0)
    # It is there, exactly, and says so once.
    assert (twin.pose.x, twin.pose.y) == pytest.approx((-0.2, -0.7), abs=1e-9)
    assert twin.mode == "idle" and twin.v == 0 and twin.follower is None and twin.goal is None and twin.path is None and twin.path_id is None
    assert twin.outbox == [path, {"t": "stopped", "reason": "arrived"}]
    assert log.kinds() == ["twin.goto", "twin.arrived"] and log.events[-1][1] == {"x": -0.2, "y": -0.7, "odometer_m": path["length_m"]}
    assert twin.odometer == pytest.approx(path["length_m"], abs=0.005) and twin.state()["odometer_m"] == path["length_m"]
    # Each step turned in place or walked straight, within the limits, on one of the path's lines.
    before, turned, walked = start, 0, 0
    for pose, v, w, mode in seen:
        if pose == before:
            assert mode == "idle" and v == 0 and w == 0  # after the arrival
            continue
        way = math.hypot(pose.x - before.x, pose.y - before.y)
        turn = abs(wrap(pose.yaw - before.yaw))
        if way == 0:
            assert mode == "turning" and 0 < turn <= params.W_MAX_RADPS * STEP + 1e-12 and v == 0 and 0 < abs(w) <= params.W_MAX_RADPS
            turned += 1
        else:
            assert turn < 1e-9 and 0 < way <= params.V_MAX_MPS * STEP + 1e-12
            assert (mode, v) == ("walking", pytest.approx(way / STEP)) or (mode, v) == ("idle", 0)  # the step that arrives says "idle", speed zero
            walked += 1
        assert min(off_the_line(pose, a, b) for a, b in zip(points, points[1:])) < 1e-9
        assert_clear(m, pose.x, pose.y)
        before = pose
    assert turned > 40 and walked > 300 and seen[-1][3] == "idle"
    # The time it took is the time the path message promised.
    assert (turned + walked) * STEP == pytest.approx(path["eta_s"], abs=1.0)
    run(twin, 1.0, now)
    assert twin.outbox == [path, {"t": "stopped", "reason": "arrived"}] and log.kinds() == ["twin.goto", "twin.arrived"]  # and it stays there


def test_stop_is_speed_zero_at_once_and_the_path_is_gone():
    log = Log()
    twin = Twin(house(), emit=log)
    twin.goto(1.2, 2.5)
    now = run(twin, 8.0)
    assert twin.mode == "walking" and twin.state()["v"] == 0.3
    twin.outbox.clear()
    pose = twin.pose
    assert twin.stop() == {"t": "stopped", "reason": "operator"}
    state = twin.state()  # before any more time has passed
    assert state["v"] == 0 and state["w"] == 0 and state["mode"] == "idle" and state["goal"] is None and state["path_id"] is None
    assert twin.path is None and twin.follower is None and twin.outbox == [{"t": "stopped", "reason": "operator"}]
    assert log.events[-1] == ("twin.stopped", {"reason": "operator", "x": round(pose.x, 3), "y": round(pose.y, 3)})
    run(twin, 5.0, now)
    assert twin.pose == pose and twin.odometer == pytest.approx(twin.state()["odometer_m"], abs=0.005)  # and it does not start again by itself
    # A stop with nothing under way is still said and logged: the operator pressed it.
    twin.outbox.clear()
    twin.stop()
    assert twin.outbox == [{"t": "stopped", "reason": "operator"}] and log.kinds().count("twin.stopped") == 2


# --- nobody watching ----------------------------------------------------------------


def test_the_twin_stops_3_s_after_the_last_socket_closed_during_a_walk():
    log = Log()
    twin = Twin(house(), emit=log)
    twin.socket_opened()
    twin.socket_opened()  # two tabs
    twin.goto(4.0, 3.0)  # 22 s of walking
    now = run(twin, 2.0)
    twin.socket_closed(now)
    now = run(twin, 5.0, now)
    assert twin.follower is not None  # one tab is still there
    twin.socket_closed(now)
    now = run(twin, 2.9, now)
    assert twin.follower is not None and twin.mode == "walking"
    twin.outbox.clear()
    now = run(twin, 0.2, now)
    assert twin.follower is None and twin.v == 0 and twin.mode == "idle" and twin.outbox == [{"t": "stopped", "reason": "silent"}]
    assert log.events[-1][0] == "twin.stopped" and log.events[-1][1]["reason"] == "silent"
    pose = twin.pose
    run(twin, 5.0, now)
    assert twin.pose == pose


def test_the_3_s_are_of_the_clock_not_of_simulated_time():
    twin = Twin(house())
    twin.set_scale(2)
    twin.socket_opened()
    twin.goto(4.0, 3.0)  # 22 s of walking: 11 s of the clock at this scale
    now = run(twin, 0.5)
    twin.socket_closed(now)
    now = run(twin, 2.9, now)  # 5.8 s of simulated time went by
    assert twin.follower is not None
    run(twin, 0.2, now)
    assert twin.follower is None and {"t": "stopped", "reason": "silent"} in twin.outbox


def test_a_tab_that_comes_back_within_3_s_keeps_the_walk():
    twin = Twin(house())
    twin.socket_opened()
    twin.goto(4.0, 3.0)  # 22 s of walking
    now = run(twin, 1.0)
    twin.socket_closed(now)  # the page is loaded again
    now = run(twin, 2.5, now)
    twin.socket_opened()
    now = run(twin, 6.0, now)
    assert twin.follower is not None and twin.mode == "walking"
    twin.socket_closed(now)  # and then closed for good: 3 s from this close
    now = run(twin, 2.9, now)
    assert twin.follower is not None
    run(twin, 0.2, now)
    assert twin.follower is None


def test_a_walk_no_socket_ever_saw_is_left_alone():
    twin = Twin(house())
    twin.goto(1.2, 2.5)  # over REST, no socket open
    run(twin, 60.0)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.2, 2.5), abs=1e-9) and {"t": "stopped", "reason": "arrived"} in twin.outbox
    # Also when a tab was open and closed long before the walk began: nobody watched this walk.
    twin = Twin(house())
    twin.socket_opened()
    twin.socket_closed(1.0)
    now = run(twin, 10.0)
    twin.goto(1.2, 2.5)
    run(twin, 60.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.2, 2.5), abs=1e-9)
    # A tab that opens during such a walk and closes again makes it a watched one.
    twin = Twin(house())
    twin.goto(1.2, 2.5)
    now = run(twin, 1.0)
    twin.socket_opened()
    twin.socket_closed(now)
    run(twin, 3.1, now)
    assert twin.follower is None and {"t": "stopped", "reason": "silent"} in twin.outbox
    # And with nothing under way there is nothing to stop.
    twin.outbox.clear()
    run(twin, 10.0, now + 3.1)
    assert twin.outbox == []


# --- teleport ---------------------------------------------------------------------


def test_teleport_puts_the_robot_there():
    m = house()
    log = Log()
    twin = Twin(m, emit=log)
    assert twin.teleport(1.2344, 2.5, 7.0) is None  # the place as given, the yaw brought into -pi to pi
    assert twin.pose == Pose(1.2344, 2.5, pytest.approx(7.0 - 2 * math.pi)) and twin.mode == "idle" and twin.outbox == []
    assert log.events == [("twin.teleport", {"x": 1.234, "y": 2.5, "yaw": round(7.0 - 2 * math.pi, 3), "snapped": False})]
    assert twin.walkable_rev == 1  # the same area: the page need not draw again
    # Snapped like a goal: in the wall it lands on the nearest allowed cell.
    assert twin.teleport(2.04, 3.02, 0.0) is None
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.575, 3.025)) and log.events[-1][1]["snapped"] is True
    assert_clear(m, twin.pose.x, twin.pose.y)
    # Too far from any allowed place: refused, and the robot stays.
    pose = twin.pose
    assert twin.teleport(-1.4, -0.4, 0.0) == {"t": "rejected", "id": None, "reason": "occupied", "nearest": {"x": -0.475, "y": -0.375}}
    assert twin.teleport(5.8, 4.3, 0.0)["reason"] == "unknown" and twin.teleport(10.0, 10.0, 0.0)["reason"] == "out_of_map"
    assert twin.pose == pose and log.kinds().count("twin.rejected") == 3 and log.events[-1][1]["what"] == "teleport"


def test_teleport_ends_a_walk():
    twin = Twin(house())
    twin.goto(1.2, 2.5)
    now = run(twin, 8.0)
    twin.outbox.clear()
    twin.teleport(3.0, 3.0, 1.0)
    # "operator", not "replaced": the page then takes the old path's line away.
    assert twin.outbox == [{"t": "stopped", "reason": "operator"}] and twin.follower is None and twin.path is None and twin.goal is None
    assert twin.state()["v"] == 0 and twin.state()["mode"] == "idle"
    run(twin, 5.0, now)
    assert twin.pose == Pose(3.0, 3.0, 1.0)
    # A teleport that is refused leaves a walk alone, as a refused goal does.
    twin.goto(4.0, 3.0)
    twin.outbox.clear()
    assert twin.teleport(10.0, 10.0, 0.0)["t"] == "rejected" and twin.follower is not None and twin.outbox == []


def test_teleport_into_another_area_changes_what_is_walkable():
    m = house()
    twin = Twin(m)
    cells = m["width"] * m["height"]
    before = np.frombuffer(twin.walkable(), dtype=np.uint8).reshape(m["height"], m["width"])
    at = lambda grid, x, y: int(grid[twin.grid.cell(x, y)[::-1]])  # noqa: E731
    assert len(twin.walkable()) == cells and set(np.unique(before)) == {0, 1, 2}
    assert at(before, 0.0, 0.0) == 2 and at(before, 4.0, 3.0) == 2 and at(before, 4.95, -0.45) == 1 and at(before, 2.05, 0.0) == 0 and at(before, 1.9, 3.0) == 0
    assert np.array_equal(before > 0, twin.mask.ok[1:-1, 1:-1])
    assert twin.teleport(4.95, -0.45, 0.0) is None  # into the closet
    assert twin.walkable_rev == 2 and twin.state()["walkable_rev"] == 2
    after = np.frombuffer(twin.walkable(), dtype=np.uint8).reshape(m["height"], m["width"])
    assert at(after, 0.0, 0.0) == 1 and at(after, 4.95, -0.45) == 2 and np.array_equal(after > 0, before > 0)
    # From in there the rooms cannot be reached, and a goal in the closet can.
    answer = twin.goto(0.0, 0.0)
    assert answer["reason"] == "unreachable" and 4.0 < answer["nearest"]["x"] < 5.9 and answer["nearest"]["y"] < 0.5
    assert twin.goto(5.2, -0.6)["t"] == "path"
    twin.teleport(5.0, -0.5, 0.0)
    assert twin.walkable_rev == 2  # within the closet: no change
    twin.teleport(0.0, 0.0, 0.0)
    assert twin.walkable_rev == 3 and twin.walkable() == before.tobytes()


# --- the time scale -----------------------------------------------------------------


def test_scaled_time_is_the_same_walk_in_less_of_the_clock():
    walks = {}
    for scale in params.SCALES:
        twin = Twin(house())
        assert twin.set_scale(scale) and twin.state()["scale"] == scale and twin.hello()["scale"] == scale
        seen = steps_of(twin)
        twin.teleport(-1.2, 3.7, 0.0)
        twin.goto(-0.2, -0.7)
        ticks = 0
        while twin.follower is not None:
            ticks += 1
            twin.advance(ticks * 0.05)
        walks[scale] = (ticks, [s[0] for s in seen if s[0] != twin.pose] + [twin.pose], twin.time, twin.battery.used_wh)  # up to the step that arrives
    ticks, poses, _, _ = walks[1]
    assert ticks == len(poses) > 300  # at scale 1 a tick is a step
    for scale in (2, 4, 8):
        assert walks[scale][1] == poses  # the very same steps: the limits are in simulated time
        assert walks[scale][0] == math.ceil(ticks / scale)  # in a half, a quarter, an eighth of the ticks
        assert walks[scale][2] == pytest.approx(walks[scale][0] * scale * STEP) and walks[scale][3] == pytest.approx(walks[1][3], rel=0.02)


@pytest.mark.parametrize("bad", [0, 3, 16, -1, 0.5, "4", None, True, [4]])
def test_only_1_2_4_and_8_are_scales(bad):
    twin = Twin(house())
    twin.set_scale(4)
    assert twin.set_scale(bad) is False and twin.scale == 4


def test_time_passes_in_whole_steps_and_a_held_up_server_does_not_make_the_twin_leap():
    twin = Twin(None, now=3.0)
    twin.start(100.0)  # the server starts later than the twin was made: that time is not run
    twin.advance(100.04)
    assert twin.time == 0.0  # less than a step: kept for later
    twin.advance(100.06)
    assert twin.time == pytest.approx(0.05)
    twin.advance(100.06)
    twin.advance(99.0)  # a clock that goes back runs nothing
    assert twin.time == pytest.approx(0.05)
    twin.advance(200.0)  # the server hung: half a second is run, the rest is lost
    assert twin.time == pytest.approx(0.05 + params.MAX_CATCH_UP_S)
    twin.set_scale(8)
    twin.advance(200.05)
    assert twin.time == pytest.approx(0.55 + 8 * 0.05)


# --- battery ----------------------------------------------------------------------


def test_the_battery_falls_faster_walking_than_standing():
    standing, walking = Battery(), Battery()
    standing.use(0.0, 600)
    walking.use(0.3, 600)
    assert standing.used_wh == pytest.approx(63 * 600 / 3600) and walking.used_wh == pytest.approx((63 + 70 * 0.3) * 600 / 3600)
    assert walking.pct < standing.pct < 100 and standing.pct == pytest.approx(100 - 100 * 10.5 / 126.72)
    assert standing.report(0.0) == {"pct": 91.7, "watts": 63, "eta_min": 111, "used_wh": 10.5, "source": "sim"}
    assert walking.report(0.3) == {"pct": 89.0, "watts": 84, "eta_min": 81, "used_wh": 14.0, "source": "sim"}
    # The vendor says 1.5 to 2 h with no load: standing is the 2 h, walking at full speed the 1.5 h.
    full_and_walking = Battery()
    full_and_walking.average_w = full_and_walking.watts(0.3)  # it has walked for a while: the minutes left are from the last minute's watts
    assert Battery().report(0.0)["eta_min"] == 121 and full_and_walking.report(0.3)["eta_min"] == 91
    # In the twin: ten minutes standing, then the same with a walk in it.
    still, moving = Twin(house()), Twin(house())
    for twin in (still, moving):
        twin.set_scale(8)
    moving.goto(4.0, 3.0)
    run(still, 75.0)
    run(moving, 75.0)
    assert still.time == pytest.approx(600) and still.battery.used_wh == pytest.approx(10.5, rel=1e-6) and moving.odometer > 4
    assert moving.battery.used_wh == pytest.approx(10.5 + 70 * moving.odometer / 3600, rel=1e-3)  # 70 W for each m/s is 70 Ws for each metre
    assert moving.state()["battery"]["pct"] < still.state()["battery"]["pct"] and still.state()["battery"]["source"] == "sim"


def test_the_minutes_left_do_not_jump_between_a_turn_and_a_straight_piece():
    """They were counted from the watts of now: 63 W turning, 84 W walking, so 86 and 114 minutes by turns at every corner."""
    assert params.BATTERY_ETA_AVERAGE_S == 60.0
    twin = Twin(house())
    twin.battery.used_wh = 6.0  # some way into a mission
    twin.goto(4.0, 3.0)  # out of the left room by the door: turns and straight pieces
    seen, now = [], 0.0
    while twin.follower is not None:
        now = run(twin, 0.1, now)
        seen.append((twin.mode, twin.state()["battery"]))
    modes = [mode for mode, _ in seen]
    assert modes.count("turning") > 20 and modes.count("walking") > 100 and "".join(m[0] for m in modes).count("tw") >= 2  # it turned more than once
    minutes = [battery["eta_min"] for _, battery in seen]
    assert max(abs(b - a) for a, b in zip(minutes, minutes[1:])) <= 1  # from one report to the next: a minute at most
    assert max(minutes) - min(minutes) <= 12 and {battery["watts"] for _, battery in seen} >= {63, 84}  # the watts of now still jump: they are of now
    # What the watts of now would have said, from the same reports: a quarter apart at each corner.
    jumpy = [60 * (126.72 - battery["used_wh"]) / battery["watts"] for _, battery in seen]
    assert max(abs(b - a) for a, b in zip(jumpy, jumpy[1:])) > 25
    # Standing for some minutes after it, the minutes left come back to those of standing.
    twin.set_scale(8)
    run(twin, 60.0, now)
    battery = twin.state()["battery"]
    assert battery["eta_min"] == round(60 * (126.72 - battery["used_wh"]) / 63)


def test_the_battery_counts_from_the_first_page_or_command():
    """A medbot left running with nobody at the panel showed 67 % to the first one who opened it."""
    twin = Twin(house())
    now = run(twin, 300.0, tick=0.5)  # five minutes, nobody there
    assert twin.time == pytest.approx(300) and twin.battery.used_wh == 0 and twin.state()["battery"] == {"pct": 100.0, "watts": 63, "eta_min": 121, "used_wh": 0.0, "source": "sim"}
    twin.socket_opened()  # the panel is opened
    now = run(twin, 60.0, now, tick=0.5)
    assert twin.battery.used_wh == pytest.approx(63 * 60 / 3600)
    twin.socket_closed(now)  # and closed again: Cerber is switched on now, it goes on
    run(twin, 60.0, now, tick=0.5)
    assert twin.battery.used_wh == pytest.approx(63 * 120 / 3600)
    # A command with no page ever open (a script over REST) starts it too: a walk is not free.
    for command in (lambda t: t.goto(1.2, 2.5), lambda t: t.teleport(1.0, 1.0, 0.0), lambda t: t.stop(), lambda t: t.set_scale(2)):
        other = Twin(house())
        run(other, 10.0, tick=0.5)
        assert other.battery.used_wh == 0
        command(other)
        run(other, 1.0, 10.0)
        assert other.battery.used_wh > 0


def test_battery_low_is_said_once_at_20_percent():
    log = Log()
    twin = Twin(house(), emit=log)
    twin.battery.used_wh = 0.799 * twin.battery.capacity_wh  # a long day already
    now = run(twin, 2.0)
    assert log.events == [] and twin.state()["battery"]["pct"] == 20.1
    twin.set_scale(8)
    now = run(twin, 3.0, now)  # 24 s at 63 W is 0.42 Wh: under 20 % now
    assert log.kinds() == ["battery.low"] and log.events[0][1]["pct"] == 20.0
    run(twin, 30.0, now)
    twin.goto(1.2, 2.5)
    assert log.kinds() == ["battery.low", "twin.goto"] and twin.state()["battery"]["pct"] < 20
    # Empty is empty: it does not go below, and nothing divides by it.
    twin.battery.use(0.3, 10 * 3600)
    assert twin.battery.pct == 0 and twin.state()["battery"] == {"pct": 0.0, "watts": 63, "eta_min": 0, "used_wh": 126.72, "source": "sim"}


# --- signal -----------------------------------------------------------------------


def test_the_signal_falls_with_distance_and_with_walls():
    assert signal.strength(0.0, 0) == signal.strength(1.0, 0) == -38  # nearer than 1 m is as 1 m
    assert signal.strength(10.0, 0) == pytest.approx(-58) and signal.strength(100.0, 0) == pytest.approx(-78)
    assert signal.strength(10.0, 3) == pytest.approx(-73) and signal.strength(2.0, 0) > signal.strength(4.0, 0) > signal.strength(4.0, 1)
    assert [signal.bars(r) for r in (-38, -54, -55, -56, -65, -66, -75, -76, -85, -86, -100)] == [4, 4, 3, 3, 2, 2, 1, 1, 0, 0, 0]
    assert signal.report(-60.6, 2) == {"rssi": -61, "bars": 3, "walls": 2, "walls_counted": 2, "source": "sim"}


def test_walls_are_runs_of_cells_in_the_way_on_the_straight_line():
    grid = Grid.from_map(house())
    assert signal.walls_between(grid, (0.0, 0.0), (1.2, 2.5)) == 0
    assert signal.walls_between(grid, (0.0, 0.0), (3.0, -0.8)) == 1  # the wall between the rooms, 2 cells thick: one wall
    assert signal.walls_between(grid, (1.0, 1.5), (3.0, 1.5)) == 0  # through the door
    assert signal.walls_between(grid, (0.0, -0.5), (5.0, -0.5)) == 2  # that wall and the closet's
    assert signal.walls_between(grid, (-1.5, 3.15), (3.0, 3.15)) == 2  # the pillar counts as one, the wall as one
    assert signal.walls_between(grid, (5.4, 3.0), (5.4, 4.2)) == 0  # cells not seen are not walls
    assert signal.walls_between(grid, (0.0, 0.0), (0.0, 0.0)) == 0 and signal.walls_between(grid, (2.05, 3.0), (2.05, 3.0)) == 0  # a point crosses nothing
    assert signal.walls_between(grid, (-0.5, 0.0), (-0.5, 30.0)) == 1 and signal.walls_between(grid, (-9.0, 3.6), (9.0, 3.6)) == 3  # off the map there is nothing more
    assert signal.measure(None, (0.0, 0.0), (10.0, 0.0)) == (pytest.approx(-58), 0)  # no map: no walls


def test_a_run_is_a_wall_from_10_cm_on():
    """Chair legs and specks of the scan are not walls: the line must be inside a run for 10 cm or more."""
    assert params.SIGNAL_WALL_MIN_M == 0.10
    cells = np.ones((40, 200), dtype=np.uint8)  # 10 x 2 m in 5 cm cells, the line along its middle
    cells[:, 20] = 2  # 5 cm thick, at x 1.0
    cells[18:22, 60] = 2  # a chair leg, at x 3.0
    cells[:, 100:102] = 2  # 10 cm thick, at x 5.0
    cells[:, 140:143] = 2  # 15 cm thick, at x 7.0
    grid = Grid.from_map(a_map(cells))
    y = 1.0125
    assert signal.walls_between(grid, (0.5, y), (2.0, y)) == 0 and signal.walls_between(grid, (2.0, y), (4.0, y)) == 0  # too thin, both
    assert signal.walls_between(grid, (4.0, y), (6.0, y)) == 1 and signal.walls_between(grid, (6.0, y), (8.0, y)) == 1
    assert signal.walls_between(grid, (0.5, y), (9.5, y)) == 2
    assert signal.walls_between(grid, (0.5, y), (9.5, y), at_least=0.0) == 4  # the contract's own text: every run
    assert signal.walls_between(grid, (0.5, y), (9.5, y), at_least=0.15) == 1 and signal.walls_between(grid, (0.5, y), (9.5, y), at_least=0.2) == 0
    # However a 10 cm wall lies under the looks, it is one: lines that start at 40 different places.
    assert {signal.walls_between(grid, (4.0 + i * 0.00317, y), (6.0 + i * 0.0021, y)) for i in range(40)} == {1}
    # A thin wall crossed at a slant is a longer run: the 5 cm one, crossed 20 degrees off its face, is 14.6 cm of line.
    slant = (0.6 + 1.8 * math.cos(math.radians(70)), 0.1 + 1.8 * math.sin(math.radians(70)))
    assert signal.walls_between(grid, (0.6, 0.1), slant) == 1 and signal.walls_between(grid, (0.6, 0.1), (slant[0], 0.1)) == 0


def test_walls_cost_15_db_at_most():
    """The map knows what is in the way, not what is a wall: on the real one 7 "walls" of desks and chairs gave -91 dBm at 8 m and stopped a walk."""
    assert params.SIGNAL_MAX_WALLS == 3 and params.SIGNAL_PER_WALL_DB == 5.0
    assert signal.strength(8.0, 2) > signal.strength(8.0, 3) == signal.strength(8.0, 4) == signal.strength(8.0, 7) == pytest.approx(-38 - 20 * math.log10(8.0) - 15)
    assert [signal.counted(n) for n in (0, 1, 3, 4, 7)] == [0, 1, 3, 3, 3]
    # The page gets both: what was on the line, and what the dBm were taken off for.
    assert signal.report(-71.2, 7) == {"rssi": -71, "bars": 2, "walls": 7, "walls_counted": 3, "source": "sim"}

    # A hall 12 m long with seven rows of things 10 cm thick across it, each with a gap to walk through.
    cells = np.ones((80, 240), dtype=np.uint8)
    for n, x in enumerate(range(40, 180, 20)):
        cells[:, x : x + 2] = 2
        cells[(4, 44)[n % 2] : (36, 76)[n % 2], x : x + 2] = 1  # the gap: at the top, then at the bottom
    m = a_map(cells, 0.05, (-1.0, -2.0))
    log = Log()
    twin = Twin(m, emit=log, access_point=lambda: (0.0, 0.0))
    twin.teleport(0.0, 0.0, 0.0)
    twin.set_scale(8)
    assert twin.goto(8.5, 0.0)["t"] == "path"
    run(twin, 20.0)
    there = twin.state()["signal"]
    assert (twin.pose.x, twin.pose.y) == pytest.approx((8.5, 0.0), abs=1e-9) and twin.mode == "idle"  # it arrived: no "link" stop
    assert there == {"rssi": round(-38 - 20 * math.log10(8.5) - 15), "bars": 2, "walls": 7, "walls_counted": 3, "source": "sim"} and there["rssi"] == -72
    assert round(-38 - 20 * math.log10(8.5) - 5 * 7) == -92 <= params.SIGNAL_STOP_DBM  # what every one of them as a wall gave: a stop
    assert "twin.arrived" in log.kinds() and "signal.low" not in log.kinds() and not [e for e in log.events if e[1].get("reason") == "link"]


def test_who_counts_the_walls_can_be_replaced():
    """One function answers "how many walls between A and B". The map's count is the one used until true walls are known."""
    asked = []

    def two_walls(a, b):
        asked.append((a, b))
        return 2

    twin = Twin(house(), walls=two_walls)
    twin.teleport(3.0, 4.0, 0.0)  # the map's own count says 1 here (the test above)
    far = math.hypot(3.0 - twin.home[0], 4.0 - twin.home[1])
    assert twin.state()["signal"] == {"rssi": round(-38 - 20 * math.log10(far) - 10), "bars": 3, "walls": 2, "walls_counted": 2, "source": "sim"}
    assert asked[-1] == (twin.home, (twin.pose.x, twin.pose.y))  # from the access point to the robot, in map metres
    run(twin, 0.2)
    assert len(asked) > 2 and Twin(None).state()["signal"]["walls"] == 0  # at every step; with no map nobody counts


def test_the_twins_signal_is_from_the_access_point_to_the_robot():
    twin = Twin(house())  # no tag: the access point is where the twin started
    assert twin.state()["signal"] == {"rssi": -38, "bars": 4, "walls": 0, "walls_counted": 0, "source": "sim"}
    twin.teleport(3.0, 4.0, 0.0)  # behind the wall between the rooms (to (4, 3) the line goes through the door)
    far = math.hypot(3.0 - twin.home[0], 4.0 - twin.home[1])
    assert twin.state()["signal"] == {"rssi": -57, "bars": 3, "walls": 1, "walls_counted": 1, "source": "sim"} and round(-38 - 20 * math.log10(far) - 5) == -57  # at once: it was put there
    twin.teleport(4.95, -0.45, 0.0)
    assert twin.state()["signal"]["walls"] == 2 and twin.state()["signal"]["rssi"] == round(-38 - 20 * math.log10(math.hypot(4.95 - twin.home[0], -0.45 - twin.home[1])) - 10)
    # With a tag, from the tag. It may move, come and go, and its code may fail: the twin goes on.
    tag = {"at": (3.0, 4.0)}

    def access_point():
        if tag["at"] == "broken":
            raise RuntimeError("the incidents are down")
        return tag["at"]

    twin = Twin(house(), access_point=access_point)
    now = run(twin, 10.0)
    assert twin.state()["signal"] == {"rssi": -57, "bars": 3, "walls": 1, "walls_counted": 1, "source": "sim"}
    tag["at"] = (0.5, 0.5)
    now = run(twin, 10.0, now)
    assert twin.state()["signal"] == {"rssi": -38, "bars": 4, "walls": 0, "walls_counted": 0, "source": "sim"}
    for gone in (None, "broken", "nonsense", (1.0,), (float("nan"), 2.0)):
        tag["at"] = (3.0, 4.0)
        now = run(twin, 0.1, now)
        assert twin._ap == (3.0, 4.0)
        tag["at"] = gone
        now = run(twin, 10.0, now)
        assert twin.state()["signal"]["rssi"] == -38 and twin._ap == twin.home, gone


def test_the_signal_on_the_page_is_smoothed_over_a_second_of_simulated_time():
    """Behind furniture the count of walls changes every few centimetres: the page gets the signal low-passed, 1 s."""
    assert params.SIGNAL_SMOOTH_S == 1.0
    tag = {"at": (0.0, 0.0)}
    twin = Twin(house(), access_point=lambda: tag["at"])
    twin.teleport(0.0, 0.0, 0.0)
    assert twin.state()["signal"]["rssi"] == -38  # the first one is taken as it is
    now = run(twin, 1.0)
    tag["at"] = (3.0, 4.0)  # -38 - 20 log10(5) - 5 for the wall: -56.98 from now on
    seen = []
    for _ in range(100):
        now = run(twin, 0.05, now)
        seen.append((twin._dbm, twin.state()["signal"]))
    assert seen[0][1]["walls"] == 1 and seen[0][1]["rssi"] == -39  # the walls are those of now; the strength has only begun to move
    step = -38 + (-56.98 + 38) * (1 - math.exp(-1))  # after one time constant: 63 % of the way
    assert seen[19][0] == pytest.approx(step, abs=0.01) and seen[19][1] == {"rssi": -50, "bars": 4, "walls": 1, "walls_counted": 1, "source": "sim"}  # the bars are of the smoothed number
    assert seen[39][0] == pytest.approx(-38 + (-56.98 + 38) * (1 - math.exp(-2)), abs=0.01)
    assert [s[0] for s in seen] == sorted((s[0] for s in seen), reverse=True) and seen[-1][1] == {"rssi": -57, "bars": 3, "walls": 1, "walls_counted": 1, "source": "sim"}
    # In simulated time: 8 times faster it is there in an eighth of the clock.
    tag["at"] = (0.0, 0.0)
    twin.set_scale(8)
    run(twin, 0.25, now)  # 2 s of simulated time
    assert twin._dbm == pytest.approx(-56.98 + (56.98 - 38) * (1 - math.exp(-2)), abs=0.02)
    # A teleport is not a walk: the signal of the new place at once.
    twin.teleport(3.0, 4.0, 0.0)
    assert twin.state()["signal"]["rssi"] == round(-38 - 20 * math.log10(5.0) - 5)


def test_signal_low_is_said_once_for_each_drop_under_minus_75():
    log = Log()
    tag = {"at": (0.0, 0.0)}
    twin = Twin(house(), emit=log, access_point=lambda: tag["at"])
    now = run(twin, 1.0)
    assert log.events == []
    tag["at"] = (200.0, 0.0)  # -38 - 20 log10(200) = -84, and the walls on the way
    now = run(twin, 0.5, now)
    assert log.events == [] and twin.state()["signal"]["rssi"] > -75  # the smoothed signal is not there yet
    now = run(twin, 5.0, now)
    assert log.kinds() == ["signal.low"] and -80 < log.events[0][1]["rssi"] < -75 and twin.state()["signal"]["bars"] <= 1  # said when the smoothed number went under -75
    now = run(twin, 5.0, now)
    assert log.kinds() == ["signal.low"]  # still low: said once
    tag["at"] = (0.0, 0.0)
    now = run(twin, 5.0, now)
    tag["at"] = (-200.0, 0.0)
    run(twin, 5.0, now)
    assert log.kinds() == ["signal.low", "signal.low"]  # it came back and dropped again: a second drop


def a_drop_to_minus_88():
    """An access point 297 m west of an open floor: walking east, the signal reaches -88 on the way. The twin after that."""
    cells = np.ones((80, 240), dtype=np.uint8)
    m = a_map(cells, 0.05, (-1.0, -2.0))  # 12 x 4 m, nothing in it
    log = Log()
    tag = {"at": (-297.0, 0.0)}
    twin = Twin(m, emit=log, access_point=lambda: tag["at"])
    now = run(twin, 0.1)
    twin.teleport(0.0, 0.0, 0.0)
    twin.set_scale(8)
    assert twin.state()["signal"]["rssi"] == -87  # 297 m: -87.46
    assert twin.goto(10.0, 0.0)["t"] == "path"
    twin.outbox.clear()
    now = run(twin, 6.0, now)
    # -87.5 is at 298.54 m. The smoothed signal is a second behind, 0.3 m of walking: it stopped there, and the page shows -88.
    assert twin.follower is None and twin.mode == "idle" and twin.v == 0 and twin.outbox == [{"t": "stopped", "reason": "link"}]
    assert 1.54 + 0.25 < twin.pose.x < 1.54 + 0.35 and twin.state()["signal"]["rssi"] == -88 and twin.state()["signal"]["bars"] == 0
    assert ("twin.stopped", {"reason": "link", "x": round(twin.pose.x, 3), "y": 0.0}) in log.events and "twin.arrived" not in log.kinds()
    # It does not start again by itself.
    pose = twin.pose
    now = run(twin, 2.0, now)
    assert twin.pose == pose
    # The stop is for the drop, once: a walk the operator starts from in there goes on, deeper too.
    twin.goto(3.0, 0.0)
    twin.outbox.clear()
    now = run(twin, 6.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((3.0, 0.0), abs=1e-9) and twin.outbox == [{"t": "stopped", "reason": "arrived"}]
    assert twin.state()["signal"]["rssi"] == -88 and [e for e in log.events if e[1].get("reason") == "link"] == [("twin.stopped", {"reason": "link", "x": round(pose.x, 3), "y": 0.0})]
    return twin, tag, log, now


def test_at_minus_88_the_twin_stops_with_link():
    twin, _, log, _ = a_drop_to_minus_88()
    assert twin.follower is None and log.kinds().count("twin.stopped") == 1 and params.SIGNAL_STOP_DBM == -88


def test_the_link_stop_waits_until_the_signal_was_above_minus_75_again():
    """One dead place stops a walk once, however often the signal crosses -88 in it."""
    assert params.SIGNAL_LINK_REARM_DBM == -75
    twin, tag, log, now = a_drop_to_minus_88()
    stops = lambda: sum(1 for e in log.events if e[1].get("reason") == "link")  # noqa: E731
    # Back to -87 and out to -88 again, three times: no second stop, the signal was never good in between.
    for _ in range(3):
        twin.goto(0.5, 0.0)
        now = run(twin, 6.0, now)
        assert (twin.pose.x, twin.pose.y) == pytest.approx((0.5, 0.0), abs=1e-9) and twin.state()["signal"]["rssi"] == -87
        twin.goto(3.0, 0.0)
        now = run(twin, 6.0, now)
        assert (twin.pose.x, twin.pose.y) == pytest.approx((3.0, 0.0), abs=1e-9) and twin.state()["signal"]["rssi"] == -88
    assert stops() == 1
    # At -75 it is not yet good again; above it is.
    for near, armed in ((-67.8, False), (-60.0, True)):  # 73.8 m is -75.4; 63 m is -74
        tag["at"] = (near, 0.0)
        now = run(twin, 2.0, now)
        assert (twin.state()["signal"]["rssi"] > -75) == armed == twin._link_armed, near
    # Now a drop stops the walk again: here the tag is taken far away during it.
    twin.goto(0.5, 0.0)
    now = run(twin, 0.5, now)
    tag["at"] = (-400.0, 0.0)  # -90
    twin.outbox.clear()
    now = run(twin, 2.0, now)
    assert twin.outbox == [{"t": "stopped", "reason": "link"}] and twin.follower is None and stops() == 2
    # A twin put down where there is no signal has no drop behind it: its walk goes on, also when it starts at once.
    tag["at"] = (0.0, 0.0)
    now = run(twin, 2.0, now)
    tag["at"] = (-500.0, 0.0)
    twin.teleport(5.0, 0.0, 0.0)
    twin.goto(6.0, 0.0)
    twin.outbox.clear()
    run(twin, 2.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((6.0, 0.0), abs=1e-9) and twin.outbox == [{"t": "stopped", "reason": "arrived"}] and stops() == 2


def test_every_line_the_twin_writes_says_it_is_of_the_simulation():
    """"Cerber stopped: signal too weak" in a log taken away must not read as a measurement."""
    twin, _, log, now = a_drop_to_minus_88()  # goto, signal.low, a "link" stop, arrivals
    twin.goto(99.0, 99.0)  # rejected
    twin.teleport(1.0, 0.0, 0.0)
    twin.goto(2.0, 0.0)
    twin.stop()
    twin.battery.used_wh = twin.battery.capacity_wh * 0.81
    run(twin, 0.2, now)
    assert {"twin.goto", "twin.arrived", "twin.stopped", "twin.rejected", "twin.teleport", "signal.low", "battery.low"} <= set(log.kinds())
    assert log.unmarked == []


def test_a_mission_log_that_fails_does_not_stop_the_twin():
    def broken(kind, data):
        raise OSError("the disk is full")

    twin = Twin(house(), emit=broken)
    assert twin.goto(1.2, 2.5)["t"] == "path"
    run(twin, 40.0)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.2, 2.5), abs=1e-9)
    assert twin.goto(10.0, 10.0)["t"] == "rejected" and twin.teleport(0.0, 0.0, 0.0) is None and twin.stop()["t"] == "stopped"


def test_the_messages_are_as_the_contract_writes_them():
    twin = Twin(house())
    assert twin.hello() == {"t": "hello", "v": 1, "robot": {"radius": 0.4, "length": 0.61, "width": 0.37, "v_max": 0.3, "w_max": 0.5}, "scale": 1, "hidden_people": []}
    state = twin.state()
    assert list(state) == ["t", "seq", "ts", "pose", "v", "w", "mode", "goal", "path_id", "odometer_m", "scale", "walkable_rev", "battery", "signal", "search", "lead"]
    assert state["t"] == "state" and state["seq"] == 1 and state["ts"] == 0.0 and set(state["pose"]) == {"x", "y", "yaw"}
    assert set(state["battery"]) == {"pct", "watts", "eta_min", "used_wh", "source"} and set(state["signal"]) == {"rssi", "bars", "walls", "walls_counted", "source"}
    assert twin.state()["seq"] == 2  # each one counts on
    twin.goto(4.0, 3.0)
    run(twin, 12.35)
    state = twin.state()
    assert state["ts"] == 12.35 and twin.steps == 247 and state["mode"] == "walking" and state["v"] == 0.3 and "-0.0" not in str(state) and state["goal"] == {"x": 4.0, "y": 3.0} and state["path_id"] == 1
