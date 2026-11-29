"""With no connection, the phone interviews the person by itself and sends the find when the link is back (issue #6).

Three parts:
- the laptop's find listener (medbot.phonefind), on a real TCP socket on 127.0.0.1 with a real PhonePose behind it;
- the interview's rules in Swift (phone/MedbotPhone/Offline/), compiled on the laptop. macOS with swiftc only: the code uses
  Apple's Foundation and Network;
- end to end on 127.0.0.1: the real watchdog (--walk-back --phone-link), the real bridge, medbot, and the routine
  as a command-line program (phone/Tests/FindSample: the app's own link server, the rules, the store and the
  upload, with a stand-in voice, ears and camera). The link's own frames are tests/test_phone_robot_link_app.py's. The link is cut by freezing medbot. No phone, no robot, no speech.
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
            {"channel": "robot", "text": "Okay. I have that. I am going back to where I have a connection.", "started": 1795900019.0, "ended": 1795900024.0},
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
    assert interview["unanswered"] == ["Okay. I have that. I am going back to where I have a connection."]
    assert [turn["channel"] for turn in interview["turns"]] == ["robot", "scene", "robot", "scene", "robot"] and "with no connection" in interview["note"]
    kept = json.loads((tmp_path / "finds" / FIND / "find.json").read_text())
    assert kept["on_map"] == {"x": 11.0, "y": 22.0} and kept["no_place"] is None and kept["interview"] == interview["id"]
    # The mission log: ids and counts, never words.
    assert rig.events == [("find.received", {"find_id": FIND, "interview_id": "iv_20261128T210640Z", "turns": 5, "scene_turns": 2, "chars": 177,
                                             "pictures": 2, "reason": "done", "placed": True, "no_place": None, "incident": "inc_1"})]  # fmt: skip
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
    assert interview["qa"] == [] and len(interview["unanswered"]) == 1  # no answer was heard: that is all that is known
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


@pytest.mark.parametrize(
    ("find", "pictures", "why"),
    [
        (b"not json", None, "the record is not JSON"),
        (record(v=2), None, 'the record must be {"v":1,...}'),
        (record(id="11111111-2222-4333-8444-555555555555"), None, "the record's id is not the header's"),
        (record(started="now"), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(ended=1.0), None, '"started" and "ended" must be times, seconds since 1970'),
        (record(turns=[{"channel": "medic", "text": "hi", "started": 1, "ended": 2}]), None, 'a turn\'s "channel" must be "robot" or "scene"'),
        (record(turns=[{"channel": "scene", "text": "  ", "started": 1, "ended": 2}]), None, 'a turn needs "text", "started" and "ended"'),
        (record(turns=[{"channel": "scene", "text": "x", "started": 1, "ended": 2}] * (pf.MAX_TURNS + 1)), None, f'"turns" must be a list of at most {pf.MAX_TURNS}'),
        (record(pictures=[]), None, "the record names another number of pictures than the header"),
        (record(place={"p": [0, 0], "q": [0, 0, 0, 1]}), None, '"place" needs "p" (3 numbers) and "q" (4 numbers)'),
        (record(place={"p": [0, 0, 0], "q": [0, 0, 0, 0]}), None, '"place": "q" must be a unit quaternion and "p" within a kilometre'),
        (record(place={"p": [0, 5000, 0], "q": [0, 0, 0, 1]}), None, '"place": "q" must be a unit quaternion and "p" within a kilometre'),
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
    r = subprocess.run([sys.executable, "-m", "medbot", "--phone-find", "47802"], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    assert r.returncode != 0 and "--phone-find needs --phone-pose" in r.stderr


# --- the app's own Swift, compiled here ----------------------------------------------------------------

SOURCES = [
    # the app's own: the robot link
    "phone/MedbotPhone/Wire/PhoneLinkWire.swift", "phone/MedbotPhone/Wire/AheadSectors.swift", "phone/MedbotPhone/Wire/FloorLevel.swift", "phone/MedbotPhone/Wire/FrontCorridor.swift",
    "phone/MedbotPhone/Net/PhoneLinkServer.swift",
    # the interview with no connection, as in the app
    "phone/MedbotPhone/Offline/FindWire.swift", "phone/MedbotPhone/Offline/OfflineInterview.swift", "phone/MedbotPhone/Offline/FindStore.swift", "phone/MedbotPhone/Offline/OfflineRoutine.swift",
    "phone/MedbotPhone/Offline/FindUpload.swift", "phone/Tests/FindSample/main.swift",
]  # fmt: skip


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    """The app's routine as a program of this laptop."""
    binary = tmp_path_factory.mktemp("find-sample") / "find-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-o", str(binary), *(str(ROOT / s) for s in SOURCES)], check=True)
    return binary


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
    assert said[12:16] == [f"{opening} Can you hear me?", nudge, nudge, "I did not hear an answer. I will tell the rescue team that I found you as soon as I have a connection."]
    assert "turns 4 phase ended(main.EndReason.noAnswer)" in lines and sum(line.endswith("finish no_answer") for line in lines) == 1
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
        self._start([sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"), "--listen", f"127.0.0.1:{relay}", "--controller",
                     f"127.0.0.1:{self.controller.getsockname()[1]}", "--walk-back", "--pause-ms", "1000", "--phone-link", f"127.0.0.1:{phone_link}"], env)  # fmt: skip
        self.app = self._start([str(sample), "run", str(app_port), str(self.store), SESSION.lower(), answers, "127.0.0.1", str(self.find_port)], env, stdout=subprocess.PIPE)
        threading.Thread(target=self._read, daemon=True).start()
        self._start([sys.executable, str(ROOT / "onboard" / "phone_bridge.py"), "--phone", f"tcp:127.0.0.1:{app_port}", "--watchdog", f"127.0.0.1:{phone_link}", "--retry-s", "0.2"], env)
        self.bot = self._start([sys.executable, "-m", "medbot", "--host", "127.0.0.1", "--relay", f"127.0.0.1:{relay}", "--port", str(self.page), "--no-video",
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
