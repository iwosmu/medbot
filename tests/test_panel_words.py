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
        "Simulated Cerber sent to 3.2, −1.5", "Simulated Cerber arrived", "Simulated Cerber stopped: simulated signal too weak", "Simulated Cerber stopped",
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
        ("Simulated signal is weak", True), ("Simulated Cerber stopped: simulated signal too weak", True), ("Battery under 20 %", False),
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
        "link": "The simulated Cerber stopped: its simulated signal is too weak.", "silent": "The simulated Cerber stopped: no page was watching.",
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


def test_a_new_map_from_the_phone_has_its_own_line():
    lines = tell([
        {"kind": "map.changed", "data": {"map": "scan-20261128-210147", "version": 1, "from": "phone scan"}},
        {"kind": "twin.stopped", "data": {"reason": "map", "source": "sim"}},
    ])  # fmt: skip
    assert [(line["text"], line["sim"]) for line in lines] == [
        ("New map from the phone: scan-20261128-210147", False), ("Simulated Cerber stopped: a new map came", True),
    ]  # fmt: skip
