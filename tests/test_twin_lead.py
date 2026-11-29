"""Lead to safety with the simulated Cerber (twin/lead.py): every state, every stop, the panel's route. The clock is passed in."""

import json
import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lead.exits import Exit
from medbot.lead.machine import LeadRules
from medbot.lite3 import FullStick, Lite3Link
from medbot.twin.sim import Twin

from test_twin_proof import Log, a_map, fill, house, write_map

DOOR = Exit("d1", "exit", "Front door", 16.8, 2.0)
CLOSET = Exit("d2", "exit", "Closet door", 19.0, 2.0)  # behind a wall: no way in
NEAR = LeadRules(near_m=3.0)  # the corridor's legs are 2.9 m: a person who stopped is out of reach after the next one


def corridor() -> dict:
    """A corridor 17 m long and 3.8 m wide, and past a wall at x = 17 a closet with no door. 5 cm cells.

        4 +--------------------------------------------------+------+
          | start (1, 2)                      Front door  ->  |closet|
        0 +--------------------------------------------------+------+
          0                                                 17     20
    """
    res, origin = 0.05, (0.0, 0.0)
    cells = np.ones((80, 400), dtype=np.uint8)
    box = lambda *a: fill(cells, res, origin, *a)  # noqa: E731
    box(0.0, 20.0, 0.0, 0.1, 2), box(0.0, 20.0, 3.9, 4.0, 2), box(0.0, 0.1, 0.0, 4.0, 2), box(19.9, 20.0, 0.0, 4.0, 2)
    box(17.0, 17.1, 0.0, 4.0, 2)  # the closet's wall
    return a_map(cells, res, origin)


def a_twin(exits=(DOOR, CLOSET), rules=NEAR, floor=None, start=(1.0, 2.0, 0.0)):
    log = Log()
    twin = Twin(floor or corridor(), now=0.0, emit=log, exits=lambda: (list(exits), None if exits else "no exit on the map: add an exit on the map first"),
                lead_rules=rules, start=start)  # fmt: skip
    twin.start(0.0)
    twin.socket_opened()
    return twin, log


class Clock:
    def __init__(self, twin):
        self.twin, self.now, self.top_v, self.top_w = twin, 0.0, 0.0, 0.0

    def run(self, seconds, until=None, tick=0.05):
        for _ in range(round(seconds / tick)):
            self.now += tick
            self.twin.advance(self.now)
            self.top_v, self.top_w = max(self.top_v, abs(self.twin.v)), max(self.top_w, abs(self.twin.w))
            if until is not None and until(self.twin.lead.report()):
                return True
        return until is None


def led(person="follows", **kw):
    twin, log = a_twin(**kw)
    plan = twin.lead_do("plan")
    assert plan["t"] == "lead" and plan["state"] == "planned", plan
    go = twin.lead_do("go", {"id": plan["id"], "person": person})
    assert go["state"] == "walking", go
    return twin, log, Clock(twin)


def state_is(*states):
    return lambda r: r["state"] in states


# --- the plan --------------------------------------------------------------------


def test_the_plan_shows_the_nearest_exit_its_path_and_length_and_nothing_moves_until_the_confirm():
    twin, log = a_twin()
    plan = twin.lead_do("plan")
    assert plan["exit"]["name"] == "Front door" and 15.0 <= plan["length_m"] <= 16.5 and plan["legs"] == 5
    assert plan["others"] == [{"name": "Closet door", "why": "no floor Cerber can reach within 1.5 m of it"}]
    assert math.dist(plan["path"][-1], (16.8, 2.0)) == pytest.approx(1.5, abs=0.06)  # stops 1.5 m before the exit point
    c = Clock(twin)
    c.run(5.0)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.0, 2.0), abs=0.06) and c.top_v == 0 and twin.lead.report()["state"] == "planned"
    assert twin.lead_do("go", {"id": plan["id"] + 1})["reason"] == "gone"  # only this plan's id starts it
    assert "lead.planned" in log.kinds() and log.unmarked == []


