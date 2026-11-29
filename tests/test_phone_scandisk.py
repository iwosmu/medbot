"""The app's saved scans (phone/MedbotPhone/Scan/ScanDisk.swift), compiled and run on the laptop.

The app writes a scan to its disk in pieces while it scans, and makes the PLY from the
pieces when the scan is sent or exported. medbot's own check (phonescan.check_ply) must
take that PLY, and the upload, read from the file in slices, must make a map.
"""

from __future__ import annotations

import asyncio
import shutil
import socket
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import room as R
from medbot import phonescan as ps

from test_phonescan import SESSION, Rig, idle

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
SOURCES = [APP / "Scan" / "ScanDisk.swift", APP / "Scan" / "PointCloud.swift", APP / "Scan" / "Coverage.swift",
           APP / "Net" / "ScanUpload.swift", APP / "Net" / "Routes.swift", APP / "Net" / "LaptopFinder.swift", APP / "Net" / "WifiAddress.swift", APP / "Wire" / "ScanWire.swift", APP / "Wire" / "Wire.swift", APP / "Wire" / "AheadSectors.swift", APP / "Wire" / "FloorLevel.swift", APP / "Wire" / "FrontCorridor.swift",
           ROOT / "phone" / "Tests" / "ScanSample" / "main.swift"]  # fmt: skip

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS: the app's code uses Apple's Foundation and Network",
)


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    binary = tmp_path_factory.mktemp("scan-sample") / "scan-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-O", "-o", str(binary), *map(str, SOURCES)], check=True)
    return binary


def test_a_scan_written_in_pieces_is_one_ply_medbot_takes(sample, tmp_path):
    out = subprocess.run([str(sample), "disk", str(tmp_path)], check=True, capture_output=True, text=True).stdout.splitlines()
    assert out[0] == "gap refused"
    # 3 + 2 points; the piece written twice is not doubled.
    assert out[1] == "list 1 5 9B1DEB4D-3B7D-4BAD-9BDD-2B0D7B3DCB6D"
    blob = (tmp_path / "export.ply").read_bytes()
    assert out[2] == f"upload {len(blob)} 5"
    assert out[3:5] == ["scans 2", "scans 1"]

    facts = ps.check_ply(tmp_path / "export.ply", len(blob))
    assert facts["points"] == 5 and facts["saved_place"] is True
    assert facts["session"] == SESSION.lower() or facts["session"] == SESSION
    assert facts["place"] is not None
    header, _, body = blob.partition(b"end_header\n")
    lines = header.decode("ascii").splitlines()
    assert lines[:3] == ["ply", "format binary_little_endian 1.0", "comment medbot phone scan, app 0.1.0, iPhone17,2"]
    points = [struct.unpack_from("<3f", body, 12 * i) for i in range(5)]
    assert points == [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1.5, -2.25, 3.125), (4, 5, 6)]

    other = (tmp_path / "other.ply").read_bytes()
    assert ps.check_ply(tmp_path / "other.ply", len(other))["saved_place"] is False
    assert b"comment place " not in other


def test_coverage_counts_the_floor_and_the_wall(sample, tmp_path):
    out = subprocess.run([str(sample), "disk", str(tmp_path)], check=True, capture_output=True, text=True).stdout.splitlines()
    words = out[-2].split()
    # 1 m x 1 m of floor in 20 cm cells: 25 cells, 1 m². The wall's cell counts as floor
    # too (its foot is on the floor): 26 cells. The speck under the floor is not the floor.
    assert words[0] == "coverage"
    assert float(words[1]) == pytest.approx(1.04)
    assert float(words[2]) == pytest.approx(-1.2, abs=0.05)
    assert (int(words[3]), int(words[4])) == (25, 1)


def test_connect_tries_the_typed_then_the_used_then_the_cable_each_once(sample, tmp_path):
    out = subprocess.run([str(sample), "disk", str(tmp_path)], check=True, capture_output=True, text=True).stdout.splitlines()
    assert out[-1] == "candidates 192.168.1.10,laptop.local,100.101.2.3,172.20.10.2,172.20.10.3"


def _send(sample, tmp_path, *more):
    points = R.as_phone_scan(R.make_room(density=600)).astype("<f4")
    raw = tmp_path / "points.f32"
    raw.write_bytes(points.tobytes())

    async def run():
        async with Rig(tmp_path) as rig:
            rig.heard()
            proc = await asyncio.create_subprocess_exec(
                str(sample), "send", str(tmp_path / "disk"), str(raw), SESSION, str(rig.port), *more,
                stdout=asyncio.subprocess.PIPE)  # fmt: skip
            stdout, _ = await asyncio.wait_for(proc.communicate(), 120)
            await idle(rig)
            return stdout.decode().strip(), rig.scan.snapshot()

    said, snap = asyncio.run(run())
    return points, said, snap


