"""The interview without connection (issue #6): the phone's logic, its file, and medbot's receiver.

phone/MedbotPhone/Voice/InterviewLogic.swift decides when the phone speaks, listens, gives way and stops;
Voice/InterviewFile.swift writes the interview in the laptop's format; Net/InterviewUpload.swift sends it.
They are compiled on the laptop with a fake voice, a fake person and a fake recogniser
(phone/Tests/InterviewSample). medbot's half is src/medbot/voice/offline.py behind the scan listener
(phonescan.py). No phone, no microphone, no network but 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot import phonepose as pp
from medbot import phonescan as ps
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.voice import dialogue, offline

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
QUESTIONS = ROOT / "src" / "medbot" / "voice" / "questions.json"
SOURCES = [
    APP / "Voice" / "InterviewLogic.swift", APP / "Voice" / "InterviewFile.swift", APP / "Net" / "InterviewUpload.swift",
    APP / "Net" / "ScanUpload.swift", APP / "Net" / "Routes.swift", APP / "Net" / "LaptopFinder.swift", APP / "Net" / "WifiAddress.swift",
    APP / "Wire" / "ScanWire.swift", APP / "Wire" / "Wire.swift", APP / "Wire" / "AheadSectors.swift", APP / "Wire" / "FrontCorridor.swift",
    APP / "Scan" / "ScanDisk.swift", APP / "Scan" / "PointCloud.swift", APP / "Scan" / "Coverage.swift",
    ROOT / "phone" / "Tests" / "InterviewSample" / "main.swift",
]  # fmt: skip
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
OPENING = "This is an automatic voice. The connection to the medic is lost. I will ask you some questions and pass your answers on."

swift = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS: the app's code uses Apple's Foundation and Network",
)


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    if sys.platform != "darwin" or shutil.which("swiftc") is None:
        pytest.skip("needs the Swift compiler on macOS")
    binary = tmp_path_factory.mktemp("interview-sample") / "interview-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-O", "-o", str(binary), *map(str, SOURCES)], check=True)
    return binary


@pytest.fixture(scope="module")
def runs(sample) -> dict[str, str]:
    out = subprocess.run([str(sample), "logic", str(QUESTIONS)], check=True, capture_output=True, text=True).stdout
    return dict(line.split(" ", 1) for line in out.splitlines())


def facts(runs: dict[str, str], name: str) -> dict:
    """"all end=done answers=5 ... qa=..." -> {"end": "done", ...}."""
    line = runs[name]
    head, qa = line.split(" qa=", 1)
    out = dict(kv.split("=", 1) for kv in head.split(" "))
    out["qa"] = [tuple(p.split("=", 1)) for p in qa.split("|")] if qa else []
    out["log"] = runs[f"{name}-log"].split(" / ")
    out["turns"] = runs[f"{name}-turns"].split(" / ")
    return out


# --- one list of questions ----------------------------------------------------------------------


def test_one_list_of_questions_for_the_laptop_and_the_phone():
    data = json.loads(QUESTIONS.read_text())
    assert tuple(data["questions"]) == dialogue.QUESTIONS and dialogue.QUESTIONS_FILE == QUESTIONS
    lines = data["without_connection"]
    assert lines["opening"] == OPENING and lines["back"] == "The medic is back."
    # Not copied: no question is written out in the laptop's or the app's code.
    code = (ROOT / "src" / "medbot" / "voice" / "dialogue.py").read_text()
    code += "".join(p.read_text() for p in APP.rglob("*.swift"))
    for question in data["questions"][1:]:
        assert question not in code
    assert "../src/medbot/voice/questions.json" in (ROOT / "phone" / "project.yml").read_text()  # the app bundles this file


def test_the_lines_promise_nothing_and_advise_nothing():
    data = json.loads(QUESTIONS.read_text())
    words = " ".join([*data["questions"], *(v for k, v in data["without_connection"].items() if k != "about")]).lower()
    for banned in ("will be fine", "help is coming", "on the way", "don't worry", "do not worry", "you should", "you must", "try to", "you have"):
        assert banned not in words


# --- the logic -----------------------------------------------------------------------------------


@swift
def test_every_question_answered(runs):
    f = facts(runs, "all")
    assert f["end"] == "done" and f["answers"] == "5" and f["heard-itself"] == "false"
    assert f["qa"][0] == ("Can you hear me?", "[Yes I can hear you]")
    assert f["log"][0] == f"say {OPENING}" and f["log"][-2].startswith("say Thank you.") and f["log"][-1] == "ended done"
    assert f["turns"][0] == f"robot:{OPENING}" and f["turns"][2] == "scene:Yes I can hear you"


@swift
def test_it_never_listens_while_it_speaks(runs):
    for name in ("all", "silent", "speaks-over", "blip", "echo", "sound-only", "link-back", "time-up", "stopped", "long-answer"):
        assert facts(runs, name)["heard-itself"] == "false", name


@swift
def test_three_questions_with_no_answer_stop_it(runs):
    f = facts(runs, "silent")
    assert f["end"] == "no_answer" and f["asked"] == "3" and f["answers"] == "0"
    assert all(a == "-" for _, a in f["qa"])  # no answer is not an empty answer
    f = facts(runs, "one-then-silent")
    assert f["end"] == "no_answer" and f["asked"] == "4" and f["answers"] == "1"  # three in a row, after an answer


@swift
def test_the_person_can_speak_over_a_question(runs):
    f = facts(runs, "speaks-over")
    i = f["log"].index("say Where does it hurt?")
    assert f["log"][i + 1 : i + 3] == ["stop-speaking", "listen"]
    assert ("Where does it hurt?", "[my left leg]") in f["qa"] and f["end"] == "done"


@swift
def test_a_short_sound_and_its_own_echo_are_no_answer(runs):
    blip = facts(runs, "blip")
    assert "stop-speaking" not in blip["log"] and blip["answers"] == "5"
    echo = facts(runs, "echo")
    assert "stop-speaking" not in echo["log"] and echo["end"] == "no_answer" and echo["answers"] == "0"
    assert not any(t.startswith("scene:") for t in echo["turns"])


@swift
def test_with_no_speech_model_it_records_sound_only(runs):
    f = facts(runs, "sound-only")
    assert f["end"] == "done" and f["answers"] == "0" and all(a == "[]" for _, a in f["qa"])  # spoke, no words written


@swift
def test_the_medic_comes_back(runs):
    f = facts(runs, "link-back")
    assert f["end"] == "link_back" and f["log"][-2:] == ["say The medic is back.", "ended link_back"]


@swift
def test_it_stops_at_the_time_limit_and_by_hand(runs):
    assert facts(runs, "time-up")["end"] == "time_up"
    f = facts(runs, "stopped")
    assert f["end"] == "stopped" and f["log"][-2:] == ["stop-speaking", "ended stopped"]  # no more words


@swift
def test_a_long_answer_is_taken_as_it_is(runs):
    f = facts(runs, "long-answer")
    assert f["end"] == "done" and f["qa"][0][1].startswith("[and then")


@swift
def test_the_end_maps_to_the_cable_links_reasons(runs):
    reasons = dict(kv.split("=") for kv in runs["reasons"].split())
    assert reasons == {"done": "done", "no_answer": "no_answer", "time_up": "done", "link_back": "operator", "stopped": "operator"}
    doc = (ROOT / "docs" / "phone-robot-link.md").read_text()
    for reason in set(reasons.values()):
        assert f'`"{reason}"`' in doc  # the contract's words


# --- the file ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def saved(sample, tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("Interviews")
    out = subprocess.run([str(sample), "file", str(QUESTIONS), str(folder)], check=True, capture_output=True, text=True).stdout
    lines = dict(line.split(" ", 1) for line in out.splitlines())
    assert lines["list"] == "ph_test_sound-only:0/5:false:done:true:false ph_test_all:5/5:true:done:true:false"
    assert lines["sent"] == "ph_test_sound-only"
    assert lines["before-delete"] == "ph_test_sound-only,ph_test_gone,ph_test_all"
    assert lines["after-delete"] == "ph_test_sound-only,ph_test_all"
    assert sorted(p.name for p in folder.iterdir()) == [
        "ph_test_all.json", "ph_test_all.m4a", "ph_test_sound-only.json", "ph_test_sound-only.m4a", "ph_test_sound-only.sent"]  # fmt: skip
    return folder


@swift
def test_the_phones_file_is_the_laptops_format(saved):
    data = json.loads((saved / "ph_test_sound-only.json").read_text())
    assert data["schema"] == "medbot.interview/1" and data["made_without_connection"] is True and data["recognised_on_device"] is False
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", data["started"])
    assert "sound file only" in data["note"] and data["audio"] == "ph_test_sound-only.m4a"
    clean = offline.check((saved / "ph_test_sound-only.json").read_bytes())
    assert clean["ended_why"] == "done" and offline.answers(clean) == 0 and len(clean["qa"]) == 5
    assert all(t["audio_s"] is not None for t in clean["turns"])


@swift
def test_assess_reads_the_phones_file(saved):
    sys.path.insert(0, str(ROOT / "assess" / "src"))
    try:
        from assess import transcript
    finally:
        sys.path.pop(0)
    data = json.loads((saved / "ph_test_all.json").read_text())
    t = transcript.from_data(data)
    assert [p.question for p in t.qa] == list(dialogue.QUESTIONS) and t.qa[1].answer == "the test person"


@swift
def test_the_files_on_the_phone_are_kept_from_other_apps():
    source = (APP / "Voice" / "InterviewFile.swift").read_text()
    assert "completeFileProtection" in source and ".atomic" in source


# --- medbot's receiver ---------------------------------------------------------------------------


def interview(phone_id: str = "ph_20261128T224512Z", **more) -> dict:
    return {
        "schema": "medbot.interview/1", "id": phone_id, "started": "2026-11-28T22:45:12.345Z", "ended": "2026-11-28T22:46:40.000Z",
        "language": "en-US", "provider": "phone", "note": "x", "text": "",
        "qa": [{"question": "Can you hear me?", "answer": "yes"}, {"question": "What is your name?", "answer": "the test person"}],
        "unanswered": ["Where does it hurt?"],
        "turns": [
            {"id": "t_1", "channel": "robot", "started": "2026-11-28T22:45:12.345Z", "ended": "2026-11-28T22:45:20.000Z", "text": OPENING, "audio_s": 0.2},
            {"id": "t_2", "channel": "scene", "started": "2026-11-28T22:45:22.000Z", "ended": "2026-11-28T22:45:23.000Z", "text": "yes", "audio_s": 9.85},
        ],
        "made_without_connection": True, "recognised_on_device": True, "ended_why": "no_answer", "audio": f"{phone_id}.m4a",
    } | more  # fmt: skip


M4A = b"\x00\x00\x00\x18ftypM4A " + bytes(500)


@pytest.mark.parametrize(("change", "why"), [
    ({"schema": "x"}, "schema"),
    ({"made_without_connection": False}, "made_without_connection"),
    ({"recognised_on_device": "yes"}, "recognised_on_device"),
    ({"id": "../../etc"}, "id"),
    ({"ended_why": "bored"}, "ended_why"),
    ({"ended": "2026-11-28T22:00:00Z"}, "after"),
    ({"turns": [{"channel": "medic", "started": "2026-11-28T22:45:12Z", "ended": "2026-11-28T22:45:12Z", "text": "x"}]}, "channel"),
    ({"qa": [{"question": "", "answer": "x"}]}, "empty"),
    ({"language": "en; rm"}, "language"),
], ids=["schema", "flag", "on-device", "id", "why", "order", "medic", "question", "language"])  # fmt: skip
def test_check_refuses_what_is_not_the_phones_interview(change, why):
    with pytest.raises(offline.Bad, match=why):
        offline.check(json.dumps(interview(**change)).encode())


def test_check_refuses_what_json_does_not_allow():
    with pytest.raises(offline.Bad):
        offline.check(b'{"schema": NaN}')
    with pytest.raises(offline.Bad):
        offline.check(b"\xff")


def test_check_keeps_only_what_medbot_knows_and_cleans_the_words():
    data = interview(secret="x")
    data["turns"][1]["text"] = "yes\x1b[2J"
    clean = offline.check(json.dumps(data).encode())
    assert "secret" not in clean and "audio" not in clean and clean["turns"][1]["text"] == "yes[2J"
    assert clean["provider"] == "phone" and offline.answers(clean) == 2


def test_the_inbox_files_once_for_this_user_only_and_logs_counts_never_words(tmp_path):
    logged = []
    inbox = offline.Inbox(tmp_path / "interviews", lambda kind, data: logged.append((kind, data)))
    first = inbox.file(json.dumps(interview()).encode(), M4A)
    assert first == {"id": "iv_20261128T224512Z", "answers": 2, "again": False}
    assert inbox.file(json.dumps(interview()).encode(), M4A) == {"id": "iv_20261128T224512Z", "answers": 2, "again": True}
    # Another interview that started in the same second: a name of its own.
    assert inbox.file(json.dumps(interview("ph_other")).encode(), b"")["id"] == "iv_20261128T224512Z_2"
    files = sorted(p.name for p in (tmp_path / "interviews").iterdir())
    assert files == ["iv_20261128T224512Z.json", "iv_20261128T224512Z.m4a", "iv_20261128T224512Z_2.json"]
    for p in (tmp_path / "interviews").iterdir():
        assert p.stat().st_mode & 0o777 == 0o600
    saved = json.loads((tmp_path / "interviews" / "iv_20261128T224512Z.json").read_text())
    assert saved["phone_id"] == "ph_20261128T224512Z" and saved["audio"] == "iv_20261128T224512Z.m4a"
    assert [k for k, _ in logged] == ["voice.offline_interview", "voice.offline_interview"]
    data = logged[0][1]
    assert data["answers"] == 2 and data["unanswered"] == 1 and data["scene_turns"] == 1 and data["ended_why"] == "no_answer"
    text = json.dumps(logged)
    assert "the test person" not in text and "yes" not in text.replace('"answers"', "")  # counts, never words
    # A new medbot reads the folder: still filed once.
    again = offline.Inbox(tmp_path / "interviews", lambda *_: None)
    assert again.filed("ph_20261128T224512Z") == {"id": "iv_20261128T224512Z", "answers": 2}
    assert inbox.snapshot()["interviews"][0]["qa"][1]["answer"] == "the test person"  # the card shows the words


def test_the_inbox_refuses_a_sound_that_is_not_m4a(tmp_path):
    inbox = offline.Inbox(tmp_path, lambda *_: None)
    with pytest.raises(offline.Bad, match="m4a"):
        inbox.file(json.dumps(interview()).encode(), b"#!/bin/sh\n" + bytes(20))
    assert list(tmp_path.iterdir()) == []


class Rig:
    """medbot's pose listener that has heard the phone on 127.0.0.1, the scan listener, and an inbox."""

    def __init__(self, tmp: Path):
        self.logged: list = []
        self.phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
        self.scan = ps.PhoneScan(ps.listen("127.0.0.1:0"), self.phone, tmp / "scans", tmp / "maps")
        self.scan.inbox = offline.Inbox(tmp / "interviews", lambda kind, data: self.logged.append((kind, data)))
        self.port = self.scan.sock.getsockname()[1]
        self.folder = tmp / "interviews"

    def heard(self, session: str = SESSION):
        pose = {"v": 1, "t": "pose", "seq": 1, "session": session, "ts": 1.0, "wall": 1.0, "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0],
                "track": "normal", "map": "none"}  # fmt: skip
        self.phone.received(json.dumps(pose).encode(), ("127.0.0.1", 50000))

    async def __aenter__(self):
        await self.scan.start()
        return self

    async def __aexit__(self, *exc):
        await self.scan.close()
        self.phone.close()


