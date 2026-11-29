"""The floor map on the page: medbot --map, /api/map and the picture, behind the Host/Origin guard."""

import base64
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot.app import FLOOR, IN_THE_WAY, NOT_SEEN, create_app, load_map, map_cells
from medbot.lite3 import FullStick, Lite3Link

ROOT = Path(__file__).resolve().parents[1]


def png(width: int, height: int, value: int = 205) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = (b"\x00" + bytes([value]) * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


# The same 12 x 9 picture written by ffmpeg's PNG encoder five ways, so that the reader is
# checked against an encoder that is not ours: grey, RGB, RGB + alpha and grey + alpha,
# with the row filters none, sub, up, average and Paeth among them.
#   ffmpeg -f rawvideo -pix_fmt <fmt> -s 12x9 -i raw.bin -frames:v 1 -pred <pred> out.png
# Pixel (x, y) is VALUES[(x * 7 + y * 3) % 6]; with alpha, it is see-through where (x + y) % 5 == 0.
VALUES = [0, 254, 205, 100, 30, 220]
FFMPEG_PNGS = {
    "gray-paeth": "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAJCAAAAAAj05KIAAAACXBIWXMAAAAAAAAAAQCEeRdzAAAAIklEQVR4nGNk+Hd++q59KmCSJUVh35x/5yEkC5wFJKkrAwBNvUKu7zvAHgAAAABJRU5ErkJggg==",
    "rgb24-avg": "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAJCAIAAACJ2loDAAAACXBIWXMAAAAAAAAAAQCEeRdzAAAARUlEQVR4nGNkYGD49+/f+fPnp0+fvmvXrn379qmoqKCJMKekpOTm5qanpyckJLx///7BgwdAFWgizOfOncMlBxcZ3iYBAOkj1c5ycV42AAAAAElFTkSuQmCC",
    "rgba-sub": "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAJCAYAAAAGuM1UAAAACXBIWXMAAAAAAAAAAQCEeRdzAAAAc0lEQVR4nIWQ0Q0AIQxCyy6O5k7u4ocruJE9mtwZYtTzk0DhCeMbY3jv3UopVmu11hpSSk7dRAd1R87ZX5PRFGHQ5BIOHd9RsEAvgSaXcOigPo9qw3GGhGfDdYayRYP9zVC2lWE7Q9nWX9rOUDZtOM5QtgcLDe6C7TSQEwAAAABJRU5ErkJggg==",
    "ya8-up": "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAJCAQAAACssQXfAAAACXBIWXMAAAAAAAAAAQCEeRdzAAAAYElEQVR4nGXMMRHAMAxDUckEQiFDoYVTlyDpEAqlEAomELVnj9509rtP4OjFjQeLlw5ic8mGOhomNl0DsbnlsP8Ex2BXvOFMaqE4FW90NiW1GklqNZLUaiSp1UhSq5GkH2X6TexZgp98AAAAAElFTkSuQmCC",
    "gray-mixed": "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAJCAAAAAAj05KIAAAACXBIWXMAAAAAAAAAAQCEeRdzAAAAIklEQVR4nGNk+Hd++q59KmCSIUXuDsO/sxCSAc4CkVSVAQCUTzpu2D/3pgAAAABJRU5ErkJggg==",
}


def value(x: int, y: int) -> int:
    return VALUES[(x * 7 + y * 3) % 6]


def sort(v: int, occupied=0.65, free=0.196) -> int:
    p = (255 - v) / 255
    return IN_THE_WAY if p > occupied else FLOOR if p < free else NOT_SEEN


YAML = "image: room.png\nresolution: 0.05\norigin: [-1.5, 2.25, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n"


@pytest.fixture
def map_file(tmp_path):
    (tmp_path / "room.png").write_bytes(png(40, 30))
    (tmp_path / "room.yaml").write_text(YAML)
    return tmp_path / "room.yaml"


def app(map_file=None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file)


def test_no_map_and_the_page_is_as_before():
    with TestClient(app(), base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/map").json() == {"map": None}
        assert client.get("/api/map/image").status_code == 404
        assert client.get("/api/map/cells").status_code == 404
        page = client.get("/").text
        assert '<section class="map" id="map" hidden>' in page  # the map's place stays hidden until map.js has a map
        assert "/static/map.js" in page and "/static/app.js" in page
        assert client.get("/api/status").status_code == 200


def test_map_facts_cells_and_picture(map_file):
    with TestClient(app(map_file), base_url="http://127.0.0.1:8000") as client:
        m = client.get("/api/map").json()["map"]
        assert m == {
            "name": "room", "image": "/api/map/image", "cells": "/api/map/cells", "width": 40, "height": 30, "resolution": 0.05,
            "origin": [-1.5, 2.25, 0.0], "negate": 0, "occupied_thresh": 0.65, "free_thresh": 0.196,
            "version": 0, "model_rev": 0,  # the panel's map version and model revision: 0 until a scan from the phone
        }  # fmt: skip
        r = client.get(m["image"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert r.content == (map_file.parent / "room.png").read_bytes()
        assert r.headers["cross-origin-resource-policy"] == "same-origin"
        r = client.get(m["cells"])
        assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
        assert r.content == bytes([NOT_SEEN]) * (40 * 30)  # the fixture is all grey 205
        assert r.headers["cross-origin-resource-policy"] == "same-origin" and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("name", FFMPEG_PNGS)
def test_cells_from_pngs_another_encoder_wrote(name):
    width, height, cells = map_cells(base64.b64decode(FFMPEG_PNGS[name]), 0, 0.65, 0.196)
    assert (width, height) == (12, 9)
    see_through = name.startswith(("rgba", "ya8"))
    want = bytes(NOT_SEEN if see_through and (x + y) % 5 == 0 else sort(value(x, y)) for y in range(9) for x in range(12))
    assert cells == want
    assert {NOT_SEEN, FLOOR, IN_THE_WAY} == set(want)  # the picture has all three in it


def test_cells_follow_the_thresholds_negate_and_a_palette():
    # 205 is map_server's "unknown": p = 0.19608, a hair above free_thresh 0.196.
    assert map_cells(png(3, 1, 205), 0, 0.65, 0.196)[2] == bytes([NOT_SEEN]) * 3
    assert map_cells(png(3, 1, 205), 0, 0.65, 0.25)[2] == bytes([FLOOR]) * 3  # ROS 2's default free_thresh takes it as free
    assert map_cells(png(3, 1, 254), 0, 0.65, 0.196)[2] == bytes([FLOOR]) * 3
    assert map_cells(png(3, 1, 0), 0, 0.65, 0.196)[2] == bytes([IN_THE_WAY]) * 3
    assert map_cells(png(3, 1, 0), 1, 0.65, 0.196)[2] == bytes([FLOOR]) * 3  # negate: black is free

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    # A palette picture: entry 0 black, 1 white, 2 grey 205, 3 black but see-through.
    palette = bytes([0, 0, 0, 254, 254, 254, 205, 205, 205, 0, 0, 0])
    picture = (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 1, 8, 3, 0, 0, 0)) + chunk(b"PLTE", palette)
        + chunk(b"tRNS", bytes([255, 255, 255, 0])) + chunk(b"IDAT", zlib.compress(b"\x00" + bytes([0, 1, 2, 3]))) + chunk(b"IEND", b"")
    )  # fmt: skip
    assert map_cells(picture, 0, 0.65, 0.196) == (4, 1, bytes([IN_THE_WAY, FLOOR, NOT_SEEN, NOT_SEEN]))
    # What this reader does not take, it names.
    deep = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 16, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00")) + chunk(b"IEND", b"")
    with pytest.raises(ValueError, match="16-bit PNG"):
        map_cells(deep, 0, 0.65, 0.196)
    with pytest.raises(ValueError, match="damaged PNG"):
        short = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 2, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(4))) + chunk(b"IEND", b"")
        map_cells(short, 0, 0.65, 0.196)  # the header says two rows, the data has one