def test_the_nearest_exit_is_by_path_not_by_straight_line():
    # In the house, from (0, 0): the right room's corner is 3.2 m away through the wall, about 7 m by the door.
    through_wall = Exit("a", "exit", "Right room", 3.0, -1.0)
    open_way = Exit("b", "entry", "Left room", -1.4, 3.8)
    twin, _ = a_twin(exits=(through_wall, open_way), floor=house(), start=None)
    plan = twin.lead_do("plan")
    assert plan["exit"]["name"] == "Left room"
    assert math.dist((0, 0), (3.0, -1.0)) < math.dist((0, 0), (-1.4, 3.8)) and plan["others"][0]["length_m"] > plan["length_m"]


def test_no_exit_and_an_unreachable_exit_are_refused():
    twin, log = a_twin(exits=())
    answer = twin.lead_do("plan")
    assert answer == {"t": "rejected", "what": "lead", "reason": "no_exit", "detail": "Add an exit on the map first"}
    assert twin.lead_report() == {"state": "idle", "exits": 0, "why_off": "no exit on the map: add an exit on the map first"}
    twin, log = a_twin(exits=(CLOSET,))
    answer = twin.lead_do("plan")
    assert answer["reason"] == "unreachable" and "Closet door" in answer["detail"]
    assert dict(log.events)["lead.refused"]["code"] == "unreachable" and twin.lead is None


def test_a_plan_is_made_again_after_the_robot_moved():
    twin, _ = a_twin()
    plan = twin.lead_do("plan")
    twin.teleport(3.0, 2.0)
    assert twin.lead_do("go", {"id": plan["id"]})["reason"] == "moved"
    with pytest.raises(ValueError):
        twin.lead_do("go", {"id": plan["id"], "person": "a ghost"})
    with pytest.raises(ValueError):
        twin.lead_do("fly")


# --- every state ------------------------------------------------------------------


def test_the_person_follows_every_leg_and_the_robot_stops_1_5_m_before_the_exit():
    twin, log, c = led("follows")
    assert c.run(200, until=state_is("at_exit", "ended"))
    r = twin.lead.report()
    assert r["state"] == "at_exit" and r["legs_done"] == 5 and r["says"] == "This is the exit."
    assert math.dist((twin.pose.x, twin.pose.y), (16.8, 2.0)) == pytest.approx(1.5, abs=0.15)
    assert c.top_v <= 0.3 + 1e-9  # the lead's speed
    kinds = [k for k in log.kinds() if k.startswith("lead.")]
    assert kinds[:2] == ["lead.planned", "lead.started"] and kinds[-2:] == ["lead.arrived", "lead.ended"]
    assert kinds.count("lead.leg") == 5 and kinds.count("lead.person_seen") == 4 and "lead.waiting" not in kinds
    assert all({"x", "y", "heading"} <= set(d) for k, d in log.events if k.startswith("lead.") and k != "lead.refused")
    assert log.unmarked == []
    c.run(5.0)
    assert c.twin.v == 0 and twin.mode == "idle"  # it stays at the exit


def test_slower_when_asked():
    twin, log, c = led("follows", rules=LeadRules(mps=0.2, near_m=3.0))
    c.run(20)
    assert 0.15 < c.top_v <= 0.2 + 1e-9


def test_nobody_follows_it_waits_then_asks_and_end_ends_it():
    twin, log, c = led("nobody")
    assert c.run(60, until=state_is("waiting"))
    r = twin.lead.report()
    assert r["legs_done"] == 1 and r["says"] == "I wait for you. Come to me." and r["waited_s"] >= 3.0
    assert c.run(30, until=state_is("not_following"))
    assert twin.lead.report()["choices"] == ["back", "on", "end"] and twin.v == 0
    assert twin.lead_do("end")["state"] == "ended" and twin.lead.report()["reason"] == "the operator ended it"
    assert [k for k in log.kinds() if k.startswith("lead.")][-3:] == ["lead.waiting", "lead.person_not_seen", "lead.ended"]


def test_the_person_leaves_go_back_finds_them_and_the_lead_goes_on_to_the_exit():
    twin, log, c = led("leaves")
    assert c.run(120, until=state_is("not_following"))
    assert twin.lead.report()["person"]["doing"] == "stays"
    assert twin.lead_do("back")["state"] == "going_back"
    assert c.run(60, until=lambda r: r["state"] == "walking")  # seen on the way back
    assert "lead.going_back" in log.kinds() and "lead.resumed" in log.kinds()
    assert c.run(300, until=state_is("at_exit", "ended"))
    assert twin.lead.report()["state"] == "at_exit"


