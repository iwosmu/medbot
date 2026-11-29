"""The real lead to safety (lead/real.py) with a stand-in walk, camera and detector. Nothing here moves a robot.

The stand-in walk keeps the RealWalk's shape (make_plan, start, turn, stop, state, result, pose_now) and walks
each leg and each turn in a short, set time. The end-to-end run (medbot, the stand-in robot, a recorded camera
picture) is the bench: python -m medbot.nav.bench_walk --case lead.
"""

import asyncio
import math
import sys
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lead.exits import Exit
from medbot.lead.machine import LeadRules
from medbot.lead.real import RealLead
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.floor import FloorMap
from medbot.nav.planner import GridPlanner
from medbot.nav.pose import Pose2D
from medbot.nav.walk import Refused
from medbot.search import locate

W, H = 900, 506
BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}
DOOR = Exit("door", "exit", "Front door", 11.0, 1.5)
CLOSET = Exit("closet", "exit", "Closet", 11.0, 4.5)  # behind a wall with no gap: no path
FAST = LeadRules(look_s=0.05, wait_s=0.2)


def corridor(res=0.05) -> FloorMap:
    """A corridor 12 m x 3 m with a closed room 12 m x 2 m above it."""
    floor = np.ones((round(6.0 / res), round(12.0 / res)), dtype=bool)
    occupied = np.zeros_like(floor)
    occupied[:, :2] = occupied[:, -2:] = occupied[:2, :] = occupied[-2:, :] = True
    occupied[round(2.6 / res) : round(2.8 / res), :] = True  # the wall at y = 3.2 to 3.4, from end to end
    floor &= ~occupied
    return FloorMap(floor, occupied, res, (0.0, 0.0), "corridor")


class Driver:
    moving = auto = False

    def __init__(self):
        self.stops = 0

    def stop(self):
        self.stops += 1
        return True


class Walk:
    """Stands in for nav.walk.RealWalk: each leg and each turn ends at its end after leg_s."""

    def __init__(self, pose=Pose2D(1.0, 1.5, 0.0), leg_s=0.03):
        self.floor, self.planner, self.driver = corridor(), GridPlanner(), Driver()
        self.state, self.plan, self.result, self.pose, self._front = "idle", None, None, pose, 2.0  # the depth: the person 2 m ahead
        self.off, self.refuse_over_m, self.end_with, self.leg_s, self.search = None, None, None, leg_s, None
        self.legs, self.turns, self.limits, self.owner, self._ids, self._task = [], [], [], None, 0, None

    def why_off(self):
        return self.off

    def pose_now(self):
        return self.pose

    async def make_plan(self, x, y):
        length = math.dist((self.pose.x, self.pose.y), (x, y))
        if self.refuse_over_m is not None and length > self.refuse_over_m:
            raise Refused("the path passes 0.50 m from what is not floor")
        self._ids += 1
        self.plan, self.state = {"id": self._ids, "goal": (x, y), "length_m": length}, "planned"
        return self.plan

    def forget_plan(self):
        self.plan, self.state = None, "idle"

    def start(self, plan_id, owner, limits=None):
        assert self.state == "planned" and plan_id == self.plan["id"]
        self.state, self.owner, self.result = "walking", owner, None
        self.legs.append(((self.pose.x, self.pose.y), self.plan["goal"]))
        self.limits.append(limits)
        goal = self.plan["goal"]
        self._task = asyncio.get_running_loop().create_task(self._move(Pose2D(goal[0], goal[1], math.atan2(goal[1] - self.pose.y, goal[0] - self.pose.x))))

    def turn(self, heading, owner, limits=None):
        assert self.state != "walking"
        self.state, self.owner, self.result = "walking", owner, None
        self.turns.append(heading)
        self.limits.append(limits)
        self._task = asyncio.get_running_loop().create_task(self._move(Pose2D(self.pose.x, self.pose.y, heading)))

    async def _move(self, to):
        await asyncio.sleep(self.leg_s)
        self.pose = to
        if self.state == "walking":
            self.result = {"outcome": "arrived", "reason": "arrived"} if self.end_with is None else self.end_with
            self.state = "ended"

    def stop(self, why, outcome=None):
        if self.state != "walking":  # as RealWalk: no walk, no stop sent
            return False
        self.driver.stop()
        self._task.cancel()
        self.result, self.state = {"outcome": "cancelled", "reason": why}, "ended"
        return True


class Frames:
    def start(self):
        pass

    def stop(self):
        pass

    def latest(self):
        return np.zeros((H, W, 3), np.uint8), time.monotonic()


class Box:
    def __init__(self, x0, y0, x1, y1, score=0.8):
        self.x0, self.y0, self.x1, self.y1, self.score = x0, y0, x1, y1, score