async def upload(port: int, head: dict, body: bytes) -> list[dict]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    said = []
    try:
        writer.write(json.dumps(head).encode() + b"\n")
        await writer.drain()
        said.append(json.loads(await asyncio.wait_for(reader.readline(), 10)))
        if said[-1]["t"] == "go":
            writer.write(body)
            await writer.drain()
            said.append(json.loads(await asyncio.wait_for(reader.readline(), 10)))
    finally:
        writer.close()
    return said


def head(data: bytes, sound: bytes, **more) -> dict:
    return {"v": 1, "t": "interview", "session": SESSION, "id": "ph_20261128T224512Z", "json": len(data), "audio": len(sound)} | more


async def test_the_scan_port_files_an_interview_once(tmp_path):
    data = json.dumps(interview()).encode()
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await upload(rig.port, head(data, M4A), data + M4A)
        assert said == [{"v": 1, "t": "go"}, {"v": 1, "t": "filed", "id": "iv_20261128T224512Z", "answers": 2, "again": False}]
        said = await upload(rig.port, head(data, M4A), data + M4A)  # Send again: no bytes, the same answer
        assert said == [{"v": 1, "t": "filed", "id": "iv_20261128T224512Z", "answers": 2, "again": True}]
        assert not rig.scan.busy  # an interview does not hold the scan listener
    assert len(rig.logged) == 1 and (rig.folder / "iv_20261128T224512Z.m4a").read_bytes() == M4A


