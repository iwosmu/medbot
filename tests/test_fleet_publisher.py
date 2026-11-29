"""Known organizer HTTP fallback; only fixture documents and in-process transports."""

from datetime import date, datetime

import httpx
import pytest

from medbot import fleet_partners as partners
from medbot import fleet_publisher as publisher
from medbot.fleet_calendar import CALENDARS, DELTA_CAMPUS, HACK_LISTING, campus_schedule

# Retain access to the real bounded reader; all tests otherwise disable HTTP reads.
from medbot.fleet_publisher import _read_page as read_page

CAL = CALENDARS[DELTA_CAMPUS][1]
SATURDAY = date(2026, 11, 28)
SUNDAY = date(2026, 11, 29)
PAST_NAV = '<nav><a href="' + HACK_LISTING + '">BIG BERLIN HACK · 28 Nov 2026</a></nav>'
DETAIL = (
    "<html><body>" + PAST_NAV + "<main><header><h1>BIG BERLIN HACK</h1></header>"
    "<p>A weekend hackathon.</p><div><time>Saturday, November 28, 2026</time>"
    "<span>09:30 - 19:00</span></div><section><h2>Agenda</h2>"
    "<ol><li><strong>Sunday</strong> 15:30 Finalist pitches</li></ol></section>"
    "<footer>More events</footer></main></body></html>"
)
INDEX = (
    '<main><h1>Events</h1><section><a href="'
    + HACK_LISTING
    + '"><div><time>Nov 28, 2026</time>'
    "<span>The Ground Floor</span><h3>BIG BERLIN HACK</h3><p>Hackathon</p></div></a>"
    '<a href="/events/other"><time>Dec 1, 2026</time>Another event</a></section></main>'
)


def test_calendar_reader_preserves_real_cards_dates_and_visible_agenda_only():
    index = publisher.official_text(INDEX, CAL)
    detail = publisher.official_text(DETAIL, HACK_LISTING)
    assert campus_schedule("", index, SATURDAY)["url"] == CAL
    assert campus_schedule(detail, "", SATURDAY)["url"] == HACK_LISTING
    assert campus_schedule(detail, "", SUNDAY)["url"] == HACK_LISTING
    misleading = (
        PAST_NAV + '<main><h1>BIG BERLIN HACK</h1><div aria-hidden="true">'
        '28 Nov 2026</div><div style="display:none">28 Nov 2026</div>'
        '<script type="application/ld+json">28 Nov 2026</script><p>Check back for dates.</p>'
        '<h2>Related events</h2><a href="/events/other">BIG BERLIN HACK also appears · 28 November 2026</a></main>'
    )
    assert not campus_schedule(
        publisher.official_text(misleading, HACK_LISTING), "", SATURDAY
    )


async def test_only_registered_publisher_urls_with_matching_deployment_domains(
    monkeypatch,
):
    seen = []

    async def fake(_client, url):
        seen.append(url)
        return "Public"

    monkeypatch.setattr(publisher, "_read_page", fake)
    bogus = [
        "http://thedelta.io/events",
        "https://thedelta.io:443/events",
        "https://thedelta.io@evil.example/events",
        "https://thedelta.io/events?next=private",
        "https://thedelta.io/events#other",
        "https://thedelta.io/private",
        "https://thedelta.io/events/other",
        "https://futurium.de/en/../../private/secret",
        "https://127.0.0.1/en/test/test",
    ]
    assert await publisher.read_official_pages([*bogus, CAL], ["other.example"]) == {}
    assert await publisher.read_official_pages(
        [*bogus, CAL, HACK_LISTING], ["thedelta.io"]
    ) == {
        CAL: "Public",
        HACK_LISTING: "Public",
    }
    assert seen == [CAL, HACK_LISTING]


@pytest.mark.parametrize("kind", ["good", "redirect", "nonhtml", "oversize"])
async def test_http_fallback_skips_wrong_type_redirects_and_unbounded_pages(kind):
    calls = []

    def serve(request):
        calls.append(request)
        if kind == "redirect":
            return httpx.Response(302, headers={"Location": "https://other.example/"})
        mime = "application/pdf" if kind == "nonhtml" else "text/html; charset=UTF-8"
        body = DETAIL if kind != "oversize" else "<p>" + "x" * publisher._MAX_BYTES
        return httpx.Response(200, headers={"Content-Type": mime}, text=body)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(serve), follow_redirects=False
    ) as client:
        result = await read_page(client, HACK_LISTING)
    assert bool(result) == (kind == "good")
    assert len(calls) == 1 and "Authorization" not in calls[0].headers


class HackDay(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 28, 13, tzinfo=tz)


@pytest.mark.parametrize(
    "when", ["truncated", "long_snippet", "no_tavily", "publisher_offline"]
)
async def test_delta_verified_source_attribution_and_failure(monkeypatch, when):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    monkeypatch.setattr(partners, "datetime", HackDay)
    reads = []

    async def exchange(service, url, headers, body):
        if url.endswith("/extract"):
            return {
                "results": []
                if when == "no_tavily"
                else [
                    {
                        "url": HACK_LISTING,
                        "raw_content": "# BIG BERLIN HACK\nA weekend hackathon",
                    },
                ]
            }
        if "organizer" in body["query"] and when == "long_snippet":
            return {
                "results": [
                    {
                        "title": "BIG BERLIN HACK",
                        "url": HACK_LISTING,
                        "content": "A public hackathon. " * 60
                        + "Save your spot Sat, Nov 28, 2026.",
                    }
                ]
            }
        return {"results": []}

    async def publisher_pages(urls, domains):
        reads.append(urls)
        assert urls == [HACK_LISTING, CAL] and "thedelta.io" in domains
        return (
            {}
            if when == "publisher_offline"
            else {HACK_LISTING: publisher.official_text(DETAIL, HACK_LISTING)}
        )

    monkeypatch.setattr(partners, "_post_json", exchange)
    monkeypatch.setattr(publisher, "read_official_pages", publisher_pages)
    result = await partners.search_venue(DELTA_CAMPUS)
    if when in {"truncated", "long_snippet"}:
        assert (
            result["schedule"]["status"] == "matched"
            and result["schedule"]["url"] == HACK_LISTING
        )
        direct = when == "truncated"
        assert result["sources"][0]["retrieval_method"] == (
            "publisher_direct_after_tavily" if direct else "tavily"
        )
        assert bool(reads) == direct
    else:
        assert result["schedule"]["status"] in {"no_match", "unavailable"}
        assert bool(reads) == (when == "publisher_offline")