def test_the_person_stops_go_on_anyway_walks_on():
    twin, log, c = led("stops")
    assert c.run(120, until=state_is("not_following"))
    assert twin.lead.report()["person"]["doing"] == "stopped"
    assert twin.lead_do("on")["state"] == "walking"
    assert dict(log.events)["lead.resumed"]["how"] == "the operator: go on anyway"


def test_person_follows_from_the_panel_counts_as_seen():
    twin, log, c = led("nobody")
    assert c.run(60, until=state_is("waiting"))
    assert twin.lead_do("follows")["state"] == "walking"
    assert dict(log.events)["lead.person_seen"]["by"] == "operator"


# --- the stop rules ---------------------------------------------------------------


@pytest.mark.parametrize("during", ["walking", "turning", "waiting", "not_following", "going_back"])
def test_stop_ends_the_lead_in_every_state_and_the_robot_stands(during):
    twin, log, c = led("nobody" if during != "going_back" else "leaves")
    if during == "going_back":
        assert c.run(120, until=state_is("not_following"))
        twin.lead_do("back")
    else:
        assert c.run(120, until=state_is(during))
    c.run(0.3)
    twin.stop()  # Stop in the panel, or Space
    r = twin.lead.report()
    assert r["state"] == "ended" and r["reason"] == "Stop in the panel"
    c.top_v = c.top_w = 0.0
    c.run(5.0)
    assert c.top_v == 0 and c.top_w == 0 and twin.mode == "idle"


def test_a_click_on_the_floor_a_teleport_or_a_search_cancel_the_lead():
    twin, log, c = led("follows")
    c.run(2.0)
    twin.goto(5.0, 3.0)  # the operator takes over: as teleop does with the real robot
    assert twin.lead.report()["reason"] == "a click on the floor sent Cerber elsewhere"
    twin, log, c = led("follows")
    c.run(2.0)
    twin.teleport(4.0, 2.0)
    assert twin.lead.report()["state"] == "ended"
    twin, log, c = led("follows")
    c.run(2.0)
    twin.search_start()
    assert twin.lead.report()["reason"] == "a search started"


def test_a_lost_link_stops_the_robot_and_the_lead_ends():
    twin, log, c = led("follows")
    c.run(2.0)
    twin.stop("link")  # the simulated link: the robot stops, as the watchdog stops it
    r = twin.lead.report()
    assert r["state"] == "ended" and "link" in r["reason"]


def last(log, kind):
    return [d for k, d in log.events if k == kind][-1]


def walk_back_on(twin, c):
    twin.recovery.configure(walk_back=True)
    c.run(0.2)
    assert twin.recovery.state == "drive" and twin.recovery.refuses() is None


def test_with_the_walk_back_on_a_short_link_loss_pauses_the_lead_and_it_goes_on():
    twin, log, c = led("follows")
    walk_back_on(twin, c)
    c.run(2.0)
    assert twin.lead.report()["state"] == "walking"
    twin.recovery.configure(cut=True)  # the link goes: the watchdog has the robot now
    r = twin.lead.report()
    assert r["state"] == "paused" and r["paused_from"] == "walking" and twin.follower is None
    assert log.kinds().count("lead.paused") == 1 and last(log, "lead.paused")["why"].startswith("the simulated link was lost")
    c.run(0.7)
    assert twin.recovery.state == "pause" and twin.lead.report()["state"] == "paused"
    twin.recovery.configure(cut=False)  # back before the watchdog walked
    c.run(0.5)
    assert twin.recovery.state == "drive"
    r = twin.lead.report()
    assert r["state"] == "walking" and r["walked_back"] is False and twin.follower is not None
    assert last(log, "lead.resumed")["walked_back"] is False
    c.top_v = 0.0
    assert c.run(120, until=state_is("at_exit", "ended"))
    assert twin.lead.report()["state"] == "at_exit" and c.top_v <= NEAR.mps + 1e-6


