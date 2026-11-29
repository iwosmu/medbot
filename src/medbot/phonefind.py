"""A find from the phone: what it gathered about a person while there was no connection.

When the link to the laptop is lost and the robot stands, the phone on the
robot interviews the person by itself (phone/MedbotPhone/Offline/): it
takes pictures, notes where it is, asks the questions aloud and writes the
answers down with its own speech recognition. The robot stays for that
(docs/phone-robot-link.md), and then waits where it is. When the laptop
hears the phone again, the phone sends the find here, and medbot makes of it
what the operator already has for a conversation with a connection:

- an "Injured person" tag on the map, when the phone knew where it was;
- the interview as a file in <data dir>/interviews, in the format
  src/medbot/voice/interview.py writes and assess/ reads;
- the pictures, in <data dir>/finds/<id>/.

With --phone-find [HOST:]PORT medbot listens on that TCP port. It is
reachable from the network, so it trusts nothing it reads:

- Only the phone medbot follows may send: the connection's address must
  have sent a valid pose in the last LIVE_S seconds (--phone-pose), in the
  session medbot follows now. Any other address gets a refusal.
- Sizes are capped before a byte is read, and every read has a time limit.
- medbot names the files, never the phone. A picture must be a JPEG by its
  first and last bytes, and is never opened here. The record is JSON and
  every field is checked; text is kept as text.
- A find the laptop already has is not taken twice: the phone is told
  "have" (an upload whose last answer was lost is sent again). The phone
  marks a find sent on that word, so it is said only for a find that is
  whole here: its record, its pictures and its interview file. The find's
  folder is put in place last, after everything else is written.

The wire, "medbot phone find v1", JSON lines then the bytes:

    phone  -> {"v":1,"t":"find","session":"<uuid>","id":"<uuid>","bytes":<n>,"pictures":[<n1>,...]}\\n
    laptop -> {"v":1,"t":"go"}\\n   or {"v":1,"t":"have","id":"<uuid>"}\\n   or {"v":1,"t":"refused","why":"..."}\\n
    phone  -> <n> bytes: the record, then each picture's bytes, in order
    laptop -> {"v":1,"t":"received","id":"<uuid>","tag":"<name>" or null,"pictures":<k>,"turns":<m>}\\n

The words are a person's about their own state: the files are readable by
this user only, and the mission log gets counts and ids, never words.
Nothing here imports medbot.drive or medbot.lite3: a find never moves the robot.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import shutil
import socket
import time
import uuid
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from .phonepose import EVERY_INTERFACE, PhonePose, floor_pose
from .voice.interview import ROBOT, SCENE, Interview

log = logging.getLogger("medbot.phonefind")

DEFAULT_PORT = 47802
VERSION = 1
MAX_HEADER = 1024
MAX_RECORD = 256 * 1024
MAX_PICTURES = 8
MAX_PICTURE = 2 * 1024 * 1024
MAX_TURNS = 200
MAX_TEXT = 2000  # letters of one turn
MAX_TIME = 4e9  # seconds since 1970: the year 2096. A time above it is not one (milliseconds by mistake), and no date can be made of it
LIVE_S = 5.0  # the sender's newest pose may be this old
HEADER_S = 10.0
READ_S = 20.0
NEAR_M = 1.5  # the tag marks where the robot stood: the person is within about this of it
REASONS = ("done", "no_answer", "person_left", "operator", "error", "unknown")
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}
NOTE = (
    "Made by the phone on the robot with no connection, by its own speech to text: it can mishear. "
    "scene is the person; robot is what the phone's automatic voice said: that is its text, not something heard. "
    "The times are the phone's clock."
)


class Refused(Exception):
    """Said to the sender as {"t":"refused","why": str(e)}."""


def _uuid(text) -> str | None:
    try:
        return str(uuid.UUID(text)) if isinstance(text, str) and len(text) == 36 else None
    except ValueError:
        return None


def _number(v, low: float | None = None) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:  # a whole number of hundreds of digits
        return None
    return f if math.isfinite(f) and (low is None or f >= low) else None


def _time(v) -> float | None:
    """A time of the phone's clock, seconds since 1970. None: not one. Every time that reaches a date goes through here."""
    f = _number(v, 0.0)
    return f if f is not None and f <= MAX_TIME else None


