"""The web server against other pages in the browser and oversized requests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

HOST = {"host": "127.0.0.1:8000"}


@pytest.fixture
def client(monkeypatch):
    # Nothing may reach a real MediaMTX: port 9 refuses.
    monkeypatch.setattr("medbot.video.WHEP", "http://127.0.0.1:9/cam/whep")
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
    with TestClient(create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False), base_url="http://127.0.0.1:8000") as c:
        yield c


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_a_session_id_with_a_newline_is_refused(client, method):
    r = client.request(method, "/whep/abc%0A", headers=HOST)
    assert r.status_code == 404  # before the fix "abc\n" passed the check and went on to MediaMTX


def test_a_stop_goes_out_whatever_its_body(client):
    r = client.post("/api/stop", content=b"x" * 100_000, headers=HOST)
    assert r.status_code != 413


@pytest.mark.parametrize("path", ["/whep", "/api/stand-sit", "/api/pose/alignment"])
def test_an_oversized_body_is_refused_before_it_is_read(client, path):
    r = client.post(path, content=b"v=0\r\n" * 20_000, headers={**HOST, "content-type": "application/sdp"})
    assert r.status_code == 413  # before the fix /whep read it all and passed it on


def test_an_oversized_body_without_a_length_is_refused_too(client):
    def chunks():
        for _ in range(100):
            yield b"x" * 1024

    r = client.post("/whep", content=chunks(), headers={**HOST, "content-type": "application/sdp"})
    assert r.status_code == 413


def test_a_normal_offer_still_goes_through_the_limit(client):
    r = client.post("/whep", content=b"v=0\r\n" * 100, headers={**HOST, "content-type": "application/sdp"})
    assert r.status_code == 503  # read, passed on, and no MediaMTX on port 9


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/api/status"])
def test_no_other_page_may_frame_medbot(client, path):
    r = client.get(path, headers=HOST)
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
