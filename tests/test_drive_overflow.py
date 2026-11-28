"""A stick value too large for a float is refused like any other bad value, not raised."""

import pytest

from medbot.drive import Driver
from test_drive import HOST, FakeCerber, link_to  # noqa: F401
from test_app_hardening import client  # noqa: F401  (the app with no MediaMTX)


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def test_a_huge_stick_is_a_value_error(cerber):
    d = Driver(link_to(cerber))
    me = object()
    d.take(me)
    with pytest.raises(ValueError):  # OverflowError before the fix
        d.command(me, 10**400, 0, 0)
    assert not d.moving


def test_the_drive_socket_rejects_a_huge_stick_and_stays_open(client):
    with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as ws:
        assert ws.receive_json()["t"] == "hello"
        ws.send_text('{"t": "cmd", "vx": 1' + "0" * 400 + ', "vy": 0, "yaw": 0}')
        assert ws.receive_json() == {"t": "rejected", "reason": "invalid"}
        ws.send_text('{"t": "ping"}')
        ws.send_text('{"t": "stop"}')  # the socket still works


def test_the_alignment_route_rejects_a_huge_number(monkeypatch):
    from medic_gateway import create_enrolled_app, medic_client

    from medbot.lite3 import FullStick, Lite3Link
    from medbot.phonepose import PhonePose, listen

    monkeypatch.setattr("medbot.video.SIGNALING", "http://127.0.0.1:9")
    app = create_enrolled_app(Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False), "rtsp://127.0.0.1:1/x", 8000, spawn_video=False,
                     phone=PhonePose(listen("127.0.0.1:0")))
    with medic_client(app, base_url="http://127.0.0.1:8000", control=True) as c:
        r = c.post("/api/pose/alignment", content='{"x": 1' + "0" * 400 + ', "y": 0, "heading": 0}', headers={**HOST, "content-type": "application/json"})
    assert r.status_code == 422  # a 500 (OverflowError) before the fix