def test_map_is_behind_the_host_and_origin_guard(map_file):
    with TestClient(app(map_file), base_url="http://127.0.0.1:8000") as client:
        for path in ("/api/map", "/api/map/image", "/api/map/cells"):
            assert client.get(path, headers={"Origin": "https://evil.example"}).status_code == 403
            assert client.get(path, headers={"Host": "evil.example"}).status_code == 403  # DNS rebinding
            assert client.get(path, headers={"Origin": "http://localhost:8000"}).status_code == 200
        # Only the one picture is served: no path from the page reaches another file.
        assert client.get("/api/map/image/room.yaml").status_code == 404
        assert client.get("/static/room.png").status_code == 404


def test_load_map_reads_what_map_server_reads(tmp_path, map_file):
    m = load_map(map_file)
    assert m["file"] == (tmp_path / "room.png").resolve() and (m["width"], m["height"]) == (40, 30)
    # origin with no yaw, thresholds left out, the picture in a folder below the YAML file.
    (tmp_path / "pics").mkdir()
    (tmp_path / "pics" / "room.png").write_bytes((tmp_path / "room.png").read_bytes())
    (tmp_path / "m.yaml").write_text("image: pics/room.png\nresolution: 0.1\norigin: [1, 2]\n")
    m = load_map(tmp_path / "m.yaml")
    assert m["origin"] == [1.0, 2.0, 0.0] and m["occupied_thresh"] == 0.65 and m["free_thresh"] == 0.196 and m["negate"] == 0
    # Above the YAML's folder: refused (tests/test_mapfile_containment.py has the rest).
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "m.yaml").write_text("image: ../room.png\nresolution: 0.1\norigin: [1, 2]\n")
    with pytest.raises(ValueError, match="outside the map's folder"):
        load_map(tmp_path / "sub" / "m.yaml")


