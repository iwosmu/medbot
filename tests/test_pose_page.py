"""The phone's position on the page: medbot --phone-pose, /api/pose and the alignment, behind the Host/Origin guard."""

import json
import math
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot import phonepose as pp
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

ROOT = Path(__file__).resolve().parents[1]
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
OTHER = "9B2C4F1A-0000-4000-8000-000000000001"
BASE = "http://127.0.0.1:8000"


def datagram(seq=0, p=(0, 1.4, 0), q=(0, 0, 0, 1), **more) -> bytes:
    message = {"v": 1, "t": "pose", "seq": seq, "session": SESSION, "ts": 1.0, "wall": 2.0, "p": list(p), "q": list(q), "track": "normal", "map": "none"}
    return json.dumps(message | more).encode()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def app(phone=None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=phone)


@pytest.fixture
def phone():
    return pp.PhonePose(pp.listen("127.0.0.1:0"), clock=Clock())


def test_without_the_option_the_page_is_as_before():
    with TestClient(app(), base_url=BASE) as client:
        assert client.get("/api/pose").json() == {"phone": None}
        assert client.post("/api/pose/alignment", json={"x": 0, "y": 0, "heading": 0}).status_code == 404
        assert client.delete("/api/pose/alignment").status_code == 404
        page = client.get("/").text
        # What the position adds to the page stays hidden until map.js hears that medbot listens.
        for hidden in ('id="map-marks" preserveAspectRatio="none" aria-hidden="true" hidden>', 'id="pose-marker" viewBox="0 0 28 28" aria-hidden="true" hidden>',
                       '<div class="where" id="pose" hidden>', '<span id="pose-key" hidden>'):  # fmt: skip
            assert hidden in page
        assert '<section class="map" id="map" hidden>' in page


def test_a_pose_sent_over_udp_reaches_the_route(phone):
    """The real path: a datagram to the socket medbot bound, as the phone sends it."""
    port = phone.sock.getsockname()[1]
    with TestClient(app(phone), base_url=BASE) as client:
        s = client.get("/api/pose").json()["phone"]
        assert s["state"] == "waiting" and s["listening"] == f"127.0.0.1:{port}" and s["pose"] is None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(b"junk", ("127.0.0.1", port))
            sender.sendto(json.dumps({"v": 1, "t": "hello", "session": SESSION, "device": "iPhone17,2", "app": "0.1.0", "rate": 30, "mount": "landscape_right"}).encode(), ("127.0.0.1", port))
            for seq in (0, 1, 3):
                sender.sendto(datagram(seq, p=(0, 1.4, -0.5 * seq), front=2.5), ("127.0.0.1", port))
            for _ in range(200):
                s = client.get("/api/pose").json()["phone"]
                if s["seq"] == 3:
                    break
                time.sleep(0.01)
            sender.setblocking(False)
            with pytest.raises(BlockingIOError):
                sender.recv(1)  # it only listens
        assert s["state"] == "ok" and s["age"] == 0 and s["track"] == "normal" and s["front"] == 2.5
        assert (s["lost"], s["refused"], s["device"], s["sender"], s["session"]) == (1, 1, "iPhone17,2", "127.0.0.1", SESSION.lower())
        assert s["floor"] == pytest.approx({"x": 0, "y": 1.5, "heading": math.pi / 2})
        assert s["aligned"] is False and s["pose"] is None and s["alignment"] is None


