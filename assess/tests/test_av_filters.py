"""PyAV 18.1.1 to 19.0.2 carry two FFmpeg bugs (Aikido AIKIDO-2026-381574, AIKIDO-2026-409945):
heap writes out of bounds when a running deband or dynaudnorm filter is sent a new option.
No av release has the fix yet (FFmpeg 9.1 does). assess only decodes: it builds no filter
graph, so neither filter can run. This test keeps it that way until av is fixed.
"""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "assess"
FILTER_USE = re.compile(r"\bav\.filter\b|from av import filter|from av\.filter|\bfilter\.Graph\b|\bdeband\b|\bdynaudnorm\b")


def test_assess_builds_no_ffmpeg_filter_graph():
    used = [f"{p.name}:{n}" for p in SRC.rglob("*.py") for n, line in enumerate(p.read_text().splitlines(), 1) if FILTER_USE.search(line)]
    assert used == [], "assess must not use FFmpeg filters while av has the deband/dynaudnorm bugs: " + ", ".join(used)
