"""The app's scan guide (phone/MedbotPhone/Scan/ScanGuide.swift) on made-up floors.

phone/Tests/GuideSample draws each floor in characters, one for each 20 cm
cell, and prints what the guide finds. It also writes saved scans and reads
them back (ScanDisk.coverage). Needs swiftc on macOS: CI on Linux skips these tests.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
SOURCES = [APP / "Scan" / "Coverage.swift", APP / "Scan" / "ScanGuide.swift", APP / "Scan" / "ScanDisk.swift", APP / "Scan" / "PointCloud.swift",
           ROOT / "phone" / "Tests" / "GuideSample" / "main.swift"]  # fmt: skip
CLOSED = "No open edge left: this floor is closed. Press Stop scan."

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS",
)


@pytest.fixture(scope="module")
def binary(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("guide") / "guide-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-O", "-o", str(path), *map(str, SOURCES)], check=True)
    return path


def _lines(out: str) -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for line in out.splitlines():
        name, *fields = line.split(" | ")
        found[name] = dict(field.split("=", 1) for field in fields)
    return found


@pytest.fixture(scope="module")
def guide(binary) -> dict[str, dict[str, str]]:
    return _lines(subprocess.run([str(binary)], check=True, capture_output=True, text=True).stdout)


def test_a_closed_room_has_no_edge(guide):
    assert guide["closed"]["open"] == "0"
    assert guide["closed"]["words"] == CLOSED


def test_a_door_into_the_unknown_is_one_edge_at_the_door(guide):
    door = guide["door"]
    assert door["open"] == "1"
    x, z = map(float, door["at"].split(","))
    assert 2.2 <= x <= 3.2 and z <= 0.6  # the door: x 2.2 to 3.2 m, the floor seen to z 0.2 m
    assert door["words"] == "Scan more: 1 open edge. Nearest: 2 m, ahead."


def test_the_end_of_a_corridor_is_one_edge(guide):
    assert guide["corridor"]["open"] == "1"
    assert guide["corridor"]["len"] == "2.0"  # 1.6 m wide, and its corners


def test_floor_seen_through_a_wall_makes_no_edge(guide):
    assert guide["glass"]["open"] == "0"


def test_the_way_is_said_by_where_the_phone_looks(guide):
    assert guide["left"]["way"] == "left"
    assert guide["left"]["words"].endswith("Nearest: 3 m, to your left.")
    assert guide["left-facing-door"]["way"] == "ahead"


def test_a_skipped_edge_is_grey_and_the_floor_counts_as_closed(guide):
    assert (guide["door-skipped"]["open"], guide["door-skipped"]["skipped"]) == ("0", "1")
    assert guide["door-skipped"]["words"] == CLOSED


def test_right_and_behind(guide):
    assert guide["right"]["words"] == "Scan more: 1 open edge. Nearest: 3 m, to your right."
    assert guide["behind"]["words"] == "Scan more: 1 open edge. Nearest: 2 m, behind you."


def test_a_narrow_door_in_a_thick_wall_is_a_small_gap_never_closed(guide):
    # Walls 2 cells thick, nothing seen in the doorway: 0.4 and 0.6 m are small gaps, 0.8 and 1 m open edges.
    for door in (2, 3):
        assert guide[f"thick-door-{door}"]["open"] == "0"
        assert guide[f"thick-door-{door}"]["words"] == "1 small gap left (under 0.8 m). Look into them or press Stop scan."
    for door in (4, 5):
        assert guide[f"thick-door-{door}"]["open"] == "1"


def test_gaps_between_posts_are_never_closed(guide):
    for gap in (2, 3, 4):
        words = guide[f"posts-gap-{gap}"]["words"]
        assert words != CLOSED and ("small gap" in words or "open edge" in words), words
    assert guide["posts-gap-2"]["words"].startswith("8 small gaps left")


def test_saved_scans_read_back_give_the_collectors_coverage(binary, tmp_path):
    found = _lines(subprocess.run([str(binary), "read", str(tmp_path)], check=True, capture_output=True, text=True).stdout)
    # The app's old 2 cm cubes and its new 4 cm cubes: the same cells as the collector made, the same edge.
    for name in ("read old-2cm", "read new-4cm"):
        assert found[name]["same"] == "1"
        assert found[name]["open"] == "1"
    # An old ring with 8 m of its left side not seen (z 8 to 16 m), and a new scan
    # that fills the upper half: the edges left are at 12 and 16 m.
    join = found["join"]
    assert (join["alone"], join["joined"]) == ("2", "2")
    assert join["z"] == "11.9,16.1"
    assert join["nearest"] == "1.4" and join["way"] == "ahead"


def test_walls_seen_only_low_say_tilt_up(guide):
    assert guide["low"]["low"] == "1"
    assert guide["low"]["words"] == "Walls here are only seen low: tilt up."  # and never "closed" with it
    assert guide["closed"]["low"] == "0"


def test_a_small_hole_and_the_ceiling_are_no_edge(guide):
    assert guide["hole"]["open"] == "0"
    assert guide["ceiling"]["open"] == "0"
    # The ceiling seen above the floor does not make the floor a wall on the map.
    assert guide["ceiling-picture"] == {"floor": str(24 * 19), "walls": str(2 * 26 + 2 * 19)}


def test_the_arrow_follows_the_corridor_round_the_corner(guide):
    ell = guide["ell"]
    assert ell["open"] == "1"
    x, z = map(float, ell["toward"].split(","))
    assert 0.2 <= x <= 1.8  # up the long leg, not through its wall to the short leg's end
    assert float(ell["dist"]) == pytest.approx(7.3, abs=0.3)


def test_a_ring_with_a_gap_has_an_edge_at_each_end_and_is_cheap(guide):
    ring = guide["ring"]
    assert ring["open"] == "2"
    assert ring["way"] == "left"
    assert float(ring["ms"]) < 50  # 44 x 55 m in 20 cm cells; about 2 ms on a laptop
