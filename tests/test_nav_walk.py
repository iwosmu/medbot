"""Real walks from the panel (nav/walk.py): the rules, the check against the odometry, the routes.

The end-to-end runs (medbot itself, the stand-in robot, the routes and the socket) are at the end:
nav.bench_walk's cases arrive, diverge and off.
"""

import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from medbot.app import create_app
from medbot.lite3 import Lite3Link
from medbot.nav import walk as wk
from medbot.nav.floor import FloorMap
from medbot.nav.follower import Outcome
from medbot.nav.pose import MapAnchor, Pose2D, PoseSample
from test_drive import FakeCerber

ROOT = Path(__file__).resolve().parents[1]
RECORDING = ROOT / "tests" / "fixtures" / "walk-2026-11-28-pose-cut.jsonl"
BASE = "http://127.0.0.1:8000"


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Phone:
    """Stands in for nav.phone.PlacedPhone."""

    name, max_age_s = "test phone", 0.5

    def __init__(self, clock, pose=Pose2D(1.0, 1.0, 0.0), ok=True, front=5.0, quality="normal"):
        self.clock, self.pose, self.ok, self.front, self.quality = clock, pose, ok, front, quality
        self.why_not, self.at, self.placed = None, None, True

    def latest(self):
        if not self.placed:
            self.why_not = 'the phone is not placed on the map: press "The phone is here"'
            return None
        at = self.clock() if self.at is None else self.at
        return PoseSample(self.pose, at, ok=self.ok, quality=self.quality, frame="map", front_m=self.front)

    def anchor(self):
        return MapAnchor(Pose2D(0, 0, 0), Pose2D(0, 0, 0), "map")


class Odom:
    """Stands in for nav.odom.RobotOdom: placed and fresh at a map position."""

    def __init__(self, clock, xy=(1.0, 1.0)):
        self.clock, self.xy, self.fresh = clock, xy, True

    def state(self, now):
        return "fresh" if self.fresh else "stale"

    def map_pose(self):
        return None if self.xy is None else (*self.xy, 0.0)

    def why_not(self, now):
        return None if self.fresh else "no odometry for 2.0 s"


class Driver:
    moving = auto = False

    def stop(self):
        return True


def room(w=6.0, h=4.0, res=0.05) -> FloorMap:
    """Open floor, w x h metres, its edge a wall."""
    floor = np.ones((round(h / res), round(w / res)), dtype=bool)
    return FloorMap(floor, np.zeros_like(floor), res, (0.0, 0.0), "test room")


def a_walk(rules=wk.WalkRules(allowed=True), **kw):
    clock = Clock()
    log = []
    w = wk.RealWalk(Driver(), room(), None, None, rules, emit=lambda k, d: log.append((k, d)), clock=clock)
    w.source = kw.get("phone") or Phone(clock)
    w.odom = kw.get("odom")
    return w, clock, log


def plan(w, x, y):
    return asyncio.run(w.make_plan(x, y))


# --- the check against the odometry -----------------------------------------------


def test_the_check_stops_when_the_two_are_apart():
    c = wk.CrossCheck(wk.WalkRules())
    for i in range(10):  # 0.1 m apart and walking together
        assert c.add((i * 0.1, 0.0), (i * 0.1, 0.1)) is None
    why = c.add((1.0, 0.0), (1.0, 0.55))
    assert why == "the phone and the odometry disagree by 0.55 m (limit 0.50 m)"


def test_the_check_stops_when_one_walks_less_than_half_of_the_other_over_a_metre():
    """The odometry walks on the spot (back and forth by 10 cm) while the phone walks a metre: close together, but not the same walk."""
    c = wk.CrossCheck(wk.WalkRules(gap_m=5.0))
    why = None
    for i in range(1, 60):
        why = c.add((i * 0.03, 0.0), (0.1 * (i % 2), 0.0))
        if why:
            break
    assert why is not None and why.startswith("over the last 1.") and "the phone says the robot walked" in why
    assert c.gap_m < 5.0


