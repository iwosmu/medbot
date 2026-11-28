"""scripts/make-space.py on the generated room (tests/room.py): one command, the whole space (issue #32)."""

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

import room as R
from medbot.app import load_map
from medbot.space import load_space
from medbot.twin.sim import Twin

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    folder = tmp_path_factory.mktemp("space")
    scan = folder / "room.ply"
    R.write_ply(scan, R.as_phone_scan(R.make_room()))
    out = folder / "spaces" / "room-v1"
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make-space.py"), str(scan), "--out", str(out), "--no-mesh", "--people", "2"],
        capture_output=True, text=True, timeout=300,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    return out, run.stdout


def test_one_command_writes_the_map_the_cloud_the_model_and_the_space(made):
    out, _ = made
    for name in ("room-v1.yaml", "room-v1.png", "room-v1.cloud.json", "room-v1.points.bin", "room-v1.model.json", "room-v1.space.json",
                 "room-v1.closed.yaml", "room-v1.closed.png", "room-v1.guessed.png"):
        assert (out / name).is_file(), name
    assert not (out / "room-v1.mesh.glb").exists()  # --no-mesh


def test_the_space_starts_where_the_twin_can_stand_and_names_its_scan(made):
    out, _ = made
    space = load_space(out)
    assert space.name == "room-v1" and space.checked_against_building is False
    assert space.closed_map.name == "room-v1.closed.yaml" and space.guessed_map.name == "room-v1.guessed.png"
    twin = Twin(load_map(space.closed_map))
    s = space.start
    assert math.dist((s.x, s.y), (twin.pose.x, twin.pose.y)) < 0.01  # where the twin starts in the closed map with no start given
    assert space.access_point == (s.x, s.y)  # until somebody measures where the wifi is
    assert space.made_from["scan"] == "room.ply" and len(space.made_from["scan_sha256"]) == 64
    assert space.made_from["cut_m"] == [0.08, 0.6]


def test_the_test_people_stand_where_the_robot_can_walk(made):
    out, _ = made
    space = load_space(out)
    twin = Twin(load_map(space.closed_map))
    assert len(space.people) == 2
    for p in space.people:
        assert twin.mask.area_at(*twin.grid.cell(p.x, p.y)) == twin.area


def test_it_says_what_it_made(made):
    _, said = made
    assert "start" in said and "people" in said and "closed" in said and "not checked against the building" in said


def test_a_person_placed_by_hand_wins(tmp_path, made):
    out, _ = made
    scan = tmp_path / "room.ply"
    R.write_ply(scan, R.as_phone_scan(R.make_room()))
    folder = tmp_path / "by-hand"
    space = load_space(out)
    x, y = space.people[0].x, space.people[0].y
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make-space.py"), str(scan), "--out", str(folder), "--no-mesh", "--person", f"{x},{y}"],
        capture_output=True, text=True, timeout=300,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    people = json.loads((folder / "by-hand.space.json").read_text())["people"]
    assert people == [{"x": round(x, 3), "y": round(y, 3), "name": "person 1"}]
