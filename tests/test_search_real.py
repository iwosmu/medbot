"""The real search (search/real.py) with a stand-in walk, camera and detector. Nothing here moves a robot.

The stand-in walk keeps the RealWalk's shape (make_plan, start, stop, state, result, pose_now) and walks
each leg at once. The end-to-end run (medbot, the stand-in robot, a recorded camera picture) is the bench:
python -m medbot.nav.bench_walk --case search.
"""

import asyncio
import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.floor import FloorMap
from medbot.nav.planner import GridPlanner
from medbot.nav.pose import Pose2D
from medbot.nav.walk import Refused, WalkRules
from medbot.search import locate
from medbot.search.real import FOUND, RealSearch, SearchRules, along

W, H = 900, 506
BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}


def room(w=8.0, h=5.0, res=0.05) -> FloorMap:
    """Open floor, w x h metres, its edge a wall, and a wall across the middle with a door at the bottom."""
    floor = np.ones((round(h / res), round(w / res)), dtype=bool)
    occupied = np.zeros_like(floor)
    occupied[:, :2] = occupied[:, -2:] = occupied[:2, :] = occupied[-2:, :] = True
    occupied[: round(3.4 / res), round(4.0 / res) : round(4.1 / res)] = True  # the wall from the top to y = 1.6
    floor &= ~occupied
    return FloorMap(floor, occupied, res, (0.0, 0.0), "test room")


class Driver:
    moving = auto = False

    def __init__(self):
        self.stops = 0

    def stop(self):
        self.stops += 1
        return True


class Walk:
    """Stands in for nav.walk.RealWalk: every leg is planned, started and walked at once to its end."""

    def __init__(self, floor=None, pose=Pose2D(1.0, 1.0, 0.0)):
        self.floor, self.planner, self.driver = floor or room(), GridPlanner(), Driver()
        self.state, self.plan, self.result, self.pose, self._front = "idle", None, None, pose, 5.0
        self.off, self.pose_why, self.refuse_over_m, self.end_with = None, None, None, None
        self.legs, self.owner, self._ids, self._task = [], None, 0, None

    def why_off(self):
        return self.off

    def pose_now(self):
        if self.pose_why:
            raise Refused(self.pose_why)
        return self.pose

    async def make_plan(self, x, y):
        length = math.dist((self.pose.x, self.pose.y), (x, y))
        if self.refuse_over_m is not None and length > self.refuse_over_m:
            raise Refused("the path passes 0.50 m from what is not floor")
        self._ids += 1
        self.plan, self.state = {"id": self._ids, "goal": (x, y), "length_m": length}, "planned"
        return self.plan

    def start(self, plan_id, owner):
        assert self.state == "planned" and plan_id == self.plan["id"]
        self.state, self.owner, self.result = "walking", owner, None
        self.legs.append(((self.pose.x, self.pose.y), self.plan["goal"]))
        self._task = asyncio.get_running_loop().create_task(self._walk(self.plan["goal"]))

    async def _walk(self, goal):
        await asyncio.sleep(0.03)
        x0, y0 = self.pose.x, self.pose.y
        self.pose = Pose2D(goal[0], goal[1], math.atan2(goal[1] - y0, goal[0] - x0))
        await asyncio.sleep(0.03)
        if self.state == "walking":
            self.result = {"outcome": "arrived", "reason": "arrived"} if self.end_with is None else self.end_with
            self.state = "ended"

    def stop(self, why, outcome=None):
        if self.state != "walking":  # as RealWalk: no walk, no stop sent (the plan is forgotten)
            return False
        self.driver.stop()
        self._task.cancel()
        self.result, self.state = {"outcome": "cancelled", "reason": why}, "ended"
        return True


class Frames:
    def __init__(self, clock):
        self.clock, self.fresh = clock, True

    def start(self):
        pass

    def stop(self):
        pass

    def latest(self):
        return np.zeros((H, W, 3), np.uint8), self.clock() - (0 if self.fresh else 10)