@pytest.mark.parametrize(
    "text,says",
    [
        ("image: room.png\nresolution: 0\norigin: [0, 0, 0]\n", "'resolution' must be more than 0"),
        ("image: room.png\norigin: [0, 0, 0]\n", "'resolution' must be a number"),
        ("image: room.png\nresolution: 0.05\norigin: 3\n", "'origin' must be [x, y, yaw]"),
        ("resolution: 0.05\norigin: [0, 0, 0]\n", "'image' must name the picture"),
        ("image: gone.png\nresolution: 0.05\norigin: [0, 0, 0]\n", "cannot read the picture"),
        ("image: map.pgm\nresolution: 0.05\norigin: [0, 0, 0]\n", "is not a PNG"),
        ("- just\n- a list\n", "not a map_server YAML file"),
        ("image: [unclosed\n", "cannot read the map file"),
    ],
)
def test_load_map_says_what_is_wrong(tmp_path, text, says):
    (tmp_path / "room.png").write_bytes(png(4, 4))
    (tmp_path / "map.pgm").write_bytes(b"P5\n4 4\n255\n" + bytes(16))
    (tmp_path / "bad.yaml").write_text(text)
    with pytest.raises(ValueError) as e:
        load_map(tmp_path / "bad.yaml")
    assert says in str(e.value)


def test_medbot_refuses_to_start_with_a_bad_map(tmp_path):
    r = subprocess.run([sys.executable, "-m", "medbot", "--direct-insecure", "--map", str(tmp_path / "none.yaml")], capture_output=True, text=True, timeout=30, cwd=ROOT)
    assert r.returncode == 2 and "cannot read the map file" in r.stderr


def test_scan_to_map_output_loads(tmp_path):
    """The script's map is one medbot takes: the two halves of the work fit."""
    import importlib.util

    import room as R

    spec = importlib.util.spec_from_file_location("scan_to_map_for_page", ROOT / "scripts" / "scan-to-map.py")
    s2m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = s2m
    spec.loader.exec_module(s2m)
    fm = s2m.build_map(R.as_phone_scan(R.make_room(density=1500)))
    _, yml = s2m.write_map(fm, tmp_path / "room")
    with TestClient(app(yml), base_url="http://127.0.0.1:8000") as client:
        m = client.get("/api/map").json()["map"]
        assert (m["width"], m["height"]) == fm.grid.shape[::-1]
        assert m["resolution"] == fm.resolution and m["origin"] == pytest.approx(list(fm.origin))
        assert client.get("/api/map/image").content == s2m.png_bytes(fm.grid)
        # Each cell reaches the page as the script meant it.
        meant = {s2m.OCCUPIED: IN_THE_WAY, s2m.FREE: FLOOR, s2m.UNKNOWN: NOT_SEEN}
        assert client.get("/api/map/cells").content == bytes(meant[v] for v in fm.grid.ravel().tolist())


def test_the_map_picture_route_sends_only_the_map_png(map_file, tmp_path):
    # The route reads the picture again on each request: a file swapped after the start is not sent (Aikido 1241633922).
    picture = tmp_path / "room.png"
    secret = tmp_path / "secret.txt"
    secret.write_text("not for the page")
    with TestClient(app(map_file), base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/map/image").content == png(40, 30)
        picture.unlink()
        picture.symlink_to(secret)  # a link to another file
        r = client.get("/api/map/image")
        assert r.status_code == 404 and b"not for the page" not in r.content
        picture.unlink()
        picture.write_bytes(b"not a png at all")  # other bytes under the same name
        r = client.get("/api/map/image")
        assert r.status_code == 404 and b"not a png" not in r.content
