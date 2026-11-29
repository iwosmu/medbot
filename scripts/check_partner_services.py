#!/usr/bin/env python3
"""Exercise the fleet's cloud providers with public venue data and synthetic speech."""

import asyncio
import io
import os
import re
import struct
import wave
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from starlette.config import Config

from medbot import fleet_partners as partners
from medbot.fleet_calendar import EXAMPLE_CAMPUS, EVENT_DAYS
from medbot.fleet_sites import PUBLIC_PLACES
PHRASE = "Open the venue calendar."
SETTINGS = (
    "TAVILY_API_KEY",
    "TAVILY_ALLOWED_DOMAINS",
    "GEMINI_API_KEY",
    "GRADIUM_API_KEY",
    "GRADIUM_VOICE_ID",
)


def public_text(value: str) -> str:
    """Keep the diagnostic log printable and redact configured credentials."""
    for key in ("TAVILY_API_KEY", "GEMINI_API_KEY", "GRADIUM_API_KEY"):
        secret = os.environ.get(key, "")
        if secret:
            value = value.replace(secret, "[redacted]")
    return " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())


def public_url(raw) -> str:
    # Returned publication links can include tracking queries or fragments.
    try:
        url = urlsplit(raw)
        if (
            url.scheme in {"https", "http"}
            and url.hostname
            and not url.username
            and not url.password
        ):
            return public_text(f"{url.scheme}://{url.hostname}{url.path}")
    except (TypeError, ValueError):
        pass
    return ""


def checks_summary(lookup, summary, frozen):
    """Trace the live public summary back to individual source rows and review evidence."""
    ids = set(summary.get("source_ids", []))
    inline = set(re.findall(r"\bS[1-9]\d*\b", summary.get("text", "")))
    rows = {row["id"]: row for row in lookup["sources"]}
    by_url = {item.get("url"): key for key, item in frozen.items() if key != "R0"}
    if not ids or ids != inline or not ids <= rows.keys():
        return {}
    reviewed = {key: by_url.get(rows[key]["url"]) for key in sorted(ids)}
    return reviewed if all(reviewed.values()) else {}


async def check_tavily(latitude, longitude):
    # Use the same GPS identification, Tavily retrieval and summary as the fleet route.
    print(f"\nPublic coordinates {latitude:.5f}, {longitude:.5f}", flush=True)
    try:
        lookup = await partners.research_location(
            {"origin": "assigned_pin", "latitude": latitude, "longitude": longitude}
        )
    except partners.PartnerError as error:
        print(
            f"  Tavily FAILED ({error.status_code}) — {public_text(error.detail)}",
            flush=True,
        )
        return None, False
    context = lookup["location_context"]
    name = context["venue"]
    print(
        f"  Place: {name} ({context['method']}, {context['distance_m']} m); "
        f"{public_url(context.get('source_url'))}",
        flush=True,
    )
    summary = lookup["summary"]
    frozen = partners.venue_review_evidence(lookup)
    referenced = checks_summary(lookup, summary, frozen)
    sources = lookup["sources"]
    schedule = lookup.get("schedule") or {}
    missing = lookup.get("unavailable_categories", [])
    event_day = name == EXAMPLE_CAMPUS and lookup["calendar_date"] in {
        day.isoformat() for day in EVENT_DAYS
    }
    schedule_ok = schedule.get("status") == "matched" or (
        not event_day and schedule.get("status") == "no_match"
    )
    complete = bool(referenced) and not missing and schedule_ok
    print(
        f"  Tavily {'OK' if complete else 'PARTIAL'} — {len(sources)} references; "
        f"organizer date {lookup['calendar_date']} ({schedule.get('status', 'unavailable')}); "
        f"retrieved {lookup['retrieved_at']}",
        flush=True,
    )
    if missing:
        print("  Unavailable searches:", ", ".join(missing))
    if schedule.get("verification_method") == "publisher_direct_after_tavily":
        print(
            (
                "  Schedule date verified directly on the organizer’s website:"
                if schedule.get("status") == "matched"
                else "  Organizer page checked directly; no dated listing was verified:"
            ),
            public_url(schedule.get("url")),
        )
    print("  Summary:", public_text(summary["text"]), flush=True)
    print(
        "  Review evidence:",
        ", ".join(f"{key} → {value}" for key, value in referenced.items())
        or "no validated public source citations",
        flush=True,
    )
    for category in ("schedule", "calendar", "maps", "notices"):
        selected = [row for row in sources if row.get("category") == category]
        if selected:
            print(" ", category, flush=True)
            for row in selected:
                print(
                    f"    {row['id']} {public_text(row['title'])} — {public_url(row['url'])}",
                    flush=True,
                )
    return lookup, complete


async def check_review(latest):
    evidence = {
        "T1": {"type": "synthetic software check", "counts": {"handoff_approved": 1}},
        "N0": {
            "objective": "Confirm that the exercise operator received the public rendezvous point."
        },
        "N1": {
            "operator_reported_conversation_outcome": "The exercise operator confirmed receiving the public rendezvous point.",
            "status": "ready",
            "scope": "Synthetic operator report for provider verification.",
        },
    }
    if latest:
        evidence.update(partners.venue_review_evidence(latest))
    try:
        result = await partners.mission_review(evidence)
    except partners.PartnerError as error:
        print(
            f"Gemini mission review FAILED ({error.status_code}) — {public_text(error.detail)}",
            flush=True,
        )
        return False
    outcome = result["outcome"]
    ids = set(result["source_ids"])
    valid = (
        result["model"] in {partners.GEMINI_MODEL, partners.GEMINI_FALLBACK}
        and outcome["status"] == "met"
        and "N1" in ids
        and re.search(r"\bN1\b", outcome["assessment"])
        and ids <= evidence.keys()
    )
    print(
        f"Gemini mission review {'OK' if valid else 'PARTIAL'} — {result['model']}, "
        f"objective {outcome['status']}, cited {', '.join(sorted(ids))}.",
        flush=True,
    )
    print(
        "  Synthetic exercise assessment:",
        public_text(outcome["assessment"]),
        flush=True,
    )
    return bool(valid)