def test_on_the_real_walk_of_2026_11_28_the_check_stops_when_the_two_drift_apart():
    """The walk out and back with the phone on the robot, both placed: the gap grew to 0.55 m on the way out."""
    rows = [json.loads(line) for line in RECORDING.read_text().splitlines()]
    assert "192.168" not in RECORDING.read_text()  # no address in the fixture

    def stops_at(rules):
        c = wk.CrossCheck(rules)
        for r in rows:
            p, o = r["phone"]["pose"], r["robot"]["pose"]
            if p and o and r["phone"]["state"] == "ok" and r["robot"]["state"] == "fresh":
                why = c.add((p["x"], p["y"]), (o["x"], o["y"]))
                if why:
                    return r["t"], why
        return None, None

    t, why = stops_at(wk.WalkRules())
    assert 20 < t < 26 and why.startswith("the phone and the odometry disagree by 0.5")
    assert stops_at(wk.WalkRules(gap_m=0.7)) == (None, None)  # with more room the walk out and back passes: the ratio rule stays quiet


# --- the margin that grows with the walk -----------------------------------------------


def test_the_margin_grows_with_the_distance_walked():
    floor = room()
    near = [(0.5 + 0.1 * i, 2.0) for i in range(11)]  # 1 m along the middle of the room
    assert wk.tight_spot(floor, near, 0.46, 0.25) is None
    far = [(0.6 + 0.1 * i, 2.0) for i in range(48)] + [(5.3, 2.0 + 0.1 * i) for i in range(1, 12)]  # 4.7 m, then 1.1 m toward the north wall
    at, room_m, need = wk.tight_spot(floor, far, 0.46, 0.25)
    assert 3.5 < at < 6.0 and room_m < need  # the east wall comes first: 1.4 m of room 4 m into the walk, 1.46 m needed and need == pytest.approx(0.46 + 0.25 * at)


# --- plan and start: what is refused --------------------------------------------------


def test_a_turn_on_the_spot_has_the_refusals_of_a_start():
    w, _, log = a_walk(wk.WalkRules())
    with pytest.raises(wk.Refused, match="--allow-walk"):
        w.turn(0.0, "page")
    assert log[-1] == ("walk.refused", {"turn": True, "reason": log[-1][1]["reason"], "source": "real"})
    w, _, log = a_walk()
    with pytest.raises(wk.Refused, match="must be a number"):
        w.turn(math.nan, "page")
    w.source.front = None
    with pytest.raises(wk.Refused, match="without a depth reading"):
        w.turn(0.0, "page")
    w.source.front = 5.0
    w.driver.moving = True
    with pytest.raises(wk.Refused, match="Drive page"):
        w.turn(0.0, "page")
    assert w.state == "idle" and w.follower is None  # nothing moved


def test_off_by_default_and_says_how_to_switch_it_on():
    w, _, log = a_walk(wk.WalkRules())
    with pytest.raises(wk.Refused, match="--allow-walk"):
        plan(w, 3.0, 2.0)
    assert log[-1][0] == "walk.refused" and log[-1][1]["source"] == "real"
    assert w.snapshot()["allowed"] is False and "--allow-walk" in w.snapshot()["why_off"]


@pytest.mark.parametrize(
    "spoil, says",
    [
        (lambda w, c: setattr(w.source, "placed", False), "not placed"),
        (lambda w, c: setattr(w.source, "at", c.now - 0.8), "0.8 s old"),
        (lambda w, c: (setattr(w.source, "ok", False), setattr(w.source, "quality", "limited:insufficient_features")), "tracking is limited"),
        (lambda w, c: setattr(w.source, "front", None), "no reading ahead from the phone"),
        (lambda w, c: setattr(w, "odom", Odom(c, (1.0, 1.7))), "disagree by 0.70 m"),
    ],
)
def test_a_plan_is_refused_with_the_reason(spoil, says):
    w, clock, log = a_walk()
    spoil(w, clock)
    with pytest.raises(wk.Refused, match=says):
        plan(w, 3.0, 2.0)
    assert w.state == "idle" and w.plan is None and log[-1][0] == "walk.refused"


