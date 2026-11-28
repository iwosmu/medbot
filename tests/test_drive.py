"""The dead-man, one driver, and stops, against a real UDP socket on loopback."""

import asyncio
import json
import socket
import struct
import time

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.fleet_events import FleetRecorder
from medbot.drive import Driver, Moving, TooSoon
from medbot.lite3 import FullStick, Lite3Link


class FakeCerber:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]

    def drain(self) -> list[tuple]:
        out = []
        while True:
            try:
                d = self.sock.recv(64)
            except TimeoutError:
                return out
            out.append(struct.unpack("<iiid", d)[::3] if len(d) == 20 else ("simple", struct.unpack("<III", d)[0]))


# The WebSocket test client does not take the host from base_url.
HOST = {"host": "127.0.0.1:8000"}


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def link_to(c: FakeCerber) -> Lite3Link:
    return Lite3Link("127.0.0.1", c.port, FullStick(0.3, 0.15, 0.5), auto_mode=False)


async def test_deadman_stops_the_robot(cerber):
    d = Driver(link_to(cerber), deadman_s=0.15, tick_s=0.02)
    d.start()
    me = object()
    assert d.take(me)
    d.command(me, 1, 0, 0)
    assert d.moving
    await asyncio.sleep(0.3)  # no more commands
    assert not d.moving
    got = cerber.drain()
    assert got[:3] == [(320, 0.3), (325, 0.0), (321, -0.0)]
    assert got[3:] == [(320, 0.0), (325, 0.0), (321, -0.0)] * 3
    await d.close()


async def test_one_driver_and_stand_sit_refused_while_walking(cerber):
    d = Driver(link_to(cerber))
    a, b = object(), object()
    assert d.take(a) and not d.take(b)
    assert not d.command(b, 1, 0, 0)  # not the driver: nothing sent
    d.command(a, 1, 0, 0)
    with pytest.raises(Moving):
        d.stand_sit()
    d.leave(a)  # leaving stops the robot
    assert not d.moving and d.take(b)
    await d.close()


async def test_stand_sit_is_sent_once_per_pause(cerber):
    d = Driver(link_to(cerber))
    assert d.stand_sit()
    with pytest.raises(TooSoon):
        d.stand_sit()  # a double click must not undo the first toggle
    assert cerber.drain() == [("simple", 0x21010202)]
    await d.close()


async def test_bad_numbers_are_refused(cerber):
    d = Driver(link_to(cerber))
    me = object()
    d.take(me)
    for bad in (float("nan"), float("inf"), "1", True, None):
        with pytest.raises(ValueError):
            d.command(me, bad, 0, 0)
    assert cerber.drain() == []
    d.command(me, 5, 0, 0)  # clipped to full stick
    assert cerber.drain()[0] == (320, 0.3)


def test_socket_close_stops_and_second_tab_is_refused(cerber, enrolled_medic, tmp_path):
    app = create_app(link_to(cerber), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False,
                     auth=enrolled_medic.auth, recorder=FleetRecorder(tmp_path / "events.sqlite"))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        enrolled_medic.login(client)
        enrolled_medic.connect(client, "cerber")
        with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "hello"
            with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as other:
                with pytest.raises(Exception):
                    other.receive_json()  # closed with 4409
            ws.send_text(json.dumps({"t": "cmd", "vx": 0, "vy": 0, "yaw": 1}))
            ws.send_text(json.dumps({"t": "ping"}))
            time.sleep(0.05)
            assert app.state.driver.moving
        time.sleep(0.1)
        assert not app.state.driver.moving
        got = cerber.drain()
        assert got[2] == (321, -0.5)
        assert got[-3:] == [(320, 0.0), (325, 0.0), (321, -0.0)]


def test_foreign_origin_cannot_drive(cerber, enrolled_medic, tmp_path):
    app = create_app(link_to(cerber), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False,
                     auth=enrolled_medic.auth, recorder=FleetRecorder(tmp_path / "events.sqlite"))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        enrolled_medic.login(client)
        enrolled_medic.connect(client, "cerber")
        assert client.post("/api/stand-sit", headers={"Origin": "https://evil.example"}).status_code == 403
        r = client.post("/api/stop", headers={"Host": "rebind.example:8000"})
        assert r.status_code == 403
        with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers={**HOST, "Origin": "https://evil.example"}) as ws:
            with pytest.raises(Exception):
                ws.receive_json()
        assert cerber.drain() == []
        assert client.post("/api/stop").json()["sent"] is True
