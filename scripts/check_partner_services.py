#!/usr/bin/env python3
"""Exercise the fleet's cloud providers with public venue data and synthetic speech."""

import asyncio
import io
import os
import re
import struct
import wave
from pathlib import Path
from urllib.parse import urlsplit

from starlette.config import Config

from medbot import fleet_partners as partners
from medbot.fleet_sites import SITES

SITE = SITES["cerber"]
PHRASE = "Open the venue calendar."
SETTINGS = (
    "TAVILY_API_KEY",
    "TAVILY_ALLOWED_DOMAINS",
    "GEMINI_API_KEY",
    "GRADIUM_API_KEY",
    "GRADIUM_VOICE_ID",
)


async def check_tavily():
    try:
        lookup = await partners.search_venue(
            SITE.location, public_pin=(SITE.latitude, SITE.longitude)
        )
    except partners.PartnerError as error:
        print(f"Tavily FAILED ({error.status_code}) — {error.detail}", flush=True)
        return [], False
    sources = lookup["sources"]
    schedule = lookup.get("schedule") or {}
    missing = lookup["unavailable_categories"]
    complete = (
        bool(sources)
        and not missing
        and schedule.get("status") in {"matched", "no_match"}
    )
    print(
        f"Tavily {'OK' if complete else 'PARTIAL'} — {len(sources)} references, "
        f"organizer date {lookup['calendar_date']} ({schedule.get('status', 'unavailable')}), "
        f"retrieved {lookup['retrieved_at']}",
        flush=True,
    )
    if missing:
        print("  Unavailable searches:", ", ".join(missing))
    for source in sources:
        link = urlsplit(source["url"])
        print(f"  {source['id']} {link.scheme}://{link.netloc}{link.path}", flush=True)
    return sources, complete


async def check_gemini(sources):
    observations = (
        []
        if sources
        else [
            "This software check used the registered campus pin. No venue lookup sources were returned."
        ]
    )
    try:
        handoff = await partners.logistics_brief(SITE.location, observations, sources)
    except partners.PartnerError as error:
        print(f"Gemini FAILED ({error.status_code}) — {error.detail}", flush=True)
        return False
    citations = ", ".join(handoff["source_ids"])
    basis = (
        "Tavily references"
        if sources
        else "check observation only, no Tavily references"
    )
    print(
        f"Gemini OK — {handoff['model']} produced a validated handoff citing {citations} ({basis}).",
        flush=True,
    )
    return True


async def check_gradium():
    try:
        audio = await partners.speak_drill(PHRASE)
    except partners.PartnerError as error:
        print(f"Gradium FAILED ({error.status_code}) — synthesis: {error.detail}", flush=True)
        return False
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (
                1,
                2,
                48000,
            ):
                print(
                    "Gradium PARTIAL — synthesized audio had an unexpected format.",
                    flush=True,
                )
                return False
            pcm = wav.readframes(wav.getnframes())
        # The gateway's synthesizer returns 48 kHz WAV and its recognizer accepts 24 kHz PCM.
        samples = struct.iter_unpack("<hh", pcm[: len(pcm) // 4 * 4])
        downsampled = b"".join(struct.pack("<h", (a + b) // 2) for a, b in samples)
        transcript = await partners.transcribe_drill(downsampled)
    except partners.PartnerError as error:
        print(f"Gradium PARTIAL ({error.status_code}) — synthesis succeeded; transcription: {error.detail}", flush=True)
        return False
    matches = re.findall(r"[a-z]+", transcript.casefold()) == re.findall(
        r"[a-z]+", PHRASE.casefold()
    )
    print(
        f"Gradium {'OK' if matches else 'PARTIAL'} — synthesized and transcribed {len(pcm) / 96000:.1f}s; "
        f"expected phrase {'matched' if matches else 'differed'}.",
        flush=True,
    )
    return matches


async def main():
    env = Path(__file__).resolve().parents[1] / ".env"
    config = Config(env if env.is_file() else None, environ=os.environ)
    for name in SETTINGS:
        value = config(name, default="")
        if value:
            os.environ[name] = value
    print(
        f"Checking {SITE.location} with public sources and synthetic audio…", flush=True
    )
    (sources, venue_ok), speech_ok = await asyncio.gather(
        check_tavily(), check_gradium()
    )
    handoff_ok = await check_gemini(sources)
    return 0 if venue_ok and speech_ok and handoff_ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
