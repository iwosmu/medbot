"""The spotter (issue #5): its "seen" rule, its lines, and its road to the page. No detector needed."""

import sys
import time

from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.spotter import Seen, parse

PORT = 8000
HOST = {"host": f"127.0.0.1:{PORT}"}

# A stand-in for the detector: a note, a damaged line, then a person in every frame.
FAKE = r"""
import json, sys, time
print("# model fake on cpu", flush=True)
print("{not json", flush=True)
while True:
    print(json.dumps({"t": time.time(), "people": [{"box": [0.1, 0.2, 0.5, 1.7], "conf": 0.9}], "fps": 10}), flush=True)
    time.sleep(0.02)
"""


def app(spotter=None):
    link = Lite3Link("127.0.0.1", 9, FullStick())
    return create_app(link, "rtsp://127.0.0.1:1/none", PORT, spawn_video=False, spotter=spotter)


def test_seen_needs_three_of_five_and_ends_after_five_empty():
    s = Seen()
    assert [s.add(n) for n in (1, 0, 1)] == [False, False, False]  # one blurred frame between does not matter
    assert s.add(2) is True
    assert [s.add(0) for _ in range(4)] == [True] * 4  # a few empty frames: still seen
    assert s.add(0) is False


def test_parse_takes_frames_and_drops_the_rest():
    m = parse('{"t": 5, "people": [{"box": [0.1, -0.2, 0.5, 1.7], "conf": 0.9}], "fps": 12.5}')
    assert m == {"t": 5.0, "people": [{"box": [0.1, 0.0, 0.5, 1.0], "conf": 0.9}], "fps": 12.5}  # a box stays inside the picture
    assert parse("# model yolo on mps") is None
    assert parse("{not json") is None
    assert parse('{"t": 5, "people": [{"box": [0.1, 0.2], "conf": 0.9}]}') is None
    assert parse('{"t": 5, "people": [{"box": "abcd", "conf": 0.9}]}') is None
    assert parse('{"people": []}') is None


def test_no_spotter_without_the_option():
    with TestClient(app()) as c:
        assert c.get("/api/status", headers=HOST).json()["spotter"] == {"on": False}
        with c.websocket_connect("/ws/spotter", headers=HOST) as ws:
            assert ws.receive()["code"] == 4404


def test_frames_reach_the_page_and_the_status():
    with TestClient(app([sys.executable, "-c", FAKE])) as c:
        with c.websocket_connect("/ws/spotter", headers=HOST) as ws:
            seen = False
            for _ in range(20):
                m = ws.receive_json()
                assert m["people"][0]["box"] == [0.1, 0.2, 0.5, 1.0]
                seen = seen or m["seen"]
            assert seen
        s = c.get("/api/status", headers=HOST).json()["spotter"]
        assert s["on"] and s["ok"] and s["seen"] and s["people"] == 1
        assert s["detail"] == "{not json"  # the process's last words that were not a frame


def test_another_pages_socket_is_refused():
    with TestClient(app([sys.executable, "-c", FAKE])) as c:
        with c.websocket_connect("/ws/spotter", headers={**HOST, "origin": "http://evil.example"}) as ws:
            assert ws.receive()["code"] == 4403


def test_a_spotter_that_ends_says_why():
    with TestClient(app([sys.executable, "-c", "import sys; sys.exit('cannot load the model nope.pt')"])) as c:
        for _ in range(100):
            s = c.get("/api/status", headers=HOST).json()["spotter"]
            if "ended" in s.get("detail", ""):
                break
            time.sleep(0.05)
        assert s == {"on": True, "ok": False, "detail": "the spotter ended: cannot load the model nope.pt"}
