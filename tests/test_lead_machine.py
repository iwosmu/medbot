"""Lead to safety: the state machine (lead/machine.py) on its own. No clock, no robot: the times and poses are passed in.

Every state and every stop rule is here once; the twin (test_twin_lead.py) and the real robot (test_lead_real.py) run it.
"""

import json
import math

import pytest

from medbot.lead import exits as exits_mod
from medbot.lead.exits import Exit, ways_out
from medbot.lead.machine import (SAYS, Finish, Halt, Hold, Lead, LeadRules, Look, NoWay, Turn, Walk, choose, cut, legs, length,
                                 point_at, project)  # fmt: skip

RULES = LeadRules()
STRAIGHT = [(0.0, 0.0), (10.0, 0.0)]


def straight_route(start, goal):
    """A route with no walls: the straight line."""
    return [start, goal]


class Log(list):
    def __call__(self, kind, data):
        self.append((kind, data))

    def kinds(self):
        return [k for k, _ in self]


def a_lead(walk_m=9.0, rules=RULES):
    """A plan along the x axis to an exit 1.5 m past walk_m; its lead and its log."""
    exit_ = Exit("e", "exit", "Door", walk_m + rules.short_m, 0.0)
    plan = choose((0.0, 0.0), [exit_], straight_route, rules)
    log = Log()
    return Lead(plan, rules, log), log


def pose(lead, heading=0.0):
    """Where the robot is: at the end of the leg under way (it is about to say it arrived), else where the last one ended."""
    x, y = point_at(lead.plan.path, lead.target_m if lead.target_m is not None else lead.at_m)
    return (x, y, heading)


# --- the path, the exits, the plan ------------------------------------------------


def test_path_helpers():
    assert length(STRAIGHT) == 10.0
    assert point_at(STRAIGHT, 2.5) == (2.5, 0.0) and point_at(STRAIGHT, -1) == (0.0, 0.0) and point_at(STRAIGHT, 99) == (10.0, 0.0)
    assert cut(STRAIGHT, 2.0, 5.0) == [(2.0, 0.0), (5.0, 0.0)] and cut(STRAIGHT, 5.0, 2.0) == [(5.0, 0.0), (2.0, 0.0)]
    assert project(STRAIGHT, (3.0, 1.0)) == pytest.approx(3.0)


def test_legs_are_even_and_never_longer_than_the_leg():
    for walk_m in (0.5, 2.9, 3.0, 3.1, 9.0, 13.7):
        b = legs(walk_m, 3.0)
        steps = [b2 - b1 for b1, b2 in zip([0.0, *b], b)]
        assert b[-1] == pytest.approx(walk_m) and max(steps) <= 3.0 + 1e-9 and max(steps) - min(steps) < 1e-9


def test_the_nearest_exit_by_path_not_by_straight_line():
    near_but_behind_a_wall = Exit("a", "exit", "Near door", 4.0, 0.0)
    farther_but_open = Exit("b", "entry", "Far door", 0.0, 6.0)

    def route(start, goal):
        if goal == (4.0, 0.0):  # the wall: round it, 12 m
            return [start, (0.0, -5.0), (4.0, -5.0), (4.0, -1.5)]
        return [start, goal]

    plan = choose((0.0, 0.0), [near_but_behind_a_wall, farther_but_open], route, RULES)
    assert plan.exit["name"] == "Far door" and plan.length_m == pytest.approx(6.0)
    assert plan.others == [{"name": "Near door", "length_m": pytest.approx(14.0)}]
    # It stops 1.5 m before the exit point; it does not go through a door.
    assert plan.walk_m == pytest.approx(4.5, abs=0.06) and math.dist(plan.path[-1], (0.0, 6.0)) == pytest.approx(1.5, abs=0.06)
    assert len(plan.bounds) == 2