def _words(v, most: int) -> str | None:
    """Text as text: no control characters, not too long. None when it is not text or is empty."""
    if not isinstance(v, str):
        return None
    text = " ".join("".join(c for c in v if c.isprintable() or c.isspace()).split())[:most]
    return text or None


def listen(spec: str) -> socket.socket:
    """Bind TCP on "[HOST:]PORT" and listen. The host is 0.0.0.0 when not given. Raises ValueError."""
    host, _, port = spec.rpartition(":")
    try:
        number = int(port)
        if not 0 <= number <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError(f"--phone-find {spec}: give [HOST:]PORT, for example {DEFAULT_PORT}") from None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host or EVERY_INTERFACE, number))
        sock.listen(4)
    except OSError as e:
        sock.close()
        raise ValueError(f"--phone-find {spec}: cannot listen on TCP {host or EVERY_INTERFACE}:{number}: {e.strerror or e}") from None
    sock.setblocking(False)
    return sock


def check_record(raw: bytes, find_id: str, pictures: int) -> dict:
    """The record, every field checked. Raises Refused with a sentence for the phone's screen."""
    try:
        msg = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refused("the record is not JSON") from None
    if not isinstance(msg, dict) or msg.get("v") != VERSION:
        raise Refused(f'the record must be {{"v":{VERSION},...}}')
    if _uuid(msg.get("id")) != find_id:
        raise Refused("the record's id is not the header's")
    started, ended = _time(msg.get("started")), _time(msg.get("ended"))
    if started is None or ended is None or ended < started:
        raise Refused('"started" and "ended" must be times, seconds since 1970')
    turns_in = msg.get("turns")
    if not isinstance(turns_in, list) or len(turns_in) > MAX_TURNS:
        raise Refused(f'"turns" must be a list of at most {MAX_TURNS}')
    turns = []
    for turn in turns_in:
        if not isinstance(turn, dict) or turn.get("channel") not in (ROBOT, SCENE):
            raise Refused('a turn\'s "channel" must be "robot" or "scene"')
        text, at, until = _words(turn.get("text"), MAX_TEXT), _time(turn.get("started")), _time(turn.get("ended"))
        if text is None or at is None or until is None:
            raise Refused('a turn needs "text", and "started" and "ended" as times, seconds since 1970')
        turns.append({"channel": turn["channel"], "text": text, "started": at, "ended": max(at, until)})
    pics = msg.get("pictures")
    if not isinstance(pics, list) or len(pics) != pictures:
        raise Refused("the record names another number of pictures than the header")
    taken = [_time(p.get("wall")) if isinstance(p, dict) else None for p in pics]  # not a time: not known, and the picture is kept
    place = None
    raw_place = msg.get("place")
    if raw_place is not None:
        if not isinstance(raw_place, dict):
            raise Refused('"place" must be an object or null')
        p, q = raw_place.get("p"), raw_place.get("q")
        if not (isinstance(p, list) and len(p) == 3 and isinstance(q, list) and len(q) == 4) or any(_number(v) is None for v in p + q):
            raise Refused('"place" needs "p" (3 numbers) and "q" (4 numbers)')
        if not 0.9 < math.hypot(*(float(v) for v in q)) < 1.1 or any(abs(float(v)) > 1000 for v in p):  # hypot: a huge number is no error, it is too long
            raise Refused('"place": "q" must be a unit quaternion and "p" within a kilometre')
        place = {
            "p": [float(v) for v in p],
            "q": [float(v) for v in q],
            "map": _words(raw_place.get("map"), 20) or "none",
            "place": _uuid(raw_place.get("place")),
            "track": _words(raw_place.get("track"), 20) or "unknown",
        }
    reason = msg.get("reason")
    return {
        "v": VERSION,
        "id": find_id,
        "session": _uuid(msg.get("session")),
        "started": started,
        "ended": ended,
        "reason": reason if reason in REASONS else "unknown",
        "language": _words(msg.get("language"), 8) or "en",
        "hearing": _words(msg.get("hearing"), 60) or "not said",
        "place": place,
        "turns": turns,
        "pictures": [{"name": f"p{i + 1}.jpg", "wall": at} for i, at in enumerate(taken)],
    }


def as_interview(find: dict) -> Interview:
    """The find's turns as an interview, in the order they were spoken."""
    interview = Interview(find["started"], find["language"], f"phone: {find['hearing']}")
    for turn in sorted(find["turns"], key=lambda t: t["started"]):
        interview.word(turn["channel"], turn["text"], turn["started"])
        interview.close(turn["channel"], turn["ended"])
    interview.ended = find["ended"]
    return interview


