"""What the menu says in words (static/panel/menu/words.js): run in node, which reads the same file the page does."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WORDS = Path(__file__).parent.parent / "src" / "medbot" / "static" / "panel" / "menu" / "words.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def words(script: str):
    """Run a few lines with words.js imported as `w`; they `return` what the test looks at."""
    code = f"const w = await import({json.dumps(WORDS.as_uri())});\nconst out = await (async () => {{ {script} }})();\nconsole.log(JSON.stringify(out));"
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def tell(events: list[dict]) -> list[dict]:
    return words(f"const tell = w.createTeller(); return {json.dumps(events)}.map((e, i) => tell({{ seq: i + 1, ts: '2026-11-28T15:02:11Z', ...e }}));")


def test_the_log_says_which_lines_are_of_the_simulation():
    """Finding 3 of the review: "Cerber stopped: signal too weak" read as if the robot's link had been measured."""
    sim = {"source": "sim"}
    lines = tell([
        {"kind": "twin.goto", "data": {"x": 3.2, "y": -1.5} | sim},
        {"kind": "twin.arrived", "data": {"x": 3.2, "y": -1.5} | sim},
        {"kind": "twin.stopped", "data": {"reason": "link"} | sim},
        {"kind": "twin.stopped", "data": {"reason": "operator"} | sim},
        {"kind": "twin.rejected", "data": {"what": "goto", "x": 9, "y": 9, "reason": "occupied"} | sim},
        {"kind": "twin.rejected", "data": {"what": "teleport", "x": 9, "y": 9, "reason": "occupied"} | sim},
        {"kind": "twin.teleport", "data": {"x": 1, "y": 2} | sim},
        {"kind": "twin.blocked", "data": {"x": 1, "y": 2} | sim},
        {"kind": "battery.low", "data": {"pct": 20.0} | sim},
        {"kind": "signal.low", "data": {"rssi": -76} | sim},
    ])  # fmt: skip
    assert [line["text"] for line in lines] == [
        "Simulated Cerber sent to 3.2, −1.5", "Simulated Cerber arrived", "Simulated Cerber stopped: simulated link gone", "Simulated Cerber stopped",
        "Simulated Cerber cannot reach 9.0, 9.0", "Simulated Cerber cannot stand at 9.0, 9.0", "Simulated Cerber put at 1.0, 2.0", "Simulated Cerber is blocked",
        "Simulated battery under 20 %", "Simulated signal is weak",
    ]  # fmt: skip
    assert all(line["sim"] for line in lines)


def test_an_old_line_of_the_twin_is_simulated_too_and_the_operators_own_lines_are_not():
    lines = tell([
        {"kind": "signal.low", "data": {"rssi": -76}},  # written before the twin said "source"
        {"kind": "twin.stopped", "data": {"reason": "link"}},
        {"kind": "battery.low", "data": {"pct": 19.0, "source": "measured"}},  # one day, from the robot
        {"kind": "mission.started", "data": {"map": "space"}},
        {"kind": "incident.created", "data": {"id": "k3f9", "type": "fire", "name": "Fire 1"}},
        {"kind": "incident.updated", "data": {"id": "k3f9", "type": "fire", "name": "Fire 1", "changed": {"status": "confirmed"}, "was": {"status": "open"}}},
    ])  # fmt: skip
    assert [(line["text"], line["sim"]) for line in lines] == [
        ("Simulated signal is weak", True), ("Simulated Cerber stopped: simulated link gone", True), ("Battery under 20 %", False),
        ("Mission started", False), ("Fire 1 placed", False), ("Fire 1 confirmed", False),
    ]  # fmt: skip


def test_the_log_says_what_a_blocked_path_tag_did():
    sim = {"source": "sim"}
    lines = tell([
        {"kind": "twin.replanned", "data": {"id": 7, "x": 8.0, "y": 0.0, "because": "blocked_tag"} | sim},
        {"kind": "twin.blocked", "data": {"x": 1.6, "y": 1.0, "by": "tag"} | sim},
        {"kind": "twin.rejected", "data": {"what": "goto", "x": 4.0, "y": 3.0, "reason": "blocked"} | sim},
        {"kind": "twin.rejected", "data": {"what": "teleport", "x": 4.0, "y": 3.0, "reason": "blocked"} | sim},
    ])  # fmt: skip
    assert [(line["text"], line["warn"]) for line in lines] == [
        ("Simulated Cerber goes another way: blocked path", False), ("Simulated Cerber stopped at a blocked path: no way round", True),
        ("Simulated Cerber cannot reach 4.0, 3.0: blocked path", True), ("Simulated Cerber cannot stand at 4.0, 3.0: blocked path", True),
    ]  # fmt: skip


