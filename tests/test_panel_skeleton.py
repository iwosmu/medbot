"""The panel's skeleton: /panel, the point cloud beside the map, the stubs, behind the Host/Origin guard."""

import ast
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.panel import MAX_POINTS, PanelContext, load_cloud

from test_map_page import YAML, png

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "medbot" / "static"
BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}  # the test client's sockets do not take it from BASE

# Every address the panel added, with how it answers a page it trusts.
READS = {
    "/panel": 200, "/api/map/cloud": 200, "/api/map/points": 200,
    "/api/incident-types": 200, "/api/incidents": 200, "/api/events": 200, "/api/wifi": 200,
    "/api/twin/state": 200, "/api/twin/walkable": 200, "/api/events/export": 200,
}  # fmt: skip
CHANGES = [
    ("POST", "/api/twin/goto"), ("POST", "/api/twin/stop"), ("POST", "/api/twin/teleport"),
    ("POST", "/api/incidents"), ("PATCH", "/api/incidents/k3f9"), ("DELETE", "/api/incidents/k3f9"),
]  # fmt: skip


def app(map_file=None, **more):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file, **more)


@pytest.fixture
def map_file(tmp_path):
    (tmp_path / "room.png").write_bytes(png(40, 30))
    (tmp_path / "room.yaml").write_text(YAML)
    return tmp_path / "room.yaml"


def write_cloud(map_file: Path, **changed) -> tuple[dict, bytes]:
    """A cloud of 5 points beside the map, as scripts/scan-to-map.py --cloud writes one: its facts and its bytes.

    'changed' goes into the facts only: the points file keeps its 5 points.
    """
    count = 5
    xyz = b"".join(struct.pack("<3H", 13 * i, 7 * i, 65535 - i) for i in range(count))
    rgb = b"".join(bytes([i % 256, 2 * i % 256, 255 - i % 256]) for i in range(count))
    facts = {
        "schema": "medbot.cloud/1", "points": "room.points.bin", "count": count,
        "min": [-1.5, 2.25, -0.2], "max": [0.5, 3.75, 2.4], "voxel": 0.03, "ceiling_z": 2.2,
        "ranges": {"coarse": 2, "medium": 3, "below_ceiling": 4}, "source": "room.ply",
    } | changed  # fmt: skip
    (map_file.parent / "room.points.bin").write_bytes(xyz + rgb)
    (map_file.parent / "room.cloud.json").write_text(json.dumps(facts))
    return facts, xyz + rgb


def test_the_panel_page_and_all_it_names():
    with TestClient(app(), base_url=BASE) as client:
        r = client.get("/panel")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        page = r.text
        assert '<aside id="menu"></aside>' in page and '<main id="stage"><div id="scene"></div></main>' in page
        assert '<script type="module" src="/static/panel/main.js">' in page
        # Nothing comes from the network: every address in the page is on this server, and is there.
        named = re.findall(r'(?:href|src)="([^"]+)"', page)
        assert named and all(n.startswith("/static/") or n == "data:," for n in named)
        imports = json.loads(re.search(r'<script type="importmap">(.*?)</script>', page, re.S).group(1))["imports"]
        assert set(imports) == {"three", "three/addons/"}
        for address in [n for n in named if n != "data:,"] + [imports["three"], imports["three/addons/"] + "controls/OrbitControls.js"]:
            assert client.get(address).status_code == 200, address
        assert "http://" not in page and "https://" not in page
        # The teleop page is as it was.
        assert "/static/app.js" in client.get("/").text


def test_no_cloud_without_the_files(map_file):
    for with_map in (None, map_file):
        with TestClient(app(with_map), base_url=BASE) as client:
            assert client.get("/api/map/cloud").json() == {"cloud": None}
            assert client.get("/api/map/points").status_code == 404


