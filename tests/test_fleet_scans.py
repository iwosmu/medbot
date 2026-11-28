"""Site-scoped scan assets are available to signed-in fleet browsers."""

from fastapi.testclient import TestClient
from medic_gateway import create_enrolled_app
from test_map_page import YAML, png
from test_panel_mesh import write_mesh
from test_panel_model import write_model
from test_panel_skeleton import write_cloud

from medbot.fleet_sites import SimulatedLink


def write_floor(folder, width):
    folder.mkdir(parents=True)
    (folder / "room.png").write_bytes(png(width, 3, value=255))
    path = folder / "space.yaml"
    path.write_text(YAML)
    return path


def app(maps_dir, map_file=None):
    return create_enrolled_app(
        SimulatedLink(),
        "rtsp://127.0.0.1:1/x",
        8000,
        spawn_video=False,
        maps_dir=maps_dir,
        map_file=map_file,
    )


def test_scan_manifest_and_assets_use_fleet_sign_in(tmp_path):
    space = write_floor(tmp_path / "reference", 7)
    # The existing cloud fixture always names its metadata room.cloud.json.
    facts, points = write_cloud(space, source=str(tmp_path / "recording.ply"))
    (space.parent / "room.cloud.json").rename(space.with_suffix(".cloud.json"))
    _, glb = write_mesh(space)
    model = write_model(space)
    gateway = app(tmp_path)
    with TestClient(gateway, base_url="http://127.0.0.1:8000") as client:
        base = "/api/fleet/cerber-02/scan"
        for tail in ("", "/cells", "/points", "/mesh.glb"):
            assert client.get(base + tail).status_code == 401
        gateway.state.test_medic.login(client)
        assert client.get("/api/auth/status").json()["robot_id"] is None
        response = client.get(base)
        assert response.status_code == 200
        assert str(tmp_path) not in response.text
        manifest = response.json()
        assert manifest["reference"] is True
        assert manifest["map"]["cells"] == base + "/cells"
        assert manifest["cloud"] == facts | {
            "source": "recording.ply",
            "points": base + "/points",
        }
        assert manifest["model"] == model
        assert manifest["mesh"]["mesh"] == base + "/mesh.glb"
        for path, data, media_type in (
            (manifest["map"]["cells"], bytes([1]) * 21, "application/octet-stream"),
            (manifest["cloud"]["points"], points, "application/octet-stream"),
            (manifest["mesh"]["mesh"], glb, "model/gltf-binary"),
        ):
            binary = client.get(path)
            assert binary.content == data
            assert binary.headers["content-type"] == media_type
            assert binary.headers["cache-control"] == "no-store"
            assert binary.headers["cross-origin-resource-policy"] == "same-origin"
            assert (
                client.get(
                    path, headers={"Origin": "https://elsewhere.example"}
                ).status_code
                == 403
            )
        assert client.post("/api/fleet/cerber-02/stop").status_code == 403


def test_site_override_station_precedence_and_shared_reference(tmp_path):
    shared = write_floor(tmp_path / "reference", 2)
    write_model(shared)
    write_floor(tmp_path / "cerber", 3)
    write_floor(tmp_path / "cerber-02", 5)
    station = write_floor(tmp_path / "station", 7)
    for native, primary_width in ((None, 3), (station, 7)):
        gateway = app(tmp_path, map_file=native)
        with TestClient(gateway, base_url="http://127.0.0.1:8000") as client:
            gateway.state.test_medic.login(client)
            for site, width, reference in (
                ("cerber", primary_width, False),
                ("cerber-02", 5, False),
                ("cerber-03", 2, True),
            ):
                base = f"/api/fleet/{site}/scan"
                manifest = client.get(base).json()
                assert manifest["reference"] is reference
                assert manifest["map"]["width"] == width
                assert manifest["map"]["cells"] == base + "/cells"
                assert len(client.get(base + "/cells").content) == width * 3
                assert (manifest["model"] is not None) is reference
                assert manifest["cloud"] is manifest["mesh"] is None
                assert client.get(base + "/points").status_code == 404
                assert client.get(base + "/mesh.glb").status_code == 404


def test_no_scan_and_unknown_site(tmp_path):
    gateway = app(tmp_path)
    with TestClient(gateway, base_url="http://127.0.0.1:8000") as client:
        gateway.state.test_medic.login(client)
        empty = client.get("/api/fleet/cerber/scan")
        assert empty.status_code == 200
        assert empty.json() == {
            "map": None,
            "cloud": None,
            "model": None,
            "mesh": None,
            "reference": False,
        }
        for path in (
            "/api/fleet/cerber/scan/cells",
            "/api/fleet/cerber/scan/space.yaml",
            "/api/fleet/unknown/scan",
            "/api/fleet/unknown/scan/points",
        ):
            assert client.get(path).status_code == 404
