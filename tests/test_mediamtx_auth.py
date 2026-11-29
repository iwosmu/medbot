"""MediaMTX's API needs medbot's password of this run, also on loopback (Aikido 1241658529).

Before: any program on the laptop, or a web page posting text/plain to 127.0.0.1:9997, could add a path with
runOnInit, and MediaMTX ran that command. Measured against MediaMTX v1.21.4 on 2026-11-29: the command ran.
"""

from __future__ import annotations

import base64
import os
import shutil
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
    api_user, reader, *others = config()["authInternalUsers"]
    assert api_user["user"] == video.API_USER  # first: MTX_AUTHINTERNALUSERS_0_* names it by its place
    assert api_user["pass"].startswith("sha256:")  # a hash of no known password: unusable until medbot sets one
    assert api_user["ips"] == ["127.0.0.1", "::1"]
    assert api_user["permissions"] == [{"action": "api"}, {"action": "read"}, {"action": "publish", "path": "~^(fake|phone-mic|phone-speaker|phone-robot|phone-robot-ahead)$"}]
    assert reader["user"] == video.READER_USER and reader["pass"].startswith("sha256:") and reader["ips"] == ["127.0.0.1", "::1"]
    assert reader["permissions"] == [{"action": "read", "path": "~^(cam|phone-mic|phone-robot)$"}]  # second: MTX_AUTHINTERNALUSERS_1_*
    assert all(p["action"] in ("publish", "read") for u in others for p in u["permissions"])


def test_no_user_without_a_password_reads_the_camera_or_the_sound():
    """Aikido 1241658529 and 1241658518: the loopback "any" user may only send and read the stand-in's test picture."""
    c = config()
    open_users = [u for u in c["authInternalUsers"] if not u.get("pass")]
    assert all(u["user"] == "any" for u in open_users)
    laptop = next(u for u in open_users if u["ips"] == ["127.0.0.1", "::1"])
    assert laptop["permissions"] == [{"action": "publish", "path": "fake"}, {"action": "read", "path": "fake"}]
    for u in open_users:
        for p in u["permissions"]:
            assert p["action"] != "api" and "path" in p, "an open user with a permission on every path"
        reads = {p["path"] for p in u["permissions"] if p["action"] == "read"}
        assert video.PATH not in reads and voice.MIC not in reads  # never the camera, never the person's microphone
    assert {name for name, p in c["paths"].items() if p.get("source") == "publisher"} == PUBLISHERS
    assert c["rtspAuthMethods"] == ["basic"]


def test_medbot_gives_mediamtx_the_reader_password_and_it_stays_out_of_the_api():
    env = video.mediamtx_env("rtsp://192.0.2.1:8554/test")
    assert env["MTX_AUTHINTERNALUSERS_1_USER"] == video.READER_USER
    assert env["MTX_AUTHINTERNALUSERS_1_PASS"] == video.READER_PASS != video.API_PASS
    assert video.API_PASS not in recorder.RTSP_BASE and video.READER_PASS in recorder.RTSP_BASE  # ffmpeg's argv sees only the reader's


def test_the_rtsp_client_sends_the_password_in_a_header_not_the_request_line():
    from medbot.voice import rtsp

    user, password = "test-user", "not-a-real-password"  # fake; the header is built here, not kept as a literal
    url, header = rtsp.credentials(f"rtsp://{user}:{password}@127.0.0.1:8554/phone-mic")
    assert url == "rtsp://127.0.0.1:8554/phone-mic" and password not in url
    assert header == {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}
    assert rtsp.credentials("rtsp://127.0.0.1:8554/fake") == ("rtsp://127.0.0.1:8554/fake", {})


async def test_the_whep_proxy_reads_the_camera_with_medbots_user():
    seen = []
    v = video.Video("rtsp://192.0.2.1:8554/test", transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(201)))
    await v.whep("POST", None, b"v=0", {"content-type": "application/sdp"})
    await v.close()
    assert basic(seen[0]) == httpx.BasicAuth(video.API_USER, video.API_PASS)._auth_header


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