class Box:
    def __init__(self, x0, y0, x1, y1, score=0.8):
        self.x0, self.y0, self.x1, self.y1, self.score = x0, y0, x1, y1, score


class Detector:
    """Sees a person 2 m straight ahead when `when(pose)` says so."""

    last_ms = 78.0

    def __init__(self, walk, when):
        self.walk, self.when = walk, when

    def detect(self, frame):
        if not self.when(self.walk.pose):
            return []
        cam = locate.Camera()
        foot = H / 2 + cam.focal(W) * cam.height_m / 2.0
        return [Box(W / 2 - 50, 200, W / 2 + 50, foot)]


def a_search(rules=SearchRules(allowed=True, look_every_s=0.005), sees=lambda pose: False, walk=None, link=None):
    walk = walk or Walk()
    log, reports = [], []
    clock = __import__("time").monotonic
    frames = Frames(clock)

    def report(find):
        reports.append(find)
        return {"id": f"c{len(reports)}"}

    s = RealSearch(walk, lambda: frames, lambda: Detector(walk, sees), rules, emit=lambda k, d: log.append((k, d)), report=report, link=link)
    return s, walk, frames, log, reports


async def finish(s, limit=10.0):
    await asyncio.wait_for(s.task, limit)


def kinds(log):
    return [k for k, _ in log]


# --- what is refused ------------------------------------------------------------------


def test_off_by_default_and_says_how_to_switch_it_on():
    s, *_, log, _ = a_search(rules=SearchRules())
    with pytest.raises(Refused, match="--allow-search"):
        asyncio.run(s.make_plan())
    assert log[-1][0] == "search.refused" and log[-1][1]["source"] == "real"


def test_the_walks_own_reason_and_a_missing_detector_refuse_it():
    s, walk, *_ = a_search()
    walk.off = "real walks are off: start medbot with --allow-walk"
    with pytest.raises(Refused, match="--allow-walk"):
        asyncio.run(s.make_plan())
    walk.off = None

    def no_model():
        raise FileNotFoundError("no model at .tools/models/yolox_s.onnx: run scripts/get-person-model.sh")

    s._detector_of = no_model
    with pytest.raises(Refused, match="no person detector: no model"):
        asyncio.run(s.make_plan())
    assert "get-person-model.sh" in s.snapshot()["why_off"]


def test_the_start_needs_the_plan_the_operator_saw_and_the_robot_where_it_was():
    async def go():
        s, walk, *_ = a_search()
        plan = await s.make_plan()
        assert plan["points"] and plan["covered"] >= 0.9 and walk.state == "idle"  # a plan moves nothing
        with pytest.raises(Refused, match="plan is gone"):
            s.start(plan["id"] + 1, "page")
        walk.pose = Pose2D(1.5, 1.0, 0.0)
        with pytest.raises(Refused, match="0.50 m from where the search plan starts"):
            s.start(plan["id"], "page")
        walk.pose = Pose2D(1.0, 1.0, 0.0)
        s.plan["at"] -= 61
        with pytest.raises(Refused, match="61 s old"):
            s.start(plan["id"], "page")

    asyncio.run(go())


# --- the mission -------------------------------------------------------------------------


def test_with_nobody_there_it_walks_every_viewpoint_in_legs_of_at_most_2_m_and_comes_back():
    async def go():
        s, walk, _, log, reports = a_search()
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await finish(s)
        return s, walk, plan, log, reports

    s, walk, plan, log, reports = asyncio.run(go())
    assert s.state == "done" and reports == [] and s.found is None
    assert all(math.dist(a, b) <= 2.0 + 1e-6 for a, b in walk.legs)
    assert len(walk.legs) >= len(plan["points"])
    assert math.dist((walk.pose.x, walk.pose.y), (1.0, 1.0)) <= 0.3  # back where it started
    assert kinds(log) == ["search.planned", "search.started", "search.returning", "search.returned"]
    assert all(d["source"] == "real" for _, d in log)
    assert walk.owner == "page"  # every leg belongs to the page that confirmed


