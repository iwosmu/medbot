"""The walk back in a space (issue #32): the shared world's walls, start and access point.

A tiny space is made here, in tmp_path: spaces/ is not in git. The hall,
14 x 5 m, in 5 cm cells, the access point in its top-left corner:

     2.5 +-----------------+--------+---------------+
         | AP (0, 2)       |  fin   |  fin          |      a fin: a wall from the top
     0.7 |                 +--------+               |      down to y = 0.7, 20 cm thick
     0.0 | start (0, 0) -> . . . . . . . . . .  |end|      the end wall: across the hall
    -1.5 +------------------------------------------+
        -0.5               4               7     11

The robot walks along y = 0, under the fins. Past x = 6.5 m the first fin
is on the straight line from the access point: one wall, 5 dB.
"""

import json
import math
import urllib.request

import numpy as np
import pytest

from medbot.floor import FloorRelay, coverage, serve_picture
from medbot.sim import Floor, SimRun, SpaceWorld, wd
from medbot.space import SPACE_SCHEMA, load_space
from medbot.twin import params, signal

from test_twin_proof import a_map, fill, write_map

RES, ORIGIN = 0.05, (-1.0, -2.0)
LOST = -58  # here the link is lost where the fin comes between; by distance alone it would be at 9.8 m
END = 11.0  # the end wall's near side


def hall() -> dict:
    cells = np.full((round(5.0 / RES), round(14.0 / RES)), 2, dtype=np.uint8)  # all wall, then the hall cut out
    fill(cells, RES, ORIGIN, -0.5, 12.5, -1.5, 2.5, 1)
    for x in (4.0, 7.0):
        fill(cells, RES, ORIGIN, x, x + 0.2, 0.7, 2.5, 2)
    fill(cells, RES, ORIGIN, END, END + 0.2, -1.5, 2.5, 2)
    return a_map(cells, RES, ORIGIN)


@pytest.fixture
def space(tmp_path):
    m = hall()
    write_map(tmp_path, m, "hall")
    write_map(tmp_path, m, "hall.closed")
    (tmp_path / "hall.space.json").write_text(json.dumps({
        "schema": SPACE_SCHEMA, "name": "hall", "scanned_map": "hall.yaml", "closed_map": "hall.closed.yaml", "guessed_map": None,
        "start": {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}, "access_point": {"x": 0.0, "y": 2.0}, "people": [],
    }))  # fmt: skip
    return load_space(tmp_path)


def test_it_takes_the_twins_robot_and_threshold(space):
    world = SpaceWorld(space)
    assert world.radius == params.ROBOT_RADIUS_M and world.lost_dbm == params.SIGNAL_STOP_DBM == -88
    assert world.access_point == (0.0, 2.0)
    floor = world.floor()
    assert (floor.x, floor.y, floor.heading) == (0.0, 0.0, 0.0) and floor.world is world
    # At -88 the link is never lost in this hall: 11 m and at most 3 walls (15 dB) leave it near -64 dBm.
    assert -70 < world.weakest()[0] < -60


def test_with_no_access_point_the_start_is_one(space, tmp_path):
    data = json.loads((tmp_path / "hall.space.json").read_text())
    (tmp_path / "hall.space.json").write_text(json.dumps(data | {"access_point": None}))
    assert SpaceWorld(load_space(tmp_path)).access_point == (0.0, 0.0)


def test_it_stops_at_a_wall(space):
    world = SpaceWorld(space)
    floor = world.floor()
    floor.command(0.3, 0.0, 0.0)
    for _ in range(round(60 / 0.02)):  # 18 m asked
        floor.step(0.02)
    assert floor.bumped
    stopped = floor.x
    assert abs(stopped - (END - world.radius)) < RES and floor.y == 0.0  # its body against the wall, to a cell (the clearance is of cells)
    floor.step(1.0)  # a long step does not jump the wall either
    assert floor.x == stopped
    floor.command(-0.3, 0.0, 0.0)
    floor.step(0.5)
    assert not floor.bumped and floor.x < END - world.radius - 0.1  # it can walk away from it