def test_two_scans_of_one_place_make_one_map_and_scans_of_two_places_do_not(sample, tmp_path):
    points, said, snap = _send(sample, tmp_path, "100000", "split")
    lines = [line for line in said.splitlines() if not line.startswith(("trying ", "using "))]
    assert lines[0] == "refused: these scans are in different saved places, so in different frames"
    assert lines[1].startswith("done scan-"), said
    scans = list((tmp_path / "data" / "scans").glob("*.ply"))
    assert len(scans) == 1
    facts = ps.check_ply(scans[0], scans[0].stat().st_size)
    assert facts["points"] == len(points) and facts["saved_place"] is True
    assert b"comment joined: 2 scans" in scans[0].read_bytes()[:2000]
    # The same map as the room sent in one scan: "done <name> W × H m <secs>".
    (tmp_path / "one").mkdir()
    _, one, _ = _send(sample, tmp_path / "one")
    assert lines[1].split()[2:6] == one.splitlines()[-1].split()[2:6]


def test_a_saved_scan_goes_to_medbot_and_makes_a_map(sample, tmp_path):
    points, said, snap = _send(sample, tmp_path)
    assert said.splitlines()[:2] == ["trying the wifi (127.0.0.1)", "using the wifi (127.0.0.1)"]
    assert said.splitlines()[-1].startswith("done scan-"), said
    assert snap["last"]["t"] == "done"
    scans = list((tmp_path / "data" / "scans").glob("*.ply"))
    assert len(scans) == 1
    assert ps.check_ply(scans[0], scans[0].stat().st_size)["points"] == len(points)


def test_the_scan_goes_by_the_cable_first_then_the_wifi_then_tailscale(sample, tmp_path):
    # Routes.order: what medbot's announcement resolved to on each interface (the
    # cable's first, with the announced scan port), then the addresses heard,
    # typed or learned. A remembered link-local address is dead after a replug: left
    # out. A Tailscale address only when the phone is in a tailnet.
    out = dict(line.split(" ", 1) for line in subprocess.run([str(sample), "routes", str(tmp_path)], check=True, capture_output=True, text=True).stdout.splitlines() if " " in line)
    assert out["order"] == "cable:169.254.20.30:47851%en2 wifi:192.168.1.30:47851%en0 wifi:laptop.local:47801 tailnet:100.101.2.3:47801"
    assert out["order-no-tailnet"] == "cable:169.254.20.30:47851%en2 wifi:192.168.1.30:47851%en0 wifi:laptop.local:47801"
    assert out["order-nothing-found"] == ""  # nothing: only a dead link-local address was known
    # The interfaces the phone had on the night the send failed: en2 held a link-local
    # address and was not seen as the cable ("cable=0"). Now it is; the wifi (en0),
    # the tunnels, the mobile network and peer-to-peer wifi are not.
    assert out["cable"] == "en2,bridge100,anpi0"
    assert out["rank"] == "en2,anpi0,en0,utun6,awdl0"
    assert out["advice-wifi"] == "Plug in the cable and press Send again."
    # medbot --announce's TXT: only cable addresses count as the cable's; no pose port, no pose link.
    assert out["words"] == "47851 47850 169.254.10.20,172.20.10.3 100.100.1.2 2"
    assert out["words-none"] == "0 0 - 0"
    assert out["advice-cable"].startswith("Check that medbot runs with --phone-scan")


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_route_that_does_not_answer_is_left_for_the_next(sample, tmp_path):
    points, said, snap = _send(sample, tmp_path, "100000", f"dead:{_closed_port()}")
    lines = said.splitlines()
    assert lines[:3] == ["trying the cable (127.0.0.1)", "trying the wifi (127.0.0.1)", "using the wifi (127.0.0.1)"]
    assert lines[-1].startswith("done scan-"), said
    assert snap["last"]["t"] == "done"


def test_when_no_route_answers_the_scan_is_unreachable_and_says_each_why(sample, tmp_path):
    points, said, snap = _send(sample, tmp_path, "100000", f"only-dead:{_closed_port()}")
    assert said.splitlines()[-1] == "unreachable the wifi (127.0.0.1): Connection refused"
    assert list((tmp_path / "data" / "scans").glob("*.ply")) == []


def test_a_scan_that_goes_on_from_a_full_one_says_so_on_the_disk(sample, tmp_path):
    out = subprocess.run([str(sample), "follows", str(tmp_path)], check=True, capture_output=True, text=True).stdout.splitlines()
    assert out[:2] == [
        "scan 11111111-2222-4333-8444-555555555555 follows 6BA7B810-9DAD-11D1-80B4-00C04FD430C8",
        "scan 6BA7B810-9DAD-11D1-80B4-00C04FD430C8 follows nothing",
    ]
    # 4 cm cubes, 8 M points: about 4,000 m² of floor in one scan (docs/mapping.md).
    assert out[2] == "voxel 0.04 max 8000000"
