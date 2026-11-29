"""The scan listener (medbot.phonescan): reachable from the network, so it must refuse what is not the phone's scan.

Each test runs the real TCP listener on 127.0.0.1 with a real PhonePose behind it.
The good upload runs the real scripts/scan-to-map.py on a generated room.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import room as R
from medbot import phonepose as pp
from medbot import phonescan as ps
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

ROOT = Path(__file__).resolve().parents[1]

SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"  # as the app sends it: capitals
PLACE = "9B1DEB4D-3B7D-4BAD-9BDD-2B0D7B3DCB6D"


def pose(seq: int = 1, session: str = SESSION) -> bytes:
    return json.dumps({"v": 1, "t": "pose", "seq": seq, "session": session, "ts": 1.0, "wall": 1.0,
                       "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0], "track": "normal", "map": "none"}).encode()


def app_ply(points: np.ndarray, *, session: str = SESSION, saved: bool = True, comments: list[str] | None = None) -> bytes:
    """A scan as the app's Export writes it (phone/MedbotPhone/Scan/PointCloud.swift)."""
    if comments is None:
        comments = [
            "medbot phone scan, app 0.1.0, iPhone17,2",
            "frame: ARKit world, right-handed, y up along gravity, metres",
            f"session {session}",
            "saved_place yes: the same frame as poses sent with map relocalized" if saved else "saved_place no: the frame of this session only",
            "points: LiDAR depth, high confidence, at most one in each 0.02 m cube",
        ] + ([f"place {PLACE}"] if saved else [])
    header = "ply\nformat binary_little_endian 1.0\n" + "".join(f"comment {c}\n" for c in comments)
    header += f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    return header.encode() + np.asarray(points, dtype="<f4").tobytes()


@pytest.fixture(scope="module")
def room_scan() -> bytes:
    return app_ply(R.as_phone_scan(R.make_room(density=600)))


class Rig:
    """A PhonePose that has heard the phone on 127.0.0.1, and the scan listener in front of it."""

    def __init__(self, tmp: Path, **limits):
        self.phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
        self.scan = ps.PhoneScan(ps.listen("127.0.0.1:0"), self.phone, tmp / "data" / "scans", tmp / "maps", **limits)
        self.port = self.scan.sock.getsockname()[1]

    def heard(self, session: str = SESSION, ip: str = "127.0.0.1"):
        self.phone.received(pose(1 + len(self.phone.peers), session), (ip, 50000))

    async def __aenter__(self):
        await self.scan.start()
        return self

    async def __aexit__(self, *exc):
        await self.scan.close()
        self.phone.close()


