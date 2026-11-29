"""/api/links (src/medbot/links.py): each state of each link, old values, nothing set up, and the route's guard.

The phone, the odometry, the scan listener and the command link are medbot's own objects, fed here with a
clock the test holds. MediaMTX and the internet are stand-ins: no test reaches either.
"""

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from medbot import links as lk
from medbot import phonepose as pp
from medbot import phonescan as ps
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav import odom as od

ROOT = Path(__file__).resolve().parents[1]
ROWS = [json.loads(x) for x in (ROOT / "tests" / "fixtures" / "legodom-2026-11-28-cut.jsonl").read_text().splitlines() if x.startswith("{")]
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
HOST = {"Host": "127.0.0.1:8000"}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeVideo:
    def __init__(self, **detail):
        self.d = detail

    async def detail(self):
        return self.d


def command_link(**kw):
    return Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, **kw, insecure=True)


def made(*, lite3=None, link_ok=None, video=None, video_on=True, phone=None, robot=None, scan=None, network=None, clock=None):
    return lk.Links(lite3 or command_link(), SimpleNamespace(link_ok=link_ok), video or FakeVideo(ok=True, streaming=False, viewers=0, lost=None),
                    video_on=video_on, phone=phone, robot=robot, scan=scan, network=network, clock=clock or time.monotonic)  # fmt: skip


def snap(links) -> dict:
    out = asyncio.run(links.snapshot())
    return out | {"by": {i["id"]: i for i in out["links"]}}


def one(links, id) -> dict:
    return snap(links)["by"][id]


# --- nothing set up ----------------------------------------------------------------------------


def test_nothing_set_up_says_off_for_each_and_unknown_for_the_controller():
    s = snap(made(video_on=False))
    assert [i["id"] for i in s["links"]] == list(lk.ORDER)
    states = {i["id"]: i["state"] for i in s["links"]}
    assert states == {"controller": "unknown", "watchdog": "off", "camera": "off", "phone": "off", "odometry": "off", "scan": "off", "internet": "off"}
    for i in s["links"]:
        expected = {"id", "name", "end", "state", "word", "number", "detail", "todo", "since_s"} | ({"source"} if i["id"] == "camera" else set())
        assert set(i) == expected
        assert i["state"] != "up" and i["word"] and i["detail"]
    assert s["by"]["camera"]["source"] == "none"
    assert s["by"]["controller"]["word"] == "sent, no answer expected"  # medbot sends; nothing comes back: never green
    assert s["first"] is None  # nothing is down: "off" and "unknown" are not alarms


def test_the_route_answers_fresh_and_only_to_medbots_own_page():
    app = create_app(command_link(), "rtsp://127.0.0.1:1/x", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        r = client.get("/api/links", headers=HOST)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert {i["id"]: i["state"] for i in r.json()["links"]}["camera"] == "off"
        for evil in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}):
            assert client.get("/api/links", headers={**HOST, **evil}).status_code == 403