@pytest.mark.parametrize(
    "goal, says",
    [
        ((5.8, 2.0), "goal blocked"),  # 0.2 m from the wall: no room for the robot
        ((3.0, 9.0), "goal off the map"),
        ((5.2, 3.0), "the path passes"),  # 4.4 m away, 1 m from the walls: the growing margin
    ],
)
def test_a_goal_without_room_is_refused(goal, says):
    w, _, _ = a_walk()
    with pytest.raises(wk.Refused, match=says):
        plan(w, *goal)


def test_a_refused_click_drops_the_plan_before_it():
    # "Walk here" must never walk to a goal the operator clicked before.
    w, _, _ = a_walk()
    plan(w, 3.0, 2.0)
    with pytest.raises(wk.Refused, match="goal blocked"):
        plan(w, 5.8, 2.0)
    assert w.plan is None and w.state == "idle"


def test_a_path_longer_than_the_cap_is_refused():
    w, _, _ = a_walk(wk.WalkRules(allowed=True, max_plan_m=1.5, margin_per_m=0.0))
    with pytest.raises(wk.Refused, match="longer than the 1.5 m"):
        plan(w, 3.0, 2.0)


def test_a_plan_says_where_and_how_far_and_is_logged_as_real():
    w, _, log = a_walk()
    p = plan(w, 3.0, 2.0)
    assert p["id"] == 1 and p["length_m"] == pytest.approx(math.dist((1.0, 1.0), (3.0, 2.0)), abs=0.05)
    assert p["path"][0] == [1.0, 1.0] and p["path"][-1] == [3.0, 2.0]
    assert log[-1] == ("walk.planned", {"id": 1, "x": 3.0, "y": 2.0, "length_m": p["length_m"], "source": "real"})
    assert w.snapshot()["state"] == "planned" and w.snapshot()["plan"]["goal"] == {"x": 3.0, "y": 2.0}


@pytest.mark.parametrize(
    "spoil, says",
    [
        (lambda w, c: w.plan.update(id=99), "that plan is gone"),
        (lambda w, c: setattr(c, "now", c.now + 61), "s old: click the goal again"),
        (lambda w, c: setattr(w.source, "pose", Pose2D(1.4, 1.0, 0.0)), "0.40 m from where the plan starts"),
        (lambda w, c: setattr(w.driver, "moving", True), "Drive page"),
        (lambda w, c: setattr(w.source, "front", None), "no reading ahead from the phone"),
    ],
)
def test_a_start_is_refused_with_the_reason(spoil, says):
    w, clock, log = a_walk()
    plan(w, 3.0, 2.0)
    w.driver = Driver()
    spoil(w, clock)
    w.source.at = None
    with pytest.raises(wk.Refused, match=says):
        w.start(1, object())
    assert w.state == "planned" and log[-1][0] == "walk.refused"


# --- while it walks: the checks the follower cannot make ----------------------------------


def walking(w, clock, owner):
    w.owner, w.owner_heard, w._front_at, w.state = owner, clock.now, clock.now, "walking"


def test_a_page_that_says_nothing_for_3_s_ends_the_walk():
    w, clock, _ = a_walk()
    me = object()
    walking(w, clock, me)
    clock.now += 2.0
    w.heard(me)
    w.heard(object())  # another page's ping does not count
    clock.now += 2.9
    assert w.check() is None
    clock.now += 0.2
    assert w.check() == ("the page that started the walk said nothing for 3 s", Outcome.CANCELLED)


def test_a_missing_depth_reading_for_a_second_stops_the_walk():
    w, clock, _ = a_walk()
    walking(w, clock, None)
    w.owner_heard = 1e9
    w.source.front = None
    clock.now += 0.9
    assert w.check() is None
    clock.now += 0.2
    why, outcome = w.check()
    assert "no reading ahead from the phone, for 1 s" in why and outcome == Outcome.BLOCKED