@pytest.mark.parametrize(("more", "why"), [
    ({"session": "9B1DEB4D-3B7D-4BAD-9BDD-2B0D7B3DCB6D"}, "session"),
    ({"id": "../x"}, '"id"'),
    ({"json": 0}, '"json"'),
    ({"json": offline.MAX_JSON + 1}, '"json"'),
    ({"audio": -1}, '"audio"'),
    ({"audio": True}, '"audio"'),
], ids=["session", "id", "empty", "big", "negative", "bool"])  # fmt: skip
async def test_the_scan_port_refuses_a_bad_interview_header(tmp_path, more, why):
    data = json.dumps(interview()).encode()
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await upload(rig.port, head(data, b"", **more), data)
        assert said[0]["t"] == "refused" and why in said[0]["why"], said
    assert not rig.folder.exists()


async def test_the_scan_port_refuses_an_interview_from_an_address_that_sends_no_pose(tmp_path):
    data = json.dumps(interview()).encode()
    async with Rig(tmp_path) as rig:
        said = await upload(rig.port, head(data, b""), data)
        assert said[0]["t"] == "refused" and "no pose" in said[0]["why"]


async def test_the_scan_port_refuses_a_bad_interview_after_go(tmp_path):
    data = json.dumps(interview(ended_why="bored")).encode()
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await upload(rig.port, head(data, b""), data)
        assert said[-1]["t"] == "refused" and "ended_why" in said[-1]["why"]
    assert not rig.folder.exists() or list(rig.folder.iterdir()) == []


