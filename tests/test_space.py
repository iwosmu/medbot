"""One space for every simulation (issue #32): '<map stem>.space.json' beside the map.

The space is the map, its cloud and its models (made by scripts/make-space.py
from one scan), plus what the map does not hold: where Cerber starts, where
the Access point is, where test people stand. The twin starts there; the
explore simulation (#30) hides the people there.
"""

import json
import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.space import SPACE_SCHEMA, load_space, spread_people, write_space
from medbot.twin import params
from medbot.twin.sim import Twin

from test_twin_api import BASE, app
from test_twin_proof import house, write_map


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


# --- the file ----------------------------------------------------------------------------


def test_no_space_file_is_no_space(tmp_path):
    assert load_space(write_map(tmp_path, house())) is None


def test_the_space_file_is_read_as_written(tmp_path):
    map_file = write_map(tmp_path, house())
    put(map_file, a_space())
    space = load_space(map_file)
    assert space["start"] == {"x": 4.5, "y": 2.0, "yaw_deg": 180.0}
    assert space["access_point"] == {"x": 1.0, "y": 1.0} and space["people"][0]["name"] == "a"
    assert space["checked_against_building"] is False


def test_what_was_written_is_read_back(tmp_path):
    map_file = write_map(tmp_path, house())
    write_space(map_file, name="house", start=(4.5, 2.0, 90.0), access_point=(1.0, 1.0), people=[(4.5, 3.5)], made_from={"scan": "house.ply"})
    space = load_space(map_file)
    assert space["schema"] == SPACE_SCHEMA and space["start"] == {"x": 4.5, "y": 2.0, "yaw_deg": 90.0}
    assert space["people"] == [{"x": 4.5, "y": 3.5, "name": "person 1"}]
    assert space["checked_against_building"] is False  # nobody has yet: a person sets it by hand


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
    assert load_space(map_file)["access_point"] is None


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