def test_a_person_seen_stops_the_leg_is_reported_at_once_while_the_link_is_fresh_and_it_goes_back_to_the_start():
    async def go():
        s, walk, _, log, reports = a_search(sees=lambda pose: pose.x > 4.5)  # in the right room
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await finish(s)
        return s, walk, log, reports

    s, walk, log, reports = asyncio.run(go())
    assert s.state == "done" and s.found is not None and s.found.seen >= locate.CONFIRM
    assert kinds(log) == ["search.planned", "search.started", "search.found", "search.reported", "search.returning", "search.returned"]
    assert len(reports) == 1 and reports[0]["radius"] == pytest.approx(s.found.radius) and "REAL robot" in reports[0]["note"]
    assert s.return_to["why"] == "where the search started"
    assert math.dist((walk.pose.x, walk.pose.y), (1.0, 1.0)) <= 0.3


class SlowWalk(Walk):
    """A walk that takes a leg in steps of 5 cm, so that a stop can come on the way."""

    async def _walk(self, goal):
        x0, y0 = self.pose.x, self.pose.y
        d = math.dist((x0, y0), goal)
        yaw = math.atan2(goal[1] - y0, goal[0] - x0)
        for i in range(1, max(1, round(d / 0.05)) + 1):
            await asyncio.sleep(0.004)
            k = min(1.0, i * 0.05 / d) if d else 1.0
            self.pose = Pose2D(x0 + (goal[0] - x0) * k, y0 + (goal[1] - y0) * k, yaw)
        if self.state == "walking":
            self.result = {"outcome": "arrived", "reason": "arrived"} if self.end_with is None else self.end_with
            self.state = "ended"


class PersonAt:
    """A detector that sees one person who lies at a fixed place: the box's foot row is where the floor is at that range."""

    last_ms = 78.0

    def __init__(self, walk, x, y, seen_from=lambda pose: True):
        self.walk, self.xy, self.seen_from = walk, (x, y), seen_from

    def detect(self, frame):
        cam, p = locate.Camera(), self.walk.pose
        if not self.seen_from(p):
            return []
        cx, cy = p.x + cam.forward_m * math.cos(p.yaw), p.y + cam.forward_m * math.sin(p.yaw)
        r = math.dist((cx, cy), self.xy)
        b = math.atan2(self.xy[1] - cy, self.xy[0] - cx) - p.yaw
        b = math.atan2(math.sin(b), math.cos(b))
        if abs(b) > math.radians(40):
            return []
        mid = W / 2 - cam.focal(W) * math.tan(b)
        foot = H / 2 + cam.focal(W) * cam.height_m / max(r, 0.05)
        return [Box(mid - 60, 200, mid + 60, min(foot, H - 1))]


def run_with_approach(keep=1.0, walk=None, link=None, during=None, person=None):
    async def go():
        w = walk or SlowWalk()
        rules = SearchRules(allowed=True, look_every_s=0.002, approach_m=keep)
        s, _, _, log, reports = a_search(rules=rules, sees=lambda pose: pose.x > 4.5, walk=w, link=link)
        if person is not None:
            s._detector_of = lambda: PersonAt(w, *person, seen_from=lambda pose: pose.x > 4.5)
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        if during is not None:
            await during(s, w)
        await finish(s)
        return s, w, log, reports

    return asyncio.run(go())


def front_to(walk, xy):
    cam = locate.Camera()
    return math.dist((walk.pose.x + cam.forward_m * math.cos(walk.pose.yaw), walk.pose.y + cam.forward_m * math.sin(walk.pose.yaw)), xy)


def test_with_an_approach_it_walks_to_the_person_stops_short_and_stays():
    person = (6.5, 2.5)
    s, walk, log, reports = run_with_approach(keep=1.0, person=person)
    assert s.state == "done" and len(reports) == 1 and s.return_to is None
    assert kinds(log) == ["search.planned", "search.started", "search.found", "search.reported", "search.approaching", "search.approached", "search.returned"]
    assert 0.85 <= front_to(walk, person) <= 1.35  # its front is about 1 m from the person: never onto the person
    assert s.approach["outcome"] == "arrived" and s.snapshot()["approach"]["keep_m"] == 1.0
    assert math.dist((walk.pose.x, walk.pose.y), (1.0, 1.0)) > 2.0  # it did not go back to its start
    assert dict(log)["search.returned"]["at_person"] is True