def test_the_cloud_beside_the_map(map_file):
    facts, points = write_cloud(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        r = client.get("/api/map/cloud")
        assert r.json() == {"cloud": facts | {"points": "/api/map/points"}}
        assert r.headers["cache-control"] == "no-store" and r.headers["cross-origin-resource-policy"] == "same-origin"
        r = client.get("/api/map/points")
        assert r.status_code == 200 and r.content == points and len(points) == 5 * 9
        assert r.headers["content-type"] == "application/octet-stream" and "content-encoding" not in r.headers
        assert r.headers["cache-control"] == "no-store" and r.headers["cross-origin-resource-policy"] == "same-origin"
        # Only the one file is served: no path from the page reaches another.
        assert client.get("/api/map/points/room.yaml").status_code == 404
        assert client.get("/static/room.points.bin").status_code == 404


def test_a_cloud_in_another_folder_and_an_empty_one(tmp_path, map_file):
    (tmp_path / "sub").mkdir()
    write_cloud(map_file, count=0, points="sub/p.bin", ranges={"coarse": 0, "medium": 0, "below_ceiling": 0})
    (tmp_path / "sub" / "p.bin").write_bytes(b"")  # no points: 0 bytes
    cloud = load_cloud(map_file)
    assert cloud["file"] == (tmp_path / "sub" / "p.bin").resolve() and cloud["count"] == 0
    # A map named otherwise looks for its own cloud, not for this one.
    (tmp_path / "hall.yaml").write_text(YAML)
    assert load_cloud(tmp_path / "hall.yaml") is None


@pytest.mark.parametrize(
    "changed,says",
    [
        ({"schema": "medbot.cloud/2"}, "'schema' must be \"medbot.cloud/1\""),
        ({"count": MAX_POINTS + 1}, "'count' must be a whole number from 0 to 2,000,000"),
        ({"count": 5.0}, "'count' must be a whole number"),
        ({"count": 6}, "room.points.bin has 45 bytes; 6 points take 54"),
        ({"points": "gone.bin"}, "cannot read the points file"),
        ({"points": 3}, "'points' must name the points file"),
        ({"min": [0, 0]}, "'min' must be [x, y, z]"),
        ({"max": [0.5, 3.75, "high"]}, "'max' must be [x, y, z]"),
        ({"min": [1, 2.25, -0.2]}, "'min' must not be above 'max'"),
        ({"ranges": {"coarse": 4, "medium": 3, "below_ceiling": 4}}, "'ranges' must be coarse <= medium <= below_ceiling <= count"),
        ({"ranges": {"coarse": 2, "medium": 3, "below_ceiling": 6}}, "'ranges' must be"),
        ({"ranges": {"coarse": 2}}, "'ranges' must be"),
    ],
)
def test_a_wrong_cloud_says_what_is_wrong(map_file, changed, says):
    write_cloud(map_file, **changed)
    with pytest.raises(ValueError) as e:
        load_cloud(map_file)
    assert says in str(e.value) and "room.cloud.json" in str(e.value)
    with pytest.raises(ValueError):
        app(map_file)  # and no app is made with it


def test_a_cloud_file_that_is_not_json(map_file):
    (map_file.parent / "room.cloud.json").write_text("{not json")
    with pytest.raises(ValueError, match="cannot read the cloud file"):
        load_cloud(map_file)
    (map_file.parent / "room.cloud.json").write_text("[1, 2]")
    with pytest.raises(ValueError, match="'schema' must be"):
        load_cloud(map_file)


def test_medbot_refuses_to_start_with_a_wrong_cloud(map_file, tmp_path):
    write_cloud(map_file, count=6)  # the facts say 6 points, the file has 5
    # Should the check ever miss, what starts here speaks to this laptop only, on a port of its own.
    harmless = ["--host", "127.0.0.1", "--no-auto-mode", "--no-video", "--port", "18473"]
    cmd = [sys.executable, "-m", "medbot", "--direct-insecure", "--map", str(map_file), "--data-dir", str(tmp_path / "missions"), *harmless]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=ROOT)
    assert r.returncode == 2 and "room.points.bin has 45 bytes; 6 points take 54" in r.stderr


def test_every_panel_route_is_behind_the_host_and_origin_guard(map_file):
    write_cloud(map_file)
    with TestClient(app(map_file), base_url=BASE) as client:
        for method, path in [("GET", p) for p in READS] + CHANGES:
            assert client.request(method, path, headers={"Origin": "https://evil.example"}).status_code == 403, path
            assert client.request(method, path, headers={"Host": "evil.example"}).status_code == 403, path  # DNS rebinding
        for path, status in READS.items():
            assert client.get(path, headers={"Origin": "http://localhost:8000"}).status_code == status, path
        for wrong in ({**HOST, "Origin": "https://evil.example"}, {"Host": "evil.example"}):
            with client.websocket_connect("/ws/twin", headers=wrong) as ws:
                with pytest.raises(WebSocketDisconnect) as e:
                    ws.receive_json()
                assert e.value.code == 4403


