"""MediaMTX's API needs medbot's password of this run, also on loopback (Aikido 1241658529).

Before: any program on the laptop, or a web page posting text/plain to 127.0.0.1:9997, could add a path with
runOnInit, and MediaMTX ran that command. Measured against MediaMTX v1.21.4 on 2026-11-29: the command ran.
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
import urllib.request

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from medbot import recorder, video, voice
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

HOST = {"host": "127.0.0.1:8000"}
PUBLISHERS = {"fake", voice.MIC, voice.SPEAKER, voice.ROBOT, voice.ROBOT_AHEAD}


def config() -> dict:
    return yaml.safe_load(video.MEDIAMTX_CONFIG.read_text())


def test_only_the_medbot_user_has_the_api_and_it_has_no_known_password():
    api_user, *others = config()["authInternalUsers"]
    assert api_user["user"] == video.API_USER  # first: MTX_AUTHINTERNALUSERS_0_* names it by its place
    assert api_user["pass"].startswith("sha256:")  # a hash of no known password: unusable until medbot sets one
    assert api_user["ips"] == ["127.0.0.1", "::1"]
    assert api_user["permissions"] == [{"action": "api"}]
    assert all(p["action"] in ("publish", "read") for u in others for p in u["permissions"])


def test_loopback_publishes_only_on_the_paths_that_take_a_publisher():
    c = config()
    laptop = c["authInternalUsers"][1]
    assert laptop["user"] == "any" and laptop["ips"] == ["127.0.0.1", "::1"]
    publish = [p["path"] for p in laptop["permissions"] if p["action"] == "publish"]
    assert publish == ["~^(fake|phone-mic|phone-speaker|phone-robot|phone-robot-ahead)$"]
    assert {name for name, p in c["paths"].items() if p.get("source") == "publisher"} == PUBLISHERS


def test_no_web_page_gets_a_cors_answer():
    c = config()
    assert c["apiAllowOrigins"] == [] and c["webrtcAllowOrigins"] == []


def test_medbot_gives_mediamtx_the_password_of_this_run():
    env = video.mediamtx_env("rtsp://192.0.2.1:8554/test")
    assert env["MTX_PATHS_CAM_SOURCE"] == "rtsp://192.0.2.1:8554/test"
    assert env["MTX_AUTHINTERNALUSERS_0_USER"] == video.API_USER
    assert env["MTX_AUTHINTERNALUSERS_0_PASS"] == video.API_PASS and len(video.API_PASS) >= 24


def basic(request: httpx.Request) -> str | None:
    return request.headers.get("authorization")


async def test_the_camera_status_asks_the_api_with_the_password():
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200, json={"ready": True, "readers": []})

    v = video.Video("rtsp://192.0.2.1:8554/test", transport=httpx.MockTransport(answer))
    assert (await v.status())["streaming"] is True
    await v.close()
    assert basic(seen[0]) == httpx.BasicAuth(video.API_USER, video.API_PASS)._auth_header


def test_the_recorder_asks_the_api_with_the_password(monkeypatch):
    asked = []

    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"ready": true}'

    def urlopen(request, timeout):
        asked.append(request)
        return Answer()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert recorder._path_ready("cam") is True
    assert asked[0].get_header("Authorization") == video.api_auth_header()["Authorization"]


def test_the_voice_link_asks_the_api_with_the_password(monkeypatch):
    seen = []

    def answer(request):
        seen.append(request)
        if request.url.path.startswith("/v3/paths/get/"):
            return httpx.Response(200, json={"ready": True, "source": {"type": "webRTCSession", "id": "6b1f-old-page"}})
        return httpx.Response(200)

    real = httpx.AsyncClient
    monkeypatch.setattr(voice.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr("medbot.video.WHEP", "http://127.0.0.1:9/cam/whep")
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
    with TestClient(create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False), base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/voice", headers=HOST).json()["ok"] is True
        assert client.post("/voice/operator/take", headers=HOST).json() == {"ended": True}
    api = [r for r in seen if r.url.port == 9997]
    assert {r.url.path for r in api} >= {"/v3/paths/get/phone-mic", "/v3/webrtcsessions/kick/6b1f-old-page"}
    assert all(basic(r) == httpx.BasicAuth(video.API_USER, video.API_PASS)._auth_header for r in api)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not video.MEDIAMTX.exists(), reason="MediaMTX is missing: run ./scripts/get-mediamtx.sh")
def test_the_real_mediamtx_refuses_the_api_without_the_password(tmp_path):
    api = free_port()
    ports = {"MTX_RTSPADDRESS": f"127.0.0.1:{free_port()}", "MTX_WEBRTCADDRESS": f"127.0.0.1:{free_port()}",
             "MTX_WEBRTCLOCALUDPADDRESS": f"127.0.0.1:{free_port()}", "MTX_APIADDRESS": f"127.0.0.1:{api}"}  # fmt: skip
    env = video.mediamtx_env("rtsp://127.0.0.1:1/none") | ports  # the camera is opened on demand only: never here
    proc = subprocess.Popen([str(video.MEDIAMTX), str(video.MEDIAMTX_CONFIG)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{api}"
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                httpx.get(f"{base}/v3/paths/list", timeout=0.5)
                break
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        assert httpx.get(f"{base}/v3/paths/list").status_code == 401
        assert httpx.get(f"{base}/v3/paths/list", auth=("medbot", "wrong")).status_code == 401
        assert httpx.get(f"{base}/v3/paths/list", auth=video.api_auth()).status_code == 200
        ran = tmp_path / "ran"
        # What a web page can send with no preflight: text/plain. Before the fix MediaMTX ran the command.
        body = f'{{"source": "publisher", "runOnInit": "/usr/bin/touch {ran}"}}'
        r = httpx.post(f"{base}/v3/config/paths/add/evil", content=body, headers={"Content-Type": "text/plain", "Origin": "http://evil.example"})
        assert r.status_code == 401
        time.sleep(0.3)
        assert not ran.exists()
    finally:
        proc.terminate()
        proc.wait(10)
