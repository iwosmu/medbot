"""The interview: what is said on the voice link, as text, while it is said and in a file after.

Two listeners, one for each sound path. Each reads the path's Opus packets
from this laptop's MediaMTX (rtsp.py), wraps them as Ogg (ogg.py) and sends
them to the speech-to-text service (stt.py); the words that come back are
put together into turns. Nothing passes through the browser, so the text is
the same whichever page, or phone, is on the line.

Who spoke is told by the sound path alone, with the names of
docs/ARCHITECTURE.md: "scene" is the phone on the robot (the person), and
"medic" is the operator's page. With a loudspeaker on the phone, its
microphone also hears the operator: those words then come up as the
person's too. Not solved here; the times are kept so it can be.

A third channel, "robot", is what the robot itself said when it talks with
the person (robot.py). Those words are not heard: they are the text the
voice was made from, put in when its sound went out. While that sound goes
out the phone's path is not listened to, so the robot does not hear itself.

The text is a person's words about their own state. It goes into one file
in the mission folder, readable by this user only, and never into the
mission log: the log gets the interview's id and how many turns it has.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import stt
from .ogg import RATE, OggOpus, samples
from .rtsp import Lost, NotThere, opus_packets

log = logging.getLogger("medbot.voice")

SCENE, MEDIC, ROBOT = "scene", "medic", "robot"
ASKS = (MEDIC, ROBOT)  # whose turns are the questions, in the file assess/ reads
PATHS = {SCENE: "phone-mic", MEDIC: "phone-speaker"}
RTSP = "rtsp://127.0.0.1:8554"  # medbot's own MediaMTX, see mediamtx.yml
SCHEMA = "medbot.interview/1"
LANGUAGES = ("en", "fr", "de", "es", "pt", "any")  # what Gradium's speech to text takes; "any": it finds out itself
LANGUAGE_ENV = "MEDBOT_VOICE_LANGUAGE"

GAP_S = 2.0  # a turn is whole when this much of the stream has been heard after its last word with no new one
PACKETS_A_MESSAGE = 4  # 4 packets of 20 ms: the service's own step, 80 ms
TICK_S = 0.08  # with no packet for this long, the stream is filled with silence up to now, less LATE_S
LATE_S = 0.25  # how far behind the clock the filling stays: a packet that is a little late must find its place free
SILENCE = b"\xfc\xff\xfe"  # one Opus packet: 20 ms of silence, the very bytes a browser sends for a muted microphone
SILENCE_SAMPLES = 960
JUMP_S = 30.0  # a packet this far ahead of the stream is not a pause: it is another sender's clock
LONGEST_WORD_S = 1.0  # a word that the service says lasted longer began this long before its end (see Interview.spoke_until)
RETRY_S = 1.0  # how soon a path that nobody sends on is asked again
REFUSED_S = 10.0  # how soon the service is asked again after it refused
IDLE_S = 60.0  # no sound from the operator's page and no card asking for the text for this long: the interview ends by itself
IDLE_LOOK_S = 5.0  # how often that is looked at


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(at * 1000) % 1000:03d}Z"


class Interview:
    """The turns of one interview, in the order they were spoken."""

    def __init__(self, started: float, language: str, provider: str) -> None:
        self.started = started
        self.ended: float | None = None
        self.id = "iv_" + datetime.fromtimestamp(started, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.language = language
        self.provider = provider
        self.turns: list[dict] = []
        self._open: dict[str, dict] = {}  # the turn each channel is in the middle of
        self._made = 0

    def word(self, channel: str, text: str, at: float) -> None:
        """One more word on a channel, spoken at 'at' by this laptop's clock. The text is kept as the service gave it."""
        text = text.strip()
        if not text:
            return
        turn = self._open.get(channel)
        if turn is None:
            self._made += 1
            turn = {"id": f"t_{self._made}", "channel": channel, "text": text, "started": at, "ended": at, "final": False, "words": 1}
            self._open[channel] = turn
            self.turns.append(turn)
            self.turns.sort(key=lambda t: t["started"])  # across the two channels, by when it was said
        else:
            turn["text"] += " " + text
            turn["ended"] = max(turn["ended"], at)
            turn["words"] += 1

    def spoke_until(self, channel: str, at: float) -> None:
        """The channel's last word ended at 'at'.

        The service gives the first word of a stream second 0 as its start, however long the silence before it
        was (seen with Gradium, 2026-11-28: "yes," at 0.0 and the next word at 9.04). A turn that began with
        such a word would be placed before everything the other person said meanwhile. A word's end is right,
        so a first word that seems to have lasted too long is taken to have begun a second before its end.
        """
        turn = self._open.get(channel)
        if turn is None:
            return
        if turn["words"] == 1 and at - turn["started"] > LONGEST_WORD_S:
            turn["started"] = at - LONGEST_WORD_S
            self.turns.sort(key=lambda t: t["started"])
        turn["ended"] = max(turn["ended"], at)

    def close(self, channel: str, at: float | None = None) -> dict | None:
        """The channel's turn is whole (and ended at 'at', when given). Returns it, or None when the channel was in no turn."""
        turn = self._open.pop(channel, None)
        if turn is not None:
            turn["final"] = True
            if at is not None:
                turn["ended"] = max(turn["ended"], at)
        return turn

    def speaking(self, channel: str) -> bool:
        """Is the channel in the middle of a turn?"""
        return channel in self._open

    def pairs(self) -> tuple[str, list[dict], list[str]]:
        """The whole turns as assess/ reads an interview: (text, question and answer pairs, questions with no answer).

        A question is what the operator or the robot said until the person spoke; its answer
        is what the person said until one of them spoke again. What the person
        said before any question is the text. A question nobody answered is in
        no pair: an empty answer would say "the person did not answer", and all
        this code knows is that no answer was heard (issue #19: silence is unknown).
        """
        before: list[str] = []
        pairs: list[dict] = []
        question: list[str] = []
        answer: list[str] = []
        for turn in self.turns:
            if not turn["final"]:
                continue
            if turn["channel"] in ASKS:
                if answer:
                    pairs.append({"question": " ".join(question), "answer": " ".join(answer)})
                    question, answer = [], []
                question.append(turn["text"])
            elif question:
                answer.append(turn["text"])
            else:
                before.append(turn["text"])
        unanswered = []
        if question and answer:
            pairs.append({"question": " ".join(question), "answer": " ".join(answer)})
        elif question:
            unanswered.append(" ".join(question))
        text = "Said by the person before any question: " + " ".join(before) if before else ""
        return text, pairs, unanswered

    def as_file(self) -> dict:
        text, pairs, unanswered = self.pairs()
        return {
            "schema": SCHEMA,
            "id": self.id,
            "started": iso(self.started),
            "ended": iso(self.ended) if self.ended is not None else None,
            "language": self.language,
            "provider": self.provider,
            "note": "Made by speech to text: it can mishear. Who spoke is told by the sound path alone: "
            "scene is the phone on the robot, medic is the operator's page. robot is what the robot's own "
            "automatic voice said: that is its text, not something heard.",
            # These two keys are what assess/ reads (assess/src/assess/transcript.py).
            "text": text,
            "qa": pairs,
            "unanswered": unanswered,
            "turns": [
                {"id": t["id"], "channel": t["channel"], "started": iso(t["started"]), "ended": iso(t["ended"]), "text": t["text"]}
                for t in self.turns
                if t["final"]
            ],
        }


