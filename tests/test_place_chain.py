"""The phone places itself: fake scan -> scripts/scan-to-map.py -> medbot's map and pose -> the marker on the true place.

The scan and the poses come from scripts/fake-phone.py in the app's real formats (the PLY
header of phone/MedbotPhone/App/AppModel.swift, "medbot phone pose v1" with "map":"relocalized").
The check is in the map's cells, not in the matrix again: from the marker, the walls of the
room must be as far ahead, left and right as they really are. The room is not symmetric, so a
mirror, a wrong turn or a wrong shift shows.
"""

import importlib.util
import json
import math
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from medbot import phonepose as pp
from medbot.app import IN_THE_WAY, load_map

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "scripts" / "fake-phone.py"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


s2m = module("scan_to_map_chain", ROOT / "scripts" / "scan-to-map.py")
fake = module("fake_phone_chain", FAKE)
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"


def make_map(tmp: Path, frame: str, *extra: str) -> tuple[dict, pp.PlaceFrame]:
    """The bench chain's first half, as a person runs it: write the scan, make the map."""
    scan = tmp / "place.ply"
    subprocess.run([sys.executable, str(FAKE), "--write-scan", str(scan), f"--place-frame={frame}"], check=True, capture_output=True, timeout=60)
    assert s2m.main([str(scan), "-o", str(tmp / "place"), *extra]) == 0
    yml = tmp / "place.yaml"
    return load_map(yml), pp.read_place_frame(yml)


def wall_distance(m: dict, x: float, y: float, heading: float) -> float:
    """Metres from (x, y) along heading to the first cell that is in the way, read from the map's cells."""
    step = m["resolution"] / 4
    for i in range(1, int(10 / step)):
        px, py = x + math.cos(heading) * i * step, y + math.sin(heading) * i * step
        c = math.floor((px - m["origin"][0]) / m["resolution"])
        r = m["height"] - 1 - math.floor((py - m["origin"][1]) / m["resolution"])
        if not (0 <= c < m["width"] and 0 <= r < m["height"]):
            return math.inf
        if m["cells"][r * m["width"] + c] == IN_THE_WAY:
            return i * step
    return math.inf


def datagram(place: "fake.Place", x: float, y: float, heading: float, seq: int = 0, **more) -> bytes:
    """A relocalized pose of the phone at room (x, y), looking along heading (radians, from room +x toward +y)."""
    fx, fy = place.floor(x, y)
    p, q = fake.camera_pose(fx, fy, heading + place.turn, 1.35 - fake.EYE, math.radians(-12), 0.0)
    message = {"v": 1, "t": "pose", "seq": seq, "session": SESSION, "ts": 1.0, "wall": 2.0, "p": list(p), "q": list(q), "track": "normal", "map": "relocalized"}
    return json.dumps(message | more).encode()


def marker(tracker: pp.Tracker, data: bytes) -> dict:
    tracker.feed(data, now=100.0)
    s = tracker.snapshot(100.0)
    assert s["placed_by"] == "place" and s["pose"] is not None, s["not_placed_why"]
    return s["pose"]


# A turned and shifted place frame, a place frame turned past 90 degrees, and the map's own turn:
# found by the script, none (--yaw 0), and a turn given by hand.
FRAMES = ["25,1.7,-0.9", "-140,-3.2,2.5"]
YAWS = [[], ["--yaw", "0"], ["--yaw", "37"], ["--yaw", "-120", "--no-level"]]


