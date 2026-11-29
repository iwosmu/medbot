"""The panel's own pictures are made with the DOM's calls, not parsed from markup (Aikido: document write
methods and unsanitized DOM handling). static/svg.js builds every <svg> from drawings written as data."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "medbot" / "static"
SINK = re.compile(r"\.innerHTML\s*=|\.outerHTML\s*=|insertAdjacentHTML|document\.write|\$\(")
FILES = ["svg.js", "places-icons.js", "panel/menu/icons.js", "ahead.js", "robot.js", "panel/menu/tags.js", "panel/menu/places.js",
         "panel/voice/index.js", "panel/robot/demo.html"]  # fmt: skip


def test_the_flagged_files_parse_no_markup():
    for name in FILES:
        text = (STATIC / name).read_text(encoding="utf-8")
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
        assert not SINK.search(code), f"{name} parses markup"


def test_kinds_are_looked_up_as_own_keys_only():
    for name in ("places-icons.js", "panel/menu/icons.js"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert "own(" in text and "SIGNS[kind]" not in text and "SHAPES[type]" not in text, name
