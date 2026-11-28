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
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False)
    with TestClient(create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False), base_url="http://127.0.0.1:8000") as c:
        yield c


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/api/status"])
def test_no_other_page_may_frame_medbot(client, path):
    r = client.get(path, headers=HOST)
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
