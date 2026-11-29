"""Text to speech for the robot's own voice: a sentence in, Opus packets out as they are made.

One provider is here, Gradium, the service that also does the speech to
text (stt.py), with the same key. It answers with an Ogg Opus stream, in
packets of 20 ms, faster than they are to be played; the packets are taken
out as they are (ogg.py) and go onto a sound path with no decoder between.
Beside the sound come the words with their place in it, so the transcript
can show each word when it is really played.

Gradium is a cloud service: the robot's sentences leave this laptop. Its
terms (3.4) restrict emergency healthcare and emergency services: staged
role-play only. The key is never written to a log, an answer or an error.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from typing import AsyncIterator

import websockets

from .ogg import OggPackets
from .stt import OPEN_S, Refused, closed_with, find_key

log = logging.getLogger("medbot.voice")

GRADIUM = "wss://api.gradium.ai/api/speech/tts"
# Gradium's own voices, one for each language it speaks (docs.gradium.ai, flagship voices). "any" speaks English.
VOICES = {"en": "So1JQqkLvBzUhTIP", "fr": "0fvH6XAKvA748v2v", "de": "MxhgvuHuUER7qjmL", "es": "zQ07ICK7Zqh1EGIq", "pt": "PFqBlOXTW2ah2iBK"}
VOICE_ENV = "MEDBOT_VOICE_VOICE"  # another voice of Gradium's, by its id
QUIET_S = 15.0  # a stream that sends nothing for this long is taken for dead


class GradiumVoice:
    name = "gradium"

    def __init__(self, key: str) -> None:
        self._key = key

    async def speak(self, text: str, language: str) -> AsyncIterator[tuple]:
        """Say 'text'. What comes back, in the order the service makes it:

        ("sound", [Opus packets])       20 ms each, in order
        ("word", text, start_s, stop_s) a word or a few, and where in the sound they are

        Raises Refused with a sentence for the operator. Closing the generator early ends the stream.
        """
        voice = os.environ.get(VOICE_ENV, "").strip() or VOICES.get(language, VOICES["en"])
        try:
            ws = await websockets.connect(GRADIUM, additional_headers={"x-api-key": self._key}, open_timeout=OPEN_S, max_size=1 << 22)
        except websockets.InvalidStatus as e:
            status = e.response.status_code
            raise Refused("Gradium refused the key" if status in (401, 403) else f"Gradium answered {status}") from None
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            raise Refused(f"Gradium cannot be reached ({type(e).__name__}): is this laptop on the internet?") from None
        try:
            await ws.send(json.dumps({"type": "setup", "model_name": "default", "voice_id": voice, "output_format": "opus"}))
            first = json.loads(await asyncio.wait_for(ws.recv(), OPEN_S))
            if first.get("type") != "ready":
                raise Refused(str(first.get("message") or "Gradium did not start the voice")[:200])
            await ws.send(json.dumps({"type": "text", "text": text}))
            await ws.send(json.dumps({"type": "end_of_stream"}))
            ogg = OggPackets()
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), QUIET_S))
                kind = m.get("type")
                if kind == "audio":
                    packets = ogg.feed(base64.b64decode(m["audio"]))
                    if packets:
                        yield ("sound", packets)
                elif kind == "text":
                    yield ("word", str(m["text"]), float(m.get("start_s", 0.0)), float(m.get("stop_s", 0.0)))
                elif kind == "error":
                    raise Refused(str(m.get("message") or "the service reported an error")[:200])
                elif kind == "end_of_stream":
                    return
        except websockets.ConnectionClosed as e:  # before it said the sentence was whole: it is not
            raise Refused(f"the service closed the voice: {closed_with(e)}") from None
        except asyncio.TimeoutError:
            raise Refused("Gradium stopped in the middle of a sentence") from None
        except (ValueError, KeyError, TypeError, AttributeError):  # AttributeError: a message that is JSON and not an object
            raise Refused("Gradium sent something this code does not know") from None
        finally:
            await ws.close()


def make_voice():
    """The voice this laptop can use, or None with no key. Called when the robot is first told to talk."""
    key = find_key()
    return GradiumVoice(key) if key else None
