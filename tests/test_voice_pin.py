"""The conversation's tag (static/panel/voice/pin.js): where an "Injured person" tag goes when the operator
starts talking with a person, and when none goes. Run in node, which reads the same file the page does.

And one thing held from Python: the card may make and change a tag, and nothing else of the panel's api.js,
which can also plan and start real walks. The voice channel has no movement permissions (issue #19).
"""

import json
import posixpath
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from medbot.incidents.api import MAX_TEXT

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
    ("Voice interview iv_10", "iv_1", "Voice interview iv_10\nVoice interview iv_1"),  # a whole line, not a part of one
    # Only the newest five interviews are named: each conversation at a tag adds a line, and the server takes 2000 characters.
    ("\n".join(f"Voice interview iv_{i}" for i in range(1, 6)), "iv_6", "\n".join(f"Voice interview iv_{i}" for i in range(2, 7))),
    ("Placed by the voice link where Cerber stood.\nVoice interview iv_1\nHe waved.\n" + "\n".join(f"Voice interview iv_{i}" for i in range(2, 6)), "iv_6",
     "Placed by the voice link where Cerber stood.\nHe waved.\n" + "\n".join(f"Voice interview iv_{i}" for i in range(2, 7))),  # the oldest line goes, the operator's words stay
    # Never a note longer than the server takes: older lines go first, and a note full of the operator's own words is left as it is.
    ("Voice interview iv_1\n" + "x" * 1960, "iv_2", "x" * 1960 + "\nVoice interview iv_2"),
    ("x" * 1990, "iv_1", "x" * 1990),
    ("x" * 1979, "iv_1", "x" * 1979 + "\nVoice interview iv_1"),  # 2000 characters exactly
]
SCRIPT = (
    "const cases = %s, words = %s, notes = %s, origins = %s;"
    "return { pins: cases.map((c) => m.pinFor(c)), words: words.map(([p, n]) => m.pinWords(p, n)), notes: notes.map(([had, id]) => m.noteWith(had, id)),"
    " origins: origins.map((p) => m.pinOrigin(p)), type: m.TYPE, near: m.NEAR_M, max: m.NOTE_MAX, kept: m.KEPT };"
) % (json.dumps([c for c, _ in CASES]), json.dumps([[p, n] for p, n, _ in WORDS]), json.dumps([[had, i] for had, i, _ in NOTES]), json.dumps([p for p, _ in ORIGINS]))


def check(out: dict) -> None:
    """What pin.js answered to SCRIPT, against what this file expects. The same check whoever ran the script."""
    assert out["type"] == "casualty" and out["near"] == 1.5
    assert (out["max"], out["kept"]) == (MAX_TEXT, 5)  # the note's limit is the server's own
    for (asked, want), got in zip(CASES, out["pins"], strict=True):
        if want == "why":
            assert set(got) == {"why"} and got["why"].startswith("No tag for this conversation"), (asked, got)
        elif want == "existing":
            assert set(got) == {"existing"} and got["existing"]["id"] == "abc", (asked, got)
        else:
            assert got == want, (asked, got)
    assert out["words"] == [w for _, _, w in WORDS]
    assert out["notes"] == [n for _, _, n in NOTES]
    assert all(len(n) <= MAX_TEXT for n in out["notes"])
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


QUOTED = r"""(?P<q>['"`])(?P<spec>(?:(?!(?P=q)).)*)(?P=q)"""
# Every way a module can be named in a file: `import … from "x"`, `import "x"`, `export … from "x"`. The part
# between the word and the name (the clause) says what is taken.
STATIC = re.compile(r"\b(?P<word>import|export)\b(?P<clause>[^'\"`;()=]*?)(?:\bfrom\s*)?" + QUOTED)
DYNAMIC = re.compile(r"\bimport\s*\(")  # import("x"), and import(anything): what it names cannot be read from the file


def code_of(text: str) -> str:
    """The file without its comments, so a route or a function named in one is not taken for code."""
    return re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


def taken_from_api(code: str, name: str = "index.js") -> set[str]:
    """Every name `code` (a file of the card's, in static/panel/voice/) takes from the panel's api.js, from
    all of its import lines together. "*" for everything (a namespace import), "default" for a default
    import, "" for an import that names nothing. Fails on an import at run time."""
    assert not DYNAMIC.search(code), f"{name} imports at run time"
    taken: set[str] = set()
    for found in STATIC.finditer(code):
        module = re.split(r"[?#]", found["spec"])[0]  # "../api.js?x" is the same file
        if not module.startswith("."):
            continue  # a word in a sentence, not a file of the panel
        if posixpath.normpath(posixpath.join("panel/voice", module)) != "panel/api.js":
            continue
        clause = found["clause"].strip()
        if found["word"] == "export" and not clause:
            continue  # "export … = "x"": not an import
        names, rest = re.subn(r"\{([^}]*)\}", "", clause)
        for inner in re.findall(r"\{([^}]*)\}", clause):
            taken |= {n.split(" as ")[0].strip() for n in inner.split(",") if n.strip()}  # "goWalk as tag" is goWalk
        names = names.replace(",", " ").strip()
        if "*" in names:
            taken.add("*")
        elif names:
            taken.add("default")
        elif not rest:
            taken.add("")
    return taken


