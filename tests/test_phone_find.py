"""With no connection, the phone interviews the person by itself and sends the find when the link is back (issue #6).

Three parts:
- the laptop's find listener (medbot.phonefind), on a real TCP socket on 127.0.0.1 with a real PhonePose behind it;
- the interview's rules in Swift (phone/MedbotPhone/Offline/), compiled on the laptop. macOS with swiftc only: the code uses
  Apple's Foundation and Network;
- end to end on 127.0.0.1: the real watchdog (--walk-back --phone-link), the real bridge, medbot, and the routine
  as a command-line program (phone/Tests/FindSample: the app's own link server, the rules, the store and the
  upload, with a stand-in voice, ears and camera). The link's own frames are tests/test_phone_robot_link_app.py's. The link is cut by freezing medbot. No phone, no robot, no speech.
  The watchdog holds for the interview and then waits for the operator: it never walks back after a hold.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import websockets.sync.client as ws_client
from fastapi import FastAPI
from fastapi.testclient import TestClient

from medbot import phonefind as pf
from medbot import phonepose as pp

ROOT = Path(__file__).resolve().parents[1]
# The questions: the app bundles src/medbot/voice/questions.json; a program on the laptop is told where it is.
os.environ.setdefault("MEDBOT_QUESTIONS", str(ROOT / "src" / "medbot" / "voice" / "questions.json"))
SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"  # as the app sends it: capitals
FIND = "0b0b7e0c-6f0a-4c59-8d5e-1c1f0e2a9a11"
PLACE = "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"
JPEG = b"\xff\xd8\xff\xe0" + b"picture" * 20 + b"\xff\xd9"
SWIFT = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS: the app's code uses Apple's Foundation and Network, which swiftc on Linux does not have",
)



def pose(seq: int = 1, session: str = SESSION) -> bytes:
    return json.dumps({"v": 1, "t": "pose", "seq": seq, "session": session, "ts": 1.0, "wall": 1.0,
                       "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0], "track": "normal", "map": "none"}).encode()  # fmt: skip


def record(**changes) -> dict:
    """A find as the app writes it (phone/MedbotPhone/Offline/FindWire.swift)."""
    find = {
        "v": 1, "id": FIND, "session": SESSION.lower(), "started": 1795900000.0, "ended": 1795900042.5, "reason": "done",
        "language": "en", "hearing": "apple, on device",
        "place": {"p": [1.0, 0.9, -2.0], "q": [0.0, 0.0, 0.0, 1.0], "map": "relocalized", "place": PLACE, "track": "normal"},
        "turns": [
            {"channel": "robot", "text": "Hello. This is an automatic voice. Can you hear me?", "started": 1795900000.5, "ended": 1795900006.0},
            {"channel": "scene", "text": "yes I can hear you", "started": 1795900007.0, "ended": 1795900008.5},
            {"channel": "robot", "text": "Got it. Where does it hurt?", "started": 1795900011.0, "ended": 1795900013.0},
            {"channel": "scene", "text": "my leg is trapped", "started": 1795900014.0, "ended": 1795900016.0},
            {"channel": "robot", "text": "Okay. I have that. I will pass on what you told me and where I found you as soon as I have a connection.", "started": 1795900019.0, "ended": 1795900024.0},
        ],
        "pictures": [{"name": "p1.jpg", "wall": 1795900000.1, "bytes": len(JPEG)}, {"name": "p2.jpg", "wall": 1795900006.1, "bytes": len(JPEG)}],
    }  # fmt: skip
    find.update(changes)
    return find


class Rig:
    """A PhonePose that follows the phone on 127.0.0.1, and the find listener in front of it."""

    def __init__(self, tmp: Path, **limits):
        self.tmp = tmp
        self.phone = pp.PhonePose(pp.listen("127.0.0.1:0"))
        self.find = pf.PhoneFind(pf.listen("127.0.0.1:0"), self.phone, tmp / "finds", tmp / "interviews", **limits)
        self.port = self.find.sock.getsockname()[1]
        self.tags: list[dict] = []
        self.events: list[tuple[str, dict]] = []
        self.find.tag = lambda place: self.tags.append(place) or {"id": "inc_1", "name": "Injured person 1"}
        self.find.emit = lambda kind, data: self.events.append((kind, data))

    def heard(self, session: str = SESSION, ip: str = "127.0.0.1"):
        self.phone.received(pose(1 + len(self.phone.peers), session), (ip, 50000))

    def on_a_map_of_the_phones_place(self, place: str | None = PLACE):
        """The map was made from a scan of our app in a saved place: map x, y = the phone's floor x, y, shifted by (10, 20)."""
        self.phone.tracker.place = pp.PlaceFrame(saved_place=True, session=None, place=place, alignment=pp.Alignment(0.0, 10.0, 20.0))

    async def __aenter__(self):
        await self.find.start()
        return self

    async def __aexit__(self, *exc):
        await self.find.close()
        self.phone.close()


async def send(port: int, find: dict | bytes, pictures: list[bytes] | None = None, *, header: dict | bytes | None = None) -> list[dict]:
    """Send one find as the app does; return every line the laptop said."""
    pictures = [JPEG, JPEG] if pictures is None else pictures
    body = find if isinstance(find, bytes) else json.dumps(find).encode()
    if header is None:
        header = {"v": 1, "t": "find", "session": SESSION, "id": FIND, "bytes": len(body), "pictures": [len(p) for p in pictures]}
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(header if isinstance(header, bytes) else json.dumps(header).encode() + b"\n")
    said = []
    try:
        await writer.drain()
        said.append(json.loads(await asyncio.wait_for(reader.readline(), 10)))
        if said[-1]["t"] != "go":
            return said
        writer.write(body + b"".join(pictures))
        await writer.drain()
        said.append(json.loads(await asyncio.wait_for(reader.readline(), 10)))
    except (ConnectionError, json.JSONDecodeError):
        pass
    finally:
        writer.close()
    return said


def files(tmp: Path) -> list[str]:
    return sorted(str(p.relative_to(tmp)) for p in tmp.rglob("*") if p.is_file())


# --- a good find ----------------------------------------------------------------------------------------