def test_the_stubs_answer_as_the_contract_says():
    with TestClient(app(), base_url=BASE) as client:
        types = client.get("/api/incident-types").json()
        assert [t["type"] for t in types] == ["fire", "casualty", "hazard", "blocked", "access_point", "note", "sim_person"]
        assert [t["label"] for t in types] == ["Fire", "Injured person", "Hazard", "Blocked path", "Access point", "Note", "Person (simulation)"]
        assert all(set(t) == {"type", "label", "plural"} for t in types)
        assert client.get("/api/incidents").json() == {"incidents": []}
        assert client.get("/api/wifi").json() == {"wifi": None}
        # Nothing answers 501 any more: the twin is in tests/test_twin_api.py, the incidents in tests/test_incidents_api.py.
        with client.websocket_connect("/ws/twin", headers={**HOST, "Origin": "http://localhost:8000"}) as ws:
            hello = ws.receive_json()
            assert hello["t"] == "hello" and hello["v"] == 1 and hello["robot"]["radius"] == 0.4 and hello["scale"] == 1


def test_the_context_and_its_startup_and_shutdown(tmp_path, map_file):
    made = app(map_file, data_dir=tmp_path / "missions")
    ctx = made.state.panel
    assert isinstance(ctx, PanelContext) and ctx.data_dir == tmp_path / "missions" and ctx.map_file == map_file
    assert ctx.floor_map["width"] == 40 and ctx.emit("twin.goto", {}) is None and ctx.access_point() is None
    ran = []

    async def begin():
        ran.append("begin")

    async def end():
        ran.append("end")

    ctx.startup.append(begin)
    ctx.shutdown.append(end)
    with TestClient(made, base_url=BASE) as client:
        assert ran == ["begin"] and client.get("/panel").status_code == 200
    assert ran == ["begin", "end"]
    # With no data_dir (a test, a script) nothing lands in the real mission log.
    scratch = app().state.panel
    assert scratch.floor_map is None and scratch.map_file is None
    assert scratch.data_dir.is_dir() and Path.home() / "medbot-data" not in scratch.data_dir.parents


def test_the_pages_files_are_checked_on_each_load():
    """A pull changes many modules at once: the browser must not mix kept ones with new ones."""
    with TestClient(app(), base_url=BASE) as client:
        first = client.get("/static/panel/main.js")
        assert first.status_code == 200 and first.headers["cache-control"] == "no-cache"
        again = client.get("/static/panel/main.js", headers={"If-None-Match": first.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"


def test_the_vendored_three_needs_nothing_from_outside():
    """Every import in the vendor folder is 'three' (the page's import map) or a file in that folder."""
    three = STATIC / "vendor" / "three"
    files = sorted(three.rglob("*.js"))
    assert [f.relative_to(three).as_posix() for f in files] == ["addons/controls/OrbitControls.js", "addons/renderers/CSS2DRenderer.js", "three.core.js", "three.module.js"]
    for f in files:
        code = re.sub(r"/\*.*?\*/", "", f.read_text(), flags=re.S)  # the examples in the comments import too
        for name in re.findall(r"""^\s*(?:import|export)\b[^;'"]*?\bfrom\s*['"]([^'"]+)['"]""", code, re.M) + re.findall(r"""\bimport\(\s*['"]([^'"]+)['"]""", code):
            assert name == "three" or (name.startswith(".") and (f.parent / name).is_file()), f"{f.name} imports {name}"
    assert "'./three.core.js'" in (three / "three.module.js").read_text()
    assert (three / "LICENSE").is_file() and "0.187.0" in (three / "README.md").read_text()


def test_the_panel_is_a_viewer_and_cannot_move_the_robot():
    """No send code in the panel's packages, and the page never opens the drive socket.

    One file of the page may: record-drive.js, the Focus view's drive bar and the plain panel's drive keys, which
    the operator asked for. test_panel_safety.py holds that it does so only while the Focus view is up or at a drive
    key, never by loading the page (docs/panel/CONTRACTS.md)."""
    for package in ("panel", "twin", "incidents"):
        for f in (ROOT / "src" / "medbot" / package).rglob("*.py"):
            for node in ast.walk(ast.parse(f.read_text())):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):  # "from ..drive import x" and "from .. import drive" alike
                    names = [node.module or ""] + [f"{node.module or ''}.{a.name}" for a in node.names]
                else:
                    continue
                assert not any(part in ("drive", "lite3") for name in names for part in name.split(".")), f"{f}: line {node.lineno}"
    for f in (STATIC / "panel").rglob("*.js"):
        code = "\n".join(line for line in f.read_text().splitlines() if not line.lstrip().startswith("//"))
        drive_bar = f.name == "record-drive.js"
        for never in ("/ws/drive", "/api/stand-sit", "/api/stop", "http://", "https://"):  # the robot's addresses, and the network
            if drive_bar and never.startswith("/"):
                continue
            assert never not in code, f"{f} has {never}"
