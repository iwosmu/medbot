"""Load the interview transcript.

The interview app (issue #6) has no fixed JSON format yet. So this takes the
loosest useful input: plain text, or JSON with "text" and/or a list of
question/answer pairs. When #6 fixes its format, map it here.
"""

from __future__ import annotations

import json
from pathlib import Path

from .files import MB, read_text
from .schema import QA, Transcript

QUESTION_KEYS = ("question", "q")
ANSWER_KEYS = ("answer", "a")
PAIR_LIST_KEYS = ("qa", "pairs", "turns")


def _pair(item) -> QA:
    if isinstance(item, (list, tuple)) and len(item) == 2:
        return QA(question=str(item[0]), answer=str(item[1] or ""))
    if isinstance(item, dict):
        q = next((item[k] for k in QUESTION_KEYS if k in item), None)
        a = next((item[k] for k in ANSWER_KEYS if k in item), "")
        if q is not None:
            return QA(question=str(q), answer=str(a or ""))
    raise ValueError(f"not a question/answer pair: {item!r}")


def from_data(data) -> Transcript:
    """A transcript from parsed JSON: a string, a list of pairs, or an object with text and pairs."""
    if isinstance(data, str):
        return Transcript(text=data)
    if isinstance(data, list):
        return Transcript(qa=[_pair(i) for i in data])
    if isinstance(data, dict):
        pairs = next((data[k] for k in PAIR_LIST_KEYS if k in data), [])
        return Transcript(text=str(data.get("text") or ""), qa=[_pair(i) for i in pairs or []])
    raise ValueError("a transcript is text, a list of question/answer pairs, or an object with 'text' and 'qa'")


def load(path: str | Path) -> Transcript:
    """`.json` is read as JSON. A `.txt` or `.md` file is plain text. Nothing else is read."""
    path = Path(path)
    raw = read_text(path, (".json", ".txt", ".md"), MB)
    if path.suffix.lower() == ".json":
        return from_data(json.loads(raw))
    return Transcript(text=raw)