def test_why_the_twin_stopped_or_refused_in_the_one_line():
    said = words("return { link: w.stoppedWords('link'), silent: w.stoppedWords('silent'), blocked: w.stoppedWords('blocked'), asked: w.stoppedWords('operator'), "
                 "go: w.rejectedWords('occupied'), put: w.rejectedWords('occupied', true), tag: w.rejectedWords('blocked'), new_one: w.rejectedWords('something new', true) };")  # fmt: skip
    assert said == {
        "link": "The simulated Cerber stopped: its simulated link is gone.", "silent": "The simulated Cerber stopped: no page was watching.",
        "blocked": "The simulated Cerber stopped: the way is blocked.", "asked": None,
        "go": "Cerber cannot reach that place: something is in the way.", "put": "Cerber cannot stand there: something is in the way.",
        "tag": "Cerber cannot reach that place: a Blocked path tag is in the way.", "new_one": "Cerber cannot stand there.",
    }  # fmt: skip


def test_the_log_says_a_real_walk_in_its_own_words_and_marks_what_went_wrong():
    real = {"source": "real"}
    lines = tell([
        {"kind": "walk.planned", "data": {"id": 1, "x": 3.0, "y": 2.0, "length_m": 2.24} | real},
        {"kind": "walk.started", "data": {"id": 1, "length_m": 2.24, "checked_by_odometry": True} | real},
        {"kind": "walk.ended", "data": {"id": 1, "outcome": "arrived", "reason": "0.12 m from the goal, as believed", "walked_m": 2.1} | real},
        {"kind": "walk.ended", "data": {"id": 2, "outcome": "lost pose", "reason": "the phone and the odometry disagree by 0.51 m", "walked_m": 0.8} | real},
        {"kind": "walk.refused", "data": {"x": 9.0, "y": 9.0, "reason": "goal off the map"} | real},
        {"kind": "walk.started", "data": {"id": 3, "length_m": 1.0, "checked_by_odometry": False} | real},
    ])  # fmt: skip
    assert [(line["text"], line["warn"], line["sim"]) for line in lines] == [
        ("Real Cerber: walk planned to 3.0, 2.0, 2.2 m", False, False),
        ("Real Cerber started walking, 2.2 m", False, False),
        ("Real Cerber arrived, walked 2.10 m", False, False),
        ("Real Cerber stopped, position lost: the phone and the odometry disagree by 0.51 m, walked 0.80 m", True, False),
        ("Real Cerber: walk refused: goal off the map", True, False),
        ("Real Cerber started walking, 1.0 m, no odometry to check against", False, False),
    ]  # fmt: skip


def test_the_search_says_each_step_and_says_it_is_simulated():
    sim = {"source": "sim"}
    lines = tell([
        {"kind": "search.started", "data": {"viewpoints": 3, "covered": 0.953} | sim},
        {"kind": "search.found", "data": {"x": -6.2, "y": -1.1, "radius": 0.56, "how": "depth"} | sim},
        {"kind": "search.returning", "data": {"x": -2.7, "y": 0.4, "dbm": -66.3, "to": "signal", "metres": 4.1} | sim},
        {"kind": "search.returning", "data": {"x": -2.7, "y": 0.4, "dbm": -61, "to": "signal", "metres": 0.0} | sim},
        {"kind": "search.returning", "data": {"x": 0, "y": 0, "dbm": -38, "to": "start", "metres": None} | sim},
        {"kind": "search.reported", "data": {"held_s": 5.3} | sim},
        {"kind": "search.returned", "data": {"seconds": 71.0, "found": True} | sim},
        {"kind": "search.returned", "data": {"seconds": 81.6, "found": False} | sim},
        {"kind": "search.stopped", "data": {"reason": "operator"} | sim},
        {"kind": "search.stopped", "data": {"reason": "blocked"}},  # an old line with no source: still the simulation's
    ])  # fmt: skip
    assert [line["text"] for line in lines] == [
        "Simulated search started: 3 viewpoints, 95 % of the floor in view",
        "Simulated search found a person at −6.2, −1.1, within 0.6 m",
        "Simulated Cerber goes back to report, to −2.7, 0.4 (simulated signal −66 dBm)",
        "Simulated Cerber reports from where it stands (simulated signal −61 dBm)",
        "Simulated Cerber goes back to report, to 0.0, 0.0 (its start)",
        "Simulated injured person reported, 5 s after the find",
        "Simulated search done in 71 s: person found and reported",
        "Simulated search done in 82 s: nobody found",
        "Simulated search stopped by the operator",
        "Simulated search stopped: the way is blocked",
    ]  # fmt: skip
    assert all(line["sim"] for line in lines)
    assert [line["warn"] for line in lines] == [False, True, False, False, False, False, False, False, False, True]