def test_the_odometry_stopping_mid_walk_stops_the_walk():
    w, clock, _ = a_walk(odom=None)
    w.odom = Odom(clock)
    walking(w, clock, None)
    w.owner_heard = 1e9
    w.cross = wk.CrossCheck(w.rules)
    assert w.check() is None
    w.odom.fresh = False
    why, outcome = w.check()
    assert why.startswith("the odometry stopped (no odometry for 2.0 s)") and outcome == Outcome.LOST_POSE


# --- the routes --------------------------------------------------------------------------


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def test_without_allow_walk_the_routes_refuse_and_say_how(cerber, tmp_path):
    app = create_app(Lite3Link("127.0.0.1", cerber.port, auto_mode=False), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url=BASE) as client:
        w = client.get("/api/walk").json()["walk"]
        assert w["allowed"] is False and "--allow-walk" in w["why_off"] and w["state"] == "idle"
        r = client.post("/api/walk/plan", json={"x": 1, "y": 2})
        assert r.status_code == 409 and "--allow-walk" in r.json()["detail"]
        assert client.post("/api/walk/plan", json={"x": "1", "y": 2}).status_code == 422
        cerber.drain()
        assert client.post("/api/walk/stop").json()["stopped"] is False and cerber.drain()  # a stop goes out all the same
        with client.websocket_connect("/ws/walk", headers={"Host": "127.0.0.1:8000"}) as ws:
            assert ws.receive_json()["t"] == "walk"
            ws.send_text(json.dumps({"t": "go", "id": 1}))
            m = ws.receive_json()
            while m["t"] == "walk":
                m = ws.receive_json()
            assert m == {"t": "refused", "reason": "real walks are off: start medbot with --allow-walk"}


