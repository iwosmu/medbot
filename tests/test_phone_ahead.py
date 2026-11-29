"""The app's "ahead" report (phone/MedbotPhone/Wire/AheadSectors.swift) on ray-cast depth pictures,
and the message as the laptop reads it (phonepose.parse).

phone/Tests/AheadSample ray-casts a floor 0.4 m under the phone, boxes on it or over it, a covered lens
and a phone that looks down. Needs swiftc on macOS: CI on Linux skips these tests.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from medbot import phonepose

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
SOURCES = [APP / "Wire" / "Wire.swift", APP / "Wire" / "FrontCorridor.swift", APP / "Wire" / "AheadSectors.swift",
           APP / "Scan" / "PointCloud.swift", APP / "Video" / "RTP.swift", ROOT / "phone" / "Tests" / "AheadSample" / "main.swift"]  # fmt: skip

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS",
)


@pytest.fixture(scope="module")
def out(tmp_path_factory) -> tuple[dict[str, dict[str, str]], list[str]]:
    binary = tmp_path_factory.mktemp("ahead") / "ahead-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-o", str(binary), *map(str, SOURCES)], check=True)
    lines = subprocess.run([str(binary)], check=True, capture_output=True, text=True).stdout.splitlines()
    sectors = {}
    for line in lines:
        if line.startswith("sectors "):
            name, *fields = line.removeprefix("sectors ").split(" | ")
            sectors[name] = dict(f.split("=", 1) for f in fields)
    return sectors, [line for line in lines if line.startswith("{")], lines


def d(row) -> list[float | None]:
    return [None if x == "-" else float(x) for x in row["d"].split(",")]


def test_a_bare_floor_is_clear_and_trusted(out):
    floor = out[0]["floor"]
    assert d(floor) == [None] * 9 and floor["why"] == "-"
    assert all(float(c) > 0.5 for c in floor["c"].split(","))


def test_a_box_at_the_left_edge_is_in_the_left_sectors_only(out):
    got = d(out[0]["left-box"])
    assert got[0] is not None and got[1] is not None and got[2:] == [None] * 7
    assert 1.2 <= got[0] <= 1.5  # the box's near face is 1.2 m ahead; at the edge of the view it is farther along the ray


def test_a_low_step_and_an_overhang_are_clear(out):
    assert d(out[0]["low-step"]) == [None] * 9  # 4 cm: under floor + 5 cm
    assert d(out[0]["overhang"]) == [None] * 9  # 0.9 m: over the robot's height + margin


def test_a_table_edge_at_body_height_is_an_obstacle(out):
    got = d(out[0]["table-edge"])
    assert got[:2] == [None, None] and got[-2:] == [None, None]
    assert all(1.0 <= x <= 1.05 for x in got[2:7])


@pytest.mark.parametrize("name, why", [("covered", "covered"), ("tilted", "tilted"), ("down", "tilted")])
def test_it_says_when_it_cannot_be_trusted(out, name, why):
    assert out[0][name]["why"] == why


def test_the_laptop_reads_the_report_in_the_pose(out):
    good, bad = (phonepose.parse(line.encode()) for line in out[1])
    a = good.ahead
    assert a is not None and a.ok and a.why is None and good.front == 1.5  # the old "front" stays
    assert (a.left_deg, a.right_deg) == (32.6, -32.6) and len(a.d) == 9
    assert a.d[0] == 1.35 and a.d[2:] == (None,) * 7 and a.age == pytest.approx(0.043)
    assert a.bearings()[0] > 0 > a.bearings()[-1]  # sector 0 is on the left
    assert bad.ahead is not None and not bad.ahead.ok and bad.ahead.why == "tracking"
    assert bad.ahead.d == (None,) * 9  # a NaN on the phone goes out as null


@pytest.mark.parametrize("metres", [1, 2, 3])
def test_a_drink_can_on_the_floor_is_an_obstacle(out, metres):
    got = d(out[0][f"can-{metres}m"])
    assert got[4] == pytest.approx(metres, abs=0.05) and got[:4] == [None] * 4 and got[5:] == [None] * 4


def test_the_share_rule_alone_missed_the_can_beyond_a_metre(out):
    """What the robot saw (2026-11-29): a can 2 m ahead, the centre sector clear."""
    assert d(out[0]["can-1m-before"])[4] is not None
    assert d(out[0]["can-2m-before"]) == [None] * 9 and d(out[0]["can-3m-before"]) == [None] * 9


@pytest.mark.parametrize("name", ["floor", "low-step", "floor-4cm-off", "noisy-floor"])
def test_the_plain_floor_is_still_clear(out, name):
    assert d(out[0][name]) == [None] * 9 and out[0][name]["why"] == "-"


def test_a_small_thing_needs_fewer_pixels_the_farther_it_is(out):
    line = next(line for line in subprocess_lines(out) if line.startswith("small-needed "))
    need = {float(k): int(v) for k, v in (kv.split("=") for kv in line.removeprefix("small-needed ").split(","))}
    assert need == {0.5: 100, 1.0: 68, 2.0: 17, 3.0: 8, 5.0: 6}  # capped by the share rule (100 here) and floored at 6


def subprocess_lines(out) -> list[str]:
    return out[2]
