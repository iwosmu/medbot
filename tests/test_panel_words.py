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


def test_building_search_progress_tracks_camera_coverage_and_reports_unsearched_floor():
    running, timed, done = words("""
      const coverage = { reachable_m2: 50, searched_m2: 20, remaining_m2: 30, fraction: .4, complete: false };
      const explore = { seen_m2: 46, coverage, budget_s: null };
      const s = { area: 'building', phase: 'walking', seconds: 120, explore };
      return [w.searchWords(s), w.searchWords({ ...s, phase: 'done', explore: { ...explore, budget_s: 300 } }),
        w.searchWords({ ...s, phase: 'done', explore: { ...explore, coverage:
          { reachable_m2: 50, searched_m2: 50, remaining_m2: 0, fraction: 1, complete: true } } })];
    """)
    assert running["progress"] == 0.4 and "Camera searched 20.00 of 50.00 m²" in running["line"]
    assert "30.00 m² left" in timed["line"] and "300 s limit" in timed["line"]
    assert "still to search" in timed["title"] and "limit" not in running["line"]
    assert done["title"] == "Reachable floor searched"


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


# --- Lead to safety (docs/lead.md) ---------------------------------------------------------


def lead_words(report, real=False):
    return words(f"return w.leadWords({json.dumps(report)}, {json.dumps(real)});")


RULES = {"leg_m": 3.0, "mps": 0.3, "near_m": 4.0, "wait_s": 20.0, "short_m": 1.5}
PLANNED = {"state": "planned", "exit": {"name": "Main entrance", "source": "scan"}, "length_m": 14.36, "walk_m": 12.85, "legs": 5, "rules": RULES}


def test_the_lead_card_with_no_exit_has_one_button_that_is_off():
    w = lead_words({"state": "idle", "exits": 0, "why_off": "no exit on the map: add an exit on the map first"})
    assert w["buttons"] == [["plan", "Add an exit on the map first", True, True]]
    assert lead_words({"state": "idle", "exits": 2})["buttons"] == [["plan", "Lead to safety", True]]


def test_a_real_lead_that_is_off_says_how_to_switch_it_on_and_has_no_button():
    w = lead_words({"state": "idle", "exits": 2, "allowed": False, "why_off": "real leads are off: start medbot with --allow-lead (and --allow-walk)"}, True)
    assert w["buttons"] == [] and "--allow-lead" in w["line"]


def test_the_plan_card_names_the_exit_the_metres_and_warns_for_an_exit_from_the_building_plan():
    w = lead_words(PLANNED)
    assert w["title"] == "Main entrance, 14.4 m" and w["warn"] is None and w["buttons"] == [["go", "Confirm", True], ["cancel", "Cancel", False]]
    assert "5 legs of at most 3.0 m at 0.3 m/s" in w["line"] and "Nothing moves until you confirm" in w["line"]
    w = lead_words(PLANNED | {"exit": {"name": "Main entrance", "source": "plan"}})
    assert w["warn"] == "This exit comes from the building plan and was not checked on the floor."


def test_each_state_has_its_one_big_button():
    base = PLANNED | {"along_m": 3.0, "legs_done": 1, "leg": 2, "seen_s": None, "says": "I wait for you."}
    big = {s: [b[:2] for b in lead_words(base | {"state": s, "note": "The person is not following: not seen for 20 s"})["buttons"] if b[2]]
           for s in ("walking", "turning", "looking", "waiting", "not_following", "going_back", "at_exit", "ended")}  # fmt: skip
    assert big == {"walking": [], "turning": [["follows", "Person follows"]], "looking": [["follows", "Person follows"]], "waiting": [["follows", "Person follows"]],
                   "not_following": [["back", "Go back to the person"]], "going_back": [["follows", "Person follows"]], "at_exit": [["clear", "Done"]], "ended": [["clear", "Done"]]}  # fmt: skip
    w = lead_words(base | {"state": "not_following", "note": "The person is not following: not seen for 20 s"})
    assert w["title"] == "The person is not following" and w["line"] == "Not seen for 20 s. Cerber stays here."
    assert [b[1] for b in w["buttons"]] == ["Go back to the person", "Go on anyway", "End"]
    assert lead_words(base | {"state": "at_exit", "legs_done": 1, "seconds": 40})["line"].endswith("· 1 leg")