def test_the_card_takes_two_tag_functions_from_the_panels_api_and_nothing_else():
    """api.js can plan and start real walks (planWalk, goWalk), stop and send the twin. None of it is the card's.
    Every import of api.js in every file of the card is read, however it is written, and all of them together
    must be the two functions."""
    files = sorted(VOICE.glob("*.js"))
    assert {"index.js", "link.js", "transcript.js", "pin.js", "camera.js"} <= {f.name for f in files}
    taken = {f.name: taken_from_api(code_of(f.read_text()), f.name) for f in files}
    found = {name: sorted(names) for name, names in taken.items() if names}
    assert found == {"index.js": ["createIncident", "updateIncident"]}, f"the card takes {found} from api.js"
    assert "api.js" not in code_of((VOICE / "phone.html").read_text())
    exported = set(re.findall(r"^export (?:async )?function (\w+)", (VOICE.parent / "api.js").read_text(), re.M))
    assert {"createIncident", "updateIncident", "planWalk", "goWalk", "placeRobot", "teleport", "goto"} <= exported  # the names below are the real ones
    # And none of the rest is called under its own name, wherever it might have come from. (start and stop are also
    # the names of the link's own two functions: the imports above are what holds those.)
    for f in files:
        code = code_of(f.read_text())
        for never in sorted(exported - {"createIncident", "updateIncident", "start", "stop"}) + ["setPlacing"]:
            assert not re.search(r"(?<![.\w])" + re.escape(never) + r"\s*\(", code), f"{f.name} calls {never}"


@pytest.mark.parametrize(
    "code, taken",
    [
        ('import { createIncident, updateIncident } from "../api.js";', {"createIncident", "updateIncident"}),
        # What the old test let through (it kept one import line for each file, and read one way of writing it).
        ('import { goWalk } from "../api.js";\nimport { createIncident, updateIncident } from "../api.js";', {"goWalk", "createIncident", "updateIncident"}),
        ('import { createIncident, updateIncident } from "../api.js";\nimport {planWalk as plan,goWalk}from\'../api.js\';', {"planWalk", "goWalk", "createIncident", "updateIncident"}),
        ('import * as api from "../api.js";', {"*"}),
        ('import api from "../api.js";', {"default"}),
        ('import api, { createIncident } from "../api.js";', {"default", "createIncident"}),
        ('import { goWalk } from "../api.js?x";', {"goWalk"}),
        ('import { goWalk } from "../api.js#x";', {"goWalk"}),
        ('import { goWalk } from "./../api.js";', {"goWalk"}),
        ('import { goWalk } from "../menu/../api.js";', {"goWalk"}),
        ("import {\n  createIncident,\n  goWalk,\n} from `../api.js`;", {"createIncident", "goWalk"}),
        ('export { goWalk } from "../api.js";', {"goWalk"}),
        ('export * from "../api.js";', {"*"}),
        ('import "../api.js";', {""}),
        # Not the panel's api.js.
        ('import { state, on, emit, isReal } from "../state.js";\nimport { h } from "../menu/dom.js";', set()),
        ('import { x } from "./api.js";', set()),
        ('export const STYLE = `.call { }`;', set()),
    ],
)
def test_every_way_of_writing_an_import_of_the_api_is_read(code, taken):
    assert taken_from_api(code) == taken


@pytest.mark.parametrize("code", ['const api = await import("../api.js");', 'import ("../api.js").then((m) => m.goWalk(1));', "const m = await import(where);"])
def test_an_import_at_run_time_is_refused(code):
    with pytest.raises(AssertionError, match="imports at run time"):
        taken_from_api(code)


def test_the_card_says_things_on_the_panels_line_and_emits_nothing_else():
    """The panel's bus also carries "floor-click", which the walk code hears as a click on the map. The card's only
    word on the bus is "say": a line of text at the foot of the menu."""
    emits = 0
    for f in sorted(VOICE.glob("*.js")):
        code = code_of(f.read_text())
        events = re.findall(r"\bemit\s*\(\s*([^,)]*)", code)
        assert all(e.strip() == '"say"' for e in events), f"{f.name} emits {events}"
        emits += len(events)
        # No second name for it, and it is handed to nobody: every use of the word is a call that says something.
        uses = len(re.findall(r"\bemit\b", code))
        state_imports = [names for names, source in re.findall(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", code) if source.split("?")[0].endswith("/state.js")]
        assert uses == len(events) + sum("emit" in names.replace(" ", "").split(",") for names in state_imports), f"{f.name} uses emit as something other than a call"
        assert not re.search(r"\bemit\s+as\b|\bas\s+emit\b|\*\s*as\s+\w+\s+from\s*['\"][^'\"]*state\.js", code), f"{f.name} renames the bus"
    assert emits >= 3  # the card does speak: the check above read something


def test_the_tag_is_made_once_the_page_has_the_line_and_never_selected():
    card = re.sub(r"//.*", "", (VOICE / "index.js").read_text())
    assert 'link.heard === "on" && !pinned && !MOCK' in card  # not a page that only listens, not in mock mode
    assert "select(" not in card and "tag-drop" not in card  # either opens a field, and T does nothing while one has the focus
    assert 'updateIncident(tag.id, { note })' in card and "text" not in re.findall(r"updateIncident\(tag\.id, \{([^}]*)\}", card)[0]
