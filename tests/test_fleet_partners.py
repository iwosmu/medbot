"""Exercise provider protocol contracts offline, without secret credentials."""

import base64
import io
import json
import wave
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from medbot import fleet_partners as partners
from medbot.fleet_calendar import (
    CALENDARS,
    DELTA_ADDRESS,
    DELTA_CAMPUS,
    DELTA_FACTS,
    HACK_DAYS,
    HACK_LISTING,
    campus_calendar_start,
    campus_event_rows,
    date_rows,
)


async def test_search_only_publishes_requested_domains_and_deduplicates(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_ALLOWED_DOMAINS", "venue.example")

    requests = []

    async def fake(service, url, headers, request):
        assert "Lustgarten, Berlin (52.519, 13.399)" in request["query"]
        assert request["include_domains"] == ["venue.example"]
        assert request["include_answer"] is False and request["topic"] == "general"
        requests.append(request)
        if "time_range" in request:
            assert (
                request["time_range"] == "week" and "public notices" in request["query"]
            )
            return {
                "results": [
                    {
                        "title": "Official closure notice",
                        "url": "https://venue.example/notice",
                        "content": "An access restriction was announced.",
                        "published_date": "2025-07-10",
                    }
                ]
            }
        if "organizer" in request["query"]:
            return {
                "results": [
                    {
                        "title": "Event programme",
                        "url": "https://venue.example/events",
                        "content": "Organizer calendar with scheduled times.",
                    },
                    {
                        "title": "Venue opening programme",
                        "url": "https://venue.example/kultur/archiv/venue-opening",
                        "content": "Tickets and schedule for the original opening.",
                    },
                ]
            }
        assert "visitor site map" in request["query"]
        item = {
            "title": "Visitor floor plan",
            "url": "https://www.venue.example/map.pdf",
            "content": "The marked meeting point is gate A.",
        }
        return {
            "results": [
                item,
                item,
                dict(item, url="javascript:alert(1)"),
                dict(item, url="https://venue.example.spoof.org/"),
            ]
        }

    monkeypatch.setattr(partners, "_post_json", fake)
    result = await partners.search_venue("Lustgarten", public_pin=(52.519, 13.399))
    assert len(requests) == 3
    assert any(
        result["calendar_date"] in r["query"] and "time_range" not in r
        for r in requests
    )
    assert [s["id"] for s in result["sources"]] == ["S1", "S2", "S3"]
    assert [s["category"] for s in result["sources"]] == ["maps", "calendar", "notices"]
    assert result["sources"][1]["published_at"] is None
    assert result["sources"][2]["published_at"] == "2025-07-10"
    assert result["unavailable_categories"] == []


async def test_berlin_default_sources_drop_irrelevant_notices_and_keep_partial_results(
    monkeypatch,
):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)

    async def search(_service, _url, _headers, request):
        if _url.endswith("/extract"):
            return {"failed_results": [{"url": request["urls"][0]}], "results": []}
        assert (
            "berlin.de" in request["include_domains"]
            and "tempelhoferfeld.de" in request["include_domains"]
        )
        if "time_range" in request:
            raise partners.PartnerError(429, "slow down")
        if "organizer" in request["query"]:
            return {
                "results": [
                    {
                        "title": "Concert in Charlottenburg",
                        "url": "https://berlin.de/events/elsewhere",
                        "content": "An event on the other side of town.",
                    }
                ]
            }
        return {
            "results": [
                {
                    "title": "Parkplan Tempelhofer Feld",
                    "url": "https://www.tempelhoferfeld.de/map",
                    "content": "Map and entrances",
                }
            ]
        }

    monkeypatch.setattr(partners, "_post_json", search)
    result = await partners.search_venue(
        "Tempelhofer Feld", public_pin=(52.473, 13.403)
    )
    assert len(result["sources"]) == 1 and result["sources"][0]["category"] == "maps"
    assert result["unavailable_categories"] == ["notices"]
    assert result["schedule"]["status"] == "unavailable"