class PhoneFind:
    """The find listener. start() and close() go into the app's lifespan (mount)."""

    def __init__(self, sock: socket.socket, phone: PhonePose, finds_dir: Path, interviews_dir: Path, *, header_s: float = HEADER_S, read_s: float = READ_S) -> None:
        self.sock, self.phone, self.finds_dir, self.interviews_dir = sock, phone, Path(finds_dir), Path(interviews_dir)
        self.header_s, self.read_s = header_s, read_s
        self.address = "%s:%d" % sock.getsockname()[:2]
        self.received = self.refused = self.had = 0
        self.last: dict | None = None
        self.busy = False
        self._server: asyncio.base_events.Server | None = None
        # Set by mount(): a find's place as an Injured person incident, and the mission log.
        self.tag: Callable[[dict], dict | None] = lambda find: None
        self.emit: Callable[[str, dict], None] = lambda kind, data: None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._client, sock=self.sock, limit=MAX_HEADER)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        else:
            self.sock.close()

    def followed(self, ip: str) -> bool:
        """Is this address the phone medbot follows: a valid pose from it in the last LIVE_S, in the session medbot follows?"""
        now = self.phone.clock()
        live = [p for (host, _), p in self.phone.peers.items() if host == ip and now - p.last_pose <= LIVE_S]
        if not live:
            return False
        session = _uuid(max(live, key=lambda p: p.last_pose).session)
        return session is not None and session == _uuid(self.phone.tracker.session)

    def on_map(self, find: dict) -> tuple[tuple[float, float] | None, str | None]:
        """Where the find is on the map, or why it has no place there.

        The phone's position is in its AR session's frame. That frame is the map's when the phone had found
        its saved place and the map was made in that place, or when the operator said where the phone is
        ("The phone is here") in the very session the find was made in. Anything else is a guess, and a
        guessed tag is worse than none.
        """
        place = find["place"]
        if place is None:
            return None, "the phone did not know where it was"
        tracker = self.phone.tracker
        floor = floor_pose(tuple(place["p"]), tuple(place["q"]))
        if tracker.alignment is not None and find["session"] is not None and find["session"] == _uuid(tracker.session):
            x, y, _ = tracker.alignment.apply(floor)
            return (x, y), None
        frame = tracker.place
        if frame is None or frame.alignment is None or frame.saved_place is not True:
            return None, "the map was not made in a saved place of the phone's"
        if place["map"] != "relocalized":
            return None, "the phone had not found its saved place"
        if frame.place and place["place"] and frame.place != place["place"]:
            return None, "the phone was in another saved place than the map's"
        x, y, _ = frame.alignment.apply(floor)
        return (x, y), None

    def whole(self, find_id: str) -> bool:
        """Does the laptop have this find, all of it: the record, each picture it names, and its interview file?

        The phone marks a find sent when it is told "have". A folder that is there with a part missing (a
        laptop that stopped in the middle, a file taken away) is not that: the find is taken again.
        """
        home = self.finds_dir / find_id
        try:
            find = json.loads((home / "find.json").read_text())
            if find["id"] != find_id or not all((home / picture["name"]).is_file() for picture in find["pictures"]):
                return False
            return not find["turns"] or (self.interviews_dir / f"{find['interview']}.json").is_file()
        except (OSError, ValueError, KeyError, TypeError):
            return False

    # --- one connection ------------------------------------------------------------------

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        ip = (writer.get_extra_info("peername") or ("?",))[0]
        try:
            try:
                answer = await self._receive(ip, reader, writer)
            except Refused as e:
                self.refused += 1
                self.last = {"t": "refused", "why": str(e), "at": round(time.time(), 3)}
                log.info("find from %s refused: %s", ip, e)
                answer = {"t": "refused", "why": str(e)}
            await _say(writer, answer)
        except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _receive(self, ip: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> dict:
        if not self.followed(ip):
            raise Refused("this address is not the phone medbot follows: start streaming in the app first")
        if self.busy:
            raise Refused("busy: another find is being received; try again in a moment")
        self.busy = True
        try:
            try:
                line = await asyncio.wait_for(reader.readuntil(b"\n"), self.header_s)
            except (asyncio.LimitOverrunError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                raise Refused("no header line") from None
            find_id, size, sizes = self._header(line)
            if self.whole(find_id):
                self.had += 1
                return {"t": "have", "id": find_id}
            await _say(writer, {"t": "go"})
            try:
                raw = await asyncio.wait_for(reader.readexactly(size), self.read_s)
                pictures = [await asyncio.wait_for(reader.readexactly(n), self.read_s) for n in sizes]
            except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                raise Refused("the find did not come whole") from None
            find = check_record(raw, find_id, len(sizes))
            for data in pictures:
                if data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
                    raise Refused("a picture is not a JPEG")
            return self._keep(find, pictures)
        finally:
            self.busy = False

    def _header(self, line: bytes) -> tuple[str, int, list[int]]:
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            raise Refused("the header is not JSON") from None
        if not isinstance(msg, dict) or msg.get("v") != VERSION or msg.get("t") != "find":
            raise Refused(f'the header must be {{"v":{VERSION},"t":"find",...}}')
        find_id, size, sizes = _uuid(msg.get("id")), msg.get("bytes"), msg.get("pictures")
        if find_id is None:
            raise Refused('"id" must be a uuid')
        if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_RECORD:
            raise Refused(f'"bytes" must be a whole number above 0, at most {MAX_RECORD}')
        if not isinstance(sizes, list) or len(sizes) > MAX_PICTURES:
            raise Refused(f'"pictures" must be a list of at most {MAX_PICTURES} sizes')
        if any(isinstance(n, bool) or not isinstance(n, int) or not 4 <= n <= MAX_PICTURE for n in sizes):
            raise Refused(f"a picture must be at most {MAX_PICTURE} bytes")
        return find_id, size, sizes

    # --- what medbot makes of it -----------------------------------------------------------

    def _keep(self, find: dict, pictures: list[bytes]) -> dict:
        """Write the find, its interview and its tag. Returns the answer for the phone.

        The order is what makes "have" true: everything that can fail on what the phone sent is made first,
        in memory; then the files are written; the find's folder is put in place last. So a folder in its
        place is a whole find, and a find that could not be kept leaves no folder and is sent again.
        """
        scene = sum(turn["channel"] == SCENE for turn in find["turns"])
        where, why = self.on_map(find)
        try:
            interview = as_interview(find)
            words = json.dumps(interview.as_file() | {"note": NOTE, "find": find["id"]}, ensure_ascii=False, indent=2) + "\n" if find["turns"] else None
            kept = find | {"interview": interview.id, "on_map": {"x": round(where[0], 3), "y": round(where[1], 3)} if where else None, "no_place": why}
            record = json.dumps(kept, ensure_ascii=False, indent=2) + "\n"
        except Exception as e:  # noqa: BLE001 - whatever it is, nothing is written yet and the phone is told
            log.exception("no interview could be made of the find")
            raise Refused(f"the laptop could not make the interview of this find ({type(e).__name__})") from None
        home, part = self.finds_dir / find["id"], self.finds_dir / (find["id"] + ".part")
        file = self.interviews_dir / f"{interview.id}.json"
        try:
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True, mode=0o700)
            for picture, data in zip(find["pictures"], pictures):
                _write(part / picture["name"], data)
            _write(part / "find.json", record.encode())
            if words is not None:
                self.interviews_dir.mkdir(parents=True, exist_ok=True)
                _write(file.with_suffix(".part"), words.encode())
                os.replace(file.with_suffix(".part"), file)
            if home.exists():
                shutil.rmtree(home)  # there, and not whole (_receive looked): this one takes its place
            os.replace(part, home)  # last: the find is whole or it is not there
        except OSError as e:
            shutil.rmtree(part, ignore_errors=True)
            with contextlib.suppress(OSError):
                file.with_suffix(".part").unlink()
            log.error("the find could not be kept: %s", e)
            raise Refused("the laptop could not write the find to its disk") from None
        # From here the find is kept, and the phone is told so whatever happens: a tag that cannot be made,
        # or a mission log that cannot be written, must not make the phone send it again, or lose it.
        tag, no_tag = None, None
        if where is not None:
            at = time.strftime("%H:%M:%S", time.gmtime(find["started"]))
            note = (
                f"Found with no connection at {at} UTC by the phone's clock. The tag marks where the robot stood. "
                f"Voice interview {interview.id}: {scene} {'answer' if scene == 1 else 'answers'}, ended: {find['reason']}. "
                f"{len(pictures)} {'picture' if len(pictures) == 1 else 'pictures'}: finds/{find['id']}."
            )
            try:
                tag = self.tag({"x": where[0], "y": where[1], "radius": NEAR_M, "note": note})
                if tag is None:
                    no_tag = "the panel made no tag"
                else:
                    tag = {"id": tag["id"], "name": tag["name"]}
            except Exception as e:  # noqa: BLE001 - the find is kept: say why it has no tag, and go on
                log.exception("the find is kept, but its tag could not be made")
                tag, no_tag = None, f"the tag could not be made: {type(e).__name__}: {e}"[:200]
        self.received += 1
        self.last = {"t": "received", "id": find["id"], "at": round(time.time(), 3)}
        try:
            self.emit("find.received", {
                "find_id": find["id"],
                "interview_id": interview.id if find["turns"] else None,
                "turns": len(find["turns"]),
                "scene_turns": scene,
                "chars": sum(len(turn["text"]) for turn in find["turns"]),  # how much was said, never what
                "pictures": len(pictures),
                "reason": find["reason"],
                "placed": where is not None,
                "no_place": why,
                "incident": tag["id"] if tag else None,
                "no_tag": no_tag,  # the place was known and there is no tag all the same: why
            })  # fmt: skip
        except Exception:  # noqa: BLE001
            log.exception("the find is kept, but the mission log did not take it")
        log.info("a find from the phone: %d turns, %d pictures, %s", len(find["turns"]), len(pictures), "on the map" if where else f"no place ({why})")
        return {"t": "received", "id": find["id"], "tag": tag["name"] if tag else None, "pictures": len(pictures), "turns": len(find["turns"])}

    def finds(self) -> list[dict]:
        """The finds on this laptop, newest first: what the page may show. No words."""
        out = []
        for path in sorted(self.finds_dir.glob("*/find.json")) if self.finds_dir.is_dir() else []:
            if _uuid(path.parent.name) is None:
                continue  # a find being written ("<id>.part"), or anything else that is not one
            try:
                find = json.loads(path.read_text())
                out.append({
                    "id": find["id"],
                    "started": find["started"],
                    "reason": find["reason"],
                    "interview": find.get("interview"),
                    "turns": len(find["turns"]),
                    "pictures": [p["name"] for p in find["pictures"]],
                    "on_map": find.get("on_map"),
                    "no_place": find.get("no_place"),
                })  # fmt: skip
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(out, key=lambda f: f["started"], reverse=True)

    def snapshot(self) -> dict:
        return {"listening": self.address, "received": self.received, "had": self.had, "refused": self.refused, "last": self.last}


def _write(path: Path, data: bytes) -> None:
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)