def test_a_find_placed_too_far_by_the_depth_reading_does_not_walk_the_robot_onto_the_person():
    """The stand-in's depth reading says 5 m: the find's place on the map is far behind the person who lies 2 to 3 m ahead."""
    person = (6.5, 2.5)
    s, walk, log, _ = run_with_approach(keep=1.0, person=person)
    assert s.found.how == "depth" and math.dist((s.found.x, s.found.y), person) > 1.5  # the map place is wrong
    assert front_to(walk, person) >= 0.85 and s.approach["by"] == "the picture now"


def test_a_person_who_comes_nearer_in_an_approach_stops_the_leg_at_the_camera_distance():
    walk, person = SlowWalk(), [6.5, 2.5]

    async def during(s, w):
        while s.state != "approaching" or w.state != "walking":
            await asyncio.sleep(0.001)
        cam = locate.Camera()  # the person is now 1.2 m ahead of the camera, on the robot's way
        person[0] = w.pose.x + (cam.forward_m + 1.2) * math.cos(w.pose.yaw)
        person[1] = w.pose.y + (cam.forward_m + 1.2) * math.sin(w.pose.yaw)

    async def go():
        rules = SearchRules(allowed=True, look_every_s=0.002, approach_m=1.0)
        s, _, _, log, reports = a_search(rules=rules, sees=lambda pose: pose.x > 4.5, walk=walk)
        det = PersonAt(walk, 0, 0, seen_from=lambda pose: pose.x > 4.5)
        det.xy = person
        s._detector_of = lambda: det
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await during(s, walk)
        await finish(s)
        return s, log

    s, log = asyncio.run(go())
    assert s.state == "done" and s.approach["outcome"] == "arrived" and "the camera sees the person" in s.approach["reason"]
    assert front_to(walk, tuple(person)) >= 0.8


def test_an_approach_from_near_enough_does_not_move():
    s, walk, log, _ = run_with_approach(keep=4.0, walk=Walk())  # the stand-in detector sees the person 2 m ahead
    assert s.state == "done" and s.approach["outcome"] == "near" and "search.approaching" not in kinds(log)


def test_the_guard_that_ends_an_approach_leg_ends_the_approach_and_not_the_search():
    async def during(s, w):
        while s.state != "approaching" or w.state != "walking":
            await asyncio.sleep(0.001)
        w._task.cancel()  # the walk's own guard ends the leg
        w.result, w.state = {"outcome": "blocked", "reason": "a person was 0.90 m ahead"}, "ended"

    s, walk, log, reports = run_with_approach(keep=0.8, person=(6.5, 2.5), during=during)
    assert s.state == "done" and s.halted is None and len(reports) == 1
    assert s.approach["outcome"] == "short" and "0.90 m ahead" in s.approach["reason"]


def test_a_stop_in_an_approach_ends_the_search_as_stopped():
    async def during(s, w):
        while s.state != "approaching" or w.state != "walking":
            await asyncio.sleep(0.001)
        s.stop("the operator")

    s, walk, log, reports = run_with_approach(keep=0.8, person=(6.5, 2.5), during=during)
    assert s.state == "stopped" and s.snapshot()["reason"] == "the operator"
    assert s.approach["outcome"] is None and len(reports) == 1


def test_with_no_fresh_link_at_the_find_it_goes_back_to_report_and_does_not_approach():
    walk = Walk()
    s, walk, log, reports = run_with_approach(walk=walk, link=lambda: walk.pose.x < 4.0)
    assert s.approach is None and s.return_to["why"] == "the last place with a fresh link" and len(reports) == 1


