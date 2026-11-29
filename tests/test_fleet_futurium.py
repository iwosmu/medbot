"""Futurium's calendar groups linked cards by weekday, month and day. Confirm the year on the event itself."""

from datetime import date, datetime

import pytest

from medbot import fleet_partners as partners
from medbot.fleet_calendar import CALENDARS, futurium_dated_event, futurium_event_links

DAY = date(2026, 11, 28)
CALENDAR = CALENDARS["Futurium"][1]
URL = "https://futurium.de/en/game/example/11-3"
TITLE = "Museum tour for everyone"
HOURS = "11:30 – 12:30"
CARD = f"[Places available {HOURS} {TITLE}]({URL})"
LISTING = f"""[Programme October – December 2026](/brochure.pdf)
### Saturday, November 28
{CARD}
[More details]({URL})
[Places available 13:00 – 14:00 Other event](https://other.example/en/event/sample)
### Sunday, November 29
[Places available 09:00 – 10:00 Different event](/en/game/sample/11-4)
"""
DETAIL = f"# {TITLE}\n\n28 Nov 2026\n\n{HOURS}"


def test_links_are_scoped_to_the_requested_day_and_publisher():
    assert futurium_event_links(LISTING, DAY) == {URL: (HOURS, TITLE)}
    assert not futurium_event_links(LISTING, date(2026, 11, 30))
    assert not futurium_event_links(
        LISTING.replace("November 28", "November 28, 2021"), DAY
    )
    assert not futurium_event_links("Programme October – December 2026", DAY)
    assert not futurium_event_links(
        LISTING.replace(
            CARD, "[Places available " + HOURS + " " + TITLE + "](http://[unclosed)"
        ),
        DAY,
    )


@pytest.mark.parametrize(
    "detail",
    [
        "",
        DETAIL.replace("2026", "2027"),
        DETAIL.replace("28 Nov", "29 Nov"),
        DETAIL.replace("28 Nov 2026", "November 28"),
        DETAIL.replace("11:30", "13:00"),
        DETAIL.replace(TITLE, "Unrelated event"),
        DETAIL + "\nCancelled",
        DETAIL.replace("28 Nov 2026", "[Ticket](https://example.org/28-Nov-2026)"),
    ],
)
def test_published_date_title_and_time_are_all_required(detail):
    assert futurium_dated_event(detail, DAY, HOURS, TITLE) is None


@pytest.mark.parametrize("detail", [DETAIL, DETAIL.replace("2026\n\n", "2026 · ")])
def test_explicit_event_year_and_times_match(detail):
    assert (
        futurium_dated_event(detail, DAY, HOURS, TITLE)
        == f"28 Nov 2026 · {HOURS} · {TITLE}"
    )


def test_calendar_card_includes_the_title_plus_workshop_type_and_link_label():
    assert futurium_dated_event(DETAIL, DAY, HOURS, f"{TITLE} Drop-in workshop More details") == f"28 Nov 2026 · {HOURS} · {TITLE}"
    assert futurium_dated_event(DETAIL, DAY, HOURS, "An unrelated tour More details") is None


async def test_tavily_confirms_and_cites_individual_futurium_event(monkeypatch):
    class Today(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 28, 12, 0, tzinfo=tz)

    monkeypatch.setattr(partners, "datetime", Today)
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    extracts = []

    async def provider(service, endpoint, headers, body):
        assert service == "Tavily"
        if endpoint.endswith("/search"):
            return {"results": []}
        extracts.append(body["urls"])
        if body["urls"] == [CALENDAR]:
            return {"results": [{"url": CALENDAR, "raw_content": LISTING}]}
        assert body["urls"] == [URL]
        return {"results": [{"url": URL, "raw_content": DETAIL}]}

    monkeypatch.setattr(partners, "_post_json", provider)
    result = await partners.search_venue("Futurium", public_pin=(52.524, 13.374))
    assert extracts == [[CALENDAR], [URL]]
    scope = result["schedule"]
    assert (scope["status"], scope["date"], scope["url"]) == (
        "matched",
        DAY.isoformat(),
        URL,
    )
    assert (
        result["sources"][0]["url"] == URL
        and scope["source_id"] == result["sources"][0]["id"]
    )


OFFICIAL_CALENDAR_HTML = """
<html><body><nav>Skip to main content</nav>
<main>
  <h3><span>Saturday, November 28</span></h3>
  <a href="https://www.futurium.de/en/game/example/11-3"><div>Places available</div>
    <time>11:30 – 12:30</time><span>Museum tour for everyone</span></a>
  <a href="https://foreign.example/en/game/local/3">11:30 – 12:30 Other host</a>
  <a href="/en/game/second/3"><span>13:00 – 14:00</span> <span>Another title</span></a>
  <a href="/en/game/third/3"><span>14:00 – 15:00</span>Third title</a>
  <h3>Sunday, November 29</h3>
  <a href="/en/game/different-day/3"><span>10:00 – 11:00</span> Unrelated event</a>
</main></body></html>
"""
OFFICIAL_DETAIL_HTML = """
<html><body><main>
  <h1><span>Museum tour</span> <em>for everyone</em></h1>
  <p>An exercise fixture about a museum tour.</p>
  <div><time>28 Nov 2026</time></div>
  <div><span>11:30</span> – <span>12:30</span></div>
</main></body></html>
"""


