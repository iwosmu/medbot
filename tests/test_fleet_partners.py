"""Exercise provider protocol contracts offline, without secret credentials."""

import base64
import io
import json
import wave
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from medbot import fleet_partners as partners
from medbot.fleet_calendar import CALENDARS, date_rows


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
                    }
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
        assert url.endswith("gemini-4-neon:generateContent")
        assert "tools" not in request
        parts = request["contents"][0]["parts"]
        assert parts[2]["inlineData"] == {
            "mimeType": "image/jpeg",
            "data": base64.b64encode(image).decode("ascii"),
        }
        instructions = request["systemInstruction"]["parts"][0]["text"]
        assert "Posture alone cannot establish whether a person needs help" in instructions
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


async def test_unconfigured_provider_fails_without_external_request(monkeypatch):
    monkeypatch.delenv("GRADIUM_API_KEY", raising=False)
    with pytest.raises(partners.PartnerError) as error:
        await partners.transcribe_drill(bytes(200))
    assert error.value.status_code == 503