def test_the_phone_is_here_then_the_dot_follows_the_walk(phone):
    feed = lambda *a, **k: phone.tracker.feed(datagram(*a, **k), phone.clock())  # noqa: E731
    with TestClient(app(phone), base_url=BASE) as client:
        feed(0, p=(1.0, 1.4, -2.0))
        # The operator: the phone is at map (4, -3), looking down the picture (-y).
        r = client.post("/api/pose/alignment", json={"x": 4.0, "y": -3.0, "heading": -math.pi / 2, "session": SESSION.lower()})
        assert r.status_code == 200
        s = r.json()["phone"]
        assert s["aligned"] is True and s["pose"] == pytest.approx({"x": 4.0, "y": -3.0, "heading": -math.pi / 2})
        feed(1, p=(1.0, 1.4, -3.5))  # 1.5 m forward
        assert client.get("/api/pose").json()["phone"]["pose"] == pytest.approx({"x": 4.0, "y": -4.5, "heading": -math.pi / 2})
        s2 = math.sqrt(0.5)
        feed(2, p=(1.0, 1.4, -3.5), q=(0, s2, 0, s2))  # a left turn: from down the picture to its right (+x)
        assert client.get("/api/pose").json()["phone"]["pose"]["heading"] == pytest.approx(0.0)
        # The stream stops: the last place stays, marked old.
        phone.clock.now += 4
        s = client.get("/api/pose").json()["phone"]
        assert s["state"] == "stale" and s["age"] == pytest.approx(4) and s["pose"]["y"] == pytest.approx(-4.5)
        r = client.post("/api/pose/alignment", json={"x": 0, "y": 0, "heading": 0, "session": SESSION.lower()})
        assert r.status_code == 409 and "No position from the phone for 4 s" in r.json()["detail"]
        # A new session: the page must ask again.
        feed(0, session=OTHER)
        s = client.get("/api/pose").json()["phone"]
        assert s["state"] == "ok" and s["aligned"] is False and s["pose"] is None
        r = client.post("/api/pose/alignment", json={"x": 0, "y": 0, "heading": 0, "session": SESSION.lower()})
        assert r.status_code == 409 and "new session" in r.json()["detail"]
        assert client.post("/api/pose/alignment", json={"x": 0, "y": 0, "heading": 0, "session": OTHER.lower()}).status_code == 200
        # Clearing it.
        s = client.delete("/api/pose/alignment").json()["phone"]
        assert s["aligned"] is False and s["pose"] is None and s["floor"] is not None


def test_a_bad_alignment_is_refused(phone):
    with TestClient(app(phone), base_url=BASE) as client:
        phone.tracker.feed(datagram(0), phone.clock())
        for body in ({"x": 0, "y": 0}, {"x": "0", "y": 0, "heading": 0}, {"x": True, "y": 0, "heading": 0}, {"x": 0, "y": 0, "heading": 0, "session": 5}, [1, 2, 3]):
            assert client.post("/api/pose/alignment", json=body).status_code == 422
        assert client.post("/api/pose/alignment", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 422
        assert client.post("/api/pose/alignment", content=b'{"x": NaN, "y": 0, "heading": 0}', headers={"Content-Type": "application/json"}).status_code == 422
        assert phone.tracker.alignment is None


def test_the_pose_routes_are_behind_the_host_and_origin_guard(phone):
    with TestClient(app(phone), base_url=BASE) as client:
        phone.tracker.feed(datagram(0), phone.clock())
        body = {"x": 1.0, "y": 1.0, "heading": 0.0}
        for bad in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}):  # another page in this browser; DNS rebinding
            assert client.get("/api/pose", headers=bad).status_code == 403
            assert client.post("/api/pose/alignment", json=body, headers=bad).status_code == 403
            assert client.delete("/api/pose/alignment", headers=bad).status_code == 403
        assert phone.tracker.alignment is None
        assert client.post("/api/pose/alignment", json=body, headers={"Origin": "http://localhost:8000"}).status_code == 200
        assert phone.tracker.alignment is not None


def test_medbot_refuses_to_start_when_the_port_is_taken():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
        taken.bind(("127.0.0.1", 0))
        spec = "127.0.0.1:%d" % taken.getsockname()[1]
        r = subprocess.run([sys.executable, "-m", "medbot", "--host", "127.0.0.1", "--phone-pose", spec], capture_output=True, text=True, timeout=30, cwd=ROOT)
    assert r.returncode == 2 and f"cannot listen on UDP {spec}" in r.stderr