async def test_lustgarten_search_extracts_scoped_date_and_excludes_other_city_namesakes(
    monkeypatch,
):
    monkeypatch.setenv("TAVILY_API_KEY", "fixture")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    today = datetime.now(ZoneInfo("Europe/Berlin")).date()
    source = CALENDARS["Lustgarten"][1]

    async def exchange(_provider, url, _headers, body):
        if url.endswith("/extract"):
            assert body["urls"] == [source] and body["format"] == "markdown"
            return {
                "results": [
                    {
                        "url": source,
                        "raw_content": f"| {today:%d.%m.%Y} | [Fixture organ programme](/termine/example/) |",
                    }
                ]
            }
        if "organizer" in body["query"]:
            assert "Berliner Dom" in body["query"] and "Museumsinsel" in body["query"]
        return {
            "results": [
                {
                    "title": "Neuer Lustgarten | Potsdam | Events",
                    "url": "https://www.berlin.de/tickets/fixture",
                    "content": "Venue map and entrances for visitors searching from Berlin.",
                },
                {
                    "title": "Concert at Lustgarten in Teltow",
                    "url": "https://www.berlin.de/termine/fixture",
                    "content": "Map and calendar with venue in Brandenburg.",
                },
                {
                    "title": "Lageplan Museumsinsel",
                    "url": "https://www.smb.museum/visitor-map",
                    "content": "Access from Lustgarten in Berlin.",
                },
            ]
        }

    monkeypatch.setattr(partners, "_post_json", exchange)
    result = await partners.search_venue("Lustgarten", public_pin=(52.519, 13.399))
    schedule = result["schedule"]
    assert schedule["status"] == "matched" and "adjoining" in schedule["scope"]
    assert (
        len(schedule["excerpts"]) == 1
        and "Fixture organ programme" in schedule["excerpts"][0]
    )
    assert (
        result["sources"][0]["id"] == schedule["source_id"]
        and result["sources"][0]["url"] == source
    )
    assert [row["url"] for row in result["sources"][1:]] == [
        "https://www.smb.museum/visitor-map"
    ]


class EventSaturday(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 28, 12, tzinfo=tz)


async def test_delta_campus_refresh_reads_live_event_and_public_visitor_fields(
    monkeypatch,
):
    monkeypatch.setattr(partners, "datetime", EventSaturday)
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)

    async def exchange(_, url, headers, body):
        assert headers["Authorization"] == "Bearer test-key"
        if url.endswith("/extract"):
            assert body["urls"] == [
                HACK_LISTING,
                DELTA_FACTS,
                CALENDARS[DELTA_CAMPUS][1],
            ]
            assert body["extract_depth"] == "advanced"
            return {
                "results": [
                    {
                        "url": DELTA_FACTS,
                        "raw_content": "| Headquarters | Visitor Street |\n| Accessibility | Published visitor detail |\n| CEO | other fact |",
                    },
                    {
                        "url": HACK_LISTING,
                        "raw_content": "# BIG BERLIN HACK\nSaturday, November 28, 2026  · Weekend programme",
                    },
                ]
            }
        assert "thedelta.io" in body["include_domains"]
        assert "The Delta Campus, Berlin (52.480, 13.439)" in body["query"]
        if body.get("time_range"):
            raise partners.PartnerError(429, "limited")
        if "organizer" in body["query"]:
            assert "BIG BERLIN HACK" in body["query"]
        else:
            assert (
                DELTA_ADDRESS in body["query"] and "public transport" in body["query"]
            )
        return {
            "results": [
                {
                    "url": "https://berlin.de/events/elsewhere",
                    "title": "Other event",
                    "content": "Visitor information for another venue.",
                }
            ]
        }

    monkeypatch.setattr(partners, "_post_json", exchange)
    result = await partners.search_venue(
        DELTA_CAMPUS, public_pin=(52.480, 13.439)
    )
    assert result["unavailable_categories"] == ["notices"]
    assert result["schedule"]["status"] == "matched"
    assert [s["url"] for s in result["sources"]] == [HACK_LISTING, DELTA_FACTS]
    assert "other fact" not in result["sources"][1]["snippet"]
    evidence = partners.venue_review_evidence(result)
    assert "Published visitor detail" in evidence["R2"]["quoted_excerpt"]


