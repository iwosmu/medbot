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


# --- sightings: the best pictures of each person seen ---------------------------

from medbot.spotter import META, NOTE, Best, check_sighting, sighting_id  # noqa: E402

SIGHTING = {
    "id": "20261128-143150", "start": 100.0, "end": 104.0, "open": True, "people": 1,
    "frames": [{"file": "0.jpg", "t": 101.0, "conf": 0.9, "sharp": 300.0, "boxes": [[0.1, 0.2, 0.5, 0.9]]}],
}  # fmt: skip


def test_best_keeps_three_spread_over_time():
    b = Best(keep=3, gap_s=1.0)
    assert b.offer(0.0, 10) == "0.jpg"
    assert b.offer(0.1, 5) is None  # a moment later and no better
    assert b.offer(0.2, 20) == "0.jpg"  # a moment later and better: it takes the place
    assert b.offer(2.0, 8) == "1.jpg"
    assert b.offer(4.0, 30) == "2.jpg"
    assert b.offer(6.0, 7) is None  # all three places taken by better ones
    assert b.offer(8.0, 9) == "1.jpg"  # better than the worst kept
    assert sorted(k["score"] for k in b.kept) == [9, 20, 30]


def test_sighting_id_is_the_start_time_and_never_one_taken():
    first = sighting_id(1_800_000_000.0)
    assert check_sighting({**SIGHTING, "id": first})
    assert sighting_id(1_800_000_000.0, {first}) == first + "-1"
    assert sighting_id(1_800_000_000.0, {first, first + "-1"}) == first + "-2"


def test_check_sighting_refuses_what_could_leave_its_folder():
    assert check_sighting(SIGHTING) == SIGHTING
    assert check_sighting({**SIGHTING, "id": "../etc"}) is None
    assert check_sighting({**SIGHTING, "frames": [{**SIGHTING["frames"][0], "file": "../../x.jpg"}]}) is None
    assert check_sighting({**SIGHTING, "frames": [{**SIGHTING["frames"][0], "boxes": [[0.1, 0.2]]}]}) is None
    assert check_sighting({"id": "20261128-143150"}) is None


def sighting_app(tmp_path, lines=()):
    """medbot with a stand-in spotter that prints `lines` and then waits."""
    import json

    code = "import sys, time\n" + "".join(f"print({json.dumps(json.dumps(line))}, flush=True)\n" for line in lines) + "time.sleep(60)\n"
    link = Lite3Link("127.0.0.1", 9, FullStick())
    return create_app(link, "rtsp://127.0.0.1:1/none", PORT, spawn_video=False, spotter=[sys.executable, "-c", code], sightings_dir=tmp_path)


def wait_for_sightings(c, n=1):
    for _ in range(100):
        got = c.get("/api/sightings", headers=HOST).json()["sightings"]
        if len(got) >= n:
            return got
        time.sleep(0.05)
    raise AssertionError("no sighting came")


def test_a_sighting_reaches_the_page_with_its_picture_and_note(tmp_path):
    folder = tmp_path / SIGHTING["id"]
    folder.mkdir()
    (folder / "0.jpg").write_bytes(b"\xff\xd8 a picture")
    (tmp_path / "secret.jpg").write_bytes(b"not a sighting's picture")
    with TestClient(sighting_app(tmp_path, [{"sighting": SIGHTING}, {"sighting": {**SIGHTING, "id": "../x"}}])) as c:
        assert wait_for_sightings(c) == [SIGHTING | {"note": ""}]
        url = f"/api/sightings/{SIGHTING['id']}"
        r = c.get(f"{url}/0.jpg", headers=HOST)
        assert r.status_code == 200 and r.content == b"\xff\xd8 a picture" and r.headers["cache-control"] == "no-store"
        assert c.get(f"{url}/1.jpg", headers=HOST).status_code == 404  # not kept
        assert c.get(f"{url}/sighting.json", headers=HOST).status_code == 404  # pictures only
        assert c.get("/api/sightings/20200101-000000/0.jpg", headers=HOST).status_code == 404
        assert c.get(f"{url}/..%2Fsecret.jpg", headers=HOST).status_code == 404
        # another page in this browser gets neither the list, nor a picture, nor a note in
        evil = {**HOST, "origin": "http://evil.example"}
        assert c.get("/api/sightings", headers=evil).status_code == 403
        assert c.get(f"{url}/0.jpg", headers=evil).status_code == 403
        assert c.post(f"{url}/note", headers=evil, json={"note": "x"}).status_code == 403

        assert c.post(f"{url}/note", headers=HOST, json={"note": "lies on the left side, moves a hand"}).json() == {"saved": True}
        assert (folder / NOTE).read_text() == "lies on the left side, moves a hand"
        assert c.get("/api/sightings", headers=HOST).json()["sightings"][0]["note"] == "lies on the left side, moves a hand"
        assert c.post(f"{url}/note", headers=HOST, json={"note": "x" * 2001}).status_code == 400
        assert c.post(f"{url}/note", headers=HOST, json={"text": "x"}).status_code == 400
        assert c.post("/api/sightings/20200101-000000/note", headers=HOST, json={"note": "x"}).status_code == 404


def test_sightings_of_earlier_runs_are_listed_closed_newest_first(tmp_path):
    import json

    for i, note in (("20261128-100000", None), ("20261128-110000", "second")):
        (tmp_path / i).mkdir()
        (tmp_path / i / META).write_text(json.dumps({**SIGHTING, "id": i}))
        if note:
            (tmp_path / i / NOTE).write_text(note)
    (tmp_path / "20261128-120000").mkdir()
    (tmp_path / "20261128-120000" / META).write_text("{damaged")
    with TestClient(sighting_app(tmp_path)) as c:
        got = c.get("/api/sightings", headers=HOST).json()["sightings"]
        assert [(s["id"], s["open"], s["note"]) for s in got] == [("20261128-110000", False, "second"), ("20261128-100000", False, "")]


def test_no_sightings_without_the_spotter():
    with TestClient(app()) as c:
        assert c.get("/api/sightings", headers=HOST).json() == {"sightings": []}
        assert c.get("/api/sightings/20261128-143150/0.jpg", headers=HOST).status_code == 404