def test_it_can_turn_at_a_wall_and_walk_along_it(space):
    floor = SpaceWorld(space).floor()
    floor.command(0.0, -0.3, 0.0)  # to its right: towards the bottom wall at -1.5
    for _ in range(round(10 / 0.02)):
        floor.step(0.02)
    assert floor.bumped and abs(floor.y - (-1.5 + 0.4)) < RES
    floor.command(0.3, 0.0, 0.0)
    for _ in range(round(5 / 0.02)):
        floor.step(0.02)
    assert not floor.bumped and floor.x == pytest.approx(1.5, abs=0.02)


def test_the_link_is_lost_behind_a_wall_far_from_the_access_point(space):
    world = SpaceWorld(space, lost_dbm=LOST)
    assert world.covered(0.0, 0.0) and world.covered(6.0, 0.0)
    dbm, walls = world.signal(7.5, 0.0)
    assert walls == 1 and not world.covered(7.5, 0.0)
    assert round(signal.strength(math.hypot(7.5, 2.0), 0)) > LOST  # without the fin it would be heard there
    assert world.signal(7.5, 0.0) == signal.measure(lambda a, b: signal.walls_between(world.grid, a, b), (0.0, 2.0), (7.5, 0.0))  # the twin's model


def test_walk_out_behind_the_wall_and_back_with_the_real_watchdog(space):
    world = SpaceWorld(space, lost_dbm=LOST)
    run = SimRun(world.floor(lag_s=0.3, back_gain=1.2), world.covered)
    lost_at = furthest = None
    for _ in range(300):  # W held, 0.3 m/s, 30 s
        run.drive(0.1, vx=0.3)
        if lost_at is None and not run.linked:
            lost_at = run.floor.x
        furthest = max(furthest or 0.0, run.floor.x)
    assert lost_at is not None and 6.0 < lost_at < 7.0  # where the fin came between
    assert furthest > lost_at and not run.floor.bumped  # it went on a little, never as far as the end wall
    assert run.dog.state == wd.WAIT and run.acked_state == wd.WAIT  # walked back, the link found, the page asked
    assert run.linked and run.floor.x < lost_at


def test_without_a_space_the_floor_is_the_one_before():
    # The numbers of the Floor before spaces (commit 0d0bd07), to the last bit.
    floor = Floor(lag_s=0.3, back_gain=1.2, yaw_drift=0.05, noise=0.1, seed=7)
    for vx, vy, yaw, seconds in [(0.3, 0, 0.2, 3), (0, 0.1, 0, 1), (-0.3, 0, -0.4, 2), (0, 0, 0, 1)]:
        floor.command(vx, vy, yaw)
        for _ in range(round(seconds / 0.02)):
            floor.step(0.02)
    assert (floor.x, floor.y, floor.heading) == (0.11369048672893742, 0.09031296149410543, 0.14647588546266155)
    assert floor.world is None and not floor.bumped
    run = SimRun(Floor(lag_s=0.3, back_gain=1.2, noise=0.1, seed=3), coverage(2.0, 0.0))
    run.drive(30, vx=0.3)
    assert (run.floor.x, run.floor.y, run.floor.heading) == (1.9460104903823063, 0.0, 0.0)


def get(base: str, path: str):
    return urllib.request.urlopen(base + path)


def test_the_picture_draws_the_space(space):
    world = SpaceWorld(space, lost_dbm=LOST)
    relay = FloorRelay(("127.0.0.1", 0), world.covered, floor=world.floor())
    server = serve_picture(relay, port=0, edge=2.0, strip=0.0)
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert b"drawSpace" in get(base, "/").read()
        pose = json.load(get(base, "/pose.json"))
        assert pose["space"]["name"] == "hall" and pose["space"]["access_point"] == [0.0, 2.0] and pose["space"]["lost_dbm"] == LOST
        assert pose["dbm"] == -44 and pose["walls"] == 0 and pose["linked"] and not pose["bumped"]  # 2 m from it: -38 - 6
        png = get(base, "/space.png").read()
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        server.shutdown()
        server.server_close()
        relay.close()


def test_the_picture_without_a_space_is_the_one_before():
    relay = FloorRelay(("127.0.0.1", 0), coverage(2.0, 0.0))
    server = serve_picture(relay, port=0, edge=2.0, strip=0.0)
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        pose = json.load(get(base, "/pose.json"))
        assert "space" not in pose and "dbm" not in pose
        with pytest.raises(urllib.error.HTTPError):
            get(base, "/space.png")
    finally:
        server.shutdown()
        server.server_close()
        relay.close()