def test_campus_weekend_requires_visible_date_and_sunday_programme():
    raw = "# BIG BERLIN HACK\nSaturday, November 28, 2026 · Weekend event"
    assert campus_event_rows(raw, HACK_DAYS[0])
    assert campus_event_rows(
        "Sat, 28 Nov 2026 ·\nBig Berlin Hack – organizer listing", HACK_DAYS[0]
    )
    assert not campus_event_rows(
        "Big Berlin Hack\nSaturday, November 21, 2026", HACK_DAYS[0]
    )
    assert not campus_event_rows(raw, HACK_DAYS[1])
    assert not campus_event_rows(raw.replace("28", "21"), HACK_DAYS[0])
    assert not campus_event_rows(raw + "\nEvent postponed", HACK_DAYS[0])
    assert campus_event_rows(raw + "\n* Sunday 15:30 Presentations", HACK_DAYS[1])
    assert not campus_event_rows(raw, date(2027, 11, 28))
    assert date_rows("Dec 1, 2026 · Campus meetup", date(2026, 12, 1))


def test_calendar_uses_visible_dates_and_preserves_event_table_or_card():
    day = date(2027, 3, 5)
    assert (
        date_rows(
            "Published: 2027-03-05\n[Calendar](https://example.org/2027-03-05)\n06.03.2027 | Different day",
            day,
        )
        == []
    )
    assert date_rows(
        "[05.03.2027](https://example.org/id) | [Staged concert](/program)\n06.03.2027 | Other date",
        day,
    ) == ["05.03.2027 | Staged concert"]
    assert date_rows(
        "Freitag, 5. März 2027\nFührung\n### Fixture park walk\nOrt: Park\n07.03.2027",
        day,
    ) == ["Freitag, 5. März 2027 · Fixture park walk"]
    assert date_rows("05.03.2027\n06.03.2027\n### Following day", day) == []


@pytest.mark.parametrize("source,success", [("F1", True), ("S4", False)])
async def test_handoff_rejects_invented_sources(monkeypatch, source, success):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    async def fake(service, url, headers, request):
        assert url.endswith("gemini-4-neon:generateContent") or (
            not success and url.endswith("gemini-4-hydrogen:generateContent")
        )
        assert "tools" not in request
        parts = request["contents"][0]["parts"]
        assert parts[2]["inlineData"] == {
            "mimeType": "image/jpeg",
            "data": base64.b64encode(image).decode("ascii"),
        }
        instructions = request["systemInstruction"]["parts"][0]["text"]
        assert (
            "Posture alone cannot establish whether a person needs help" in instructions
        )
        assert (
            "visible posture" in instructions
            and "Do not identify anyone" in instructions
        )
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "internal"},
                            {
                                "text": json.dumps(
                                    {
                                        "summary": "A mannequin lies on the mat [F1]. The operator reported a sign [O1].",
                                        "unknowns": ["Confirm which entrance is open."],
                                        "source_ids": [source, "O1"],
                                    }
                                )
                            },
                        ]
                    },
                }
            ]
        }

    monkeypatch.setattr(partners, "_post_json", fake)
    image = b"\xff\xd8\xfftestjpeg\xff\xd9"
    call = partners.logistics_brief(
        "Training hall",
        ["Operator reported a visible sign."],
        [],
        image_jpeg=image,
    )
    if success:
        brief = await call
        assert brief["model"] == "gemini-4-neon"
        assert brief["source_ids"] == ["F1", "O1"]
    else:
        with pytest.raises(partners.PartnerError, match="evidence"):
            await call


@pytest.mark.parametrize(
    "summary,valid",
    [
        ("The operator mentioned the U7 station.", True),
        ("The operator mentioned the station [Z9].", False),
    ],
)
async def test_handoff_keeps_valid_report_level_references(monkeypatch, summary, valid):
    async def answer(payload, *, selected=None):
        return selected or partners.GEMINI_MODEL, json.dumps(
            {"summary": summary, "unknowns": [], "source_ids": ["O1"]}
        )

    monkeypatch.setattr(partners, "_gemini_json", answer)
    request = partners.logistics_brief(
        "Campus", ["Operator mentioned the U7 station."], []
    )
    if valid:
        assert (await request)["source_ids"] == ["O1"]
    else:
        with pytest.raises(partners.PartnerError, match="citation"):
            await request