def test_no_exit_unreachable_and_already_there_are_refused():
    with pytest.raises(NoWay) as e:
        choose((0.0, 0.0), [], straight_route, RULES)
    assert e.value.code == "no_exit" and str(e.value) == "Add an exit on the map first"
    with pytest.raises(NoWay) as e:
        choose((0.0, 0.0), [Exit("a", "exit", "Closet door", 5.0, 5.0)], lambda s, g: "no way there", RULES)
    assert e.value.code == "unreachable" and "Closet door: no way there" in str(e.value)
    with pytest.raises(NoWay) as e:
        choose((0.0, 0.0), [Exit("a", "exit", "Door", 1.0, 0.0)], straight_route, RULES)
    assert e.value.code == "at_exit"


def test_the_places_file_beside_the_map(tmp_path):
    m = tmp_path / "room.yaml"
    m.write_text("image: room.png\n")
    assert ways_out(m) == ([], "no exit on the map: add an exit on the map first")
    places = tmp_path / "room.places.json"
    places.write_text(json.dumps({"schema": "medbot.places/1", "places": [
        {"id": "p1", "kind": "exit", "name": "Front door", "x": 3, "y": -0.5, "note": "", "source": "operator"},
        {"id": "p2", "kind": "entry", "name": "Garage", "x": 1.5, "y": 4.0, "note": "", "source": "operator"},
        {"id": "p3", "kind": "assembly_point", "name": "Car park", "x": 9, "y": 9},
        {"id": "p6", "kind": "elevator", "name": "Lift A", "x": 2, "y": 2, "source": "plan"},  # never a way out
        {"id": "p8", "kind": "stairs", "name": "Stairs B", "x": 2, "y": 3},  # nor stairs: they lead to another floor
        {"id": "p7", "kind": "exit", "name": "Side door", "x": 5, "y": 5, "source": "plan"},
    ]}))  # fmt: skip
    got, why = ways_out(m)
    assert why is None and [(e.name, e.kind, e.x, e.y) for e in got] == [("Front door", "exit", 3.0, -0.5), ("Garage", "entry", 1.5, 4.0), ("Side door", "exit", 5.0, 5.0)]
    assert [e.unchecked for e in got] == [False, False, True] and got[2].as_dict()["source"] == "plan"
    # medbot.places reads the file: one wrong place and it says which; the lead then has no exit, and says why.
    places.write_text(json.dumps({"schema": "medbot.places/1", "places": [{"id": "p1", "kind": "exit", "name": "Front door", "x": "a", "y": 1}]}))
    exits_mod._cache.clear()
    assert ways_out(m)[0] == [] and "place 1" in ways_out(m)[1]
    places.write_text(json.dumps({"schema": "medbot.places/2", "places": []}))
    exits_mod._cache.clear()
    assert ways_out(m)[0] == [] and "'schema' must be" in ways_out(m)[1]
    places.write_text("{not json")
    exits_mod._cache.clear()
    assert ways_out(m)[0] == [] and "cannot read the places file" in ways_out(m)[1]
    assert ways_out(None)[0] == []


# --- every state ------------------------------------------------------------------


def test_a_lead_where_the_person_follows_walks_every_leg_and_stops_at_the_exit():
    lead, log = a_lead(9.0)
    assert lead.state == "planned" and not lead.active and lead.plan.bounds == pytest.approx([3.0, 6.0, 9.0])
    out = lead.start(0.0, (0.0, 0.0, 0.0))
    assert lead.state == "walking" and out == [Walk(pytest.approx((3.0, 0.0)))] and lead.report(0.0)["says"] == "Follow me. I walk slowly."
    t = 10.0
    for leg in range(2):
        out = lead.walked(t, pose(lead), True)
        assert lead.state == "turning" and len(out) == 1 and isinstance(out[0], Turn)
        assert abs(abs(out[0].heading) - math.pi) < 1e-6  # back along the path
        out = lead.turned(t + 10, pose(lead, math.pi))
        assert lead.state == "looking" and out == [Look()] and lead.watching
        assert lead.seen(t + 11, pose(lead, math.pi), 5.0) == []  # farther than near_m: not following
        out = lead.seen(t + 11, pose(lead, math.pi), 2.0)
        assert lead.state == "walking" and isinstance(out[0], Walk) and lead.seen_by == "camera"
        t += 20
    out = lead.walked(t, pose(lead), True)
    assert lead.state == "at_exit" and out == [Finish()] and lead.reason == "at the exit" and lead.report(t)["says"] == "This is the exit."
    assert log.kinds() == ["lead.started", "lead.leg", "lead.person_seen", "lead.leg", "lead.person_seen", "lead.leg", "lead.arrived", "lead.ended"]
    assert all({"x", "y", "heading"} <= set(d) for _, d in log)  # each with the pose


