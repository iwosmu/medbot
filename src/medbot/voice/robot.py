"""The robot talks with the person by itself, when the medic has stopped talking and there is still a connection.

The operator hands the conversation over with a switch on the card. From
then on, whenever the medic has been silent for a while, this laptop asks
the person the interview's questions in the robot's own voice and answers
what they say:

    the person's words   speech to text (interview.py, stt.py), as before
    what to say next     dialogue.py: Gemini, or the fixed list
    the voice            text to speech (tts.py), onto a sound path of its own

The voice has its own sound path, "phone-robot", which this laptop sends on
and the phone plays beside the operator's. So the operator's line stays
theirs: **the moment the medic's sound comes, the robot stops in the middle
of its word**, and it stays silent until the medic has been silent again
for TAKE_OVER_S.

What the robot says goes into the interview as its own channel, "robot",
from the text itself: each word when its sound goes out, so a line that was
cut off is written as far as it was said.

The phone's microphone hears the phone's loudspeaker. Left alone, the robot
would hear itself, take it for the person, and answer. So while the robot's
sound goes out, and ECHO_S after, the phone's sound is not listened to
(Transcripts.scene_deaf): the person cannot speak over the robot. The
lines are short for that reason.

It ends by itself: when nobody answers three prompts in a row (which is
written down as no answer heard, never as "no"), a minute after its last
question was answered, after LONGEST_S, after MOST_LINES, when its voice
fails VOICE_FAILS times in a row, with the interview, and on an error of
its own (the operator is told, and can start it again). Nothing here
imports medbot.drive or medbot.lite3, and the model has no tools: a
conversation never moves the robot.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections import deque
from typing import AsyncIterator, Callable

from . import dialogue, tts
from .interview import CUT, RATE, ROBOT, RTSP, SCENE, SILENCE, SILENCE_SAMPLES, Transcripts
from .ogg import samples
from .rtsp import Lost, NotThere, Publisher
from .stt import Refused

log = logging.getLogger("medbot.voice")

PATH = "phone-robot"
# The same voice a second time, for a listener behind a slow or bursty link (the phone on the robot, over a relay): each
# line goes out as soon as the voice has made it, not at its own pace, so the listener holds the line and plays it evenly
# whatever the link does next. PATH keeps the sound's own pace: the operator's page and the recorder play as it comes.
AHEAD = "phone-robot-ahead"
FLUSH_SAMPLES = 10 * RATE  # a line was cut: the clock of AHEAD jumps by this, and the listener drops what it still holds
AHEAD_BURST, AHEAD_GAP_S = 25, 0.05  # on AHEAD: half a second of sound, then this pause; ten times the sound's own pace
LOOK_S = 0.1  # how often the conversation looks at what to do next
PACKET_S = 0.02
READY_S = 3.5  # the path is up this long before the first word: a phone that waits for it asks again every 3 s
TAKE_OVER_S = 8.0  # the medic silent for this long: the robot may speak
MEDIC_NOW_S = 0.3  # the medic's sound came within this: the medic is talking now
ECHO_S = 0.45  # after the robot's last word the phone's microphone is still not listened to: the way there and back, and the room
WORD_END_S = 0.1  # the voice's last word may ring this long after the voice says it ended
ANSWER_S = 15.0  # no word from anybody for this long after a question: it is asked again
NUDGES = 2  # that many times; then the robot stops
AFTER_S = 60.0  # this long with nothing said after the robot's last question was answered: it stops
LONGEST_S = 600.0
MOST_LINES = 40
VOICE_FAILS = 3  # the voice failed this many times in a row: the robot stops
RETRY_S = 1.0  # how soon a sound path that is not there is asked for again; down for longer in the middle of a line, and the line is over
REFUSED_S = 5.0

ENDED = {  # why the robot stopped by itself, as a sentence for the operator
    "no_answer": "Cerber stopped asking: the person did not answer three times.",
    "finished": "Cerber has asked its questions and is silent now.",
    "longest_time": f"Cerber stopped: it has talked for {LONGEST_S / 60:g} minutes.",
    "most_lines": f"Cerber stopped: it has said {MOST_LINES} lines.",
    "no_voice": "Cerber stopped: its voice does not work.",
    "error": "Cerber stopped: something went wrong in its conversation. It can be started again.",
}


class NotBegun(Exception):
    """The person began to speak while the voice was getting ready: the line is not begun."""


async def when_clear(sound: AsyncIterator[tuple], clear: Callable[[], bool]) -> AsyncIterator[tuple]:
    """What tts gives for a line, held back until its first sound is in hand. Then 'clear()' is asked, once: when
    it says no, NotBegun is raised and nothing of the line has come out, no sound and no word.

    The voice takes a second or two to start (its WebSocket, the service's first packet). Somebody who began to
    speak in that time would be spoken over, and not heard: while the robot's sound goes out the phone is not
    listened to.
    """
    held: list[tuple] | None = []
    async with contextlib.aclosing(sound):
        async for event in sound:
            if held is None:
                yield event
                continue
            held.append(event)
            if event[0] == "sound":
                if not clear():
                    raise NotBegun()
                for one in held:
                    yield one
                held = None
        for one in held or []:  # a voice that gave no sound at all: its words, as they are
            yield one


class Mouth:
    """The robot's sound path. While it is open a packet goes out every 20 ms: the line being said, or silence,
    so that who listens has a stream that never stops."""

    def __init__(self, url: str, now: Callable[[], float] = time.time, ahead: str | None = None) -> None:
        self._url = url
        self._ahead_url = ahead  # the second path (AHEAD), or None for the one path only
        self._now = now
        self._early: deque[bytes] = deque()  # the line in hand, for the second path: not yet sent there
        self._cut = False  # a line was cut: the second path's listener is told to drop what it holds
        self._early_task: asyncio.Task | None = None
        self.up_at: float | None = None  # since when the path is up
        self.deaf_until = 0.0  # the phone's microphone hears this mouth until then
        self._packets: deque[bytes] = deque()
        self._played = 0  # samples of the line in hand that have gone out
        self._speech_end = math.inf  # where in the line its last word ends, in samples, once the voice has said so
        self._task: asyncio.Task | None = None

    def open(self) -> None:
        self._task = asyncio.create_task(self._run())
        if self._ahead_url:
            self._early_task = asyncio.create_task(self._run_ahead())

    async def close(self) -> None:
        task, self._task = self._task, None
        early, self._early_task = self._early_task, None
        for one in (task, early):
            if one is not None:
                one.cancel()
        await asyncio.gather(*(one for one in (task, early) if one is not None), return_exceptions=True)
        self._packets.clear()
        self._early.clear()
        self.up_at = None

    async def _run_ahead(self) -> None:
        """The second path. A line's packets go out as soon as the voice has made them, AHEAD_BURST at a time: the
        listener holds the line and plays it at its own pace. Between lines silence goes out, to keep the path open;
        the phone does not play it. After a line that was cut the clock jumps (FLUSH_SAMPLES): the listener drops
        what it holds, as the first path stops in the middle of the word."""
        while True:
            try:
                out = await Publisher.open(self._ahead_url)
            except (NotThere, Lost) as e:
                log.debug("the robot's early sound path: %s", e)
                self._early.clear()  # nobody holds a line that never went out: it is not sent late
                await asyncio.sleep(RETRY_S)
                continue
            self._early.clear()
            self._cut = False
            try:
                while True:
                    if self._cut:
                        self._cut = False
                        out.skip(FLUSH_SAMPLES)
                    if self._early:
                        for _ in range(min(len(self._early), AHEAD_BURST)):
                            packet = self._early.popleft()
                            out.send(packet, samples(packet) or SILENCE_SAMPLES)
                        await asyncio.sleep(AHEAD_GAP_S)
                    else:
                        out.send(SILENCE, SILENCE_SAMPLES)
                        await asyncio.sleep(PACKET_S)
            except Lost as e:
                log.info("the robot's early sound path was lost: %s", e)
            finally:
                await out.close()
            await asyncio.sleep(RETRY_S)

    async def _run(self) -> None:
        while True:
            try:
                out = await Publisher.open(self._url)
            except (NotThere, Lost) as e:  # Lost: an answer that is not RTSP. Whatever is there may be MediaMTX a moment later
                log.debug("the robot's sound path: %s", e)
                await asyncio.sleep(RETRY_S)
                continue
            self.up_at = self._now()
            due = time.monotonic()
            try:
                while True:
                    if self._packets:
                        packet = self._packets.popleft()
                        size = samples(packet) or SILENCE_SAMPLES
                        self._played += size
                        if self._played <= self._speech_end:  # the silence the voice puts after its last word has no echo
                            self.deaf_until = self._now() + size / RATE + ECHO_S
                    else:
                        packet, size = SILENCE, SILENCE_SAMPLES
                    out.send(packet, size)
                    due += size / RATE
                    wait = due - time.monotonic()
                    if wait < -0.5:  # far behind (the laptop slept): go on from now, not with a burst
                        due, wait = time.monotonic(), 0.0
                    await asyncio.sleep(max(wait, 0.0))
            except Lost as e:
                log.info("the robot's sound path was lost: %s", e)
            finally:
                self.up_at = None
                await out.close()
            await asyncio.sleep(RETRY_S)

    async def say(self, sound: AsyncIterator[tuple], heard: Callable[[str], None], stop: Callable[[], bool]) -> bool:
        """Play one line: 'sound' is what tts gives for it. 'heard(text)' is called with each word when its sound
        goes out. When 'stop()' says so, the line ends there and then; so it does when the path has been down
        for longer than RETRY_S (the sound server is gone: nobody hears the rest, and whoever waits for the line
        must not wait for ever). True when the line was played whole.
        Raises Refused when the voice fails; what was played until then was played."""
        self._packets.clear()
        self._early.clear()
        self._played = 0
        self._speech_end = math.inf
        whole = False
        words: deque[tuple[float, str]] = deque()
        down: float | None = None  # since when the path has been down

        async def fill() -> None:
            last = None
            async for event in sound:
                if event[0] == "sound":
                    self._packets.extend(event[1])
                    if self._early_task is not None:
                        self._early.extend(event[1])
                elif event[0] == "word":
                    words.append((event[2], event[1]))
                    # A word with no end (tts.py gives 0.0 for a time the service did not send): where the speech
                    # ends is not known, and the phone is then not listened to for the whole of the line's sound.
                    last = event[3] if event[3] > 0 else None
            if last is not None:
                self._speech_end = (last + WORD_END_S) * RATE

        filler = asyncio.create_task(fill())
        try:
            while True:
                if stop() or self._task is None:
                    return False
                if self.up_at is not None:
                    down = None
                else:
                    down = time.monotonic() if down is None else down
                    if time.monotonic() - down > RETRY_S:
                        return False
                while words and words[0][0] <= self._played / RATE:
                    heard(words.popleft()[1])
                if filler.done() and not self._packets:
                    filler.result()  # Refused, when the voice failed
                    while words:
                        heard(words.popleft()[1])
                    whole = True
                    return True
                await asyncio.sleep(PACKET_S)
        finally:
            self._packets.clear()
            if not whole and self._early_task is not None:  # cut, or the voice failed: the early listener holds more than was said
                self._early.clear()
                self._cut = True
            if not filler.done():
                filler.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await filler
            with contextlib.suppress(Exception):
                await sound.aclose()


class Robot:
    """The robot's side of the conversation. One for each app, beside its Transcripts."""

    def __init__(self, transcripts: Transcripts, emit: Callable[[str, dict], None], *, now: Callable[[], float] = time.time, rtsp: str | None = None) -> None:
        self._t = transcripts
        self._emit = emit
        self._now = now
        self._mouth = Mouth(f"{rtsp or RTSP}/{PATH}", now, ahead=f"{rtsp or RTSP}/{AHEAD}")
        self.on = False
        self.state = "off"  # off, starting, no phone, waits (for the medic to be silent), listens, thinks, speaks
        self.in_s: int | None = None  # with "waits": the seconds until the robot may speak
        self.problem: str | None = None  # one sentence for the operator
        self.ended: str | None = None  # why it stopped by itself, from ENDED
        self.wants_medic = False
        self._voice = None
        self._dialogue = None
        self._for: str | None = None  # the interview the numbers below are about
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._opened = self._finished = False
        self._lines = self._chars = self._unanswered = self._voice_failed = 0
        self._began = self._quiet_since = 0.0
        self._said_at = 0.0  # when the robot's last line began to go out: what the person said until then is no answer to it
        transcripts.scene_deaf = lambda at: at < self._mouth.deaf_until

    # --- on and off -------------------------------------------------------------------

    async def start(self) -> None:
        """The operator hands the conversation over. Starts an interview when none is on."""
        async with self._lock:
            if self.on:
                return
            self.problem = self.ended = None
            t = self._t
            await t.start()
            if not t.on:
                self.problem = "Cerber cannot talk: there is no transcript to hear the person with."
                return
            if self._voice is None:
                self._voice = await asyncio.to_thread(tts.make_voice)
            if self._voice is None:
                self.problem = "Cerber cannot talk: this laptop has no Gradium key."
                return
            if self._for != t.interview.id:  # a new interview: the robot starts from its first line
                if self._dialogue is not None and hasattr(self._dialogue, "close"):
                    await self._dialogue.close()
                self._dialogue = await asyncio.to_thread(dialogue.make_dialogue, t.language)
                self._for = t.interview.id
                self._opened = self._finished = False
                self._lines = self._chars = self._unanswered = self._voice_failed = 0
                self._said_at = self._now()
            self._began = self._quiet_since = self._now()
            self.wants_medic = False
            self.on = True
            self.state = "starting"
            self._mouth.open()
            self._emit("voice.robot_started", {"interview_id": self._for, "dialogue": self._dialogue.name, "model": self._dialogue.model, "voice": self._voice.name})
            self._task = asyncio.create_task(self._run())

    async def stop(self, reason: str = "operator") -> None:
        async with self._lock:
            if not self.on:
                return
            task, self._task = self._task, None
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await self._finish(reason)

    async def _finish(self, reason: str) -> None:
        if not self.on:
            return
        interview = self._t.interview
        turn = interview.close(ROBOT, self._now()) if interview is not None else None
        if turn is not None:  # the line in hand ends here (the operator's switch): written as far as it was said
            turn["text"] += CUT
            self._t.save()
        self._emit("voice.robot_stopped", {
            "interview_id": self._for,
            "reason": reason,
            "lines": self._lines,
            "chars": self._chars,  # how much was said, never what
            "seconds": round(self._now() - self._began),
        })  # fmt: skip
        self.on = False
        self.state = "off"
        self.in_s = None
        self.wants_medic = False  # a robot that is off asks nobody to come
        self.ended = ENDED.get(reason)
        await self._mouth.close()

    # --- the conversation ---------------------------------------------------------------

    def _heard(self) -> int:
        """How many whole turns the person has said."""
        interview = self._t.interview
        return sum(1 for turn in interview.turns if turn["final"] and turn["channel"] == SCENE) if interview else 0

    def _answered(self) -> bool:
        """Has the person said something to the robot's last line? A whole turn of theirs that ended after that line
        began to go out.

        Not "one more whole turn than before the line": a turn is whole 2 s after its last word, and the words come
        from the service late. So what the person said just before a line was counted after it, and the robot
        answered it with the next line at once (seen with a person, 2026-11-28: the same question twice, 4 s
        apart). By its end and not by its start: in that conversation the stray turn ended 1.06 s before the line
        and every answer at least 2.3 s after it began, where the starts were only 0.22 s apart.
        """
        interview = self._t.interview
        return interview is not None and any(turn["final"] and turn["channel"] == SCENE and turn["ended"] > self._said_at for turn in interview.turns)

    async def _run(self) -> None:
        try:
            reason = await self._converse()
        except Exception as e:
            # Whatever it is, the robot must not stay "on" with nobody behind it. The log gets the kind of error and
            # the place in the code, and not its words: they can hold what was said.
            at = e.__traceback__
            while at is not None and at.tb_next is not None:
                at = at.tb_next
            where = f"{at.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{at.tb_lineno}" if at is not None else "?"
            log.error("the robot's conversation ended with an error: %s at %s", type(e).__name__, where)
            reason = "error"
        async with self._lock:  # stop() holds it while it ends this task: then this line is never reached
            self._task = None
            await self._finish(reason)

    async def _converse(self) -> str:
        """Talk until there is a reason to stop by itself. Returns the reason."""
        t, mouth = self._t, self._mouth
        while True:
            await asyncio.sleep(LOOK_S)
            now = self._now()
            interview = t.interview
            if not t.on or interview is None or interview.id != self._for:
                return "interview_ended"
            t.asked()  # the robot is in the conversation: the interview stays on with no operator at the card
            if now - self._began > LONGEST_S:
                return "longest_time"
            if self._lines >= MOST_LINES:
                return "most_lines"
            self.in_s = None
            if mouth.up_at is None or now - mouth.up_at < READY_S:
                self.state = "starting"
                continue
            if t.states[SCENE] != "listening":  # nobody could answer
                self.state = "no phone"
                self._quiet_since = now
                continue
            if now - t.medic_at < TAKE_OVER_S:  # the conversation is the medic's
                self.state = "waits"
                self.in_s = math.ceil(TAKE_OVER_S - (now - t.medic_at))
                self.wants_medic = False
                continue
            if interview.speaking(SCENE):  # the person is in the middle of saying something
                self.state = "listens"
                self._quiet_since = now
                continue
            heard = self._heard()
            silent = False
            if not self._opened:
                pass  # the first line needs no reason
            elif self._answered():
                self._unanswered = 0
            elif not self._finished and now - max(self._quiet_since, t.medic_at) >= ANSWER_S:
                if self._unanswered >= NUDGES:
                    return "no_answer"
                silent = True
            elif self._finished and now - max(self._quiet_since, t.medic_at) >= AFTER_S:
                return "finished"
            else:
                self.state = "listens"
                continue

            self.state = "thinks"
            # All of it: the fixed list reads its place from what the robot has said. The model is shown the last turns (dialogue.HISTORY).
            turns = [{"channel": turn["channel"], "text": turn["text"]} for turn in interview.turns if turn["final"]]
            if not self._opened:  # the line goes out behind the greeting: who words it must know the greeting is said
                turns.append({"channel": ROBOT, "text": dialogue.OPENING})
            line = await self._dialogue.next(turns, silent=silent)
            self.problem = getattr(self._dialogue, "problem", None)
            now = self._now()
            if now - t.medic_at < TAKE_OVER_S or interview.speaking(SCENE) or self._heard() != heard:
                continue  # somebody spoke while the line was made: it is not said, and the next look decides again
            text = line.say if self._opened else f"{dialogue.OPENING} {line.say}"
            self.state = "speaks"
            try:
                whole = await mouth.say(
                    when_clear(self._voice.speak(text, t.language), lambda: not interview.speaking(SCENE) and self._heard() == heard),
                    lambda word: interview.word(ROBOT, word, self._now()),
                    # The medic's sound, or the interview has ended under the line (its idle rule): nobody is to hear the rest.
                    lambda: self._now() - t.medic_at < MEDIC_NOW_S or not t.on or t.interview is not interview,
                )
            except NotBegun:
                continue  # somebody spoke while the voice got ready: nothing went out, and the next look decides again
            except Refused as e:
                log.warning("the robot's voice: %s", e)
                self.problem = f"Cerber's voice does not work: {e}."
                self._voice_failed += 1
                turn = interview.close(ROBOT, self._now())
                if turn is not None:  # the voice failed in the middle of the line: written as far as it was said
                    turn["text"] += CUT
                    self._said_at = turn["started"]
                    t.save()
                if self._voice_failed >= VOICE_FAILS:
                    return "no_voice"
                self.state = "starting"
                await asyncio.sleep(REFUSED_S)
                continue
            if whole and not interview.speaking(ROBOT):  # the voice gave the sound and no words: the line itself is written
                interview.word(ROBOT, text, self._now())
            turn = interview.close(ROBOT, self._now())
            if turn is not None:
                # Said in whole: the line as it was written, not as the voice spelled it back. Cut off: as far as it got.
                turn["text"] = text if whole else turn["text"] + CUT
                self._said_at = turn["started"]
                t.save()
            self._voice_failed = 0
            self._lines += 1
            self._chars += len(text)
            self._quiet_since = self._now()
            if silent:
                self._unanswered += 1
            if whole:
                self._opened = True
                self._finished = line.done
                if line.wants_medic and not self.wants_medic:
                    self.wants_medic = True
                    self._emit("voice.medic_wanted", {"interview_id": self._for})

    # --- for the page ------------------------------------------------------------------

    def snapshot(self) -> dict:
        return {
            "on": self.on,
            "state": self.state,
            "in_s": self.in_s,
            "problem": self.problem,
            "ended": self.ended,
            "wants_medic": self.wants_medic,
            "dialogue": self._dialogue.name if self.on and self._dialogue else None,
            "lines": self._lines,
        }
