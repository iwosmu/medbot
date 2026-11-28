"""The conversation's tag (static/panel/voice/pin.js): where an "Injured person" tag goes when the operator
starts talking with a person, and when none goes. Run in node, which reads the same file the page does.

And one thing held from Python: the card may make and change a tag, and nothing else of the panel's api.js,
which can also plan and start real walks. The voice channel has no movement permissions (issue #19).
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

VOICE = Path(__file__).parent.parent / "src" / "medbot" / "static" / "panel" / "voice"
PIN = VOICE / "pin.js"


def node_starts() -> bool:
    node = shutil.which("node")
    try:
        return node is not None and subprocess.run([node, "-e", ""], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


needs_node = pytest.mark.skipif(not node_starts(), reason="node is not installed, or does not start")

TWIN = {"x": 1.0, "y": 2.0}
ROBOT = {"x": 3.0, "y": 0.4, "heading": 0.0}


def tag(x, y, type="casualty", status="open", name="Injured person 1"):
    return {"id": "abc", "type": type, "x": x, "y": y, "status": status, "name": name}


# What pinFor is asked, and what it must answer. Also run in a browser by hand when node does not start.
CASES = [
    # the simulated robot
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": []}, {"at": TWIN, "simulated": True, "stale": False}),
    ({"real": False, "look": None, "robot": ROBOT, "twin": TWIN, "incidents": []}, {"at": TWIN, "simulated": True, "stale": False}),
    ({"real": False, "look": None, "robot": None, "twin": None, "incidents": []}, "why"),
    # the real robot, on the map
    ({"real": True, "look": "live", "robot": ROBOT, "twin": TWIN, "incidents": []}, {"at": {"x": 3.0, "y": 0.4}, "simulated": False, "stale": False}),
    ({"real": True, "look": "stale", "robot": ROBOT, "twin": TWIN, "incidents": []}, {"at": {"x": 3.0, "y": 0.4}, "simulated": False, "stale": True}),
    # the real robot, not on the map: no tag, and never the simulated one's place
    ({"real": True, "look": "none", "robot": None, "twin": TWIN, "incidents": []}, "why"),
    ({"real": True, "look": None, "robot": None, "twin": TWIN, "incidents": []}, "why"),
    ({"real": True, "look": "live", "robot": {"x": None, "y": 0.4}, "twin": TWIN, "incidents": []}, "why"),
    # not twice
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": [tag(1.0, 3.4)]}, "existing"),  # 1.4 m away
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": [tag(1.0, 3.6)]}, {"at": TWIN, "simulated": True, "stale": False}),  # 1.6 m
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": [tag(1.0, 2.1, status="confirmed")]}, "existing"),
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": [tag(1.0, 2.1, type="fire")]}, {"at": TWIN, "simulated": True, "stale": False}),
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": [tag(1.0, 2.1, status="false_alarm")]}, {"at": TWIN, "simulated": True, "stale": False}),
    ({"real": False, "look": None, "robot": None, "twin": TWIN, "incidents": [tag(1.0, 2.1, status="resolved")]}, {"at": TWIN, "simulated": True, "stale": False}),
    ({"real": True, "look": "live", "robot": ROBOT, "twin": TWIN, "incidents": [tag(1.0, 2.0)]}, {"at": {"x": 3.0, "y": 0.4}, "simulated": False, "stale": False}),  # a tag at the twin's place is not at the robot's
]
WORDS = [
    ({"at": TWIN, "simulated": True, "stale": False}, "Injured person 2", "Injured person 2 tagged where the simulated Cerber stands. Drag the pin if the person is elsewhere."),
    ({"at": TWIN, "simulated": False, "stale": False}, "Injured person 2", "Injured person 2 tagged where Cerber stands. Drag the pin if the person is elsewhere."),
    ({"at": TWIN, "simulated": False, "stale": True}, None, "Injured person tagged at Cerber's last known place. Drag the pin if the person is elsewhere."),
    ({"existing": tag(1, 2)}, None, "Injured person 1 is already here: it is this conversation's tag."),
    ({"why": "No tag."}, None, "No tag."),
]
ORIGINS = [
    ({"at": TWIN, "simulated": True, "stale": False}, "Placed by the voice link where the simulated Cerber stood."),
    ({"at": TWIN, "simulated": False, "stale": False}, "Placed by the voice link where Cerber stood."),
    ({"at": TWIN, "simulated": False, "stale": True}, "Placed by the voice link at Cerber's last known place."),
    ({"existing": tag(1, 2)}, ""),  # a tag that was there already: the card did not place it, and does not say it did
    ({"why": "No tag."}, ""),
]
NOTES = [
    ("", "iv_1", "Voice interview iv_1"),
    (None, "iv_1", "Voice interview iv_1"),
    ("He waved.\n", "iv_1", "He waved.\nVoice interview iv_1"),
    ("Voice interview iv_1", "iv_1", "Voice interview iv_1"),  # a reload, a second page: the same line once
    ("Voice interview iv_1", "iv_2", "Voice interview iv_1\nVoice interview iv_2"),
]
SCRIPT = (
    "const cases = %s, words = %s, notes = %s, origins = %s;"
    "return { pins: cases.map((c) => m.pinFor(c)), words: words.map(([p, n]) => m.pinWords(p, n)), notes: notes.map(([had, id]) => m.noteWith(had, id)),"
    " origins: origins.map((p) => m.pinOrigin(p)), type: m.TYPE, near: m.NEAR_M };"
) % (json.dumps([c for c, _ in CASES]), json.dumps([[p, n] for p, n, _ in WORDS]), json.dumps([[had, i] for had, i, _ in NOTES]), json.dumps([p for p, _ in ORIGINS]))


def check(out: dict) -> None:
    """What pin.js answered to SCRIPT, against what this file expects. The same check whoever ran the script."""
    assert out["type"] == "casualty" and out["near"] == 1.5
    for (asked, want), got in zip(CASES, out["pins"], strict=True):
        if want == "why":
            assert set(got) == {"why"} and got["why"].startswith("No tag for this conversation"), (asked, got)
        elif want == "existing":
            assert set(got) == {"existing"} and got["existing"]["id"] == "abc", (asked, got)
        else:
            assert got == want, (asked, got)
    assert out["words"] == [w for _, _, w in WORDS]
    assert out["notes"] == [n for _, _, n in NOTES]
    assert out["origins"] == [o for _, o in ORIGINS]


@needs_node
def test_where_the_tag_goes_and_when_none_does():
    code = f"const m = await import({json.dumps(PIN.as_uri())});\nconst out = await (async () => {{ {SCRIPT} }})();\nconsole.log(JSON.stringify(out));"
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    check(json.loads(r.stdout))


def test_the_rule_needs_nothing_of_the_page():
    code = PIN.read_text()
    assert "import " not in re.sub(r"//.*", "", code)  # no imports: node can run it, and it cannot reach the api
    for never in ("document", "window", "fetch(", "state."):
        assert never not in re.sub(r"//.*", "", code), never


def test_the_card_takes_two_tag_functions_from_the_panels_api_and_nothing_else():
    """api.js can plan and start real walks (planWalk, startWalk), stop and send the twin. None of it is the card's."""
    taken = {}
    for f in sorted(VOICE.glob("*.js")):
        code = re.sub(r"//.*", "", f.read_text())
        assert not re.search(r"import\s*\*\s*as\s+\w+\s+from\s*['\"][^'\"]*api\.js", code), f"{f.name} takes all of api.js"
        assert "import(" not in code, f"{f.name} imports at run time"
        for names, source in re.findall(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", code):
            if source.endswith("/api.js"):
                taken[f.name] = sorted(n.strip() for n in names.split(","))
    assert taken == {"index.js": ["createIncident", "updateIncident"]}
    for f in VOICE.glob("*.js"):
        code = re.sub(r"//.*", "", f.read_text())
        for never in ("planWalk", "startWalk", "goto(", "teleport(", "placeRobot", "setPlacing", "deleteIncident"):
            assert never not in code, f"{f.name} uses {never}"


def test_the_tag_is_made_once_the_page_has_the_line_and_never_selected():
    card = re.sub(r"//.*", "", (VOICE / "index.js").read_text())
    assert 'link.heard === "on" && !pinned && !MOCK' in card  # not a page that only listens, not in mock mode
    assert "select(" not in card and "tag-drop" not in card  # either opens a field, and T does nothing while one has the focus
    assert 'updateIncident(tag.id, { note })' in card and "text" not in re.findall(r"updateIncident\(tag\.id, \{([^}]*)\}", card)[0]