def test_not_seen_it_waits_then_asks_the_operator():
    lead, log = a_lead(9.0)
    lead.start(0.0, (0, 0, 0))
    lead.walked(10.0, pose(lead), True)
    lead.turned(20.0, pose(lead, math.pi))
    assert lead.tick(22.9, pose(lead)) == [] and lead.state == "looking"
    assert lead.tick(23.0, pose(lead)) == [] and lead.state == "waiting" and lead.report(23.0)["says"] == "I wait for you. Come to me."
    assert lead.tick(39.9, pose(lead)) == [] and lead.state == "waiting"
    assert lead.tick(40.0, pose(lead)) == [Hold()] and lead.state == "not_following"
    r = lead.report(40.0)
    assert r["choices"] == ["back", "on", "end"] and "not seen for 20 s" in r["note"]
    assert "lead.waiting" in log.kinds() and "lead.person_not_seen" in log.kinds()


def test_go_on_anyway_walks_the_next_leg():
    lead, log = a_lead(9.0)
    lead.start(0.0, (0, 0, 0)), lead.walked(10.0, pose(lead), True), lead.turned(20.0, pose(lead)), lead.tick(23.0, pose(lead)), lead.tick(40.0, pose(lead))
    out = lead.choose(41.0, pose(lead), "on")
    assert lead.state == "walking" and out == [Walk(pytest.approx((6.0, 0.0)))]
    assert dict(log)["lead.resumed"]["how"] == "the operator: go on anyway"


def test_go_back_walks_the_path_back_one_leg_at_a_time_looking_and_resumes_when_seen():
    lead, log = a_lead(9.0)
    lead.start(0.0, (0, 0, 0))
    for t in (10.0, 30.0):  # two legs, the person seen after the first
        lead.walked(t, pose(lead), True), lead.turned(t + 5, pose(lead))
        if t == 10.0:
            lead.seen(t + 6, pose(lead), 2.0)
    lead.tick(38.0, pose(lead)), lead.tick(55.0, pose(lead))
    assert lead.state == "not_following" and lead.at_m == pytest.approx(6.0)
    out = lead.choose(56.0, pose(lead), "back")
    assert lead.state == "going_back" and out == [Walk(pytest.approx((3.0, 0.0)), back=True)] and lead.watching
    out = lead.walked(66.0, (3.0, 0.0, math.pi), True)
    assert lead.state == "looking" and out == [Look()] and lead.after_back and lead.back_legs == 1
    out = lead.tick(69.0, (3.0, 0.0, math.pi))  # not seen there: the next leg back
    assert lead.state == "going_back" and out == [Walk(pytest.approx((0.0, 0.0)), back=True)]
    out = lead.seen(70.0, (2.5, 0.0, math.pi), 1.5)  # seen on the way back: stop that leg, lead on from here
    assert isinstance(out[0], Halt) and out[1] == Walk(pytest.approx((3.0, 0.0))) and lead.state == "walking"
    assert lead.at_m == pytest.approx(2.5)
    assert [k for k in log.kinds() if k in ("lead.going_back", "lead.resumed")] == ["lead.going_back", "lead.resumed"]