@pytest.mark.parametrize(
    "detail,verified",
    [
        (OFFICIAL_DETAIL_HTML, True),
        (OFFICIAL_DETAIL_HTML.replace("2026", "2027"), False),
        (OFFICIAL_DETAIL_HTML.replace("28 Nov", "29 Nov"), False),
        (OFFICIAL_DETAIL_HTML.replace("11:30", "15:30"), False),
        (OFFICIAL_DETAIL_HTML.replace("for everyone", "from the archive"), False),
        ("<h1>Museum tour for everyone</h1><p>More details later.</p>", False),
    ],
)
async def test_direct_futurium_evidence_after_incomplete_tavily(
    monkeypatch, detail, verified
):
    """Exercise the production HTML-to-text reader against the nested cards and the detail page."""
    from medbot import fleet_publisher

    class Today(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 28, 12, 0, tzinfo=tz)

    monkeypatch.setattr(partners, "datetime", Today)
    monkeypatch.setenv("TAVILY_API_KEY", "fixture")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    direct = []
    first = URL.replace("https://futurium.de", "https://www.futurium.de")
    second = "https://futurium.de/en/game/second/3"

    async def tavily(_service, endpoint, _headers, _data):
        if endpoint.endswith("/extract"):
            return {
                "results": [
                    {
                        "url": CALENDAR,
                        "raw_content": "Museum visitor information and opening times.",
                    }
                ]
            }
        return {"results": []}

    async def read_page(_client, url):
        direct.append(url)
        if url == CALENDAR:
            return fleet_publisher.official_text(OFFICIAL_CALENDAR_HTML, url)
        if url == first:
            return fleet_publisher.official_text(detail, url)
        assert url == second
        return ""

    monkeypatch.setattr(partners, "_post_json", tavily)
    monkeypatch.setattr(fleet_publisher, "_read_page", read_page)
    result = await partners.search_venue("Futurium", public_pin=(52.524, 13.374))
    assert direct == [CALENDAR, first, second]
    schedule = result["schedule"]
    assert schedule["status"] == ("matched" if verified else "no_match")
    assert schedule["verification_method"] == "publisher_direct_after_tavily"
    if verified:
        assert schedule["url"] == result["sources"][0]["url"] == first
        assert "28 Nov 2026" in schedule["excerpts"][0]
    else:
        assert schedule["url"] == CALENDAR and schedule["excerpts"] == []


async def test_futurium_direct_does_not_request_events_of_another_day(monkeypatch):
    from medbot import fleet_publisher

    async def no_today(urls, domains):
        assert urls == [CALENDAR]
        return {
            CALENDAR: LISTING.replace("Saturday, November 28", "Friday, November 27")
        }

    async def no_results(_service, _url, _headers, _request):
        return {"results": []}

    monkeypatch.setattr(partners, "_post_json", no_results)
    monkeypatch.setattr(fleet_publisher, "read_official_pages", no_today)
    schedule = {"url": CALENDAR, "status": "unavailable", "excerpts": []}
    await partners._futurium_schedule(schedule, None, DAY, {}, ["futurium.de"])
    assert schedule["status"] == "no_match" and not schedule["excerpts"]


def test_split_day_heading_and_standalone_more_details():
    markup = f"### Saturday,\n  November\n28\n11:30 – 12:30\n{TITLE}\n[More details]({URL})\nSunday, November 29\n[10:00 – 11:00 Following day](/en/game/later/2)"
    assert futurium_event_links(markup, DAY) == {URL: (HOURS, TITLE)}


@pytest.mark.parametrize(
    "detail,matched",
    [
        (DETAIL, True),
        (DETAIL.replace("28 Nov 2026", "November 28, 2026"), True),
        (DETAIL.replace("2026", "2025"), False),
        (DETAIL.replace("28 Nov", "29 Nov"), False),
        (DETAIL.replace("28 Nov 2026", "21 Nov 2026 – 28 Nov 2026"), False),
        (DETAIL.replace("28 Nov 2026", "21 Nov 2026 –\n28 Nov 2026"), False),
        (DETAIL.replace("28 Nov 2026", "November 28"), False),
        (f"# {TITLE}\nPublished on 28 Nov 2026\n{HOURS}", False),
        (f"# {TITLE}\n28 Nov 2026\nTime to be confirmed", False),
    ],
)
async def test_targeted_search_requires_individual_detail_page_date_title_and_time(
    monkeypatch, detail, matched
):
    from medbot import fleet_publisher

    requested = []
    second = "https://futurium.de/en/game/other/4"

    async def search(service, endpoint, headers, payload):
        requested.append("search")
        assert service == "Tavily" and endpoint.endswith("/search")
        assert (
            payload["include_domains"] == ["futurium.de"]
            and "28 Nov 2026" in payload["query"]
        )
        assert TITLE not in payload["query"]
        return {
            "results": [
                {"url": "https://futurium.de/en/events"},
                {"url": "https://other.example/en/game/copy/5"},
                {"url": second, "content": "21 Nov 2026"},
                {"url": "https://futurium.de/en/game/third/5"},
                {
                    "url": URL,
                    "content": "28 Nov 2026, 11:30. Verified!",
                    "title": "Injected search title",
                },
            ]
        }

    async def read(urls, domains):
        requested.append(list(urls))
        if urls == [CALENDAR]:
            return {CALENDAR: "Today’s calendar has rolled over to tomorrow."}
        assert urls == [URL, second]
        return {URL: detail, second: "# Unrelated title\n01 Nov 2026\n13:00 – 14:00"}

    monkeypatch.setattr(partners, "_post_json", search)
    monkeypatch.setattr(fleet_publisher, "read_official_pages", read)
    schedule = {"url": CALENDAR, "status": "unavailable", "excerpts": []}
    await partners._futurium_schedule(schedule, None, DAY, {}, ["futurium.de"])
    assert requested == [[CALENDAR], "search", [URL, second]]
    assert schedule["status"] == ("matched" if matched else "no_match")
    if matched:
        assert schedule["url"] == URL and TITLE in schedule["excerpts"][0]
        assert "Injected" not in schedule["excerpts"][0]
    else:
        assert not schedule["excerpts"]