@pytest.mark.parametrize("frame", FRAMES)
@pytest.mark.parametrize("yaw", YAWS, ids=["auto", "yaw0", "yaw37", "yaw-120-nolevel"])
def test_the_marker_stands_where_the_walls_say(tmp_path, frame, yaw):
    m, place_frame = make_map(tmp_path, frame, *yaw)
    assert place_frame is not None and place_frame.problem is None and place_frame.saved_place is True
    tracker = pp.Tracker()
    tracker.place = place_frame
    place = fake.Place(frame)
    # The phone stands at room (2, 1), looking along the room's +x: the far wall 4 m ahead,
    # the back wall 3 m to its left, the front wall 1 m to its right, 2 m behind.
    at = marker(tracker, datagram(place, 2.0, 1.0, 0.0))
    h = at["heading"]
    distances = [wall_distance(m, at["x"], at["y"], h + turn) for turn in (0, math.pi / 2, -math.pi / 2, math.pi)]
    assert distances == pytest.approx([4.0, 3.0, 1.0, 2.0], abs=0.12)

    # Walking 1 m forward moves the marker 1 m the way it looks.
    ahead = marker(tracker, datagram(place, 3.0, 1.0, 0.0, seq=1))
    assert (ahead["x"] - at["x"], ahead["y"] - at["y"]) == pytest.approx((math.cos(h), math.sin(h)), abs=1e-3)
    # A left turn is a left turn on the map: the heading grows by 90 degrees, and the back wall is now ahead.
    left = marker(tracker, datagram(place, 3.0, 1.0, math.pi / 2, seq=2))
    assert pp.wrap(left["heading"] - h) == pytest.approx(math.pi / 2, abs=1e-3)
    assert wall_distance(m, left["x"], left["y"], left["heading"]) == pytest.approx(3.0, abs=0.12)
    # The cupboard is in the back-left corner of the room: 1.2 m deep from the left wall. From room (0.6, 2)
    # looking along the room's +y it is 1 m ahead; beside it, at room (1.6, 2), the back wall is 2 m ahead.
    near = marker(tracker, datagram(place, 0.6, 2.0, math.pi / 2, seq=3))
    assert wall_distance(m, near["x"], near["y"], near["heading"]) == pytest.approx(1.0, abs=0.12)
    beside = marker(tracker, datagram(place, 1.6, 2.0, math.pi / 2, seq=4))
    assert wall_distance(m, beside["x"], beside["y"], beside["heading"]) == pytest.approx(2.0, abs=0.12)


def test_the_bench_chain_end_to_end_over_udp(tmp_path):
    """fake-phone.py --place sends over UDP, medbot's listener takes it, the marker needs no click."""
    frame = "25,1.7,-0.9"
    m, place_frame = make_map(tmp_path, frame)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(5)
        port = sock.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, str(FAKE), "--place", "--to", f"127.0.0.1:{port}", "--path", "2,1 5,1", "--stand", "0:30", "--seconds", "3",
             "--find-place", "0.4", "--map", str(tmp_path / "place.yaml")],
            stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        tracker = pp.Tracker()
        tracker.place = place_frame
        seen = []
        try:
            while len(seen) < 40:
                data = sock.recvfrom(65535)[0]
                pose = tracker.feed(data, now=100.0)
                if pose is not None:
                    seen.append((pose.map, pose.track, tracker.snapshot(100.0)))
        finally:
            process.kill()
            out = process.communicate()[0]
    # First the phone looks for the place: in its own frame, not placed, and the page is told why.
    first = seen[0]
    assert first[:2] == ("none", "limited:relocalizing") and first[2]["pose"] is None and first[2]["not_placed_why"] == pp.WHY_NOT_FOUND
    # Then it has found it: placed by itself, with no click.
    last = seen[-1]
    assert last[:2] == ("relocalized", "normal") and last[2]["placed_by"] == "place"
    at = last[2]["pose"]
    assert [wall_distance(m, at["x"], at["y"], at["heading"] + t) for t in (0, math.pi / 2)] == pytest.approx([4.0, 3.0], abs=0.15)
    # fake-phone.py says where the marker should be, from the map's matrix: the same place.
    said = [line for line in out.splitlines() if "marker should be at" in line][-1]
    want = [float(v) for v in said.split("marker should be at map x ")[1].replace(" y ", " ").split(" heading")[0].split()]
    assert (at["x"], at["y"]) == pytest.approx(tuple(want), abs=0.02)