async def check_gemini(sources, venue="Training scene"):
    illustration = (
        Path(__file__).resolve().parents[1] / "tests/fixtures/cerber-gate-a-drill.jpg"
    )
    observations = [
        (
            "The operator selected a synthetic training illustration. It is separate from the public venue research. "
            "Summarize the visible training scene and the public venue evidence separately."
        )
    ]
    try:
        handoff = await partners.logistics_brief(
            venue, observations, sources, image_jpeg=illustration.read_bytes()
        )
    except partners.PartnerError as error:
        print(f"Gemini FAILED ({error.status_code}) — {error.detail}", flush=True)
        return False
    citations = ", ".join(handoff["source_ids"])
    cited = set(handoff["source_ids"])
    valid = "F1" in cited and (not sources or any(s["id"] in cited for s in sources))
    print(
        f"Gemini {'OK' if valid else 'PARTIAL'} — {handoff['model']} returned a handoff citing {citations}.",
        flush=True,
    )
    print(
        "  Illustrated exercise handoff:", public_text(handoff["summary"]), flush=True
    )
    return valid


async def check_gradium():
    try:
        audio = await partners.speak_drill(PHRASE)
    except partners.PartnerError as error:
        print(
            f"Gradium FAILED ({error.status_code}) — synthesis: {error.detail}",
            flush=True,
        )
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
        print(
            f"Gradium PARTIAL ({error.status_code}) — synthesis succeeded; transcription: {error.detail}",
            flush=True,
        )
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


async def check_clickhouse(private, *, transport=None):
    """Verify the configured runtime SQL identity and aggregate counts without writing any data."""
    from check_fleet_clickhouse import checked_url, read_settings

    from medbot.fleet_events import TABLE, read_clickhouse_when_ready

    settings = read_settings(private)
    if not settings["CLICKHOUSE_URL"]:
        print(
            "ClickHouse unavailable — no runtime SQL connection configured.", flush=True
        )
        return False
    try:
        url = checked_url(settings["CLICKHOUSE_URL"])
        database = settings["CLICKHOUSE_DATABASE"] or "default"
        user = settings["CLICKHOUSE_USER"] or "default"
        async with httpx.AsyncClient(
            auth=(user, settings["CLICKHOUSE_PASSWORD"]),
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            timeout=10,
        ) as client:
            response = await read_clickhouse_when_ready(
                client,
                url,
                params={
                    "database": database,
                    "max_execution_time": 7,
                    "wait_end_of_query": 1,
                },
                content=(
                    f"SELECT countIf(robot_id = 'setup-check' AND source = 'setup_check'), "
                    f"countIf(robot_id != 'setup-check') FROM {TABLE} FINAL "
                    "WHERE ingested_at >= now() - INTERVAL 24 HOUR FORMAT JSONCompact"
                ).encode(),
            )
            response.raise_for_status()
            probes, telemetry = (int(value) for value in response.json()["data"][0])
    except httpx.HTTPStatusError as error:
        print(
            f"ClickHouse FAILED — SQL endpoint returned HTTP {error.response.status_code}.",
            flush=True,
        )
        return False
    except (
        TimeoutError,
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
    ) as error:
        print(
            f"ClickHouse FAILED — read-only SQL check ({type(error).__name__}).",
            flush=True,
        )
        return False
    target = (
        "Cloud"
        if urlsplit(url).hostname.endswith(".clickhouse.cloud")
        else "configured service"
    )
    print(
        f"ClickHouse {target} SELECT OK — last 24 hours, {probes} setup-check events and "
        f"{telemetry} mission events. No rows written by this check.",
        flush=True,
    )
    return True


async def main():
    env = Path(__file__).resolve().parents[1] / ".env"
    config = Config(env if env.is_file() else None, environ=os.environ)
    for name in SETTINGS:
        value = config(name, default="")
        if value:
            os.environ[name] = value
    print("Public provider verification at", datetime.now(UTC).isoformat(), flush=True)
    archive_ok = await check_clickhouse(env)
    research_ok = True
    sample_lookup = None
    for place in PUBLIC_PLACES:
        print(f"\n{place.venue}", flush=True)
        lookup, ok = await check_tavily(place.latitude, place.longitude)
        if not sample_lookup and lookup and lookup["sources"]:
            sample_lookup = lookup
        research_ok = (
            bool(ok and lookup and lookup["venue"] == place.venue) and research_ok
        )
    # Sequential Gemini calls share the production Neon/Hydrogen fallback state.
    sample = sample_lookup or {"sources": [], "venue": "Training scene"}
    handoff_ok = await check_gemini(sample["sources"], sample["venue"])
    review_ok = await check_review(sample_lookup)
    speech_ok = await check_gradium()
    overall = archive_ok and research_ok and handoff_ok and review_ok and speech_ok
    print("Overall", "OK" if overall else "INCOMPLETE", flush=True)
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