async def test_mission_handoff_uses_attributed_records_and_fresh_reference(monkeypatch):
    context = {
        "A4": {"event": "simulated_person_found", "at": "2026-11-29T10:02:00Z"},
        "A7": {"account": "Participant said they waited by the gate.", "note_id": 23},
        "A10": {"researched_at": "2026-11-29T10:05:00Z"},
    }
    source = {
        "id": "S1",
        "title": "Transport notice",
        "url": "https://example.org/access",
        "category": "notices",
        "nearby_stop": "S41",
        "snippet": "S41 station exit works.",
    }
    observation = "The medic reported the gate was closed."
    summary = (
        "The simulated find was logged at 10:02 UTC [A4]. The participant reported waiting "
        "by the gate, which the medic later reported closed [A7, O1]. The published "
        "S41 notice mentions station exit works [S1]."
    )

    async def answer(payload, *, selected=None):
        inputs = json.loads(payload["contents"][0]["parts"][0]["text"])
        assert inputs["mission_context"] == context
        operator, page = inputs["evidence"]
        assert operator == {"id": "O1", "observed": observation}
        assert page["id"] == "S1" and page["nearby_stop"] == "S41"
        instruction = payload["systemInstruction"]["parts"][0]["text"]
        assert "chronological order" in instruction and "recorded roles" in instruction
        assert "on-site confirmation" in instruction and "80 words" not in instruction
        assert (
            "event time distinct" in instruction and "owner and deadline" in instruction
        )
        assert "Neither proves dispatch" in instruction
        return partners.GEMINI_MODEL, json.dumps(
            {
                "summary": summary,
                "source_ids": ["A4", "A7", "O1", "S1"],
                "unknowns": [
                    "Has anyone confirmed another entrance since the gate report [O1]?"
                ],
            }
        )

    monkeypatch.setattr(partners, "_gemini_json", answer)
    result = await partners.logistics_brief(
        "Campus", [observation], [source], mission_context=context
    )
    assert result["summary"] == summary and "mission_context" not in result


@pytest.mark.parametrize(
    ("summary", "unknowns", "declared"),
    [
        ("A find was logged.", [], ["A4"]),
        ("A find was logged [A4].\n\nA crew is en route.", [], ["A4"]),
        ("A find was logged [A7].", [], ["A7"]),
        ("A find was logged [A4].", ["Any details [A4, N1]?"], ["A4"]),
        ("A find was logged [A4] [A7.", [], ["A4"]),
        ("A find was logged [A4].", [], ["A4", "O1"]),
        ("A find was logged [F1].", [], ["F1"]),
    ],
)
async def test_mission_handoff_requires_supplied_inline_evidence(
    monkeypatch, summary, unknowns, declared
):
    async def answer(payload, *, selected=None):
        return selected or partners.GEMINI_MODEL, json.dumps(
            {"summary": summary, "unknowns": unknowns, "source_ids": declared}
        )

    monkeypatch.setattr(partners, "_gemini_json", answer)
    with pytest.raises(partners.PartnerError, match="citation"):
        await partners.logistics_brief(
            "Campus",
            ["Operator reported a gate."],
            [],
            mission_context={"A4": {"event": "simulated_person_found"}},
        )


@pytest.mark.parametrize(
    "record",
    [
        {"O1": {"event": "find"}},
        {"A13": {"event": "find"}},
        {"A1": "raw"},
        {"A1": {"unbounded": "ü" * 4100}},
        {"A1": {"bad": float("nan")}},
    ],
)
async def test_mission_handoff_bounds_records_before_provider_call(record):
    with pytest.raises(partners.PartnerError) as error:
        await partners.logistics_brief("Campus", [], [], mission_context=record)
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    ("context", "length", "valid"),
    [(None, 1201, False), ({}, 2000, True), ({}, 2001, False)],
)
async def test_mission_handoff_length_preserves_shorter_notebook_limit(
    monkeypatch, context, length, valid
):
    summary = "x" * (length - 5) + " [O1]"

    async def answer(payload, *, selected=None):
        return selected or partners.GEMINI_MODEL, json.dumps(
            {"summary": summary, "source_ids": ["O1"], "unknowns": []}
        )

    monkeypatch.setattr(partners, "_gemini_json", answer)
    request = partners.logistics_brief(
        "Campus", ["A gate."], [], mission_context=context
    )
    if valid:
        assert (await request)["summary"] == summary
    else:
        with pytest.raises(partners.PartnerError, match="string_too_long"):
            await request


