"""The voice link's routes (issue #6): which end reaches which sound path, and who may ask."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from medbot import voice
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.video import MEDIAMTX_CONFIG

HOST = {"host": "127.0.0.1:8000"}
SDP = {**HOST, "content-type": "application/sdp"}


class FakeMediaMTX:
    """Stands where MediaMTX is: it keeps every request and answers as MediaMTX does."""

    def __init__(self):
        self.seen: list[httpx.Request] = []
        self.paths: dict[str, dict] = {}  # what its API says about each path
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.down:
            raise httpx.ConnectError("refused")
        path = request.url.path
        if path.startswith("/v3/paths/get/"):
            info = self.paths.get(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=info) if info else httpx.Response(404, json={"error": "path not found"})
        if path.startswith("/v3/webrtcsessions/kick/"):
            return httpx.Response(200)
        if request.method == "POST":
            return httpx.Response(201, content=b"v=0\r\nanswer", headers={"content-type": "application/sdp", "location": f"{path}/0f3a-session", "etag": "*"})
        return httpx.Response(204 if request.method == "PATCH" else 200)


@pytest.fixture
def mtx(monkeypatch):
    fake = FakeMediaMTX()
    real = httpx.AsyncClient
    monkeypatch.setattr(voice.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(fake), **kw))
    return fake


@pytest.fixture
def client(mtx, monkeypatch):
    monkeypatch.setattr("medbot.video.WHEP", "http://127.0.0.1:9/cam/whep")  # the camera's own route reaches nothing
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
    with TestClient(create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False), base_url="http://127.0.0.1:8000") as c:
        yield c


@pytest.mark.parametrize(
    "end, way, reached",
    [
        ("operator", "listen", "/phone-mic/whep"),
        ("operator", "talk", "/phone-speaker/whip"),
        ("operator", "watch", "/cam/whep"),  # the robot's camera, for the card: the path the drive page's /whep reads
        ("phone", "listen", "/phone-speaker/whep"),
        ("phone", "talk", "/phone-mic/whip"),
    ],
)
def test_each_end_reaches_its_own_path(client, mtx, end, way, reached):
    r = client.post(f"/voice/{end}/{way}", content=b"v=0\r\noffer", headers=SDP)
    assert r.status_code == 201 and r.content == b"v=0\r\nanswer"
    assert r.headers["content-type"] == "application/sdp"
    sent = mtx.seen[-1]
    assert (sent.method, sent.url.host, sent.url.port, sent.url.path) == ("POST", "127.0.0.1", 8889, reached)
    assert sent.content == b"v=0\r\noffer" and sent.headers["content-type"] == "application/sdp"
    # The session's address is this server's, not MediaMTX's: the page talks to one origin only.
    assert r.headers["location"] == f"/voice/{end}/{way}/0f3a-session"


def test_a_session_is_changed_and_ended_on_its_own_path(client, mtx):
    assert client.patch("/voice/operator/talk/0f3a-session", content=b"a=candidate", headers={**HOST, "content-type": "application/trickle-ice-sdpfrag"}).status_code == 204
    assert mtx.seen[-1].url.path == "/phone-speaker/whip/0f3a-session"
    assert client.delete("/voice/operator/listen/0f3a-session", headers=HOST).status_code == 200
    assert (mtx.seen[-1].method, mtx.seen[-1].url.path) == ("DELETE", "/phone-mic/whep/0f3a-session")


def test_a_second_operator_page_is_told_the_line_is_taken(client, mtx):
    mtx.paths["phone-speaker"] = {"name": "phone-speaker", "ready": True, "source": {"type": "webRTCSession", "id": "a"}, "readers": []}
    r = client.post("/voice/operator/talk", content=b"v=0\r\noffer", headers=SDP)
    assert r.status_code == 409 and "another page" in r.json()["detail"]
    assert [s.method for s in mtx.seen] == ["GET"]  # asked who sends, and passed no offer on: the first page keeps the line
    # It can still listen, and the first page's own session is not held up by the check.
    assert client.post("/voice/operator/listen", content=b"v=0", headers=SDP).status_code == 201
    assert client.delete("/voice/operator/talk/0f3a-session", headers=HOST).status_code == 200
    # A sender on the phone's own path does not hold the operator up.
    mtx.paths["phone-speaker"] = {"name": "phone-speaker", "ready": False, "source": None, "readers": []}
    mtx.paths["phone-mic"] = {"name": "phone-mic", "ready": True, "source": {"type": "rtspSession", "id": "b"}}
    assert client.post("/voice/operator/talk", content=b"v=0", headers=SDP).status_code == 201


@pytest.mark.parametrize("sender", ["webRTCSession", "rtspSession"])  # another stand-in tab, or the phone itself
def test_a_second_stand_in_phone_is_told_the_phone_is_there_already(client, mtx, sender):
    """Two stand-in tabs took phone-mic from each other every few seconds, and both said "sending"."""
    mtx.paths["phone-mic"] = {"name": "phone-mic", "ready": True, "source": {"type": sender, "id": "a"}, "readers": []}
    r = client.post("/voice/phone/talk", content=b"v=0\r\noffer", headers=SDP)
    assert r.status_code == 409 and "already sending as the phone" in r.json()["detail"]
    assert [(s.method, s.url.port, s.url.path) for s in mtx.seen] == [("GET", 9997, "/v3/paths/get/phone-mic")]  # no offer was passed on: the first one keeps the path
    # It still hears the operator and Cerber, and the first tab's own session is not held up by the check.
    assert client.post("/voice/phone/listen", content=b"v=0", headers=SDP).status_code == 201
    assert client.post("/voice/phone/robot", content=b"v=0", headers=SDP).status_code == 201
    assert client.delete("/voice/phone/talk/0f3a-session", headers=HOST).status_code == 200
    # With nobody on the path the tab is the phone. An operator talking is on the other path, and is no reason to refuse.
    mtx.paths["phone-mic"] = {"name": "phone-mic", "ready": False, "source": None, "readers": []}
    mtx.paths["phone-speaker"] = {"name": "phone-speaker", "ready": True, "source": {"type": "webRTCSession", "id": "c"}}
    assert client.post("/voice/phone/talk", content=b"v=0", headers=SDP).status_code == 201


def test_a_person_can_take_the_line_from_the_page_that_has_it(client, mtx):
    mtx.paths["phone-speaker"] = {"name": "phone-speaker", "ready": True, "source": {"type": "webRTCSession", "id": "6b1f-old-page"}}
    assert client.post("/voice/operator/take", headers=HOST).json() == {"ended": True}
    assert (mtx.seen[-1].method, mtx.seen[-1].url.port, mtx.seen[-1].url.path) == ("POST", 9997, "/v3/webrtcsessions/kick/6b1f-old-page")


@pytest.mark.parametrize(
    "source",
    [None, {"type": "rtspSession", "id": "6b1f"}, {"type": "webRTCSession", "id": "../../config/global/patch"}, {"type": "webRTCSession"}, "x"],
)
def test_taking_the_line_ends_nothing_but_a_page_on_the_operators_path(client, mtx, source):
    mtx.paths["phone-speaker"] = {"name": "phone-speaker", "source": source}
    assert client.post("/voice/operator/take", headers=HOST).json() == {"ended": False}
    assert [s.method for s in mtx.seen] == ["GET"]  # it asked who sends, and ended nobody


def test_another_page_in_the_browser_cannot_take_the_line(client, mtx):
    assert client.post("/voice/operator/take", headers={**HOST, "origin": "http://evil.example"}).status_code == 403
    assert mtx.seen == []


def test_a_path_with_nobody_on_it_is_free(client, mtx):
    mtx.paths["phone-speaker"] = {"name": "phone-speaker", "ready": False, "source": None, "readers": []}  # as MediaMTX lists a path nobody sends on
    assert client.post("/voice/operator/talk", content=b"v=0", headers=SDP).status_code == 201


@pytest.mark.parametrize("path", ["/voice/medic/listen", "/voice/operator/shout", "/voice/operator/cam", "/voice/phone-mic/whep", "/voice/phone/watch"])
def test_an_unknown_end_or_way_reaches_nothing(client, mtx, path):
    assert client.post(path, content=b"v=0", headers=SDP).status_code == 404
    assert mtx.seen == []


@pytest.mark.parametrize("session", ["abc%0A", "a%2Fb", "..", "x" * 65, "a%3Fb"])
def test_a_session_id_that_is_not_one_is_refused(client, mtx, session):
    for method in ("PATCH", "DELETE"):
        assert client.request(method, f"/voice/operator/listen/{session}", headers=HOST).status_code in (404, 405)
    assert mtx.seen == []


@pytest.mark.parametrize(
    "method, path",
    [("POST", "/voice/operator/listen"), ("POST", "/voice/operator/talk"), ("POST", "/voice/operator/watch"), ("POST", "/voice/phone/talk"), ("DELETE", "/voice/operator/talk/0f3a-session"), ("GET", "/api/voice")],
)
def test_another_page_in_the_browser_cannot_listen_or_talk(client, mtx, method, path):
    assert client.request(method, path, headers={**HOST, "origin": "http://evil.example"}).status_code == 403
    assert client.request(method, path, headers={"host": "evil.example"}).status_code == 403
    assert mtx.seen == []


def test_an_oversized_offer_is_refused_before_it_is_read(client, mtx):
    assert client.post("/voice/operator/talk", content=b"v=0\r\n" * 20_000, headers=SDP).status_code == 413
    assert mtx.seen == []


def test_no_sound_server_is_said_plainly(client, mtx):
    mtx.down = True
    r = client.post("/voice/operator/listen", content=b"v=0", headers=SDP)
    assert r.status_code == 503 and "no sound server" in r.json()["detail"]
    assert client.get("/api/voice", headers=HOST).json() == {"ok": False, "detail": "the sound server is not answering"}


def test_the_status_says_who_sends_and_who_listens(client, mtx):
    mtx.paths["phone-mic"] = {"name": "phone-mic", "ready": True, "tracks": ["Opus"], "readers": [{"type": "webRTCSession", "id": "a"}]}
    assert client.get("/api/voice", headers=HOST).json() == {
        "ok": True,
        "phone-mic": {"sending": True, "tracks": ["Opus"], "listeners": 1},
        "phone-speaker": {"sending": False, "tracks": [], "listeners": 0},  # nobody has published there: MediaMTX answers 404
        "phone-robot": {"sending": False, "tracks": [], "listeners": 0},  # the robot's own voice: only while it talks
    }


def test_the_stand_in_phone_is_served_and_the_old_page_leads_to_the_panel(client):
    r = client.get("/voice/phone", headers=HOST)
    assert r.status_code == 200 and "Stand-in phone" in r.text
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    assert client.get("/static/panel/voice/phone.js", headers=HOST).status_code == 200
    r = client.get("/voice", headers=HOST, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/panel"  # the voice link is a card on the operator's panel


def test_the_card_is_part_of_the_panel_and_names_only_the_voice_routes(client):
    main = client.get("/static/panel/main.js", headers=HOST).text
    assert 'import { createVoice } from "./voice/index.js"' in main and "createVoice(" in main
    for name in ("index.js", "link.js", "camera.js", "style.js", "phone.js"):
        code = client.get(f"/static/panel/voice/{name}", headers=HOST).text
        named = re.findall(r"""["'`](/[a-z][^"'`]*)""", code)
        assert all(n.startswith(("/voice/", "/panel")) for n in named), (name, named)  # nothing of the drive page's
    # Sound and picture are apart: the camera's connection takes a picture only, and the link's takes sound only.
    assert '"video"' in client.get("/static/panel/voice/camera.js", headers=HOST).text
    assert '"video"' not in client.get("/static/panel/voice/link.js", headers=HOST).text


def test_the_sound_paths_are_in_medbots_mediamtx_config():
    config = yaml.safe_load(MEDIAMTX_CONFIG.read_text())
    assert config["paths"][voice.MIC] == {"source": "publisher"}  # the phone that comes back takes its path again
    assert config["paths"][voice.SPEAKER] == {"source": "publisher", "overridePublisher": False}  # one operator at a time
    assert config["paths"][voice.ROBOT] == {"source": "publisher", "overridePublisher": False}  # the robot's voice: one sender, this server
    assert config["paths"][voice.ROBOT_AHEAD] == config["paths"][voice.ROBOT]  # the same voice, sent ahead of its time for the phone
    # The WebRTC signalling and the API listen on this laptop only. RTSP listens on the network for the phone's
    # voice link, and lets the network in to the phone's three sound paths only (tests/test_phone_voice.py).
    assert config["webrtcAddress"].startswith("127.0.0.1:") and config["apiAddress"].startswith("127.0.0.1:")
    assert config["rtspAddress"] == ":8554" and config["rtspTransports"] == ["tcp"]


def test_the_voice_code_cannot_move_the_robot():
    source = Path(voice.__file__).read_text()
    imports = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert not any("drive" in line or "lite3" in line for line in imports)