def _describe(port: int, path: str, user: str | None = None, password: str | None = None, source: str | None = None) -> int:
    import base64

    with socket.create_connection(("127.0.0.1", port), 10, source_address=(source, 0) if source else None) as s:  # 10 s: a loaded machine is slow, not wrong
        head = f"DESCRIBE rtsp://127.0.0.1:{port}/{path} RTSP/1.0\r\nCSeq: 1\r\n"
        if user:
            head += "Authorization: Basic " + base64.b64encode(f"{user}:{password}".encode()).decode() + "\r\n"
        s.sendall((head + "\r\n").encode())
        return int(s.recv(4096).split(b" ")[1])


@pytest.mark.skipif(not video.MEDIAMTX.exists() or not shutil.which("ffmpeg"), reason="needs MediaMTX (./scripts/get-mediamtx.sh) and ffmpeg")
def test_the_real_mediamtx_serves_no_path_without_a_password(tmp_path):
    """Aikido 1241658529, 1241658518, measured against MediaMTX v1.21.4: a local program with no password reads
    neither the camera nor the sound, over RTSP or WebRTC. medbot, the recorder's user and the stand-in still work."""
    import asyncio

    from medbot.voice import rtsp as client

    rtsp_port, web, api = free_port(), free_port(), free_port()
    ports = {"MTX_RTSPADDRESS": f"127.0.0.1:{rtsp_port}", "MTX_WEBRTCADDRESS": f"127.0.0.1:{web}",
             "MTX_WEBRTCLOCALUDPADDRESS": f"127.0.0.1:{free_port()}", "MTX_APIADDRESS": f"127.0.0.1:{api}"}  # fmt: skip
    env = video.mediamtx_env(f"rtsp://127.0.0.1:{rtsp_port}/fake") | ports  # the stand-in's picture as the camera
    proc = subprocess.Popen([str(video.MEDIAMTX), str(video.MEDIAMTX_CONFIG)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sender = None
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{api}/v3/paths/list", timeout=0.5)
                break
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        # scripts/fake-robot.py's way: a test picture onto "fake", with no password
        sender = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10", "-c:v", "libx264",
                                   "-g", "10", "-f", "rtsp", "-rtsp_transport", "tcp", f"rtsp://127.0.0.1:{rtsp_port}/fake"])  # fmt: skip
        deadline = time.monotonic() + 10
        while _describe(rtsp_port, "fake") != 200 and time.monotonic() < deadline:
            time.sleep(0.1)
        for path in ("cam", voice.MIC, voice.SPEAKER, voice.ROBOT, voice.ROBOT_AHEAD):
            assert _describe(rtsp_port, path) == 401, path  # loopback, no password: nothing but "fake"
        assert _describe(rtsp_port, "cam", "medbot", "wrong") == 401
        assert _describe(rtsp_port, "cam", video.API_USER, video.API_PASS) == 200
        assert _describe(rtsp_port, "cam", video.READER_USER, video.READER_PASS) == 200
        sdp = {"Content-Type": "application/sdp"}
        assert httpx.post(f"http://127.0.0.1:{web}/cam/whep", content=b"v=0", headers=sdp).status_code == 401
        assert httpx.post(f"http://127.0.0.1:{web}/cam/whep", content=b"v=0", headers=sdp, auth=video.api_auth()).status_code != 401
        assert httpx.get(f"http://127.0.0.1:{api}/v3/paths/list", auth=(video.READER_USER, video.READER_PASS)).status_code == 401
        # The recorder's ffmpeg, with the reader's URL, gets the camera.
        probe = subprocess.run(["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                                video.reader_rtsp_base().replace(video.RTSP_HOST, f"127.0.0.1:{rtsp_port}") + "/cam"],
                               capture_output=True, text=True, timeout=30)  # fmt: skip
        assert probe.stdout.strip() == "h264"

        async def voice_paths():
            base = video.rtsp_base().replace(video.RTSP_HOST, f"127.0.0.1:{rtsp_port}")
            with pytest.raises(client.NotThere, match="ANNOUNCE answered 401"):
                await client.Publisher.open(f"rtsp://127.0.0.1:{rtsp_port}/{voice.ROBOT}")  # no password: no sender
            mouth = await client.Publisher.open(f"{base}/{voice.ROBOT}")  # medbot's own voice, with its user
            await mouth.close()
            with pytest.raises(client.NotThere, match="DESCRIBE answered 401"):
                async for _ in client.opus_packets(f"rtsp://127.0.0.1:{rtsp_port}/{voice.MIC}"):
                    pass

        asyncio.run(voice_paths())
    finally:
        if sender is not None:
            sender.terminate()
            sender.wait(10)
        proc.terminate()
        proc.wait(10)


PRIVATE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10")


def private_source() -> str | None:
    """An address of this machine on a private network (wifi, cable, tailnet) from which a connection to 127.0.0.1
    goes through: the phone's place, as MediaMTX sees it, with nothing listening beyond loopback. None if none."""
    import ipaddress

    nets = [ipaddress.ip_network(n) for n in PRIVATE]
    seen: list[str] = []
    for target in ("192.168.255.255", "10.255.255.255", "172.31.255.255", "100.100.100.100", "169.254.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 9))
                ip = s.getsockname()[0]
        except OSError:
            continue
        if ip not in seen and any(ipaddress.ip_address(ip) in n for n in nets):
            seen.append(ip)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        for ip in seen:
            try:
                with socket.create_connection(server.getsockname(), 1, source_address=(ip, 0)):
                    server.accept()[0].close()
                    return ip
            except OSError:
                continue
    return None


@pytest.mark.skipif(not video.MEDIAMTX.exists() or not shutil.which("ffmpeg"), reason="needs MediaMTX (./scripts/get-mediamtx.sh) and ffmpeg")
def test_the_real_mediamtx_lets_the_phone_hear_the_robot_and_never_the_camera():
    """The phone, from a private network and with no password, reads phone-speaker, phone-robot and phone-robot-ahead,
    as before the passwords. It never reads the camera or its own microphone. medbot publishes with its user."""
    source = private_source()
    if source is None:
        pytest.skip("this machine has no private address that reaches its loopback")
    rtsp_port, api = free_port(), free_port()
    ports = {"MTX_RTSPADDRESS": f"127.0.0.1:{rtsp_port}", "MTX_WEBRTCADDRESS": f"127.0.0.1:{free_port()}",
             "MTX_WEBRTCLOCALUDPADDRESS": f"127.0.0.1:{free_port()}", "MTX_APIADDRESS": f"127.0.0.1:{api}"}  # fmt: skip
    env = video.mediamtx_env(f"rtsp://127.0.0.1:{rtsp_port}/fake") | ports
    proc = subprocess.Popen([str(video.MEDIAMTX), str(video.MEDIAMTX_CONFIG)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    heard = (voice.SPEAKER, voice.ROBOT, voice.ROBOT_AHEAD)
    senders: list[subprocess.Popen] = []
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{api}/v3/paths/list", timeout=0.5)
                break
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        base = video.rtsp_base().replace(video.RTSP_HOST, f"127.0.0.1:{rtsp_port}")  # medbot's user: it sends these
        for path in heard:
            senders.append(subprocess.Popen(["ffmpeg", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                                             "-c:a", "libopus", "-f", "rtsp", "-rtsp_transport", "tcp", f"{base}/{path}"]))  # fmt: skip
        deadline = time.monotonic() + 15
        while any(_describe(rtsp_port, p, video.API_USER, video.API_PASS) != 200 for p in heard) and time.monotonic() < deadline:
            time.sleep(0.2)
        for path in heard:
            assert _describe(rtsp_port, path, source=source) == 200, path  # the phone, no password
        assert _describe(rtsp_port, "cam", source=source) == 401
        assert _describe(rtsp_port, voice.MIC, source=source) == 401
    finally:
        for s in senders:
            s.terminate()
            s.wait(10)
        proc.terminate()
        proc.wait(10)