async def test_handoff_does_not_present_an_unverified_search_date_as_a_schedule(
    monkeypatch,
):
    async def answer(payload, *, selected=None):
        evidence = json.loads(payload["contents"][0]["parts"][0]["text"])["evidence"]
        assert "November 19" not in evidence[0]["excerpt"]
        assert "does not establish an event date" in evidence[0]["excerpt"]
        assert "28 November 2026" in evidence[1]["excerpt"]
        return partners.GEMINI_MODEL, json.dumps(
            {
                "summary": "The organizer published a scheduled event [S2].",
                "source_ids": ["S2"],
                "unknowns": [],
            }
        )

    monkeypatch.setattr(partners, "_gemini_json", answer)
    listing = {
        "id": "S1",
        "title": "Campus events",
        "url": "https://example.org/calendar",
        "category": "calendar",
        "snippet": "Latest update on November 19, then a list of event titles.",
    }
    schedule = {
        **listing,
        "id": "S2",
        "category": "schedule",
        "snippet": "28 November 2026 · Public programme",
    }
    result = await partners.logistics_brief("Campus", [], [listing, schedule])
    assert result["source_ids"] == ["S2"]


class _SpeechSocket:
    def __init__(self, replies):
        self.sent = []
        self.replies = iter(replies)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def send(self, msg):
        self.sent.append(json.loads(msg))

    async def recv(self):
        return json.dumps(next(self.replies))


async def test_gradium_transcribes_byte_frames_and_separates_partial_events(
    monkeypatch,
):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")
    socket = _SpeechSocket(
        [
            {"type": "ready"},
            {"type": "step"},
            {"type": "text", "text": "East"},
            {"type": "end_text"},
            {"type": "text", "text": "gate"},
            {"type": "end_of_stream"},
        ]
    )
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: socket)
    pcm = bytes(3890)
    assert await partners.transcribe_drill(pcm) == "East gate"
    assert [s["type"] for s in socket.sent] == [
        "setup",
        "audio",
        "audio",
        "end_of_stream",
    ]
    assert (
        b"".join(
            base64.b64decode(s["audio"]) for s in socket.sent if s["type"] == "audio"
        )
        == pcm
    )
    with pytest.raises(partners.PartnerError):
        await partners.transcribe_drill(b"a" * (partners.MAX_PCM_BYTES + 2))


async def test_gradium_wav_uses_returned_audio_and_hides_provider_error(monkeypatch):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")
    pcm = bytes(range(80))
    socket = _SpeechSocket(
        [
            {"type": "ready"},
            {"type": "audio", "audio": base64.b64encode(pcm).decode()},
            {"type": "end_of_stream"},
        ]
    )
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: socket)
    data = await partners.speak_drill("West gate")
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getframerate() == 48000
        assert wav.readframes(40) == pcm
    bad = _SpeechSocket(
        [{"type": "ready"}, {"type": "error", "message": "secret request details"}]
    )
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: bad)
    with pytest.raises(partners.PartnerError) as error:
        await partners.speak_drill("West gate")
    assert error.value.status_code == 502 and "secret" not in str(error.value)


@pytest.mark.parametrize(
    "first_reply,code,status", [(True, 1008, 502), (False, 1011, 503)]
)
async def test_gradium_status_identifies_failure_without_exposing_speech(
    monkeypatch, first_reply, code, status
):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")
    failure = {"type": "error", "code": code, "message": "private exercise text"}
    socket = _SpeechSocket([failure] if first_reply else [{"type": "ready"}, failure])
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: socket)
    with pytest.raises(partners.PartnerError) as caught:
        await partners.speak_drill("Can you hear me?")
    assert caught.value.status_code == status
    assert str(code) in caught.value.detail and "private" not in caught.value.detail