@swift
async def test_the_app_sends_its_saved_interview_and_send_again_is_safe(sample, saved, tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        args = [str(sample), "send", str(saved), SESSION, str(rig.port)]
        out = (await asyncio.to_thread(subprocess.run, args, check=True, capture_output=True, text=True)).stdout
        assert "filed(id: \"iv_" in out and "answers: 5, again: false" in out and "answers: 0, again: false" in out, out
        out = (await asyncio.to_thread(subprocess.run, args, check=True, capture_output=True, text=True)).stdout
        assert out.count("again: true") == 2, out
        other = [str(sample), "send", str(saved), "9B1DEB4D-3B7D-4BAD-9BDD-2B0D7B3DCB6D", str(rig.port)]
        out = (await asyncio.to_thread(subprocess.run, other, check=True, capture_output=True, text=True)).stdout
        assert out.count("refused") == 2, out
    names = sorted(p.name for p in rig.folder.iterdir())
    assert len([n for n in names if n.endswith(".json")]) == 2 and len([n for n in names if n.endswith(".m4a")]) == 2


@swift
def test_the_apps_pose_and_ack_and_medbots_agree(sample):
    ack = {"v": 1, "t": "ack", "session": SESSION, "seq": 7, "heard": 10, "wall": 1764369000.5}
    acks = [json.dumps(ack), json.dumps(ack | {"talk_when_lost": True}), json.dumps(ack | {"talk_when_lost": False}), json.dumps(ack | {"talk_when_lost": 1})]
    out = subprocess.run([str(sample), "wire", *acks], check=True, capture_output=True, text=True).stdout.splitlines()
    poses = [pp.parse(line.split(" ", 1)[1].encode()) for line in out if line.startswith("pose ")]
    assert poses[0].interview == {"state": "running", "why": None, "since": 1764369000.2}  # a reason only with ended
    assert poses[1].interview == {"state": "ended", "why": "no_answer", "since": 1764369100.0}
    assert [line for line in out if line.startswith("ack ")] == ["ack 7 none", "ack 7 true", "ack 7 false", "ack 7 none"]  # 1 is no true


# --- the panel's switch and the phone's state ----------------------------------------------------

BASE = "http://127.0.0.1:8000"


def make_app(phone, tmp: Path):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False)
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=phone, data_dir=tmp)


