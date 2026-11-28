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