def test_with_the_walk_back_on_a_long_link_loss_walks_cerber_back_and_the_operator_chooses():
    twin, log, c = led("follows")
    walk_back_on(twin, c)
    c.run(4.0)
    twin.recovery.configure(cut=True)
    assert twin.lead.report()["state"] == "paused"
    assert twin.lead_do("plan")["reason"] == "busy"
    for _ in range(400):  # the watchdog walks back in legs, listens, then waits for the person's answer
        c.run(0.05)
        if twin.recovery.state == "back" and twin.recovery.leg >= 1:
            break
    assert twin.recovery.state == "back" and twin.lead.report()["state"] == "paused"
    twin.recovery.configure(cut=False)
    assert c.run(30, until=lambda r: twin.recovery.state == "wait")
    assert twin.lead.report()["state"] == "paused"  # it waits for the person's answer, not for the link alone
    twin.recovery.resume()
    c.run(0.2)
    r = twin.lead.report()
    assert r["state"] == "not_following" and r["walked_back"] is True and r["choices"] == ["back", "on", "end"]
    assert last(log, "lead.resumed")["walked_back"] is True and twin.follower is None
    assert twin.lead_do("on")["state"] == "walking"
    assert c.run(120, until=state_is("at_exit", "ended"))
    assert twin.lead.report()["state"] == "at_exit"


def test_with_the_walk_back_on_end_ends_a_paused_lead_and_no_lead_starts_while_the_link_is_down():
    twin, log, c = led("follows")
    walk_back_on(twin, c)
    c.run(2.0)
    twin.recovery.configure(cut=True)
    assert twin.lead_do("end")["state"] == "ended" and twin.lead.report()["reason"] == "the operator ended it"
    twin.lead_do("clear")
    r = twin.lead_do("plan")
    assert r["t"] == "rejected" and r["reason"] == "link" and "link" in r["detail"]
    twin.recovery.configure(cut=False)
    c.run(0.7)


def test_nobody_watching_the_panel_ends_a_lead_that_waits():
    twin, log, c = led("nobody")
    assert c.run(60, until=state_is("waiting"))
    twin.socket_closed(c.now)
    c.run(3.5)
    assert twin.lead.report()["reason"] == "nobody watched the panel for 3 s"


def test_cancel_and_done():
    twin, _ = a_twin()
    twin.lead_do("plan")
    assert twin.lead_do("cancel")["state"] == "idle" and twin.lead is None
    twin, log, c = led("nobody")
    twin.stop()
    assert twin.lead_do("clear")["state"] == "idle" and twin.lead_report()["exits"] == 2


# --- the route ----------------------------------------------------------------------


def app(map_file):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=map_file)


def test_the_route_plans_from_the_places_file_beside_the_map(tmp_path):
    map_file = write_map(tmp_path, corridor())
    with TestClient(app(map_file), base_url="http://127.0.0.1:8000") as client:
        client.post("/api/twin/teleport", json={"x": 1.0, "y": 2.0, "yaw": 0.0})
        assert client.post("/api/twin/lead", json={"do": "plan"}).json()["reason"] == "no_exit"
        assert client.get("/api/twin/state").json()["lead"]["exits"] == 0
        map_file.with_name(map_file.stem + ".places.json").write_text(json.dumps({"schema": "medbot.places/1", "places": [
            {"id": "p1", "kind": "exit", "name": "Front door", "x": 16.8, "y": 2.0, "note": "", "source": "operator"}]}))  # fmt: skip
        plan = client.post("/api/twin/lead", json={"do": "plan"}).json()
        assert plan["t"] == "lead" and plan["exit"]["name"] == "Front door" and plan["state"] == "planned"
        go = client.post("/api/twin/lead", json={"do": "go", "id": plan["id"], "person": "follows"}).json()
        assert go["state"] == "walking"
        assert client.get("/api/twin/state").json()["lead"]["state"] == "walking"
        assert client.post("/api/twin/stop").status_code == 200
        assert client.get("/api/twin/state").json()["lead"]["state"] == "ended"
        assert client.post("/api/twin/lead", json={"do": "nonsense"}).status_code == 422
        assert client.post("/api/twin/lead", json=[1]).status_code == 422
    with TestClient(app(map_file), base_url="http://evil.example") as client:
        assert client.post("/api/twin/lead", json={"do": "plan"}).status_code == 403