def test_back_at_the_start_and_still_nobody_it_asks_again():
    lead, log = a_lead(3.0)  # one leg... and more after it: make it two
    lead, log = a_lead(5.0)
    lead.start(0.0, (0, 0, 0)), lead.walked(9.0, pose(lead), True), lead.turned(15.0, pose(lead)), lead.tick(18.0, pose(lead)), lead.tick(35.0, pose(lead))
    lead.choose(36.0, pose(lead), "back")
    lead.walked(45.0, (0.0, 0.0, math.pi), True)
    assert lead.tick(48.0, (0.0, 0.0, math.pi)) == [Hold()] and lead.state == "not_following"
    assert "back at the start" in lead.note
    with pytest.raises(ValueError):
        lead.choose(49.0, (0.0, 0.0, 0.0), "back")  # no way back from the start
    assert lead.choose(50.0, (0.0, 0.0, 0.0), "end") == [Finish()] and lead.state == "ended" and lead.reason == "the operator ended it"


def test_person_follows_is_seen_any_time_even_during_the_turn():
    lead, log = a_lead(9.0)
    lead.start(0.0, (0, 0, 0))
    assert lead.follows(1.0, (0, 0, 0)) == []  # while it walks: nothing to do
    lead.walked(10.0, pose(lead), True)
    assert lead.follows(11.0, pose(lead)) == [] and lead.follows_soon  # during the turn: counts once it is done
    out = lead.turned(15.0, pose(lead))
    assert lead.state == "walking" and isinstance(out[0], Walk) and lead.seen_by == "operator"
    lead.walked(25.0, pose(lead), True), lead.turned(30.0, pose(lead)), lead.tick(33.0, pose(lead)), lead.tick(50.0, pose(lead))
    assert lead.state == "not_following"
    assert isinstance(lead.follows(51.0, pose(lead))[0], Walk) and lead.state == "walking"


def test_choices_only_when_asked():
    lead, _ = a_lead(9.0)
    lead.start(0.0, (0, 0, 0))
    for what in ("back", "on", "fly"):
        with pytest.raises(ValueError):
            lead.choose(1.0, (0, 0, 0), what)


# --- the stop rules: any stop ends it, in every state ----------------------------------


def lead_in(where):
    """A lead in this state: the same steps as a stop test takes."""
    lead, log = a_lead(9.0)
    lead.start(0.0, (0, 0, 0))
    if where != "walking":
        lead.walked(10.0, pose(lead), True)
    if where in ("looking", "waiting", "not_following", "going_back"):
        lead.turned(15.0, pose(lead))
    if where in ("waiting", "not_following", "going_back"):
        lead.tick(18.0, pose(lead))
    if where in ("not_following", "going_back"):
        lead.tick(35.0, pose(lead))
    if where == "going_back":
        lead.choose(36.0, pose(lead), "back")
    assert lead.state == where
    return lead, log


@pytest.mark.parametrize("where", ["walking", "turning", "looking", "waiting", "not_following", "going_back"])
def test_a_pause_holds_the_state_and_resume_carries_on_where_it_was(where):
    lead, log = lead_in(where)
    target = lead.target_m
    assert lead.pause(37.0, pose(lead), "the simulated link was lost") == [] and lead.state == "paused" and lead.active
    assert lead.report(37.0)["paused_from"] == where and dict(log)["lead.paused"]["was"] == where
    # While paused nothing counts: no look, no wait, no leg, no turn, no choice but End.
    p = pose(lead)
    assert lead.tick(200.0, p) == [] and lead.seen(200.0, p, 1.0) == [] and lead.follows(200.0, p) == []
    assert lead.walked(200.0, p, True) == [] and lead.turned(200.0, p) == [] and lead.pause(200.0, p, "again") == []
    with pytest.raises(ValueError):
        lead.choose(200.0, p, "on")
    out = lead.resume(200.0, p, walked_back=False)
    assert lead.state == where and lead.report(200.0)["paused_from"] is None and dict(log)["lead.resumed"]["how"] == "the link is back"
    if where == "turning":
        assert len(out) == 1 and isinstance(out[0], Turn) and out[0].heading == pytest.approx(math.pi)
    elif where in ("walking", "going_back"):
        assert out == [Walk(point_at(lead.plan.path, target), back=where == "going_back")]
    else:
        assert out == {"not_following": [Hold()], "looking": [Look()], "waiting": [Look()]}[where]
    assert lead.resume(201.0, p, walked_back=False) == []  # once