def test_a_paused_lead_says_the_watchdog_has_cerber_and_a_walk_back_asks_the_operator():
    base = PLANNED | {"along_m": 3.0, "legs_done": 1, "leg": 2, "seen_s": None}
    w = lead_words(base | {"state": "paused", "paused_from": "walking"})
    assert w["title"] == "Paused: the link was lost" and "The watchdog has Cerber" in w["line"] and w["buttons"] == [["end", "End the lead", False]]
    w = lead_words(base | {"state": "not_following", "walked_back": True, "note": "The link was lost and the watchdog walked Cerber back: Go back, Go on or End"})
    assert w["title"] == "Cerber was walked back" and w["line"] == "The link was lost and the watchdog walked Cerber back. Cerber stays here."
    assert [b[1] for b in w["buttons"]] == ["Go back to the person", "Go on anyway", "End"]
    lines = tell([
        {"kind": "lead.paused", "data": {"why": "the simulated link was lost: the watchdog has Cerber", "source": "sim"}},
        {"kind": "lead.resumed", "data": {"how": "the link is back", "walked_back": False, "source": "sim"}},
        {"kind": "lead.resumed", "data": {"how": "the link is back", "walked_back": True, "source": "sim"}},
    ])  # fmt: skip
    assert lines[0]["text"] == "Simulated lead paused: the simulated link was lost: the watchdog has Cerber" and lines[0]["warn"]
    assert lines[1]["text"] == "Simulated lead goes on: the link is back"
    assert lines[2]["text"] == "Simulated lead: the link is back; the watchdog walked Cerber back"


def test_the_log_says_what_the_lead_did_and_whose_it_was():
    lines = tell([
        {"kind": "lead.planned", "data": {"exit": "Main entrance", "length_m": 14.36, "legs": 5, "source": "sim"}},
        {"kind": "lead.person_not_seen", "data": {"why": "not seen for 20 s", "source": "sim"}},
        {"kind": "lead.ended", "data": {"reason": "at the exit", "source": "real"}},
        {"kind": "walk.turn", "data": {"heading": 3.1, "source": "real"}},
    ])  # fmt: skip
    assert lines[0]["text"].startswith("Simulated lead planned: Main entrance, 14.4 m by path, 5 legs") and lines[0]["sim"]
    assert lines[1]["warn"] and not lines[2]["warn"] and not lines[2]["sim"]
    assert lines[3]["text"] == "Real Cerber turns on the spot to look back"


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


def test_the_log_says_the_odometry_scale_and_the_placement_after_a_walk():
    """nav/walk.py after a real walk: the check block in walk.ended, the scale offered (never applied), the new placement."""
    lines = tell([
        {"kind": "walk.ended", "data": {"outcome": "arrived", "walked_m": 2.1, "check": {"phone_m": 2.09, "odom_m": 1.44}, "source": "real"}},
        {"kind": "walk.odom_scale", "data": {"percent": 69, "phone_m": 2.09, "odom_m": 1.44, "scale": 1.0, "suggest": 1.45, "source": "real"}},
        {"kind": "walk.odom_placed", "data": {"by": "phone", "gap_m": 0.66, "source": "real"}},
        {"kind": "walk.odom_kept", "data": {"reason": "the check against the odometry stopped the walk: place the robot again", "source": "real"}},
    ])  # fmt: skip
    assert lines[0]["text"] == "Real Cerber arrived, walked 2.10 m (phone 2.09 m, odometry 1.44 m)"
    assert lines[1]["text"] == "Real Cerber: the odometry reads 69 % of the phone over a straight 2.09 m (now --robot-odom-scale 1; 1.45 would match the phone; not applied)"
    assert lines[2]["text"] == "Real Cerber: the odometry placed from the phone again after the walk (they were 0.66 m apart)"
    assert lines[3]["text"].startswith("Real Cerber: the odometry not placed again: the check against the odometry stopped the walk")


def test_a_find_from_the_phone_is_said_with_counts_and_whether_it_is_on_the_map():
    """What the phone gathered with no connection (src/medbot/phonefind.py). A find with no tag has only this line to show it."""
    lines = tell([
        {"kind": "find.received", "data": {"find_id": "f1", "turns": 11, "scene_turns": 5, "pictures": 3, "reason": "done", "placed": True, "no_place": None}},
        {"kind": "find.received", "data": {"find_id": "f2", "turns": 4, "scene_turns": 0, "pictures": 1, "reason": "no_answer", "placed": False,
                                           "no_place": "the phone had not found its saved place"}},
        {"kind": "find.received", "data": {"find_id": "f3", "scene_turns": 1, "placed": False}},
        {"kind": "find.received", "data": {"find_id": "f4", "scene_turns": 2, "pictures": 2, "placed": True, "incident": None, "no_tag": "the panel made no tag"}},
    ])  # fmt: skip
    assert [line["text"] for line in lines] == [
        "Person found with no connection: 5 answers, 3 pictures, tagged on the map",
        "Person found with no connection: 0 answers, 1 picture. Not on the map: the phone had not found its saved place",
        "Person found with no connection: 1 answer, 0 pictures. Not on the map: its place is not known",
        "Person found with no connection: 2 answers, 2 pictures. Its place is known, but no tag was made: the panel made no tag",
    ]
    assert all(line["warn"] and not line["sim"] for line in lines)  # a person: the operator must not miss it, and it is not the simulation's
