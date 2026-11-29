"""Interviews the phone made by itself while its link to the laptop was lost (issue #6), filed in the mission folder.

When the app hears no ack from the laptop for a while (and its switch is on), or the person presses
"Talk to me", the phone asks the questions of questions.json itself: its own voice, its own speech
recogniser, no network (phone/README.md, "Interview without connection"). It saves the interview on the
phone in the laptop's own format ("medbot.interview/1", interview.py), with two more keys, and the sound.
When the laptop hears the phone again, the app sends both here, over the scan listener's port and behind
its checks (phonescan.py: a live pose sender of the session medbot follows now):

    phone  -> {"v":1,"t":"interview","session":"<uuid>","id":"<the phone's id>","json":<n>,"audio":<m>}\n
    laptop -> {"v":1,"t":"go"}\n   or {"v":1,"t":"filed",...}\n when it has this one already
              or {"v":1,"t":"refused","why":"..."}\n
    phone  -> <n> bytes: the interview's JSON, then <m> bytes: its sound (AAC in an .m4a; m may be 0)
    laptop -> {"v":1,"t":"filed","id":"iv_...","answers":<k>,"again":false}\n   or {"v":1,"t":"refused","why":"..."}\n

medbot reads the JSON as data (check): only the keys it knows, each of the type and size it expects, and
it writes its own file: it names it (iv_<when it started>.json, as interview.py does), and the sound beside
it (.m4a). Both readable by this user only. The mission log gets voice.offline_interview with counts,
never words. Sent again (the app's Send again, or an answer that was lost), the same interview is filed
once: medbot keeps the phone's id in the file and answers "filed" with "again": true.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .interview import ROBOT, SCENE, SCHEMA, iso

log = logging.getLogger("medbot.voice")

MAX_JSON = 1024 * 1024  # an interview of 10 minutes is a few kB
MAX_AUDIO = 50 * 1024 * 1024  # 10 minutes of mono AAC is about 5 MB
MAX_TEXT = 5000  # characters of one turn, one answer or one question
MAX_TURNS = 400
ENDS = ("done", "no_answer", "time_up", "link_back", "stopped")  # done: every question was asked
PHONE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
RECENT = 5  # interviews the call card shows


class Bad(ValueError):
    """Not an interview medbot files: says why."""


def _text(value: object, what: str, *, empty: bool = True) -> str:
    if not isinstance(value, str):
        raise Bad(f"{what} must be text")
    if len(value) > MAX_TEXT:
        raise Bad(f"{what} is longer than {MAX_TEXT} characters")
    # Words from a microphone: no control characters but the line end.
    clean = "".join(c for c in value if c == "\n" or (ord(c) >= 32 and ord(c) != 127)).strip()
    if not clean and not empty:
        raise Bad(f"{what} is empty")
    return clean


def _when(value: object, what: str) -> float:
    if not isinstance(value, str):
        raise Bad(f"{what} must be a time")
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise Bad(f"{what} is not a time") from None
    if at.tzinfo is None:
        raise Bad(f"{what} has no time zone")
    return at.timestamp()


def _list(obj: dict, key: str, most: int) -> list:
    value = obj.get(key)
    if not isinstance(value, list):
        raise Bad(f'"{key}" must be a list')
    if len(value) > most:
        raise Bad(f'"{key}" has more than {most} items')
    return value


def _refuse_constant(name: str) -> None:
    raise Bad(f"{name} is not a number JSON allows")


def check(data: bytes) -> dict:
    """The phone's interview file -> the same interview, cleaned: only the keys medbot knows. Raises Bad."""
    if len(data) > MAX_JSON:
        raise Bad(f"more than {MAX_JSON} bytes")
    try:
        obj = json.loads(data.decode("utf-8"), parse_constant=_refuse_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise Bad(f"not UTF-8 JSON: {str(e)[:120]}") from None
    if not isinstance(obj, dict):
        raise Bad("not a JSON object")
    if obj.get("schema") != SCHEMA:
        raise Bad(f'"schema" must be "{SCHEMA}"')
    if obj.get("made_without_connection") is not True:
        raise Bad('"made_without_connection" must be true')
    on_device = obj.get("recognised_on_device")
    if not isinstance(on_device, bool):
        raise Bad('"recognised_on_device" must be true or false')
    phone_id = obj.get("id")
    if not isinstance(phone_id, str) or not PHONE_ID.fullmatch(phone_id):
        raise Bad('"id" must be letters, digits, _ or -')
    started, ended = _when(obj.get("started"), '"started"'), _when(obj.get("ended"), '"ended"')
    if not started <= ended <= started + 3600:
        raise Bad('"ended" must come after "started", within an hour')
    why = obj.get("ended_why")
    if why not in ENDS:
        raise Bad(f'"ended_why" must be one of {", ".join(ENDS)}')
    language = obj.get("language")
    if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z-]{1,16}", language):
        raise Bad('"language" must be a language code')
    turns = []
    for i, t in enumerate(_list(obj, "turns", MAX_TURNS)):
        if not isinstance(t, dict):
            raise Bad(f"turn {i + 1} is not an object")
        channel = t.get("channel")
        if channel not in (SCENE, ROBOT):  # no medic: the medic was not on the line
            raise Bad(f'turn {i + 1}: "channel" must be "{SCENE}" or "{ROBOT}"')
        t_started, t_ended = _when(t.get("started"), f"turn {i + 1}'s start"), _when(t.get("ended"), f"turn {i + 1}'s end")
        audio_s = t.get("audio_s")
        if audio_s is not None and (isinstance(audio_s, bool) or not isinstance(audio_s, (int, float)) or not 0 <= audio_s <= 3600):
            raise Bad(f'turn {i + 1}: "audio_s" must be seconds into the sound')
        turns.append({"id": f"t_{i + 1}", "channel": channel, "started": iso(t_started), "ended": iso(max(t_started, t_ended)),
                      "text": _text(t.get("text"), f"turn {i + 1}'s text"), "audio_s": None if audio_s is None else round(float(audio_s), 2)})  # fmt: skip
    qa = []
    for i, p in enumerate(_list(obj, "qa", MAX_TURNS)):
        if not isinstance(p, dict):
            raise Bad(f"pair {i + 1} is not an object")
        qa.append({"question": _text(p.get("question"), f"question {i + 1}", empty=False), "answer": _text(p.get("answer"), f"answer {i + 1}")})
    unanswered = [_text(q, "an unanswered question", empty=False) for q in _list(obj, "unanswered", MAX_TURNS)]
    return {
        "schema": SCHEMA,
        "id": phone_id,
        "started": iso(started),
        "ended": iso(ended),
        "language": language,
        "provider": "phone",
        "note": "Made by the phone by itself while its link to the laptop was lost: its own voice asked the fixed questions"
        " (questions.json). robot is what that voice said: its text, not something heard. scene is what the phone's"
        " speech recogniser wrote down; with recognised_on_device false nothing was written down: the answers are in the"
        " sound file only. audio_s: where the turn starts in the sound file, in seconds.",
        "text": _text(obj.get("text", ""), '"text"'),
        "qa": qa,
        "unanswered": unanswered,
        "turns": turns,
        "made_without_connection": True,
        "recognised_on_device": on_device,
        "ended_why": why,
    }