def test_the_scan_listener_is_known_after_phonescan_mounts(tmp_path):
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    scan = ps.PhoneScan(ps.listen("127.0.0.1:0"), phone, tmp_path / "scans", tmp_path / "maps")
    try:
        app = create_app(command_link(), "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=phone, data_dir=tmp_path / "data")
        ps.mount(app, app.state.panel, scan)
        assert app.state.links.scan is scan
    finally:
        scan.sock.close()
        phone.sock.close()


# --- the controller ------------------------------------------------------------------------------


def test_the_controller_on_the_robots_network_is_unknown_not_up():
    c = one(made(), "controller")
    assert c["state"] == "unknown" and c["number"] == "127.0.0.1:9" and "--relay" in c["todo"]


def test_the_controller_from_the_wrong_network_is_down():
    c = one(made(lite3=command_link(robot_net="10.99.0.0/24")), "controller")
    assert c["state"] == "down" and c["word"] == "wrong network" and "robot's wifi" in c["todo"]


def test_a_command_that_did_not_leave_is_down():
    k = command_link()
    k.last_error = "network is unreachable"
    c = one(made(lite3=k, link_ok=False), "controller")
    assert c["state"] == "down" and "network is unreachable" in c["detail"]


def test_no_route_at_all_is_down(monkeypatch):
    def no_route(host, port):
        raise OSError("no route")

    monkeypatch.setattr(lk, "source_for", no_route)
    c = one(made(), "controller")
    assert c["state"] == "down" and c["word"] == "no route"


def test_through_the_watchdog_the_controller_is_still_unknown():
    c = one(made(lite3=command_link(relay=True)), "controller")
    assert c["state"] == "unknown" and "through the watchdog" in c["detail"] and c["todo"] is None


# --- the watchdog -------------------------------------------------------------------------------------


@pytest.mark.parametrize("age, state", [(None, "down"), (0.2, "up"), (5.0, "stale"), (30.0, "down")])
def test_the_watchdog_by_the_age_of_its_last_answer(age, state):
    k = command_link(relay=True)
    if age is not None:
        k.acked_at = time.monotonic() - age
    w = one(made(lite3=k), "watchdog")
    assert w["state"] == state
    assert (w["todo"] is None) == (state == "up")


def test_no_relay_no_watchdog():
    assert one(made(), "watchdog")["state"] == "off"


# --- the camera --------------------------------------------------------------------------------------


@pytest.mark.parametrize("detail, state, word", [
    ({"ok": False, "detail": "MediaMTX is missing: run ./scripts/get-mediamtx.sh"}, "down", "no video server"),
    ({"ok": False, "detail": "MediaMTX is not answering"}, "down", "no video server"),
    ({"ok": True, "streaming": True, "viewers": 2, "lost": 7}, "up", "connected"),
    ({"ok": True, "streaming": True, "viewers": 1, "lost": None}, "up", "connected"),
    ({"ok": True, "streaming": False, "viewers": 0, "lost": None}, "unknown", "opens when watched"),
    ({"ok": True, "streaming": False, "viewers": 1, "lost": None}, "down", "not connected"),
])  # fmt: skip
def test_the_camera_by_what_mediamtx_says(detail, state, word):
    c = one(made(video=FakeVideo(**detail)), "camera")
    assert (c["state"], c["word"]) == (state, word)
    if detail.get("lost") is not None:
        assert c["number"] == "2 watching · 7 packets lost"
    if "missing" in detail.get("detail", ""):
        assert "get-mediamtx" in c["todo"]


def test_no_video_no_camera():
    assert one(made(video_on=False), "camera")["state"] == "off"


def test_the_video_status_keeps_its_old_shape_for_the_drive_page():
    from medbot.video import Video

    v = Video("rtsp://127.0.0.1:1/x")
    v.problem = "MediaMTX is missing: run ./scripts/get-mediamtx.sh"
    assert asyncio.run(v.status()) == {"ok": False, "detail": v.problem}


# --- the odometry ---------------------------------------------------------------------------------


def odometry(clock, rows=ROWS[:40]):
    o = od.RobotOdom(clock=clock)
    w0 = rows[0]["wall"]
    for r in rows:
        clock.t = 1000.0 + r["wall"] - w0
        o.feed(json.dumps(r), clock.t)
    return o


def test_the_odometry_fresh_then_late_then_down():
    clock = Clock()
    links = made(robot=odometry(clock), clock=clock)
    o = one(links, "odometry")
    assert o["state"] == "up" and o["number"].endswith("s ago")
    clock.t += 3.0  # three seconds with no line: never up from an old value
    assert one(links, "odometry")["state"] == "stale"
    clock.t += 30.0
    assert one(links, "odometry")["state"] == "down"


def test_odometry_set_up_but_nothing_came_is_down():
    o = one(made(robot=od.RobotOdom("-")), "odometry")
    assert o["state"] == "down" and "jetson_odom_reader" in o["todo"]


def test_odometry_whose_source_ended_is_down():
    r = od.RobotOdom("cmd:true")
    r.ended = "the command ended (exit 1)"
    o = one(made(robot=r), "odometry")
    assert o["state"] == "down" and "the command ended" in o["detail"]


# --- the phone ----------------------------------------------------------------------------------------


def a_phone(clock):
    return pp.PhonePose(pp.listen("127.0.0.1:0"), clock=clock)


def feed(phone, clock, n=30, **changes):
    for i in range(n):
        clock.t += 1 / 30
        msg = {"v": 1, "t": "pose", "seq": i, "session": SESSION, "ts": clock.t, "wall": 1795875000.25 + clock.t,
               "p": [0.1, -0.2, 0.3], "q": [0.0, 0.0, 0.0, 1.0], "track": "normal", "map": "none"} | changes  # fmt: skip
        phone.tracker.feed(json.dumps(msg).encode(), clock.t, "127.0.0.1")


def test_the_phone_waiting_says_which_port_to_type():
    clock = Clock()
    phone = a_phone(clock)
    try:
        p = one(made(phone=phone, clock=clock), "phone")
        assert p["state"] == "down" and phone.address.rsplit(":", 1)[1] in p["todo"]
    finally:
        phone.sock.close()


def test_the_phone_up_then_late_then_down():
    clock = Clock()
    phone = a_phone(clock)
    try:
        feed(phone, clock)
        links = made(phone=phone, clock=clock)
        p = one(links, "phone")
        assert p["state"] == "up" and p["number"].startswith("30/s") and "from 127.0.0.1" in p["detail"]
        clock.t += 1.0  # past the phone's own 0.5 s: stale at once, not "up" from an old pose
        assert one(links, "phone")["state"] == "stale"
        clock.t += 30.0
        assert one(links, "phone")["state"] == "down"
    finally:
        phone.sock.close()


def test_the_phone_with_limited_tracking_is_late_not_up():
    clock = Clock()
    phone = a_phone(clock)
    try:
        feed(phone, clock, track="limited:insufficient_features")
        p = one(made(phone=phone, clock=clock), "phone")
        assert (p["state"], p["word"]) == ("stale", "tracking limited") and "insufficient_features" in p["detail"]
    finally:
        phone.sock.close()


# --- the scan listener -------------------------------------------------------------------------------


def test_the_scan_listener(tmp_path):
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    scan = ps.PhoneScan(ps.listen("127.0.0.1:0"), phone, tmp_path / "scans", tmp_path / "maps")
    try:
        s = one(made(phone=phone, scan=scan), "scan")
        assert (s["state"], s["word"], s["number"]) == ("up", "listening", None) and "No scan came yet" in s["detail"]
        scan.last = {"t": "done", "at": time.time() - 90}
        s = one(made(phone=phone, scan=scan), "scan")
        assert s["number"] == "last 90 s ago" and "made a map" in s["detail"]
        scan.state, scan.got, scan.expected = "receiving", 1000, 4000
        assert one(made(phone=phone, scan=scan), "scan")["number"] == "1,000 of 4,000 bytes"
    finally:
        scan.sock.close()
        phone.sock.close()


def test_no_scan_option_no_scan():
    assert one(made(), "scan")["state"] == "off"


# --- the internet -------------------------------------------------------------------------------------


def internet_after_check(result, age=0.0):
    async def run():
        clock = Clock()
        net = lk.Network(clock, check=lambda: result)
        first = net.snapshot()  # starts the check
        await asyncio.sleep(0.05)
        clock.t += age
        return first, net.snapshot()

    return asyncio.run(run())


@pytest.mark.parametrize("result, state, word", [
    (("en0", True), "up", "connected"),
    (("en0", False), "down", "no internet"),
    ((None, False), "down", "no network"),
])  # fmt: skip
def test_the_internet_by_its_check(result, state, word):
    first, after = internet_after_check(result)
    assert (first["state"], first["word"]) == ("unknown", "checking")
    assert (after["state"], after["word"]) == (state, word)
    if result[0]:
        assert after["number"] == result[0]


def test_an_old_internet_check_is_not_up():
    _, after = internet_after_check(("en0", True), age=5 * lk.CHECK_S)
    assert after["state"] == "stale"


def test_the_internet_is_checked_at_most_every_check_s():
    calls = []

    async def run():
        clock = Clock()
        net = lk.Network(clock, check=lambda: calls.append(1) or ("en0", True))
        for _ in range(5):
            net.snapshot()
            await asyncio.sleep(0.02)
            clock.t += 1.0
        clock.t += lk.CHECK_S
        net.snapshot()
        await asyncio.sleep(0.02)

    asyncio.run(run())
    assert len(calls) == 2


# --- since, and the first thing to do -------------------------------------------------------------


def test_since_counts_from_the_last_change_and_first_is_the_most_urgent():
    clock = Clock()
    phone = a_phone(clock)
    try:
        links = made(phone=phone, video=FakeVideo(ok=False, detail="MediaMTX is not answering"), clock=clock)
        s = snap(links)
        assert s["by"]["phone"]["since_s"] == 0
        assert s["first"]["id"] == "camera" and s["first"]["state"] == "down"  # the camera comes before the phone in ORDER
        clock.t += 4.0
        assert snap(links)["by"]["phone"]["since_s"] == 4.0
        feed(phone, clock)
        s = snap(links)
        assert s["by"]["phone"]["state"] == "up" and s["by"]["phone"]["since_s"] == 0
    finally:
        phone.sock.close()


def test_a_late_link_is_named_when_nothing_is_down():
    clock = Clock()
    phone = a_phone(clock)
    try:
        feed(phone, clock)
        clock.t += 2.0
        s = snap(made(phone=phone, clock=clock))
        assert s["first"]["id"] == "phone" and s["by"]["phone"]["state"] == "stale"
    finally:
        phone.sock.close()


# --- camera source in /api/links (simulated view vs real camera) ----------------------------------


@pytest.mark.parametrize(
    "url, expected",
    [
        ("rtsp://127.0.0.1:8554/fake", "stand-in"),
        ("rtsp://127.0.1.1:8554/test", "stand-in"),
        ("rtsp://localhost:8554/fake", "stand-in"),
        ("rtsp://[::1]:8554/fake", "stand-in"),
        ("rtsp://192.168.2.1:8554/test", "robot"),
        ("rtsp://100.64.1.5:8554/test", "robot"),
        ("rtsp://cerber.local:8554/test", "robot"),
    ],
)
def test_camera_source_distinguishes_stand_in_and_robot(url, expected):
    v = FakeVideo(ok=True, streaming=True, viewers=1, lost=0)
    v.camera_url = url
    cam = one(made(video=v, video_on=True), "camera")
    assert cam["source"] == expected


def test_camera_source_is_none_without_video_and_robot_when_url_missing():
    v = FakeVideo(ok=True, streaming=False, viewers=0, lost=None)
    assert one(made(video=v, video_on=False), "camera")["source"] == "none"
    assert one(made(video=v, video_on=True), "camera")["source"] == "robot"


def test_camera_source_over_http_api_links():
    app = create_app(command_link(), "rtsp://127.0.0.1:8554/fake", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        by = {i["id"]: i for i in client.get("/api/links", headers=HOST).json()["links"]}
        assert by["camera"]["state"] == "off" and by["camera"]["source"] == "none"
        app.state.links.video_on = True
        app.state.links.video = FakeVideo(ok=True, streaming=False, viewers=0, lost=None)
        app.state.links.video.camera_url = "rtsp://127.0.0.1:8554/fake"
        by = {i["id"]: i for i in client.get("/api/links", headers=HOST).json()["links"]}
        assert by["camera"]["source"] == "stand-in"
        app.state.links.video.camera_url = "rtsp://192.168.2.1:8554/test"
        by = {i["id"]: i for i in client.get("/api/links", headers=HOST).json()["links"]}
        assert by["camera"]["source"] == "robot"


def test_an_unknown_state_is_refused_also_under_python_O():
    with pytest.raises(ValueError, match="unknown state 'green'"):
        lk.link("x", "X", "laptop", "green")
