"""Speech to text for the voice link: sound in as Ogg Opus, words out as they are heard.

One provider is here, Gradium (their streaming service, over one WebSocket
for each stream). It sits behind two small classes, so another one (a local
model for the case with no connection, or the hub's `voice` capability of
docs/ARCHITECTURE.md) can take its place: give `open(language)`, and a
session with `send`, `events` and `close`.

Gradium is a cloud service: the sound of both people leaves this laptop, and
the laptop needs the internet next to the robot's wifi. Its terms (3.4)
restrict emergency healthcare and emergency services: staged role-play only.

The key is never written to a log, an answer or an error: only "set" or "not set".
"""

from __future__ import annotations

import asyncio
import base64
import getpass
import json
import logging
import os
import subprocess
import sys
from typing import AsyncIterator

import websockets

log = logging.getLogger("medbot.voice")

GRADIUM = "wss://api.gradium.ai/api/speech/asr"
KEY_ENV = "GRADIUM_API_KEY"
KEYCHAIN_ITEM = "gradium-api-key"  # macOS: security add-generic-password -s gradium-api-key -a "$USER" -w
OPEN_S = 10.0


class Refused(Exception):
    """The service will not transcribe now. The words are for the operator, and never hold the key."""


def closed_with(e: websockets.ConnectionClosed) -> str:
    """Why the service closed a stream, in its own words when it gave any."""
    return (e.rcvd.reason or str(e.rcvd.code)) if e.rcvd else "with no reason"


def find_key(env: str = KEY_ENV, item: str = KEYCHAIN_ITEM) -> str | None:
    """A service's key: from the environment, then from the macOS keychain. None when there is none.
    With no arguments, Gradium's. The same search finds the key of the model that talks (dialogue.py)."""
    key = os.environ.get(env, "").strip()
    if key:
        return key
    if sys.platform != "darwin":
        return None
    try:
        found = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", item, "-a", getpass.getuser(), "-w"],
            capture_output=True, text=True, timeout=5,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return found.stdout.strip() or None if found.returncode == 0 else None


class GradiumSession:
    """One stream of sound to Gradium. What comes back, from events():

    ("word", text, start_s)   a word, and where in the stream it starts
    ("end", stop_s)           where the last word ends
    ("heard", total_s)        how much of the stream has been listened to so far; one for each 80 ms
    """

    def __init__(self, ws) -> None:
        self._ws = ws

    async def send(self, ogg: bytes) -> None:
        try:
            await self._ws.send(json.dumps({"type": "audio", "audio": base64.b64encode(ogg).decode("ascii")}))
        except websockets.ConnectionClosed as e:
            raise Refused(f"the service closed the stream: {closed_with(e)}") from None

    async def events(self) -> AsyncIterator[tuple]:
        try:
            async for raw in self._ws:
                try:
                    m = json.loads(raw)
                    kind = m.get("type")
                    if kind == "text":
                        yield ("word", str(m["text"]), float(m.get("start_s", 0.0)))
                    elif kind == "end_text":
                        yield ("end", float(m["stop_s"]))
                    elif kind == "step":
                        yield ("heard", float(m["total_duration_s"]))
                    elif kind == "error":
                        raise Refused(str(m.get("message") or "the service reported an error")[:200])
                    elif kind == "end_of_stream":
                        return
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue  # a message this code does not know: the stream goes on
        except websockets.ConnectionClosed as e:
            # e.g. 1008 "Session produced no output for 120 seconds", or the session's longest time
            raise Refused(f"the service closed the stream: {closed_with(e)}") from None

    async def close(self) -> None:
        try:
            await self._ws.send(json.dumps({"type": "end_of_stream"}))
        except websockets.ConnectionClosed:
            pass
        await self._ws.close()


class Gradium:
    name = "gradium"

    def __init__(self, key: str) -> None:
        self._key = key

    async def open(self, language: str) -> GradiumSession:
        """A new stream. Raises Refused with a sentence for the operator."""
        try:
            ws = await websockets.connect(GRADIUM, additional_headers={"x-api-key": self._key}, open_timeout=OPEN_S, max_size=1 << 20)
        except websockets.InvalidStatus as e:
            status = e.response.status_code
            raise Refused("Gradium refused the key" if status in (401, 403) else f"Gradium answered {status}") from None
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            raise Refused(f"Gradium cannot be reached ({type(e).__name__}): is this laptop on the internet?") from None
        try:
            # json_config goes as a string of JSON, as Gradium's own client sends it.
            await ws.send(json.dumps({"type": "setup", "model_name": "default", "input_format": "opus", "json_config": json.dumps({"language": language})}))
            first = json.loads(await asyncio.wait_for(ws.recv(), OPEN_S))
        except (asyncio.TimeoutError, websockets.ConnectionClosed, ValueError) as e:
            await ws.close()
            raise Refused(f"Gradium did not start the stream ({type(e).__name__})") from None
        if first.get("type") != "ready":
            await ws.close()
            raise Refused(str(first.get("message") or "Gradium did not start the stream")[:200])
        return GradiumSession(ws)


def make_provider():
    """The provider this laptop can use, or None with no key. Called when the first interview starts, not before:
    a medbot that never transcribes never reads the keychain. Tests put their own in its place."""
    key = find_key()
    log.info("Gradium key: %s", "set" if key else "not set")
    return Gradium(key) if key else None