class Detector:
    """Sees a person 2 m straight ahead when sees() says so."""

    def __init__(self, sees):
        self.sees = sees

    def detect(self, frame):
        if not self.sees():
            return []
        cam = locate.Camera()
        foot = H / 2 + cam.focal(W) * cam.height_m / 2.0
        return [Box(W / 2 - 50, 200, W / 2 + 50, foot)]


def a_lead(sees=lambda: True, rules=FAST, exits=(DOOR,), allowed=True, walk=None, **kw):
    walk = walk or Walk()
    log = []
    lead = RealLead(walk, Frames, lambda: Detector(sees), rules, allowed=allowed, exits=lambda: (list(exits), None),
                    emit=lambda k, d: log.append((k, d)), look_every_s=0.005, **kw)  # fmt: skip
    return lead, walk, log


def kinds(log):
    return [k for k, _ in log]


async def started(lead, owner="page"):
    plan = await lead.make_plan()
    lead.start(plan["id"], owner)
    return plan


async def until(lead, state, limit=5.0):
    """Wait for the lead to be in this state, the page pinging all the while."""
    end = time.monotonic() + limit
    while lead.machine.state != state:
        lead.heard(lead.owner)
        if time.monotonic() > end:
            raise AssertionError(f"the lead is {lead.machine.state}, not {state}")
        await asyncio.sleep(0.003)


async def finish(lead, limit=10.0):
    end = time.monotonic() + limit
    while not lead.task.done():
        lead.heard(lead.owner)
        if time.monotonic() > end:
            raise AssertionError(f"the lead is still {lead.machine.state}")
        await asyncio.sleep(0.005)


# --- what is refused ------------------------------------------------------------------


def test_off_by_default_and_says_how_to_switch_it_on():
    lead, _, log = a_lead(allowed=False)
    with pytest.raises(Refused, match="--allow-lead"):
        asyncio.run(lead.make_plan())
    assert log[-1][0] == "lead.refused" and log[-1][1]["source"] == "real"
    assert "--allow-lead" in lead.snapshot()["why_off"] and lead.snapshot()["state"] == "idle"


def test_the_walks_reason_and_a_missing_detector_refuse_it():
    lead, walk, _ = a_lead()
    walk.off = "real walks are off: start medbot with --allow-walk"
    with pytest.raises(Refused, match="--allow-walk"):
        asyncio.run(lead.make_plan())
    walk.off = None

    def no_model():
        raise FileNotFoundError("no model at .tools/models/yolox_s.onnx: run scripts/get-person-model.sh")

    lead._detector_of = no_model
    with pytest.raises(Refused, match="no person detector"):
        asyncio.run(lead.make_plan())
    assert "get-person-model.sh" in lead.snapshot()["why_off"]


def test_no_exit_on_the_map_and_an_exit_with_no_path_are_refused():
    lead, _, log = a_lead(exits=())
    with pytest.raises(Refused, match="Add an exit on the map first"):
        asyncio.run(lead.make_plan())
    lead, _, log = a_lead(exits=(CLOSET,))
    with pytest.raises(Refused, match="No exit can be reached from here: Closet"):
        asyncio.run(lead.make_plan())
    assert kinds(log) == ["lead.refused"]


def test_the_plan_moves_nothing_and_the_start_needs_that_plan_fresh_and_the_robot_where_it_was():
    async def go():
        lead, walk, log = a_lead(exits=(DOOR, CLOSET))
        plan = await lead.make_plan()
        assert plan["state"] == "planned" and plan["exit"]["name"] == "Front door" and walk.state == "idle" and walk.legs == []
        assert plan["walk_m"] == pytest.approx(plan["length_m"] - 1.5, abs=0.1) and plan["legs"] == 3
        assert plan["others"][0]["name"] == "Closet" and "why" in plan["others"][0]
        with pytest.raises(Refused, match="plan is gone"):
            lead.start(plan["id"] + 1, "page")
        walk.pose = Pose2D(1.5, 1.5, 0.0)
        with pytest.raises(Refused, match="0.50 m from where the lead plan starts"):
            lead.start(plan["id"], "page")
        walk.pose = Pose2D(1.0, 1.5, 0.0)
        lead.planned_at -= 61
        with pytest.raises(Refused, match="61 s old"):
            lead.start(plan["id"], "page")
        lead.ask("cancel")
        assert lead.snapshot()["state"] == "idle"

    asyncio.run(go())


# --- the lead ----------------------------------------------------------------------