def test_the_call_cards_switch_goes_into_the_ack(tmp_path):
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    try:
        with TestClient(make_app(phone, tmp_path), base_url=BASE) as client:
            state = client.get("/voice/offline").json()
            assert state == {"phone": True, "armed": None, "state": None, "interviews": [], "problem": None}
            assert client.post("/voice/offline", json={"armed": "yes"}).status_code == 422
            assert client.post("/voice/offline", json={"armed": True}, headers={"Origin": "http://evil.example"}).status_code == 403
            assert client.post("/voice/offline", json={"armed": True}).json()["armed"] is True
            assert phone.talk_when_lost is True
            pose = {"v": 1, "t": "pose", "seq": 1, "session": SESSION, "ts": 1.0, "wall": 1.0, "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0],
                    "track": "normal", "map": "none", "interview": {"state": "ended", "why": "no_answer", "since": 1764369000.5}}  # fmt: skip
            phone.received(json.dumps(pose).encode(), ("127.0.0.1", 50000))
            assert client.get("/voice/offline").json()["state"] == {"state": "ended", "why": "no_answer", "since": 1764369000.5}
        log = (tmp_path / "log.jsonl") if (tmp_path / "log.jsonl").exists() else None
        if log:
            assert '"voice.offline_armed"' in log.read_text()
    finally:
        phone.close()