def test_the_search_block_reads_the_twins_report():
    out = words("""
      const report = { area: "room", phase: "walking", seconds: 12.4, points: [[0, 0], [1, 1], [2, 2]], next: 1, covered: 0.95, report_dbm: -70,
                       find: null, reported: null, report_to: null };
      const found = { ...report, phase: "returning", find: { x: -6.2, y: -1.1, radius: 0.56, how: "depth", seen: 11 },
                      report_to: { x: -2.7, y: 0.4, dbm: -66.3, why: "signal", metres: 4.1 } };
      const done = { ...found, phase: "done", seconds: 71.2, reported: { id: "c1", at_s: 70.9 } };
      return [w.searchWords(null), w.searchWords(report), w.searchWords({ ...report, phase: "facing" }), w.searchWords(found), w.searchWords(done),
              w.searchWords({ ...report, phase: "stopped", reason: "operator" }), w.searchRefusedWords("no_map"), w.searchRefusedWords("what")];
    """)
    ready, walking, facing, returning, done, stopped, no_map, other = out
    assert ready["title"] == "Ready" and ready["start"] is True
    assert walking["line"] == "Viewpoint 2 of 3 · 95 % of the floor in view · 12 s" and walking["progress"] == 1 / 3 and walking["start"] is False
    assert facing["title"] == "Person seen: turning to it" and facing["start"] is False
    assert returning["title"] == "Person found: going back to report"
    assert returning["find"] == "Simulated person at −6.2, −1.1 m, within 0.6 m · range from depth"
    assert returning["line"].startswith("To −2.7, 0.4, the nearest place with −66 dBm")
    assert returning["report"] == "Held on the robot until the simulated signal is −70 dBm or better"
    assert done["title"] == "Person found and reported" and done["report"] == "Reported as a simulated Injured person at 71 s" and done["start"] is True
    assert stopped["title"] == "Search stopped" and stopped["line"] == "Stopped by the operator · after 12 s"
    assert no_map == "There is no map to search." and other == "The search could not start."


def test_the_real_robots_search_is_not_called_simulated():
    real = {"source": "real"}
    lines = tell([
        {"kind": "search.planned", "data": {"viewpoints": 1, "covered": 0.992} | real},
        {"kind": "search.refused", "data": {"reason": "real searches are off: start medbot with --allow-search (and --allow-walk)"} | real},
        {"kind": "search.found", "data": {"x": 3.9, "y": -0.7, "radius": 0.71} | real},
        {"kind": "search.returning", "data": {"x": 1.0, "y": 1.0, "to": "where the search started"} | real},
        {"kind": "search.stopped", "data": {"reason": "a stop came between two legs"} | real},
    ])  # fmt: skip
    assert [line["text"] for line in lines] == [
        "Real Cerber's search planned: 1 viewpoint, 99 % of the floor in view",
        "Real Cerber's search refused: real searches are off: start medbot with --allow-search (and --allow-walk)",
        "Real Cerber's search found a person at 3.9, −0.7, within 0.7 m",
        "Real Cerber goes back, to 1.0, 1.0 (where the search started)",
        "Real Cerber's search stopped: a stop came between two legs",
    ]  # fmt: skip
    assert not any(line["sim"] for line in lines)
    assert [line["warn"] for line in lines] == [False, True, True, False, True]


def test_a_new_map_from_the_phone_has_its_own_line():
    lines = tell([
        {"kind": "map.changed", "data": {"map": "scan-20261128-210147", "version": 1, "from": "phone scan"}},
        {"kind": "twin.stopped", "data": {"reason": "map", "source": "sim"}},
    ])  # fmt: skip
    assert [(line["text"], line["sim"]) for line in lines] == [
        ("New map from the phone: scan-20261128-210147", False), ("Simulated Cerber stopped: a new map came", True),
    ]  # fmt: skip