def test_a_person_who_follows_is_led_to_15_m_before_the_exit_in_legs_of_at_most_3_m_at_at_most_03_m_s():
    async def go():
        lead, walk, log = a_lead()
        plan = await started(lead)
        await finish(lead)
        return lead, walk, log, plan

    lead, walk, log, plan = asyncio.run(go())
    r = lead.snapshot()
    assert r["state"] == "at_exit" and r["reason"] == "at the exit" and r["says"] == "This is the exit." and r["legs_done"] == 3
    assert all(math.dist(a, b) <= 3.0 + 1e-6 for a, b in walk.legs)
    assert math.dist((walk.pose.x, walk.pose.y), (DOOR.x, DOOR.y)) == pytest.approx(1.5, abs=0.3)
    assert len(walk.turns) == 2  # it looks back after each leg but the last
    assert all(lim.vx <= 0.3 and lim.vy == 0 for lim in walk.limits)
    assert kinds(log) == ["lead.planned", "lead.started", "lead.leg", "lead.person_seen", "lead.leg", "lead.person_seen", "lead.leg", "lead.arrived", "lead.ended"]
    assert all(d["source"] == "real" and "x" in d and "heading" in d for k, d in log if k != "lead.planned") and walk.owner == "page"


def test_a_slower_mps_reaches_every_leg_and_turn():
    async def go():
        lead, walk, _ = a_lead(rules=LeadRules(mps=0.15, look_s=0.05, wait_s=0.2))
        await started(lead)
        await finish(lead)
        return walk

    walk = asyncio.run(go())
    assert {(lim.vx, lim.yaw) for lim in walk.limits} == {(0.15, 0.3), (0.0, 0.3)}


def test_nobody_follows_waits_then_asks_the_operator_and_end_ends_it():
    async def go():
        lead, walk, log = a_lead(sees=lambda: False)
        await started(lead)
        await until(lead, "waiting")
        assert lead.snapshot()["says"] == "I wait for you. Come to me."
        await until(lead, "not_following")
        r = lead.snapshot()
        assert r["choices"] == ["back", "on", "end"] and r["legs_done"] == 1 and walk.state != "walking"
        with pytest.raises(Refused, match="not a choice"):
            lead.ask("dance")
        lead.ask("end")
        await finish(lead)
        return lead, log

    lead, log = asyncio.run(go())
    assert lead.machine.reason == "the operator ended it"
    assert kinds(log)[-4:] == ["lead.waiting", "lead.person_not_seen", "lead.ended"][-3:] or "lead.person_not_seen" in kinds(log)
    assert kinds(log)[-1] == "lead.ended" and "lead.person_not_seen" in kinds(log) and "lead.waiting" in kinds(log)


def test_go_on_anyway_walks_the_next_leg_without_the_person():
    async def go():
        seen = {"on": False}
        lead, walk, log = a_lead(sees=lambda: seen["on"])
        await started(lead)
        await until(lead, "not_following")
        with pytest.raises(Refused, match="not a choice"):
            lead.ask("dance")
        seen["on"] = True
        lead.ask("on")
        await finish(lead)
        return lead, log

    lead, log = asyncio.run(go())
    assert lead.machine.state == "at_exit"
    assert ("lead.resumed", "the operator: go on anyway") in [(k, d.get("how")) for k, d in log]


def test_go_back_walks_back_looking_and_the_person_seen_on_the_way_stops_that_leg_but_not_the_lead():
    async def go():
        seen = {"on": False}
        lead, walk, log = a_lead(sees=lambda: seen["on"] or lead.machine.state == "going_back", walk=Walk(leg_s=0.3))
        await started(lead)
        await until(lead, "not_following", limit=8)
        lead.ask("back")
        await until(lead, "going_back")
        await until(lead, "walking")  # seen on the way back: the next leg forward
        seen["on"] = True
        stops = walk.driver.stops
        await finish(lead, limit=15)
        return lead, walk, log, stops

    lead, walk, log, stops = asyncio.run(go())
    assert lead.machine.state == "at_exit"
    assert stops == 1 and lead._stops == walk.driver.stops  # the lead's own stop: counted, so it ends nothing
    k = kinds(log)
    assert "lead.going_back" in k and k[k.index("lead.going_back") + 1] == "lead.person_seen"
    assert [d.get("by") for kk, d in log if kk == "lead.person_seen"][0] == "camera"


def test_person_follows_during_a_turn_counts_once_the_turn_is_done():
    async def go():
        lead, walk, log = a_lead(sees=lambda: False, walk=Walk(leg_s=0.2))
        await started(lead)
        await until(lead, "turning")
        lead.ask("follows")
        await until(lead, "walking")
        lead.stop("Stop in the panel")
        await finish(lead)
        return log

    log = asyncio.run(go())
    assert [d["by"] for k, d in log if k == "lead.person_seen"] == ["operator"] and "lead.waiting" not in kinds(log)


