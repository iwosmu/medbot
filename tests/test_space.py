"""One space for every simulation (issue #32): a folder made from one scan, read by medbot.space.

The space is the map as scanned, the closed map (the true world for
simulations: floor or wall, the guessed floor kept apart), the 3D pieces,
and '<name>.space.json': where Cerber starts, where the Access point is,
where test people stand. The twin walks in the closed map; the explore
simulation (#30) hides the people in it.
"""

import json
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from medbot.app import load_map
from medbot.space import SPACE_SCHEMA, Person, Start, find_space, grow, load_space, simulation_map, spread_people, write_closed_map, write_space
from medbot.twin import params
from medbot.twin.sim import Twin

from test_twin_api import BASE, app
from test_twin_proof import HOUSE_ORIGIN, a_map, assert_path_clear, fill, house, write_map

RES = 0.05


def a_space(**over) -> dict:
    space = {
        "schema": SPACE_SCHEMA,
        "name": "house",
        "start": {"x": 4.5, "y": 2.0, "yaw_deg": 180.0},
        "access_point": {"x": 1.0, "y": 1.0},
        "people": [{"x": 4.5, "y": 3.5, "name": "a"}],
        "made_from": {"scan": "house.ply"},
        "checked_against_building": False,
    }
    return space | over


def put(map_file, space: dict):
    path = map_file.with_name(map_file.stem + ".space.json")
    path.write_text(json.dumps(space))
    return path


def house_with_unseen_door() -> dict:
    """house(), but the scan did not see the door between the two rooms: the right room is cut off."""
    m = house()
    cells = np.frombuffer(m["cells"], dtype=np.uint8).reshape(m["height"], m["width"]).copy()
    fill(cells, RES, HOUSE_ORIGIN, 1.9, 2.2, 1.0, 2.0, 0)
    return a_map(cells, RES, HOUSE_ORIGIN)


# The clean model's floor: the house's inside, but not its top-right corner (where house() has 1 x 1 m not seen).
OUTLINE = [[-2.0, -1.5], [6.0, -1.5], [6.0, 3.3], [4.8, 3.3], [4.8, 4.5], [-2.0, 4.5]]


def put_model(map_file, walls=()):
    path = map_file.with_name(map_file.stem + ".model.json")
    path.write_text(json.dumps({"schema": "medbot.model/1", "height": 2.6, "min": [-2.0, -1.5, 0.0], "max": [6.0, 4.5, 2.6], "floor": [{"outline": OUTLINE}], "walls": list(walls), "things": []}))
    return path


