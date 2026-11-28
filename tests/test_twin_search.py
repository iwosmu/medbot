"""The simulated search (twin/search.py): Search this room, find the person, report the find, go back. The clock is passed in."""

import math

import pytest

from medbot.search import ret
from medbot.twin import params, signal
from medbot.twin.sim import Twin

from test_twin_proof import Log, house, run

PERSON = (4.6, 2.6)  # in the right room of the house: seen only through the door


def searched(people=(PERSON,), access_point=None, start=None):
    """A twin of the house with people, a log and the reports it made; the search started."""
    log, reports = Log(), []

    def report(find):
        reports.append(find)
        return {"id": f"c{len(reports)}"}

    twin = Twin(house(), now=0.0, emit=log, access_point=lambda: access_point, people=lambda: list(people), report=report)
    twin.start(0.0)
    twin.socket_opened()
    if start:
        twin.teleport(*start)
    answer = twin.search_start()
    return twin, log, reports, answer


def until_over(twin: Twin, limit_s: float = 600.0, now: float = 0.0) -> float:
    while twin.search.active and now < limit_s:
        now = run(twin, 1.0, now)
    return now


def test_the_search_finds_the_person_reports_it_with_its_radius_and_goes_back_to_the_start():
    twin, log, reports, answer = searched()
    assert answer["t"] == "search" and answer["phase"] == "walking" and len(answer["points"]) >= 2 and answer["covered"] >= 0.9
    now = until_over(twin)
    s = twin.search.report()
    assert s["phase"] == "done" and log.unmarked == []
    kinds = [k for k in log.kinds() if k.startswith("search.")]
    assert kinds == ["search.started", "search.found", "search.returning", "search.reported", "search.returned"]
    found = dict(log.events)["search.found"]
    # Within its radius of where the person is, and the radius is honest: not under half a body, not huge.
    assert math.dist((found["x"], found["y"]), PERSON) <= found["radius"] and 0.5 <= found["radius"] <= 1.5
    assert found["how"] == "depth"  # it turned to the person for the phone's depth reading
    assert len(reports) == 1 and reports[0]["radius"] == pytest.approx(found["radius"], abs=0.01) and "SIMULATION" in reports[0]["note"] and "simulated Cerber" in reports[0]["note"]
    assert s["reported"]["id"] == "c1" and s["find"]["seen"] >= 3
    # The access point is the start: the signal is good everywhere, so it goes back to where it started.
    assert s["report_to"]["why"] == "start"
    assert math.dist((twin.pose.x, twin.pose.y), (s["start"]["x"], s["start"]["y"])) < 0.3
    took = s["seconds"]
    run(twin, 5.0, now)
    assert twin.search.report()["seconds"] == took  # the time stops with the search


def test_with_nobody_there_it_looks_from_every_viewpoint_and_reports_nothing():
    twin, log, reports, _ = searched(people=())
    until_over(twin)
    s = twin.search.report()
    assert s["phase"] == "done" and s["find"] is None and reports == []
    assert s["next"] == len(s["points"]) - 1  # it walked to the last one
    assert dict(log.events)["search.returned"]["found"] is False
    assert "search.found" not in log.kinds() and "search.reported" not in log.kinds()


def test_it_sees_only_in_its_field_of_view_in_reach_and_not_through_walls():
    twin, *_ = searched(people=())
    twin.stop()
    search = twin.search
    twin.teleport(0.0, 0.0, 0.0)  # facing +x
    assert search._sees(1.5, 0.2) is not None
    assert search._sees(-1.0, 0.0) is None  # behind it
    assert search._sees(0.0, 1.8) is None  # 90 degrees to the left: outside the 90-degree view
    assert search._sees(5.0, 0.0) is None  # in line, but beyond the wall between the rooms
    twin.teleport(3.0, 1.5, 0.0)
    assert search._sees(4.9, -0.4) is None  # in the closet: its walls are in the way
    assert search._sees(5.0, 1.5) is not None


def test_stop_and_the_operators_own_goto_end_a_search():
    twin, log, _, _ = searched()
    now = run(twin, 3.0)
    twin.stop()
    assert twin.search.report()["phase"] == "stopped" and twin.search.report()["reason"] == "operator"
    assert ("search.stopped", dict(log.events)["search.stopped"]) and dict(log.events)["search.stopped"]["reason"] == "operator"
    run(twin, 3.0, now)
    assert twin.v == 0.0 and twin.w == 0.0  # it stays stopped: the search does not walk on
    twin.search_start()
    twin.goto(1.0, 1.0)
    assert twin.search.report()["phase"] == "stopped"
    twin.search_start()
    twin.teleport(0.5, 0.5)
    assert twin.search.report()["phase"] == "stopped"


def dead_right_room(walls_between, ap, at):
    """A signal model for the tests below: good in the left room, no link at all in the right one (x > 2)."""
    return (-50.0 if at[0] < 2.0 else -95.0), 0


FAR = (3.0, -1.0)  # in the right room's corner below the door: the wall between the rooms hides it from the left room


def test_a_find_is_held_on_the_robot_until_the_signal_is_good_and_a_weak_link_does_not_stop_the_search(monkeypatch):
    monkeypatch.setattr(signal, "measure", dead_right_room)
    twin, log, reports, _ = searched(people=(FAR,))
    until_over(twin)
    s = twin.search.report()
    assert s["phase"] == "done" and len(reports) == 1
    assert "link" not in [d.get("reason") for k, d in log.events if k == "twin.stopped"]  # the link stop is off while it searches
    found, reported = dict(log.events)["search.found"], dict(log.events)["search.reported"]
    assert found["rssi"] < ret.REPORT_DBM  # it saw the person where there is no link
    assert reported["rssi"] >= ret.REPORT_DBM and reported["held_s"] > 0  # and told only where the link is good
    to = s["report_to"]
    assert to["why"] == "signal" and to["x"] < 2.0 and to["metres"] > 0  # the nearest good place: in the left room, by the door
    assert math.dist((to["x"], to["y"]), (2.0, 1.5)) < 1.5
    assert math.dist((twin.pose.x, twin.pose.y), (to["x"], to["y"])) < 0.3


def test_a_plain_walk_still_stops_where_the_link_is_gone(monkeypatch):
    monkeypatch.setattr(signal, "measure", dead_right_room)
    log = Log()
    twin = Twin(house(), now=0.0, emit=log)
    twin.start(0.0)
    twin.socket_opened()
    twin.goto(*FAR)
    run(twin, 120.0)
    assert ("twin.stopped", "link") in [(k, d.get("reason")) for k, d in log.events]
    assert math.dist((twin.pose.x, twin.pose.y), FAR) > 0.5


def test_no_map_and_no_place_to_stand_are_refused_to_the_one_who_asked():
    assert Twin(None).search_start() == {"t": "rejected", "id": None, "reason": "no_map", "nearest": None, "what": "search"}


def test_the_state_carries_the_search_for_the_page():
    twin, *_ = searched()
    st = twin.state()["search"]
    assert set(st) >= {"phase", "points", "next", "covered", "see_m", "hfov_deg", "find", "reported", "report_to", "start", "report_dbm", "seconds"}
    assert Twin(house()).state()["search"] is None