def test_explore_and_recovery_lines_and_refusals():
    sim = {"source": "sim"}
    lines = tell([
        {"kind": "search.started", "data": {"area": "building", "strategy": "gain", "budget_s": 600} | sim},
        {"kind": "search.paused", "data": {"area": "building", "why": "link"} | sim},
        {"kind": "search.resumed", "data": {"area": "building", "walked_back": False} | sim},
        {"kind": "search.resumed", "data": {"area": "building", "walked_back": True} | sim},
        {"kind": "recovery.state", "data": {"state": "back", "leg": 2, "reason": "walking back"} | sim},
        {"kind": "recovery.bumped", "data": {"x": 1.2, "y": 0.4, "state": "back"} | sim},
    ])
    assert [line["text"] for line in lines] == [
        "Simulated exploration of the building started (most new floor a second, 600 s)",
        "Simulated exploration paused: the simulated link is gone, the watchdog has Cerber",
        "Simulated exploration goes on",
        "Simulated exploration: Cerber was walked back, it goes back to report",
        "Simulated Cerber link-loss: back (leg 2) · walking back",
        "Simulated Cerber walk back stopped by a wall at 1.2, 0.4",
    ]
    assert all(line["sim"] for line in lines)
    assert lines[1]["warn"] is True
    refused = words("return { rec: w.rejectedWords('recovery'), link: w.rejectedWords('link'), srec: w.searchRefusedWords('recovery'), slink: w.searchRefusedWords('link') };")
    assert "watchdog" in refused["rec"] and "link is down" in refused["link"]
    assert "watchdog" in refused["srec"] and "link is down" in refused["slink"]


def test_the_log_says_what_happened_to_a_place():
    """The places beside the map (docs/places.md): added, renamed, moved, checked, noted, removed, all by the operator."""
    aed = {"id": "p1", "kind": "aed", "label": "AED", "name": "AED by the lab", "x": 1.0, "y": 2.0, "by": "operator"}
    lines = tell([
        {"kind": "place.added", "data": aed | {"source": "operator"}},
        {"kind": "place.changed", "data": aed | {"changed": {"name": "AED by the lab"}, "was": {"name": "AED 1"}}},
        {"kind": "place.changed", "data": aed | {"changed": {"x": 1.5, "source": "operator"}, "was": {"x": 1.0, "source": "plan"}}},
        {"kind": "place.changed", "data": aed | {"changed": {"source": "operator"}, "was": {"source": "plan"}}},
        {"kind": "place.changed", "data": aed | {"changed": {"note": "behind the door"}, "was": {"note": ""}}},
        {"kind": "place.removed", "data": aed},
    ])  # fmt: skip
    assert [line["text"] for line in lines] == [
        "Place added: AED by the lab (AED)", "Place renamed: AED 1 is now AED by the lab", "Place moved: AED by the lab",
        "Place checked: AED by the lab is there", "AED by the lab: note written", "Place removed: AED by the lab",
    ]  # fmt: skip
    assert not any(line["sim"] for line in lines)


def test_a_line_with_a_point_in_a_room_says_the_room():
    """src/medbot/areas.py adds "area" (the room's name) to the events of a point: the line ends with it."""
    lines = tell([
        {"kind": "incident.created", "data": {"id": "t1", "type": "casualty", "name": "Injured person 1", "x": 1, "y": 2, "area": "Kitchen"}},
        {"kind": "place.added", "data": {"id": "p1", "kind": "aed", "label": "AED", "name": "AED 1", "x": 1, "y": 2, "area": "Hall"}},
        {"kind": "place.removed", "data": {"id": "p1", "kind": "aed", "label": "AED", "name": "AED 1", "x": 1, "y": 2, "area": "Hall"}},
        {"kind": "twin.goto", "data": {"x": 3.2, "y": -1.5, "source": "sim"}},
    ])  # fmt: skip
    assert [line["text"] for line in lines] == [
        "Injured person 1 placed · in Kitchen", "Place added: AED 1 (AED) · in Hall", "Place removed: AED 1", "Simulated Cerber sent to 3.2, −1.5",
    ]  # fmt: skip