async def test_a_find_becomes_a_tag_an_interview_and_pictures(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        said = await send(rig.port, record())
    assert said == [{"v": 1, "t": "go"}, {"v": 1, "t": "received", "id": FIND, "tag": "Injured person 1", "pictures": 2, "turns": 5}]
    assert files(tmp_path) == [f"finds/{FIND}/find.json", f"finds/{FIND}/p1.jpg", f"finds/{FIND}/p2.jpg", "interviews/iv_20261128T210640Z.json"]
    # A person's words and pictures: this user only.
    assert all(stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600 for name in files(tmp_path))
    assert stat.S_IMODE((tmp_path / "finds" / FIND).stat().st_mode) == 0o700 and (tmp_path / "finds" / FIND / "p1.jpg").read_bytes() == JPEG
    # The tag: the phone's place (floor x 1.0, y 2.0) in the map's frame, and only as sure as "near the robot".
    (tag,) = rig.tags
    assert (round(tag["x"], 3), round(tag["y"], 3), tag["radius"]) == (11.0, 22.0, pf.NEAR_M)
    assert "Voice interview iv_20261128T210640Z: 2 answers, ended: done." in tag["note"] and f"2 pictures: finds/{FIND}." in tag["note"]
    assert "leg" not in tag["note"]  # the note names the interview, it does not quote it
    # The interview, as assess/ reads one: the phone's lines are questions, the person's are answers.
    interview = json.loads((tmp_path / "interviews" / "iv_20261128T210640Z.json").read_text())
    assert interview["schema"] == "medbot.interview/1" and interview["provider"] == "phone: apple, on device" and interview["find"] == FIND
    assert interview["qa"] == [
        {"question": "Hello. This is an automatic voice. Can you hear me?", "answer": "yes I can hear you"},
        {"question": "Got it. Where does it hurt?", "answer": "my leg is trapped"},
    ]
    assert interview["unanswered"] == ["Okay. I have that. I will pass on what you told me and where I found you as soon as I have a connection."]
    assert [turn["channel"] for turn in interview["turns"]] == ["robot", "scene", "robot", "scene", "robot"] and "with no connection" in interview["note"]
    kept = json.loads((tmp_path / "finds" / FIND / "find.json").read_text())
    assert kept["on_map"] == {"x": 11.0, "y": 22.0} and kept["no_place"] is None and kept["interview"] == interview["id"]
    # The mission log: ids and counts, never words.
    assert rig.events == [("find.received", {"find_id": FIND, "interview_id": "iv_20261128T210640Z", "turns": 5, "scene_turns": 2, "chars": 217,
                                             "pictures": 2, "reason": "done", "placed": True, "no_place": None, "incident": "inc_1", "no_tag": None})]  # fmt: skip
    assert "leg" not in json.dumps(rig.events)


async def test_a_find_sent_twice_is_kept_once(tmp_path):
    """The phone sends again when the laptop's last line was lost. One tag, one interview."""
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        assert (await send(rig.port, record()))[-1]["t"] == "received"
        again = await send(rig.port, record())
    assert again == [{"v": 1, "t": "have", "id": FIND}] and len(rig.tags) == 1 and len(rig.events) == 1
    assert rig.find.snapshot() | {"last": None, "listening": None} == {"listening": None, "received": 1, "had": 1, "refused": 0, "last": None}


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda rig, find: find.update(place=None), "the phone did not know where it was"),
        (lambda rig, find: find["place"].update(map="none"), "the phone had not found its saved place"),
        (lambda rig, find: rig.on_a_map_of_the_phones_place("11111111-2222-4333-8444-555555555555"), "the phone was in another saved place than the map's"),
        (lambda rig, find: setattr(rig.phone.tracker, "place", None), "the map was not made in a saved place of the phone's"),
    ],
)
async def test_a_find_with_no_sure_place_gets_no_tag_and_is_kept_all_the_same(tmp_path, change, why):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        find = record()
        change(rig, find)
        said = await send(rig.port, find)
    assert said[-1] == {"v": 1, "t": "received", "id": FIND, "tag": None, "pictures": 2, "turns": 5}  # a guessed tag is worse than none
    assert rig.tags == [] and rig.events[0][1]["placed"] is False and rig.events[0][1]["no_place"] == why and rig.events[0][1]["incident"] is None
    assert json.loads((tmp_path / "finds" / FIND / "find.json").read_text())["no_place"] == why
    assert (tmp_path / "interviews" / "iv_20261128T210640Z.json").is_file()  # the words are kept whatever the place