def is_m4a(head: bytes) -> bool:
    """An MPEG-4 file (the app's .m4a) has "ftyp" at byte 4."""
    return len(head) >= 12 and head[4:8] == b"ftyp"


def answers(interview: dict) -> int:
    """Answers with words in them."""
    return sum(1 for p in interview["qa"] if p["answer"])


class Inbox:
    """Files the phone's interviews in the mission folder (<data dir>/interviews), and remembers the last few for the call card."""

    def __init__(self, folder: Path, emit: Callable[[str, dict], None], *, now: Callable[[], float] = time.time) -> None:
        self.folder = Path(folder)
        self._emit = emit
        self._now = now
        self._filed: dict[str, dict] | None = None  # the phone's id -> {"id", "answers"}, read from the folder once
        self.recent: deque[dict] = deque(maxlen=RECENT)
        self.problem: str | None = None

    def filed(self, phone_id: str) -> dict | None:
        """{"id", "answers"} when this interview of the phone is in the folder already."""
        if self._filed is None:
            self._filed = {}
            for path in sorted(self.folder.glob("iv_*.json")) if self.folder.is_dir() else []:
                with contextlib.suppress(OSError, ValueError, AttributeError, KeyError, TypeError):
                    saved = json.loads(path.read_text(encoding="utf-8"))
                    if saved.get("made_without_connection") is True and isinstance(saved.get("phone_id"), str):
                        self._filed[saved["phone_id"]] = {"id": saved["id"], "answers": answers(saved)}
        return self._filed.get(phone_id)

    def file(self, data: bytes, audio: bytes) -> dict:
        """Check and write one interview and its sound. Returns {"id", "answers", "again"}. Raises Bad or OSError."""
        interview = check(data)
        if audio and not is_m4a(audio[:12]):
            raise Bad("the sound is not an .m4a file")
        if len(audio) > MAX_AUDIO:
            raise Bad(f"the sound is more than {MAX_AUDIO} bytes")
        phone_id = interview["id"]
        known = self.filed(phone_id)
        if known is not None:
            return known | {"again": True}
        started = _when(interview["started"], "started")
        stamp = "iv_" + datetime.fromtimestamp(started, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name, n = stamp, 1
        while (self.folder / f"{name}.json").exists() or (self.folder / f"{name}.m4a").exists():
            n += 1
            name = f"{stamp}_{n}"
        self.folder.mkdir(parents=True, exist_ok=True)
        saved = interview | {"id": name, "phone_id": phone_id, "audio": f"{name}.m4a" if audio else None, "filed": iso(self._now())}
        if audio:
            _write(self.folder / f"{name}.m4a", audio)
        _write(self.folder / f"{name}.json", (json.dumps(saved, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        count = answers(saved)
        assert self._filed is not None
        self._filed[phone_id] = {"id": name, "answers": count}
        turns = saved["turns"]
        self._emit("voice.offline_interview", {
            "interview_id": name,
            "answers": count,
            "questions": len(saved["qa"]) + len(saved["unanswered"]),
            "unanswered": len(saved["unanswered"]),
            "scene_turns": sum(t["channel"] == SCENE for t in turns),
            "robot_turns": sum(t["channel"] == ROBOT for t in turns),
            "chars": sum(len(t["text"]) for t in turns if t["channel"] == SCENE),  # how much was said, never what
            "seconds": round(_when(saved["ended"], "ended") - started),
            "recognised_on_device": saved["recognised_on_device"],
            "ended_why": saved["ended_why"],
            "audio_bytes": len(audio),
        })  # fmt: skip
        self.recent.appendleft({
            "id": name, "filed": saved["filed"], "started": saved["started"], "ended": saved["ended"], "answers": count,
            "recognised_on_device": saved["recognised_on_device"], "ended_why": saved["ended_why"], "audio": bool(audio),
            "text": saved["text"], "qa": saved["qa"], "unanswered": saved["unanswered"],
        })  # fmt: skip
        log.info("an interview made without connection is filed: %s, %d answers", name, count)
        return {"id": name, "answers": count, "again": False}

    def snapshot(self) -> dict:
        return {"interviews": list(self.recent), "problem": self.problem}


def _write(path: Path, data: bytes) -> None:
    """Whole or not at all, readable by this user only."""
    part = path.with_name(path.name + ".part")
    try:
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(data)
        os.replace(part, path)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink()
        raise