def test_where_the_link_is_gone_it_holds_the_find_and_walks_back_to_the_last_place_with_a_fresh_link():
    walk = Walk()
    link = lambda: walk.pose.x < 4.0  # noqa: E731  the link is gone in the right room

    async def go():
        s, _, _, log, reports = a_search(sees=lambda pose: pose.x > 4.5, walk=walk, link=link)
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await finish(s)
        return s, log, reports

    s, log, reports = asyncio.run(go())
    assert s.found is not None and len(reports) == 1
    assert kinds(log).index("search.returning") < kinds(log).index("search.reported")  # held until it was back
    assert s.return_to["why"] == "the last place with a fresh link" and s.return_to["x"] < 4.0
    assert dict(log)["search.reported"]["how"] == "back at the last place with a fresh link"


def test_stop_ends_the_search_during_a_leg_and_between_two_legs():
    async def during():
        s, walk, _, log, _ = a_search()
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await asyncio.sleep(0.01)
        assert s.stop("Stop in the panel")
        await finish(s)
        return s, walk, log

    s, walk, log = asyncio.run(during())
    assert s.state == "stopped" and s.snapshot()["reason"] == "Stop in the panel" and walk.state == "ended"
    assert kinds(log)[-1] == "search.stopped"

    async def between():
        s, walk, *_ = a_search()
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        while walk.state != "ended":  # the first leg's end
            await asyncio.sleep(0.001)
        walk.driver.stop()  # the drive page's stop, while no leg runs
        await finish(s)
        return s

    assert asyncio.run(between()).halted == "a stop came between two legs"


def test_a_leg_that_ends_for_another_reason_ends_the_search():
    async def go():
        s, walk, *_ = a_search()
        walk.end_with = {"outcome": "blocked", "reason": "something 0.9 m ahead"}
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await finish(s)
        return s

    s = asyncio.run(go())
    assert s.state == "stopped" and s.halted == "a leg ended: something 0.9 m ahead"


def test_a_leg_the_margin_refuses_is_tried_shorter_and_a_place_none_reaches_is_left_out():
    async def go(refuse_over):
        s, walk, _, log, _ = a_search()
        walk.refuse_over_m = refuse_over
        plan = await s.make_plan()
        s.start(plan["id"], "page")
        await finish(s)
        return s, walk, log

    s, walk, _ = asyncio.run(go(1.0))  # 2 m refused: 1 m legs
    assert s.state == "done" and all(math.dist(a, b) <= 1.0 + 1e-6 for a, b in walk.legs)
    s, walk, log = asyncio.run(go(0.1))  # even 0.5 m refused: every viewpoint is left out
    assert s.state == "done" and walk.legs == [] and len(s.skipped) == len(s.plan["points"]) and "search.skipped" in kinds(log)


def test_a_point_along_a_path():
    path = [(0.0, 0.0), (1.0, 0.0), (1.0, 3.0)]
    assert along(path, 0.5) == (0.5, 0.0) and along(path, 2.0) == (1.0, 1.0) and along(path, 9.0) == (1.0, 3.0)


# --- the routes -----------------------------------------------------------------------


def test_the_routes_are_off_without_allow_search_and_the_walk_socket_refuses_a_start(tmp_path):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    made = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, walk_rules=WalkRules(allowed=True))
    with TestClient(made, base_url=BASE) as client:
        state = client.get("/api/search").json()["search"]
        assert state["allowed"] is False and "--allow-search" in state["why_off"] and state["state"] == "idle"
        r = client.post("/api/search/plan")
        assert r.status_code == 409 and "--allow-search" in r.json()["detail"]
        with client.websocket_connect("/ws/walk", headers=HOST) as ws:
            ws.send_json({"t": "search", "id": 1})
            while (m := ws.receive_json())["t"] != "refused":
                pass
            assert "--allow-search" in m["reason"]
        assert client.post("/api/search/stop").json()["stopped"] is False
        kinds = [e["kind"] for e in client.get("/api/events").json()["events"]]
        assert "search.refused" in kinds