async def send(port: int, header: bytes | dict, body: bytes = b"", *, wait_go: bool = True) -> list[dict]:
    """Send one upload as the app does; return every line the laptop said."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    if isinstance(header, dict):
        header = json.dumps(header).encode() + b"\n"
    writer.write(header)
    said = []
    try:
        await writer.drain()
        if wait_go:
            line = await asyncio.wait_for(reader.readline(), 10)
            said.append(json.loads(line))
            if said[-1]["t"] != "go":
                return said
        writer.write(body)
        await writer.drain()
        while line := await asyncio.wait_for(reader.readline(), 60):
            said.append(json.loads(line))
    except (ConnectionError, json.JSONDecodeError):
        pass
    finally:
        writer.close()
    return said


def header(body: bytes, session: str = SESSION, **more) -> dict:
    return {"v": 1, "t": "scan", "session": session, "bytes": len(body)} | more


async def idle(rig: Rig, seconds: float = 120) -> None:
    for _ in range(int(seconds * 20)):
        if not rig.scan.busy:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"still {rig.scan.state}")


def files(tmp: Path) -> list[str]:
    return sorted(str(p.relative_to(tmp)) for p in tmp.rglob("*") if p.is_file())


# --- who may send -------------------------------------------------------------------


async def test_an_address_that_sends_no_pose_is_refused(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[0]["t"] == "refused" and "no pose" in said[0]["why"]
        rig.heard(ip="10.0.0.2")  # another address sends poses: still not this one
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[0]["t"] == "refused"
    assert files(tmp_path) == []


async def test_a_sender_silent_for_longer_than_live_s_is_refused(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        rig.heard()
        clock = rig.phone.clock
        rig.phone.clock = lambda: clock() + ps.LIVE_S + 1
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[0]["t"] == "refused"


async def test_another_session_is_refused(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, header(room_scan, session=str(uuid.uuid4())), room_scan)
        assert said[0]["t"] == "refused" and "session" in said[0]["why"]
    assert files(tmp_path) == []


# --- what it may send -------------------------------------------------------------------


@pytest.mark.parametrize("line,why", [
    (b"not json\n", "not JSON"),
    (b"[" * 900 + b"\n", "not JSON"),
    (b'{"v":2,"t":"scan","session":"' + SESSION.encode() + b'","bytes":10}\n', '"v":1'),
    (b'{"v":1,"t":"scan","session":"x","bytes":10}\n', "uuid"),
    (b'{"v":1,"t":"scan","session":"' + SESSION.encode() + b'","bytes":-1}\n', "whole number"),
    (b'{"v":1,"t":"scan","session":"' + SESSION.encode() + b'","bytes":true}\n', "whole number"),
    (b'{"v":1,"t":"scan","session":"' + SESSION.encode() + b'","bytes":1e9}\n', "whole number"),
    (b"x" * 5000, "JSON header under"),
], ids=["text", "deep", "version", "session", "negative", "bool", "float", "no-newline"])
async def test_a_bad_header_is_refused(tmp_path, line, why):
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, line)
        assert said[0]["t"] == "refused" and why in said[0]["why"], said
        assert not rig.scan.busy and rig.scan.state == "idle"
    assert files(tmp_path) == []


async def test_a_scan_larger_than_the_cap_is_refused_before_a_byte_is_read(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, {"v": 1, "t": "scan", "session": SESSION, "bytes": ps.MAX_BYTES + 1})
        assert said[0]["t"] == "refused" and "more than" in said[0]["why"]


async def test_more_bytes_than_the_header_said_are_not_read(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, header(room_scan), room_scan + b"\0" * 100_000)
        assert [m["t"] for m in said] == ["go", "received", "done"]
        assert (tmp_path / "data" / "scans" / (said[2]["map"]["name"] + ".ply")).stat().st_size == len(room_scan)


async def test_no_header_in_time_frees_the_listener(tmp_path):
    async with Rig(tmp_path, header_s=0.3) as rig:
        rig.heard()
        reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
        line = await asyncio.wait_for(reader.readline(), 5)
        assert json.loads(line)["t"] == "refused"
        writer.close()
        assert not rig.scan.busy


async def test_a_stalled_upload_ends_and_leaves_no_file(tmp_path, room_scan):
    async with Rig(tmp_path, read_s=0.3) as rig:
        rig.heard()
        reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
        writer.write(json.dumps(header(room_scan)).encode() + b"\n" + room_scan[:1000])
        assert json.loads(await reader.readline())["t"] == "go"
        said = json.loads(await asyncio.wait_for(reader.readline(), 5))
        assert said["t"] == "refused" and "no data" in said["why"]
        writer.close()
        assert not rig.scan.busy and rig.scan.last["t"] == "refused"
    assert files(tmp_path) == []


async def test_an_upload_cut_short_leaves_no_file(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        rig.heard()
        reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
        writer.write(json.dumps(header(room_scan)).encode() + b"\n" + room_scan[:5000])
        assert json.loads(await reader.readline())["t"] == "go"
        writer.close()
        for _ in range(50):
            if not rig.scan.busy:
                break
            await asyncio.sleep(0.05)
        assert not rig.scan.busy and "ended after" in rig.scan.last["why"]
    assert files(tmp_path) == []


async def test_a_second_upload_waits_for_the_first(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        rig.heard()
        reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
        writer.write(json.dumps(header(room_scan)).encode() + b"\n")
        assert json.loads(await reader.readline())["t"] == "go"
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[0]["t"] == "refused" and "busy" in said[0]["why"]
        writer.close()


# --- the file itself ---------------------------------------------------------------------


def nan_scan() -> bytes:
    pts = R.as_phone_scan(R.make_room(density=200))
    pts[5, 1] = np.nan
    return app_ply(pts)


@pytest.mark.parametrize("body,why", [
    (b"solid x\nfacet\n" * 100, "end_header"),
    (b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\n1 2 3\n", "binary_little_endian"),
    (app_ply(np.zeros((10, 3)), comments=["made by something else"]), "not a scan from the app"),
    (app_ply(np.zeros((10, 3)))[:-12] + b"\0" * 24, "the file has"),
    (app_ply(np.zeros((10, 3))).replace(b"property float z\n", b"property float z\nproperty uchar red\n"), "float x, y, z"),
    (app_ply(np.zeros((10, 3))).replace(b"element vertex 10", b"element vertex 99999999999"), "element vertex"),
    (app_ply(np.zeros((10, 3))).replace(b"iPhone17,2", b"iPhone\x1b[2J"), "control characters"),
    (app_ply(np.full((10, 3), 5000.0)), "not a room scan"),
], ids=["not-ply", "ascii", "not-app", "length", "colours", "huge-count", "escape", "far"])
async def test_a_file_that_is_not_the_apps_scan_is_refused_and_removed(tmp_path, body, why):
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, header(body), body)
        assert said[-1]["t"] == "refused" and why in said[-1]["why"], said
    assert files(tmp_path) == []


def test_check_ply_refuses_a_point_that_is_not_a_number(tmp_path):
    path = tmp_path / "x.ply"
    path.write_bytes(nan_scan())
    with pytest.raises(ps.PlyError, match="finite"):
        ps.check_ply(path, path.stat().st_size)


def test_check_ply_reads_the_apps_header(tmp_path, room_scan):
    path = tmp_path / "x.ply"
    path.write_bytes(room_scan)
    facts = ps.check_ply(path, len(room_scan))
    assert facts["session"] == SESSION.lower() and facts["place"] == PLACE.lower() and facts["saved_place"] is True
    assert facts["points"] == (len(room_scan) - room_scan.index(b"end_header\n") - 11) // 12


# --- the whole way: upload, map, the map current ------------------------------------------


async def test_a_scan_becomes_the_current_map(tmp_path, room_scan):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.phone.tracker.alignment = pp.Alignment(0.1, 0.0, 0.0)  # an operator's alignment on the old map
        t0 = time.monotonic()
        said = await send(rig.port, header(room_scan, session=SESSION.lower()), room_scan)
        assert [m["t"] for m in said] == ["go", "received", "done"], said
        done = said[-1]["map"]
        assert done["version"] == 1 and done["cloud"] is True
        assert 4.5 < done["width_m"] < 7 and 4 < done["height_m"] < 7  # the 5 x 4 m room, squared by the walls, with the floor past the door
        name = done["name"]
        assert name.startswith("scan-")
        assert rig.scan.state == "modelling" and rig.scan.busy  # the clean model comes after the answer
        await idle(rig)
        assert rig.scan.last["model"]["made"] is True and rig.scan.last["model"]["note"] is None, rig.scan.last
        assert rig.scan.last["model"]["height"].startswith("the scan reaches")
        assert files(tmp_path) == sorted([f"data/scans/{name}.ply", f"maps/{name}.png", f"maps/{name}.yaml", f"maps/{name}.cloud.json",
                                          f"maps/{name}.points.bin", f"maps/{name}.model.json"])  # fmt: skip
        # The phone is placed on the new map by itself, and the old map's alignment is gone.
        assert rig.phone.tracker.place is not None and rig.phone.tracker.place.place == PLACE.lower()
        assert rig.phone.tracker.alignment is None
        snap = rig.scan.snapshot()
        assert snap["state"] == "idle" and snap["last"]["t"] == "done" and snap["map"]["version"] == 1
        assert snap["map"]["cells"] == "/api/scan/map/cells" and "file" not in snap["map"]
        assert time.monotonic() - t0 < 60
        # A second scan: version 2, a new name.
        rig.heard()
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[-1]["map"]["version"] == 2 and said[-1]["map"]["name"] != name


async def test_a_scan_the_script_cannot_use_is_failed_and_medbot_goes_on(tmp_path):
    flat = app_ply(np.random.default_rng(1).random((500, 3)) * [3, 0, 3])  # one plane: no floor and no walls
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, header(flat), flat)
        assert said[-1]["t"] == "failed" and "too few" in said[-1]["why"], said
        assert not rig.scan.busy and rig.scan.state == "idle"


async def test_a_scan_from_a_phone_held_low_gets_a_model_that_says_so(tmp_path):
    """The room seen to 1.4 m only: the model is made all the same, with a lower wall top, and /api/scan says why."""
    room = R.make_room(density=600)
    low = app_ply(R.as_phone_scan(room[room[:, 2] < 1.4]))
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, header(low), low)
        assert said[-1]["t"] == "done", said
        await idle(rig)
        model = rig.scan.last["model"]
        assert model["made"] is True and model["note"].startswith("A low scan:"), model
        assert "not 2 m" in model["height"]
        written = json.loads((tmp_path / "maps" / f"{said[-1]['map']['name']}.model.json").read_text())
        assert written["note"] == model["note"] and written["walls_from"]["wall_top"] < 2.0 and written["walls"]


async def test_a_model_that_fails_leaves_the_map_current(tmp_path, room_scan):
    broken = tmp_path / "broken.py"
    broken.write_text("import sys\nprint('scan-to-model: no walls found', file=sys.stderr)\nsys.exit(1)\n")
    async with Rig(tmp_path, model_script=broken) as rig:
        rig.heard()
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[-1]["t"] == "done"
        await idle(rig)
        assert rig.scan.last["model"] == {"made": False, "why": "no walls found", "seconds": rig.scan.last["model"]["seconds"]}
        assert rig.scan.current.version == 1 and rig.scan.state == "idle"


async def test_a_script_that_hangs_is_stopped(tmp_path, room_scan):
    hang = tmp_path / "hang.py"
    hang.write_text("import time\ntime.sleep(60)\n")
    async with Rig(tmp_path, job_s=0.5) as rig:
        rig.scan.script = hang
        rig.heard()
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[-1]["t"] == "failed" and "more than" in said[-1]["why"]
        assert not rig.scan.busy


# --- the routes ---------------------------------------------------------------------------

BASE = "http://127.0.0.1:8000"


def make_app(scan):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=scan.phone if scan else None)
    ps.mount(app, app.state.panel, scan)
    return app


def test_the_routes_without_phone_scan():
    with TestClient(make_app(None), base_url=BASE) as client:
        assert client.get("/api/scan").json() == {"scan": None}
        assert client.get("/api/scan/map/cells").status_code == 404


def test_the_routes_have_the_guard(tmp_path):
    rig = Rig(tmp_path)
    with TestClient(make_app(rig.scan), base_url=BASE) as client:
        assert client.get("/api/scan").json()["scan"]["state"] == "idle"
        for path in ("/api/scan", "/api/scan/map/cells", "/api/scan/map/image"):
            assert client.get(path, headers={"Origin": "http://evil.example"}).status_code == 403
        assert client.get("/api/scan/map/cells").status_code == 404  # no map yet


def test_the_current_map_is_served_with_its_cells(tmp_path, room_scan):
    rig = Rig(tmp_path)
    with TestClient(make_app(rig.scan), base_url=BASE) as client:
        rig.heard()
        said = client.portal.call(send, rig.port, header(room_scan), room_scan)
        assert said[-1]["t"] == "done", said
        facts = client.get("/api/scan").json()["scan"]["map"]
        assert facts["version"] == 1
        cells = client.get(facts["cells"]).content
        assert len(cells) == facts["width"] * facts["height"] and set(cells) <= {0, 1, 2}
        image = client.get(facts["image"])
        assert image.status_code == 200 and image.content[:8] == b"\x89PNG\r\n\x1a\n"



def test_the_panel_takes_the_new_map_and_then_its_model_with_no_restart(tmp_path, room_scan):
    """medbot started with no map. A scan comes: the panel's map, cloud, twin and walkable cells are the new map's,
    an open /ws/twin hears "map", and when the model is made it hears "model" and /api/map/model serves it."""
    rig = Rig(tmp_path)
    with TestClient(make_app(rig.scan), base_url=BASE) as client, client.websocket_connect("/ws/twin", headers={"Host": "127.0.0.1:8000"}) as ws:
        hello = ws.receive_json()
        assert hello["t"] == "hello" and hello["map"] == 0 and hello["model"] == 0
        assert client.get("/api/map").json() == {"map": None}
        rig.heard()
        said = client.portal.call(send, rig.port, header(room_scan), room_scan)
        assert said[-1]["t"] == "done", said
        name = said[-1]["map"]["name"]
        facts = client.get("/api/map").json()["map"]
        assert facts["name"] == name and facts["version"] == 1 and facts["model_rev"] == 1
        assert len(client.get("/api/map/cells").content) == facts["width"] * facts["height"]
        assert client.get("/api/map/cloud").json()["cloud"]["count"] > 0
        assert len(client.get("/api/twin/walkable").content) == facts["width"] * facts["height"]
        # The new twin stands on the new map and walks on it.
        state = client.get("/api/twin/state").json()
        goal = client.post("/api/twin/goto", json={"x": state["pose"]["x"] + 1.0, "y": state["pose"]["y"]}).json()
        assert goal["t"] in ("path", "rejected") and goal.get("reason") != "no_map"
        seen = []
        while not any(m["t"] == "map" for m in seen):
            seen.append(ws.receive_json())
        assert next(m for m in seen if m["t"] == "map") == {"t": "map", "version": 1, "model": 1}
        # The model comes after the map. Until then /api/map/model may say null; then it serves the new model.
        for _ in range(600):
            if client.get("/api/scan").json()["scan"]["state"] == "idle":
                break
            time.sleep(0.05)
        assert rig.scan.last["model"]["made"] is True, rig.scan.last
        while not any(m["t"] == "model" for m in seen):
            seen.append(ws.receive_json())
        assert next(m for m in seen if m["t"] == "model")["model"] == 2
        model = client.get("/api/map/model").json()["model"]
        assert model is not None and model["source"] == f"{name}.ply" and model["walls"]
        assert client.get("/api/map").json()["map"]["model_rev"] == 2
        # The mission log says so.
        kinds = [e["kind"] for e in client.get("/api/events?after=0&limit=200").json()["events"]]
        assert "map.changed" in kinds
        # A tab that opens now gets the new map in its hello.
        with client.websocket_connect("/ws/twin", headers={"Host": "127.0.0.1:8000"}) as late:
            first = late.receive_json()
            assert first["t"] == "hello" and first["map"] == 1 and first["model"] == 2


# --- the app's half of the wire (phone/MedbotPhone/Wire/ScanWire.swift) ---------------------

SCAN_SAMPLE = """
import Foundation
let session = UUID(uuidString: "3F2504E0-4F89-41D3-9A0C-0305E82C3301")!
print(String(decoding: ScanWire.header(session: session, bytes: 29_123_456), as: UTF8.self), terminator: "")
print(ScanWire.port(posePort: 47800), ScanWire.port(posePort: 65535))
for text in CommandLine.arguments.dropFirst() {
  switch ScanWire.answer(Data(text.utf8)) {
  case .go: print("go")
  case .refused(let why): print("refused", why)
  case .failed(let why): print("failed", why)
  case .received(let bytes, let points): print("received", bytes, points)
  case .done(let map): print("done", map.name, map.version, ScanWire.size(map), map.note ?? "-")
  case .filed(let id, let answers, let again): print("filed", id, answers, again)
  case nil: print("nil")
  }
}
"""


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS (the app's code uses Apple's Foundation)",
)
def test_the_apps_scan_wire_and_medbots_agree(tmp_path):
    main = tmp_path / "main.swift"
    main.write_text(SCAN_SAMPLE)
    binary = tmp_path / "scanwire"
    subprocess.run(["swiftc", "-swift-version", "6", "-o", str(binary), str(ROOT / "phone" / "MedbotPhone" / "Wire" / "ScanWire.swift"), str(main)],
                   check=True, capture_output=True, timeout=300)  # fmt: skip
    rig = ps.PhoneScan.__new__(ps.PhoneScan)  # only _header: no socket
    said = lambda msg: json.dumps({"v": 1} | msg, separators=(",", ":"))  # as phonescan._say writes it  # noqa: E731
    answers = [
        said({"t": "go"}),
        said({"t": "refused", "why": "busy: another scan\u001b[2J"}),
        said({"t": "received", "bytes": 100, "points": 8}),
        said({"t": "done", "map": {"name": "scan-1", "version": 3, "width_m": 14.53, "height_m": 12.2, "cloud": True, "file": "/x"}, "note": None}),
        said({"t": "done", "map": {"name": "scan-2", "version": 4, "width_m": 5, "height_m": 4}, "note": "not scanned in a saved place"}),
        said({"t": "failed", "why": "500 points is too few for a map"}),
        said({"t": "filed", "id": "iv_20261128T224512Z", "answers": 5, "again": True}),
        json.dumps({"v": 2, "t": "go"}),
        "not json",
    ]
    out = subprocess.run([str(binary), *answers], check=True, capture_output=True, text=True, timeout=30).stdout.splitlines()
    assert rig._header(out[0].encode()) == (29_123_456, SESSION.lower())  # medbot takes the app's header
    assert out[1] == "47801 65535"
    assert out[2:] == [
        "go",
        "refused busy: another scan[2J",  # no control characters on the screen
        "received 100 8",
        "done scan-1 3 14.5 × 12.2 m -",
        "done scan-2 4 5.0 × 4.0 m not scanned in a saved place",
        "failed 500 points is too few for a map",
        "filed iv_20261128T224512Z 5 true",
        "nil",
        "nil",
    ]


async def test_after_a_scan_a_real_walk_refuses_until_medbot_restarts_with_the_new_map(tmp_path, room_scan):
    """The phone's poses are in the new map's frame after a scan; the walk's floor is the --map one. Wired as __main__ wires it."""
    import numpy as np

    from medbot.nav.floor import FloorMap
    from medbot.nav.walk import RealWalk, WalkRules

    async with Rig(tmp_path) as rig:
        floor = FloorMap(np.ones((80, 120), dtype=bool), np.zeros((80, 120), dtype=bool), 0.05, (0.0, 0.0), "old")
        walk = RealWalk(None, floor, rig.phone, None, WalkRules(allowed=True), map_file=tmp_path / "maps" / "old.yaml")
        walk.map_now = lambda: rig.scan.current.file
        assert walk.why_off() is None
        rig.heard()
        said = await send(rig.port, header(room_scan), room_scan)
        assert said[-1]["t"] == "done", said
        new = tmp_path / "maps" / f"{said[-1]['map']['name']}.yaml"
        assert walk.why_off() == f"a new map came from the phone: restart medbot with --map {new}"
        await idle(rig)