def cell_of(m: dict, x: float, y: float) -> tuple[int, int]:
    """Row and column of a map point."""
    return m["height"] - 1 - int((y - m["origin"][1]) // m["resolution"]), int((x - m["origin"][0]) // m["resolution"])


# --- the file ----------------------------------------------------------------------------


def test_no_space_file_is_no_space(tmp_path):
    assert find_space(write_map(tmp_path, house())) is None
    with pytest.raises(ValueError, match="no space file"):
        load_space(write_map(tmp_path, house()))


def test_the_space_file_is_read_as_written(tmp_path):
    map_file = write_map(tmp_path, house())
    put(map_file, a_space())
    space = load_space(map_file)
    assert space.start == Start(4.5, 2.0, 180.0) and space.access_point == (1.0, 1.0)
    assert space.people == (Person(4.5, 3.5, "a"),) and space.checked_against_building is False
    assert space.scanned_map == map_file.resolve() and space.closed_map is None


def test_a_space_is_found_from_its_folder_its_file_or_its_map(tmp_path):
    map_file = write_map(tmp_path, house(), name="house")
    put(map_file, a_space())
    by_folder, by_file, by_map = load_space(tmp_path), load_space(tmp_path / "house.space.json"), load_space(map_file)
    assert by_folder == by_file == by_map and by_folder.name == "house"


def test_what_was_written_is_read_back(tmp_path):
    map_file = write_map(tmp_path, house())
    write_space(map_file, name="house", start=(4.5, 2.0, 90.0), access_point=(1.0, 1.0), people=[(4.5, 3.5)], made_from={"scan": "house.ply"})
    space = load_space(map_file)
    assert space.start == Start(4.5, 2.0, 90.0) and space.people == (Person(4.5, 3.5, "person 1"),)
    assert space.checked_against_building is False  # nobody has yet: a person sets it by hand
    assert space.to_dict()["schema"] == SPACE_SCHEMA and space.to_dict()["scanned_map"] == map_file.name
    json.dumps(space.to_dict())


@pytest.mark.parametrize(
    "bad, says",
    [
        ({"schema": "medbot.space/9"}, "schema"),
        ({"start": {"x": "4", "y": 2.0, "yaw_deg": 0.0}}, "start"),
        ({"start": {"x": math.inf, "y": 2.0, "yaw_deg": 0.0}}, "start"),
        ({"start": {"x": 1e9, "y": 2.0, "yaw_deg": 0.0}}, "start"),
        ({"access_point": {"x": 1.0}}, "access_point"),
        ({"people": [{"x": 1.0, "y": True}]}, "people"),
        ({"people": [{"x": 1.0, "y": 1.0}] * 101}, "people"),
        ({"checked_against_building": "yes"}, "checked_against_building"),
        ({"closed_map": "missing.yaml"}, "closed_map"),
        ({"closed_map": "../../etc/hosts.yaml"}, "closed_map"),
        ({"scanned_map": "/etc/passwd"}, "scanned_map"),
        ({"made_from": []}, "made_from"),
    ],
)
def test_a_bad_space_file_stops_medbot_at_the_start_and_says_why(tmp_path, bad, says):
    map_file = write_map(tmp_path, house())
    put(map_file, a_space(**bad))
    with pytest.raises(ValueError, match=says):
        load_space(map_file)


def test_a_space_file_that_is_no_json_says_so(tmp_path):
    map_file = write_map(tmp_path, house())
    map_file.with_name(map_file.stem + ".space.json").write_text("{not json")
    with pytest.raises(ValueError, match="cannot read"):
        load_space(map_file)


def test_no_access_point_yet_is_allowed(tmp_path):
    map_file = write_map(tmp_path, house())
    put(map_file, a_space(access_point=None))
    assert load_space(map_file).access_point is None


# --- the closed map: the true world for simulations --------------------------------------


def test_floor_the_scan_missed_inside_the_building_is_guessed_floor_and_kept_apart(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m)
    put_model(map_file)
    closed_file, guessed_file, stats = write_closed_map(map_file)
    closed = load_map(closed_file)
    cells = np.frombuffer(closed["cells"], dtype=np.uint8).reshape(closed["height"], closed["width"])
    assert (cells != 0).all()  # nothing is "not seen" in the true world
    door = cell_of(m, 2.05, 1.5)
    assert cells[door] == 1  # the door the scan missed is floor
    guessed = np.asarray(Image.open(guessed_file)) > 127
    assert guessed[door] and not guessed[cell_of(m, 0.0, 0.0)]  # guessed, and seen floor is not
    assert stats["guessed_floor_m2"] == pytest.approx(0.3 * 1.0, abs=0.05) and stats["seen_floor_m2"] > 30


def test_the_scanned_map_is_left_as_it_was(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m, name="house")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    put_model(map_file)
    closed_file, guessed_file, _ = write_closed_map(map_file)
    assert (closed_file.name, closed_file.with_name("house.closed.png").exists(), guessed_file.name) == ("house.closed.yaml", True, "house.guessed.png")
    assert all((tmp_path / name).read_bytes() == data for name, data in before.items())
    assert load_map(map_file)["cells"] == m["cells"]


def test_what_the_scan_missed_outside_the_building_is_wall(tmp_path):
    m = house()  # its top-right 1 x 1 m is not seen, and lies outside OUTLINE
    map_file = write_map(tmp_path, m)
    put_model(map_file)
    closed = load_map(write_closed_map(map_file)[0])
    cells = np.frombuffer(closed["cells"], dtype=np.uint8).reshape(closed["height"], closed["width"])
    assert cells[cell_of(m, 5.4, 3.9)] == 2


def test_under_a_wall_of_the_model_what_the_scan_missed_stays_wall(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m)
    put_model(map_file, walls=[{"a": [2.05, 0.9], "b": [2.05, 2.1], "t": 0.15}])  # the model says the door is closed
    closed = load_map(write_closed_map(map_file)[0])
    cells = np.frombuffer(closed["cells"], dtype=np.uint8).reshape(closed["height"], closed["width"])
    assert cells[cell_of(m, 2.05, 1.5)] == 2


def test_with_no_model_nothing_is_guessed_and_all_the_scan_missed_is_wall(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m)
    closed_file, guessed_file, stats = write_closed_map(map_file)
    cells = np.frombuffer(load_map(closed_file)["cells"], dtype=np.uint8).reshape(m["height"], m["width"])
    assert cells[cell_of(m, 2.05, 1.5)] == 2 and stats["guessed_floor_m2"] == 0 and stats["model"] is False


def test_a_simulation_reads_the_true_world_as_arrays(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m)
    put_model(map_file)
    closed_file, guessed_file, _ = write_closed_map(map_file)
    write_space(map_file, name="house", start=(0.0, 0.0, 90.0), access_point=None, people=[], made_from={}, closed_map=closed_file, guessed_map=guessed_file)
    world = load_space(tmp_path).closed()
    door = cell_of(m, 2.05, 1.5)
    assert world.walls.shape == (m["height"], m["width"]) and world.resolution == RES and world.origin == HOUSE_ORIGIN
    assert not world.walls[door] and world.guessed[door]
    assert world.walls[cell_of(m, 5.4, 3.9)] and not world.guessed[cell_of(m, 0.0, 0.0)]


def test_without_a_closed_map_a_simulation_gets_the_scan_with_every_unseen_cell_a_wall(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m)
    put(map_file, a_space())
    world = load_space(map_file).closed()
    assert world.walls[cell_of(m, 2.05, 1.5)] and not world.guessed.any()


# --- the twin in the space ---------------------------------------------------------------


def test_the_twin_starts_where_the_space_says():
    twin = Twin(house(), start=(4.5, 2.0, 180.0))
    assert math.dist((twin.pose.x, twin.pose.y), (4.5, 2.0)) < 0.05
    assert twin.pose.yaw == pytest.approx(math.pi)
    assert twin.home == (twin.pose.x, twin.pose.y) and twin.area == twin.mask.area_at(*twin.grid.cell(twin.pose.x, twin.pose.y))


def test_a_start_where_the_robot_may_not_stand_goes_to_the_nearest_allowed_cell():
    twin = Twin(house(), start=(0.15, 3.15, 0.0))  # in the pillar
    assert twin.mask.at(*twin.grid.cell(twin.pose.x, twin.pose.y))
    assert math.dist((twin.pose.x, twin.pose.y), (0.15, 3.15)) < 0.6


def test_with_no_start_the_twin_starts_as_before():
    twin = Twin(house())
    assert (abs(twin.pose.x), abs(twin.pose.y)) == (pytest.approx(0.025), pytest.approx(0.025))  # nearest to map (0, 0)
    assert twin.pose.yaw == params.START_YAW_RAD and twin.area == twin.mask.largest()


def test_the_space_access_point_is_the_signal_model_start_until_a_tag_says_another():
    twin = Twin(house(), start=(4.5, 2.0, 0.0), access_point_at=(1.0, 1.0))
    assert twin._ap == (1.0, 1.0)
    twin = Twin(house(), start=(4.5, 2.0, 0.0), access_point_at=(1.0, 1.0), access_point=lambda: (3.0, 0.0))
    twin._find_access_point()
    assert twin._ap == (3.0, 0.0)  # a tag on the panel wins
    twin = Twin(house(), start=(4.5, 2.0, 0.0), access_point_at=(1.0, 1.0), access_point=lambda: None)
    twin._find_access_point()
    assert twin._ap == (1.0, 1.0)  # the tag taken away: the space's again, not the start


def test_the_server_puts_the_twin_in_the_space_beside_the_map(tmp_path):
    map_file = write_map(tmp_path, house())
    put(map_file, a_space())
    with TestClient(app(map_file), base_url=BASE) as client:
        state = client.get("/api/twin/state").json()
    assert math.dist((state["pose"]["x"], state["pose"]["y"]), (4.5, 2.0)) < 0.05


def test_the_twin_walks_in_the_closed_map_through_a_door_the_scan_missed(tmp_path):
    m = house_with_unseen_door()
    map_file = write_map(tmp_path, m, name="house")
    put_model(map_file)
    closed_file, guessed_file, _ = write_closed_map(map_file)
    write_space(map_file, name="house", start=(0.0, 0.0, 90.0), access_point=None, people=[], made_from={}, closed_map=closed_file, guessed_map=guessed_file)
    assert not Twin(m).goto(4.5, 2.0)["t"] == "path"  # on the scan alone the right room is cut off
    with TestClient(app(map_file), base_url=BASE) as client:
        answer = client.post("/api/twin/goto", json={"x": 4.5, "y": 2.0}).json()
    assert answer["t"] == "path"


def test_simulated_occupancy_requires_floor_and_clears_visible_solids(tmp_path):
    scanned = house()
    map_file = write_map(tmp_path, scanned)
    # A plan that marks the entire image as walkable, including beyond the 3D floor.
    closed = write_map(tmp_path, a_map(np.ones((120, 160), dtype=np.uint8), RES, HOUSE_ORIGIN), "closed")
    put(map_file, a_space(closed_map=closed.name))
    model_file = put_model(map_file, walls=[{"a": [-1.5, 1.0], "b": [-0.1, 2.4], "t": 0.2}])
    model = json.loads(model_file.read_text())
    ring = [[3, 2], [4, 2], [4, 3], [3, 3]]
    hole = [[3.25, 2.25], [3.75, 2.25], [3.75, 2.75], [3.25, 2.75]]
    model["things"] = [{"outline": ring, "holes": [hole], "h": 0.8}]
    model["floor"][0]["holes"] = [[[0.2, 3.6], [0.8, 3.6], [0.8, 4.2], [0.2, 4.2]]]
    model_file.write_text(json.dumps(model))

    space = load_space(map_file)
    world = space.closed(for_motion=True)
    assert simulation_map(closed, load_map(closed), space)["cells"] == simulation_map(map_file, scanned, space)["cells"]
    for x, y in [(5.4, 3.9), (0.5, 3.9), (-0.8, 1.7), (3.13, 2.5), (2.05, 0.2)]:
        assert world.walls[cell_of(scanned, x, y)], (x, y)  # outside, floor hole, wall, furniture, scan obstacle
    assert not world.walls[cell_of(scanned, 3.5, 2.5)]  # hole through the furniture
    assert not world.walls[cell_of(scanned, 2.05, 1.5)]  # real opening between the scanned rooms


def test_demo_corridor_route_clears_scan_and_rejects_phantom_floor():
    path = Path(__file__).resolve().parents[1] / "examples/demo-floor/demo-floor.yaml"
    space = load_space(path)
    scanned = load_map(path)
    physics = simulation_map(path, scanned, space)
    twin = Twin(physics, start=space.start.as_tuple())
    assert math.dist((twin.pose.x, twin.pose.y), (space.start.x, space.start.y)) < 0.01
    closed = load_map(space.closed_map)
    # These are both white in the shipped closed map: a rendered wall and an exterior point.
    for point in [(7.52, -13.80), (33.052, -33.074)]:
        row, col = cell_of(scanned, *point)
        index = row * scanned["width"] + col
        assert closed["cells"][index] == 1 and physics["cells"][index] == 2
    route = twin.goto(43.8, 2.102)
    assert route["t"] == "path" and route["length_m"] > 25
    assert not route["snapped"]
    assert_path_clear(physics, route["points"])
    # Measured obstacles must independently clear every leg, even where the plan fills scan gaps.
    raw_obstacles = np.frombuffer(scanned["cells"], dtype=np.uint8) == 2
    assert_path_clear(scanned | {"cells": np.where(raw_obstacles, 2, 1).astype(np.uint8).tobytes()}, route["points"])


def test_new_model_stops_old_route_and_updates_robot_clearance(tmp_path):
    map_file = write_map(tmp_path, house())
    station = app(map_file)
    hub = station.state.twin_hub
    old = hub.twin
    assert old.goto(4.5, 2.0)["t"] == "path"
    put_model(map_file, walls=[{"a": [2.05, 0.85], "b": [2.05, 2.15], "t": 0.15}])
    station.state.panel.model_changed()
    assert old.follower is None and hub.twin.path is None
    assert hub.twin.walkable_rev > old.walkable_rev
    assert hub.twin.goto(4.5, 2.0)["t"] == "rejected"


def test_a_closed_map_of_another_shape_stops_medbot(tmp_path):
    map_file = write_map(tmp_path, house(), name="house")
    other = write_map(tmp_path, a_map(np.ones((10, 10), dtype=np.uint8)), name="other")
    put(map_file, a_space(closed_map=other.name))
    with pytest.raises(ValueError, match="closed map"):
        with TestClient(app(map_file), base_url=BASE):
            pass


def test_the_server_says_what_the_space_is(tmp_path):
    map_file = write_map(tmp_path, house())
    put(map_file, a_space())
    with TestClient(app(map_file), base_url=BASE) as client:
        space = client.get("/api/map/space").json()["space"]
    assert space["name"] == "house" and space["people"][0]["x"] == 4.5 and space["checked_against_building"] is False


def test_with_no_space_the_server_says_none(tmp_path):
    with TestClient(app(write_map(tmp_path, house())), base_url=BASE) as client:
        assert client.get("/api/map/space").json() == {"space": None}


# --- where the test people stand ---------------------------------------------------------


def test_people_are_spread_far_from_the_start_and_from_each_other_on_cells_the_robot_reaches():
    twin = Twin(house())
    people = spread_people(twin, 3)
    assert len(people) == 3
    for x, y in people:
        c, r = twin.grid.cell(x, y)
        assert twin.mask.area_at(c, r) == twin.area  # the robot can walk to each
    start = (twin.pose.x, twin.pose.y)
    assert max(math.dist(p, start) for p in people) > 5.0  # the first is far: the far room
    assert min(math.dist(a, b) for i, a in enumerate(people) for b in people[i + 1 :]) > 2.0
    assert spread_people(twin, 3) == people  # the same space gives the same people


def test_no_people_asked_is_none():
    assert spread_people(Twin(house()), 0) == []


def test_the_shape_of_people_places():
    people = spread_people(Twin(house()), 2)
    assert all(isinstance(v, float) for p in people for v in p)
    assert np.isfinite(np.array(people)).all()


def test_people_keep_off_the_cells_asked(tmp_path):
    twin = Twin(house())
    right_room = np.zeros((twin.grid.height, twin.grid.width), dtype=bool)
    right_room[:, twin.grid.cell(2.1, 0.0)[0]:] = True
    people = spread_people(twin, 3, avoid=right_room)
    assert len(people) == 3 and all(x < 2.1 for x, _ in people)
    everything = np.ones_like(right_room)
    assert len(spread_people(twin, 2, avoid=everything)) == 2  # nothing left: the cells asked are not kept off


def test_grow_reaches_as_many_cells_as_asked():
    one = np.zeros((9, 9), dtype=bool)
    one[4, 4] = True
    assert grow(one, 2).sum() == 13 and grow(one, 0).sum() == 1