def test_a_leg_the_margin_refuses_is_walked_in_shorter_legs():
    async def go():
        walk = Walk()
        walk.refuse_over_m = 1.0
        lead, walk, _ = a_lead(walk=walk)
        await started(lead)
        await finish(lead)
        return lead, walk

    lead, walk = asyncio.run(go())
    assert lead.machine.state == "at_exit" and all(math.dist(a, b) <= 0.75 + 1e-6 for a, b in walk.legs)


def test_a_leg_that_ends_blocked_ends_the_lead():
    async def go():
        walk = Walk()
        walk.end_with = {"outcome": "blocked", "reason": "something 0.4 m ahead"}
        lead, walk, _ = a_lead(walk=walk)
        await started(lead)
        await finish(lead)
        return lead

    assert asyncio.run(go()).machine.reason == "a leg ended: something 0.4 m ahead"


# --- every stop -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["walking", "turning", "waiting", "not_following"])
def test_stop_in_the_panel_ends_it_in_every_state_and_the_robot_stands(state):
    async def go():
        lead, walk, log = a_lead(sees=lambda: False, walk=Walk(leg_s=0.3))
        await started(lead)
        await until(lead, state, limit=8)
        if state in ("walking", "turning"):
            while walk.state != "walking":  # the leg or the turn is under way, not only asked for
                await asyncio.sleep(0.002)
        moving = walk.state == "walking"
        lead.stop("Stop in the panel")
        await finish(lead)
        return lead, walk, moving

    lead, walk, moving = asyncio.run(go())
    assert lead.machine.reason == "Stop in the panel" and walk.state != "walking"
    assert moving == (state in ("walking", "turning")) and walk.driver.stops == (1 if moving else 0)


def test_teleop_ends_it_during_a_wait():
    async def go():
        lead, walk, _ = a_lead(sees=lambda: False)
        await started(lead)
        await until(lead, "waiting")
        walk.driver.moving = True
        await finish(lead)
        return lead

    assert asyncio.run(go()).machine.reason == "teleop took over"


def test_a_stop_from_elsewhere_between_legs_ends_it():
    async def go():
        lead, walk, _ = a_lead(sees=lambda: False)
        await started(lead)
        await until(lead, "looking")
        walk.driver.stop()  # the drive page's STOP, Space, the dead-man: the robot stood already
        await finish(lead)
        return lead

    assert asyncio.run(go()).machine.reason.startswith("a stop came")


def test_a_page_that_says_nothing_for_3_s_ends_it():
    async def go():
        lead, walk, _ = a_lead(sees=lambda: False, owner_quiet_s=0.1)
        await started(lead)
        await asyncio.wait_for(lead.task, 5)  # nobody pings
        return lead

    assert "said nothing" in asyncio.run(go()).machine.reason


def test_the_buttons_are_refused_when_not_now():
    async def go():
        lead, walk, _ = a_lead(walk=Walk(leg_s=0.2))
        with pytest.raises(Refused, match="no lead is under way"):
            lead.ask("follows")
        await started(lead)
        with pytest.raises(Refused, match="not now: the lead is walking"):
            lead.ask("back")
        lead.stop("Stop in the panel")
        await finish(lead)
        lead.ask("clear")
        assert lead.snapshot()["state"] == "idle"

    asyncio.run(go())


# --- medbot -------------------------------------------------------------------------


def test_medbot_has_the_routes_off_by_default_and_guarded():
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False, insecure=True)
    with TestClient(create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False), base_url=BASE) as c:
        r = c.get("/api/lead", headers=HOST).json()["lead"]
        assert r["state"] == "idle" and "--allow-lead" in r["why_off"] and r["allowed"] is False
        refused = c.post("/api/lead/plan", headers=HOST)
        assert refused.status_code == 409 and "--allow-lead" in refused.json()["detail"]
        assert c.post("/api/lead/do", headers=HOST, json={"do": "dance"}).status_code == 409
        assert c.post("/api/lead/do", headers=HOST, json={"do": "follows"}).status_code == 409
        assert c.post("/api/lead/stop", headers=HOST).json()["stopped"] is False
        assert c.get("/api/walk", headers=HOST).json()["walk"]["lead"]["state"] == "idle"
        assert c.post("/api/lead/plan", headers={"Host": "evil.example:8000"}).status_code == 403
        assert c.post("/api/lead/stop", headers={**HOST, "Origin": "http://evil.example"}).status_code == 403


def test_allow_lead_needs_allow_walk(monkeypatch, capsys):
    from medbot import __main__

    monkeypatch.setattr(sys, "argv", ["medbot", "--direct-insecure", "--allow-lead"])
    with pytest.raises(SystemExit):
        __main__.main()
    assert "--allow-lead needs --allow-walk" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", ["medbot", "--direct-insecure", "--allow-walk", "--lead-mps", "0.5"])
    with pytest.raises(SystemExit):
        __main__.main()
    assert "--lead-mps 0.05 to 0.3" in capsys.readouterr().err