async def test_gradium_timeout_is_reported_separately(monkeypatch):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")

    def timeout(*args, **kwargs):
        raise TimeoutError("private details")

    monkeypatch.setattr(partners, "connect", timeout)
    with pytest.raises(partners.PartnerError) as caught:
        await partners.speak_drill("Can you hear me?")
    assert caught.value.status_code == 504 and "private" not in caught.value.detail


async def test_unconfigured_provider_fails_without_external_request(monkeypatch):
    monkeypatch.delenv("GRADIUM_API_KEY", raising=False)
    with pytest.raises(partners.PartnerError) as error:
        await partners.transcribe_drill(bytes(200))
    assert error.value.status_code == 503


@pytest.mark.parametrize("status", [200, 404, 500, 502, 503, 504, "read_timeout", 401, 403, 429])
async def test_gemini_fallback_records_the_serving_model_and_keeps_authorization_errors(
    monkeypatch, status
):
    import httpx

    client = httpx.AsyncClient
    calls = []

    def respond(request):
        model = request.url.path.split("/")[-1].split(":")[0]
        calls.append(model)
        if model == partners.GEMINI_MODEL:
            if status == "read_timeout":
                raise httpx.ReadTimeout("slow model", request=request)
            if status == 200:
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "finishReason": "STOP",
                                "content": {
                                    "parts": [
                                        {
                                            "text": json.dumps(
                                                {
                                                    "summary": "Unsupported claim [O99].",
                                                    "unknowns": [],
                                                    "source_ids": ["O99"],
                                                }
                                            )
                                        }
                                    ]
                                },
                            }
                        ]
                    },
                )
            return httpx.Response(status)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "summary": "Operator confirmed a landmark [O1].",
                                            "unknowns": [],
                                            "source_ids": ["O1"],
                                        }
                                    )
                                }
                            ]
                        },
                    }
                ]
            },
        )

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(partners, "_working_model", partners.GEMINI_MODEL)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    if status in (200, 404, 500, 502, 503, 504, "read_timeout"):
        for _ in range(2):
            brief = await partners.logistics_brief(
                "Venue", ["Identified a landmark"], []
            )
            assert brief["model"] == partners.GEMINI_FALLBACK
        assert calls == [
            partners.GEMINI_MODEL,
            partners.GEMINI_FALLBACK,
            partners.GEMINI_FALLBACK,
        ]
    else:
        with pytest.raises(partners.PartnerError):
            await partners.logistics_brief("Venue", ["Identified a landmark"], [])
        assert calls == [partners.GEMINI_MODEL]


def test_delta_index_binds_a_date_to_the_event_itself():
    href = HACK_LISTING.removeprefix("https://thedelta.io")
    own_card = f"[BIG BERLIN HACK]({href})"
    assert campus_calendar_start(
        f"[Nov 28, 2026 The Ground Floor BIG BERLIN HACK]({href})"
    )
    assert campus_calendar_start(
        f"## November 2026\nSat, Nov 28\nThe Ground Floor\n{own_card}"
    )
    assert campus_calendar_start(f"Nov 28, 2026\n{own_card}")
    assert not campus_calendar_start(f"Nov 28\n{own_card}\nCopyright 2026")
    assert not campus_calendar_start(f"## November 2025\nNovember 28\n{own_card}")
    assert not campus_calendar_start(
        f"## November 2026\n[Other event · Nov 28](/other)\n{own_card}"
    )
    assert not campus_calendar_start(f"November 28, 2026\nOther talk\n{own_card}")
    assert not campus_calendar_start(
        "[Nov 28, 2026 BIG BERLIN HACK](https://elsewhere.example/event)"
    )
    assert not campus_calendar_start(
        f"[Cancelled: BIG BERLIN HACK · 28 November 2026]({href})"
    )