def test_the_ack_carries_the_switch_only_once_it_is_set():
    sent = []
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
    try:
        phone._transport = type("T", (), {"sendto": lambda self, data, addr: sent.append(json.loads(data)), "close": lambda self: None})()
        pose = {"v": 1, "t": "pose", "seq": 1, "session": SESSION, "ts": 1.0, "wall": 1.0, "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0],
                "track": "normal", "map": "none"}  # fmt: skip
        phone.received(json.dumps(pose).encode(), ("127.0.0.1", 50000))
        assert sent and "talk_when_lost" not in sent[-1]
        phone.talk_when_lost = False
        phone.send_acks(phone.clock() + 5)
        assert sent[-1]["talk_when_lost"] is False
    finally:
        phone.close()


@pytest.mark.parametrize(("raw", "want"), [
    ({"state": "running", "since": 12.5}, {"state": "running", "why": None, "since": 12.5}),
    ({"state": "running", "why": "done"}, {"state": "running", "why": None, "since": None}),  # a reason only with ended
    ({"state": "ended", "why": "x; y"}, {"state": "ended", "why": None, "since": None}),
    ({"state": "talking"}, None),
    ("running", None),
], ids=["running", "why-only-ended", "bad-why", "bad-state", "not-object"])  # fmt: skip
def test_the_poses_interview_is_read_leniently(raw, want):
    pose = {"v": 1, "t": "pose", "seq": 1, "session": SESSION, "ts": 1.0, "wall": 1.0, "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0],
            "track": "normal", "map": "none", "interview": raw}  # fmt: skip
    assert pp.parse(json.dumps(pose).encode()).interview == want