async def _say(writer: asyncio.StreamWriter, msg: dict) -> None:
    writer.write(json.dumps({"v": VERSION} | msg, separators=(",", ":")).encode() + b"\n")
    await asyncio.wait_for(writer.drain(), 10)


def mount(app: FastAPI, ctx, find: PhoneFind | None) -> None:
    """/api/finds and a find's pictures, behind ctx.guard; the listener goes into ctx's lifespan lists.
    Call this after create_app, as phonescan.mount is."""
    app.state.phone_find = find
    if find is not None:
        ctx.startup.append(find.start)
        ctx.shutdown.append(find.close)
        find.tag = lambda place: ctx.report_find(place)  # ctx's own at the time of the find, not at the time of mounting
        find.emit = lambda kind, data: ctx.emit(kind, data)

    def the_listener(request: Request) -> PhoneFind:
        ctx.guard(request)
        if find is None:
            raise HTTPException(404, "medbot was started with no --phone-find")
        return find

    @app.get("/api/finds")
    async def finds(request: Request) -> dict:
        """The finds the phone has sent: ids, counts and places, no words."""
        ctx.guard(request)
        return {"on": find is not None, "listener": find.snapshot() if find else None, "finds": find.finds() if find else []}

    @app.get("/api/finds/{find_id}/{name}")
    async def picture(request: Request, find_id: str, name: str) -> FileResponse:
        listener = the_listener(request)
        known = _uuid(find_id)
        if known is None or name not in {f"p{i + 1}.jpg" for i in range(MAX_PICTURES)}:
            raise HTTPException(404, "no such picture")
        path = listener.finds_dir / known / name
        if not path.is_file():
            raise HTTPException(404, "no such picture")
        return FileResponse(path, media_type="image/jpeg", headers=PRIVATE)
