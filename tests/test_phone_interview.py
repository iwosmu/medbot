"""The interview without connection (issue #6): the parts tests/test_phone_find.py does not cover.

- One list of questions: src/medbot/voice/questions.json, read by the laptop (dialogue.py) and by the app, which
  bundles the file (phone/project.yml). No question is written out in the code of either.
- The app's own Swift, compiled here with phone/Tests/InterviewSample: the questions as the app reads them, and no
  interview without them; one last line when the link returns; the pose's "interview" and the ack's switch.
- The call card's routes (/voice/offline): the switch into the ack, the phone's state, and the finds medbot has
  (phonefind.py), with their words.

No phone, no microphone, no network but 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot import phonefind as pf
from medbot import phonepose as pp
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.voice import dialogue

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
QUESTIONS = ROOT / "src" / "medbot" / "voice" / "questions.json"
SOURCES = [
    *sorted((APP / "Offline").glob("*.swift")),
    APP / "Wire" / "PhoneLinkWire.swift", APP / "Wire" / "Wire.swift", APP / "Wire" / "AheadSectors.swift", APP / "Wire" / "FloorLevel.swift", APP / "Wire" / "FrontCorridor.swift",
    ROOT / "phone" / "Tests" / "InterviewSample" / "main.swift",
]  # fmt: skip
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
BASE = "http://127.0.0.1:8000"
SWIFT = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS: the app's code uses Apple's Foundation",
)


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    if sys.platform != "darwin" or shutil.which("swiftc") is None:
        pytest.skip("needs the Swift compiler on macOS")
    binary = tmp_path_factory.mktemp("interview-sample") / "interview-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-o", str(binary), *map(str, SOURCES)], check=True)
    return binary


def run(sample: Path, *args: str, cwd: Path = ROOT, env: dict | None = None) -> dict[str, str]:
    out = subprocess.run([str(sample), *args], check=True, capture_output=True, text=True, cwd=cwd, env=env).stdout
    return dict((line.split(" ", 1) + [""])[:2] for line in out.splitlines())


# --- one list of questions ----------------------------------------------------------------------------


def test_one_list_of_questions_for_the_laptop_and_the_phone():
    data = json.loads(QUESTIONS.read_text())
    assert dialogue.QUESTIONS_FILE == QUESTIONS
    assert tuple(data["questions"]) == dialogue.QUESTIONS and len(dialogue.QUESTIONS) == 10
    assert (data["others"], data["others_more"]) == (dialogue.OTHERS, dialogue.OTHERS_MORE) == tuple(data["questions"][8:10])
    for question in dialogue.QUESTIONS:
        assert question in dialogue.AGENDA  # the laptop's robot asks the same list
    # Not copied: no question is written out in the laptop's or the app's code ("Can you hear me?" is also the nudge's).
    code = (ROOT / "src" / "medbot" / "voice" / "dialogue.py").read_text()
    code += "".join(p.read_text() for p in APP.rglob("*.swift"))
    for question in data["questions"][1:]:
        assert question not in code
    assert "../src/medbot/voice/questions.json" in (ROOT / "phone" / "project.yml").read_text()  # the app bundles this file


@SWIFT
def test_the_app_reads_the_same_list(sample):
    seen = run(sample, "questions", env={**os.environ, "MEDBOT_QUESTIONS": str(QUESTIONS)})
    assert seen["ready"] == "true" and seen["questions"].split("|") == list(dialogue.QUESTIONS)
    assert (seen["others"], seen["others_more"]) == (dialogue.OTHERS, dialogue.OTHERS_MORE)
    assert seen["start"].startswith("picture / say ") and seen["start"].endswith(dialogue.QUESTIONS[0])


@SWIFT
def test_with_no_questions_no_interview_starts(sample, tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "MEDBOT_QUESTIONS"} | {"MEDBOT_QUESTIONS": str(tmp_path / "none.json")}
    seen = run(sample, "questions", cwd=tmp_path, env=env)
    assert seen["ready"] == "false" and seen["questions"] == "" and seen["start"] == ""


@SWIFT
def test_the_medic_comes_back(sample):
    seen = run(sample, "linkback", env={**os.environ, "MEDBOT_QUESTIONS": str(QUESTIONS)})
    assert seen["back"] == "stop-listening / say The connection to the rescue team is back."
    assert seen["again"] == "" and seen["idle"] == ""  # once, and only while it runs
    assert seen["spoken"] == "finish operator"  # the robot link's reason: the operator ended it
    assert "/ scene:my leg is / robot:The connection to the rescue team is back." in seen["turns"]  # what was heard is kept


# --- the pose and the ack -------------------------------------------------------------------------------


@SWIFT
def test_the_apps_pose_and_ack_and_medbots_agree(sample):
    ack = {"v": 1, "t": "ack", "session": SESSION, "seq": 7, "heard": 10, "wall": 1764369000.5}
    acks = [json.dumps(ack), json.dumps(ack | {"talk_when_lost": True}), json.dumps(ack | {"talk_when_lost": False}), json.dumps(ack | {"talk_when_lost": 1})]
    out = subprocess.run([str(sample), "wire", *acks], check=True, capture_output=True, text=True).stdout.splitlines()
    poses = [pp.parse(line.split(" ", 1)[1].encode()) for line in out if line.startswith("pose ")]
    assert poses[0].interview == {"state": "running", "why": None, "since": 1764369000.2}  # a reason only with ended; a tenth of a second
    assert poses[1].interview == {"state": "ended", "why": "no_answer", "since": 1764369100.0}
    assert [line for line in out if line.startswith("ack ")] == ["ack 7 none", "ack 7 true", "ack 7 false", "ack 7 none"]  # 1 is no true


def test_the_ack_carries_the_switch_only_once_it_is_set():
    sent = []
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    try:
        phone._transport = type("T", (), {"sendto": lambda self, data, addr: sent.append(json.loads(data)), "close": lambda self: None})()
        phone.received(json.dumps(pose()).encode(), ("127.0.0.1", 50000))
        assert sent and "talk_when_lost" not in sent[-1]
        phone.talk_when_lost = False
        phone.send_acks(phone.clock() + 5)
        assert sent[-1]["talk_when_lost"] is False
    finally:
        phone.close()


def pose(**more) -> dict:
    return {"v": 1, "t": "pose", "seq": 1, "session": SESSION, "ts": 1.0, "wall": 1.0, "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0],
            "track": "normal", "map": "none"} | more  # fmt: skip


@pytest.mark.parametrize(("raw", "want"), [
    ({"state": "running", "since": 12.5}, {"state": "running", "why": None, "since": 12.5}),
    ({"state": "running", "why": "done"}, {"state": "running", "why": None, "since": None}),  # a reason only with ended
    ({"state": "ended", "why": "x; y"}, {"state": "ended", "why": None, "since": None}),
    ({"state": "talking"}, None),
    ("running", None),
], ids=["running", "why-only-ended", "bad-why", "bad-state", "not-object"])  # fmt: skip
def test_the_poses_interview_is_read_leniently(raw, want):
    assert pp.parse(json.dumps(pose(interview=raw)).encode()).interview == want


# --- the call card ------------------------------------------------------------------------------------------


def make_app(phone, tmp: Path, find: pf.PhoneFind | None = None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False, insecure=True)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=phone, data_dir=tmp)
    if find is not None:
        pf.mount(app, app.state.panel, find)  # as medbot --phone-find does
    return app


def test_the_call_cards_switch_goes_into_the_ack(tmp_path):
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    try:
        with TestClient(make_app(phone, tmp_path), base_url=BASE) as client:
            state = client.get("/voice/offline").json()
            assert state == {"phone": True, "armed": None, "state": None, "finds_on": False, "interviews": []}
            assert client.post("/voice/offline", json={"armed": "yes"}).status_code == 422
            assert client.post("/voice/offline", json={"armed": True}, headers={"Origin": "http://evil.example"}).status_code == 403
            assert client.post("/voice/offline", json={"armed": True}).json()["armed"] is True
            assert phone.talk_when_lost is True
            ended = {"state": "ended", "why": "no_answer", "since": 1764369000.5}
            phone.received(json.dumps(pose(interview=ended)).encode(), ("127.0.0.1", 50000))
            assert client.get("/voice/offline").json()["state"] == ended
    finally:
        phone.close()


def test_without_the_phone_the_card_says_so(tmp_path):
    with TestClient(make_app(None, tmp_path), base_url=BASE) as client:
        assert client.get("/voice/offline").json() == {"phone": False, "armed": None, "state": None, "finds_on": False, "interviews": []}
        assert client.post("/voice/offline", json={"armed": True}).status_code == 404


def test_the_card_shows_the_finds_medbot_has_with_their_words(tmp_path):
    """A find the phone sent (phonefind.py, over TCP on 127.0.0.1) and its interview, as the call card lists them."""
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    try:
        phone.received(json.dumps(pose()).encode(), ("127.0.0.1", 50000))  # medbot follows this phone
        turns = [
            {"channel": "robot", "text": f"Hello. This is an automatic voice. {dialogue.QUESTIONS[0]}", "started": 1795900000.5, "ended": 1795900006.0},
            {"channel": "scene", "text": "yes I can hear you", "started": 1795900007.0, "ended": 1795900008.5},
            {"channel": "robot", "text": f"Got it. {dialogue.QUESTIONS[1]}", "started": 1795900011.0, "ended": 1795900013.0},
        ]  # fmt: skip
        record = {"v": 1, "id": "0b0b7e0c-6f0a-4c59-8d5e-1c1f0e2a9a11", "session": SESSION.lower(), "started": 1795900000.0, "ended": 1795900042.5,
                  "reason": "no_answer", "language": "en", "hearing": "apple, on device", "place": None, "turns": turns, "pictures": []}  # fmt: skip
        dirs = (tmp_path / "finds", tmp_path / "interviews")
        said = asyncio.run(send(pf.PhoneFind(pf.listen("127.0.0.1:0"), phone, *dirs), record))
        assert said[-1]["t"] == "received", said
        with TestClient(make_app(phone, tmp_path, pf.PhoneFind(pf.listen("127.0.0.1:0"), phone, *dirs)), base_url=BASE) as client:
            card = client.get("/voice/offline").json()
        assert card["finds_on"] is True and len(card["interviews"]) == 1
        iv = card["interviews"][0]
        assert {k: iv[k] for k in ("id", "started", "reason", "pictures", "on_map", "no_place", "answers")} == {
            "id": record["id"], "started": record["started"], "reason": "no_answer", "pictures": 0, "on_map": False, "no_place": iv["no_place"], "answers": 1}
        assert iv["qa"] == [{"question": turns[0]["text"], "answer": "yes I can hear you"}]  # shown as text, as the phone said it
        assert iv["unanswered"] == [turns[2]["text"]]
    finally:
        phone.close()


async def send(find: pf.PhoneFind, record: dict) -> list[dict]:
    """One find as the app sends it, from 127.0.0.1: the header, "go", the record, the laptop's last word."""
    await find.start()
    try:
        body = json.dumps(record).encode()
        reader, writer = await asyncio.open_connection("127.0.0.1", find.sock.getsockname()[1])
        header = {"v": 1, "t": "find", "session": SESSION, "id": record["id"], "bytes": len(body), "pictures": []}
        writer.write(json.dumps(header).encode() + b"\n")
        await writer.drain()
        lines = [json.loads(await reader.readline())]
        if lines[-1].get("t") == "go":
            writer.write(body)
            await writer.drain()
            lines.append(json.loads(await reader.readline()))
        writer.close()
        return lines
    finally:
        await find.close()