class Transcripts:
    """Starts and ends interviews, and says what the current one holds. One for each app."""

    def __init__(self, folder: Path, emit: Callable[[str, dict], None], *, now: Callable[[], float] = time.time, rtsp: str | None = None) -> None:
        self.folder = Path(folder)
        self._emit = emit
        self._now = now
        self._rtsp = rtsp or RTSP
        language = os.environ.get(LANGUAGE_ENV, "en").strip().lower()
        self.language = language if language in LANGUAGES else "en"
        self.on = False
        self.problem: str | None = None  # one sentence for the operator when there is no transcript
        self.states = {SCENE: "off", MEDIC: "off"}  # off, waiting (nobody sends), listening, refused
        self.interview: Interview | None = None
        self.file: Path | None = None
        self._provider = None
        self._tasks: list[asyncio.Task] = []
        self._operator_at = 0.0
        self.medic_at = 0.0  # when the operator's page last sent sound that was not silence: the medic is talking
        self.scene_deaf: Callable[[float], bool] = lambda at: False  # robot.py: the phone hears the robot's own voice now
        self._lock = asyncio.Lock()

    # --- start and end --------------------------------------------------------------

    async def start(self) -> None:
        async with self._lock:
            if self.on:
                return
            self.problem = None
            if self._provider is None:
                # Here, and not when medbot starts: a medbot that never transcribes never reads the keychain.
                self._provider = await asyncio.to_thread(stt.make_provider)
            if self._provider is None:
                self.problem = "No transcript: this laptop has no Gradium key."
                return
            self.interview = Interview(self._now(), self.language, self._provider.name)
            self.file = None
            self.on = True
            self.states = {SCENE: "waiting", MEDIC: "waiting"}
            self._operator_at = self._now()
            self.medic_at = 0.0
            self._emit("voice.interview_started", {"interview_id": self.interview.id, "language": self.language, "provider": self._provider.name})
            self._tasks = [asyncio.create_task(self._listen(channel)) for channel in (SCENE, MEDIC)]
            self._tasks.append(asyncio.create_task(self._end_when_idle()))

    async def stop(self) -> None:
        async with self._lock:
            if not self.on:
                return
            self.on = False
            me = asyncio.current_task()
            tasks, self._tasks = [t for t in self._tasks if t is not me], []
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            interview = self.interview
            for channel in (SCENE, MEDIC):
                interview.close(channel)
                self.states[channel] = "off"
            interview.close(ROBOT)
            interview.ended = self._now()
            self.save()
            turns = [t for t in interview.turns if t["final"]]
            self._emit("voice.interview_saved", {
                "interview_id": interview.id,
                "turns": len(turns),
                "scene_turns": sum(t["channel"] == SCENE for t in turns),
                "medic_turns": sum(t["channel"] == MEDIC for t in turns),
                "robot_turns": sum(t["channel"] == ROBOT for t in turns),
                "chars": sum(len(t["text"]) for t in turns),  # how much was said, never what
                "seconds": round(interview.ended - interview.started),
                "saved": self.file is not None,
            })  # fmt: skip

    def save(self) -> None:
        """Write the interview's whole turns to its file. An interview with none leaves no file."""
        interview = self.interview
        if interview is None or not any(t["final"] for t in interview.turns):
            return
        path = self.folder / f"{interview.id}.json"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part")
            with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump(interview.as_file(), f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(part, path)  # the file is whole or it is the one from before, never half
            self.file = path
        except OSError as e:
            log.warning("the interview could not be saved: %s", type(e).__name__)
            self.problem = "The interview could not be saved to the mission folder."

    # --- one sound path ---------------------------------------------------------------

    async def _listen(self, channel: str) -> None:
        """Send one path's sound to the service for as long as the interview is on. A path that nobody sends on is
        asked again; a new sender (a take-over, the phone coming back) gets a new stream.

        The stream that goes to the service runs with the clock. A sender that is silent sends few packets or
        none (a muted microphone, a page that is not held to talk), and the service counts only the sound it
        gets: left alone, its seconds would fall behind the clock, the last words before a silence would wait
        in it, and the two channels' turns would come out in the wrong order. So every hole is filled with
        packets of silence: up to a packet's own time when one comes, and up to now when none comes.
        """
        url = f"{self._rtsp}/{PATHS[channel]}"
        while True:
            self.states[channel] = "waiting"
            session = reader = None
            arrived: asyncio.Queue = asyncio.Queue(maxsize=1000)
            pump = asyncio.create_task(self._pump(url, arrived))
            wait = RETRY_S
            try:
                ogg = OggOpus(serial=secrets.randbits(32))
                pending, pages = b"", 0
                first, began, sent = 0, 0.0, 0  # the first packet's own time; the clock then; samples sent since
                while True:
                    try:
                        item = await asyncio.wait_for(arrived.get(), TICK_S)
                    except asyncio.TimeoutError:
                        item = None
                    if isinstance(item, Exception):
                        raise item
                    now = self._now()
                    if item is None:
                        if session is None:
                            continue
                        position = int((now - began - LATE_S) * RATE)
                    else:
                        timestamp, packet = item
                        if session is None:  # the first packet: only now is a stream opened, and paid for
                            session = await self._provider.open(self.language)
                            first, began, pending = timestamp, now, ogg.head()  # 'now': when the packet came, not when the stream was open
                            reader = asyncio.create_task(self._read(channel, session, began))
                            self.states[channel] = "listening"
                            log.info("speech to text, %s: a stream is open", channel)
                            if self.problem and self.problem.startswith("No transcript"):
                                self.problem = None
                        if channel == MEDIC:
                            self._operator_at = now
                            if len(packet) > len(SILENCE):  # a muted microphone sends packets of silence, an open one sends sound
                                self.medic_at = now
                        position = (timestamp - first) & 0xFFFFFFFF
                        if position - sent > JUMP_S * RATE:
                            raise Lost("the packets' clock jumped")
                        if channel == SCENE and self.scene_deaf(now):
                            # The robot's own voice, come back through the phone's microphone: silence takes its place.
                            position += samples(packet)
                            packet = None
                    while position - sent >= SILENCE_SAMPLES:
                        sent += SILENCE_SAMPLES
                        pending += ogg.page(SILENCE, sent)
                        pages += 1
                    if item is not None and packet is not None:
                        sent += samples(packet)
                        pending += ogg.page(packet, sent)
                        pages += 1
                    if pending and (pages >= PACKETS_A_MESSAGE or item is None):
                        if reader.done():  # the service ended the stream (its longest time, or an error): a new one
                            reader.result()
                            break
                        await session.send(pending)
                        pending, pages = b"", 0
            except (NotThere, Lost):
                pass
            except stt.Refused as e:
                self.states[channel] = "refused"
                self.problem = f"No transcript: {e}."
                log.warning("speech to text, %s: %s", channel, e)
                wait = REFUSED_S
            finally:
                pump.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await pump
                if reader is not None:
                    reader.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await reader
                if session is not None:
                    with contextlib.suppress(Exception):
                        await session.close()
                if self.interview.close(channel):  # the stream is over: so is the turn it was in
                    self.save()
            await asyncio.sleep(wait)

    @staticmethod
    async def _pump(url: str, arrived: asyncio.Queue) -> None:
        """The path's packets into a queue, and at the end the reason they stopped."""
        try:
            async for _, timestamp, packet in opus_packets(url):
                await arrived.put((timestamp, packet))
        except (NotThere, Lost) as e:
            await arrived.put(e)

    async def _read(self, channel: str, session, began: float) -> None:
        """Put the words of one stream into turns. 'began': this laptop's clock when the stream's sound began."""
        interview = self.interview
        last = None  # where in the stream the last word ended
        async for event in session.events():
            if event[0] == "word":
                interview.word(channel, event[1], began + event[2])
                last = event[2]
            elif event[0] == "end":
                last = event[1]
                interview.spoke_until(channel, began + event[1])
            elif event[0] == "heard" and last is not None and event[1] - last >= GAP_S:
                last = None
                if interview.close(channel):
                    self.save()

    def asked(self) -> None:
        """A card asked for the text: an operator is there, also one who only listens (no microphone, or a second page)."""
        self._operator_at = self._now()

    async def _end_when_idle(self) -> None:
        """The interview is the operator's: when nothing has come from them for a while, neither sound nor a card
        asking for the text (the page was closed without End, the laptop slept), it ends, and the service is no
        longer paid to listen to the phone."""
        while True:
            await asyncio.sleep(IDLE_LOOK_S)
            if self._now() - self._operator_at > IDLE_S:
                log.info("no operator for %d s: the interview ends", IDLE_S)
                asyncio.create_task(self.stop())
                return

    # --- for the page ------------------------------------------------------------------

    def snapshot(self) -> dict:
        interview = self.interview
        return {
            "on": self.on,
            "problem": self.problem,
            "language": self.language,
            "channels": dict(self.states),
            "id": interview.id if interview else None,
            "file": self.file.name if self.file else None,
            "turns": [{"id": t["id"], "channel": t["channel"], "text": t["text"], "final": t["final"], "started": round(t["started"], 3)} for t in interview.turns] if interview else [],
        }