def test_the_pause_is_no_part_of_the_wait():
    lead, _ = lead_in("looking")  # the look began at 15 s
    lead.pause(17.0, pose(lead), "link")
    lead.resume(117.0, pose(lead), walked_back=False)  # 100 s paused
    assert lead.tick(117.9, pose(lead)) == [] and lead.state == "looking"  # 2.9 s of looking, not 102.9
    assert lead.tick(118.0, pose(lead)) == [] and lead.state == "waiting"
    assert lead.tick(134.9, pose(lead)) == [] and lead.state == "waiting"
    assert lead.tick(135.0, pose(lead)) == [Hold()] and lead.state == "not_following"


def test_after_a_walk_back_the_operator_chooses_from_where_cerber_stands():
    lead, log = lead_in("walking")  # the first leg, to 3 m
    lead.pause(8.0, (2.5, 0.0, 0.0), "link")
    assert lead.resume(60.0, (2.0, 0.0, math.pi), walked_back=True) == [Hold()]
    r = lead.report(60.0)
    assert lead.state == "not_following" and r["walked_back"] is True and r["choices"] == ["back", "on", "end"] and lead.at_m == pytest.approx(2.0)
    assert lead.choose(61.0, (2.0, 0.0, 0.0), "on") == [Walk(pytest.approx((3.0, 0.0)))] and lead.report(61.0)["walked_back"] is False


def test_end_ends_a_paused_lead():
    lead, log = lead_in("waiting")
    lead.pause(20.0, pose(lead), "link")
    assert lead.choose(21.0, pose(lead), "end") == [Finish()] and lead.reason == "the operator ended it"
    assert lead.resume(22.0, pose(lead), walked_back=False) == []


@pytest.mark.parametrize("where", ["walking", "turning", "looking", "waiting", "not_following", "going_back", "paused"])
def test_a_stop_ends_the_lead_in_every_state(where):
    lead, log = lead_in("walking" if where == "paused" else where)
    if where == "paused":
        lead.pause(30.0, pose(lead), "link")
    assert lead.stop(40.0, pose(lead), "Stop in the panel") == [Finish()]
    assert lead.state == "ended" and lead.reason == "Stop in the panel" and not lead.active
    assert dict(log)["lead.ended"]["reason"] == "Stop in the panel"
    # Nothing moves it after the end.
    assert lead.tick(99.0, pose(lead)) == [] and lead.seen(99.0, pose(lead), 1.0) == [] and lead.follows(99.0, pose(lead)) == []
    assert lead.walked(99.0, pose(lead), True) == [] and lead.turned(99.0, pose(lead)) == [] and lead.stop(99.0, pose(lead), "again") == []


def test_a_leg_or_a_turn_that_fails_ends_the_lead():
    lead, _ = a_lead(9.0)
    lead.start(0.0, (0, 0, 0))
    assert lead.walked(5.0, (1.5, 0, 0), False, "lost pose: the newest good pose is 0.6 s old") == [Finish()]
    assert lead.reason.startswith("lost pose")
    lead, _ = a_lead(9.0)
    lead.start(0.0, (0, 0, 0)), lead.walked(10.0, pose(lead), True)
    assert lead.turned(12.0, pose(lead), False, "cancelled: a command from the driving tab") == [Finish()] and "driving tab" in lead.reason


def test_the_words_for_the_person_are_one_table():
    assert SAYS["walking"] == "Follow me. I walk slowly." and SAYS["looking"] == "I wait for you." and SAYS["at_exit"] == "This is the exit."