@pytest.mark.parametrize(
    "day, include_sunday, expected",
    [(28, False, "matched"), (29, True, "matched"), (29, False, "no_match")],
)
async def test_campus_event_with_no_date_on_detail_uses_same_organizer_calendar(
    day, include_sunday, expected, monkeypatch
):
    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, day, 14, tzinfo=tz)

    monkeypatch.setattr(partners, "datetime", Now)
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    calendar = CALENDARS[DELTA_CAMPUS][1]
    detail = "# BIG BERLIN HACK\nProgramme for the weekend"
    if include_sunday:
        detail += "\nSunday 15:30 Finalist pitches"

    async def exchange(_service, url, _headers, body):
        if url.endswith("/extract"):
            assert set(body["urls"]) == {HACK_LISTING, calendar, DELTA_FACTS}
            return {
                "results": [
                    {"url": HACK_LISTING, "raw_content": detail},
                    {
                        "url": calendar,
                        "raw_content": f"[Nov 28, 2026 · BIG BERLIN HACK]({HACK_LISTING})",
                    },
                ]
            }
        return {"results": []}

    monkeypatch.setattr(partners, "_post_json", exchange)
    result = await partners.search_venue(DELTA_CAMPUS)
    assert result["schedule"]["status"] == expected
    if expected == "matched":
        summary = partners.public_research_summary(result)
        source_urls = {s["id"]: s["url"] for s in result["sources"]}
        assert calendar in [source_urls[i] for i in summary["source_ids"]]
        if day == 29:
            assert {source_urls[i] for i in summary["source_ids"]} == {
                calendar,
                HACK_LISTING,
            }
        else:
            assert result["schedule"]["url"] == calendar


async def test_keep_operator_visitor_guide_without_press_packs_or_scheme_duplicates(
    monkeypatch,
):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    seen = []
    guide = "https://futurium.de/en/visit"

    async def exchange(_service, url, _headers, body):
        if url.endswith("/extract"):
            return {"results": []}
        if "Parkplan" not in body["query"]:
            return {"results": []}
        seen.append(True)
        return {
            "results": [
                {
                    "url": "https://futurium.de/uploads/documents/PM_8_2017_handover.pdf",
                    "title": "Ceremonial handover of keys to Futurium",
                    "content": "Visitors can use public transport.",
                },
                {
                    "url": "https://futurium.de/uploads/documents/PM_3_Futurium_EN.pdf",
                    "title": "Shaping the future at CeBIT",
                    "content": "Futurium visitor information.",
                },
                {
                    "url": "https://berlin.de/projects/eu-platform",
                    "title": "Futurium digital visitor platform",
                    "content": "European Commission Futurium platform visitor guide for online groups.",
                },
                {
                    "url": guide.replace("https:", "http:") + "/",
                    "title": "Visit - Futurium",
                    "content": "Visitor guide",
                },
                {
                    "url": guide,
                    "title": "Visit - Futurium",
                    "content": "Current public visitor guide",
                },
            ]
        }

    monkeypatch.setattr(partners, "_post_json", exchange)
    result = await partners.search_venue("Futurium")
    assert seen and [(s["url"], s["snippet"]) for s in result["sources"]] == [
        (guide, "Current public visitor guide")
    ]


async def test_park_calendar_pagination_collapses_to_checked_operator_index(
    monkeypatch,
):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    _scope, calendar = CALENDARS["Tempelhofer Feld"]

    async def exchange(_service, url, _headers, body):
        if url.endswith("/extract"):
            return {
                "results": [
                    {"url": calendar, "raw_content": "# Veranstaltungskalender"}
                ]
            }
        if "organizer" not in body["query"]:
            return {"results": []}
        return {
            "results": [
                {
                    "url": calendar.replace("https:", "http:") + "page17",
                    "title": "Veranstaltungen auf dem Tempelhofer Feld",
                    "content": "Visit the Tempelhofer Feld calendar for archived events.",
                },
                {
                    "url": calendar + "page5",
                    "title": "Veranstaltungen auf dem Tempelhofer Feld",
                    "content": "Explore the Tempelhofer Feld calendar.",
                },
            ]
        }

    monkeypatch.setattr(partners, "_post_json", exchange)
    result = await partners.search_venue("Tempelhofer Feld")
    assert [s["url"] for s in result["sources"]] == [calendar]
    assert "archived events" not in result["sources"][0]["snippet"]