async def test_the_operators_own_placing_counts_in_the_session_it_was_made_in(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.phone.tracker.alignment = pp.Alignment(0.0, 5.0, 5.0)  # "The phone is here", in this session
        find = record()
        find["place"]["map"] = "none"
        assert (await send(rig.port, find))[-1]["tag"] == "Injured person 1"
        assert (round(rig.tags[0]["x"], 3), round(rig.tags[0]["y"], 3)) == (6.0, 7.0)
        other = record(id="11111111-2222-4333-8444-555555555555", session="99999999-2222-4333-8444-555555555555", pictures=[])
        other["place"]["map"] = "none"  # made in an earlier run of the app: another frame
        header = {"v": 1, "t": "find", "session": SESSION, "id": other["id"], "bytes": len(json.dumps(other).encode()), "pictures": []}
        assert (await send(rig.port, other, [], header=header))[-1]["tag"] is None and len(rig.tags) == 1


async def test_nobody_answered_is_a_find_with_no_answer_in_it(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        find = record(reason="no_answer", turns=record()["turns"][:1] + [{"channel": "robot", "text": "I did not hear an answer.", "started": 1795900040.0, "ended": 1795900042.0}])
        assert (await send(rig.port, find))[-1]["turns"] == 2
    interview = json.loads((tmp_path / "interviews" / "iv_20261128T210640Z.json").read_text())
    # No answer was heard: that is all that is known. The two lines are 34 s apart: what is said after a silence that
    # long is another question (Interview.pairs, SAME_QUESTION_S), so they are two with no answer, not one.
    assert interview["qa"] == [] and interview["unanswered"] == ["Hello. This is an automatic voice. Can you hear me?", "I did not hear an answer."]
    assert "0 answers, ended: no_answer." in rig.tags[0]["note"]


# --- who may send, and what -----------------------------------------------------------------------------


async def test_only_the_phone_medbot_follows_may_send(tmp_path):
    async with Rig(tmp_path) as rig:
        assert (await send(rig.port, record()))[0]["why"].startswith("this address is not the phone medbot follows")  # no pose at all
        rig.heard()
        rig.phone.tracker.session = "99999999-2222-4333-8444-555555555555"  # medbot follows another phone's session now
        assert (await send(rig.port, record()))[0]["t"] == "refused"
        rig.phone.tracker.session = SESSION
        rig.phone.peers[("127.0.0.1", 50000)].last_pose -= 60  # its poses stopped a minute ago
        assert (await send(rig.port, record()))[0]["t"] == "refused"
    assert files(tmp_path) == [] and rig.find.refused == 3 and rig.events == []


@pytest.mark.parametrize(
    ("header", "why"),
    [
        (b"not json\n", "the header is not JSON"),
        ({"v": 2, "t": "find"}, 'the header must be {"v":1,"t":"find",...}'),
        ({"v": 1, "t": "scan"}, 'the header must be {"v":1,"t":"find",...}'),
        ({"v": 1, "t": "find", "id": "../../etc", "bytes": 10, "pictures": []}, '"id" must be a uuid'),
        ({"v": 1, "t": "find", "id": FIND, "bytes": pf.MAX_RECORD + 1, "pictures": []}, f'"bytes" must be a whole number above 0, at most {pf.MAX_RECORD}'),
        ({"v": 1, "t": "find", "id": FIND, "bytes": True, "pictures": []}, f'"bytes" must be a whole number above 0, at most {pf.MAX_RECORD}'),
        ({"v": 1, "t": "find", "id": FIND, "bytes": 10, "pictures": [100] * (pf.MAX_PICTURES + 1)}, f'"pictures" must be a list of at most {pf.MAX_PICTURES} sizes'),
        ({"v": 1, "t": "find", "id": FIND, "bytes": 10, "pictures": [pf.MAX_PICTURE + 1]}, f"a picture must be at most {pf.MAX_PICTURE} bytes"),
        (b"x" * 5000, "no header line"),
    ],
)
async def test_a_bad_header_is_refused_before_a_byte_of_the_find_is_read(tmp_path, header, why):
    async with Rig(tmp_path) as rig:
        rig.heard()
        said = await send(rig.port, record(), header=header)
    assert said == [{"v": 1, "t": "refused", "why": why}] and files(tmp_path) == []


A_TURN_NEEDS = 'a turn needs "text", and "started" and "ended" as times, seconds since 1970'


@pytest.mark.parametrize(
    ("find", "pictures", "why"),
    [
        (b"not json", None, "the record is not JSON"),
        (record(v=2), None, 'the record must be {"v":1,...}'),
        (record(id="11111111-2222-4333-8444-555555555555"), None, "the record's id is not the header's"),
        (record(started="now"), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(ended=1.0), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(turns=[{"channel": "medic", "text": "hi", "started": 1, "ended": 2}]), None, 'a turn\'s "channel" must be "robot" or "scene"'),
        (record(turns=[{"channel": "scene", "text": "  ", "started": 1, "ended": 2}]), None, A_TURN_NEEDS),
        # Milliseconds by mistake, or a number no clock can show: no date can be made of it.
        (record(ended=3e11), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(started=3e11, ended=3e11), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(ended=int("9" * 400)), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(turns=[{"channel": "scene", "text": "x", "started": 1795900001000, "ended": 2}]), None, A_TURN_NEEDS),
        (record(turns=[{"channel": "scene", "text": "x", "started": 1, "ended": int("9" * 400)}]), None, A_TURN_NEEDS),
        (record(turns=[{"channel": "scene", "text": "x", "started": -1, "ended": 2}]), None, A_TURN_NEEDS),
        (record(turns=[{"channel": "scene", "text": "x", "started": 1, "ended": 2}] * (pf.MAX_TURNS + 1)), None, f'"turns" must be a list of at most {pf.MAX_TURNS}'),
        (record(pictures=[]), None, "the record names another number of pictures than the header"),
        (record(place={"p": [0, 0], "q": [0, 0, 0, 1]}), None, '"place" needs "p" (3 numbers) and "q" (4 numbers)'),
        (record(place={"p": [0, 0, 0], "q": [0, 0, 0, 0]}), None, '"place": "q" must be a unit quaternion and "p" within a kilometre'),
        (record(place={"p": [0, 5000, 0], "q": [0, 0, 0, 1]}), None, '"place": "q" must be a unit quaternion and "p" within a kilometre'),
        (record(place={"p": [0, 0, 0], "q": [1e200, 0, 0, 0]}), None, '"place": "q" must be a unit quaternion and "p" within a kilometre'),
        (record(place={"p": [0, 0, 0], "q": [int("9" * 400), 0, 0, 0]}), None, '"place" needs "p" (3 numbers) and "q" (4 numbers)'),
        (record(), [JPEG, b"GIF89a" + b"x" * 50], "a picture is not a JPEG"),
    ],
)
async def test_a_find_that_does_not_check_is_refused_and_nothing_of_it_is_kept(tmp_path, find, pictures, why):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        said = await send(rig.port, find, pictures)
    assert said[-1] == {"v": 1, "t": "refused", "why": why}
    assert files(tmp_path) == [] and rig.tags == [] and rig.events == []


async def test_a_pictures_time_that_is_not_one_is_not_known_and_the_picture_is_kept(tmp_path):
    find = record(pictures=[{"name": "p1.jpg", "wall": 1795900000100, "bytes": len(JPEG)}, {"name": "p2.jpg", "wall": int("9" * 400), "bytes": len(JPEG)}])
    async with Rig(tmp_path) as rig:
        rig.heard()
        assert (await send(rig.port, find))[-1]["pictures"] == 2
    kept = json.loads((tmp_path / "finds" / FIND / "find.json").read_text())
    assert kept["pictures"] == [{"name": "p1.jpg", "wall": None}, {"name": "p2.jpg", "wall": None}] and (tmp_path / "finds" / FIND / "p2.jpg").read_bytes() == JPEG


# --- "have" is said only for a find that is whole ---------------------------------------------------------


async def test_a_find_whose_interview_cannot_be_made_is_refused_before_anything_is_written_and_is_taken_when_sent_again(tmp_path, monkeypatch):
    """The phone marks a find sent when it is told "have": a find with no interview file must never get that word."""
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        whole = pf.Interview.as_file
        monkeypatch.setattr(pf.Interview, "as_file", lambda self: 1 / 0)
        said = await send(rig.port, record())
        assert said == [{"v": 1, "t": "go"}, {"v": 1, "t": "refused", "why": "the laptop could not make the interview of this find (ZeroDivisionError)"}]
        assert files(tmp_path) == [] and rig.tags == [] and rig.events == [] and rig.find.busy is False
        monkeypatch.setattr(pf.Interview, "as_file", whole)
        again = await send(rig.port, record())  # not "have": the whole find, now
    assert again[-1] == {"v": 1, "t": "received", "id": FIND, "tag": "Injured person 1", "pictures": 2, "turns": 5}
    assert files(tmp_path) == [f"finds/{FIND}/find.json", f"finds/{FIND}/p1.jpg", f"finds/{FIND}/p2.jpg", "interviews/iv_20261128T210640Z.json"]
    assert len(rig.tags) == 1 and len(rig.events) == 1


async def test_the_finds_folder_is_put_in_place_last_after_its_interview_file(tmp_path, monkeypatch):
    seen = []
    replace = os.replace

    def watched(src, dst):
        if Path(dst) == tmp_path / "finds" / FIND:
            seen.append(files(tmp_path))
        replace(src, dst)

    monkeypatch.setattr(pf.os, "replace", watched)
    async with Rig(tmp_path) as rig:
        rig.heard()
        assert (await send(rig.port, record()))[-1]["t"] == "received"
    assert seen == [[f"finds/{FIND}.part/find.json", f"finds/{FIND}.part/p1.jpg", f"finds/{FIND}.part/p2.jpg", "interviews/iv_20261128T210640Z.json"]]


async def test_an_interview_file_that_cannot_be_written_leaves_no_find_and_the_phone_is_told(tmp_path):
    (tmp_path / "interviews").write_text("a file where the folder should be")
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        said = await send(rig.port, record())
        assert said[-1] == {"v": 1, "t": "refused", "why": "the laptop could not write the find to its disk"}
        assert files(tmp_path) == ["interviews"] and rig.tags == [] and rig.events == []
        (tmp_path / "interviews").unlink()
        assert (await send(rig.port, record()))[-1]["t"] == "received"  # not "have"
    assert f"finds/{FIND}/find.json" in files(tmp_path) and "interviews/iv_20261128T210640Z.json" in files(tmp_path)


@pytest.mark.parametrize("missing", ["interviews/iv_20261128T210640Z.json", f"finds/{FIND}/p2.jpg"])
async def test_a_find_that_is_there_with_a_part_missing_is_not_had_it_is_taken_again(tmp_path, missing):
    """What an older medbot could leave behind: the folder in place, the interview never written."""
    async with Rig(tmp_path) as rig:
        rig.heard()
        assert (await send(rig.port, record()))[-1]["t"] == "received"
        assert rig.find.whole(FIND)
        (tmp_path / missing).unlink()
        assert not rig.find.whole(FIND)
        again = await send(rig.port, record())
    assert [line["t"] for line in again] == ["go", "received"] and rig.find.had == 0
    assert files(tmp_path) == [f"finds/{FIND}/find.json", f"finds/{FIND}/p1.jpg", f"finds/{FIND}/p2.jpg", "interviews/iv_20261128T210640Z.json"]


async def test_a_tag_that_cannot_be_made_does_not_lose_the_find(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()

        def broken(place):
            raise RuntimeError("the incident store is broken")

        rig.find.tag = broken
        said = await send(rig.port, record())
        assert said[-1] == {"v": 1, "t": "received", "id": FIND, "tag": None, "pictures": 2, "turns": 5}
        assert files(tmp_path) == [f"finds/{FIND}/find.json", f"finds/{FIND}/p1.jpg", f"finds/{FIND}/p2.jpg", "interviews/iv_20261128T210640Z.json"]
        ((kind, event),) = rig.events
        assert kind == "find.received" and event["placed"] is True and event["incident"] is None
        assert event["no_tag"] == "the tag could not be made: RuntimeError: the incident store is broken"
        assert (await send(rig.port, record())) == [{"v": 1, "t": "have", "id": FIND}]  # it is whole: the tag is not part of it
        rig.find.tag = lambda place: None  # a panel with no incidents
        other = record(id="11111111-2222-4333-8444-555555555555", pictures=[])
        header = {"v": 1, "t": "find", "session": SESSION, "id": other["id"], "bytes": len(json.dumps(other).encode()), "pictures": []}
        assert (await send(rig.port, other, [], header=header))[-1]["tag"] is None and rig.events[-1][1]["no_tag"] == "the panel made no tag"


async def test_a_mission_log_that_cannot_be_written_does_not_lose_the_find_or_its_answer(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        rig.find.emit = lambda kind, data: 1 / 0
        assert (await send(rig.port, record()))[-1] == {"v": 1, "t": "received", "id": FIND, "tag": "Injured person 1", "pictures": 2, "turns": 5}
    assert f"finds/{FIND}/find.json" in files(tmp_path)


async def test_a_find_half_written_is_not_listed(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        assert (await send(rig.port, record()))[-1]["t"] == "received"
        shutil.copytree(tmp_path / "finds" / FIND, tmp_path / "finds" / (FIND + ".part"))
        assert [find["id"] for find in rig.find.finds()] == [FIND]


async def test_text_is_kept_as_text_and_unknown_words_become_not_known(tmp_path):
    find = record(reason="because", language=7, hearing="x" * 500)
    find["turns"][1]["text"] = "yes\x00\x1b[31m <b>I can</b>\n\nhear   you" + "!" * 5000
    async with Rig(tmp_path) as rig:
        rig.heard()
        assert (await send(rig.port, find))[-1]["t"] == "received"
    kept = json.loads((tmp_path / "finds" / FIND / "find.json").read_text())
    assert kept["reason"] == "unknown" and kept["language"] == "en" and len(kept["hearing"]) == 60
    text = kept["turns"][1]["text"]
    assert text.startswith("yes[31m <b>I can</b> hear you!") and len(text) == pf.MAX_TEXT and "\x00" not in text and "\x1b" not in text


async def test_a_find_that_stops_in_the_middle_is_refused_and_leaves_nothing(tmp_path):
    async with Rig(tmp_path, read_s=0.3) as rig:
        rig.heard()
        body = json.dumps(record()).encode()
        header = {"v": 1, "t": "find", "session": SESSION, "id": FIND, "bytes": len(body), "pictures": [len(JPEG), len(JPEG)]}
        said = await send(rig.port, body, [JPEG], header=header)  # one picture short
    assert said[-1] == {"v": 1, "t": "refused", "why": "the find did not come whole"} and files(tmp_path) == []


# --- the routes -----------------------------------------------------------------------------------------


class Ctx:
    def __init__(self):
        self.startup, self.shutdown, self.events, self.tags = [], [], [], []

    def guard(self, request):
        if request.headers.get("origin"):
            from fastapi import HTTPException

            raise HTTPException(403, "not medbot's own page")

    def emit(self, kind, data):
        self.events.append((kind, data))

    def report_find(self, place):
        self.tags.append(place)
        return {"id": "inc_7", "name": "Injured person 7"}


async def test_the_page_can_list_the_finds_and_get_their_pictures_and_nobody_else(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.heard()
        rig.on_a_map_of_the_phones_place()
        app, ctx = FastAPI(), Ctx()
        pf.mount(app, ctx, rig.find)
        assert ctx.startup == [rig.find.start] and ctx.shutdown == [rig.find.close]
        assert (await send(rig.port, record()))[-1]["tag"] == "Injured person 7" and ctx.events[0][0] == "find.received"  # mounted: the panel's own tag and log
        client = TestClient(app)
        listed = client.get("/api/finds").json()
        assert listed["on"] is True and listed["finds"] == [{"id": FIND, "started": 1795900000.0, "reason": "done", "interview": "iv_20261128T210640Z",
                                                             "turns": 5, "pictures": ["p1.jpg", "p2.jpg"], "on_map": {"x": 11.0, "y": 22.0}, "no_place": None}]  # fmt: skip
        assert "hear" not in json.dumps(listed)  # no words on this route
        picture = client.get(f"/api/finds/{FIND}/p2.jpg")
        assert picture.status_code == 200 and picture.content == JPEG and picture.headers["content-type"] == "image/jpeg" and picture.headers["cache-control"] == "no-store"
        for path in (f"/api/finds/{FIND}/p3.jpg", f"/api/finds/{FIND}/find.json", f"/api/finds/{FIND}/..%2f..%2fp1.jpg", "/api/finds/nope/p1.jpg"):
            assert client.get(path).status_code == 404, path
        assert client.get("/api/finds", headers={"origin": "https://example.com"}).status_code == 403
        assert client.get(f"/api/finds/{FIND}/p1.jpg", headers={"origin": "https://example.com"}).status_code == 403
    off = FastAPI()
    pf.mount(off, Ctx(), None)
    assert TestClient(off).get("/api/finds").json() == {"on": False, "listener": None, "finds": []}
    assert TestClient(off).get(f"/api/finds/{FIND}/p1.jpg").status_code == 404


def test_the_find_code_cannot_move_the_robot():
    source = (ROOT / "src" / "medbot" / "phonefind.py").read_text()
    imports = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert not any("drive" in line or "lite3" in line or "nav" in line for line in imports)


def test_the_listen_option_needs_the_pose_stream():
    r = subprocess.run([sys.executable, "-m", "medbot", "--direct-insecure", "--phone-find", "47802"], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    assert r.returncode != 0 and "--phone-find needs --phone-pose" in r.stderr


# --- the app's own Swift, compiled here ----------------------------------------------------------------

# the app's own: the robot link
APP = ["Wire/PhoneLinkWire.swift", "Wire/AheadSectors.swift", "Wire/FloorLevel.swift", "Wire/FrontCorridor.swift", "Net/PhoneLinkServer.swift"]
# the interview with no connection, as in the app (phone/MedbotPhone/Offline/)
OFFLINE = ["FindWire.swift", "OfflineInterview.swift", "FindStore.swift", "OfflineRoutine.swift", "FindUpload.swift"]


def sources(root: Path = ROOT) -> list[Path]:
    """What the sample is built from. An Offline file is taken from the app's sources by its name, wherever under
    phone/MedbotPhone/ it is: the app's owner may move the folder, and the tests must not break on that day."""
    app = root / "phone" / "MedbotPhone"

    def offline(name: str) -> Path:
        found = sorted(app.rglob(name))
        if not found:
            raise FileNotFoundError(f"{name} is not under {app}")
        return found[0]

    return [app / name for name in APP] + [offline(name) for name in OFFLINE] + [root / "phone" / "Tests" / "FindSample" / "main.swift"]


def test_the_offline_sources_are_found_in_the_app_wherever_they_are(tmp_path):
    built = sources()
    assert all(path.is_file() for path in built), [str(path) for path in built if not path.is_file()]
    at = len(APP)
    assert [str(path.relative_to(ROOT)) for path in built[at : at + len(OFFLINE)]] == [f"phone/MedbotPhone/Offline/{name}" for name in OFFLINE]
    assert not (ROOT / "phone" / "Offline").exists()  # one copy of the interview's code: the app's
    (tmp_path / "phone" / "MedbotPhone" / "Interview").mkdir(parents=True)  # moved, into a folder of the owner's choosing
    for name in OFFLINE[:-1]:
        (tmp_path / "phone" / "MedbotPhone" / "Interview" / name).write_text("")
    with pytest.raises(FileNotFoundError, match=OFFLINE[-1]):  # one is missing: said by name, not left to the compiler
        sources(tmp_path)
    (tmp_path / "phone" / "MedbotPhone" / "Interview" / OFFLINE[-1]).write_text("")
    moved = [str(path.relative_to(tmp_path)) for path in sources(tmp_path)]
    assert moved[at : at + len(OFFLINE)] == [f"phone/MedbotPhone/Interview/{name}" for name in OFFLINE] and moved[0] == "phone/MedbotPhone/Wire/PhoneLinkWire.swift"


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    """The app's routine as a program of this laptop."""
    binary = tmp_path_factory.mktemp("find-sample") / "find-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-o", str(binary), *(str(path) for path in sources())], check=True)
    return binary


def ran(sample: Path, *args, seconds: float = 60) -> list[str]:
    """The sample's lines for one of its modes."""
    return subprocess.run([str(sample), *(str(a) for a in args)], capture_output=True, text=True, timeout=seconds).stdout.splitlines()


@SWIFT
def test_the_interviews_rules(sample):
    lines = subprocess.run([str(sample), "rules"], check=True, capture_output=True, text=True).stdout.splitlines()
    said = [line.split(" ", 2)[2] for line in lines if " say " in line]
    opening = "Hello. I am Cerber, a rescue robot. This is an automatic voice. I have no connection to the rescue team right now, so I am writing down what you tell me, to pass it on to them."
    closing = "Okay. I have that. I will pass on what you told me and where I found you as soon as I have a connection."
    nudge = "I am still here. Can you hear me? Say something if you can."
    # 1: the firefighter's list, in order: can you hear me, the name, SAMPLE, who else is there. The third question
    # met a silence, a nudge, and was asked again. The person is alone, so nothing is asked about others.
    def plain(line: str) -> str:
        for got in ("Okay. ", "Got it. ", "Understood. "):
            if line.startswith(got) and line != closing:
                return line[len(got):]
        return line

    assert [plain(line) for line in said[:12]] == [
        f"{opening} Can you hear me?", "What is your name?", "What hurts, or what feels wrong?", nudge, "What hurts, or what feels wrong?",
        "Are you allergic to anything?", "Do you take any medicine?", "Do you have any illness the medic should know about?",
        "When did you last eat or drink?", "What happened to you?", "Is anyone else here, or do you know where anyone else is?", closing,
    ]  # fmt: skip
    assert all(line.split(". ")[0] in ("Okay", "Got it", "Understood") for line in said[1:3] + said[4:11])  # each answer is acknowledged before the next question
    turns = next(line for line in lines if line.startswith("turns robot:"))
    assert "scene:yes I can / robot:Got it. What is your name? / scene:Anna /" in turns and "scene:my leg / " in turns and turns.endswith(f"scene:no I am alone / robot:{closing}")
    assert turns.count(f"robot:{nudge} / scene:yes / robot:") == 1 and turns.count("What hurts, or what feels wrong?") == 2  # "yes" answered the nudge, not the question
    first = lines[: lines.index(next(line for line in lines if line.startswith("turns robot:")))]
    assert first[0].endswith(" picture") and sum(line.endswith(" picture") for line in first) == 3  # no more pictures than its limit
    assert any(line.endswith("finish done") for line in first) and "phase ended(main.EndReason.done) pictures 3" in lines
    # An answer is over 2 s after the last thing understood, not sooner: nothing was said at 1.9 s.
    assert [line.split(" ")[0] for line in first if "stop-listening" in line][0] == "109.1"
    # 2: nobody answers: asked twice more, 15 s each, then it says it goes, and why.
    no_answer = "I did not hear an answer. I will tell the rescue team that I found you as soon as I have a connection."
    assert said[12:16] == [f"{opening} Can you hear me?", nudge, nudge, no_answer]
    # Up to here, once: further down the same line ends another interview (9).
    assert sum(line.endswith("finish no_answer") for line in lines[: lines.index("turns 4 phase ended(main.EndReason.noAnswer)")]) == 1
    # 3: stopped from outside: what was heard so far is kept. A voice that never finishes is an error, after a minute.
    assert "5.0 finish operator" in lines and "turns scene:help me phase ended(main.EndReason.byOperator)" in lines
    assert "61.0 finish error" in lines and not any(line.startswith("59.0") for line in lines)
    # 4: out of time: the next line is the last, whatever is left to ask.
    assert lines[lines.index("450.0 stop-listening") + 1] == f"450.0 say {closing}"
    # 5: it starts by itself only when the robot says "the link is lost and I stand", freshly, once for each loss.
    assert "start 10000000010" in lines and "over true false false" in lines  # the last: never by itself when the rule is "by hand"
    # 6: when others are there, or it is not clear: where, how many, in what state. When the person is alone: not asked.
    more = "Where are they, how many are they, and what state are they in?"
    others = {line.split(" -> ")[0][7:]: line.split(" -> ")[1] for line in lines if line.startswith("others ")}
    assert all(others[said].endswith(more) for said in ("yes, two people", "No, my wife is in the kitchen", "I do not know"))
    assert others["nobody"] == closing and others["No. Just me."] == closing
    assert "alone 111000100" in lines  # the same answers the laptop's own check is tested with
    # 7: a clock set back in the middle of an interview: the record does not end before it starts, nor does a turn.
    assert "clock started 1000.0 ended 1000.0 turns robot 1000.0-1000.0 / scene 985.0-985.0 / robot 990.0-990.0" in lines
    # 8: stopped while a line is being said: the line is in the turns, with the laptop's mark for a cut line.
    assert "cut scene:yes / robot:Got it. What is your name?…" in lines
    # 9: out of time in a silence: not one more "can you hear me?". After answers it says what it does with them;
    # with none, that it heard none.
    assert lines[lines.index("27.1 stop-listening") + 1] == f"27.1 say {nudge}" and not any(line.startswith("44.9 ") for line in lines)
    assert lines[lines.index("45.1 stop-listening") + 1 :][:2] == [f"45.1 say {closing}", "50.0 finish done"]
    assert lines[lines.index("45.2 stop-listening") + 1 :][:2] == [f"45.2 say {no_answer}", "51.0 finish no_answer"]
    # 10: the link is back while a line is being said: the line is in the turns as cut, then the one last line, and
    # the end as the operator's. Once: a second "the link is back" and the time passing add nothing.
    back = "The connection to the rescue team is back."
    assert lines[lines.index(f"8.0 say {back}") - 1 :][:3] == ["8.0 stop-listening", f"8.0 say {back}", "10.0 finish operator"]
    assert not any(line.startswith(("8.5 ", "8.6 ")) for line in lines)
    assert f"returned scene:yes / robot:Got it. What is your name?… / robot:{back}" in lines


# What a person may answer to "Is anyone else here?": the answers that say nobody is, and the ones that do not.
SAYS_ALONE = ["no", "No.", "nope", "nobody", "no one", "No one else", "just me", "only me", "I'm on my own", "I’m on my own", "I am alone",
              "No, I am alone.", "alone", "by myself", "No. Just me.", "noone", "no-one", "None, sir.", "No, ma'am, nobody else is here.",
              "It is just me here", "Nope, it's only me.", "I am all by myself", "no no no", "No, I'm all alone here", "No—just me"]  # fmt: skip
DOES_NOT = ["", "yes", "I don't know", "no idea", "No idea", "not sure", "I am not alone", "No, a man is upstairs", "No, two more are under the stairs",
            "nobody knows where she is", "I have no idea where they are", "nobody but my dog", "no, my wife is in the kitchen",
            "there's someone next door", "I am here", "me", "?!", "yes, my brother", "no, but there is a man upstairs", "I do not know",
            "else is here", "one", "just one", "No, just one", "No, only one", "my", "No, my", "just me and my son",
            "only my daughter", "no one knows", "No, I am", "no, it is", "we are alone", "No, we are all here", "No, all are here",
            "No one's left but us"]  # fmt: skip


@SWIFT
def test_nobody_else_is_here_is_read_only_from_an_answer_that_says_nothing_else_and_as_the_laptop_reads_it(sample):
    """A wrong "alone" is the dangerous mistake: the question about the others is then never asked.

    The laptop has the same check (says_alone in src/medbot/voice/dialogue.py). The two must agree: every answer
    here goes through both.
    """
    from medbot.voice import dialogue

    answers = SAYS_ALONE + DOES_NOT
    phone = [line == "1" for line in ran(sample, "alone", *answers)]
    assert len(phone) == len(answers)
    assert [answer for answer, alone in zip(answers, phone) if alone != (answer in SAYS_ALONE)] == []
    assert [answer for answer, alone in zip(answers, phone) if alone != dialogue.says_alone(answer)] == []  # the phone and the laptop agree


# --- the routine, with a stand-in voice and ears, and no robot -------------------------------------------


@SWIFT
@pytest.mark.parametrize("before", [[], ["stop-first"]])
def test_an_interview_begun_by_hand_runs_to_its_end_with_no_start_before_it(sample, tmp_path, before):
    """As phone/Tests/TalkSample does: begin(), no start(). And after start() and stop()."""
    lines = ran(sample, "hand", tmp_path / "phone", "yes|Anna|my leg|no|no|no|today|the ceiling fell|no", *before)
    assert lines[-1] == "hand ended" and "tell running " in lines and "tell ended done" in lines
    said = [line for line in lines if line.startswith("say ")]
    assert len(said) == 10 and said[-1].startswith("say Okay. I have that. I will pass on")  # past the first answer, to the last line
    find = next(line for line in lines if line.startswith("find "))
    assert find.startswith("find reason=done hearing=stand-in ") and find.count("scene:") == 9
    assert lines.index("tell ended done") < lines.index("routine running=false finds=1 unsent=1 | Interview ended (done): saved on the phone.")


@SWIFT
def test_ears_that_stop_do_not_end_the_interview_the_question_counts_as_not_heard(sample, tmp_path):
    lines = ran(sample, "hand", tmp_path / "once", "!|yes|Anna|my leg|no|no|no|today|the ceiling fell|no")  # they stop once, then work
    assert lines[-1] == "hand ended" and "tell ended done" in lines and not any(line.startswith("tell ended error") for line in lines)
    said = [line[4:] for line in lines if line.startswith("say ")]
    assert said[1] == "I am still here. Can you hear me? Say something if you can." and said[2].endswith("What is your name?")
    assert "routine running=true finds=0 unsent=0 | Interview: the phone stopped listening (stand-in ears that stop); it will ask again." in lines
    assert next(line for line in lines if line.startswith("find ")).startswith("find reason=done hearing=stand-in; stopped 1x ")
    lines = ran(sample, "hand", tmp_path / "always", "!|!|!")  # they stop every time: the usual prompts, then "no answer"
    assert [line[:20] for line in lines if line.startswith(("say ", "tell "))] == [
        "tell running ", "say Hello. I am Cerb", "say I am still here.", "say I am still here.", "say I did not hear a", "tell ended no_answer",
    ]  # fmt: skip
    assert next(line for line in lines if line.startswith("find ")).startswith("find reason=no_answer hearing=stand-in; stopped 3x ")


@SWIFT
def test_ears_that_cannot_listen_at_all_end_the_interview_with_error(sample, tmp_path):
    lines = ran(sample, "hand", tmp_path / "phone", "yes|x")
    assert "tell ended error" in lines and lines[-1] == "hand ended" and sum(line.startswith("say ") for line in lines) == 2
    assert "routine running=false finds=1 unsent=1 | Interview ended (error): saved on the phone. The phone cannot listen: stand-in ears that cannot listen." in lines


BACK = "say The connection to the rescue team is back."


@SWIFT
def test_an_interview_the_phone_started_is_ended_when_the_operator_drives_again_and_one_started_by_hand_is_not(sample, tmp_path):
    """A lost link that heals inside the watchdog's pause: the robot said "back", and says "drive" again.

    It ends as it does when the laptop's answers come back (the app's linkBack()): one last line, then "ended"."""
    lines = ran(sample, "scene", "heals", tmp_path / "phone")
    for seen in ("1 began by itself: true", "1 ended: true", "2 began by itself: true", "2 goes on in the hold: true", "2 ended by hand: true",
                 "3 began by hand: true", "3 goes on while the robot says drive: true"):  # fmt: skip
        assert seen in lines, seen
    drive = [i for i, line in enumerate(lines) if line == "robot drive"]
    first_end = lines.index("tell ended operator")
    assert drive[1] < lines.index(BACK) < first_end < lines.index("1 ended: true")  # said, then told to the robot: "ended", reason "operator"
    assert lines.count(BACK) == 1  # not for the one ended by hand, nor for the one that went on while the robot said "drive"
    find = next(line for line in lines if line.startswith("find "))
    # The last turn is that line. What was heard so far, or a line it cut off, is kept before it: the rules' own
    # cases, with no clock in them (10 in test_the_interviews_rules, and tests/test_phone_interview.py).
    assert find.startswith("find reason=operator ") and find.endswith(f" / robot:{BACK[4:]}")
    # "2 began by itself": the lost link after it has an interview of its own, so the first one's "had one" was let go.
    assert lines.count("tell running ") == 3


@SWIFT
def test_an_interview_the_apps_watch_started_goes_on_while_the_robot_says_drive_and_the_link_back_ends_it_once(sample, tmp_path):
    """The app starts one when the laptop's acks stop (AppModel.checkLoss, begin(why:)). A robot that stood when
    the link went says "drive" all along: that must not end it. The acks come again: linkBack(), one line, one end.
    And for one the rule started, the robot's "drive" and the app's linkBack() together are still one ending."""
    lines = ran(sample, "scene", "watch", tmp_path / "phone")
    for seen in ("1 began by the app's watch: true", "1 goes on while the robot says drive: true", "1 ended by the link back: true",
                 "2 began by itself: true", "2 ended: true", "watch over"):  # fmt: skip
        assert seen in lines, seen
    assert "routine running=true finds=0 unsent=0 | Interview: no answer from the laptop for 10 s." in lines
    assert lines.count(BACK) == 2 and lines.count("tell ended operator") == 2 and lines.count("tell running ") == 2  # two interviews, each ended once
    first = lines[: lines.index("1 ended by the link back: true")]
    assert first.index(BACK) < first.index("tell ended operator") and first.count(BACK) == 1  # linkBack() twice: said once
    find = next(line for line in lines if line.startswith("find "))
    assert find.startswith("find reason=operator ") and find.endswith(f" / robot:{BACK[4:]}")
    assert lines[-1] == "watch over" and lines[-2].startswith("2 ended")  # with no interview, the link back says nothing


@SWIFT
def test_a_voice_that_says_finished_twice_for_a_line_does_not_make_the_phone_listen_while_it_speaks(sample, tmp_path):
    lines = [line for line in ran(sample, "scene", "twice", tmp_path / "phone") if line.startswith(("say ", "finished ", "listen"))]
    assert sum(line.endswith(" again") for line in lines) >= 3 and lines.count("listen") >= 3
    speaking = None
    for line in lines:
        if line.startswith("say "):
            speaking = line.split(" ")[1]
        elif line == f"finished {speaking}":
            speaking = None
        elif line == "listen":
            assert speaking is None, lines  # never while a line is being said
    assert any(a.startswith("say ") and b.endswith(" again") for a, b in zip(lines, lines[1:]))  # the second "finished" did come during the next line


@SWIFT
def test_a_line_cut_off_by_the_end_of_the_interview_is_in_the_find_marked_as_cut(sample, tmp_path):
    lines = ran(sample, "scene", "cut", tmp_path / "phone")
    find = next(line for line in lines if line.startswith("find "))
    assert find.startswith("find reason=operator ") and find.endswith("Can you hear me?…") and find.count("robot:") == 1


@SWIFT
def test_the_store_keeps_each_picture_with_its_own_time(sample, tmp_path):
    """Four pictures taken at 1001 to 1004: the first is over the wire's limit and the second is empty."""
    assert ran(sample, "store", tmp_path / "phone") == ["saved true", "kept p1.jpg wall=1003.0 bytes=100 / p2.jpg wall=1004.0 bytes=200"]


# --- the upload: the addresses, and a laptop that does not read ----------------------------------------------

NOT_FOLLOWED = "this address is not the phone medbot follows: start streaming in the app first"


async def upload(sample: Path, store: Path, hosts: str, port: int, pictures: int = 2, size: int = 300, write_s: float = 5.0) -> list[str]:
    process = await asyncio.create_subprocess_exec(str(sample), "upload", str(store), SESSION.lower(), hosts, str(port), str(pictures), str(size), str(write_s),
                                                   stdout=asyncio.subprocess.PIPE)  # fmt: skip
    out, _ = await asyncio.wait_for(process.communicate(), 60)
    return out.decode().splitlines()


class OtherWay:
    """The laptop's other address (::1 here), by which medbot does not hear this phone's poses: it refuses, as medbot does."""

    def __init__(self):
        self.asked = 0

    async def __call__(self, reader, writer):
        self.asked += 1
        await reader.readline()
        writer.write(json.dumps({"v": 1, "t": "refused", "why": NOT_FOLLOWED}).encode() + b"\n")
        await writer.drain()
        writer.close()


@SWIFT
async def test_a_refusal_by_one_address_is_about_the_way_the_next_address_takes_the_find(sample, tmp_path):
    """The poses go over the wifi, and the upload tries the cable's address first."""
    async with Rig(tmp_path) as rig:
        rig.on_a_map_of_the_phones_place()
        other = OtherWay()
        async with await asyncio.start_server(other, "::1", rig.port):
            rig.heard()
            lines = await upload(sample, tmp_path / "phone", "::1,127.0.0.1", rig.port)
    assert any(line.startswith("upload find ") and "the laptop has it (tag Injured person 1, 2 pictures, 2 turns)" in line for line in lines), lines
    assert "after-upload finds=1 unsent=0" in lines and other.asked == 1 and rig.find.received == 1


@SWIFT
async def test_when_no_address_takes_the_find_the_refusal_is_told_and_the_find_waits(sample, tmp_path):
    async with Rig(tmp_path) as rig:  # medbot hears no poses from this phone at all
        other = OtherWay()
        async with await asyncio.start_server(other, "::1", rig.port):
            lines = await upload(sample, tmp_path / "phone", "::1,127.0.0.1", rig.port)
            assert any(line.startswith("upload find ") and line.endswith(f"the laptop refused it: {NOT_FOLLOWED}") for line in lines), lines
            assert "after-upload finds=1 unsent=1" in lines and other.asked == 1 and rig.find.refused == 1  # both were asked
            rig.heard()
            lines = await upload(sample, tmp_path / "phone", "::1,127.0.0.1,127.0.0.1", rig.port)  # the same find, later
    assert "after-upload finds=1 unsent=0" in lines and rig.find.received == 1


@SWIFT
def test_a_laptop_that_says_go_and_then_reads_nothing_is_not_waited_for(sample, tmp_path):
    """Every write has a time limit. Without one the upload never came back (70 s and more were seen)."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16 * 1024)
    server.bind(("127.0.0.1", 0))
    server.listen(2)
    held = []

    def stall():
        try:
            while True:
                client, _ = server.accept()
                held.append(client)
                client.recv(1024)
                client.sendall(b'{"v":1,"t":"go"}\n')  # and not one byte is read after it
        except OSError:
            pass

    threading.Thread(target=stall, daemon=True).start()
    try:
        began = time.monotonic()
        lines = ran(sample, "upload", tmp_path / "phone", SESSION.lower(), "127.0.0.1", server.getsockname()[1], 4, 2 * 1024 * 1024, 1.0, seconds=30)
        took = time.monotonic() - began
    finally:
        server.close()
        for client in held:
            client.close()
    assert any(line.startswith("upload find ") and line.endswith("not sent, 127.0.0.1 did not take the find in time") for line in lines), lines
    assert "after-upload finds=1 unsent=1" in lines and took < 10, took  # the find waits on the phone


# --- end to end, on 127.0.0.1 --------------------------------------------------------------------------

VELOCITY = struct.Struct("<iiid")


def free_port(kind=socket.SOCK_DGRAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


APP_PLACE = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"  # the saved place FindSample's stand-in eyes report


def bench_map(tmp: Path) -> Path:
    """A 10 m square of free floor made from a scan of our app in its saved place: map x, y = the phone's x, -z.
    Written here: maps/ is not in git."""
    from PIL import Image

    Image.new("L", (200, 200), 254).save(tmp / "bench-place.png")
    key = {"frame": "arkit_world", "saved_place": True, "session": None, "place": APP_PLACE, "matrix": [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]]}
    meta = {"image": "bench-place.png", "resolution": 0.05, "origin": [-5.0, -5.0, 0.0], "negate": 0, "occupied_thresh": 0.65, "free_thresh": 0.196, "medbot_place": key}
    (tmp / "bench-place.yaml").write_text(json.dumps(meta))  # JSON is YAML
    return tmp / "bench-place.yaml"


class Bench:
    """A socket as the motion controller; the watchdog, the bridge, medbot and the app's routine, each its own process."""

    def __init__(self, tmp_path: Path, sample: Path, answers: str):
        self.tmp, self.store = tmp_path, tmp_path / "phone"
        self.controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.controller.bind(("127.0.0.1", 0))
        self.controller.settimeout(0.05)
        self.frames: list[tuple[float, bytes]] = []
        self.lines: list[tuple[float, str]] = []
        self.running = True
        threading.Thread(target=self._record, daemon=True).start()
        relay, phone_link, app_port = free_port(), free_port(), free_port(socket.SOCK_STREAM)
        self.page, self.pose_port, self.find_port = free_port(socket.SOCK_STREAM), free_port(), free_port(socket.SOCK_STREAM)
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONPATH": str(ROOT / "src")}
        self.procs = []
        self._start([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"), "--insecure-no-key", "--listen", f"127.0.0.1:{relay}", "--controller",
                     f"127.0.0.1:{self.controller.getsockname()[1]}", "--walk-back", "--pause-ms", "1000", "--phone-link", f"127.0.0.1:{phone_link}"], env)  # fmt: skip
        self.app = self._start([str(sample), "run", str(app_port), str(self.store), SESSION.lower(), answers, "127.0.0.1", str(self.find_port)], env, stdout=subprocess.PIPE)
        threading.Thread(target=self._read, daemon=True).start()
        self._start([sys.executable, str(ROOT / "onboard" / "phone_bridge.py"), "--phone", f"tcp:127.0.0.1:{app_port}", "--watchdog", f"127.0.0.1:{phone_link}", "--retry-s", "0.2"], env)
        self.bot = self._start([sys.executable, "-m", "medbot", "--relay-insecure", "--host", "127.0.0.1", "--relay", f"127.0.0.1:{relay}", "--port", str(self.page), "--no-video",
                                "--data-dir", str(tmp_path / "data"), "--map", str(bench_map(tmp_path)),
                                "--phone-pose", f"127.0.0.1:{self.pose_port}", "--phone-find", f"127.0.0.1:{self.find_port}"], env)  # fmt: skip
        threading.Thread(target=self._poses, daemon=True).start()
        self.ws = None

    def _start(self, args, env, **kw):
        p = subprocess.Popen(args, env=env, **kw)
        self.procs.append(p)
        return p

    def _record(self):
        while self.running:
            try:
                self.frames.append((time.monotonic(), self.controller.recv(64)))
            except (TimeoutError, OSError):
                continue

    def _read(self):
        for line in self.app.stdout:
            self.lines.append((time.monotonic(), line.decode(errors="replace").strip()))

    def _poses(self):
        """The phone's pose stream, which goes on while the link to the laptop is cut: medbot follows this phone."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            seq = 0
            while self.running:
                seq += 1
                try:
                    sock.sendto(pose(seq, SESSION.lower()), ("127.0.0.1", self.pose_port))
                except OSError:
                    pass
                time.sleep(0.1)

    def get(self, path):
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.page}{path}"), timeout=2) as r:
            return json.loads(r.read())

    def until(self, cond, seconds, step=0.05):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if cond():
                    return True
            except OSError:
                pass
            time.sleep(step)
        return False

    def saw(self, text, since=0.0):
        return any(text in line for t, line in self.lines if t >= since)

    def at(self, text, since=0.0):
        return next((t for t, line in self.lines if t >= since and text in line), None)

    def ready(self):
        assert self.until(lambda: self.get("/api/status")["link"]["heard"], 20), "medbot never heard the watchdog"
        assert self.until(lambda: self.saw("robot drive"), 10), "the app never heard the robot"
        self.ws = ws_client.connect(f"ws://127.0.0.1:{self.page}/ws/drive", legacy=True)
        assert json.loads(self.ws.recv())["t"] == "hello"

    def drive(self, vx, seconds):
        for _ in range(int(seconds * 10)):
            self.ws.send(json.dumps({"t": "cmd", "vx": vx, "vy": 0, "yaw": 0}))
            time.sleep(0.1)

    def movements_since(self, since):
        for t, frame in list(self.frames):
            if t >= since and len(frame) == VELOCITY.size:
                code, _, _, value = VELOCITY.unpack(frame)
                if code in (320, 325, 321) and value != 0:  # forward, lateral, turn
                    yield code, value

    def assert_wait_after_interview(self, cut):
        hold, ended = self.at("robot hold", cut), self.at("interview over", cut)
        assert hold is not None and ended is not None and hold <= ended
        assert all(axis != 320 or value >= 0 for axis, value in self.movements_since(cut)), "a step back during link loss"
        assert self.until(lambda: self.saw("robot wait leg=0", ended), 4), "the watchdog must wait for a human"
        # Observe past the bench's one-second walk-back pause, including the whole interview.
        assert not self.until(lambda: any(self.movements_since(hold)), 2.0), "motion during the hold or after it ended"
        return hold

    def close(self):
        self.running = False
        for p in self.procs:
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.terminate()
        for p in self.procs:
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
        self.controller.close()


@pytest.fixture
def bench(tmp_path, sample):
    made = []

    def make(answers: str) -> Bench:
        made.append(Bench(tmp_path, sample, answers))
        return made[-1]

    yield make
    for b in made:
        b.close()


@SWIFT
def test_link_lost_the_phone_interviews_the_robot_stays_and_waits_and_the_find_reaches_the_laptop(bench):
    b = bench("yes I can hear you|Anna Kowalski|my left leg hurts|no allergies|nothing|no|this morning|the ceiling fell|no I am alone")
    b.ready()
    b.drive(0.5, 1.0)
    cut = time.monotonic()
    b.bot.send_signal(signal.SIGSTOP)  # the laptop is gone; it can come back
    # The robot stands, the phone says "an interview runs" at once, and the robot stays for it.
    assert b.until(lambda: b.saw("robot back leg=0", cut), 4), "the app sees: link lost, the robot stands"
    assert b.until(lambda: b.saw("routine running=true", cut), 2), "the interview starts by itself"
    assert b.until(lambda: b.saw("robot hold", cut), 4), "the robot stays for the interview"
    assert b.at("routine running=true", cut) - b.at("robot back leg=0", cut) < 0.8  # well inside the pause before the walk back
    assert b.until(lambda: b.saw("routine running=false finds=1 unsent=1", cut), 30), "the interview ends and is saved on the phone"
    hold = b.assert_wait_after_interview(cut)
    said = [line[4:] for t, line in b.lines if line.startswith("say ")]
    assert len(said) == 10 and said[0].endswith("Can you hear me?") and said[-1].startswith("Okay. I have that. I will pass on")
    assert "What happened to you?" in said[7] and "Is anyone else here" in said[8]  # SAMPLE, then who else is there; alone, so no more
    assert sum(line.startswith("picture ") for _, line in b.lines) >= 2
    # On the phone: the find, whole, and nothing on the laptop yet.
    (home,) = [p for p in b.store.iterdir() if p.is_dir()]
    on_phone = json.loads((home / "find.json").read_text())
    assert on_phone["reason"] == "done" and len(on_phone["turns"]) == 19 and on_phone["place"]["map"] == "relocalized"
    answers = ["yes I can hear you", "Anna Kowalski", "my left leg hurts", "no allergies", "nothing", "no", "this morning", "the ceiling fell", "no I am alone"]
    assert [t["text"] for t in on_phone["turns"] if t["channel"] == "scene"] == answers
    assert not (b.tmp / "data" / "finds").exists() and not (home / "sent").exists()
    # The laptop is back: the phone sends the find, and medbot makes the tag, the interview and the pictures of it.
    b.bot.send_signal(signal.SIGCONT)
    (b.store / "laptop-is-back").write_text("")
    assert b.until(lambda: b.saw("upload find"), 15), "the find is sent"
    line = next(line for _, line in b.lines if line.startswith("upload find"))
    assert "the laptop has it (tag Injured person 1" in line and "19 turns" in line and b.until(lambda: b.saw("after-upload finds=1 unsent=0"), 3)
    assert (home / "sent").exists()
    assert b.get("/api/status")["recovery"]["state"] == "wait" and not any(b.movements_since(hold))
    kept = b.tmp / "data" / "finds" / on_phone["id"]
    assert sorted(p.name for p in kept.iterdir())[0] == "find.json" and (kept / "p1.jpg").read_bytes()[:2] == b"\xff\xd8"
    (interview,) = [json.loads(p.read_text()) for p in (b.tmp / "data" / "interviews").iterdir()]
    assert [pair["answer"] for pair in interview["qa"]] == answers
    assert interview["provider"] == "phone: stand-in" and interview["find"] == on_phone["id"]
    listed = b.get("/api/finds")["finds"]
    assert len(listed) == 1 and listed[0]["on_map"] is not None and listed[0]["turns"] == 19
    tags = [i for i in b.get("/api/incidents")["incidents"] if i["type"] == "casualty"]
    assert len(tags) == 1 and tags[0]["radius"] == pf.NEAR_M and f"Voice interview {interview['id']}" in tags[0]["note"]
    events = [e for e in b.get("/api/events?limit=1000")["events"] if e["kind"] == "find.received"]
    assert len(events) == 1 and events[0]["data"]["placed"] is True and "Anna" not in json.dumps(events)


@SWIFT
def test_nobody_answers_the_phone_gives_up_and_the_robot_waits(bench):
    b = bench("-|-|-")
    b.ready()
    b.drive(0.5, 1.0)
    cut = time.monotonic()
    b.bot.send_signal(signal.SIGSTOP)
    assert b.until(lambda: b.saw("robot hold", cut), 5)
    assert b.until(lambda: b.saw("Interview ended (no_answer): saved on the phone.", cut), 20)
    b.assert_wait_after_interview(cut)
    (home,) = [p for p in b.store.iterdir() if p.is_dir()]
    on_phone = json.loads((home / "find.json").read_text())
    assert on_phone["reason"] == "no_answer" and all(t["channel"] == "robot" for t in on_phone["turns"]) and len(on_phone["turns"]) == 4