def test_the_walk_routes_are_behind_the_host_and_origin_guard(cerber):
    app = create_app(Lite3Link("127.0.0.1", cerber.port, auto_mode=False), "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url=BASE) as client:
        for method, path in [("GET", "/api/walk"), ("POST", "/api/walk/plan"), ("DELETE", "/api/walk/plan"), ("POST", "/api/walk/stop")]:
            assert client.request(method, path, headers={"Origin": "https://evil.example"}).status_code == 403, path
            assert client.request(method, path, headers={"Host": "evil.example"}).status_code == 403, path
        with client.websocket_connect("/ws/walk", headers={"Host": "127.0.0.1:8000", "Origin": "https://evil.example"}) as ws:
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 4403


# --- end to end: medbot, the stand-in robot, the routes ------------------------------------


def test_the_bench_walks_the_stand_in_through_the_routes(tmp_path):
    """python -m medbot.nav.bench_walk: the robot arrives; the odometry reading long stops it; off by default."""
    from medbot.nav import bench_walk

    results = {r["case"]: r for r in asyncio.run(bench_walk.run(["arrive", "diverge", "off"], tmp_path))}
    a = results["arrive"]
    assert a["outcome"] == "arrived" and a["true_to_goal_m"] < 0.2 and a["moved_after_the_end_m"] < 0.02
    assert a["true_top_speed"][0] <= 0.31 and a["true_top_speed"][1] == 0.0 and a["stand_sit_frames"] == 0
    assert [k for k, _ in a["mission_log"]] == ["walk.planned", "walk.started", "walk.ended"] and all(d["source"] == "real" for _, d in a["mission_log"])
    d = results["diverge"]
    assert d["outcome"] == "lost pose" and d["reason"].startswith("the phone and the odometry disagree by") and d["moved_after_the_end_m"] < 0.02
    assert results["off"]["outcome"] == "refused" and "--allow-walk" in results["off"]["reason"]


def test_the_bench_says_why_it_is_not_ready_and_takes_a_tcp_port_for_the_page(tmp_path):
    """CI once had "not ready" with no reason. A medbot that exits (a taken port, say) is named at once, with its log."""
    import socket
    import subprocess
    import sys

    import httpx

    from medbot.nav import bench, bench_walk

    log_file = tmp_path / "medbot.log"
    with log_file.open("w") as log:
        gone = subprocess.Popen([sys.executable, "-c", "import sys; print('ERROR: [Errno 98] address already in use', file=sys.stderr); sys.exit(1)"], stderr=log)
        gone.wait(10)

    async def go():
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{bench.free_port(socket.SOCK_STREAM)}", timeout=0.5) as http:
            return await bench_walk.ready(http, gone, log_file, seconds=5)

    assert asyncio.run(go()) == "medbot exited with code 1: ERROR: [Errno 98] address already in use"
    port = bench.free_port(socket.SOCK_STREAM)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", port))  # free for a TCP listener, which is what the page needs


# --- a new map from the phone, another saved place ----------------------------------------


def test_after_a_scan_a_new_map_refuses_plan_and_start_and_stops_a_walk(tmp_path):
    """phonescan.py makes a new map while medbot runs and places the phone on it. The walk's floor and the
    panel are still the old map's: the walk must not plan on one frame with poses in another."""
    from medbot import phonescan
    from test_twin_proof import house, write_map

    old = write_map(tmp_path, house(), "old")
    current = phonescan.CurrentMap()  # as __main__ wires it: walk.map_now = lambda: scan.current.file
    w, clock, log = a_walk()
    w.map_file, w.map_now = old, lambda: current.file
    assert w.why_off() is None and plan(w, 3.0, 2.0)["id"] == 1  # no scan yet: the --map one is in use

    new = write_map(tmp_path, house(), "new")
    current.use(new)
    says = f"a new map came from the phone: restart medbot with --map {new}"
    assert w.why_off() == says and w.snapshot()["why_off"] == says
    with pytest.raises(wk.Refused, match="a new map came from the phone"):
        w.start(1, object())
    with pytest.raises(wk.Refused, match="a new map came from the phone"):
        plan(w, 3.0, 2.0)
    assert log[-1][0] == "walk.refused"
    walking(w, clock, None)
    w.owner_heard = 1e9
    assert w.check() == (says, Outcome.LOST_POSE)

    # Restarted with --map of the new map: the same file is not a new map.
    w.map_file = new
    assert w.why_off() is None and w.check() is None


def test_a_pose_in_another_saved_place_than_the_map_refuses_and_stops():
    from types import SimpleNamespace

    here, there = "3f2504e0-4f89-41d3-9a0c-0305e82c3301", "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"
    w, clock, _ = a_walk()
    w.map_place = here
    w.phone = SimpleNamespace(tracker=SimpleNamespace(pose=SimpleNamespace(place=here)))
    assert plan(w, 3.0, 2.0)["id"] == 1
    w.phone.tracker.pose.place = None  # a pose that names no place: the tracker decides, as before
    assert w.other_place() is None
    w.phone.tracker.pose.place = there
    with pytest.raises(wk.Refused, match=r"another saved place \(9b1deb4d\) than the map the walk plans on \(3f2504e0\)"):
        plan(w, 3.0, 2.0)
    w.phone.tracker.pose.place = here
    plan(w, 3.0, 2.0)
    w.phone.tracker.pose.place = there
    with pytest.raises(wk.Refused, match="another saved place"):
        w.start(2, object())
    walking(w, clock, None)
    w.owner_heard = 1e9
    why, outcome = w.check()
    assert "another saved place" in why and outcome == Outcome.LOST_POSE


def test_medbot_gives_the_walk_its_map_and_the_maps_saved_place(tmp_path):
    from test_twin_proof import house, write_map

    place = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
    yml = write_map(tmp_path, house())
    yml.write_text(yml.read_text() + f"medbot_place:\n  frame: arkit_world\n  saved_place: true\n  place: {place}\n")
    link = Lite3Link("127.0.0.1", 9, auto_mode=True)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=yml, data_dir=tmp_path / "m", walk_rules=wk.WalkRules(allowed=True))
    w = app.state.walk
    assert w.map_file == yml and w.map_place == place and w.map_now is None
